# SPDX-License-Identifier: Apache-2.0
"""Stable firmware catalogue used by the stock gateway for the BLU TRV."""

import asyncio
import hashlib
import re

CATALOGUE = "https://repo.shelly.cloud/firmware/BLE_DEVICES/SBTR-001AEU.txt"
UPDATE_GUIDE = "https://shelly-api-docs.shelly.cloud/docs-ble/common/#support-over-the-air-firmware-update-ota"
BUILD = re.compile(
    r"[0-9]{8}-[0-9]{6}/v([0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3})@[0-9a-f]{6,40}"
)


def firmware_version(build):
    match = BUILD.fullmatch(build) if isinstance(build, str) else None
    return match.group(1) if match else None


async def read_catalogue(session):
    async with (
        asyncio.timeout(12),
        session.get(CATALOGUE, allow_redirects=False) as response,
    ):
        response.raise_for_status()
        data = bytearray()
        async for part in response.content.iter_chunked(128):
            data.extend(part)
            if len(data) > 128:
                raise ValueError("Shelly's firmware build ID exceeds 128 bytes.")
        build = data.decode("ascii").rstrip("\r\n")
        if response.status != 200 or not firmware_version(build):
            raise ValueError("Shelly returned an unrecognized TRV firmware build.")
        return build


async def verify_model_image(session, build, expected_sha256):
    """Match the bridge's staged image against the model file Shelly serves at install time."""
    if not firmware_version(build) or not re.fullmatch(
        r"[a-f0-9]{64}", expected_sha256
    ):
        raise ValueError("Invalid TRV firmware identity.")
    image = await read_model_image(session, build)
    if hashlib.sha256(image).hexdigest() != expected_sha256:
        raise ValueError("The vendor firmware changed. Check for an update again.")


async def read_model_image(session, build):
    """Fetch only the official model file and confirm the catalogue still names the build."""
    if not firmware_version(build):
        raise ValueError("Invalid TRV firmware identity.")
    image = bytearray()
    async with (
        asyncio.timeout(30),
        session.get(
            CATALOGUE.removesuffix(".txt") + ".gbl", allow_redirects=False
        ) as response,
    ):
        response.raise_for_status()
        if response.status != 200:
            raise ValueError("Shelly did not return the model firmware.")
        async for part in response.content.iter_chunked(16384):
            if len(image) + len(part) > 2 * 1024 * 1024:
                raise ValueError("The vendor image exceeds the supported size.")
            image.extend(part)
    if not image or await read_catalogue(session) != build:
        raise ValueError("The vendor firmware changed. Check for an update again.")
    return image
