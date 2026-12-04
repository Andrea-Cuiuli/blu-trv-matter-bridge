# SPDX-License-Identifier: Apache-2.0
"""Local, administrator-only Home Assistant panel for BLU TRV bridges."""

import logging
from datetime import timedelta
from pathlib import Path

import voluptuous as vol
from aiohttp import web
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.components.http.const import KEY_HASS, KEY_HASS_USER
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.loader import async_get_integration

from .compatibility import Compatibility
from .manager import DEVICE_ERRORS, DOMAIN, Manager
from .ota import MAX_IMAGE

LOG = logging.getLogger(__name__)
ROUTE = "blu-trv-bridge"
ASSETS = "/blu_trv_bridge_assets"
ACTIONS = (
    "snapshot",
    "interview",
    "pair",
    "name",
    "position",
    "setpoint",
    "calibrate",
    "regulator",
    "source",
    "assign",
    "releases",
    "check",
    "s3_update_status",
    "install",
    "shelly_connect",
    "shelly_disconnect",
)


@websocket_api.websocket_command(
    {
        vol.Required("type"): DOMAIN + "/manage",
        vol.Required("action"): vol.In(ACTIONS),
        vol.Optional("key", default=""): str,
        vol.Optional("data", default={}): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def manage(hass, connection, msg):
    try:
        manager = hass.data[DOMAIN]
        result = await manager.command(msg["action"], msg["key"], msg["data"])
    except Exception as ex:
        LOG.debug("Manager operation failed", exc_info=True)
        connection.send_error(
            msg["id"], "operation_failed", str(ex) or "Device did not respond."
        )
        return
    connection.send_result(msg["id"], result)


class ImageImport(HomeAssistantView):
    url = "/api/blu_trv_bridge/image/{bridge}"
    name = "api:blu_trv_bridge:image"

    async def post(self, request, bridge):
        if not request[KEY_HASS_USER].is_admin:
            raise web.HTTPForbidden()
        manager = request.app[KEY_HASS].data.get(DOMAIN)
        if not manager:
            raise web.HTTPServiceUnavailable()
        image = bytearray()
        async for chunk in request.content.iter_chunked(65536):
            if len(image) + len(chunk) > MAX_IMAGE:
                raise web.HTTPRequestEntityTooLarge(
                    max_size=MAX_IMAGE, actual_size=len(image) + len(chunk)
                )
            image.extend(chunk)
        try:
            async with manager.lock:
                node = manager.bridge(bridge)
                info = await manager.import_image(node, image)
        except (*DEVICE_ERRORS, KeyError) as ex:
            return web.json_response({"error": str(ex)}, status=400)
        return web.json_response(info)


async def async_setup(hass, config):
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                ASSETS + "/panel.js", str(Path(__file__).with_name("panel.js")), False
            )
        ]
    )
    hass.http.register_view(ImageImport)
    websocket_api.async_register_command(hass, manage)
    return True


async def async_setup_entry(hass, entry):
    manager = Manager(hass, entry)
    await manager.load()
    hass.data[DOMAIN] = manager
    manager.compatibility = Compatibility(manager)
    await manager.compatibility.start()

    async def shutdown(_event):
        await manager.compatibility.stop()

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, shutdown)
    )
    await hass.config_entries.async_forward_entry_setups(
        entry, [Platform.NUMBER, Platform.UPDATE]
    )
    entry.async_on_unload(
        async_track_time_interval(hass, manager.retry_cleanup, timedelta(minutes=10))
    )
    integration = await async_get_integration(hass, DOMAIN)
    panel_version = str(integration.version).replace(".", "-")
    # A browser tab keeps custom element definitions across HA restarts.
    await panel_custom.async_register_panel(
        hass,
        ROUTE,
        f"blu-trv-bridge-panel-{panel_version}",
        sidebar_title="BLU TRV Bridge",
        sidebar_icon="mdi:radiator",
        module_url=f"{ASSETS}/panel.js?v={panel_version}",
        require_admin=True,
    )
    return True


async def async_unload_entry(hass, entry):
    if not await hass.config_entries.async_unload_platforms(
        entry, [Platform.NUMBER, Platform.UPDATE]
    ):
        return False
    await hass.data[DOMAIN].compatibility.stop()
    frontend.async_remove_panel(hass, ROUTE)
    hass.data.pop(DOMAIN, None)
    return True
