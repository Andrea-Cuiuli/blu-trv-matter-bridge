# SPDX-License-Identifier: Apache-2.0
import asyncio
import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import MagicMock

spec = spec_from_file_location(
    "bindings",
    Path(__file__).resolve().parents[1]
    / "custom_components/blu_trv_bridge/bindings.py",
)
m = module_from_spec(spec)
spec.loader.exec_module(m)
BRIDGE = 2**54 + 7
FOREIGN = {"1": 5, "2": 2, "3": [123], "4": None, "254": 1}
ADMIN = {"1": 5, "2": 2, "3": [987], "4": None, "254": 9}
OTHER = {"1": 11, "3": 8, "4": 6, "254": 2}


class Controller:
    def __init__(self):
        self.rules = {7: [FOREIGN, ADMIN], 8: [FOREIGN, ADMIN]}
        self.bindings = {11: [OTHER], 12: []}
        self.reject = self.offline = False
        self.writes = []

    async def read_attribute(self, node, path):
        if path == "0/29/3":
            return {path: [11, 12]}
        if isinstance(path, list):
            return {p: [29, 30] if not p.startswith("0/") else [29] for p in path}
        return {} if self.offline else {path: 2070}

    async def send_command(self, cmd, node_id, **args):
        if cmd == "read_attribute":
            assert args["fabric_filtered"] is True
            path = args["attribute_path"][0]
            rows = (
                self.bindings[int(path.split("/")[0])]
                if node_id == BRIDGE
                else self.rules[node_id]
            )
            return {path: deepcopy(rows), m.FABRIC: 2 if node_id == BRIDGE else 9}
        self.writes.append((cmd, node_id))
        if cmd == "set_acl_entry":
            rows = [r for r in self.rules[node_id] if r["254"] != 9]
            for r in args["entry"]:
                targets = (
                    None
                    if r["targets"] is None
                    else [
                        {k: t[v] for k, v in m.TARGET.items() if t[v] is not None}
                        for t in r["targets"]
                    ]
                )
                rows.append(
                    {
                        "1": r["privilege"],
                        "2": r["auth_mode"],
                        "3": r["subjects"],
                        "4": targets,
                        "254": 9,
                    }
                )
            self.rules[node_id] = rows
        elif self.reject:
            return [{"status": 1}]
        else:
            self.bindings[args["endpoint"]] = [
                {
                    **{k: r[v] for k, v in m.BINDING.items() if r[v] is not None},
                    "254": 2,
                }
                for r in args["bindings"]
            ]
        return [{"status": 0}]


class BindingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.c = Controller()
        self.owned = []
        self.sources = m.Sources(self.c, self.owned, lambda: asyncio.sleep(0))

    async def test_shared_reassign_remove_and_restart(self):
        await self.sources.assign(BRIDGE, 11, (7, 1))
        writes = len(self.c.writes)
        await self.sources.assign(BRIDGE, 11, (7, 1))
        self.assertEqual(len(self.c.writes), writes)
        await self.sources.assign(BRIDGE, 12, (7, 1))
        await self.sources.assign(BRIDGE, 11, (8, 1))
        await self.sources.cleanup(BRIDGE)
        self.assertEqual(len(self.c.rules[7]), 3)
        self.sources = m.Sources(self.c, self.owned.copy(), lambda: asyncio.sleep(0))
        await self.sources.assign(BRIDGE, 12, None)
        await self.sources.cleanup(BRIDGE)
        self.assertEqual(self.c.rules[7], [FOREIGN, ADMIN])
        self.assertEqual(len(self.c.rules[8]), 3)
        await self.sources.assign(BRIDGE, 11, None)
        await self.sources.cleanup(BRIDGE)
        self.assertEqual(self.c.rules[8], [FOREIGN, ADMIN])
        self.assertEqual(self.c.bindings[11], [OTHER])

    async def test_failed_binding_and_offline_sensor(self):
        self.c.offline = True
        with self.assertRaises(ValueError):
            await self.sources.assign(BRIDGE, 11, (7, 1))
        self.assertFalse(self.c.writes)
        self.c.offline, self.c.reject = False, True
        with self.assertRaises(ValueError):
            await self.sources.assign(BRIDGE, 11, (7, 1))
        await self.sources.cleanup(BRIDGE)
        self.assertEqual(self.c.rules[7], [FOREIGN, ADMIN])
        self.assertEqual(self.c.bindings[11], [OTHER])

    async def test_preexisting_rule_is_retained(self):
        self.c.rules[7].append({"1": 1, "2": 2, "3": [BRIDGE], "4": None, "254": 9})
        before = deepcopy(self.c.rules[7])
        await self.sources.assign(BRIDGE, 11, (7, 1))
        await self.sources.assign(BRIDGE, 11, None)
        await self.sources.cleanup(BRIDGE)
        self.assertFalse(self.owned)
        self.assertEqual(before, self.c.rules[7])

    async def test_unknown_fields_fail_closed(self):
        self.c.rules[7][1] = {**ADMIN, "6": "unknown"}
        with self.assertRaises(ValueError):
            await self.sources.assign(BRIDGE, 11, (7, 1))
        self.assertFalse(self.c.writes)

    async def test_partial_descriptor_read_retains_permission_for_retry(self):
        await self.sources.assign(BRIDGE, 11, (7, 1))
        await self.sources.assign(BRIDGE, 11, None)
        original = self.c.read_attribute

        async def missing(node, path):
            return {} if isinstance(path, list) else await original(node, path)

        self.c.read_attribute = missing
        with self.assertRaises(ValueError):
            await self.sources.cleanup(BRIDGE)
        self.assertEqual(self.owned, [[BRIDGE, 7, 1]])


class ReleaseTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        release_spec = spec_from_file_location(
            "releases", Path(m.__file__).with_name("releases.py")
        )
        cls.releases = module_from_spec(release_spec)
        release_spec.loader.exec_module(cls.releases)

    def test_stable_trv_build(self):
        self.assertEqual(
            self.releases.firmware_version("20261118-081429/v1.5.2@1cf4e423"), "1.5.2"
        )
        for invalid in (
            None,
            "1.5.2",
            "<html>error</html>",
            "20261118-081429/v1.5.2-rc.1@1cf4e423",
            "20261118-081429/v1.5.2@1cf4e423 extra",
        ):
            with self.subTest(invalid=invalid):
                self.assertIsNone(self.releases.firmware_version(invalid))

    async def test_fixed_catalogue_and_invalid_responses(self):
        build = b"20261118-081429/v1.5.2@1cf4e423"

        async def fetch(status, chunks):
            async def parts(_size):
                for chunk in chunks:
                    yield chunk

            session = MagicMock()
            response = MagicMock(status=status)
            response.content.iter_chunked.side_effect = parts
            session.get.return_value.__aenter__.return_value = response
            try:
                return await self.releases.read_catalogue(session)
            finally:
                session.get.assert_called_once_with(
                    self.releases.CATALOGUE, allow_redirects=False
                )

        self.assertEqual(
            await fetch(200, [build[:12], build[12:], b"\r\n"]), build.decode()
        )
        for status, chunks in [
            (302, [build]),
            (206, [build]),
            (200, []),
            (200, [b"\xff"]),
            (200, [build, b"\n" * 100]),
        ]:
            with (
                self.subTest(status=status, chunks=chunks),
                self.assertRaises(ValueError),
            ):
                await fetch(status, chunks)
