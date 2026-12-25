# SPDX-License-Identifier: Apache-2.0
"""Run with the HA Core and Matter client versions documented in docs/manager.md."""

import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from homeassistant import loader
from homeassistant.components import frontend
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import area_registry as ar
from matter_server.client.models.node import MatterNode
from matter_server.common.models import MatterNodeData, UpdateSource

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from custom_components import blu_trv_bridge as integration
from custom_components.blu_trv_bridge.maintenance import Diagnostic
from custom_components.blu_trv_bridge.manager import PRODUCT, Manager
from custom_components.blu_trv_bridge.ota import validate


async def test():
    with TemporaryDirectory() as tmp:
        hass = HomeAssistant(tmp)
        loader.async_setup(hass)
        await ar.async_load(hass, load_empty=True)
        hass.data[frontend.DATA_PANELS] = {}
        hass.http = Mock()
        hass.http.async_register_static_paths = AsyncMock()
        hass.config_entries = NS(
            async_entries=lambda *_: [],
            async_forward_entry_setups=AsyncMock(),
            async_unload_platforms=AsyncMock(return_value=True),
        )
        await integration.async_setup(hass, {})
        ws, schema = hass.data["websocket_api"]["blu_trv_bridge/manage"]
        entry = Mock()
        with patch.object(Manager, "load", AsyncMock()):
            await integration.async_setup_entry(hass, entry)
        panel = hass.data[frontend.DATA_PANELS]["blu-trv-bridge"]
        assert panel.require_admin
        version = str(
            (await loader.async_get_integration(hass, integration.DOMAIN)).version
        )
        suffix = version.replace(".", "-")
        custom = panel.config["_panel_custom"]
        assert custom["module_url"] == f"/blu_trv_bridge_assets/panel.js?v={suffix}"
        assert custom["name"] == f"blu-trv-bridge-panel-{suffix}"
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
                "0/40/10": "0.1.0",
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
            # An existing TRV may have only Descriptor and ordinary reports in the
            # interview. The two cluster feature maps are not enrollment markers.
            attrs = bridge.node_data.attributes
            del attrs["11/129/65532"], attrs["11/513/65532"]
            attrs["11/29/1"] = [29, 57, 129, 513]
            assert manager.snapshot()["bridges"][0]["radiators"][0]["key"] == r["key"]
            # Exercise the real client's typed endpoint subscription. The raw
            # interview remains at 0% when the live valve has reached 19%.
            now = datetime.now(UTC)
            live = MatterNode(MatterNodeData(29, now, now, 1, True, True, dict(attrs)))
            client.get_nodes.return_value = [live, sensor, unrelated]
            live.update_attribute("0/40/9", 8)
            live.update_attribute("0/40/10", "0.4.1-recovery.1")
            card = manager.snapshot()["bridges"][0]
            assert (card["version"], card["firmware"]) == (8, "0.4.1-recovery.1")
            live.update_attribute("11/129/6", 19)
            assert manager.snapshot()["bridges"][0]["radiators"][0]["position"] == 19
            live.update_attribute("11/57/17", False)
            now_mono = monotonic()
            diag_key = manager.diagnostic_key(live)
            manager.diagnostics[diag_key] = (
                live.node_data,
                now_mono + 20,
                {
                    (11, uid): Diagnostic(
                        1,
                        0,
                        -62,
                        now_mono + 30,
                        now_mono + 30,
                        0,
                        ("security", 23, now_mono - 10),
                    )
                },
            )
            unavailable = manager.snapshot()["bridges"][0]["radiators"][0]
            assert unavailable["position"] is None and unavailable["rssi"] is None
            assert unavailable["ble_poll"] == {
                "step": "security",
                "result": 23,
                "age": 10,
            }
            live.node_data.available = False
            assert manager.snapshot()["bridges"][0]["radiators"][0]["ble_poll"] is None
            del manager.diagnostics[diag_key]
            client.get_nodes.return_value = [bridge, sensor, unrelated]
            # Read an older, partial interview against a live aggregator inventory.
            sparse = dict(attrs)
            for path in list(attrs):
                if path.startswith("11/"):
                    del attrs[path]
            manager.discovery_attempted.clear()
            remote = {
                "1/29/3": [2, 11],
                **{p: v for p, v in sparse.items() if p.startswith("11/")},
            }

            async def read_attrs(node_id, paths):
                requested = [paths] if isinstance(paths, str) else paths
                return {path: remote[path] for path in requested if path in remote}

            client.read_attribute = AsyncMock(side_effect=read_attrs)
            found = await manager.command("snapshot", "", {})
            assert found["bridges"][0]["radiators"][0]["key"] == r["key"]
            assert client.read_attribute.await_count == 2
            await manager.command("snapshot", "", {})
            assert client.read_attribute.await_count == 2
            del remote["11/57/18"]
            await manager.refresh_trvs(bridge, interview=False)
            (child,) = manager.snapshot()["bridges"][0]["radiators"]
            assert not child["identified"]
            try:
                manager.trv(child["key"])
            except ValueError:
                pass
            else:
                raise AssertionError("Permitted commands without a TRV identity")
            remote["1/29/3"] = [2]
            await manager.refresh_trvs(bridge, interview=False)
            assert manager.snapshot()["bridges"][0]["radiators"] == []
            attrs.update(sparse)
            manager.inventories.clear()
            # Commands are discovered over the wire, scoped to this bridge, and
            # only sent for one of its actual advertised enrollment actions.
            client.send_device_command = AsyncMock()
            actions = [
                {"0": i, "1": name, "2": 0, "3": 1, "4": 1, "5": 0}
                for i, name in [
                    (1, "Pair TRV (valve only)"),
                    (2, "Pair TRV (regulated)"),
                ]
            ]
            for mode, id_ in [("valve_only", 1), ("regulated", 2)]:
                remote["1/37/0"] = actions
                await manager.command("pair", "29", {"mode": mode})
                bid, endpoint, cmd = client.send_device_command.await_args.args
                assert (
                    bid,
                    endpoint,
                    cmd.cluster_id,
                    cmd.command_id,
                    cmd.actionID,
                ) == (29, 1, 37, 0, id_)
            remote["1/37/0"] = [{**actions[0], "1": "Unrelated action"}]
            for bid, mode in [
                ("29", "valve_only"),
                ("29", "invalid"),
                ("30", "valve_only"),
            ]:
                try:
                    await manager.command("pair", bid, {"mode": mode})
                except ValueError:
                    continue
                raise AssertionError("Accepted an unsupported pairing request")
            assert client.send_device_command.await_count == 2
            assert manager.trv(r["key"]) == (bridge, 11)
            for wrong in ("30/11/" + uid, "29/11/" + "a" * 32, "29/2/" + uid):
                try:
                    manager.trv(wrong)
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
                patch.object(
                    manager,
                    "registry_device",
                    return_value=NS(id="bath", name="TRV", name_by_user="Bathroom"),
                ),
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
            running = int(sys.argv[2]) if len(sys.argv) > 2 else 1
            target = validate(image, 65521, 32768, running)
            for bad, vid, actual, reason in (
                (image, 1, running, "vendor/product"),
                (image[:-1], 65521, running, "uploaded file"),
                (image, 65521, target["version"], "Only a newer build"),
                (image[:-1] + bytes([image[-1] ^ 1]), 65521, running, "SHA-256"),
            ):
                try:
                    validate(bad, vid, 32768, actual)
                except ValueError as exc:
                    assert reason in str(exc), exc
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
            client.server_info.schema_version = 14
            attrs_ota = {"0/40/9": 12, "0/42/2": 1, "0/42/3": None, "0/42/1": True}

            def event(ep, number, event_id, payload):
                return NS(
                    node_id=29,
                    endpoint_id=ep,
                    cluster_id=42,
                    event_id=event_id,
                    event_number=number,
                    data=payload,
                )

            client.read = AsyncMock(
                return_value=NS(
                    attributes=attrs_ota,
                    event_status={},
                    events=[
                        event(
                            0,
                            100,
                            2,
                            {
                                "bytesDownloaded": 0,
                                "softwareVersion": 13,
                                "progressPercent": None,
                                "platformCode": None,
                            },
                        ),
                        event(0, 99, 0, {"0": 1, "1": 2, "2": 1, "3": None}),
                        event(11, 101, 2, {"bytesDownloaded": 499}),
                    ],
                )
            )
            report = await manager.command("s3_update_status", "29", {})
            client.read.assert_awaited_once_with(
                29,
                attribute_paths=["0/40/9", "0/42/1", "0/42/2", "0/42/3"],
                event_paths=[{"path": "0/42/*"}],
            )
            assert (
                report["state"] == 1
                and report["build"] == 12
                and report["progress"] is None
            )
            assert [e["number"] for e in report["events"]] == ["99", "100"]
            assert (
                report["events"][0]["newState"] == 2
                and report["events"][1]["bytesDownloaded"] == 0
            )
            assert report["events"][1]["platformCode"] is None
            client.read.return_value.events = []
            assert (await manager.command("s3_update_status", "29", {}))["events"] == []
            client.read.return_value.event_status = {"0/42/*": NS(status=1)}
            assert (await manager.command("s3_update_status", "29", {}))[
                "history"
            ] == "incomplete"
            client.server_info.schema_version = 13
            with patch.object(
                client, "read_attribute", AsyncMock(return_value=attrs_ota)
            ):
                assert (await manager.command("s3_update_status", "29", {}))[
                    "history"
                ] == "unsupported"
            client.update_node.assert_not_awaited()
            client.upload_ota_file.assert_not_awaited()
            # The old interview and a past install request can both describe another slot.
            bridge.node_data.attributes["0/40/9"] = target["version"]
            manager.ota_record(bridge)["requested"] = target
            remote.update({"0/40/2": 65521, "0/40/4": 32768})
            try:
                await manager.import_image(bridge, image)
            except ValueError as exc:
                assert "running build" in str(exc), exc
            else:
                raise AssertionError("Imported without a current S3 version")
            client.upload_ota_file.assert_not_awaited()
            remote["0/40/9"] = running
            assert await manager.command("check", "29", {}) == target
            for wrong in (target["version"] + 1, target["version"]):
                try:
                    await manager.command("install", "29", {"version": wrong})
                except ValueError:
                    continue
                raise AssertionError("Installed an unreviewed image")
            manager.store = Mock()
            manager.store.async_save = AsyncMock()
            assert await manager.import_image(bridge, bytearray(image)) == target
            client.upload_ota_file.assert_awaited_once_with(image)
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
