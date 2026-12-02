# Prototype build and use

Use the commands in the [README](../README.md). The base digest, Dockerfile and package lock fix ESP-IDF 6.1.1,
ESP-Matter 1.6.1, connectedhomeip, OpenThread and NimBLE to the revisions in
[the lock](../tools/toolchain.lock.json). Compilation does not establish transport
feasibility. Test credentials are supplied by the SDK example providers; these images
are development artifacts. Keep commissioning payloads and serial logs private.

## Prepare the H2 radio

Build the RCP from **the same IDF** as the S3 host. In an interactive pinned container:

```sh
bash tools/build_rcp.sh
```

The pinned example uses 460800 baud. The reference overlay explicitly selects H2
RX23/TX24. Verify these against the actual schematic before flashing. Inspect the
board revision and USB labels.
Flash H2 through its own USB port using the generated IDF flash arguments. Do not flash
the factory border-router host application. Record the RCP binary checksum and SDK
revision in your test report. H2 updates remain a deliberate USB operation.

## Flash the S3

After verifying at least 8 MB flash, use `idf.py -C firmware -p YOUR_S3_PORT flash monitor`
inside the container with the USB serial device passed through, or from an identically
pinned local SDK. `tools/dev.sh` does not forward USB devices; for Docker add an explicit
`--device` mapping in a local invocation. WSL requires USB forwarding as documented by
[Espressif](https://docs.espressif.com/projects/esp-matter/en/latest/esp32/developing.html).
Do not use `erase-flash` for normal upgrades. Preserve NVS and `bridge_store`.
For the first migration from factory firmware, back up both complete flash devices
and initialize the new application data partitions before starting this firmware.
With one cable, hold the S3 BOOT button while moving power between USB ports to
prevent the factory host from automatically replacing the newly flashed H2 RCP.

The firmware creates four simulated TRVs. Their controls operate the simulators. Commission it
as described in [commissioning](commissioning.md), then try climate setpoints and
valve percentage commands in Home Assistant. Read reported position independently.
On the S3 USB console (slots are zero-based):

```text
commissioning status
commissioning open
onboarding
diag
ble_scan 10
ble_scan status
sim 0 delay 5000
sim_valve 0 60
diag
sim 1 available 0
sim 2 failures 2
sim 3 hold 1
sim 0 manual 25
sim 1 available 1
sim 3 hold 0
sim_valve 0 0
```

`delay` is milliseconds; `failures` fails the next N transport transactions; `hold`
leaves physical position unchanged despite a request. `manual` injects reported
position and cancels outstanding position intent. Unavailable telemetry remains
last-known until 30 seconds, then the parent is unreachable. Thermostat temperature
and battery readings become null. The native Matter valve server retains last-known
CurrentLevel/CurrentState; they must be considered together with parent Reachable and
freshness. The child availability interpretation in HA remains a validation gate.
`diag` prints numeric Thread role/eligibility and current/minimum heap, without keys.
`commissioning status` prints pairing-window state, fabric count, actual NimBLE
advertising state, Matter BLE connection count and uptime, without credentials.
`commissioning open` opens a closed pairing window for 15 minutes; it does not
replace an existing window or interrupt an active pairing exchange. Use it before
retrying phone discovery after a timeout. `onboarding` only displays the code;
it does not open or extend the pairing window.
The explicit `onboarding` command displays a private development pairing code; omit
that output from ordinary logs. `diag` also reports whether Wi-Fi is uninitialized.
The current simulator emits telemetry every 250 ms; it does not model Shelly's real
advertisement timing, radio interference or battery consumption.

### Test a valve fault in Home Assistant

On the parent bridge device in HA, select **Re-interview device** if the
four simulator valves predate fault support. Open the diagnostic **General
fault** for **Simulated TRV 0** (valve endpoint 3) and confirm it shows OK
before the test. Use the S3 USB console for the following steps.

1. Run `sim 0 errors 2` to inject Shelly's mounting-error bit into simulator
   slot 0. Check that General fault shows a problem while the valve stays
   available. `diag` should show `error_mask=2 general_fault=active` for that
   slot. Keep the fault active until HA shows **Problem detected**.
2. Run `sim_valve 0 40` and `sim_valve 0 0`. Both should return a
   cluster-specific fault and leave the reported position at its prior value.
3. Run `sim 0 errors 0`. Confirm General fault returns to OK. Check the
   reported position before sending any new command. In the same entity's
   **History**, select the test date and check the Problem interval against
   the times you set and cleared the fault.

The `errors` argument accepts a decimal mask from 0 to 15. All four bits
use the [enrolled TRV's error mapping](validation/2026-11-28-valve-fault.md).
The USB command addresses only the four simulator slots. The injections live
in RAM and reset to zero on restart.

`sim_valve SLOT LEVEL` exercises the same native Open/Close decoder and delegate
locally over USB: zero closes, 1–100 requests a percentage, and 101–255 deliberately
tests constraint rejection. It controls simulated devices only. `diag` also prints
each slot's requested/reported position, telemetry age and command outcome (0 idle,
1 queued, 2 sent, 3 confirmed, 4 expired, 5 failed, 6 superseded). This path does not
test network authorization, subscriptions or Home Assistant presentation.

Valve commands use the SDK's native server delegate. Command acceptance queues intent
and leaves CurrentState transitioning; only new telemetry publishes CurrentLevel and
confirms motion. Failed or superseded targets are reconciled only on fresh observations.
The SDK handles standard timed-open countdowns, but their behavior has not yet passed
controller acceptance testing. No heating algorithm runs in the gateway.

## Limitations

Bounded real-device discovery and a read-only GATT probe are available through
`trv_discover` and `trv_probe`; see [first real TRV](real-trv-bringup.md). USB enrollment, bonded reconnect and
physical position reporting are implemented. The explicit valve-only setup command
has passed its already-disabled case. A change from enabled to disabled still needs
a test. The physical Matter endpoint accepts standard Open and Close and reports
position from the TRV. USB also supports guarded direct commands. One S3 write
produced 20% on the first read and 0% on the delayed read. Sustained control is
still under test. BTHome telemetry decoding, calibration, external
sensor input and TRV updates are pending.

The `ble_scan 10` and `ble_scan status` commands report passive scan results and RSSI
bounds without addresses or payloads. Scanning and bonded reads have passed after HA
commissioning. One bridge passed an interrupted S3 OTA transfer and rolled back
an unconfirmed candidate with its bonded TRV recovered. Production credentials,
security hardening, full conformance testing and multi-TRV recovery remain open.
[Physical OTA recovery](validation/results.md#interrupted-wireless-update-on-december-2)
