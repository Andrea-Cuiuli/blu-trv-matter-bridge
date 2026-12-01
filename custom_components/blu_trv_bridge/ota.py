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
        if (
            running < FIRST_DELTA_VERSION
            or tags.get(5) != running
            or tags.get(6) != running
            or len(payload) <= 65
            or not any(payload[4:36])
            or payload[36:64] != bytes(28)
            or payload[64] != 4  # sequential detools patch with heatshrink compression
        ):
            raise ValueError("This patch needs its exact base firmware. Use the full image for this bridge.")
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
    if magic != 0x1BEEF11E or size != len(image) or not 1 <= length <= 4080:
        raise ValueError("Invalid Matter OTA header.")
    try:
        tags = TLVReader(image[16 : 16 + length]).get()["Any"]
        version, name = tags[2], tags[3]
        payload = image[16 + length :]
        if (
            tags[0] != vendor
            or tags[1] != product
            or not running < version <= 0xFFFFFFFF
            or not tags.get(5, 0) <= running <= tags.get(6, 0xFFFFFFFF)
            or tags[4] != len(payload)
            or not 1 <= len(payload) <= MAX_PAYLOAD
            or not isinstance(name, str)
            or not 1 <= len(name.encode()) < 32
            or "\0" in name
            or tags[8] != 1
            or tags[9] != hashlib.sha256(payload).digest()
        ):
            raise ValueError("Image target, version, payload size or SHA-256 does not match.")
        validate_payload(payload, tags, running)
    except (KeyError, TypeError, IndexError, RecursionError, struct.error) as ex:
        raise ValueError("Malformed Matter image metadata.") from ex
    return {"version": int(version), "name": name}
