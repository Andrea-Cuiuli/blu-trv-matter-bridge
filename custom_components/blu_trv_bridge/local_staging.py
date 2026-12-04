# SPDX-License-Identifier: Apache-2.0
"""Deliver the fixed Shelly model file to an enrolled bridge over local IPv6."""

import asyncio
import hashlib
import socket
import struct
from ipaddress import IPv6Address

from chip.clusters.Objects import Actions
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .maintenance import has_action
from .releases import read_catalogue, read_model_image
from .trv_update import receipts

PORT = 58271


class LocalDeliveryError(ValueError):
    """A local staging failure that can be shown on the bridge card."""


def destinations(addresses):
    result = []
    for address in addresses:
        try:
            ip = IPv6Address(address)
        except ValueError:
            continue
        if (
            not (
                ip.scope_id
                or ip.is_link_local
                or ip.is_loopback
                or ip.is_multicast
                or ip.is_unspecified
                or ip.ipv4_mapped
            )
            and str(ip) not in result
        ):
            result.append(str(ip))
    return result


async def deliver(addresses, build, image):
    # Only connect to IP literals returned for this commissioned node. Try the
    # alternate advertised addresses before giving up on the short receiver window.
    for _ in range(2):
        for address in addresses:
            try:
                async with asyncio.timeout(3):
                    reader, writer = await asyncio.open_connection(
                        address, PORT, family=socket.AF_INET6
                    )
            except OSError:
                continue
            try:
                async with asyncio.timeout(1800):
                    label = build.encode("ascii")
                    writer.write(
                        struct.pack("!4sBI", b"BLU1", len(label), len(image)) + label
                    )
                    for start in range(0, len(image), 8192):
                        writer.write(memoryview(image)[start : start + 8192])
                        await writer.drain()
                    if await reader.readexactly(2) != b"OK":
                        raise LocalDeliveryError(
                            "The bridge rejected the TRV firmware file."
                        )
                    return
            finally:
                # The only expected reply follows the complete upload. On an
                # error or unload, discard any queued bytes and close promptly.
                writer.transport.abort()
                await writer.wait_closed()
        await asyncio.sleep(0.5)
    raise LocalDeliveryError(
        "Home Assistant could not reach the bridge on local IPv6 (TCP 58271)."
    )


async def stage(manager, key, node, expected):
    client = manager.client

    def check_peer():
        if (
            manager.client is not client
            or manager.diagnostic_key(node) != key
            or not client.connection.connected
            or not node.available
            or client.get_node(node.node_id) is not node
        ):
            raise LocalDeliveryError("The commissioned bridge changed during staging.")

    async def action(action_id, label):
        check_peer()
        attrs = await client.read_attribute(node.node_id, ["1/37/0", "1/37/1"])
        if not has_action(
            attrs.get("1/37/0"), attrs.get("1/37/1"), 1, action_id, label, command_bit=4
        ):
            raise LocalDeliveryError("The bridge staging action changed.")
        check_peer()
        await client.send_device_command(
            node.node_id, 1, Actions.Commands.StartAction(actionID=action_id)
        )

    session = async_get_clientsession(manager.hass)
    if await read_catalogue(session) != expected:
        raise LocalDeliveryError("The Shelly catalogue changed before staging.")
    image = await read_model_image(session, expected)
    digest = hashlib.sha256(image).hexdigest()
    check_peer()
    addresses = destinations(await client.get_node_ip_addresses(node.node_id))
    if not addresses:
        raise LocalDeliveryError(
            "Matter Server has no routable IPv6 address for the bridge."
        )
    await action(3, "Stage TRV firmware")
    await deliver(addresses, expected, image)
    check_peer()
    receipt = await receipts(client, node)
    if (
        receipt.phase != "local_verify"
        or receipt.build != expected
        or receipt.digest != digest
        or not receipt.approval
        or await read_catalogue(session) != expected
    ):
        raise LocalDeliveryError(
            "The bridge receipt differs from the current vendor firmware."
        )
    await action(receipt.approval, "Accept verified TRV firmware")
    for _ in range(5):
        await asyncio.sleep(1)
        check_peer()
        confirmed = await receipts(client, node)
        if (
            confirmed.phase == "ready"
            and confirmed.build == expected
            and confirmed.digest == digest
        ):
            return
    raise LocalDeliveryError("The bridge did not confirm the staged firmware.")
