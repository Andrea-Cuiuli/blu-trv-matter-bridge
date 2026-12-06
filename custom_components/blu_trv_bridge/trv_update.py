# SPDX-License-Identifier: Apache-2.0
"""Install the release advertised by one enrolled TRV's bridge."""

import asyncio
import re
from enum import IntEnum
from time import monotonic
from typing import NamedTuple

from chip.clusters.Objects import Actions, DiagnosticLogs
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from matter_server.common.errors import NodeNotReady, NodeNotResolving

from .maintenance import diagnostic_lines, has_action
from .releases import firmware_version, verify_model_image


class TransferState(IntEnum):
    idle = 0
    checking = 1
    handover = 2
    searching = 3
    transferring = 4
    confirming = 5
    confirmed = 6
    failed = 7
    uncertain = 8


class Staging(NamedTuple):
    phase: str | None
    build: str | None
    rows: dict
    digest: str | None = None
    approval: int | None = None


def parse_receipts(response):
    lines = diagnostic_lines(response)
    if not 1 <= len(lines) <= 5:
        raise ValueError("Invalid TRV update log length.")
    header = lines[0].split()
    legacy = header[:4] == ["BLU", "TRV", "OTA", "v1"]
    if header[:5] == ["BLU", "TRV", "OTA", "v3", "local_verify"]:
        if len(lines) != 1 or len(header) != 8:
            raise ValueError("Invalid local staging receipt.")
        build, digest, action = header[5:]
        if not (
            firmware_version(build)
            and re.fullmatch("[0-9a-f]{64}", digest)
            and action.isascii()
            and action.isdecimal()
            and 0x8000 <= int(action) < 0xFFFF
        ):
            raise ValueError("Invalid local staging identity.")
        return Staging("local_verify", build, {}, digest, int(action))
    if legacy and len(header) == 6:
        phase, target, digest = None, *header[4:]
    elif header[:4] == ["BLU", "TRV", "OTA", "v2"] and len(header) == 7:
        phase, target, digest = header[4:]
        if phase not in {
            "waiting",
            "clock",
            "resolving",
            "dns",
            "dns_no_nat64",
            "thread_wait",
            "catalogue",
            "catalogue_error",
            "version",
            "downloading",
            "memory",
            "download_error",
            "format",
            "changed",
            "ready",
            "local_wait",
            "local_receiving",
            "local_error",
            "local_verify",
        }:
            raise ValueError("Unknown staging status.")
        if target == digest == "-" and len(lines) == 1 and phase != "ready":
            return Staging(phase, None, {})
    else:
        raise ValueError("Unrecognized TRV update diagnostics.")
    if not firmware_version(target) or not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Unrecognized TRV update build.")
    rows = {}
    seen = set()
    for line in lines[1:]:
        fields = line.split()
        if len(fields) != (4 if legacy else 5):
            raise ValueError("Invalid TRV update record length.")
        action = None
        if not legacy:
            action = int(fields.pop())
            if action and not 0x8000 <= action < 0xFFFF:
                raise ValueError("Invalid TRV update action.")
        ep, uid, state, percent = fields
        ep, state, percent = int(ep), int(state), int(percent)
        if (
            not 10 <= ep < 0x7FFF
            or ep in seen
            or not re.fullmatch("[0-9a-f]{32}", uid)
            or not 0 <= percent <= 100
        ):
            raise ValueError("Invalid TRV update record.")
        seen.add(ep)
        rows[ep, uid] = (target, TransferState(state), percent, digest, action)
    return Staging(phase, target, rows, digest)


async def receipts(client, node):
    async with asyncio.timeout(6):
        result = await client.send_device_command(
            node.node_id,
            0,
            DiagnosticLogs.Commands.RetrieveLogsRequest(
                intent=DiagnosticLogs.Enums.IntentEnum.kNetworkDiag,
                requestedProtocol=DiagnosticLogs.Enums.TransferProtocolEnum.kResponsePayload,
            ),
        )
    return parse_receipts(result)


def newer(target, installed):
    a, b = firmware_version(target), firmware_version(installed)
    return bool(
        a and b and tuple(map(int, a.split("."))) > tuple(map(int, b.split(".")))
    )


async def install(manager, fabric, key, expected, report):
    client = manager.client
    node, ep = manager.trv(key)
    uid = key.rsplit("/", 1)[1]
    gateway = (fabric, node.node_id)
    if gateway in manager.installing:
        raise ValueError("A TRV update is already running on this bridge.")
    manager.installing.add(gateway)
    try:
        # Re-read the vendor catalogue, enrollment and action before the only write.
        await manager.trv_catalogue.async_refresh()
        target = manager.trv_catalogue.data
        version = firmware_version(target)
        if (
            not manager.trv_catalogue.last_update_success
            or not version
            or target != expected
        ):
            raise ValueError("Cannot verify the current Shelly release.")

        def check_identity():
            if (
                str(client.server_info.compressed_fabric_id) != fabric
                or manager.trv(key)[0] is not node
                or not client.connection.connected
                or not node.available
            ):
                raise ValueError(
                    "The bridge or enrollment changed during the TRV update."
                )

        async def physical():
            check_identity()
            prefix = f"{ep}/57/"
            values = await client.read_attribute(
                node.node_id, [prefix + "10", prefix + "17", prefix + "18"]
            )
            if (
                values.get(prefix + "18") != uid
                or values.get(prefix + "17") is not True
            ):
                raise ValueError("Cannot confirm this TRV's identity and reachability.")
            return values.get(prefix + "10")

        installed = await physical()
        stage = await receipts(client, node)
        row = stage.rows.get((ep, uid))
        if not row:
            raise ValueError("The bridge has no verified image for this enrollment.")
        action = (ep | 0x8000) if row[4] is None else row[4]
        actions = await client.read_attribute(node.node_id, ["1/37/0", "1/37/1"])
        if (
            stage.phase not in (None, "ready")
            or not action
            or not newer(target, installed)
            or row[0] != target
            or row[1] not in (TransferState.idle, TransferState.failed)
            or not has_action(
                actions.get("1/37/0"),
                actions.get("1/37/1"),
                ep,
                action,
                f"Install TRV {version}",
                command_bit=4 if stage.phase else 1,
            )
        ):
            raise ValueError("The selected TRV has no matching installable release.")
        await verify_model_image(async_get_clientsession(manager.hass), target, row[3])
        if await physical() != installed:
            raise ValueError("The selected TRV changed during the release check.")
        command = (
            Actions.Commands.StartAction
            if stage.phase
            else Actions.Commands.InstantAction
        )
        await client.send_device_command(node.node_id, 1, command(actionID=action))
        await report("ota_begin")
        deadline = monotonic() + 260
        previous = -1
        while monotonic() < deadline:
            check_identity()
            try:
                # Allow time for both the receipt and the final firmware read.
                # Retrying these reads must never send another install command.
                async with asyncio.timeout(min(12, deadline - monotonic())):
                    record = (await receipts(client, node)).rows.get((ep, uid))
                    if not record or record[0] != target or record[3] != row[3]:
                        break
                    state, percent = record[1:3]
                    confirmed = (
                        state == TransferState.confirmed and await physical() == target
                    )
            except (TimeoutError, NodeNotReady, NodeNotResolving):
                await asyncio.sleep(2)
                continue
            if confirmed:
                await manager.compatibility.refresh()
                observed = manager.compatibility.rows.get(f"{fabric}/{key}", {})
                if observed.get("firmware") == target:
                    return target
            if state in (
                TransferState.idle,
                TransferState.failed,
                TransferState.uncertain,
            ):
                break
            if state == TransferState.transferring and percent > previous:
                deadline = monotonic() + 260
                await report("ota_progress", percent)
                previous = percent
            await asyncio.sleep(2)
        raise ValueError(
            "TRV installation was not confirmed. Check its running build before retrying."
        )
    finally:
        manager.installing.discard(gateway)
