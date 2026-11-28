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
