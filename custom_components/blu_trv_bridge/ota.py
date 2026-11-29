# SPDX-License-Identifier: Apache-2.0
"""Validate an imported ESP32-S3 application before handing it to Matter Server."""

import hashlib
import struct

MAX_IMAGE = 0x3E0000 + 4096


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
            or version <= running
            or not tags.get(5, 0) <= running <= tags.get(6, 0xFFFFFFFF)
            or tags[4] != len(payload)
            or not 112 <= len(payload) <= 0x3E0000
            or tags[8] != 1
            or tags[9] != hashlib.sha256(payload).digest()
        ):
            raise ValueError(
                "Image target, version, payload size or SHA-256 does not match."
            )
        if (
            payload[0] != 0xE9
            or payload[12:14] != b"\x09\x00"
            or payload[32:36] != b"2T\xcd\xab"
            or payload[48:80].partition(b"\0")[0].decode() != name
            or payload[80:112].partition(b"\0")[0] != b"shelly_blu_bridge"
        ):
            raise ValueError("Image does not contain this bridge's S3 application.")
    except (KeyError, TypeError, IndexError, RecursionError, struct.error) as ex:
        raise ValueError("Malformed Matter image metadata.") from ex
    return {"version": int(version), "name": name}
