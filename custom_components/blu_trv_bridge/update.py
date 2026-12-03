# SPDX-License-Identifier: Apache-2.0
"""Report the model catalogue and the firmware observed on each physical TRV."""

from homeassistant.components.update import UpdateDeviceClass, UpdateEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .compatibility import UPDATED
from .manager import DOMAIN
from .releases import UPDATE_GUIDE, firmware_version

PARALLEL_UPDATES = 0


async def async_setup_entry(hass, entry, async_add_entities):
    manager = hass.data[DOMAIN]
    known = set()

    @callback
    def refresh():
        new = []
        first_discovery = not known
        for identity, row in manager.compatibility.rows.items():
            if identity not in known and (
                device := dr.async_get(hass).async_get(
                    row.get("shelly_device") or row["device"]
                )
            ):
                entity = TrvFirmwareUpdate(manager, identity, device)
                known.add(identity)
                new.append(entity)
        if new:
            async_add_entities(new)
            if first_discovery:
                entry.async_create_background_task(
                    hass,
                    manager.trv_catalogue.async_refresh(),
                    "Check Shelly TRV firmware",
                )

    entry.async_on_unload(async_dispatcher_connect(hass, UPDATED, refresh))
    refresh()


class TrvFirmwareUpdate(CoordinatorEntity, UpdateEntity):
    _attr_has_entity_name = True
    _attr_name = "TRV firmware"
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_entity_category = EntityCategory.CONFIG
    _attr_release_url = UPDATE_GUIDE
    _attr_release_summary = (
        "Install the manufacturer's firmware with Shelly BLE Debug near this TRV."
    )

    def __init__(self, manager, identity, device):
        super().__init__(manager.trv_catalogue)
        self.compatibility = manager.compatibility
        self.identity = identity
        self._attr_unique_id = identity + "/trv_firmware"
        self.device_entry = device

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, UPDATED, self.inventory_updated)
        )
        self.inventory_updated()

    @callback
    def inventory_updated(self):
        if row := self.compatibility.rows.get(self.identity):
            device_id = row.get("shelly_device") or row["device"]
            if self.registry_entry.device_id != device_id:
                er.async_get(self.hass).async_update_entity(
                    self.entity_id, device_id=device_id
                )
        self.async_write_ha_state()

    @property
    def available(self):
        row = self.compatibility.rows.get(self.identity)
        if (
            row
            and self.coordinator.last_update_success
            and row.get("trv_update_build")
            and row["trv_update_build"] == self.coordinator.data
            and row.get("shelly_update_version")
            == "v" + (firmware_version(self.coordinator.data) or "")
        ):
            return False
        return bool(row and row["available"])

    @property
    def installed_version(self):
        row = self.compatibility.rows.get(self.identity)
        return firmware_version(row.get("firmware")) if row else None

    @property
    def latest_version(self):
        if self.coordinator.last_update_success:
            return firmware_version(self.coordinator.data)
        return None
