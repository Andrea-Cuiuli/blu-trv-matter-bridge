# BLU TRV Bridge

An independent, **experimental** Apache-2.0 Matter bridge for Shelly BLU TRVs on the
Espressif ESP32-S3 + ESP32-H2 Main Board. The board communicates with each TRV over
**BLE** and exposes it as a separate endpoint to Home Assistant over **Matter over Thread**.
The prototype includes four simulated TRVs and experimental percentage control for enrolled physical valves. **Full gateway replacement
remains unvalidated.**

[Install the Home Assistant manager](docs/manager.md) to discover enrolled TRVs and start pairing a new TRV from HA, assign a room sensor, use the valve and climate controls, and manage firmware. S3 0.3.1 fixes the empty Matter identity that prevented an enrolled TRV’s controls from appearing in the manager. [Physical endpoint verification](docs/validation/results.md#s3-031-enrollment-identity)

Home Assistant has set one installed TRV to 20% and closed it through the
bridge, with both positions confirmed by delayed reads. After a physical factory
reset, the bridge enrolled that TRV into an empty slot and disabled its
automatic temperature control without the Shelly app. After a bridge restart,
HA showed the newly enrolled valve at its confirmed 11% opening. A never-registered
retail valve and long-term control still need testing.
[Hardware validation results](docs/validation/2026-11-27-direct-enrollment.md)

> This project is independent and unaffiliated with Shelly. It is not presented as
> certified by Shelly, the Connectivity Standards Alliance, or any other body.
> Validate it before production use. It is provided without warranty. To the extent
> permitted by applicable law and the [Apache-2.0 license](LICENSE), contributors
> disclaim liability, including for damage arising from use or improper use.
> This notice adds no restrictions to the license. See its warranty and liability terms.

```mermaid
flowchart LR
    HA[Home Assistant / Matter Server] <-->|LAN IPv6| BR[Existing Thread border router]
    BR <-->|Thread mesh carrying Matter| H2[ESP32-H2: Thread RCP]
    H2 <-->|UART Spinel| S3[ESP32-S3: Matter + OpenThread FTD + BLE]
    S3 <-->|BLE: valve commands, readback and sensors| TRV[Up to four Shelly BLU TRVs]
    S3 --- SIM[Four simulated TRVs implemented]
```

The gateway joins the existing Thread network. It uses no gateway Wi-Fi, cloud,
Ethernet backbone, Zigbee, or additional border-router role. FTD router eligibility
allows Thread to elect it as a router; a permanent router role is not promised.
TRVs retain their vendor firmware. Heating algorithms, temperature limits and
boiler control belong in Home Assistant; firmware translates and reconciles state.
Simulator input bounds are protocol validation, not a heating algorithm.

## Status and hardware

| Capability | Planned interface | Implemented | Validated |
| --- | --- | --- | --- |
| Temperature, setpoint, Off/Heat | Thermostat | Simulator + Matter model | Host core tests; four HA climates discovered; HA writes pending |
| Physical heating setpoint | Thermostat.OccupiedHeatingSetpoint | Heating target with a bonded write and independent readback | [HA changed one TRV from 20.0°C to 20.5°C and back. Fresh connections confirmed both targets with the regulator off and the valve 11% open](docs/validation/2026-11-27-physical-thermostat.md) |
| Physical measured temperature | Temperature Measurement | Read-only sensor on the enrolled valve endpoint | [The bridge published 20.5°C with a separate 20.0°C setpoint. HA discovered the temperature sensor after a bridge re-interview](docs/validation/2026-11-27-physical-sensors.md). [HA confirmed restored temperature, battery and regulator readings on Shelly 1.5.2 with S3 build 16](docs/validation/results.md#trv-152-temperature-and-battery) |
| External room-temperature input | Temperature Measurement client and Binding on the physical thermostat | Reads a Matter sensor, forwards tenths of a degree over BLE and schedules restoration on expiry | [An IKEA sensor supplied 20.36°C. One TRV confirmed 20.4°C and the subsequent return to internal sensing on independent reconnects. Persistent binding and failure recovery remain open](docs/validation/2026-11-29-external-temperature.md) |
| Valve percentage and feedback | Valve Configuration and Control, Level feature | Simulator + native Matter delegate + child valve endpoint | Fault tests; four HA valves discovered; HA command and confirmed 60% feedback; conformance pending |
| HA percentage number and stock Better Thermostat 2.0.0 | Manager **Valve opening** number, optional HA-local Shelly API | Built-in Shelly integration creates the climate and valve-position number BT expects | [Stock BT accepted the compatibility climate. One installed TRV confirmed 48% and closure on immediate and delayed BLE reads](docs/validation/results.md#better-thermostat-on-one-installed-trv) |
| Physical valve position | Valve Configuration and Control, CurrentLevel and CurrentState | Standard Open/Close on a separately identified Matter endpoint, with bonded GATT preflight and readback | [HA set 20% and closed one isolated TRV. Immediate and delayed reads confirmed each position](docs/validation/2026-11-27-direct-enrollment.md#home-assistant-movement-after-direct-enrollment) |
| Battery | Power Source | Enrolled TRV's battery percentage and device-reported low-battery alert | [HA displayed 37% and Normal on one TRV. A physical low-battery alert remains untested](docs/validation/2026-11-28-battery-health.md) |
| Identity, availability | Bridged Device Basic Information | Stable slots + separate NVS identity | Host identity tests and S3 restart checks passed. [After a TRV battery interruption HA showed unavailable and the same endpoint recovered. The valve retained its bond and regulator setting but returned at 100% open with a 4.0°C target](docs/validation/2026-11-28-battery-interruption.md). The same enrollment survived a physical S3 OTA. Fabric-change persistence remains open |
| Thread FTD without Wi-Fi | S3 host / H2 UART RCP | Build configuration and runtime setup | Commissioned in HA, elected Thread router; Wi-Fi uninitialized |
| BLE after commissioning | NimBLE central/observer | Scan diagnostics and bonded GATT client | Post-HA scanning and reads on one real TRV while attached to Thread |
| Real TRV discovery/read | Shelly manufacturer metadata and direct GATT | Bounded USB discovery and read probe | Six candidates discovered; one installed 1.5.0 valve paired and all five protected-session reads passed |
| Direct enrollment and valve-only setup | USB configuration, bonded GATT | Persistent peer reservations/bonds; explicit regulator-disable command with readback | [Factory-reset valve enrolled in an empty slot](docs/validation/2026-11-27-direct-enrollment.md#first-enrollment-after-a-physical-factory-reset). The regulator switched from on to off, the setting survived an S3 restart and HA displayed the fresh endpoint's confirmed opening |
| Direct physical position command | USB development console | One bonded write with a fresh starting-position check and immediate and delayed readback | [USB guard tests](docs/validation/2026-11-26-matter-position.md). S3-commanded 20% read back immediately, then reverted to 0% after 12 seconds |
| Gateway OTA | Matter OTA Requestor | Full images and exact-base patches; two S3 slots and boot rollback check | [Full and delta installs passed](docs/validation/results.md#physical-gateway-ota). A 26 KB patch restored the enrolled TRV in 60 s. [Interrupted transfer and bootloader rollback passed on one bridge](docs/validation/results.md#interrupted-wireless-update-on-december-2) |
| Installed TRV firmware | Bridged Device Basic Information on each physical valve | Reports the build ID read over bonded BLE | [HA displayed the firmware on one TRV running Shelly 1.5.0](docs/validation/2026-11-28-installed-firmware.md) |
| TRV BLE signal strength | Matter Diagnostic Logs and local Shelly status | Manager displays the enrolled BLE link in dBm | [HA showed −60 dBm on one installed TRV](docs/validation/results.md#maintenance-readings-on-one-installed-trv) |
| TRV problem status | Valve Configuration and Control, ValveFault | General fault from the TRV’s four documented error flags | [HA showed clear on one TRV and recorded a simulated mounting fault from Problem to OK. A physical fault cycle remains open](docs/validation/2026-11-28-valve-fault.md) |
| Calibration and regulator mode | Named Matter action, Diagnostic Logs and Thermostat.SystemMode | HA can start calibration, read status and switch an enrolled TRV between valve-only and regulated operation | [One mounted TRV calibrated from HA, returned a confirmed receipt and reported both regulator-mode changes](docs/validation/results.md#maintenance-readings-on-one-installed-trv) |
| Vendor TRV update discovery | HA update entity on each enrolled TRV | Manager checks Shelly’s BLU TRV catalogue and compares it with the installed version | [HA Core tested with two enrollments. The pilot TRV’s phone offer and original gateway both matched the model catalogue](docs/validation/2026-12-03-trv-firmware-update.md) |
| Vendor TRV update installation | Settings → Updates → Shelly on the named TRV | Manager v0.9.0 can fetch the vendor image for S3 build 15 over local IPv6 with NAT64 off. The S3 checks the running build after BLE installation | [One enrolled TRV updated from 1.5.0 to 1.5.2 through HA and reported the new running build](docs/validation/2026-12-03-trv-firmware-update.md#first-installation-from-ha). The pilot bridge reported [1.5.2 staged and ready](docs/validation/results.md#build-14-recovery-and-local-trv-staging). A subsequent real vendor release and interrupted BLE recovery remain open |

Use an **ESP Thread BR-Zigbee GW Main Board Only**, USB-C data cables and stable 5 V
power. Verify the received board has **at least 8 MB S3 flash** before flashing this partition
layout; older 4 MB units require a different layout. No Ethernet Sub Board is needed.
Hardware validation also needs an existing Thread border router, Home Assistant,
Matter Server **9.3.0** as the OTA validation target, and eventually one then four TRVs.

## Reproducible development

Linux/WSL with Docker, Python 3 and Git is sufficient. The [official SDK base image](https://docs.espressif.com/projects/esp-matter/en/latest/esp32/developing.html#using-docker-image)
is pinned by digest in [toolchain.lock.json](tools/toolchain.lock.json). The development
recipe upgrades it to ESP-Matter 1.6.1 and ESP-IDF 6.1.1 with locked build tools.
See [current versions and workflow purposes](docs/development-versions.md). Run:

```sh
./tools/dev.sh python3 tools/check_toolchain.py
./tools/dev.sh bash -c 'cmake -S . -B build/host -G Ninja && cmake --build build/host && ctest --test-dir build/host --output-on-failure'
./tools/dev.sh build/host/bridge_simulator
python3 -m unittest discover -s tests -p 'test_*.py'
./tools/dev.sh idf.py -C firmware set-target esp32s3 build
./tools/dev.sh python3 tools/check_firmware_config.py
```

Host builds also work with CMake 3.20+, Ninja and a C++17 compiler. The demo injects
an unconfirmed position, an absent valve and a transient failure across four slots.
Tests cover invalid inputs, expiry, obsolete commands, manual changes, reconnect,
independent recovery and identity stability. Follow [prototype instructions](docs/prototype.md)
for flashing, USB fault injection and H2 RCP preparation. Containers need network
access for the first dependency resolution. The SDK and generated dependency locks
must be reviewed together when upgrading.

## Documentation and contribution entry points

- [Architecture and decisions](docs/architecture.md), [hardware and commissioning](docs/commissioning.md)
- [BLE operations](docs/ble-protocol.md), [capability matrix and release blockers](docs/matter-mapping.md)
- [Home Assistant migration and Better Thermostat setup](docs/home-assistant.md)
- [Gateway OTA and separate TRV update investigation](docs/updates.md)
- [Validation gates](docs/validation/README.md), [current results](docs/validation/results.md)
- [Contributing](CONTRIBUTING.md), [maintainers](MAINTAINERS.md), [security](SECURITY.md), [conduct](CODE_OF_CONDUCT.md)
- [Numbered releases and release notes](https://github.com/Andrea-Cuiuli/blu-trv-matter-bridge/releases), [release conventions](docs/releases.md), [dependency notices](THIRD_PARTY_NOTICES.md)

The initial target is four TRVs per gateway. A pilot requires at least 14 consecutive
days without manual recovery, then seven valves across two gateways. Standard Matter
clusters exclusively: any required function without a legitimate mapping or a passing
acceptance test blocks a full-parity release. Hardware and controller results must be
recorded before changing the status table.
