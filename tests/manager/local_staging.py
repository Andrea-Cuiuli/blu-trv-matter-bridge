# SPDX-License-Identifier: Apache-2.0
"""Exercise the HA upload over IPv6 and its independent Matter authorization."""

import asyncio
import hashlib
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from custom_components.blu_trv_bridge import local_staging
from custom_components.blu_trv_bridge.manager import Manager
from custom_components.blu_trv_bridge.trv_update import Staging, parse_receipts


class LocalStageTests(unittest.IsolatedAsyncioTestCase):
    build = "20261118-081429/v1.5.2@1cf4e423"

    async def test_ipv6_transfer(self):
        image = bytes(range(251)) * 1999
        received = asyncio.get_running_loop().create_future()

        async def receive(reader, writer):
            try:
                magic, length, size = struct.unpack(
                    "!4sBI", await reader.readexactly(9)
                )
                build = await reader.readexactly(length)
                payload = await reader.readexactly(size)
                received.set_result((magic, build, payload))
                writer.write(b"OK")
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        async with await asyncio.start_server(receive, "::1", 0) as server:
            with patch.object(
                local_staging, "PORT", server.sockets[0].getsockname()[1]
            ):
                await local_staging.deliver(["::1"], self.build, image)
        self.assertEqual(await received, (b"BLU1", self.build.encode(), image))
        self.assertEqual(
            local_staging.destinations(
                [
                    "::1",
                    "fe80::1%2",
                    "ff02::1",
                    "::ffff:192.0.2.1",
                    "::",
                    "example.com",
                    "127.0.0.1",
                    "fd01::5",
                    "fd01::5",
                ]
            ),
            ["fd01::5"],
        )

    async def test_only_matching_candidate_can_be_approved(self):
        image = b"model bytes"
        digest = hashlib.sha256(image).hexdigest()
        action_id = 32769
        key = (12, 24)
        node = SimpleNamespace(available=True, node_id=key[1])
        client = Mock()
        manager = Mock(client=client)
        client.connection.connected = True
        manager.diagnostic_key.return_value = key
        client.get_node.return_value = node
        client.get_node_ip_addresses = AsyncMock(return_value=["fd01::5"])
        client.read_attribute = AsyncMock(
            return_value={
                "1/37/1": [{"0": 1, "3": [1]}],
                "1/37/0": [
                    {"0": n, "1": name, "3": 1, "4": 4}
                    for n, name in [
                        (3, "Stage TRV firmware"),
                        (action_id, "Accept verified TRV firmware"),
                    ]
                ],
            }
        )

        def receipt(line):
            return parse_receipts({"status": 0, "logContent": (line + "\n").encode()})

        ready = receipt(f"BLU TRV OTA v2 ready {self.build} {digest}")
        for mismatch, changed in ((False, False), (True, False), (False, True)):
            with self.subTest(mismatch=mismatch, changed=changed):
                observed = "0" * 64 if mismatch else digest
                pending = receipt(
                    f"BLU TRV OTA v3 local_verify {self.build} {observed} {action_id}"
                )
                client.send_device_command = AsyncMock()
                with (
                    patch.object(local_staging, "async_get_clientsession"),
                    patch.object(
                        local_staging,
                        "read_catalogue",
                        AsyncMock(
                            side_effect=[
                                self.build,
                                self.build.replace("1.5.2", "1.5.3")
                                if changed
                                else self.build,
                            ]
                        ),
                    ),
                    patch.object(
                        local_staging, "read_model_image", AsyncMock(return_value=image)
                    ),
                    patch.object(local_staging, "deliver", AsyncMock()) as deliver,
                    patch.object(
                        local_staging,
                        "receipts",
                        AsyncMock(side_effect=[pending, ready]),
                    ),
                ):
                    if mismatch or changed:
                        with self.assertRaises(ValueError):
                            await local_staging.stage(manager, key, node, self.build)
                    else:
                        await local_staging.stage(manager, key, node, self.build)
                    deliver.assert_awaited_once_with(["fd01::5"], self.build, image)
                actions = [
                    call.args[2].actionID
                    for call in client.send_device_command.await_args_list
                ]
                self.assertEqual(
                    actions, [3] if mismatch or changed else [3, action_id]
                )

    async def test_background_staging_after_reboot_and_catalogue_advance(self):
        manager = Mock()
        manager.entry.async_create_background_task.side_effect = (
            lambda hass, coro, name: asyncio.create_task(coro)
        )
        manager.trv_catalogue.last_update_success = True
        manager.trv_catalogue.data = self.build
        manager.staging_tasks, manager.staging_retry, manager.staging_errors = (
            {},
            {},
            {},
        )
        manager.installing = set()
        manager.reported.side_effect = lambda node, attrs, ep, cluster, attribute: (
            15 if ep == 0 else True
        )
        manager.trv_endpoints.return_value = [11]
        manager.stage_locally = AsyncMock()
        key, node = (7, 29), Mock()

        def schedule(phase, build):
            Manager.schedule_local_staging(
                manager, node, key, Staging(phase, build, {})
            )

        schedule("dns_no_nat64", None)
        schedule("dns_no_nat64", None)
        await manager.staging_tasks.pop(key)
        manager.stage_locally.assert_awaited_once_with(node, key, self.build)
        schedule("ready", self.build)
        self.assertFalse(manager.staging_tasks)
        manager.trv_catalogue.data = self.build.replace("1.5.2", "1.5.3")
        schedule("ready", self.build)
        await manager.staging_tasks.pop(key)
        manager.stage_locally.assert_awaited_with(node, key, manager.trv_catalogue.data)
        manager.reported.side_effect = lambda *args: 14
        schedule("dns_no_nat64", None)
        self.assertFalse(manager.staging_tasks)

    def test_reject_stale_or_invalid_action(self):
        for action in (0, 3, 65535, -1):
            with self.assertRaises(ValueError):
                parse_receipts(
                    {
                        "status": 0,
                        "logContent": f"BLU TRV OTA v3 local_verify {self.build} {'0' * 64} {action}\n".encode(),
                    }
                )


if __name__ == "__main__":
    unittest.main()
