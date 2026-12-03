#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Wrap the compiled S3 application using its generated build configuration."""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path("firmware/build"))
    build = parser.parse_args().build
    desc = json.loads((build / "project_description.json").read_text())
    config = json.loads((build / "config/sdkconfig.json").read_text())
    args = (build / "esp-idf/chip/args.gn").read_text()
    version = re.search(
        r"^chip_config_software_version_number = (\d+)$", args, re.MULTILINE
    )[1]
    if desc["project_name"] != "shelly_blu_bridge" or desc["target"] != "esp32s3":
        raise ValueError("Expected a BLU TRV Bridge ESP32-S3 application build.")
    if int(version) >= 6 and not config.get("ENABLE_DELTA_OTA"):
        raise ValueError(
            "This software version requires the delta receiver. Regenerate firmware/sdkconfig "
            "from the project defaults and rebuild before wrapping the application."
        )
    if int(version) >= 12 and not all(
        config.get(setting)
        for setting in (
            "SPIRAM_MODE_OCT",
            "SPIRAM_USE_CAPS_ALLOC",
            "OPENTHREAD_DNS64_CLIENT",
            "MBEDTLS_HAVE_TIME_DATE",
            "MBEDTLS_CERTIFICATE_BUNDLE",
        )
    ):
        raise ValueError(
            "Regenerate the S3 sdkconfig from the project defaults to enable runtime TRV staging."
        )
    tool = (
        Path(os.environ["ESP_MATTER_PATH"])
        / "connectedhomeip/connectedhomeip/src/app/ota_image_tool.py"
    )
    output = build / f"blu-trv-bridge-s3-{desc['project_version']}.ota"
    subprocess.run(
        [
            sys.executable,
            str(tool),
            "create",
            "-v",
            str(config["DEVICE_VENDOR_ID"]),
            "-p",
            str(config["DEVICE_PRODUCT_ID"]),
            "-vn",
            version,
            "-vs",
            desc["project_version"],
            "-da",
            "sha256",
            str(build / desc["app_bin"]),
            str(output),
        ],
        check=True,
    )
    print(output)


if __name__ == "__main__":
    main()
