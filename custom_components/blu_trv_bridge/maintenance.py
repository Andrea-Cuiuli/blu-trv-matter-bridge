# SPDX-License-Identifier: Apache-2.0
"""Decode this bridge's EndUserSupport log and advertised mechanical action."""

import base64
import re
from dataclasses import dataclass

POLL_STEPS = {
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
}


@dataclass(frozen=True)
class Diagnostic:
    calibrated: int
    errors: int
    rssi: int
    health_until: float
    signal_until: float
    receipt: int
    poll: tuple[str, int, float] | None = None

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
    ):
        raise ValueError("Unrecognized TRV diagnostic log.")
    rows = {}
    endpoints = set()
    for line in lines[1:]:
        fields = line.split()
        poll = None
        if lines[0] == "BLU TRV diagnostics v2":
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
