# SPDX-License-Identifier: Apache-2.0
import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

spec = spec_from_file_location(
    "trv_discovery",
    Path(__file__).resolve().parents[1]
    / "custom_components/blu_trv_bridge/discovery.py",
)
discovery = module_from_spec(spec)
spec.loader.exec_module(discovery)


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def test_endpoint_evidence_without_feature_maps(self):
        self.assertTrue(discovery.physical({"11/29/1": [57, 129, 513]}, 11))
        self.assertTrue(
            discovery.physical({"11/57/5": "TRV", "11/129/6": 0, "11/513/0": None}, 11)
        )
        self.assertFalse(discovery.physical({"2/29/1": [57, 129, 513]}, 2))
        self.assertFalse(discovery.physical({"11/29/1": [57, 129], "11/513/0": 0}, 11))
        self.assertEqual(
            discovery.endpoint_uid({"11/57/18": "TRV/head-1"}, 11), "TRV/head-1"
        )
        self.assertIsNone(discovery.endpoint_uid({"11/57/18": ""}, 11))

    async def test_root_can_supply_missing_aggregator_endpoint(self):
        node = SimpleNamespace(node_id=29, node_data=SimpleNamespace(attributes={}))
        client = SimpleNamespace(
            read_attribute=AsyncMock(
                side_effect=[
                    {"0/29/3": [1, 2, 11], "1/29/3": [2]},
                    {"11/29/1": [57, 129, 513], "11/57/18": "abc"},
                ]
            )
        )
        inventory = await discovery.read_inventory(client, node)
        self.assertIn(11, inventory["1/29/3"])
        self.assertTrue(discovery.physical(inventory, 11))
        self.assertIn("11/57/18", client.read_attribute.await_args.args[1])
        self.assertNotIn("2/57/18", client.read_attribute.await_args.args[1])

    def test_only_advertised_pairing_actions_match(self):
        row = {"0": 1, "1": "Pair TRV (valve only)", "3": 1, "4": 1}
        self.assertEqual(discovery.pairing_modes([row]), ["valve_only"])
        for change in [{"0": 42}, {"1": "Unrelated action"}, {"3": 2}, {"4": 2}]:
            self.assertEqual(discovery.pairing_modes([{**row, **change}]), [])
