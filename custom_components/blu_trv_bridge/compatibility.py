# SPDX-License-Identifier: Apache-2.0
"""Manage stable, local-only Shelly endpoints and confirmed number readings."""

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from ipaddress import IPv4Address
from time import monotonic

from homeassistant.components import persistent_notification
from homeassistant.config_entries import SOURCE_ZEROCONF, ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.helpers.storage import Store

from . import trv_update
from .shelly_rpc import HOST, ShellyEndpoint, reachable

UPDATED = "blu_trv_bridge_compatibility_updated"


@dataclass
class PositionWatch:
    opening: bool
    deadline: float
    title: str
    notification: str
    alerted: bool = False


class Compatibility:
    def __init__(self, manager):
        self.manager = manager
        self.hass = manager.hass
        self.store = Store(self.hass, 1, "blu_trv_bridge.shelly_endpoints")
        self.ports = {}
        self.endpoints = {}
        self.rows = {}
        self.lock = asyncio.Lock()
        self.unsubscribe = None
        self.closed = False
        self.update_discovery = set()
        self.stock_builds = {}
        self.position_watches = {}

    def track_position(self, key, target, device):
        identity = self.identity(key)
        opening = target > 0
        watch = self.position_watches.get(identity)
        # BT may repeat or vary a positive demand while feedback stays at zero.
        # Only a change of direction starts a new deadline.
        if watch and watch.opening == opening:
            return
        self.end_watch(identity)
        direction = "open" if opening else "close"
        self.position_watches[identity] = PositionWatch(
            opening,
            monotonic() + 60,
            device.name_by_user or device.name or "TRV",
            f"blu_trv_bridge_{direction}_{device.id}",
        )

    def end_watch(self, identity):
        watch = self.position_watches.pop(identity, None)
        if watch and watch.alerted:
            persistent_notification.async_dismiss(self.hass, watch.notification)

    async def invalidate_closed(self, key):
        # A previous zero cannot authorize heating while an Open is in flight.
        identity = self.identity(key)
        row = self.rows.get(identity)
        if row and row.get("position") == 0:
            row.update(position=None, valve_only_ready=False)
            async_dispatcher_send(self.hass, UPDATED)
            if endpoint := self.endpoints.get(identity):
                await endpoint.notify(row)

    def check_positions(self, rows):
        for identity, watch in list(self.position_watches.items()):
            row = rows.get(identity) or {}
            position = row.get("position")
            valid = row.get("available") and type(position) is int and 0 <= position <= 100
            if valid and (position > 0) == watch.opening:
                self.end_watch(identity)
            elif not watch.alerted and monotonic() >= watch.deadline:
                reading = f"{position}%" if valid else "unknown"
                if watch.opening:
                    title = "Opening unconfirmed"
                    message = (
                        f"No positive opening confirmed for a minute. Reported opening is {reading}. "
                        "This room may stay cold even if other rooms are heating. Check BLU TRV "
                        "Bridge for the last valve request, Bluetooth poll, regulation and faults. "
                        "Check thermostat demand and keep heating safety controls enabled."
                    )
                else:
                    title = "Closure unconfirmed"
                    message = (
                        f"Closure has been unconfirmed for a minute. Reported opening is {reading}. "
                        "This may block heating in a shared zone. Check BLU TRV Bridge for the "
                        "last valve request, Bluetooth poll, battery and faults. If the TRV is "
                        "in valve-only mode and should be closed, check its dial for 000 and "
                        "verify 0% in HA. Keep heating safety controls enabled."
                    )
                persistent_notification.async_create(
                    self.hass, message, f"{watch.title} · {title}", watch.notification
                )
                watch.alerted = True

    async def start(self):
        self.ports = await self.store.async_load() or {}
        await self.refresh()
        self.unsubscribe = async_track_time_interval(
            self.hass, self.refresh, timedelta(seconds=5)
        )

    async def stop(self):
        self.closed = True
        if self.unsubscribe:
            self.unsubscribe()
            self.unsubscribe = None
        async with self.lock:
            for endpoint in self.endpoints.values():
                await endpoint.stop()
            self.endpoints.clear()

    def identity(self, key):
        return f"{self.manager.client.server_info.compressed_fabric_id}/{key}"

    def trv_device(self, identity):
        endpoint = self.endpoints.get(identity)
        if not endpoint:
            return None
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(
            "shelly", endpoint.mac
        )
        if not entry:
            return None
        return dr.async_get(self.hass).async_get_device_by_identifier(
            ("shelly", endpoint.addr), entry.entry_id
        )

    def describe(self, row):
        identity = self.identity(row["key"])
        row["shelly_port"] = self.ports.get(identity)
        if device := self.trv_device(identity):
            row["shelly_device"] = device.id
            row["shelly_name"] = device.name_by_user or device.name
            if row.get("trv_update_build"):
                for entity in er.async_entries_for_device(
                    er.async_get(self.hass), device.id
                ):
                    if entity.domain == "update" and entity.platform == "shelly":
                        state = self.hass.states.get(entity.entity_id)
                        if state and state.state == "on":
                            row["shelly_update_version"] = state.attributes.get(
                                "latest_version"
                            )

    async def refresh(self, _now=None):
        async with self.lock:
            if self.closed:
                return
            try:
                await self.manager.discover_existing()
                snapshot = self.manager.snapshot()
                rows = {
                    self.identity(row["key"]): row
                    for bridge in snapshot["bridges"]
                    for row in bridge["radiators"]
                    if row["identified"] and row["device"]
                }
            except (ValueError, KeyError, AttributeError):
                rows = {}
            self.check_positions(rows)
            previous = self.rows
            if self.rows != rows:
                self.rows = rows
                async_dispatcher_send(self.hass, UPDATED)
            for identity, port in self.ports.items():
                endpoint = self.endpoints.get(identity)
                if endpoint is None and identity in rows:
                    try:
                        endpoint = await self.listen(identity, port)
                    except OSError:
                        # The persisted address may be temporarily busy at HA startup.
                        continue
                if endpoint:
                    row = rows.get(identity)
                    await endpoint.notify(row)
                    if reachable(row) and not reachable(previous.get(identity)):
                        self.reconnect_shelly(endpoint)
                    if row and row.get("trv_update_build") and row.get("shelly_device"):
                        self.discover_stock_update(identity, endpoint, row)

    def reconnect_shelly(self, endpoint):
        """Tell stock Shelly once when this enrolled loopback device returns."""
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(
            "shelly", endpoint.mac
        )
        if (
            entry is None
            or entry.state != ConfigEntryState.LOADED
            or entry.data.get("host") != HOST
            or entry.data.get("port") != endpoint.port
            or self.hass.is_stopping
        ):
            return
        coordinator = getattr(entry.runtime_data, "rpc", None)
        if coordinator is not None and not coordinator.device.connected:
            self.hass.async_create_task(coordinator.async_request_refresh())

    def discover_stock_update(self, identity, endpoint, row):
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(
            "shelly", endpoint.mac
        )
        if not entry or entry.state != ConfigEntryState.LOADED:
            return
        key = (identity, entry.entry_id)
        build = (row["trv_update_build"], row["trv_update_action_ready"])
        if self.stock_builds.get(key) != build:
            self.stock_builds[key] = build
            coordinator = getattr(entry.runtime_data, "rpc_blu_trv_update", None)
            if coordinator is not None:
                self.hass.async_create_task(coordinator.async_request_refresh())
        if key in self.update_discovery:
            return
        self.update_discovery.add(key)
        # A receiver upgrade can happen while its loopback client is disconnected.
        # Stock Shelly discovers new entity descriptions during entry setup.
        if not any(
            entity.domain == "update" and entity.platform == "shelly"
            for entity in er.async_entries_for_device(
                er.async_get(self.hass), row["shelly_device"]
            )
        ):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)

    async def write(self, identity, percent):
        fabric, key = identity.split("/", 1)
        await self.manager.command(
            "position", key, {"value": percent}, valve_only_fabric=fabric
        )

    async def maintenance(self, identity, action, data):
        fabric, key = identity.split("/", 1)
        await self.manager.command(action, key, data, maintenance_fabric=fabric)

    async def listen(self, identity, port):
        async def candidate():
            catalogue = self.manager.trv_catalogue
            row = self.rows.get(identity)
            if (
                not row
                or not row.get("trv_update_build")
                or not row.get("trv_update_action_ready")
            ):
                return None
            await catalogue.async_refresh()
            if (
                catalogue.last_update_success
                and row["trv_update_build"] == catalogue.data
                and trv_update.newer(catalogue.data, row["firmware"])
            ):
                return catalogue.data
            return None

        fabric, key = identity.split("/", 1)
        endpoint = ShellyEndpoint(
            identity,
            lambda: self.rows.get(identity),
            lambda value: self.write(identity, value),
            lambda action, data: self.maintenance(identity, action, data),
            candidate,
            lambda expected, report: trv_update.install(
                self.manager, fabric, key, expected, report
            ),
        )
        if not port:
            # An HA Shelly config entry can outlive stopping this listener.
            for entry in self.hass.config_entries.async_entries("shelly"):
                if (entry.unique_id or "").upper() == endpoint.mac and entry.data.get(
                    "host"
                ) == HOST:
                    port = entry.data["port"]
                    break
        await endpoint.start(port)
        self.endpoints[identity] = endpoint
        return endpoint

    async def connect(self, key):
        await self.refresh()
        identity = self.identity(key)
        async with self.lock:
            if self.closed or not reachable(self.rows.get(identity)):
                raise ValueError(
                    "Choose an identified, reachable TRV with a confirmed regulator mode."
                )
            endpoint = self.endpoints.get(identity)
            if endpoint is None:
                endpoint = await self.listen(identity, self.ports.get(identity, 0))
            if identity not in self.ports:
                try:
                    await self.store.async_save({**self.ports, identity: endpoint.port})
                except BaseException:
                    self.endpoints.pop(identity)
                    await endpoint.stop()
                    raise
                self.ports[identity] = endpoint.port
            # Send the same local discovery data a Shelly flow consumes, without
            # advertising a loopback address to machines elsewhere on the LAN.
            address = IPv4Address(HOST)
            service = ZeroconfServiceInfo(
                ip_address=address,
                ip_addresses=[address],
                port=endpoint.port,
                hostname=HOST,
                type="_shelly._tcp.local.",
                name=f"{endpoint.hostname}._shelly._tcp.local.",
                properties={"gen": "3"},
            )
        flow = self.hass.config_entries.flow
        result = await flow.async_init(
            "shelly", context={"source": SOURCE_ZEROCONF}, data=service
        )
        if result["type"] == "form" and result["step_id"] == "confirm_discovery":
            result = await flow.async_configure(result["flow_id"], {})
        if (
            result["type"] == "create_entry"
            and result["result"].state != ConfigEntryState.LOADED
        ):
            raise ValueError(
                "Shelly created the entry but could not load it. Check the Shelly integration."
            )
        if (
            result["type"] == "create_entry"
            or result.get("reason") == "already_configured"
        ):
            return {"port": endpoint.port}
        raise ValueError(
            f"Shelly setup: {result.get('reason') or result.get('step_id')}. "
            f"Use Add integration → Shelly at {HOST}, port {endpoint.port}."
        )

    async def disconnect(self, key):
        identity = self.identity(key)
        async with self.lock:
            if identity not in self.ports:
                return
            ports = dict(self.ports)
            del ports[identity]
            await self.store.async_save(ports)
            self.ports = ports
            if endpoint := self.endpoints.pop(identity, None):
                await endpoint.stop()
