# External room temperature on a directly enrolled radiator

The bridge delivered 18.4°C to one radiator over BLE and restored internal
sensing. The first read from a real IKEA Matter sensor reached the device
and returned UnsupportedAccess. End-to-end operation requires permission
from the sensor. For installations using valve-only control, HA can already
consume the room sensor itself and send a percentage to the bridge using a
valve-capable automation. That path works independently of the room sensor's
radio protocol. [HA valve actions and compatibility](../home-assistant.md)

## What the installed radiator reported

One enrolled BLU TRV running 1.5.0 was 19% open with a 20.0°C target and
automatic regulation off before the test. After the S3 application update,
the bridge recovered its bond and the same Matter endpoint (11). A scheduled
poll and two independent encrypted reconnects returned those same settings,
a measured 18.2°C and zero errors.

| BLE operation | Duration | BTHome packet ID | Optional external reading | External register |
| --- | --- | --- | --- | --- |
| Scheduled poll | 3.124 s | 180 | Absent | Skipped |
| First explicit reconnect | 9.332 s | 184 | Absent | 0x0000 |
| Second explicit reconnect | 6.775 s | 187 | Absent | 0x0000 |

The two register reads succeeded. An absent third temperature in all three
packets establishes that the radiator supplied no external reading in those
samples. The raw word alone cannot distinguish this case from a numeric
0.0°C. The S3 application SHA-256 for these baseline reads was
`011ba121a3550691194bdd16cd961bb6c5e42d710af5b55ab670f6c5e183866b`.

Shelly defines a bonded two-byte external-temperature characteristic in
tenths of a degree Celsius. BTHome reports target, current and optional
external readings in that order, each as a signed 16-bit value in tenths of
a degree. Host tests cover positive, negative and zero third readings,
omission and truncated objects. The bridge retains the second reading as
the radiator's measured temperature. Shelly documents a return to the
internal sensor through `TRV.SetExternalTemperature` with the temperature
omitted. A direct GATT equivalent for this reset is unverified.
[Shelly BLU TRV protocol](https://shelly-api-docs.shelly.cloud/docs-ble/Devices/BLU_ZB/trv/)

## Temporary external input and return to internal sensing

The installed radiator retained its 20.0°C target, 19% opening and disabled
automatic regulation throughout this trial. The S3 sent the vendor RPC on
the encrypted BLE connection. Each write completed only after a matching
RPC reply and a distinct BTHome packet with the expected external field.

| Operation | BLE duration | BTHome packet ID | External reading | External register |
| --- | --- | --- | --- | --- |
| Verify restoration command before supplying a reading | 5.513 s | 95 | Absent | Skipped |
| Supply 18.4°C from USB | 12.513 s | 107 | 18.4°C | Skipped |
| Independent encrypted reconnect | 4.505 s | 123 | 18.4°C | 0x0001 |
| Restore internal sensor by omitting the RPC temperature | 14.212 s | 134 | Absent | Skipped |
| Independent encrypted reconnect | 7.622 s | 136 | Absent | 0x0000 |

The raw register returned 1 during the 18.4°C trial on firmware 1.5.0.
The third BTHome temperature supplied the numeric confirmation. Both
reconnects returned zero errors. This test exercised input delivery with
automatic regulation disabled. Physical temperature-regulated operation
requires a separate test. S3 application SHA-256 for the BLE trial was
`1a7fb71415e53dcd0071830a2843082b4a4c0f4b939fb99705d823e89aa6e2d3`.

## Reading a Matter sensor

The bridge opened a secure operational session on the Home Assistant fabric
and requested Temperature Measurement.MeasuredValue on endpoint 1 of an
IKEA sensor. The sensor returned interaction status 0x7E (UnsupportedAccess).
The bridge received no measurement and sent no BLE write. The request used
S3 application SHA-256 `76db8bc4237b8b39afb860d3defe7bdbb9cbe96e63d9c661b0ba2dfd24c659b6`.
[Matter interaction status codes](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/src/protocols/interaction_model/StatusCodeList.h)

For continuous input the implementation selects one temperature binding per
radiator. It requests a reading every three minutes. A null reading, a
withdrawn permission or a changed source invalidates the previous reading.
When reads stop succeeding, the ten-minute expiry queues a return to internal
sensing. A failed BLE restore is retried. An enrollment-specific recovery
record survives an S3 restart. Stale-source and restart recovery still need
hardware validation. [USB test and binding setup](../real-trv-bringup.md)

After installing the firmware that sends each fresh reading once (SHA-256
`139a57096d6a07bb236487b0841f355121547a4c177adf11fa87c8cdb4e967e9`),
the board recovered endpoint 11 and its BLE bond. The first scheduled poll
returned packet 177, internal sensing, a 19% opening and zero errors.
A second read from the IKEA sensor returned the same access denial.

## Which sources can supply a room reading

| Room sensor and control arrangement | Feasibility |
| --- | --- |
| Any room-temperature entity usable by a valve-capable HA thermostat or automation | HA uses the measurement and sends valve percentages. Source selection stays in HA. |
| Same-fabric Matter sensor, such as an IKEA Matter-over-Thread sensor exposing Temperature Measurement | The physical thermostat implements the Temperature Measurement client. Binding identifies the sensor node and endpoint. A CASE View grant to the bridge on that temperature endpoint allows it to request MeasuredValue. |
| Room reading available only as an HA entity, including a Shelly H&T connected that way | Stock HA acts as a Matter controller. It does not export arbitrary HA entities as Matter temperature servers. A standard path to feed that entity's numeric reading into the radiator remains open. |

Thermostat.LocalTemperature and Temperature Measurement.MeasuredValue are
read-only. Thermostat.RemoteSensing is a writable source bitmap. It carries
no temperature value or sensor address. The reviewed HA climate action
writes a heating or cooling setpoint. None of those writes supplies a remote
room measurement. [Thermostat device type](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/data_model/1.6/device_types/Thermostat.xml) ·
[Thermostat attributes](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/data_model/1.6/clusters/Thermostat.xml) ·
[Temperature Measurement](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/data_model/1.6/clusters/TemperatureMeasurement.xml) ·
[Binding](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/data_model/1.6/clusters/Binding-Cluster.xml) ·
[HA Matter controller scope](https://www.home-assistant.io/integrations/matter/#using-a-matter-bridge) ·
[HA Core 2026.11.3 climate actions](https://github.com/home-assistant/core/blob/2026.11.3/homeassistant/components/matter/climate.py#L287-L332)

To qualify the Matter sensor path, verify access to one sensor on the same
fabric, forward a known reading and confirm it in a new bonded BTHome sample.
Repeat with a missing or stale source, verify the vendor-supported return
to internal sensing, and confirm the original target, opening and regulator
setting. General HA-entity input has its own acceptance gate.
