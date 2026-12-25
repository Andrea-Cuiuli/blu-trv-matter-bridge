# SPDX-License-Identifier: Apache-2.0
import base64
import sys
import unittest
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "custom_components/blu_trv_bridge")
)
from maintenance import has_calibration, parse_log

UID = "ab" * 16


def response(*rows, version=1):
    data = (
        f"BLU TRV diagnostics v{version}\n" + "".join(row + "\n" for row in rows)
    ).encode()
    return {"status": 0, "logContent": base64.b64encode(data).decode()}


class MaintenanceTest(unittest.TestCase):
    def test_command_receipt_is_separate_from_fresh_opening(self):
        prefix = f"11 {UID} 1 0 -51 610 610 0 5 0 20 "

        def valve(suffix):
            return parse_log(response(prefix + suffix, version=3), 100)[11, UID].valve

        # A previous Close succeeded, then a later observation found a real opening.
        current = valve("0c01e000f00000c10")
        self.assertEqual((current.level, current.valid_until), (12, 130))
        self.assertEqual(
            (current.target, current.stage, current.result), (0, "verified", 0)
        )
        self.assertEqual(
            (current.minimum, current.boost, current.override), (12, True, False)
        )
        failed = valve("ff000000d0017ffff")
        self.assertEqual(
            (failed.level, failed.stage, failed.result), (None, "delayed readback", 23)
        )
        self.assertIsNone(failed.minimum)
        self.assertIsNone(failed.override)
        for bad in (
            "ff001000d0017ffff",
            "00001000f0001ffff",
            "65001000f0000ffff",
            "00277000f0000ffff",
            "00001000f000064ff",
            "00",
            "0000165100000ff22",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                valve(bad)

    def test_v3_capacity_and_expiry(self):
        rows = [
            f"{ep} {UID} -1 255 -127 630 630 5 15 65535 65535 64276640e0001ffff"
            for ep in range(65530, 65534)
        ]
        report = response(*rows, version=3)
        self.assertLess(len(base64.b64decode(report["logContent"])), 400)
        parsed = parse_log(report, 70)
        self.assertEqual(len(parsed), 4)
        self.assertEqual(parsed[65533, UID].valve.valid_until, 700)
        self.assertIsNone(parsed[65533, UID].readings(700)["errors"])

    def test_expiry_and_identities(self):
        rows = parse_log(
            response(f"11 {UID} 0 1 -62 100 200 3", f"17 {UID} -1 -1 127 0 0 0"), 50
        )
        trv = rows[11, UID]
        self.assertEqual(
            trv.readings(50),
            {"calibrated": False, "errors": 1, "rssi": -62, "calibration_request": 3},
        )
        self.assertIsNone(trv.readings(50.15)["calibrated"])
        self.assertEqual(trv.readings(50.15)["rssi"], -62)
        self.assertIsNone(trv.readings(50.21)["rssi"])
        self.assertIsNone(rows[17, UID].readings(50)["rssi"])
        self.assertIsNone(trv.poll)

    def test_four_full_link_records_fit_the_matter_log(self):
        rows = [
            f"{ep} {UID} -1 65535 -127 630000 630000 5 configuring 65535 65535"
            for ep in range(65530, 65534)
        ]
        report = response(*rows, version=2)
        self.assertLess(len(base64.b64decode(report["logContent"])), 400)
        records = parse_log(report, 70000)
        self.assertEqual(len(records), 4)
        self.assertEqual(records[65533, UID].poll, ("configuring", 65535, 4465))

    def test_unavailable_valve_retains_bonded_poll_result(self):
        row = f"11 {UID} -1 -1 127 0 0 0"
        report = parse_log(response(row + " security 23 10", version=2), 50)
        self.assertEqual(report[11, UID].poll, ("security", 23, 40))
        self.assertIsNone(report[11, UID].readings(50)["rssi"])
        for suffix in (
            "",
            " unexpected 0 0",
            " reading -3 0",
            " reading 0 -1",
            " reading 65536 0",
            " reading 0 65536",
            " waiting -1 0 extra",
        ):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                parse_log(response(row + suffix, version=2), 50)

    def test_rejects_malformed_and_ambiguous_reports(self):
        row = f"11 {UID} 1 0 -43 100 100 0"
        for value in (
            response(row, row),
            response(row.replace("-43", "100")),
            response(row.replace(UID, "other")),
            response(row.replace(" 100 ", " -1 ")),
            {"0": 2, "1": b""},
            {"0": 0, "1": b"partial"},
            response(*[row] * 5),
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_log(value, 0)
        self.assertEqual(parse_log({"0": 1, "1": b"BLU TRV diagnostics v1\n"}, 0), {})

    def test_individual_calibration_target_and_supported_command(self):
        actions = [{"0": 11, "1": "Calibrate TRV", "3": 11, "4": 1}]
        lists = [{"0": 11, "3": [11]}]
        self.assertTrue(has_calibration(actions, lists, 11))
        for candidate in ([], [{"0": 11, "3": [11, 12]}], [{"0": 12, "3": [11]}]):
            self.assertFalse(has_calibration(actions, candidate, 11))
        for k, v in (("4", 2), ("3", 1), ("1", "Pair TRV (regulated)")):
            self.assertFalse(has_calibration([dict(actions[0], **{k: v})], lists, 11))
