# SPDX-License-Identifier: Apache-2.0
"""Record bounded, read-only USB observations of an enrolled physical TRV."""

import argparse
from datetime import datetime, timezone
import json
import re
import time


class IncompleteSample(ValueError):
    """The console did not supply a consistent sample."""


COUNTERS = ("matter_completed", "blocked_commands", "reachability_losses")
BLOCK_REASONS = ("unavailable", "valve_fault", "pending", "ble_scan", "ble_unsynced", "ble_busy", "invalid")
TRV_FIELDS = ("slot", "endpoint", "reachable", "confirmed_position", "age_ms", *COUNTERS,
              "last_result", "identity_verified")


def numbers(line, keys):
    fields = dict(re.findall(r"\b(\w+)=(-?\d+)(?=\s|$)", line))
    if not fields.keys() >= set(keys):
        raise IncompleteSample("missing numeric fields")
    return {key: int(fields[key]) for key in keys}


def record(reply, prefix, keys):
    for line in reply.splitlines():
        if prefix in line:
            return numbers(line[line.index(prefix):], keys)
    raise IncompleteSample("missing console record")


def position_history(reply, slot):
    prefix, *blocks = reply.split("TRV probe state=")
    if "TRV operation=" in prefix or "TRV position submitted=" in prefix or len(blocks) > 2:
        raise IncompleteSample("incomplete position history")
    if not blocks and "No completed position requests since reboot" not in prefix:
        raise IncompleteSample("missing position history")
    history = []
    for block in blocks:
        if not block.startswith("done "):
            raise IncompleteSample("incomplete position history")
        status = numbers(block.splitlines()[0], ("result", "elapsed_ms"))
        link = record(block, "TRV operation=", ("slot", "encrypted", "bonded"))
        position = record(block, "TRV position submitted=", (
            "expected", "preflight", "target", "submitted", "acknowledged", "first", "later",
        ))
        if "TRV operation=set_position " in block:
            continue
        if "TRV operation=matter_position " not in block:
            raise IncompleteSample("unknown position operation")
        if link["slot"] == slot:
            history.append({**status, **link, **position})
    return history


def position_blocks(diag, trv, uptime_ms):
    if "Physical position blocks slot=" not in diag:
        return {}  # Earlier firmware only has the aggregate counter.
    prefix = f"Physical position blocks slot={trv['slot']} endpoint={trv['endpoint']} "
    for line in diag.splitlines():
        if prefix not in line:
            continue
        line = line.partition(prefix)[2]
        counts = numbers(line, BLOCK_REASONS)
        last = numbers(line, ("last_ms", "last_target"))
        match = re.search(r"\blast=(\w+)(?=\s|$)", line)
        if (min(counts.values()) < 0 or (sum(counts.values()) & 0xFFFFFFFF) != trv["blocked_commands"]
                or not match or match[1] not in ("none", *BLOCK_REASONS)):
            break
        if match[1] == "none":
            if any(counts.values()) or last != {"last_ms": 0, "last_target": -1}:
                break
            latest = None
        else:
            if not (0 <= last["last_ms"] <= uptime_ms and 0 <= last["last_target"] <= 100):
                break
            latest = {"reason": match[1], "uptime_ms": last["last_ms"], "target": last["last_target"]}
        return {"blocked_by_reason": counts, "last_block": latest}
    raise IncompleteSample("inconsistent position rejection diagnostics")


def snapshot(read, slot):
    def uptime():
        reply = read("commissioning status")
        return record(reply, "Commissioning window_open=", ("uptime_ms",))["uptime_ms"]

    def trv(diag):
        return record(diag, f"Physical TRV slot={slot} ", TRV_FIELDS)

    start = uptime()
    start_time = time.monotonic()
    before = trv(read("diag"))
    history = position_history(read("trv_position history"), slot)
    diag = read("diag")
    after = trv(diag)
    end = uptime()
    elapsed_ms = (time.monotonic() - start_time) * 1000
    if (end < start or abs(end - start - elapsed_ms) > 2000
            or before["endpoint"] != after["endpoint"]
            or before["matter_completed"] != after["matter_completed"]):
        raise IncompleteSample("boot, endpoint or command count changed during sample")
    thread = record(diag, "Thread role=", ("role", "heap", "minimum_heap", "publish_rejections"))
    return {"uptime_ms": end, "thread": thread, "trv": after, "retained": history,
            **position_blocks(diag, after, end)}


def compare(previous, current, elapsed_ms):
    if previous is None:
        return {"window": "baseline"}
    last, now = previous["trv"], current["trv"]
    uptime_delta = current["uptime_ms"] - previous["uptime_ms"]
    # Compare both clocks. After a long gap, a restarted S3 can already have
    # a higher uptime and higher command counters than the previous sample.
    if (uptime_delta < 0 or abs(uptime_delta - elapsed_ms) > 2000
            or now["endpoint"] != last["endpoint"]
            or not now["identity_verified"] or not last["identity_verified"]
            or any(now[key] < last[key] for key in COUNTERS)):
        return {"window": "continuity_unknown"}
    deltas = {key: now[key] - last[key] for key in COUNTERS}
    if "blocked_by_reason" in previous and "blocked_by_reason" in current:
        changes = {key: current["blocked_by_reason"][key] - previous["blocked_by_reason"][key] for key in BLOCK_REASONS}
        if min(changes.values()) < 0 or sum(changes.values()) != deltas["blocked_commands"]:
            return {"window": "continuity_unknown"}
        deltas["blocked_by_reason"] = changes
    completed = deltas["matter_completed"]
    newest = current["retained"][:completed]
    return {"window": "same_boot", "delta": deltas, "new_operations": list(reversed(newest)),
            "missing_operations": completed - len(newest)}


def read_command(port, command):
    port.reset_input_buffer()
    port.write((command + "\r").encode("ascii"))
    deadline = time.monotonic() + 1.4
    data = bytearray()
    while time.monotonic() < deadline:
        data.extend(port.read(4096))
    return re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", data).decode("ascii", "replace")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="S3 USB2 serial port")
    parser.add_argument("--slot", type=int, default=0, choices=range(4))
    parser.add_argument("--samples", type=int, default=1)
    parser.add_argument("--interval", type=int, default=30, help="seconds between sample starts")
    args = parser.parse_args()
    if args.samples < 1 or args.interval < 1:
        parser.error("--samples and --interval must be positive")
    try:
        import serial
    except ImportError:
        parser.exit(2, "The USB recorder requires pySerial in the host Python environment.\n")

    port = serial.Serial(port=None, baudrate=115200, timeout=0.1, write_timeout=1)
    port.dtr = port.rts = False
    port.port = args.port
    previous = None
    last_time = 0
    good = 0
    for index in range(args.samples):
        start = time.monotonic()
        try:
            with port:
                data = snapshot(lambda command: read_command(port, command), args.slot)
            now = time.monotonic()
            row = {**data, **compare(previous, data, (now - last_time) * 1000)}
            previous, last_time = data, now
            good += 1
        except IncompleteSample as exc:
            row = {"window": "incomplete", "reason": str(exc)}
        except (OSError, serial.SerialException):
            row = {"window": "incomplete", "reason": "USB port unavailable"}
        row["utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        print(json.dumps(row), flush=True)
        if index + 1 < args.samples:
            time.sleep(max(0, args.interval - (time.monotonic() - start)))
    return int(good == 0)


if __name__ == "__main__":
    raise SystemExit(main())
