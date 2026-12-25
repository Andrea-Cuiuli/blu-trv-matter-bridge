# SPDX-License-Identifier: Apache-2.0
"""Loopback Shelly Gen3 RPC subset for one directly controlled Matter TRV."""

import asyncio
import hashlib
from time import monotonic, time

from aiohttp import WSMsgType, web
from homeassistant.exceptions import HomeAssistantError

from .manager import DEVICE_ERRORS
from .releases import firmware_version

HOST = "127.0.0.1"
TRV_ID = 200
COMPONENT = f"blutrv:{TRV_ID}"
METHODS = (
    "Shelly.GetDeviceInfo",
    "Shelly.GetConfig",
    "Shelly.GetStatus",
    "Shelly.ListMethods",
    "Shelly.GetComponents",
    "BluTrv.GetRemoteConfig",
    "BluTrv.GetStatus",
    "BluTRV.Call",
    "BluTrv.CheckForUpdates",
)


def local_mac(identity):
    raw = bytearray(hashlib.sha256(identity.encode()).digest()[:6])
    raw[0] = (raw[0] & 0xFC) | 0x02
    return raw.hex().upper()


def position(value):
    if type(value) not in (int, float) or not 0 <= value <= 100 or int(value) != value:
        raise ValueError("Valve opening must be a whole percentage from 0 to 100.")
    return int(value)


def controllable(row):
    return bool(row and row["identified"] and row["valve_only_ready"])


def reachable(row):
    return controllable(row) or bool(
        row
        and row["identified"]
        and row["available"]
        and row.get("maintenance")
        and row["mode"] in (0, 4)
    )


class ShellyEndpoint:
    def __init__(self, identity, read, write, maintenance, candidate, install):
        self.candidate = candidate
        self.last_offer = None
        self.install = install
        self.install_task = None
        self.read = read
        self.write = write
        self.maintenance = maintenance
        self.previous_mode = None
        self.mac = local_mac("gateway/" + identity)
        self.addr = bytes.fromhex(local_mac("trv/" + identity)).hex(":").upper()
        self.hostname = f"shellyblugwg3-{self.mac.lower()}"
        self.clients = {}
        self.runner = None
        self.port = None
        self.started = monotonic()
        self.previous = None

    async def start(self, port):
        app = web.Application()
        app.router.add_get("/shelly", self.info)
        app.router.add_get("/rpc", self.websocket)
        self.runner = web.AppRunner(app, access_log=None)
        try:
            await self.runner.setup()
            await web.TCPSite(self.runner, HOST, port).start()
            self.port = self.runner.addresses[0][1]
        except BaseException:
            await self.stop()
            raise

    async def close_clients(self):
        for ws in list(self.clients):
            await ws.close(code=1001)

    async def stop(self):
        await self.close_clients()
        if self.install_task and not self.install_task.done():
            self.install_task.cancel()
            await asyncio.gather(self.install_task, return_exceptions=True)
        if self.runner:
            await self.runner.cleanup()
            self.runner = None

    def check_request(self, request):
        if request.host != f"{HOST}:{self.port}" or "Origin" in request.headers:
            raise web.HTTPForbidden()
        if not reachable(self.read()):
            raise web.HTTPServiceUnavailable()

    def device_info(self, row):
        return {
            "name": f"{row['name']} compatibility gateway",
            "id": self.hostname,
            "mac": self.mac,
            "gen": 3,
            "model": "S3GW-1DBT001",
            "app": "BluGwG3",
            "profile": "gateway",
            "auth_en": False,
            "ver": "0.3.0",
            "fw_id": "20261130-000000/0.3.0-blu-trv-compat",
        }

    async def info(self, request):
        self.check_request(request)
        return web.json_response(self.device_info(self.read()))

    @staticmethod
    def trv_status(row):
        status = {
            "id": TRV_ID,
            "pos": row["position"],
            "battery": row["battery"],
            "current_C": row["temperature"],
            "target_C": row["setpoint"],
        }

        if row.get("trv_update_build") and (
            version := firmware_version(row.get("firmware"))
        ):
            status["fw_ver"] = "v" + version
        if row.get("maintenance"):
            status["rssi"] = row.get("rssi")
            mask = row.get("errors")
            names = ("not_calibrated", "not_mounted", "battery_low", "ext_temp_missing")
            status["errors"] = (
                [name for bit, name in enumerate(names) if mask & (1 << bit)]
                if mask is not None
                else None
            )
        return status

    async def rpc(self, method, params):
        row = self.read()
        if not reachable(row):
            raise ValueError("Enrolled TRV is unavailable.")
        method = method.lower()
        info = self.device_info(row)
        if method == "shelly.getdeviceinfo":
            return info
        if method == "shelly.listmethods":
            return {
                "methods": [*METHODS, "BluTrv.UpdateFirmware"]
                if row.get("trv_update_build")
                else list(METHODS)
            }
        if method == "blutrv.checkforupdates":
            self.last_offer = await self.candidate()
            return {"fw_id": self.last_offer}
        if method == "shelly.getconfig":
            return {
                "sys": {
                    "device": {"name": info["name"], "mac": self.mac},
                    "location": {},
                    "sntp": {},
                    "debug": {},
                },
                "ws": {"enable": False, "server": None},
            }
        if method == "shelly.getstatus":
            return {
                "sys": {
                    "mac": self.mac,
                    "uptime": int(monotonic() - self.started),
                    "unixtime": int(time()),
                    "restart_required": False,
                    "available_updates": {},
                }
            }
        if method == "shelly.getcomponents":
            component = {
                "key": COMPONENT,
                "config": {
                    "id": TRV_ID,
                    "addr": self.addr,
                    "name": row["name"] + " (Shelly compatibility)",
                },
                "attrs": {"model_id": 8},
                "status": self.trv_status(row),
            }
            return {
                "components": [] if params.get("offset", 0) else [component],
                "total": 1,
                "cfg_rev": 1,
            }
        if type(params.get("id")) is int and params["id"] == TRV_ID:
            if (
                method == "blutrv.updatefirmware"
                and set(params) == {"id"}
                and row.get("trv_update_build")
            ):
                try:
                    if (
                        not self.last_offer
                        or self.last_offer != row["trv_update_build"]
                    ):
                        raise ValueError(
                            "The TRV offer changed. Check for an update again."
                        )
                    await self.install(self.last_offer, self.ota_event)
                except (
                    *DEVICE_ERRORS,
                    HomeAssistantError,
                    TypeError,
                    KeyError,
                    AttributeError,
                ):
                    await self.ota_event("ota_error")
                    raise
                await self.ota_event("ota_success")
                return {}
            if method == "blutrv.getstatus":
                return self.trv_status(row)
            if method == "blutrv.getremoteconfig":
                return {"config": {"trv:0": {"id": 0, "enable": row["mode"] == 4}}}
            if method == "blutrv.call":
                args = params.get("params")
                call = params.get("method", "").lower()
                if (
                    not isinstance(args, dict)
                    or type(args.get("id")) is not int
                    or args["id"] != 0
                ):
                    raise ValueError("Invalid TRV component.")
                if call == "trv.setposition" and set(args) == {"id", "pos"}:
                    target = position(args["pos"])
                    if not controllable(row) and not (
                        target == 0 and row.get("closing") and row["mode"] == 0
                    ):
                        raise ValueError("Direct opening requires valve-only mode.")
                    await self.write(target)
                    return {}
                if row.get("maintenance"):
                    if call == "trv.calibrate" and set(args) == {"id"}:
                        await self.maintenance("calibrate", {})
                        return {}
                    if call == "trv.setconfig":
                        config = args.get("config")
                        if (
                            set(args) != {"id", "config"}
                            or not isinstance(config, dict)
                            or set(config) != {"enable"}
                            or type(config["enable"]) is not bool
                        ):
                            raise ValueError(
                                "Only a boolean regulator enable setting is supported."
                            )
                        await self.maintenance("regulator", config)
                        return {}
                    if call == "trv.settarget" and set(args) == {"id", "target_C"}:
                        await self.maintenance(
                            "regulated_target", {"value": args["target_C"]}
                        )
                        return {}
        raise NotImplementedError(
            "This compatibility gateway does not implement that method."
        )

    async def websocket(self, request):
        self.check_request(request)
        ws = web.WebSocketResponse(max_msg_size=16384)
        await ws.prepare(request)
        self.clients[ws] = None
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    break
                try:
                    frame = msg.json()
                    if not isinstance(frame, dict) or not isinstance(
                        frame.get("method"), str
                    ):
                        break
                    params = frame.get("params", {})
                    if not isinstance(params, dict):
                        break
                    self.clients[ws] = frame.get("src")
                    reply = {
                        "src": self.hostname,
                        "dst": frame.get("src"),
                        "id": frame.get("id"),
                    }
                    if frame["method"].lower() == "blutrv.updatefirmware":
                        if self.install_task and not self.install_task.done():
                            reply["error"] = {
                                "code": -32000,
                                "message": "A TRV installation is active.",
                            }
                            await ws.send_json(reply)
                        else:
                            self.install_task = asyncio.create_task(
                                self.respond(ws, reply, frame["method"], params)
                            )
                    else:
                        await self.respond(ws, reply, frame["method"], params)
                except (ValueError, ConnectionError):
                    break
        finally:
            self.clients.pop(ws, None)
        return ws

    async def respond(self, ws, reply, method, params):
        try:
            reply["result"] = await self.rpc(method, params)
        except NotImplementedError as exc:
            reply["error"] = {"code": -32601, "message": str(exc)}
        except (
            *DEVICE_ERRORS,
            HomeAssistantError,
            TypeError,
            KeyError,
            AttributeError,
        ):
            reply["error"] = {
                "code": -32602,
                "message": "TRV request unavailable or invalid",
            }
        if not ws.closed:
            try:
                await ws.send_json(reply)
            except ConnectionError:
                pass

    async def ota_event(self, event, percent=None):
        data = {"component": f"bthomedevice:{TRV_ID}", "event": event, "id": TRV_ID}
        if percent is not None:
            data.update(msg="Updating", progress_percent=percent)
        for ws, dst in list(self.clients.items()):
            if dst and not ws.closed:
                try:
                    await ws.send_json(
                        {
                            "src": self.hostname,
                            "dst": dst,
                            "method": "NotifyEvent",
                            "params": {"ts": time(), "events": [data]},
                        }
                    )
                except ConnectionError:
                    pass

    async def notify(self, row):
        if not reachable(row):
            self.previous = self.previous_mode = None
            await self.close_clients()
            return
        status = self.trv_status(row)
        changed_mode = (
            self.previous_mode is not None and row["mode"] != self.previous_mode
        )
        self.previous_mode = row["mode"]
        if status == self.previous and not changed_mode:
            return
        self.previous = status
        for ws, dst in list(self.clients.items()):
            if dst and not ws.closed:
                try:
                    await ws.send_json(
                        {
                            "src": self.hostname,
                            "dst": dst,
                            "method": "NotifyStatus",
                            "params": {"ts": time(), COMPONENT: status},
                        }
                    )
                    if changed_mode:
                        await ws.send_json(
                            {
                                "src": self.hostname,
                                "dst": dst,
                                "method": "NotifyEvent",
                                "params": {
                                    "ts": time(),
                                    "events": [
                                        {
                                            "component": COMPONENT,
                                            "event": "config_changed",
                                        }
                                    ],
                                },
                            }
                        )
                except ConnectionError:
                    await ws.close()
