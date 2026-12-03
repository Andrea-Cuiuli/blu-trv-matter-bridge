# SPDX-License-Identifier: Apache-2.0
"""Validate a bridge firmware import before handing it to Matter Server."""

import hashlib
import struct

MAX_PAYLOAD = 0x3E0000
MAX_IMAGE = MAX_PAYLOAD + 4096
FIRST_DELTA_VERSION = 6
DELTA_MAGIC = bytes.fromhex("10 de cd fc")


def validate_payload(payload, tags, running):
    if payload.startswith(DELTA_MAGIC):
        base = tags.get(5)
        if not isinstance(base, int) or base < FIRST_DELTA_VERSION or tags.get(6) != base:
            raise ValueError("The patch has invalid base firmware metadata. Select a verified S3 image.")
        if base != running:
            raise ValueError(
                f"This patch requires S3 build {base}. The bridge reports build {running}. "
                f"Select the patch for build {running} or the full S3 image."
            )
        if (
            len(payload) <= 65
            or not any(payload[4:36])
            or payload[36:64] != bytes(28)
            or payload[64] != 4  # sequential detools patch with heatshrink compression
        ):
            raise ValueError("Invalid S3 patch payload. Select a verified patch or the full S3 image.")
        return

    if (
        len(payload) < 144
        or payload[0] != 0xE9
        or payload[12:14] != b"\x09\x00"
        or payload[23] != 1
        or payload[32:36] != b"2T\xcd\xab"
        or payload[48:80].partition(b"\0")[0] != tags[3].encode()
        or payload[80:112].partition(b"\0")[0] != b"shelly_blu_bridge"
        or hashlib.sha256(memoryview(payload)[:-32]).digest() != payload[-32:]
    ):
        raise ValueError("Image does not contain a complete, verified bridge S3 application.")


def validate(image, vendor, product, running):
    from chip.tlv import TLVReader

    if len(image) < 16 or len(image) > MAX_IMAGE:
        raise ValueError("Invalid OTA image size.")
    magic, size, length = struct.unpack_from("<IQI", image)
    if magic != 0x1BEEF11E or not 1 <= length <= 4080:
        raise ValueError("Invalid Matter OTA header.")
    if size != len(image):
        raise ValueError(f"The OTA header declares {size} bytes. The uploaded file contains {len(image)}.")
    try:
        tags = TLVReader(image[16 : 16 + length]).get()["Any"]
        version, name = tags[2], tags[3]
        payload = image[16 + length :]
        if not isinstance(name, str) or not 1 <= len(name.encode()) < 32 or "\0" in name:
            raise ValueError("The OTA image has an invalid software version string.")
        if tags[4] != len(payload) or not 1 <= len(payload) <= MAX_PAYLOAD:
            raise ValueError("The OTA payload size does not match its header or exceeds the S3 slot.")
        if tags[8] != 1:
            raise ValueError("The OTA image must use SHA-256 for its payload digest.")
        if tags[9] != hashlib.sha256(payload).digest():
            raise ValueError("The OTA payload failed its SHA-256 check. Select a fresh copy of the image.")
        if tags[0] != vendor or tags[1] != product:
            raise ValueError(
                f"Image vendor/product IDs are {tags[0]:#06x}/{tags[1]:#06x}. "
                f"The bridge reports {vendor:#06x}/{product:#06x}."
            )
        if not 0 <= version <= 0xFFFFFFFF:
            raise ValueError("The OTA image has an invalid Matter software version.")
        if version <= running:
            raise ValueError(
                f"The image targets S3 build {version}. The bridge reports build {running}. "
                "Only a newer build can be installed."
            )
        if not payload.startswith(DELTA_MAGIC) and not tags.get(5, 0) <= running <= tags.get(6, 0xFFFFFFFF):
            raise ValueError(f"This full image's supported version range excludes S3 build {running}.")
        validate_payload(payload, tags, running)
    except (KeyError, TypeError, IndexError, RecursionError, struct.error) as ex:
        raise ValueError("Malformed Matter image metadata.") from ex
    return {"version": int(version), "name": name}
