# SPDX-License-Identifier: Apache-2.0
"""Run with HA Core 2026.11.3, its Shelly requirements and stock BT 2.0.0 on PYTHONPATH."""

import asyncio
import socket
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from aiohttp import ClientSession
from custom_components.better_thermostat.config_flow import (
    _new_trv_draft,
    _prepare_advanced_context,
    _report_unusable_climates,
)
from homeassistant import bootstrap, loader
from homeassistant.components.matter.helpers import get_device_id
from homeassistant.config_entries import ConfigEntries, ConfigEntry, ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.helpers import area_registry as ar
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
        uid = "ab" * 16
        trv_key = "29/11/" + uid
        identity = "123/" + trv_key
        attrs = {
            "0/40/3": PRODUCT,
            "0/40/9": 9,
            "0/29/3": [1, 11, 12],
            "1/29/0": [{"0": 14, "1": 1}],
            "1/29/3": [11, 12],
        }
        for ep, enrollment, opening in (
            (11, uid, 19),
            (12, "second-enrollment", 31),
        ):
            attrs.update(
                {
                    f"{ep}/29/0": [{"0": 19, "1": 1}, {"0": 769, "1": 1}],
                    f"{ep}/29/1": [29, 57, 129, 513],
                    f"{ep}/57/18": enrollment,
                    f"{ep}/57/17": True,
                    f"{ep}/57/10": "20260728-102342/v1.5.0@aa8644cc",
                    f"{ep}/129/4": 1,
                    f"{ep}/129/5": None,
                    f"{ep}/129/6": opening,
                    f"{ep}/129/7": None,
                    f"{ep}/513/28": 0,
                    f"{ep}/513/18": 2000,
                    f"{ep}/1026/0": 1990,
                    f"{ep}/47/12": 74,
                }
            )
        now = datetime.now(UTC)
        node = MatterNode(MatterNodeData(29, now, now, 1, True, True, attrs))
        maintenance = []
        ota_state = 0
        ota_attempts = []
        target_build = "20261118-081429/v1.5.2@1cf4e423"
        ota_target = target_build
        staging_phase = None
        runtime_action = 0x8054
        runtime_install_task = None
        missed_reads = []
        diagnostic_errors = 0
        valve_diagnostic = None
        calibration = [{"0": 11, "1": "Calibrate TRV", "3": 11, "4": 1}]

        async def read(_node_id, paths):
            if (
                asyncio.current_task() is runtime_install_task
                and "11/57/10" in paths
                and ota_state == 6
                and "version" not in missed_reads
            ):
                missed_reads.append("version")
                raise TimeoutError("Lost first installed-build reply")
            values = {**attrs, "1/37/0": calibration, "1/37/1": [{"0": 11, "3": [11]}]}
            return {p: values[p] for p in paths if p in values}

        async def command(_node_id, ep, request):
            nonlocal ota_state, runtime_install_task
            if ep == 1 and request.actionID in (0x800B, runtime_action):
                assert type(request).__name__ == (
                    "StartAction"
                    if request.actionID == runtime_action
                    else "InstantAction"
                )
                ota_attempts.append(request.actionID)
                if request.actionID == runtime_action:
                    runtime_install_task = asyncio.current_task()
                ota_state = 4
                return None
            if ep == 0 and int(request.intent) == 1:
                if asyncio.current_task() is runtime_install_task and not missed_reads:
                    missed_reads.append("progress")
                    raise TimeoutError("Lost first progress reply")
                if staging_phase:
                    if staging_phase != "ready":
                        content = f"BLU TRV OTA v2 {staging_phase} - -\n"
                    else:
                        content = f"BLU TRV OTA v2 ready {ota_target} {'cd' * 32}\n11 {uid} {ota_state} 50 {runtime_action}\n"
                    return {"status": 0, "logContent": content.encode()}
                return {
                    "status": 0,
                    "logContent": f"BLU TRV OTA v1 {ota_target} {'ab' * 32}\n11 {uid} {ota_state} 50\n".encode(),
                }
            if ep == 0:
                if valve_diagnostic is not None:
                    return {
                        "status": 0,
                        "logContent": (
                            f"BLU TRV diagnostics v3\n11 {uid} 1 0 -51 610 610 0 5 0 20 {valve_diagnostic}\n"
                        ).encode(),
                    }
                return {
                    "status": 0,
                    "logContent": f"BLU TRV diagnostics v1\n11 {uid} {int(not diagnostic_errors)} {diagnostic_errors} -64 60000 60000 0\n".encode(),
                }
            maintenance.append(("calibrate", ep, request.actionID))

        async def write_mode(_node_id, path, value):
            maintenance.append(("mode", path, value))
            return [
                {
                    "Path": {"EndpointId": 11, "ClusterId": 513, "AttributeId": 28},
                    "Status": 0,
                }
            ]

        client = NS(
            read_attribute=read,
            send_device_command=command,
            write_attribute=write_mode,
            get_nodes=lambda: [node],
            server_info=NS(compressed_fabric_id=123),
            connection=NS(connected=True),
        )

        matter_entry = ConfigEntry(
            domain="matter",
            title="Matter",
            version=1,
            minor_version=1,
            source="user",
            unique_id=None,
            data={},
            options={},
            discovery_keys={},
            subentries_data=[],
        )
        with patch.object(hass.config_entries, "async_setup", new_callable=AsyncMock):
            await hass.config_entries.async_add(matter_entry)

        def register_device(ep, name, owner=matter_entry):
            identifier = get_device_id(client.server_info, node.endpoints[ep])
            return dr.async_get(hass).async_get_or_create(
                config_entry_id=owner.entry_id,
                identifiers={("matter", "deviceid_" + identifier)},
                name=name,
            )

        # 0.6.0 registered the Matter identifier under the manager's own entry.
        old_device = register_device(11, manager_entry.title, owner=manager_entry)
        device = register_device(11, "Test Matter TRV")
        second_device = register_device(12, "Second Matter TRV")
        assert old_device.id != device.id
        entries = er.async_get(hass)
        old_update = entries.async_get_or_create(
            "update",
            DOMAIN,
            identity + "/trv_firmware",
            config_entry=manager_entry,
            device_id=old_device.id,
            suggested_object_id="existing_trv_firmware",
        )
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
            with (
                patch(
                    "custom_components.blu_trv_bridge.manager.get_matter",
                    return_value=NS(matter_client=client, config_entry=matter_entry),
                ),
                patch(
                    "custom_components.blu_trv_bridge.manager.read_catalogue",
                    new_callable=AsyncMock,
                ) as fetch_catalogue,
                patch(
                    "custom_components.blu_trv_bridge.trv_update.verify_model_image",
                    new_callable=AsyncMock,
                ) as image_check,
            ):
                target_build = "20261118-081429/v1.5.2@1cf4e423"
                fetch_catalogue.return_value = target_build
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
                updates = [
                    e
                    for e in er.async_entries_for_config_entry(
                        entries, manager_entry.entry_id
                    )
                    if e.domain == "update"
                ]
                assert len(updates) == 2
                update = next(e.entity_id for e in updates if e.device_id == device.id)
                other_update = next(
                    e.entity_id for e in updates if e.device_id != device.id
                )
                assert update == old_update.entity_id
                assert entries.async_get(other_update).device_id == second_device.id
                await until(lambda: hass.states.is_state(update, "on"))
                status = hass.states.get(update).attributes
                assert (status["installed_version"], status["latest_version"]) == (
                    "1.5.0",
                    "1.5.2",
                )
                assert not status["supported_features"] & 1
                fetch_catalogue.assert_awaited_once()
                node.update_attribute("11/57/10", target_build)
                await compatibility.refresh()
                await until(lambda: hass.states.is_state(update, "off"))
                assert hass.states.is_state(other_update, "on")
                fetch_catalogue.side_effect = ValueError("invalid catalogue")
                await manager.trv_catalogue.async_refresh()
                assert hass.states.is_state(update, "unknown")
                fetch_catalogue.side_effect = None
                receipt = await manager.command("releases", trv_key, {})
                assert receipt["build"] == target_build and hass.states.is_state(
                    other_update, "on"
                )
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
                area = ar.async_get(hass).async_get_or_create("Test bathroom")
                dr.async_get(hass).async_update_device(
                    climate.device_id, area_id=area.id
                )
                for bad_edit in (
                    {"name": "Changed", "shelly_name": " "},
                    {"name": "Changed", "shelly_name": "x" * 81},
                    {"shelly_name": "Changed", "area": "missing-room"},
                ):
                    try:
                        await manager.command("name", trv_key, bad_edit)
                    except ValueError:
                        pass
                    else:
                        raise AssertionError("Invalid name or area accepted")
                registry = dr.async_get(hass)
                assert registry.async_get(device.id).name_by_user is None
                assert registry.async_get(climate.device_id).name_by_user is None
                await manager.command(
                    "name", trv_key, {"name": "Bathroom Matter", "area": area.id}
                )
                await manager.command(
                    "name", trv_key, {"shelly_name": " Bathroom TRV "}
                )
                assert registry.async_get(device.id).area_id == area.id
                assert registry.async_get(second_device.id).name_by_user is None
                assert (
                    registry.async_get(
                        registry.async_get(climate.device_id).via_device_id
                    ).name_by_user
                    is None
                )
                await compatibility.refresh()
                assert compatibility.rows[identity]["name"] == "Bathroom Matter"
                assert compatibility.rows[identity]["shelly_name"] == "Bathroom TRV"
                await until(
                    lambda: entries.async_get(update).device_id == climate.device_id
                )
                await until(lambda: "Bathroom TRV" in hass.states.get(update).name)
                displayed_device = dr.async_get(hass).async_get(
                    entries.async_get(update).device_id
                )
                assert (
                    displayed_device.name_by_user == "Bathroom TRV"
                    and displayed_device.area_id == area.id
                )
                assert entries.async_get(other_update).device_id == second_device.id
                assert entries.async_get(alias.entity_id).device_id == device.id
                node.update_attribute("11/57/10", "20260728-102342/v1.5.0@aa8644cc")
                await compatibility.refresh()
                await until(lambda: hass.states.is_state(update, "on"))
                assert not hass.states.get(update).attributes["supported_features"] & 1
                signal = next(
                    e for e in children if e.entity_id.endswith("_signal_strength")
                )
                problem = next(
                    e for e in children if e.entity_id.endswith("_calibration")
                )
                calibrate = next(
                    e for e in children if e.entity_id.endswith("_calibrate")
                )
                assert float(hass.states.get(signal.entity_id).state) == -64
                await hass.services.async_call(
                    "button", "press", {"entity_id": calibrate.entity_id}, blocking=True
                )
                assert maintenance.pop() == ("calibrate", 1, 11)
                for diagnostic_errors, state in ((1, "on"), (0, "off")):
                    manager.diagnostics.clear()
                    await compatibility.refresh()
                    await until(
                        lambda desired=state: (
                            hass.states.get(problem.entity_id).state == desired
                        )
                    )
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

                        async def remote(method, args):
                            await ws.send_json(
                                {
                                    "id": 8,
                                    "method": "BluTrv.Call",
                                    "params": {
                                        "id": 200,
                                        "method": method,
                                        "params": args,
                                    },
                                }
                            )
                            return await ws.receive_json()

                        stats = await compatibility.endpoints[identity].rpc(
                            "BluTrv.GetStatus", {"id": 200}
                        )
                        assert stats["rssi"] == -64 and stats["errors"] == []
                        assert "result" in await remote("Trv.Calibrate", {"id": 0})
                        assert "result" in await remote(
                            "Trv.SetConfig", {"id": 0, "config": {"enable": True}}
                        )
                        assert maintenance == [
                            ("calibrate", 1, 11),
                            ("mode", "11/513/28", 4),
                        ]
                        for config in (
                            {"enable": 1},
                            {"enable": False, "flags": {}},
                            {},
                        ):
                            assert "error" in await remote(
                                "Trv.SetConfig", {"id": 0, "config": config}
                            )
                        assert "error" in await remote("Trv.Calibrate", {"id": 1})
                        assert "error" in await remote(
                            "Trv.Calibrate", {"id": 0, "other": 1}
                        )
                        assert len(maintenance) == 2
                        assert (
                            compatibility.rows[identity]["mode"] == 0
                        )  # no optimistic change
                        attrs["11/513/28"] = 4
                        node.update_attribute("11/513/28", 4)
                        await compatibility.refresh()
                        api = compatibility.endpoints[identity]
                        assert (await api.rpc("BluTrv.GetRemoteConfig", {"id": 200}))[
                            "config"
                        ]["trv:0"]["enable"] is True
                        assert "error" in await remote(
                            "Trv.SetPosition", {"id": 0, "pos": 20}
                        )
                        assert "result" in await remote(
                            "Trv.SetConfig", {"id": 0, "config": {"enable": False}}
                        )
                        assert maintenance[-1] == ("mode", "11/513/28", 0)
                        attrs["11/513/28"] = 0
                        node.update_attribute("11/513/28", 0)
                        await compatibility.refresh()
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
                    attrs["11/129/6"] = percent
                    attrs["11/129/4"] = int(percent > 0)
                    node.update_attribute("11/129/4", int(percent > 0))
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

                # The last subscription said closed. A lost opening report must
                # recover from the direct read, never by replaying the command.
                async def check_position(expected):
                    manager.diagnostics.clear()
                    await compatibility.refresh()
                    assert compatibility.rows[identity]["position"] == expected
                    # The stock climate is BT's critical entity. Losing only
                    # position feedback must never disconnect its RPC session.
                    assert hass.states.is_state(climate.entity_id, "heat")
                    await until(
                        lambda: (
                            hass.states.get(number.entity_id).state
                            in ("unknown", "unavailable")
                            if expected is None
                            else hass.states.get(number.entity_id).state
                            not in ("unknown", "unavailable")
                            and float(hass.states.get(number.entity_id).state)
                            == expected
                        ),
                        timeout=4,
                    )

                with (
                    patch(
                        "custom_components.blu_trv_bridge.compatibility.monotonic",
                        return_value=10,
                    ) as clock,
                    patch(
                        "custom_components.blu_trv_bridge.compatibility.persistent_notification.async_create"
                    ) as alert,
                    patch(
                        "custom_components.blu_trv_bridge.compatibility.persistent_notification.async_dismiss"
                    ) as dismiss,
                ):
                    compatibility.track_position(trv_key, 0, device)
                    clock.return_value = 69
                    compatibility.track_position(trv_key, 0, device)
                    compatibility.check_positions({})
                    alert.assert_not_called()
                    clock.return_value = 70
                    compatibility.check_positions(
                        {identity: {"available": True, "position": 12}}
                    )
                    compatibility.check_positions({})
                    alert.assert_called_once()
                    assert "12%" in alert.call_args.args[1]
                    compatibility.check_positions(
                        {identity: {"available": False, "position": 0}}
                    )
                    dismiss.assert_not_called()
                    compatibility.check_positions(
                        {identity: {"available": True, "position": 0}}
                    )
                    dismiss.assert_called_once()
                    assert identity not in compatibility.position_watches
                    compatibility.track_position(trv_key, 0, device)
                    compatibility.track_position(trv_key, 100, device)
                    alert.reset_mock()
                    dismiss.reset_mock()
                    # A blocked Open alternates between unknown and a confirmed zero.
                    clock.return_value = 129
                    compatibility.check_positions(
                        {identity: {"available": True, "position": None}}
                    )
                    compatibility.track_position(trv_key, 85, device)
                    alert.assert_not_called()
                    clock.return_value = 130
                    compatibility.check_positions(
                        {identity: {"available": True, "position": 0}}
                    )
                    alert.assert_called_once()
                    assert "Opening unconfirmed" in alert.call_args.args[2]
                    assert "0%" in alert.call_args.args[1]
                    for available, level in (
                        (False, 50), (True, None), (True, True), (True, 0)
                    ):
                        compatibility.check_positions(
                            {identity: {"available": available, "position": level}}
                        )
                    alert.assert_called_once()
                    dismiss.assert_not_called()
                    compatibility.check_positions(
                        {identity: {"available": True, "position": 18}}
                    )
                    dismiss.assert_called_once_with(hass, alert.call_args.args[3])
                    assert identity not in compatibility.position_watches
                    compatibility.track_position(trv_key, 100, device)
                    compatibility.track_position(trv_key, 0, device)
                    compatibility.check_positions(
                        {identity: {"available": True, "position": 0}}
                    )
                    assert identity not in compatibility.position_watches
                client.server_info.schema_version = 15
                with patch.object(
                    client,
                    "read",
                    AsyncMock(return_value=NS(attributes=attrs)),
                    create=True,
                ) as direct:
                    await check_position(0)
                    direct.assert_awaited_once()
                client.server_info.schema_version = 13
                attrs.update({"11/129/6": 12, "11/129/4": 1})
                await check_position(12)
                attrs.update(
                    {"11/129/6": 0, "11/129/4": 2, "11/129/7": 0, "11/129/5": 0}
                )
                await check_position(None)
                attrs.update({"11/129/4": 0, "11/129/7": None, "11/129/5": None})
                await check_position(0)
                with patch.object(
                    client, "read_attribute", AsyncMock(side_effect=TimeoutError)
                ):
                    await check_position(None)
                await check_position(0)
                assert len(commands) == 3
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
                    timeout=15,  # A returning endpoint should wake the stock coordinator.
                )
                assert float(hass.states.get(alias.entity_id).state) == 0
                assert float(hass.states.get(number.entity_id).state) == 0
                assert entries.async_get(number.entity_id).unique_id == number.unique_id
                assert (
                    entries.async_get(climate.entity_id).unique_id == climate.unique_id
                )
                assert entries.async_get(matter.entity_id).unique_id == matter.unique_id
                assert compatibility.rows[identity]["shelly_name"] == "Bathroom TRV"
                assert compatibility.rows[identity]["name"] == "Bathroom Matter"
                assert entries.async_get(update).device_id == climate.device_id
                await compatibility.disconnect(trv_key)
                assert identity not in compatibility.endpoints
                try:
                    await hass.data[DOMAIN].command(
                        "name",
                        trv_key,
                        {"name": "Changed", "shelly_name": "Disconnected"},
                    )
                except ValueError:
                    pass
                else:
                    raise AssertionError("Disconnected child accepted a rename")
                assert registry.async_get(device.id).name_by_user == "Bathroom Matter"
                await compatibility.refresh()
                await until(lambda: entries.async_get(update).device_id == device.id)
                await compatibility.connect(trv_key)
                await compatibility.refresh()
                await until(
                    lambda: entries.async_get(update).device_id == climate.device_id
                )
                assert compatibility.ports[identity] == port
                assert len(hass.config_entries.async_entries("shelly")) == 2

                # Upgrade the receiver while keeping the stock Shelly entry and renamed device.
                node.update_attribute("0/40/9", 10)
                calibration.append(
                    {"0": 0x800B, "1": "Install TRV 1.5.2", "3": 11, "4": 1}
                )
                manager = hass.data[DOMAIN]
                manager.diagnostics.clear()
                await compatibility.refresh()

                assert compatibility.rows[identity]["trv_update_build"] == target_build

                def stock_update():
                    return next(
                        (
                            e.entity_id
                            for e in er.async_entries_for_device(
                                entries, climate.device_id
                            )
                            if e.platform == "shelly"
                            and e.domain == "update"
                            and hass.states.is_state(e.entity_id, "on")
                        ),
                        None,
                    )

                await until(stock_update, timeout=85)
                stock = stock_update()
                assert hass.states.get(stock).attributes["supported_features"] & 1
                assert hass.states.get(stock).attributes["latest_version"] == "v1.5.2"
                await compatibility.refresh()
                assert hass.states.is_state(update, "unavailable")
                assert hass.states.is_state(other_update, "on")
                # The catalogue changed after the offer. Reject before touching the board.
                fetch_catalogue.return_value = "20261203-090000/v1.5.3@12345678"
                from homeassistant.exceptions import HomeAssistantError

                try:
                    await hass.services.async_call(
                        "update", "install", {"entity_id": stock}, blocking=True
                    )
                except HomeAssistantError:
                    pass
                else:
                    raise AssertionError("Mismatched offer was accepted")
                assert not ota_attempts
                fetch_catalogue.return_value = target_build
                task = asyncio.create_task(
                    hass.services.async_call(
                        "update", "install", {"entity_id": stock}, blocking=True
                    )
                )
                await until(
                    lambda: (
                        hass.states.get(stock).attributes.get("update_percentage") == 75
                    )
                )
                assert (
                    hass.states.get(stock).attributes["installed_version"] == "v1.5.0"
                )
                ota_state = 6
                attrs["11/57/10"] = target_build
                node.update_attribute("11/57/10", target_build)
                await compatibility.refresh()
                await task
                await until(lambda: hass.states.is_state(stock, "off"))
                assert ota_attempts == [0x800B]
                image_check.assert_awaited_once()
                assert (
                    hass.states.get(stock).attributes["installed_version"] == "v1.5.2"
                )
                assert hass.states.is_state(other_update, "on")
                # The unchanged pilot has one image. A later model release can be
                # discovered even though its bytes cannot be installed by this receiver.
                fetch_catalogue.return_value = "20261203-090000/v1.5.3@12345678"
                offer = await compatibility.endpoints[identity].rpc(
                    "BluTrv.CheckForUpdates", {}
                )
                assert offer == {"fw_id": None}
                await compatibility.refresh()
                await until(lambda: hass.states.is_state(update, "on"))
                assert hass.states.get(update).attributes["latest_version"] == "1.5.3"
                assert compatibility.rows[identity]["trv_update_build"] == target_build
                assert ota_attempts == [0x800B]
                image_check.assert_awaited_once()
                # The runtime receiver stages the next release without recreating the Shelly device.
                node.update_attribute("0/40/9", 12)
                staging_phase = "downloading"
                manager.diagnostics.clear()
                await compatibility.refresh()
                assert not compatibility.rows[identity]["trv_update_build"]
                staging_phase = "ready"
                ota_target = fetch_catalogue.return_value
                ota_state = 0
                calibration[-1] = {
                    "0": runtime_action,
                    "1": "Install TRV 1.5.3",
                    "3": 11,
                    "4": 4,
                }
                manager.diagnostics.clear()
                await compatibility.refresh()
                await until(
                    lambda: (
                        hass.states.is_state(stock, "on")
                        and hass.states.get(stock).attributes["latest_version"]
                        == "v1.5.3"
                    )
                )
                assert ota_attempts == [0x800B]
                task = asyncio.create_task(
                    hass.services.async_call(
                        "update", "install", {"entity_id": stock}, blocking=True
                    )
                )
                await until(
                    lambda: (
                        hass.states.get(stock).attributes.get("update_percentage") == 75
                    )
                )
                assert missed_reads == ["progress"]
                assert ota_attempts == [0x800B, runtime_action]
                ota_state = 6
                attrs["11/57/10"] = ota_target
                node.update_attribute("11/57/10", ota_target)
                await compatibility.refresh()
                await task
                await until(lambda: hass.states.is_state(stock, "off"))
                assert (
                    hass.states.get(stock).attributes["installed_version"] == "v1.5.3"
                )
                assert image_check.await_count == 2
                assert missed_reads == ["progress", "version"]
                checked = await manager.command("releases", trv_key, {})
                assert checked["verified_digest"] == "cd" * 32
                assert ota_attempts == [0x800B, runtime_action]
                # Upgrade only after the stock updater tests. Older builds must
                # not advertise a v3 receiver or trigger a Shelly entry reload.
                node.update_attribute("0/40/9", 17)
                valve_diagnostic = "0c01e000e00010000"
                await check_position(12)
                assert (
                    compatibility.rows[identity]["position_receipt"]["stage"]
                    == "position mismatch"
                )
                valve_diagnostic = "ff000000d0017ffff"
                await check_position(None)
                valve_diagnostic = (
                    "00000000f00000000"  # expired 0% even with a successful command
                )
                await check_position(None)
                valve_diagnostic = "0001e000f00000000"
                await check_position(0)
                with patch.object(
                    client, "send_device_command", AsyncMock(side_effect=TimeoutError)
                ):
                    await check_position(None)
                await check_position(0)
                # Delayed subscription event invalidates the earlier read until rechecked.
                node.update_attribute("11/129/6", 12)
                assert (
                    manager.snapshot()["bridges"][0]["radiators"][0]["position"] is None
                )
                await check_position(0)
                node.update_attribute("11/129/6", 0)
                await check_position(0)
                assert len(commands) == 3
                await compatibility.invalidate_closed(trv_key)
                assert compatibility.rows[identity]["position"] is None
                await check_position(0)
                # Withhold the zero during motion. Only the matching Close
                # may reach the S3's in-flight operation through stock RPC.
                for field, value in ((4, 2), (5, 0), (6, None), (7, 0)):
                    node.update_attribute(f"11/129/{field}", value)
                valve_diagnostic = "ff00000000000ffff"
                await check_position(None)
                api = compatibility.endpoints[identity]
                args = {
                    "id": 200,
                    "method": "Trv.SetPosition",
                    "params": {"id": 0, "pos": 15},
                }
                try:
                    await api.rpc("BluTRV.Call", args)
                except ValueError:
                    pass
                else:
                    raise AssertionError("Opening while a Close is pending")
                args["params"]["pos"] = 0
                hass.services.async_register("valve", "close_valve", write)
                await api.rpc("BluTRV.Call", args)
                assert commands[-1][0] == "close_valve" and len(commands) == 4
                assert compatibility.rows[identity]["position"] is None
                # Build 18 withdraws an uncertain level after a command failure,
                # but the enrolled TRV and its independent climate stay online.
                node.update_attribute("0/40/9", 18)
                for field in (4, 5, 6, 7):
                    node.update_attribute(f"11/129/{field}", None)
                valve_diagnostic = "ff000000d00170000"
                await check_position(None)
                assert hass.states.is_state(climate.entity_id, "heat")
                assert not compatibility.rows[identity]["valve_only_ready"]
                for field, value in ((4, 1), (6, 12)):
                    node.update_attribute(f"11/129/{field}", value)
                valve_diagnostic = "0c01e000d00170000"
                await check_position(12)
                # A real outage still takes both entities offline. The stock
                # connection returns promptly without waiting for its 60s poll.
                node.update_attribute("11/57/17", False)
                await compatibility.refresh()
                await until(
                    lambda: hass.states.is_state(climate.entity_id, "unavailable")
                )
                assert hass.states.is_state(number.entity_id, "unavailable")
                node.update_attribute("11/57/17", True)
                await compatibility.refresh()
                await until(
                    lambda: hass.states.is_state(climate.entity_id, "heat"), timeout=15
                )
                await check_position(12)
                assert len(commands) == 4
                print(
                    "Stock Shelly update entity on renamed TRV: install, progress, build readback, mismatched catalogue and second enrollment passed."
                )
                print(
                    "Stock HA Shelly config flow, real RPC transport, Shelly climate and number, BT adapter selection and 20%/Close, opening and closure alerts, confirmed feedback, unavailable state and persistent identity passed."
                )
        finally:
            await compatibility.stop()
            await hass.async_stop()


if __name__ == "__main__":
    import logging

    logging.basicConfig(level=logging.INFO)
    asyncio.run(test())
