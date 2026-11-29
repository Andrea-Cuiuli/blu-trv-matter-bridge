# SPDX-License-Identifier: Apache-2.0
"""Home Assistant registry and Matter controller operations for this bridge."""

import asyncio
import re
from contextlib import suppress
from time import monotonic

from aiohttp import ClientError
from homeassistant.components.matter.helpers import get_device_id, get_matter
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from matter_server.client.exceptions import MatterClientException
from matter_server.common.errors import MatterError
from matter_server.common.models import UpdateSource

from .bindings import Sources, read_list, room_target
from .releases import CHANGELOG, published_release

DOMAIN = "blu_trv_bridge"
PRODUCT = "BLU TRV Matter Bridge"
DEVICE_ERRORS = (
    MatterError,
    MatterClientException,
    ValueError,
    TimeoutError,
    OSError,
    ClientError,
)


def physical(attributes, ep):
    uid = attributes.get(f"{ep}/57/18")
    return (
        ep >= 10
        and isinstance(uid, str)
        and re.fullmatch("[a-f0-9]{32}", uid)
        and all(f"{ep}/{c}/65532" in attributes for c in (129, 513))
    )


def scale(value, denominator):
    return value / denominator if isinstance(value, (int, float)) else None


class Manager:
    def __init__(self, hass):
        self.hass = hass
        self.lock = asyncio.Lock()
        self.store = Store(hass, 1, DOMAIN)
        self.ledger = {}
        self.interviewed = {}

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
        ident = get_device_id(self.client.server_info, node.endpoints[ep])
        return dr.async_get(self.hass).async_get_device(
            identifiers={("matter", f"deviceid_{ident}")}
        )

    def metadata(self, node, ep, fallback):
        device = self.registry_device(node, ep)
        return {
            "name": (device.name_by_user or device.name or fallback)
            if device
            else fallback,
            "area": device.area_id if device else None,
            "device": device.id if device else None,
        }

    def ota_record(self, node):
        key = f"ota/{self.client.server_info.compressed_fabric_id}/{node.node_id}"
        return self.ledger.setdefault(key, {})

    async def import_image(self, node, image):
        from .ota import validate

        a = node.node_data.attributes
        info = validate(image, a["0/40/2"], a["0/40/4"], a["0/40/9"])
        await self.client.upload_ota_file(bytes(image))
        self.ota_record(node)["imported"] = info
        await self.store.async_save(self.ledger)
        return info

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
            for ep in n.endpoints:
                if not physical(a, ep):
                    continue

                def val(c, field, attrs=a, endpoint=ep):
                    return attrs.get(f"{endpoint}/{c}/{field}")

                info = self.metadata(n, ep, val(57, 5) or "Shelly BLU TRV")
                state = n.available and val(57, 17) is True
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
                        key=f"{n.node_id}/{ep}/{val(57, 18)}",
                        available=state,
                        position=val(129, 6) if state else None,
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
            bridges.append(
                dict(
                    self.metadata(n, 0, PRODUCT),
                    key=str(n.node_id),
                    available=n.available,
                    firmware=a.get("0/40/10"),
                    version=a.get("0/40/9"),
                    ota_state=a.get("0/42/2"),
                    progress=a.get("0/42/3"),
                    requested=self.ota_record(n).get("requested"),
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

    def radiator(self, key):
        bid, endpoint, uid = key.split("/")
        n = self.bridge(bid)
        ep = int(endpoint)
        a = n.node_data.attributes
        if ep not in n.endpoints or not physical(a, ep) or a[f"{ep}/57/18"] != uid:
            raise ValueError("Radiator enrollment changed. Refresh the panel.")
        return n, ep

    async def command(self, action, key, data):
        if action == "snapshot":
            return self.snapshot()
        if action == "releases":
            node, ep = self.radiator(key)
            async with (
                asyncio.timeout(12),
                async_get_clientsession(self.hass).get(CHANGELOG) as response,
            ):
                response.raise_for_status()
                content = bytearray()
                async for chunk in response.content.iter_chunked(32768):
                    content.extend(chunk)
                    if len(content) > 1024 * 1024:
                        raise ValueError(
                            "Shelly release notes exceeded the download limit."
                        )
                return published_release(
                    content.decode(), node.node_data.attributes.get(f"{ep}/57/10")
                )
        async with self.lock:
            if action == "interview":
                n = self.bridge(key)
                if monotonic() - self.interviewed.get(key, -100) >= 30:
                    self.interviewed[key] = monotonic()
                    await self.client.interview_node(n.node_id)
                return
            if action in {"check", "install"}:
                n = self.bridge(key)
                update = await self.client.check_node_update(n.node_id)
                if not update:
                    if action == "install":
                        raise ValueError("The selected update is no longer available.")
                    return None
                a = n.node_data.attributes
                if (
                    update.vid != a.get("0/40/2")
                    or update.pid != a.get("0/40/4")
                    or update.software_version <= a["0/40/9"]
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
            node, ep = self.radiator(key)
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
                name = data["name"].strip()
                area = data["area"] or None
                if (
                    not 1 <= len(name) <= 80
                    or area
                    and not ar.async_get(self.hass).async_get_area(area)
                ):
                    raise ValueError("Choose a radiator name and an existing area.")
                dr.async_get(self.hass).async_update_device(
                    device.id, name_by_user=name, area_id=area
                )
                return
            if (
                not node.available
                or node.node_data.attributes.get(f"{ep}/57/17") is not True
            ):
                raise ValueError("Radiator is unavailable.")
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
                    raise ValueError(
                        "Setpoint outside the radiator's confirmed limits."
                    )
                # HA climate.set_temperature accepts the installation's display unit.
                from homeassistant.util.unit_conversion import TemperatureConverter

                temp = TemperatureConverter.convert(
                    value, "°C", self.hass.config.units.temperature_unit
                )
                service, args = "set_temperature", {"temperature": temp}
            await self.hass.services.async_call(
                domain, service, dict(entity_id=entities[0], **args), blocking=True
            )
