# External room temperature on a directly enrolled radiator

The bridge can read back an external temperature reported by the radiator.
Delivering a room reading to the radiator over Matter and BLE remains a
release blocker. For installations using valve-only control, HA can already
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
0.0°C. A positive external reading, expiry and restoration of internal
sensing still need a physical test. The S3 application SHA-256 was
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

## Which sources can supply a room reading

| Room sensor and control arrangement | Feasibility |
| --- | --- |
| Any room-temperature entity usable by a valve-capable HA thermostat or automation | HA uses the measurement and sends valve percentages. Source selection stays in HA. |
| Same-fabric Matter sensor, such as an IKEA Matter-over-Thread sensor exposing Temperature Measurement | The Matter 1.6 Thermostat device type permits a Temperature Measurement client. A bridge could select the sensor's node and endpoint through Binding, then read or subscribe to MeasuredValue with the appropriate fabric access. This client and delivery to the radiator are unimplemented. |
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
