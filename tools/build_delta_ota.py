# SPDX-License-Identifier: Apache-2.0
"""Create a standard Matter OTA file applicable to one exact S3 base version."""
import argparse
import hashlib
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile

from measure_ota_delta import s3_application, verified_patch


def load_release(path, reader):
    image = path.read_bytes()
    payload = s3_application(path, image)
    end = 16 + struct.unpack_from("<I", image, 12)[0]
    tags = reader(image[16:end]).get()["Any"]
    if (tags[4] != len(payload) or tags[8] != 1 or tags[9] != hashlib.sha256(payload).digest()
            or tags[3] != payload[48:80].split(b"\0", 1)[0].decode()):
        raise ValueError("Matter metadata differs from the S3 application")
    return payload, tags


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    tool = Path(os.environ["ESP_MATTER_PATH"]) / "connectedhomeip/connectedhomeip/src/app/ota_image_tool.py"
    reader = runpy.run_path(str(tool))["TLVReader"]
    base, old = load_release(args.base, reader)
    target, new = load_release(args.target, reader)
    if (old[0], old[1]) != (new[0], new[1]) or not 6 <= old[2] < new[2]:
        raise ValueError("Expected the same VID/PID and a newer target for a delta-capable base (6 or later)")
    if not new.get(5, 0) <= old[2] <= new.get(6, 0xFFFFFFFF):
        raise ValueError("Target applicability excludes this base")
    output = args.target.with_name(f"{args.target.stem}-from-{old[2]}.ota")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        diff = Path(tmp) / "payload.bin"
        diff.write_bytes(verified_patch(base, target))
        if diff.stat().st_size >= len(target):
            raise ValueError("The full image is smaller; import it directly")
        candidate = Path(tmp) / "update.ota"
        subprocess.run([sys.executable, str(tool), "create", "-v", str(new[0]), "-p", str(new[1]),
                        "-vn", str(new[2]), "-vs", new[3], "-da", "sha256", "-mi", str(old[2]),
                        "-ma", str(old[2]), str(diff), str(candidate)], check=True)
        candidate.replace(output)
    print(f"{output} ({output.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
