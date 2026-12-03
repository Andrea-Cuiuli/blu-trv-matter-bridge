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


def response(*rows):
    data = ("BLU TRV diagnostics v1\n" + "".join(row + "\n" for row in rows)).encode()
    return {"status": 0, "logContent": base64.b64encode(data).decode()}


class MaintenanceTest(unittest.TestCase):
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
