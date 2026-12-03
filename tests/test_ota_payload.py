# SPDX-License-Identifier: Apache-2.0
"""Cover the two payload formats without requiring an installed HA instance."""

import hashlib
import importlib.util
from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "custom_components/blu_trv_bridge/ota.py"
spec = importlib.util.spec_from_file_location("bridge_ota", SOURCE)
ota = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ota)


class OtaPayloadTests(unittest.TestCase):
    def setUp(self):
        self.tags = {3: "0.4.0", 5: 6, 6: 6}
        self.patch = ota.DELTA_MAGIC + bytes(range(32)) + bytes(28) + b"\x04\x01\x02"

    def test_patch_requires_exact_delta_capable_base(self):
        ota.validate_payload(self.patch, self.tags, 6)
        for running, bounds in [(5, (5, 5)), (7, (6, 6)), (6, (5, 6)), (6, (6, 7)), (6, (None, None))]:
            tags = {3: "0.4.0", 5: bounds[0], 6: bounds[1]}
            with self.subTest(running=running, bounds=bounds), self.assertRaises(ValueError):
                ota.validate_payload(self.patch, tags, running)

    def test_rejects_bad_patch_headers(self):
        for bad in (self.patch[:64], self.patch[:4] + bytes(32) + self.patch[36:],
                    self.patch[:63] + b"x" + self.patch[64:], self.patch[:64] + b"bad"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ota.validate_payload(bad, self.tags, 6)

    def test_build_7_patch_on_recovery_build_8_reports_both_versions(self):
        with self.assertRaisesRegex(ValueError, r"requires S3 build 7\. The bridge reports build 8"):
            ota.validate_payload(self.patch, {5: 7, 6: 7}, 8)
        ota.validate_payload(self.patch, {5: 8, 6: 8}, 8)

    def test_full_image_checks_target_descriptor_and_esp_image_hash(self):
        app = bytearray(144)
        app[0], app[12], app[23] = 0xE9, 9, 1
        app[32:36] = b"2T\xcd\xab"
        app[48:53] = b"0.4.0"
        app[80:97] = b"shelly_blu_bridge"
        image = bytes(app) + hashlib.sha256(app).digest()
        for running in (5, 6):
            ota.validate_payload(image, {3: "0.4.0"}, running)
        for bad, name in [(image, "0.4.1"), (image[:-1] + bytes([image[-1] ^ 1]), "0.4.0")]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                ota.validate_payload(bad, {3: name}, 6)
