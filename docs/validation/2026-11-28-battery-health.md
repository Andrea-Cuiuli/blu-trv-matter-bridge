# Radiator battery alert and calibration readback

One directly enrolled BLU TRV running 1.5.0 supplied two independent battery
readings. The BTHome sensor sample supplied the percentage. Bit 2 in Shelly's
bonded Errors characteristic supplied the low-battery indication. The
bridge read the calibration characteristic during the same connection.
[Shelly BLU TRV protocol](https://shelly-api-docs.shelly.cloud/docs-ble/Devices/BLU_ZB/trv/)

| Observation on endpoint 11 | Scheduled poll after S3 restart | Explicit reconnect |
| --- | --- | --- |
| Encrypted, bonded operation | 2.144 s | 3.883 s |
| Battery | 37% | 37% |
| Error mask and calibration | 0, calibrated | 0, calibrated |
| Reported position, heating target and automatic regulation | 19%, 20.0°C, off | 19%, 20.0°C, off |

Home Assistant displayed **37%** and **Normal** on the radiator device. The
S3 application SHA-256 was
`284ef4661680f31fa59058a7c2b6a60c752f644fbe7bbc0a7f0cac4b1871174b`.

## Matter Power Source behavior

| Enrolled radiator's Errors bit 2 | BatChargeLevel | BatReplacementNeeded |
| --- | --- | --- |
| Clear | OK | false |
| Set | Critical | true |
| Register missing, expired, or endpoint unreachable | Read returns Failure | Read returns Failure |

Shelly defines this flag as insufficient battery current for normal operation.
The bridge maps it to the Matter level requiring immediate intervention.
The radiator supplies a single alarm bit. The bridge uses the flag directly
and applies no percentage threshold. Home Assistant's Matter integration
creates its diagnostic battery binary sensor from BatChargeLevel.
[Matter battery charge levels](https://developers.home.google.com/reference/kotlin/com/google/home/matter/standard/PowerSourceTrait.BatChargeLevelEnum) · [HA Matter battery sensor](https://github.com/home-assistant/core/blob/dev/homeassistant/components/matter/binary_sensor.py)

Host tests checked all 256 error-register values, missing data and expiry.
The physical test exercised the clear flag. A real low-battery alert and its
clearance following replacement remain unverified. Calibration and the full
vendor error mask are visible through USB. Standard HA controls for calibration
and a complete per-radiator problem indicator remain open.
