# SPDX-License-Identifier: Apache-2.0
"""Validate S3 firmware imports and read the bridge's Matter OTA requestor."""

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


async def read_status(client, node_id):
    """Read the S3 requestor directly, including its retained events on schema 14."""
    paths = ["0/40/9", "0/42/1", "0/42/2", "0/42/3"]
    events = []
    history = "available"
    if client.server_info.schema_version >= 14 and hasattr(client, "read"):
        report = await client.read(
            node_id, attribute_paths=paths, event_paths=[{"path": "0/42/*"}]
        )
        attrs = report.attributes
        if report.event_status:
            history = "incomplete"
        # A requestor retains a bounded history, which may span multiple installs.
        for event in sorted(report.events, key=lambda e: e.event_number):
            if (event.node_id, event.endpoint_id, event.cluster_id) != (node_id, 0, 42):
                continue
            names = {
                0: ("previousState", "newState", "reason", "targetSoftwareVersion"),
                1: ("softwareVersion",),
                2: (
                    "softwareVersion",
                    "bytesDownloaded",
                    "progressPercent",
                    "platformCode",
                ),
            }.get(event.event_id)
            if names is None or not isinstance(event.data, dict):
                continue
            values = {
                name: event.data.get(name, event.data.get(str(tag)))
                for tag, name in enumerate(names)
            }
            events.append(
                {
                    "number": str(event.event_number),
                    "type": event.event_id,
                    **{
                        key: value if type(value) is int else None
                        for key, value in values.items()
                    },
                }
            )
    else:
        attrs = await client.read_attribute(node_id, paths)
        history = "unsupported"
    if type(attrs.get("0/40/9")) is not int or type(attrs.get("0/42/2")) is not int:
        raise ValueError("The S3 did not report its running build and update state.")
    return {
        "build": attrs["0/40/9"],
        "state": attrs["0/42/2"],
        "possible": attrs.get("0/42/1"),
        "progress": attrs.get("0/42/3"),
        "history": history,
        "events": events[-12:],
    }
