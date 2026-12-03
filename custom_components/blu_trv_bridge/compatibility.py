# SPDX-License-Identifier: Apache-2.0
"""Manage stable, local-only Shelly endpoints and confirmed number readings."""

import asyncio
from datetime import timedelta
from ipaddress import IPv4Address

from homeassistant.config_entries import SOURCE_ZEROCONF, ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.helpers.storage import Store

from .shelly_rpc import HOST, ShellyEndpoint, reachable

UPDATED = "blu_trv_bridge_compatibility_updated"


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

    def describe(self, row):
        identity = self.identity(row["key"])
        row["shelly_port"] = self.ports.get(identity)
        endpoint = self.endpoints.get(identity)
        if not endpoint:
            return
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(
            "shelly", endpoint.mac
        )
        if entry and (
            device := dr.async_get(self.hass).async_get_device_by_identifier(
                ("shelly", endpoint.addr), entry.entry_id
            )
        ):
            row["shelly_device"] = device.id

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
                    await endpoint.notify(rows.get(identity))

    async def write(self, identity, percent):
        fabric, key = identity.split("/", 1)
        await self.manager.command(
            "position", key, {"value": percent}, valve_only_fabric=fabric
        )

    async def maintenance(self, identity, action, data):
        fabric, key = identity.split("/", 1)
        await self.manager.command(action, key, data, maintenance_fabric=fabric)

    async def listen(self, identity, port):
        endpoint = ShellyEndpoint(
            identity,
            lambda: self.rows.get(identity),
            lambda value: self.write(identity, value),
            lambda action, data: self.maintenance(identity, action, data),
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
