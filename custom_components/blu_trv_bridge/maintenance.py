# SPDX-License-Identifier: Apache-2.0
"""Decode this bridge's EndUserSupport log and advertised mechanical action."""

import base64
import re
from dataclasses import dataclass

# Stable v3 order from format_trv_diagnostics. v2 uses the strings directly.
POLL_STEPS = (
    "waiting",
    "queued",
    "connecting",
    "security",
    "services",
    "reading",
    "configuring",
    "binding",
    "local_key",
    "scanning",
    "advertising",
    "link_busy",
    "ble_scan",
    "ble_unsynced",
    "ble_busy",
    "invalid",
)

POSITION_STAGES = (
    "none",
    "Bluetooth connection",
    "bond verification",
    "service discovery",
    "target read",
    "opening read",
    "calibration read",
    "regulator read",
    "fault read",
    "preflight checks",
    "write submission",
    "write acknowledgement",
    "first readback",
    "delayed readback",
    "position mismatch",
    "verified",
)


@dataclass(frozen=True)
class ValveObservation:
    level: int | None
    valid_until: float
    target: int
    stage: str
    result: int
    minimum: int | None
    boost: bool | None
    override: bool | None

    @classmethod
    def decode(cls, text, now):
        # 17 hex digits keep four enrollments inside Matter's 400-byte limit.
        if not re.fullmatch("[0-9a-f]{17}", text):
            raise ValueError("Invalid valve observation.")
        level, ttl, target, stage, result, minimum, boost, override = (
            int(text[a:b], 16)
            for a, b in (
                (0, 2),
                (2, 5),
                (5, 7),
                (7, 9),
                (9, 13),
                (13, 15),
                (15, 16),
                (16, 17),
            )
        )
        if (
            (level > 100 and level != 255)
            or ttl > 630
            or (level == 255 and ttl)
            or target > 100
            or stage >= len(POSITION_STAGES)
            or (stage == 0 and (target or result))
            or (stage == 15 and result)
            or (minimum > 99 and minimum != 255)
            or boost not in (0, 1, 15)
            or override not in (0, 1, 15)
        ):
            raise ValueError("Out-of-range valve observation.")
        return cls(
            None if level == 255 else level,
            now + ttl,
            target,
            POSITION_STAGES[stage],
            result,
            None if minimum == 255 else minimum,
            None if boost == 15 else bool(boost),
            None if override == 15 else bool(override),
        )


@dataclass(frozen=True)
class Diagnostic:
    calibrated: int
    errors: int
    rssi: int
    health_until: float
    signal_until: float
    receipt: int
    poll: tuple[str, int, float] | None = None
    valve: ValveObservation | None = None

    def readings(self, now):
        return {
            "calibrated": bool(self.calibrated)
            if self.calibrated >= 0 and now < self.health_until
            else None,
            "errors": self.errors
            if self.errors >= 0 and now < self.health_until
            else None,
            "rssi": self.rssi if self.rssi != 127 and now < self.signal_until else None,
            "calibration_request": self.receipt,
        }


def diagnostic_lines(response):
    if not isinstance(response, dict):
        raise TypeError("Expected a Matter diagnostic response object.")
    fields = {str(k): v for k, v in response.items()}
    status = fields.get("status", fields.get("0"))
    content = fields.get("logContent", fields.get("1"))
    if type(status) is not int or status not in (0, 1):
        raise ValueError("Bridge diagnostics are unavailable.")
    if isinstance(content, str) and len(content) <= 536:
        content = base64.b64decode(content, validate=True)
    if (
        not isinstance(content, bytes)
        or len(content) > 400
        or not content.endswith(b"\n")
    ):
        raise ValueError("Invalid diagnostic log payload.")
    return content.decode("ascii").splitlines()


def parse_log(response, now):
    lines = diagnostic_lines(response)
    if not 1 <= len(lines) <= 5 or lines[0] not in (
        "BLU TRV diagnostics v1",
        "BLU TRV diagnostics v2",
        "BLU TRV diagnostics v3",
    ):
        raise ValueError("Unrecognized TRV diagnostic log.")
    rows = {}
    endpoints = set()
    for line in lines[1:]:
        fields = line.split()
        poll = None
        valve = None
        if lines[0] == "BLU TRV diagnostics v3":
            if len(fields) != 12 or not 0 <= int(fields[8]) < len(POLL_STEPS):
                raise ValueError("Invalid v3 diagnostic record.")
            valve = ValveObservation.decode(fields.pop(), now)
            fields[8] = POLL_STEPS[int(fields[8])]
            for idx in (5, 6):
                fields[idx] = int(fields[idx]) * 1000
        if lines[0] != "BLU TRV diagnostics v1":
            if len(fields) != 11:
                raise ValueError("Invalid TRV link record.")
            step, result, age = fields[8:]
            result, age = int(result), int(age)
            if (
                step not in POLL_STEPS
                or not -2 <= result <= 65535
                or not 0 <= age <= 65535
            ):
                raise ValueError("Invalid TRV link observation.")
            poll = (step, result, now - age)
            fields = fields[:8]
        ep, uid, cal, errors, signal, health_ms, signal_ms, receipt = fields
        ep, cal, errors, signal, health_ms, signal_ms, receipt = map(
            int, (ep, cal, errors, signal, health_ms, signal_ms, receipt)
        )
        if (
            not 10 <= ep < 65535
            or ep in endpoints
            or not re.fullmatch("[0-9a-f]{32}", uid)
            or cal not in (-1, 0, 1)
            or not -1 <= errors <= 65535
            or not (-127 <= signal <= 20 or signal == 127)
            or not 0 <= receipt <= 5
            or not 0 <= health_ms <= 630000
            or not 0 <= signal_ms <= 630000
        ):
            raise ValueError("Invalid TRV diagnostic record.")
        endpoints.add(ep)
        rows[ep, uid] = Diagnostic(
            cal,
            errors,
            signal,
            now + health_ms / 1000,
            now + signal_ms / 1000,
            receipt,
            poll,
            valve,
        )
    return rows


def has_action(actions, lists, ep, action_id, name, *, command_bit=1):
    def fields(rows):
        return (
            {str(k): v for k, v in row.items()} for row in rows if isinstance(row, dict)
        )

    return (
        isinstance(actions, list)
        and isinstance(lists, list)
        and any(
            row.get("0") == action_id
            and row.get("1") == name
            and row.get("3") == ep
            and type(row.get("4")) is int
            and row["4"] & command_bit
            for row in fields(actions)
        )
        and any(row.get("0") == ep and row.get("3") == [ep] for row in fields(lists))
    )


def has_calibration(actions, lists, ep):
    return has_action(actions, lists, ep, ep, "Calibrate TRV")
