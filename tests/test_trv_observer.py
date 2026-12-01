# SPDX-License-Identifier: Apache-2.0
import json
import unittest
from unittest.mock import Mock

from tools.observe_trv import BLOCK_REASONS, compare, IncompleteSample, snapshot


THREAD = "Thread role=3 heap=89000 minimum_heap=82000 publish_rejections=0"
EMPTY = "No completed position requests since reboot"


def diag(completed, blocked=0):
    return (f"{THREAD}\nPhysical TRV slot=0 endpoint=11 reachable=1 confirmed_position=0 "
            f"age_ms=400 blocked_commands={blocked} matter_completed={completed} last_result=0 "
            "reachability_losses=0 identity_verified=1\n")


def entry(slot=0, operation="matter_position", target=26):
    return ("TRV probe state=done result=0 elapsed_ms=15083 host_bonding=1\n"
            f"TRV operation={operation} slot={slot} encrypted=1 bonded=1 authenticated=0\n"
            f"TRV position submitted=1 acknowledged=1 first={target} later={target} expected=49 "
            f"target={target} preflight=49\n")


def sample(uptime, completed=0, history=EMPTY, *, blocked=0, end_count=None, end_uptime=None, details=""):
    def clock(value):
        return f"Commissioning window_open=0 uptime_ms={value}\n"

    read = Mock(side_effect=[
        clock(uptime), diag(completed, blocked), history,
        diag(completed if end_count is None else end_count, blocked) + details,
        clock(uptime if end_uptime is None else end_uptime),
    ])
    result = snapshot(read, 0)
    assert [c.args[0] for c in read.call_args_list] == [
        "commissioning status", "diag", "trv_position history", "diag", "commissioning status",
    ]
    return result


class ObservationTests(unittest.TestCase):
    def test_position_blocks_across_firmware_versions(self):
        prefix = "Physical position blocks slot=0 endpoint=11 "
        empty = " ".join(f"{key}=0" for key in BLOCK_REASONS)
        first = sample(10_000, details=f"{prefix}{empty} last=none last_ms=0 last_target=-1")
        self.assertIsNone(first["last_block"])
        last = empty.replace("pending=0", "pending=2").replace("ble_busy=0", "ble_busy=1")
        second = sample(40_000, blocked=3, details=f"{prefix}{last} last=pending last_ms=37000 last_target=0")
        delta = compare(first, second, 30_000)["delta"]
        self.assertEqual((delta["blocked_by_reason"]["pending"], delta["blocked_by_reason"]["ble_busy"]), (2, 1))
        self.assertEqual(second["last_block"], {"reason": "pending", "uptime_ms": 37000, "target": 0})
        self.assertNotIn("blocked_by_reason", compare(sample(10_000), second, 30_000)["delta"])
        for bad in [empty, last.replace("pending=2", "pending=1"), last.replace("invalid=0", ""),
                    last.replace("ble_busy=1", "ble_busy=-1")]:
            with self.subTest(bad=bad), self.assertRaises(IncompleteSample):
                sample(40_000, blocked=3, details=f"{prefix}{bad} last=pending last_ms=37000 last_target=0")

    def test_baseline_empty_and_idle_windows(self):
        first = sample(10_000)
        self.assertEqual(compare(None, first, 0), {"window": "baseline"})
        second = sample(40_000, blocked=1)
        result = compare(first, second, 30_000)
        self.assertEqual(result["delta"], {"matter_completed": 0, "blocked_commands": 1, "reachability_losses": 0})
        self.assertEqual(result["new_operations"], [])

    def test_history_is_newest_first_and_evicted_operations_are_counted(self):
        first = sample(10_000)
        history = entry(target=0) + entry(target=26) + "unrelated private text\n"
        second = sample(110_000, 3, history)
        result = compare(first, second, 100_000)
        self.assertEqual([op["target"] for op in result["new_operations"]], [26, 0])
        self.assertEqual(result["missing_operations"], 1)
        self.assertNotIn("private", json.dumps(second))
        third = sample(140_000, 3, history)
        self.assertEqual(compare(second, third, 30_000)["new_operations"], [])

    def test_other_slot_and_usb_commands_can_displace_history(self):
        current = sample(40_000, 1, entry(slot=1) + entry(operation="set_position"))
        result = compare(sample(10_000), current, 30_000)
        self.assertEqual(result["missing_operations"], 1)
        self.assertEqual(result["new_operations"], [])

    def test_failed_attempt_retains_the_requested_and_observed_values(self):
        failed = entry(target=26).replace("result=0", "result=11").replace("first=26 later=26", "first=25 later=-1")
        current = sample(40_000, 1, failed)
        result = compare(sample(10_000), current, 30_000)
        op, = result["new_operations"]
        self.assertEqual((op["result"], op["target"], op["first"], op["later"]), (11, 26, 25, -1))
        self.assertEqual(result["missing_operations"], 0)

    def test_counter_drop_endpoint_change_and_restart_after_gap_break_continuity(self):
        previous = sample(10_000, 2, entry())
        for current, elapsed in [(sample(5_000), 30_000), (sample(40_000, 1, entry()), 30_000),
                                 (sample(40_000, 4, entry()), 150_000)]:
            self.assertEqual(compare(previous, current, elapsed), {"window": "continuity_unknown"})
        changed = sample(40_000, 2, entry())
        changed["trv"]["endpoint"] = 12
        self.assertEqual(compare(previous, changed, 30_000), {"window": "continuity_unknown"})

    def test_racing_completion_reboot_and_partial_read_are_incomplete(self):
        for kwargs in [{"end_count": 1}, {"end_uptime": 10}, {"history": "timed out"},
                       {"history": entry().split("TRV position")[0]},
                       {"history": entry().split("\n", 1)[1] + entry()}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(IncompleteSample):
                sample(50_000, **kwargs)
