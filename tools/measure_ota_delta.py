# SPDX-License-Identifier: Apache-2.0
"""Measure a wireless patch between two local bridge OTA images."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import struct
import tempfile


def s3_application(path):
    image = path.read_bytes()
    if len(image) < 16:
        raise ValueError(f"{path.name}: incomplete Matter header")
    magic, size, header = struct.unpack_from("<IQI", image)
    if magic != 0x1BEEF11E or size != len(image) or not 1 <= header <= 4080:
        raise ValueError(f"{path.name}: invalid Matter container")
    app = image[16 + header:]
    if not (144 <= len(app) <= 0x3E0000 and app[0] == 0xE9 and app[12:14] == b"\x09\0"
            and app[23] == 1 and app[32:36] == b"2T\xcd\xab"
            and app[80:112].split(b"\0", 1)[0] == b"shelly_blu_bridge"
            and hashlib.sha256(app[:-32]).digest() == app[-32:]):
        raise ValueError(f"{path.name}: expected a complete ESP32-S3 bridge image with its validation hash")
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    import detools

    base = s3_application(args.base)
    target = s3_application(args.target)
    with tempfile.TemporaryFile() as diff:
        detools.create_patch(io.BytesIO(base), io.BytesIO(target), diff, compression="heatshrink")
        # Espressif's patch format has a 64-byte header including the base
        # application's embedded validation digest. The body is a detools stream.
        patch_size = 64 + diff.tell()
        diff.seek(0)
        recovered = io.BytesIO()
        detools.apply_patch(io.BytesIO(base), diff, recovered)
        if recovered.getvalue() != target:
            raise ValueError("Reconstructed target differs from the original application")
    print(json.dumps({"target_application_bytes": len(target), "delta_payload_bytes": patch_size,
                      "reduction_percent": round(100 * (1 - patch_size / len(target)), 2),
                      "verified_target_sha256": hashlib.sha256(target).hexdigest()}))


if __name__ == "__main__":
    main()
