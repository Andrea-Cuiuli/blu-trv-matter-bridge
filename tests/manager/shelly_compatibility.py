# SPDX-License-Identifier: Apache-2.0
"""Run with HA Core 2026.11.3, its Shelly requirements and stock BT 2.0.0 on PYTHONPATH."""

import asyncio
import socket
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import patch

from aiohttp import ClientSession
from custom_components.better_thermostat.config_flow import (
    _new_trv_draft,
    _prepare_advanced_context,
    _report_unusable_climates,
)
from homeassistant import bootstrap, loader
from homeassistant.components.matter.helpers import get_device_id
from homeassistant.config_entries import ConfigEntries, ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from matter_server.client.models.node import MatterNode
from matter_server.common.models import MatterNodeData

import custom_components


async def until(condition, timeout=30):
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.1)


async def test():
    # The upstream checkout also supplies a custom_components package.
    custom_components.__path__.append(
        str(Path(__file__).resolve().parents[2] / "custom_components")
    )

    from custom_components.blu_trv_bridge.manager import DOMAIN, PRODUCT

    with TemporaryDirectory() as directory:
        hass = HomeAssistant(directory)
        loader.async_setup(hass)
        hass.config.skip_pip = True
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            http_port = sock.getsockname()[1]
        config = {
            "homeassistant": {
                "latitude": 0,
                "longitude": 0,
                "elevation": 0,
                "time_zone": "UTC",
                "unit_system": "metric",
                "country": "GB",
            },
            "http": {"server_host": "127.0.0.1", "server_port": http_port},
        }
        hass.config_entries = ConfigEntries(hass, config)
        assert await bootstrap.async_load_base_functionality(hass)
        await async_process_ha_core_config(hass, config["homeassistant"])
        assert await async_setup_component(hass, "http", config)
        await hass.async_start()
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}, data={}
        )
        assert flow["type"] == "create_entry", flow
        manager_entry = flow["result"]
        assert manager_entry.state == ConfigEntryState.LOADED, manager_entry.state
        manager = hass.data[DOMAIN]
        compatibility = manager.compatibility
        trv_key = "29/11/test-enrollment"
        identity = "123/" + trv_key
        attrs = {
            "0/40/3": PRODUCT,
            "0/29/3": [1, 11, 12],
            "1/29/0": [{"0": 14, "1": 1}],
            "1/29/3": [11, 12],
        }
        for ep, uid, opening in (
            (11, "test-enrollment", 19),
            (12, "second-enrollment", 31),
        ):
            attrs.update(
                {
                    f"{ep}/29/0": [{"0": 19, "1": 1}, {"0": 769, "1": 1}],
                    f"{ep}/29/1": [29, 57, 129, 513],
                    f"{ep}/57/18": uid,
                    f"{ep}/57/17": True,
                    f"{ep}/129/6": opening,
                    f"{ep}/513/28": 0,
                    f"{ep}/513/18": 2000,
                    f"{ep}/1026/0": 1990,
                    f"{ep}/47/12": 74,
                }
            )
        now = datetime.now(UTC)
        node = MatterNode(MatterNodeData(29, now, now, 1, True, True, attrs))
        client = NS(
            get_nodes=lambda: [node],
            server_info=NS(compressed_fabric_id=123),
            connection=NS(connected=True),
        )

        def register_device(ep, name):
            identifier = get_device_id(client.server_info, node.endpoints[ep])
            return dr.async_get(hass).async_get_or_create(
                config_entry_id=manager_entry.entry_id,
                identifiers={("matter", "deviceid_" + identifier)},
                name=name,
            )

        device = register_device(11, "Test Matter TRV")
        register_device(12, "Second Matter TRV")
        entries = er.async_get(hass)
        matter = entries.async_get_or_create(
            "valve",
            "matter",
            "valve-fixture",
            device_id=device.id,
            suggested_object_id="test_matter_valve",
        )
        commands = []

        async def write(call):
            commands.append((call.service, dict(call.data)))

        for service in ("set_valve_position", "close_valve"):
            hass.services.async_register("valve", service, write)
        try:
            with patch(
                "custom_components.blu_trv_bridge.manager.get_matter",
                return_value=NS(matter_client=client),
            ):
                await compatibility.refresh()

                def alias_entry():
                    return next(
                        (
                            e
                            for e in er.async_entries_for_config_entry(
                                entries, manager_entry.entry_id
                            )
                            if e.domain == "number" and e.device_id == device.id
                        ),
                        None,
                    )

                await until(
                    lambda: alias_entry() and hass.states.get(alias_entry().entity_id)
                )
                alias = alias_entry()
                assert alias.device_id == device.id
                assert float(hass.states.get(alias.entity_id).state) == 19
                await hass.services.async_call(
                    "number",
                    "set_value",
                    {"entity_id": alias.entity_id, "value": 42},
                    blocking=True,
                )
                assert (
                    commands[-1][1]["position"] == 42
                    and float(hass.states.get(alias.entity_id).state) == 19
                )

                await compatibility.connect(trv_key)
                (entry,) = hass.config_entries.async_entries("shelly")
                await until(lambda: entry.state == ConfigEntryState.LOADED)
                for service in ("set_valve_position", "close_valve"):
                    hass.services.async_register("valve", service, write)
                children = er.async_entries_for_config_entry(entries, entry.entry_id)
                (climate,) = [e for e in children if e.domain == "climate"]
                (number,) = [
                    e
                    for e in children
                    if e.domain == "number" and e.translation_key == "valve_position"
                ]
                assert (
                    number.device_id == climate.device_id
                    and "-blutrv:" in number.unique_id
                )
                row = {"key": trv_key}
                compatibility.describe(row)
                assert row["shelly_device"] == climate.device_id
                prefix = f"http://127.0.0.1:{row['shelly_port']}"
                async with ClientSession() as session:
                    for headers in (
                        {"Origin": "http://example.test"},
                        {"Host": "example.test"},
                    ):
                        async with session.get(
                            prefix + "/shelly", headers=headers
                        ) as response:
                            assert response.status == 403
                    async with session.ws_connect(prefix + "/rpc") as ws:
                        for invalid in (-1, 101, 20.5, True, "20"):
                            await ws.send_json(
                                {
                                    "id": 1,
                                    "src": "test",
                                    "method": "BluTrv.Call",
                                    "params": {
                                        "id": 200,
                                        "method": "Trv.SetPosition",
                                        "params": {"id": 0, "pos": invalid},
                                    },
                                }
                            )
                            assert (await ws.receive_json())["error"]["code"] == -32602
                        await ws.send_json({"id": 2, "method": "Trv.SetPosition"})
                        assert (await ws.receive_json())["error"]["code"] == -32601
                probe = NS(
                    hass=hass,
                    device_name="Compatibility test",
                    real_trvs={},
                    context=Context(),
                )
                errors = {}
                _report_unusable_climates(
                    hass, errors, {}, heaters=[climate.entity_id], cooler=None
                )
                assert not errors, errors
                draft, model = await _new_trv_draft(probe, climate.entity_id)
                assert draft.integration == "shelly" and model == "SBTR-001AEU"
                assert (await _prepare_advanced_context(probe, draft)).valve_only
                adapter = draft.adapter
                assert adapter.__name__.endswith(".shelly")
                trv = NS(
                    valve_position_entity=None,
                    valve_position_writable=None,
                    uses_valve_only_control=True,
                    local_temperature_calibration_entity=None,
                    calibration=None,
                    model="SBTR-001AEU",
                )
                probe.real_trvs[climate.entity_id] = trv
                await adapter.init(probe, climate.entity_id)
                assert (
                    trv.valve_position_entity == number.entity_id
                    and trv.valve_position_writable
                )
                await adapter.set_temperature(probe, climate.entity_id, 24)
                await adapter.set_hvac_mode(probe, climate.entity_id, "heat")
                assert len(commands) == 1
                for percent in (20, 0):
                    await adapter.set_valve(probe, climate.entity_id, percent)
                    assert commands[-1] == (
                        (
                            "set_valve_position",
                            {"entity_id": matter.entity_id, "position": percent},
                        )
                        if percent
                        else ("close_valve", {"entity_id": matter.entity_id})
                    )
                    assert float(
                        hass.states.get(number.entity_id).state
                    ) == node.get_attribute_value(11, 129, 6)
                    node.update_attribute("11/129/6", percent)
                    await compatibility.refresh()
                    await until(
                        lambda expected=percent: (
                            hass.states.get(number.entity_id).state
                            not in ("unknown", "unavailable")
                            and float(hass.states.get(number.entity_id).state)
                            == expected
                        )
                    )
                    assert float(hass.states.get(alias.entity_id).state) == percent
                await compatibility.connect("29/12/second-enrollment")
                (second,) = [
                    e
                    for e in hass.config_entries.async_entries("shelly")
                    if e.entry_id != entry.entry_id
                ]
                (second_number,) = [
                    e
                    for e in er.async_entries_for_config_entry(entries, second.entry_id)
                    if e.domain == "number" and e.translation_key == "valve_position"
                ]
                assert second_number.device_id != number.device_id
                assert second.data["port"] != entry.data["port"]
                assert float(hass.states.get(second_number.entity_id).state) == 31
                for field, value in (
                    ("11/513/28", 4),
                    ("11/129/6", None),
                    ("11/57/18", "new-enrollment"),
                ):
                    previous = node.get_attribute_value(*map(int, field.split("/")))
                    node.update_attribute(field, value)
                    try:
                        await compatibility.write(identity, 50)
                    except ValueError:
                        pass
                    else:
                        raise AssertionError("Accepted an unsafe or stale write")
                    node.update_attribute(field, previous)
                try:
                    await compatibility.write("124/" + trv_key, 30)
                except ValueError:
                    pass
                else:
                    raise AssertionError("Accepted a write from another fabric")
                assert len(commands) == 3
                client.connection.connected = False
                try:
                    await compatibility.write(identity, 30)
                except ValueError:
                    pass
                else:
                    raise AssertionError(
                        "Accepted a write on a disconnected Matter controller"
                    )
                client.connection.connected = True
                node.update_attribute("11/57/17", False)
                await compatibility.refresh()
                await until(
                    lambda: hass.states.get(alias.entity_id).state == "unavailable"
                )
                await until(
                    lambda: hass.states.get(number.entity_id).state == "unavailable"
                )
                assert float(hass.states.get(second_number.entity_id).state) == 31
                port = compatibility.ports[identity]
                await hass.config_entries.async_unload(manager_entry.entry_id)
                node.update_attribute("11/57/17", True)
                assert await hass.config_entries.async_setup(manager_entry.entry_id)
                compatibility = hass.data[DOMAIN].compatibility
                assert compatibility.endpoints[identity].port == port
                await until(
                    lambda: (
                        hass.states.get(number.entity_id).state
                        not in ("unavailable", "unknown")
                    ),
                    timeout=85,  # Stock Shelly automatically reconnects every 60 seconds.
                )
                assert float(hass.states.get(alias.entity_id).state) == 0
                assert float(hass.states.get(number.entity_id).state) == 0
                assert entries.async_get(number.entity_id).unique_id == number.unique_id
                await compatibility.disconnect(trv_key)
                assert identity not in compatibility.endpoints
                await compatibility.connect(trv_key)
                assert compatibility.ports[identity] == port
                assert len(hass.config_entries.async_entries("shelly")) == 2
                print(
                    "Stock HA Shelly config flow, real RPC transport, Shelly climate and number, BT 2.0.0 adapter selection and 20%/Close, confirmed feedback, unavailable state and persistent identity passed."
                )
        finally:
            await compatibility.stop()
            await hass.async_stop()


if __name__ == "__main__":
    import logging

    logging.basicConfig(level=logging.INFO)
    asyncio.run(test())
