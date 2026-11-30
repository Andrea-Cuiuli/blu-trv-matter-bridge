# SPDX-License-Identifier: Apache-2.0
"""Loopback Shelly Gen3 RPC subset for one directly controlled Matter TRV."""

import hashlib
from time import monotonic, time

from aiohttp import WSMsgType, web
from homeassistant.exceptions import HomeAssistantError

from .manager import DEVICE_ERRORS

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


class ShellyEndpoint:
    def __init__(self, identity, read, write):
        self.read = read
        self.write = write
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
        if self.runner:
            await self.runner.cleanup()
            self.runner = None

    def check_request(self, request):
        if request.host != f"{HOST}:{self.port}" or "Origin" in request.headers:
            raise web.HTTPForbidden()
        if not controllable(self.read()):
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
        return {
            "id": TRV_ID,
            "pos": row["position"],
            "battery": row["battery"],
            "current_C": row["temperature"],
            "target_C": row["setpoint"],
        }

    async def rpc(self, method, params):
        row = self.read()
        if not controllable(row):
            raise ValueError("Enrolled valve-only TRV is unavailable.")
        method = method.lower()
        info = self.device_info(row)
        if method == "shelly.getdeviceinfo":
            return info
        if method == "shelly.listmethods":
            return {"methods": list(METHODS)}
        if method == "blutrv.checkforupdates":
            # This local surface has no vendor firmware candidate to offer.
            return {"fw_id": None}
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
        if method == "blutrv.getremoteconfig" and params.get("id") == TRV_ID:
            return {"config": {"trv:0": {"id": 0, "enable": False}}}
        if method == "blutrv.call" and params.get("id") == TRV_ID:
            args = params.get("params")
            if (
                params.get("method", "").lower() == "trv.setposition"
                and isinstance(args, dict)
                and type(args.get("id")) is int
                and args.get("id") == 0
            ):
                await self.write(position(args.get("pos")))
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
                    try:
                        reply["result"] = await self.rpc(frame["method"], params)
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
                    await ws.send_json(reply)
                except (ValueError, ConnectionError):
                    break
        finally:
            self.clients.pop(ws, None)
        return ws

    async def notify(self, row):
        if not controllable(row):
            self.previous = None
            await self.close_clients()
            return
        status = self.trv_status(row)
        if status == self.previous:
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
                except ConnectionError:
                    await ws.close()
