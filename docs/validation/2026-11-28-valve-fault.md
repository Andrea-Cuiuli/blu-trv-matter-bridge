# Radiator fault reporting and calibration

One directly enrolled BLU TRV running Shelly 1.5.0 reported that it was calibrated
and had zero active errors. The S3 recovered its bond and Matter endpoint 11
after the application update. Both encrypted reads agreed with the fault
status published by the bridge.

| Endpoint 11 | Automatic poll after restart | Independent USB-initiated reconnect |
| --- | --- | --- |
| BLE operation duration | 2.144 s | 3.760 s |
| Shelly Calibration / Errors | 1 / 0 | 1 / 0 |
| Published general fault | Clear | Clear |
| Confirmed position / target / automatic regulation | 19% / 20.0°C / off | 19% / 20.0°C / off |

The operator confirmed **General fault** showed clear on **Shelly BLU TRV 1**
in Home Assistant, matching both BLE reads. The S3 application SHA-256 was
`248f74f7ef533653569c379a746cdd38f2b5973f5617de4fb0f7b3a2e681b50c`.

## What a controller can read

The physical valve endpoint exposes the standard Valve Configuration and
Control cluster's optional `ValveFault` bitmap (attribute 0x0009). The bridge
uses GeneralFault for the four operating errors defined by Shelly. USB
diagnostics retain the full vendor mask and the independent calibration register.
[Shelly BLU TRV error definitions](https://shelly-api-docs.shelly.cloud/docs-ble/Devices/BLU_ZB/trv/) ·
[Pinned Matter valve cluster](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/src/app/zap-templates/zcl/data-model/chip/valve-configuration-and-control-cluster.xml)

| Input from the enrolled radiator | Matter attribute read |
| --- | --- |
| Fresh error mask of zero | 0, clear |
| Any documented error bit set, including alongside reserved bits | 1, GeneralFault |
| Reserved bits alone, absent or stale reading, or unavailable endpoint | Read returns Failure because the attribute is non-nullable |

The four bits cover unsuccessful calibration, an open back cover, insufficient
battery current and missing required external temperature. A change in the
known aggregate fault raises a ValveFault event. Expiry after 630 seconds
invalidates the reading. An active fault read again after a gap stays active
without a second event. A fresh documented fault makes Matter Open and
Close return the cluster-specific FailureDueToFault status. Each accepted
movement request still goes through a fresh bonded preflight.

Home Assistant Core 2026.11.3 defines a **General fault** diagnostic problem
sensor for this attribute. The same integration also defines Blocked and
Leaking sensors. Shelly supplies no distinct blockage or leak reading through
this register. [Home Assistant Matter fault sensors](https://github.com/home-assistant/core/blob/2026.11.3/homeassistant/components/matter/binary_sensor.py#L431-L478)

Host tests cover every possible error byte, absent and expired data, repeated
faults and recovery with the same or a changed fault state. The physical test
exercised the clear state. A real fault assertion, its clearance and delivery
of the corresponding Matter events still need an end-to-end test.

## Simulated mounting fault on the commissioned bridge

The four simulator valves and each enrolled radiator use the same native
Matter server code to publish GeneralFault. On S3 application
`8a9812251a75689dd0ed6356a86fc041507a5507afccaa9090879c8ee3662281`,
the USB command `sim 0 errors 2` supplied a simulated mounting error on
endpoint 3. The endpoint stayed reachable and its fault changed from clear
to active. Simulator slots 1–3 stayed clear. An independent 7.932-second
bonded read of the enrolled radiator on endpoint 11 confirmed 19% open,
a 20.0°C target, automatic regulation off and zero errors during the fault.

Both an Open request for 40% and a Close request reached the simulated
endpoint's native Matter decoder over USB and returned cluster status 0x02
(FailureDueToFault). The command queue stayed idle and the position stayed at 0%.
The console also rejected an error mask of 16, outside the four defined bits.
[Reproduce the simulator test](../prototype.md#test-a-valve-fault-in-home-assistant)

The bridge first reported active at 17:05:02 CET and clear at 17:09:03 CET.
Clearing the mask left the simulator at 0%. A new Open to 40% succeeded and
simulator telemetry confirmed 40%. A new Close succeeded and telemetry
confirmed 0%. The host regression also exercised a fault arriving while a
previously accepted move was in flight. That move failed and stayed failed
after the fault cleared.

The times above came from USB diagnostics. The operator found the General
fault entity in Home Assistant, but its history showed no Problem interval
for that November 28 run. The cause remains unknown.

### Home Assistant live check on November 29

With **General fault** already visible on **Simulated TRV 0**, the bridge
repeated the test on endpoint 3. All four simulated valves initially reported
zero errors. The operator checked the current state before the fault was
cleared, then checked the same entity's history.

| Time at the bridge (CET) | USB diagnostic on slot 0 | Operator observation in HA |
| --- | --- | --- |
| 10:39:19 | Error mask 2, general fault active | General fault showed **Problem detected** |
| 10:40:02 | Error mask 0, general fault clear | General fault returned to **OK**. History showed the Problem interval around 10:39–10:40 |

The simulator stayed reachable at 0% throughout. The other three simulator
error masks stayed clear. Only slot 0 received a fault injection. This
verifies HA's binary sensor and its recorded state transitions. A controller
capture of the separate Matter ValveFault events and a fault cycle on a
physical radiator remain open.

## Calibration

Shelly exposes a separate Calibration characteristic. Reading it returns
the calibrated state. Writing 1 starts a mechanical calibration. The Matter
valve cluster defines Open and Close. Thermostat.LocalTemperatureCalibration
applies a temperature offset, and Closure Control.Calibrate applies to a
closure device. A standard command and a distinct standard status for
radiator calibration remain release blockers.
[Shelly calibration register](https://shelly-api-docs.shelly.cloud/docs-ble/Devices/BLU_ZB/trv/) ·
[Matter thermostat definition](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/src/app/zap-templates/zcl/data-model/chip/thermostat-cluster.xml) ·
[Matter closure definition](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/src/app/zap-templates/zcl/data-model/chip/closure-control-cluster.xml)
