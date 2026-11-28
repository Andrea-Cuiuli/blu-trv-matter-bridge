# Connected BLE signal strength on one radiator

The ESP32-S3 sampled the received signal strength of its active BLE connection
to an enrolled Shelly BLU TRV running 1.5.0. The bridge checked the encrypted
connection and the stored peer identity before asking its controller for RSSI.
`diag` reported the result for enrollment slot 0, Matter endpoint 11.

| Read | Signal at the S3 | Sample age when displayed | Whole reconnect time |
| --- | ---: | ---: | ---: |
| Automatic poll after S3 reboot | −53 dBm | 16.300 s | Unmeasured |
| First explicit bonded reconnect | −44 dBm | 1.222 s | 2.021 s |
| Second explicit bonded reconnect | −49 dBm | 1.083 s | 5.891 s |

All three observations showed the valve at 11%. Both explicit reconnects
also returned the 20.0°C target, calibrated state, regulator disabled and
zero error flags. The S3 reported Thread router role at each observation.
The S3 application SHA-256 was
`ae094d6d0479577cde7748e76e4f54eeb0c080bfe7392ffe1cb4de5c63c0a6ea`.

The controller can return 127 when a measurement is unavailable. Host tests
covered this sentinel, values outside the LE range, valid −127, 0 and +20 dBm,
and the freshness boundary. An unsuccessful RSSI read has no effect on the
completed valve telemetry. [Bluetooth Core, HCI Read RSSI (§7.5.4)](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/Core-62/out/en/host-controller-interface/host-controller-interface-functional-specification.html)

## Standard Matter exposure

The pinned model defines Wi-Fi RSSI, signal values for Thread neighbors, and
Wi-Fi or Thread scan results during network commissioning. Each describes its
own network. The provisional Proximity Ranging cluster also contains an RSSI
field within a ranging measurement. This bridge polls the valve using a
connected GATT link and performs no ranging session. The USB diagnostic
therefore has no verified standard Matter path to a per-radiator HA entity.
This remains a full-parity blocker. [Pinned cluster definitions](https://github.com/espressif/connectedhomeip/tree/0998b87db7aeed765852b778e79cb7d2afb1f909/src/app/zap-templates/zcl/data-model/chip)
