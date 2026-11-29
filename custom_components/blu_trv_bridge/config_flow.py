# SPDX-License-Identifier: Apache-2.0
from homeassistant import config_entries


class ConfigFlow(config_entries.ConfigFlow, domain="blu_trv_bridge"):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id("manager")
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(title="BLU TRV Bridge Manager", data={})
        return self.async_show_form(step_id="user")
