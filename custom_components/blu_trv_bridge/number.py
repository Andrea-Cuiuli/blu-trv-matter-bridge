# SPDX-License-Identifier: Apache-2.0
"""Percentage control on the Matter TRV's device, with confirmed feedback."""

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .compatibility import UPDATED
from .manager import DOMAIN
from .shelly_rpc import controllable, position


async def async_setup_entry(hass, entry, async_add_entities):
    compatibility = hass.data[DOMAIN].compatibility
    known = {}

    @callback
    def refresh():
        new = []
        for identity, row in compatibility.rows.items():
            if identity not in known and (
                device := dr.async_get(hass).async_get(row["device"])
            ):
                number = ValveOpening(compatibility, identity, device)
                known[identity] = number
                new.append(number)
        if new:
            async_add_entities(new)
        for entity in known.values():
            if entity.hass is not None and entity.entity_id is not None:
                entity.async_write_ha_state()

    entry.async_on_unload(async_dispatcher_connect(hass, UPDATED, refresh))
    refresh()


class ValveOpening(NumberEntity):
    _attr_has_entity_name = True
    _attr_name = "Valve opening"
    _attr_should_poll = False
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    def __init__(self, compatibility, identity, device):
        self.compatibility = compatibility
        self.identity = identity
        self._attr_unique_id = identity + "/opening"
        self._attr_device_info = dr.DeviceInfo(
            identifiers={ident for ident in device.identifiers if ident[0] == "matter"}
        )

    @property
    def available(self):
        return controllable(self.compatibility.rows.get(self.identity))

    @property
    def native_value(self):
        return (
            self.compatibility.rows[self.identity]["position"]
            if self.available
            else None
        )

    async def async_set_native_value(self, value):
        await self.compatibility.write(self.identity, position(value))
