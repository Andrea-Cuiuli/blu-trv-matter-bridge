# SPDX-License-Identifier: Apache-2.0
"""Run with the HA Core and Matter client versions documented in docs/manager.md."""

import asyncio
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.components import frontend
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import area_registry as ar
from matter_server.common.models import UpdateSource

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from custom_components import blu_trv_bridge as integration
from custom_components.blu_trv_bridge.manager import PRODUCT, Manager
from custom_components.blu_trv_bridge.ota import validate


async def test():
    with TemporaryDirectory() as tmp:
        hass = HomeAssistant(tmp)
        await ar.async_load(hass, load_empty=True)
        hass.data[frontend.DATA_PANELS] = {}
        hass.http = Mock()
        hass.http.async_register_static_paths = AsyncMock()
        await integration.async_setup(hass, {})
        ws, schema = hass.data["websocket_api"]["blu_trv_bridge/manage"]
        entry = Mock()
        with patch.object(Manager, "load", AsyncMock()):
            await integration.async_setup_entry(hass, entry)
        assert hass.data[frontend.DATA_PANELS]["blu-trv-bridge"].require_admin
        manager = hass.data[integration.DOMAIN]

        def node(number, attributes, eps):
            return NS(
                node_id=number,
                node_data=NS(attributes=attributes),
                available=True,
                endpoints=eps,
            )

        uid = "c5" * 16
        bridge = node(
            29,
            {
                "0/40/3": PRODUCT,
                "0/40/2": 65521,
                "0/40/4": 32768,
                "0/40/9": 1,
                "11/57/18": uid,
                "11/129/65532": 1,
                "11/513/65532": 1,
                "11/57/17": True,
                "11/129/6": 0,
                "11/47/12": 75,
                "11/513/0": 1970,
            },
            {0: None, 2: None, 11: None},
        )
        sensor = node(
            27, {"1/1026/0": 1930, "0/40/3": "Room thermometer"}, {0: None, 1: None}
        )
        unrelated = node(30, {"0/40/3": "TEST_PRODUCT"}, {0: None})
        client = Mock()
        client.get_nodes.return_value = [bridge, sensor, unrelated]
        client.server_info.compressed_fabric_id = 222
        admin = Mock()
        admin.user.is_admin = True
        msg = schema({"id": 1, "type": "blu_trv_bridge/manage", "action": "snapshot"})
        denied = Mock()
        denied.user.is_admin = False
        try:
            ws(hass, denied, msg)
        except Unauthorized:
            pass
        else:
            raise AssertionError("Non-admin WS request succeeded")
        with (
            patch(
                "custom_components.blu_trv_bridge.manager.get_matter",
                return_value=NS(matter_client=client),
            ),
            patch.object(manager, "registry_device", return_value=None),
        ):
            ws(hass, admin, msg)
            await asyncio.sleep(0.01)
            result = admin.send_result.call_args.args[1]
            assert len(result["bridges"]) == 1 and len(result["sensors"]) == 1
            (r,) = result["bridges"][0]["radiators"]
            assert (r["position"], r["battery"], r["regulator"]) == (0, 37.5, 19.7)
            assert manager.radiator(r["key"]) == (bridge, 11)
            for wrong in ("30/11/" + uid, "29/11/" + "a" * 32, "29/2/" + uid):
                try:
                    manager.radiator(wrong)
                except ValueError:
                    continue
                raise AssertionError("Accepted stale or unrelated target")
            bridge.available = False
            assert manager.snapshot()["bridges"][0]["radiators"][0]["position"] is None
            bridge.available = True
            bridge.node_data.attributes.update({"11/513/21": 400, "11/513/22": 3000})
            sent = []

            async def service(call):
                sent.append((call.domain, call.service, dict(call.data)))

            for domain, name in (
                ("climate", "set_temperature"),
                ("valve", "close_valve"),
                ("valve", "set_valve_position"),
            ):
                hass.services.async_register(domain, name, service)
            entries = [
                NS(platform="matter", domain=d, entity_id=d + ".bath", disabled=False)
                for d in ("valve", "climate")
            ]
            with (
                patch.object(manager, "registry_device", return_value=NS(id="bath")),
                patch(
                    "custom_components.blu_trv_bridge.manager.er.async_entries_for_device",
                    return_value=entries,
                ),
            ):
                for action, value in (
                    ("position", 20),
                    ("position", 0),
                    ("setpoint", 21.5),
                ):
                    await manager.command(action, r["key"], {"value": value})
                for action, value in (("position", 101), ("setpoint", 35)):
                    try:
                        await manager.command(action, r["key"], {"value": value})
                    except ValueError:
                        continue
                    raise AssertionError("Accepted invalid control value")
            assert [v[1] for v in sent] == [
                "set_valve_position",
                "close_valve",
                "set_temperature",
            ]
            assert (
                sent[0][2]["position"] == 20 and sent[1][2]["entity_id"] == "valve.bath"
            )
            image = Path(sys.argv[1]).read_bytes()
            target = validate(image, 65521, 32768, 1)
            for bad, vid, running in (
                (image, 1, 1),
                (image[:-1], 65521, 1),
                (image, 65521, target["version"]),
                (image[:-1] + bytes([image[-1] ^ 1]), 65521, 1),
            ):
                try:
                    validate(bad, vid, 32768, running)
                except ValueError:
                    continue
                raise AssertionError("Accepted incompatible or corrupt OTA")
            client.check_node_update = AsyncMock(
                return_value=NS(
                    vid=65521,
                    pid=32768,
                    update_source=UpdateSource.LOCAL,
                    software_version=target["version"],
                    software_version_string=target["name"],
                )
            )
            client.update_node = AsyncMock()
            client.upload_ota_file = AsyncMock()
            assert await manager.command("check", "29", {}) == target
            for wrong in (target["version"] + 1, target["version"]):
                try:
                    await manager.command("install", "29", {"version": wrong})
                except ValueError:
                    continue
                raise AssertionError("Installed an unreviewed image")
            manager.store = Mock()
            manager.store.async_save = AsyncMock()
            assert await manager.import_image(bridge, image) == target
            await manager.command("install", "29", {"version": target["version"]})
            client.update_node.assert_awaited_once_with(29, target["version"])
            assert manager.snapshot()["bridges"][0]["requested"] == target
        await integration.async_unload_entry(hass, entry)
        assert "blu-trv-bridge" not in hass.data[frontend.DATA_PANELS]
        print(
            "HA panel registration, administrator authorization, Matter inventory, stale targets and OTA verification passed"
        )


if __name__ == "__main__":
    asyncio.run(test())
