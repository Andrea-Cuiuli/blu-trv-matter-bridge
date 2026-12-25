# SPDX-License-Identifier: Apache-2.0
"""Home Assistant registry and Matter controller operations for this bridge."""

import asyncio
import logging
from contextlib import suppress
from datetime import timedelta
from time import monotonic, time_ns

from aiohttp import ClientError
from chip.clusters.Objects import Actions, DiagnosticLogs, TimeSynchronization
from chip.clusters.Types import NullValue
from homeassistant.components.matter.helpers import get_device_id, get_matter
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from matter_server.client.exceptions import MatterClientException
from matter_server.common.errors import MatterError
from matter_server.common.models import UpdateSource

from . import local_staging, trv_update
from .bindings import Sources, read_list, room_target
from .discovery import (
    PAIR_ACTIONS,
    PRODUCT,
    endpoint_uid,
    pairing_modes,
    physical,
    read_inventory,
)
from .maintenance import has_calibration, parse_log
from .releases import firmware_version, read_catalogue

DOMAIN = "blu_trv_bridge"
DEVICE_ERRORS = (
    MatterError,
    MatterClientException,
    ValueError,
    TimeoutError,
    OSError,
    ClientError,
)


def scale(value, denominator):
    return value / denominator if isinstance(value, (int, float)) else None


class Manager:
    def __init__(self, hass, entry):
        self.hass = hass
        self.trv_catalogue = DataUpdateCoordinator(
            hass,
            logging.getLogger(__name__),
            config_entry=entry,
            name="Shelly BLU TRV firmware catalogue",
            update_interval=timedelta(hours=12),
            update_method=self.read_trv_release,
            always_update=False,
        )
        self.lock = asyncio.Lock()
        self.store = Store(hass, 1, DOMAIN)
        self.ledger = {}
        self.interviewed = {}
        self.inventories = {}
        self.discovery_attempted = {}
        self.diagnostics = {}
        self.valve_reports = {}
        self.installing = set()
        self.trv_updates = {}
        self.entry = entry
        self.staging_tasks = {}
        self.staging_retry = {}
        self.staging_errors = {}
        self.compatibility = None

    async def read_trv_release(self):
        try:
            return await read_catalogue(async_get_clientsession(self.hass))
        except (ValueError, ClientError, TimeoutError) as exc:
            raise UpdateFailed(
                "Could not read the Shelly TRV firmware catalogue."
            ) from exc

    async def load(self):
        self.ledger = await self.store.async_load() or {}

    @property
    def client(self):
        try:
            return get_matter(self.hass).matter_client
        except (KeyError, IndexError, AttributeError) as ex:
            raise ValueError(
                "Start the Home Assistant Matter integration first."
            ) from ex

    def source_manager(self):
        fabric = str(self.client.server_info.compressed_fabric_id)

        async def save():
            await self.store.async_save(self.ledger)

        return Sources(self.client, self.ledger.setdefault(fabric, []), save)

    async def retry_cleanup(self, _now):
        async with self.lock:
            try:
                nodes = self.client.get_nodes()
            except ValueError:
                return
            for node in nodes:
                if (
                    node.available
                    and node.node_data.attributes.get("0/40/3") == PRODUCT
                ):
                    with suppress(Exception):
                        await self.source_manager().cleanup(node.node_id)

    def registry_device(self, node, ep):
        adapter = get_matter(self.hass)
        ident = get_device_id(adapter.matter_client.server_info, node.endpoints[ep])
        return dr.async_get(self.hass).async_get_device_by_identifier(
            ("matter", f"deviceid_{ident}"), adapter.config_entry.entry_id
        )

    def metadata(self, node, ep, fallback):
        device = self.registry_device(node, ep) if ep in node.endpoints else None
        return {
            "name": (device.name_by_user or device.name or fallback)
            if device
            else fallback,
            "area": device.area_id if device else None,
            "device": device.id if device else None,
        }

    def update_device_names(self, key, device, data):
        """Validate all edits before changing either HA device."""

        def name(field):
            value = data[field]
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= 80:
                raise ValueError("Enter a device name between 1 and 80 characters.")
            return value.strip()

        registry = dr.async_get(self.hass)
        changes = {}
        if "name" in data:
            changes["name_by_user"] = name("name")
        if "area" in data:
            area = data["area"]
            if area not in ("", None) and (
                not isinstance(area, str)
                or not ar.async_get(self.hass).async_get_area(area)
            ):
                raise ValueError("Choose an existing room.")
            changes["area_id"] = area or None
        compatible_device = None
        if "shelly_name" in data:
            compatible_name = name("shelly_name")
            compatible_device = self.compatibility.trv_device(
                self.compatibility.identity(key)
            )
            if compatible_device is None:
                raise ValueError("Connect this TRV to the Shelly integration first.")
        if changes:
            registry.async_update_device(device.id, **changes)
        if compatible_device:
            registry.async_update_device(
                compatible_device.id, name_by_user=compatible_name
            )

    @staticmethod
    def reported(node, attrs, ep, cluster, attribute):
        path = f"{ep}/{cluster}/{attribute}"
        endpoint = node.endpoints.get(ep)
        if path in node.node_data.attributes and endpoint is not None:
            # Subscriptions update the typed endpoint in matter-python-client.
            value = endpoint.get_attribute_value(cluster, attribute)
            return None if value is NullValue else value
        return attrs.get(path)

    def valve_only_ready(self, node, ep, uid, *, repeat_close=False):
        """Require live subscriptions for writes, including after a partial interview."""
        endpoint = node.endpoints.get(ep)
        if (
            not self.client.connection.connected
            or not node.available
            or endpoint is None
        ):
            return False
        if any(
            f"{ep}/{path}" not in node.node_data.attributes
            for path in ("57/17", "129/6", "513/28")
        ):
            return False
        opening = endpoint.get_attribute_value(129, 6)
        return (
            endpoint.get_attribute_value(57, 17) is True
            and endpoint.get_attribute_value(513, 28) == 0
            and (
                (type(opening) is int and 0 <= opening <= 100)
                or (repeat_close and self.closing(node, ep))
            )
            and uid is not None
            and self.reported(node, self.inventory(node), ep, 57, 18) == uid
        )

    def closing(self, node, ep):
        attrs = self.inventory(node)
        # Build 17 can accept a duplicate without enqueuing a second BLE write.
        return (
            self.reported(node, attrs, 0, 40, 9) >= 17
            and self.reported(node, attrs, ep, 129, 4) == 2
            and self.reported(node, attrs, ep, 129, 5) == 0
            and self.reported(node, attrs, ep, 129, 7) == 0
        )

    def ota_record(self, node):
        key = f"ota/{self.client.server_info.compressed_fabric_id}/{node.node_id}"
        return self.ledger.setdefault(key, {})

    async def read_ota_identity(self, node):
        # A previous interview can describe a different OTA slot after a reboot.
        if not node.available or not self.client.connection.connected:
            raise ValueError("The bridge is offline. Retry when it is reachable.")
        paths = ["0/40/2", "0/40/4", "0/40/9"]
        values = await self.client.read_attribute(node.node_id, paths)
        if not isinstance(values, dict) or any(
            type(values.get(path)) is not int or not 0 <= values[path] <= maximum
            for path, maximum in zip(paths, (0xFFFF, 0xFFFF, 0xFFFFFFFF), strict=True)
        ):
            raise ValueError(
                "Could not read the S3 vendor, product and running build from the bridge."
            )
        return values[paths[0]], values[paths[1]], values[paths[2]]

    async def import_image(self, node, image):
        from .ota import validate

        vendor, product, running = await self.read_ota_identity(node)
        info = validate(image, vendor, product, running)
        await self.client.upload_ota_file(bytes(image))
        self.ota_record(node)["imported"] = info
        await self.store.async_save(self.ledger)
        return info

    def inventory(self, node):
        # Interview replacements invalidate side reads from the previous snapshot.
        saved = self.inventories.get(node.node_id)
        if (
            saved is None
            or saved[0] is not node.node_data
            or saved[2] != set(node.endpoints)
        ):
            return node.node_data.attributes
        return {**node.node_data.attributes, **saved[1]}

    @staticmethod
    def trv_endpoints(node, attrs):
        parts = attrs.get("1/29/3")
        candidates = parts if isinstance(parts, list) else node.endpoints
        return [
            ep
            for ep in candidates
            if (ep in node.endpoints or attrs is not node.node_data.attributes)
            and physical(attrs, ep)
        ]

    async def refresh_trvs(self, node, *, interview):
        if not node.available:
            raise ValueError("The bridge is offline. Refresh TRVs after it reconnects.")
        if interview:
            await self.client.interview_node(node.node_id)
        data = await read_inventory(self.client, node)
        self.inventories[node.node_id] = (node.node_data, data, set(node.endpoints))

    def diagnostic_key(self, node):
        return (self.client.server_info.compressed_fabric_id, node.node_id)

    def valve_signature(self, node):
        attrs = self.inventory(node)
        return tuple(
            (
                ep,
                endpoint_uid(attrs, ep),
                *(
                    self.reported(node, attrs, ep, c, a)
                    for c, a in (
                        (57, 17),
                        (57, 18),
                        (129, 4),
                        (129, 5),
                        (129, 6),
                        (129, 7),
                    )
                ),
            )
            for ep in self.trv_endpoints(node, attrs)
            if ep in node.endpoints
        )

    async def read_legacy_positions(self, node, signature):
        # Older S3 builds can publish an immediate echo during motion. Confirm
        # state, targets and identity together, even if a subscription missed a report.
        paths = [
            f"{ep}/{suffix}"
            for ep, uid, *_ in signature
            if uid
            for suffix in ("57/17", "57/18", "129/4", "129/5", "129/6", "129/7")
        ]
        if not paths:
            return {}
        async with asyncio.timeout(5):
            if getattr(self.client.server_info, "schema_version", 0) >= 14 and hasattr(
                self.client, "read"
            ):
                report = await self.client.read(node.node_id, attribute_paths=paths)
                values = report.attributes
            else:
                values = await self.client.read_attribute(node.node_id, paths)
        if not isinstance(values, dict):
            return {}
        levels = {}
        for ep, uid, *_ in signature:
            state = values.get(f"{ep}/129/4")
            level = values.get(f"{ep}/129/6")
            if (
                uid
                and values.get(f"{ep}/57/18") == uid
                and values.get(f"{ep}/57/17") is True
                and type(level) is int
                and 0 <= level <= 100
                and type(state) is int
                and state == int(level > 0)
                and values.get(f"{ep}/129/5", False) is None
                and values.get(f"{ep}/129/7", False) is None
            ):
                levels[ep, uid] = level
        return levels

    async def refresh_diagnostics(self, node):
        key = self.diagnostic_key(node)
        now = monotonic()
        if not (
            node.available
            and self.client.connection.connected
            and self.supports_maintenance(node)
        ):
            self.trv_updates.pop(key, None)
            self.diagnostics.pop(key, None)
            self.valve_reports.pop(key, None)
            return
        signature = self.valve_signature(node)
        previous = self.diagnostics.get(key)
        if (
            previous
            and previous[0] is node.node_data
            and now < previous[1]
            and self.valve_reports.get(key, (None,))[0] == signature
        ):
            return
        self.valve_reports[key] = (signature, {})
        pending = (
            node.node_data,
            now + 20,
            {},
        )
        self.diagnostics[key] = pending
        try:
            async with asyncio.timeout(6):
                result = await self.client.send_device_command(
                    node.node_id,
                    0,
                    DiagnosticLogs.Commands.RetrieveLogsRequest(
                        intent=DiagnosticLogs.Enums.IntentEnum.kEndUserSupport,
                        requestedProtocol=DiagnosticLogs.Enums.TransferProtocolEnum.kResponsePayload,
                    ),
                )
            rows = parse_log(result, now)
        except (TypeError, *DEVICE_ERRORS):
            rows = {}
        levels = {}
        if self.reported(node, node.node_data.attributes, 0, 40, 9) < 17:
            with suppress(TypeError, *DEVICE_ERRORS):
                levels = await self.read_legacy_positions(node, signature)
        staging = trv_update.Staging(None, None, {})
        if self.reported(node, node.node_data.attributes, 0, 40, 9) >= 10:
            try:
                staging = await trv_update.receipts(self.client, node)
                if staging.phase == "clock":
                    async with asyncio.timeout(6):
                        await self.client.send_device_command(
                            node.node_id,
                            0,
                            TimeSynchronization.Commands.SetUTCTime(
                                UTCTime=time_ns() // 1000 - 946684800000000,
                                granularity=TimeSynchronization.Enums.GranularityEnum.kMillisecondsGranularity,
                            ),
                        )
            except (TypeError, *DEVICE_ERRORS):
                pass
        if self.diagnostics.get(key) is pending:
            if (
                not node.available
                or not self.client.connection.connected
                or node.node_data is not pending[0]
                or key != self.diagnostic_key(node)
                or signature != self.valve_signature(node)
            ):
                self.diagnostics.pop(key, None)
                self.valve_reports.pop(key, None)
                return
            self.valve_reports[key] = (signature, levels)
            self.trv_updates[key] = (node.node_data, staging)
            self.diagnostics[key] = (node.node_data, now + 20, rows)
            self.schedule_local_staging(node, key, staging)

    def schedule_local_staging(self, node, key, staging):
        build = self.trv_catalogue.data
        version = self.reported(node, node.node_data.attributes, 0, 40, 9)
        if (
            not isinstance(version, int)
            or version < 15
            or not staging.phase
            or not self.trv_catalogue.last_update_success
            or not firmware_version(build)
        ):
            return
        if staging.phase == "ready" and staging.build == build:
            self.staging_errors.pop(key, None)
            return
        if (
            key in self.staging_tasks
            or key in self.installing
            or monotonic() < self.staging_retry.get(key, 0)
            or staging.phase
            in (
                "resolving",
                "catalogue",
                "downloading",
                "local_wait",
                "local_receiving",
                "local_verify",
            )
        ):
            return
        attrs = self.inventory(node)
        if not any(
            self.reported(node, attrs, ep, 57, 17) is True
            for ep in self.trv_endpoints(node, attrs)
        ):
            return
        self.staging_tasks[key] = self.entry.async_create_background_task(
            self.hass,
            self.stage_locally(node, key, build),
            "Stage Shelly TRV firmware over local IPv6",
        )

    async def stage_locally(self, node, key, build):
        self.staging_errors.pop(key, None)
        try:
            async with asyncio.timeout(2000):
                await local_staging.stage(self, key, node, build)
        except local_staging.LocalDeliveryError as exc:
            self.staging_errors[key] = f"{exc} Retrying in five minutes."
        except (*DEVICE_ERRORS, EOFError) as exc:
            self.staging_errors[key] = "Local staging will retry in five minutes."
            logging.getLogger(__name__).debug("Local TRV staging failed: %s", exc)
        finally:
            self.staging_retry[key] = monotonic() + 300
            self.staging_tasks.pop(key, None)

    def supports_maintenance(self, node):
        version = self.reported(node, node.node_data.attributes, 0, 40, 9)
        return isinstance(version, int) and version >= 9

    async def discover_existing(self):
        for node in self.client.get_nodes():
            if node.node_data.attributes.get("0/40/3") != PRODUCT:
                continue
            await self.refresh_diagnostics(node)
            if not node.available:
                continue
            if self.discovery_attempted.get(node.node_id) is node.node_data:
                continue
            self.discovery_attempted[node.node_id] = node.node_data
            attrs = node.node_data.attributes
            found = self.trv_endpoints(node, attrs)
            if not found or any(not endpoint_uid(attrs, ep) for ep in found):
                with suppress(*DEVICE_ERRORS):
                    await self.refresh_trvs(node, interview=False)

    def snapshot(self):
        bridges, rooms = [], []
        for n in self.client.get_nodes():
            a = n.node_data.attributes
            if a.get("0/40/3") != PRODUCT:
                for ep in n.endpoints:
                    if f"{ep}/1026/0" in a:
                        rooms.append(
                            dict(
                                self.metadata(
                                    n, ep, a.get("0/40/3") or "Temperature sensor"
                                ),
                                key=f"{n.node_id}/{ep}",
                                ep=ep,
                                available=n.available,
                                temperature=scale(a[f"{ep}/1026/0"], 100)
                                if n.available
                                else None,
                            )
                        )
                continue
            children = []
            a = self.inventory(n)
            signature, levels = self.valve_reports.get(
                self.diagnostic_key(n), (None, {})
            )
            confirmed = signature == self.valve_signature(n)
            for ep in self.trv_endpoints(n, a):

                def val(c, field, attrs=a, endpoint=ep, node=n):
                    return self.reported(node, attrs, endpoint, c, field)

                info = self.metadata(n, ep, val(57, 5) or "Shelly BLU TRV")
                state = n.available and val(57, 17) is True
                cached = self.diagnostics.get(self.diagnostic_key(n))
                diag = (
                    cached[2].get((ep, endpoint_uid(a, ep)))
                    if cached
                    and cached[0] is n.node_data
                    and n.available
                    and self.client.connection.connected
                    and monotonic() < cached[1] + 5
                    else None
                )
                opening = None
                valve = diag.valve if diag else None
                if (
                    state
                    and self.client.connection.connected
                    and val(57, 18) == endpoint_uid(a, ep)
                ):
                    if not self.supports_maintenance(n):
                        opening = val(129, 6)
                    elif (
                        confirmed
                        and cached
                        and cached[0] is n.node_data
                        and monotonic() < cached[1] + 5
                    ):
                        if valve is not None:
                            if monotonic() < valve.valid_until:
                                opening = valve.level
                        else:
                            opening = levels.get((ep, endpoint_uid(a, ep)))
                offers = self.trv_updates.get(self.diagnostic_key(n))
                offer = (
                    offers[1].rows.get((ep, endpoint_uid(a, ep)))
                    if offers and offers[0] is n.node_data
                    else None
                )
                updates = []
                if info["device"]:
                    for entry in er.async_entries_for_device(
                        er.async_get(self.hass), info["device"]
                    ):
                        entity = self.hass.states.get(entry.entity_id)
                        if (
                            entity
                            and entry.platform == "matter"
                            and entry.domain in {"climate", "valve", "sensor"}
                        ):
                            updates.append(entity.last_reported.isoformat())
                children.append(
                    dict(
                        info,
                        key=f"{n.node_id}/{ep}/{endpoint_uid(a, ep) or ''}",
                        identified=bool(endpoint_uid(a, ep)) and ep in n.endpoints,
                        available=state and self.client.connection.connected,
                        maintenance=self.supports_maintenance(n),
                        ble_poll={
                            "step": diag.poll[0],
                            "result": diag.poll[1],
                            "age": max(0, int(monotonic() - diag.poll[2])),
                        }
                        if diag and diag.poll
                        else None,
                        staging_phase=offers[1].phase
                        if offers and offers[0] is n.node_data
                        else None,
                        staging_error=self.staging_errors.get(self.diagnostic_key(n)),
                        staged_build=offers[1].build
                        if offers and offers[0] is n.node_data
                        else None,
                        trv_update_build=offer[0]
                        if offer and offers[1].phase in (None, "ready")
                        else None,
                        trv_update_action_ready=bool(offer and offer[4] != 0),
                        trv_update_state=offer[1].name if offer else None,
                        trv_update_percent=offer[2] if offer else None,
                        **(
                            diag.readings(monotonic())
                            if diag and state
                            else {
                                "calibrated": None,
                                "errors": None,
                                "rssi": None,
                                "calibration_request": None,
                            }
                        ),
                        valve_only_ready=opening is not None
                        and self.valve_only_ready(n, ep, endpoint_uid(a, ep)),
                        closing=bool(
                            state
                            and self.supports_maintenance(n)
                            and self.closing(n, ep)
                        ),
                        position=opening,
                        position_receipt={
                            "target": valve.target,
                            "stage": valve.stage,
                            "result": valve.result,
                        }
                        if valve and valve.stage != "none"
                        else None,
                        valve_settings={
                            "minimum": valve.minimum,
                            "boost": valve.boost,
                            "override": valve.override,
                        }
                        if valve and state and monotonic() < diag.health_until
                        else None,
                        temperature=scale(val(1026, 0), 100) if state else None,
                        battery=scale(val(47, 12), 2) if state else None,
                        mode=val(513, 28) if state else None,
                        fault=val(129, 9) if state else None,
                        setpoint=scale(val(513, 18), 100) if state else None,
                        regulator=scale(val(513, 0), 100) if state else None,
                        remote=val(513, 26)
                        if state and val(513, 0) is not None
                        else None,
                        firmware=val(57, 10),
                        last_report=max(updates, default=None),
                    )
                )
            if self.compatibility:
                for child in children:
                    self.compatibility.describe(child)
            bridges.append(
                dict(
                    self.metadata(n, 0, PRODUCT),
                    key=str(n.node_id),
                    available=n.available,
                    firmware=self.reported(n, a, 0, 40, 10),
                    version=self.reported(n, a, 0, 40, 9),
                    ota_state=self.reported(n, a, 0, 42, 2),
                    progress=self.reported(n, a, 0, 42, 3),
                    requested=self.ota_record(n).get("requested"),
                    pairing_modes=pairing_modes(a.get("1/37/0")),
                    radiators=children,
                )
            )
        areas = {
            area.id: area.name for area in ar.async_get(self.hass).async_list_areas()
        }
        return {"bridges": bridges, "sensors": rooms, "areas": areas}

    def bridge(self, key):
        for n in self.client.get_nodes():
            if (
                str(n.node_id) == key
                and n.node_data.attributes.get("0/40/3") == PRODUCT
            ):
                return n
        raise ValueError("Bridge no longer belongs to this fabric.")

    def trv(self, key):
        bid, endpoint, uid = key.split("/", 2)
        n = self.bridge(bid)
        ep = int(endpoint)
        a = self.inventory(n)
        if (
            not uid
            or ep not in n.endpoints
            or ep not in self.trv_endpoints(n, a)
            or endpoint_uid(a, ep) != uid
        ):
            raise ValueError("TRV enrollment changed. Refresh the panel.")
        return n, ep

    async def command(
        self, action, key, data, *, valve_only_fabric=None, maintenance_fabric=None
    ):
        if action == "snapshot":
            await self.discover_existing()
            return self.snapshot()
        if action == "s3_update_status":
            from .ota import read_status

            node = self.bridge(key)
            if not node.available or not self.client.connection.connected:
                raise ValueError(
                    "The bridge is offline. Read the status once it reconnects."
                )
            return await read_status(self.client, node.node_id)
        if action == "shelly_connect":
            return await self.compatibility.connect(key)
        if action == "shelly_disconnect":
            return await self.compatibility.disconnect(key)
        if action == "releases":
            node, ep = self.trv(key)
            await self.trv_catalogue.async_refresh()
            if not self.trv_catalogue.last_update_success:
                raise ValueError("Could not read the Shelly TRV firmware catalogue.")
            build = self.trv_catalogue.data
            result = {"published": firmware_version(build), "build": build}
            if (
                self.reported(node, node.node_data.attributes, 0, 40, 9) >= 12
                and node.available
            ):
                stage = await trv_update.receipts(self.client, node)
                row = stage.rows.get((ep, key.rsplit("/", 1)[1]))
                if stage.phase == "ready" and row and row[0] == build:
                    await trv_update.verify_model_image(
                        async_get_clientsession(self.hass), build, row[3]
                    )
                    result["verified_digest"] = row[3]
            return result
        async with self.lock:
            if action == "interview":
                n = self.bridge(key)
                now = monotonic()
                interview = now - self.interviewed.get(key, -100) >= 30
                if interview:
                    self.interviewed[key] = now
                await self.refresh_trvs(n, interview=interview)
                return
            if action == "pair":
                n = self.bridge(key)
                mode = data.get("mode")
                if (
                    not isinstance(mode, str)
                    or mode not in PAIR_ACTIONS
                    or not n.available
                ):
                    raise ValueError("Choose an online bridge and a pairing mode.")
                path = "1/37/0"
                actions = await self.client.read_attribute(n.node_id, path)
                if mode not in pairing_modes(actions.get(path)):
                    raise ValueError(
                        "This S3 firmware does not advertise HA pairing. Update the S3 or use its BOOT button."
                    )
                await self.client.send_device_command(
                    n.node_id,
                    1,
                    Actions.Commands.InstantAction(actionID=PAIR_ACTIONS[mode][0]),
                )
                return
            if action in {"check", "install"}:
                n = self.bridge(key)
                vendor, product, running = await self.read_ota_identity(n)
                update = await self.client.check_node_update(n.node_id)
                if not update:
                    if action == "install":
                        raise ValueError("The selected update is no longer available.")
                    return None
                if (
                    update.vid != vendor
                    or update.pid != product
                    or update.software_version <= running
                ):
                    raise ValueError(
                        "Update identity or version does not match this bridge."
                    )
                if action == "install":
                    if data.get("version") != update.software_version:
                        raise ValueError("Available update changed. Check again.")
                    receipt = {
                        "version": update.software_version,
                        "name": update.software_version_string,
                    }
                    if (
                        update.update_source != UpdateSource.LOCAL
                        or self.ota_record(n).get("imported") != receipt
                    ):
                        raise ValueError(
                            "Import the project's S3 OTA image before installing this version."
                        )
                    await self.client.update_node(n.node_id, update.software_version)
                    self.ota_record(n)["requested"] = receipt
                    await self.store.async_save(self.ledger)
                return {
                    "version": update.software_version,
                    "name": update.software_version_string,
                }
            node, ep = self.trv(key)
            if valve_only_fabric is not None and (
                str(self.client.server_info.compressed_fabric_id) != valve_only_fabric
                or not self.valve_only_ready(
                    node,
                    ep,
                    key.split("/", 2)[2],
                    repeat_close=action == "position" and data.get("value") == 0,
                )
            ):
                raise ValueError(
                    "Valve-only mode and confirmed opening required on the original fabric."
                )
            if action in {"calibrate", "regulator", "regulated_target"}:
                if not (
                    self.supports_maintenance(node)
                    and self.client.connection.connected
                    and node.available
                ):
                    raise ValueError(
                        "Maintenance requires an online bridge running S3 0.5.0 or later."
                    )
                if (
                    maintenance_fabric is not None
                    and str(self.client.server_info.compressed_fabric_id)
                    != maintenance_fabric
                ):
                    raise ValueError("The TRV has moved to another fabric.")
                uid_path, reachable, mode = (
                    f"{ep}/{suffix}" for suffix in ("57/18", "57/17", "513/28")
                )
                paths = [uid_path, reachable, mode]
                if action == "calibrate":
                    paths += ["1/37/0", "1/37/1"]
                live = await self.client.read_attribute(node.node_id, paths)
                if (
                    live.get(uid_path) != key.split("/", 2)[2]
                    or live.get(reachable) is not True
                ):
                    raise ValueError("Could not confirm the current TRV enrollment.")
                if action == "calibrate":
                    if not has_calibration(live.get("1/37/0"), live.get("1/37/1"), ep):
                        raise ValueError(
                            "The bridge has no calibration action for this TRV."
                        )
                    await self.client.send_device_command(
                        node.node_id, 1, Actions.Commands.InstantAction(actionID=ep)
                    )
                    self.diagnostics.pop(self.diagnostic_key(node), None)
                    return
                if action == "regulator":
                    enable = data.get("enable")
                    if type(enable) is not bool:
                        raise ValueError("Choose valve only or TRV regulation.")
                    result = await self.client.write_attribute(
                        node.node_id, mode, 4 if enable else 0
                    )
                    path = {"EndpointId": ep, "ClusterId": 513, "AttributeId": 28}
                    if not (
                        isinstance(result, list)
                        and len(result) == 1
                        and isinstance(result[0], dict)
                        and result[0].get("Status") == 0
                        and result[0].get("Path") == path
                    ):
                        raise ValueError(
                            "The bridge did not accept the regulator change."
                        )
                    return
                if live.get(mode) != 4:
                    raise ValueError(
                        "TRV regulation is required for a Shelly climate target."
                    )
                action = "setpoint"
            if action in {"source", "assign"}:
                if action == "assign":
                    sensor = data["sensor"]
                    if sensor and sensor not in {
                        item["key"] for item in self.snapshot()["sensors"]
                    }:
                        raise ValueError(
                            "Choose an interviewed Matter temperature sensor."
                        )
                    manager = self.source_manager()
                    try:
                        await manager.assign(
                            node.node_id,
                            ep,
                            tuple(map(int, sensor.split("/"))) if sensor else None,
                        )
                    except Exception:
                        with suppress(Exception):
                            await manager.cleanup(node.node_id)
                        raise
                    cleanup_pending = False
                    try:
                        await manager.cleanup(node.node_id)
                    except DEVICE_ERRORS:
                        cleanup_pending = True
                rows = await read_list(self.client, node.node_id, ep)
                targets = [
                    f"{r['node']}/{r['endpoint']}" for r in rows if room_target(r)
                ]
                return (
                    {"targets": targets, "cleanup_pending": cleanup_pending}
                    if action == "assign"
                    else targets
                )
            device = self.registry_device(node, ep)
            if device is None:
                raise ValueError(
                    "Re-interview the parent device in Home Assistant first."
                )
            if action == "name":
                self.update_device_names(key, device, data)
                return
            if (
                not node.available
                or self.reported(node, self.inventory(node), ep, 57, 17) is not True
            ):
                raise ValueError("TRV is unavailable.")
            domain = {"position": "valve", "setpoint": "climate"}[action]
            entities = [
                e.entity_id
                for e in er.async_entries_for_device(er.async_get(self.hass), device.id)
                if e.platform == "matter" and e.domain == domain and not e.disabled
            ]
            if len(entities) != 1:
                raise ValueError("Open the HA device to choose its control.")
            value = data["value"]
            if domain == "valve":
                if type(value) is not int or not 0 <= value <= 100:
                    raise ValueError("Position must be an integer from 0 to 100.")
                service, args = (
                    ("set_valve_position", {"position": value})
                    if value
                    else ("close_valve", {})
                )
            else:
                attrs = node.node_data.attributes
                low, high = (attrs.get(f"{ep}/513/{i}") for i in (21, 22))
                if (
                    type(value) not in (int, float)
                    or low is None
                    or high is None
                    or not low <= value * 100 <= high
                ):
                    raise ValueError("Setpoint outside the TRV's confirmed limits.")
                # HA climate.set_temperature accepts the installation's display unit.
                from homeassistant.util.unit_conversion import TemperatureConverter

                temp = TemperatureConverter.convert(
                    value, "°C", self.hass.config.units.temperature_unit
                )
                service, args = "set_temperature", {"temperature": temp}
            if domain == "valve" and not value and self.compatibility:
                self.compatibility.track_position(key, value, device)
            if domain == "valve" and value and self.compatibility:
                await self.compatibility.invalidate_closed(key)
            try:
                await self.hass.services.async_call(
                    domain, service, dict(entity_id=entities[0], **args), blocking=True
                )
                if domain == "valve" and value and self.compatibility:
                    self.compatibility.track_position(key, value, device)
            finally:
                if domain == "valve":
                    # Invalidate even on an ambiguous transport failure. Never retry a write.
                    self.diagnostics.pop(self.diagnostic_key(node), None)
