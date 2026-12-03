# SPDX-License-Identifier: Apache-2.0
"""Prepare the vendor application for the local 1.5.0 to 1.5.2 hardware trial."""

import hashlib
import tempfile
from pathlib import Path
from urllib.request import HTTPRedirectHandler, build_opener

BUILD = b"20261118-081429/v1.5.2@1cf4e423"
BASE = "https://repo.shelly.cloud/firmware/BLE_DEVICES/SBTR-001AEU"
SIZE = 496348
SHA256 = "3021de6071ccb740da71eff647548a87b0c9ac103dd26864eb4327441174e80c"


class SameSource(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def prepare(directory):
    opener = build_opener(SameSource())

    def read(suffix, limit):
        with opener.open(BASE + suffix, timeout=30) as response:
            if response.status != 200:
                raise ValueError("Incomplete Shelly download")
            return response.read(limit + 1)

    if read(".txt", 128).rstrip(b"\r\n") != BUILD:
        raise ValueError("The vendor catalogue has moved past the tested pilot release")
    image = read(".gbl", SIZE)
    if len(image) != SIZE or hashlib.sha256(image).hexdigest() != SHA256:
        raise ValueError(
            "The downloaded image differs from the verified pilot application"
        )
    directory.mkdir(exist_ok=True, parents=True)
    target = directory / "trv_1_5_2.gbl"
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as staged:
        try:
            staged.write(image)
            staged.close()
            Path(staged.name).replace(target)
        finally:
            Path(staged.name).unlink(missing_ok=True)
    print(target)


if __name__ == "__main__":
    prepare(Path(__file__).resolve().parents[1] / "build" / "trv-pilot")
