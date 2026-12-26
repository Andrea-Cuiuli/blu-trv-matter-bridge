# Validation results

## Direct valve commands and missing setpoints

An enrolled TRV on firmware 1.5.2 remained reachable during an unsuccessful 100% request. The manager showed **Failed at target read (code 10)**, an unknown opening and then a fresh 0% after the next Bluetooth poll. The setpoint was the first missing preflight field. The receipt contains neither raw data nor the results of all other reads. It cannot explain the underlying Bluetooth error or prove the cause of earlier closure failures.

S3 build 19 compiled with the pinned SDK. Host tests exercised 0% to 100% and 100% to 0% decisions without a thermostat setpoint, rejection on loss of each required field and prevention of command replay. The build 18 patch reconstructed the target binary and passed the manager 0.10.3 import test. An isolated HA Core 2026.12.3 run used the stock Shelly integration, the Better Thermostat 2.0.1 adapter and simulated hardware. It covered opening and closure notifications, repeated demands, invalid feedback, availability loss and recovery.

## Lost Bluetooth acknowledgement

After the build 19 upgrade the operator reported a change from 0% to 100% with Better Thermostat left in Heat. The Shelly-compatible number and the bridge both showed 100%. The latest request was for 100% and recorded code 7 while waiting for the write acknowledgement. A later completed Bluetooth poll still showed 100%. The operator confirmed that the TRV display read 100 and the radiator was warming. This verifies the opening and heat delivery for one installation. The disconnect cause and precise caller remain unknown. There was no intervening Off test.

Build 20 host tests cover a lost response after both Open and Close, early echoes, a different settled percentage, missing feedback, stale samples, enrollment isolation and recovery after a failure before submission. A mobile Chromium test checks that the manager distinguishes matching, differing and unknown openings from the historical disconnect. Physical recovery and automatic closure on this build remain to be verified.

The current SDK upgrade and hardware session are recorded in
[2026-11-24 board bring-up](2026-11-24-board-bringup.md). The original foundation
measurements below are historical and use the earlier toolchain.

The [first real-TRV report](2026-11-24-real-trv-read.md) records discovery and a
direct read of one installed 1.5.0 valve while the bridge remained a Thread router.

The [2026-11-25 enrollment preparation](2026-11-25-enrollment-preparation.md)
adds persistent peer reservations, SDK bond storage and an explicit USB valve-only
configuration command. Host checks and non-mutating board guards passed.
The [first installed-valve enrollment and reboot test](2026-11-25-first-bond.md)
records the original reconnect failure and a passing retest with the corrected
S3 identity. The bridge recovered its bond after a hardware reset and read all
five fields, including the valve's protected error register.

The [physical position report](2026-11-26-matter-position.md) records Home Assistant discovery of a physical
valve through the existing bridge and operator confirmation of the displayed changes
during a Shelly-commanded movement test. The report includes the initially conflicting
closure readings, the matching 18% HA action and the independent checks on the
restored position. It also covers the USB guards and the first bonded write from the S3.
The valve reported 20% immediately and 0% on the delayed USB read. In a later
test HA sent both commands through Matter and displayed 20%/open and 0%/closed.
The bridge found zero during the Close preflight and submitted no closing write.

The [isolated TRV test](2026-11-27-direct-enrollment.md) records a Matter
Close issued from a confirmed 16%, its immediate zero and its delayed reversal,
followed by removal of the selected Shelly gateway association. The bridge then
read all five fields over its existing bond. The valve declined the first
fresh pairing request. On the second physical pairing window, the bridge
established a fresh bond in the same slot and independently reconnected.
The original endpoint reported reachable at 0%. In HA the operator then set
20% and closed the valve. Both immediate and 12-second device reads matched
each target. HA briefly showed unavailable during both commands on the first
image. After the S3 update, the same HA cycle passed again, the valve stayed
available and the endpoint recorded zero reachability losses.
The same report records [verified removal from the bridge](2026-11-27-direct-enrollment.md#preparing-an-empty-slot-for-first-enrollment).
The empty slot and absence of the retired endpoint survived an S3 reboot.
After the operator factory-reset the TRV, the bridge enrolled it into the
empty slot, assigned endpoint 11 and switched automatic regulation from on to
off. A new encrypted connection confirmed the change and the 11% opening.
After an S3 restart, the operator confirmed the new HA Matter valve showed 11%.
[Factory-reset enrollment measurements](2026-11-27-direct-enrollment.md#first-enrollment-after-a-physical-factory-reset)

The bridge then published measured temperature (20.5°C) and battery (38%)
on that endpoint. HA displayed 38% and discovered the temperature sensor after
a bridge re-interview. A separate encrypted read confirmed the 20.0°C setpoint
and disabled regulator. [Physical sensor validation](2026-11-27-physical-sensors.md)

HA set the same TRV to 20.5°C and restored its original 20.0°C target.
An independent bonded reconnect after each write confirmed the target, 11%
opening and disabled regulator. [Physical thermostat test](2026-11-27-physical-thermostat.md)

During a [battery interruption](2026-11-28-battery-interruption.md), HA showed
the physical valve and climate unavailable. The bridge automatically recovered
endpoint 11 and its bond. The TRV retained its disabled regulator but
returned at 100% open with a 4.0°C target.

The bridge read the TRV's installed 1.5.0 firmware build directly over a
bonded BLE connection and published the complete string on the same endpoint.
The operator confirmed the firmware string appeared on the TRV in Home Assistant.
[Installed firmware test](2026-11-28-installed-firmware.md)

USB showed connected BLE signal strength for the enrolled TRV after the
bridge rebooted and on two bonded reconnects. A standard Home Assistant
mapping remains open. [Measurements and protocol review](2026-11-28-ble-signal.md)

The bridge now reads the TRV's battery-low flag along with its calibration
and error registers. Two bonded reads found the flag clear. HA showed 37% and
Normal. [Battery health test](2026-11-28-battery-health.md)

The S3 exposed the enrolled TRV's aggregate error as the standard Matter
valve fault. The restart poll and an independent reconnect each returned zero
errors, calibrated status and a 19% opening. HA showed General fault clear.
On the commissioned board, a simulated mounting fault rejected Open and Close
on endpoint 3. Both succeeded after clearance. A fresh BLE read of the
installed TRV confirmed an error mask of zero during the simulation.
On November 29, HA showed the simulator's General fault change to Problem
and back to OK. The operator also confirmed the interval in HA History.
[Valve fault test](2026-11-28-valve-fault.md)

On one enrolled TRV, separate encrypted connections confirmed a temporary
18.4°C external reading and its removal after restoration of the internal sensor.
The TRV remained 19% open with a 20.0°C target and automatic regulation off.
With read access on an IKEA Matter sensor, the bridge subsequently received
20.36°C and confirmed 20.4°C on the TRV. An independent reconnect
confirmed restoration after that test.
[External temperature and source compatibility](2026-11-29-external-temperature.md)

### Manual valve dial

On 2026-11-28, the operator turned the dial on a directly enrolled TRV
running 1.5.0 with automatic regulation disabled. The prior confirmed opening
was 11%. The TRV displayed `013`, and the operator confirmed
`current_position: 13` on the Home Assistant Matter valve.

Two explicit bonded reads returned 13% (7.078 s and 5.472 s), and the bridge
published 13% on Matter endpoint 11 after each. Both reads returned the
original 20.0°C target, functions mask 160 and zero errors. Shelly documents
manual position control with the knob in its 1.2.6 release notes.
[Shelly BLU firmware changelog](https://shelly-api-docs.shelly.cloud/docs-ble/changelog_mg27/)

The operator then turned the dial back to `011` and left the HA controls
untouched. The bridge's regular poll reported 10% on endpoint 11, and the
operator confirmed `current_position: 10` on the HA valve. USB diagnostics
showed the endpoint reachable, its target at 20.0°C and regulation disabled.
This change propagated through Matter without an explicit BLE refresh. The
time of the dial turn was not recorded, so end-to-end latency is unknown.

The following automatic poll, approximately 302 seconds after the previous
sample, again returned 10%. Its stored BLE result showed a successful bonded
read lasting 1.893 seconds, with position 10%, target 20.0°C and functions
mask 160. The bridge had recorded zero completed Matter valve commands since
boot. The HA value matched the TRV's BLE report. The reason for the
one-point difference from the dial display remains open for this adjustment.

In two more dial trials the operator selected `020`, waited until flashing
stopped and the display went dark, then woke it and saw `019` both times.
After the trials a fresh bonded read returned 19%, and endpoint 11 reported
19%. The target was 20.0°C, automatic regulation was off and the error
register was zero. These observations establish what the TRV displayed
and reported. The cause of the difference is still open.

## Original foundation validation

Recorded **2026-11-10** from the foundation working tree (no release tag). These are
software/build results only. No board, Thread network, Home Assistant instance or real
TRV was exercised in this run.

| Check | Observed result |
| --- | --- |
| Pinned official container and five SDK revision checks | Pass; see [toolchain lock](../../tools/toolchain.lock.json) |
| C++ host build with warnings treated as errors for core/tests | Pass, GCC 13.2.0 / C++17 |
| Reconciliation CTest | 1/1 executable passed; input rejection, requested vs reported state, delayed/superseded/manual commands, expiry, bounded retries, stale telemetry, four-valve isolation, reconnect and stable identity checks |
| Release packaging tests | 4/4 passed: unreviewed/stale input and changed-license rejection, and license/checksum bundle integrity |
| DCO checker fixtures | Matching author sign-off accepted; unsigned commit rejected |
| ESP32-S3 firmware | Cross-compilation passed, Xtensa GCC 14.2.0; 1,560,048 bytes (0x17cdf0) |
| S3 OTA partition fit | Two 0x3E0000 slots; about 62% of each slot remains free for this image |
| ESP32-H2 RCP | Cross-compilation passed, 208,944 bytes; UART0 RX23/TX24, example baud 460800 |
| Resolved Kconfig | FTD, UART RCP, Matter Thread, central/observer BLE and rollback/OTA enabled; Matter Wi-Fi roles and commissioning-only BLE disabled |
| clang-format 18.1.3 | Pass for project C++ sources |
| Offline repository/doc checks | Pass after result/inventory generation |
| External documentation links | 17 unique public URLs checked without a broken-link result; repository-private settings links excluded |
| Dependency inventory | 20 registry components, 190 linked archives across both targets, 438 license/notice files collected; all archive hashes resolved |
| Private draft/history | Original retained under ignored `.private/`; existing tracked history contains only LICENSE |

S3 application SHA-256: `ab591b188a04d26cdeb51ac23856537a0625b15c91f492e2982866135ff8d831`

H2 RCP application SHA-256: `c3a62e05c9a81c21bc90d3bcec383b0441adfcb1a1edaa4c7af70fd6e3081a7e`

These identify local application binaries, not reviewed release bundles or Matter OTA
wrappers. Full source/notice provenance is in [dependencies.json](../dependencies.json)
and locally generated `build/dependency-review-final/`. Normal CI regenerates its own
review directory and retains the notice evidence artifact. The registry lock is included
as source configuration; SDK revisions are fixed by the container digest.

## Home Assistant manager and S3 0.2.0

The local S3 build passed the resolved Thread, BLE and OTA checks. Four C++ host suites passed, including short and long button presses, ignored press durations, pending slot reuse and rejection of an already enrolled peer. The versioned OTA image contains the S3 application with Matter software version 2.

The HA Core 2026.11.3 runtime harness exercised panel registration, administrator access, a reconstructed bridge and sensor inventory, stale enrollment rejection, native valve and climate service dispatch, and OTA import/selection checks. Chromium at 390 × 844 exercised the enrollment guide, name and room assignment, heating controls, binding and removal, and cancellation and confirmation of a gateway update. Both harnesses used fixture devices.

The binding tests exercised two TRVs sharing one sensor, reassignment, controller restart, a rejected binding write, an offline sensor and deferred grant cleanup. The live public vendor changelog identified 1.5.0 for the BLU TRV. The installed TRV, the running S3 and HA OS installation were outside these tests. [Installation and field checks](../manager.md)

## HA discovery and S3 0.3.0

The directly enrolled TRV was present on the bridge at endpoint 11, reachable at **19%**, while its manager card was missing in HA. The previous manager required both cluster feature-map paths and a lowercase hexadecimal UniqueID in the cached interview before it would display an endpoint. The new manager reads the actual bridge topology, recognizes TRV server clusters, and displays partially identified TRVs with read-only readings. The exact attributes present in the user's HA cache were unavailable for this test.

USB2 inspection identified the active S3 app at offset `0x20000`. The earlier 0.1.0 application was backed up and the 0.3.0 write verified against the new binary. After restart the board reported Thread Router, router eligibility, Wi-Fi uninitialized and a fresh bonded 19% position on the same endpoint 11. The update wrote only the active S3 application partition.

The HA runtime tests exercise incomplete interviews, a TRV missing from the aggregator but present in root membership, live position updates, missing identities, endpoint removal and targeted standard Actions for both enrollment modes. Mobile Chromium exercised **Refresh TRVs**, leaving and reopening the panel, and **Start pairing**. These controller and UI tests used fixtures. The operator subsequently confirmed that the installed TRV appeared in the manager card. First enrollment of a new physical TRV using the HA action remains a field check. [Using the manager](../manager.md)

## Stock Better Thermostat 2.0.0 and HA valve-opening numbers

On 2026-11-30 the runtime test loaded manager 0.3.0 and HA Core 2026.11.3's built-in Shelly integration (aioshelly 14.0.1) in a temporary HA instance. It used local TCP/WebSocket RPC, real HA services and registries, and two simulated TRVs represented by the Matter client. Better Thermostat came from the unmodified 2.0.0 tag.

| Check | Observed result |
| --- | --- |
| Manager number | HA attached **Valve opening** to the Matter TRV. Writing 42% dispatched the native Matter valve service. The number remained at its previous 19% until the fixture published feedback. |
| Stock BT configuration | The selected compatibility climate resolved to the Shelly integration and model SBTR-001AEU. The BT configuration path detected valve-only control and its initialized Shelly adapter found the writable number on the same device. |
| Stock BT adapter commands | 20% dispatched `valve.set_valve_position` and 0% dispatched `valve.close_valve`. Both numbers followed the subsequent position reports. BT's valve-only temperature and HVAC mode operations sent no commands. |
| Identity and recovery | Taking one TRV offline made both numbers for it unavailable while the second TRV stayed at 31%. After the manager restarted, stock Shelly automatically reconnected to the original port and reported 0% on the same entity. Stopping and re-enabling compatibility reused the existing Shelly entry. |
| Write guards | A disconnected controller, different fabric, replaced enrollment, unknown position and an enabled regulator each prevented a write. The RPC endpoint rejected fractional and out-of-range percentages. |

The runtime test exercises BT configuration and its adapter. The [installed TRV observations](#better-thermostat-on-one-installed-trv) below cover the physical valve. Boiler behavior remains a separate field check. [Test source](../../tests/manager/shelly_compatibility.py) · [Installation steps](../manager.md#use-better-thermostat-200)

## S3 0.3.1 enrollment identity

On November 30 the installed manager 0.3.0 showed a reachable, valve-only TRV at 19% but kept its controls hidden after a refresh. ESP-Matter 1.6.1 creates the Bridged Device Basic Information UniqueID from the bridged-node configuration. S3 0.3.0 left the configuration empty and tried to create the attribute a second time. The SDK returns the existing attribute without replacing its value. An earlier boot log recorded the duplicate creation of attribute 0x0012 on cluster 0x0039.

S3 0.3.1 supplies the persisted identity before creating or resuming the endpoint. It reads the physical endpoint's UniqueID through the Matter data-model provider and checks all 32 bytes against the enrollment before making the endpoint available for control. USB `diag` can repeat that comparison using `identity_verified` without printing the ID.

Before updating, USB2 reported endpoint 11 reachable at 19%. The active 0.3.0 application was backed up, the 0.3.1 image written to the same application partition and its bytes verified. After restart, the board rejoined as a Thread router, recovered its bond and reported the same endpoint at 19% with automatic regulation disabled. The Matter identity matched its stored enrollment. No position command was issued during this test.

After one **Refresh TRVs** in the installed manager 0.3.0, the operator confirmed that **Connect to Shelly integration** was available. After connecting, the operator confirmed that the built-in Shelly integration’s **Valve position** and the Matter TRV’s **Valve opening** both showed 19%. The mobile Chromium regression covers the missing-identity message, the absence of write controls while identification is incomplete, and the connect button after the enrollment is identified. [Firmware initialization](../../firmware/main/matter_trv_position.cpp) · [Manager instructions](../manager.md#find-an-existing-trv)

## Better Thermostat on one installed TRV

On November 30 the operator selected the Shelly compatibility climate in stock Better Thermostat 2.0.0 for the directly enrolled TRV and reported that control behaved as it had with the original gateway. Before the switch, the bridge had recorded zero Matter position commands since reboot. Later, read-only USB diagnostics returned the following two retained Matter position requests in chronological order. Each write used the existing encrypted BLE bond and received a TRV acknowledgement. The durations include both readbacks.

| Measured before write | Requested opening | First TRV readback | Delayed TRV readback | Operation duration |
| --- | --- | --- | --- | --- |
| 25% | 48% | 48% | 48% | 20.223 s |
| 48% | 0% | 0% | 0% | 21.217 s |

Endpoint 11 subsequently reported reachable, identity verified, valve at 0%, heating setpoint 20.0°C and automatic regulation off. At inspection the bridge had counted 12 completed Matter position operations, four blocked requests and one loss of reachability since reboot. Only the two retained operations have individual outcomes here. The counters do not record why the other requests were blocked, when availability changed, or which HA integration called a service. Reliability over time and the behavior of the boiler lease remain open. No heating setting was changed for the USB check.

### Recovery after power was restored

On December 1 the operator confirmed that the board had been without power and
was powered on at about 13:43 CET, consistent with the S3 uptime. After power
returned, the same endpoint 11 was reachable with its enrollment identity
verified. The bridge reported a 20.0°C stored setpoint and valve-only control.
At 14:47 CET it had counted three completed Matter position attempts, zero
blocked requests and zero reachability losses on this boot. The retained
operations used the existing encrypted BLE bond.

| Measured before write | Requested opening | First TRV readback | Delayed TRV readback | Operation duration |
| --- | --- | --- | --- | --- |
| 49% | 26% | 26% | 26% | 15.083 s |
| 26% | 0% | 0% | 0% | 15.715 s |

Both writes received acknowledgements. The first of the three attempts had
already rolled out of the history. The power interruption separates these
counters from the November 30 observations. The USB reads establish recovery
by the time of inspection. The exact reconnect time and the HA caller of each
request remain unknown.

Seven read-only USB samples from 14:52:38 to 14:57:38 CET covered a scheduled
BLE poll. Position age fell from 253.645 s to 2.078 s. All seven samples
reported 0%, reachable, identity verified and Thread router role. During those
five minutes the counters recorded zero new position attempts, zero blocked
requests and zero reachability losses. Sampled free heap ranged from 87,676
to 89,264 bytes, with a since-boot minimum of 82,648 bytes. This window
exercised idle telemetry. The two retained motor writes above preceded it.
[USB recorder procedure](../real-trv-bringup.md#record-normal-heating-over-usb)

### Zone automation compatibility

On December 1, Home Assistant Core 2026.11.3 executed the two supplied zone
action sequences against local test states and simulated relay RPC responses.
The day-zone copy with one physical climate and position number migrated to
the compatibility device passed the same 12 scenarios as the original day
and night sequences. These covered demand, confirmed closure, renewal,
unavailable and restored readings, a locked TRV alongside another room calling
for heat, observation-only mode, a failed write and a mismatched relay timer.
The original room temperature-limit actions and the corresponding migrated
room copy engaged the lock at 1°C above target, requested closure while the
number was open or unavailable, and resumed the stored mode at target.

The room and zone automations read the reported percentage. Their closure
check has no command-specific freshness timestamp. The local run exercised
the HA action sequences with controlled states. Live verification requires a
trace from the installed zone automation and relay. [Migration guide](../home-assistant.md#automation-migration)

On December 6, an installed day-zone trace recorded demand on, the lock assessment
clear and a relay already confirmed on within the 300-second renewal interval.
The run ended before a new relay write or timer read. A separate live HA state
check found that the migrated room's two inputs still pointed to unknown
entities on its old gateway. The replacement climate reported heat and the
compatibility number reported 12%. The operator subsequently assigned the original
entity IDs to the compatibility climate and valve-position number, preserving
the room and zone configuration.

At 12:00:22 CET, after the rename, the installed automation evaluated the zone
request as on with no lock blocking it. The migrated room's thermostat reported
`hvac_action: idle`, which excludes that room from demand in this automation.
The relay was already confirmed on and renewal was not yet due.

Between 12:03:07 and 12:08:08 CET, 31 read-only `Switch.GetStatus` samples of
the day-zone relay each reported output on, a 600-second timer and no relay
errors. The relay's timer start advanced from 12:02:47.73 to 12:08:00.36 CET,
a renewal after 312.63 seconds during normal operation. This confirms live
zone lease renewal. An opening and a confirmed closure attributable to the
migrated TRV during ordinary heating still need a room trace and position history.

## Physical gateway OTA

On December 1 the operator imported the 1,651,793-byte S3 0.3.2 image
(Matter software version 5) and requested installation on the commissioned
0.3.1 bridge through HA's manager and Matter Server 9.3.0. The card reported
Downloading at 1% and 22%. About 26 minutes after the first progress report,
USB2 observed the new per-reason diagnostics and S3 uptime of 12.723 seconds.
The S3 was a Thread router and endpoint 11 was reachable with its enrollment
identity verified and a 0% reading 1.943 seconds old. HA then displayed
**Online · S3 firmware 0.3.2 · Update state Idle · Running version confirmed: 0.3.2**.
The update required no re-pairing. It contained only the S3 application.
The on-board H2 image was not independently read back during this run.

The full update averaged about 1 kB/s on this installation. As an offline
comparison, Espressif's delta generator reconstructed the same S3 application
byte for byte from the previous release using a 53,431-byte patch body,
including its 64-byte base-hash header. At the observed rate the transfer
alone would take about 50 seconds. Other local release pairs produced 102,997
bytes (0.2.0 → 0.3.0) and 106,816 bytes (0.3.0 → 0.3.1). Patch size depends
on how much the linked application changes. S3 0.3.2 accepts full images.
The 0.4.0-rc.1 receiver was subsequently installed over USB2 after a verified
backup of the active 0.3.2 slot. It returned as a Thread router with Wi-Fi
uninitialized. The original Matter endpoint and BLE enrollment were recovered,
with a confirmed 0% opening sampled 1.853 seconds earlier and valve-only
operation preserved. For that exact receiver, the 0.4.0 patch is 26,181
bytes including its Matter wrapper, compared with 1,658,577 bytes for the
full wrapper. The Python generator and the bundled C decoder independently reconstructed the
target byte for byte. The C decoder rejected a truncated stream. A fresh
decode of the entire patch produced SHA-256
`1aa42488dc8655cf58b376915af4fcc088f0cd53c08314428a5304847df865f0`.

### Wireless patch on the commissioned board

The operator imported the 26,181-byte patch into HA and installed 0.4.0
through Matter Server 9.3.0 over Thread on December 1. USB2 sampled diagnostic
state approximately every 1.5 seconds. Times start at the first observation
of the bridge querying for the image. They exclude the HA file import.

| Observed milestone | Elapsed |
| --- | ---: |
| Downloading | 1.5 s |
| Applying | 49.0 s |
| 0.4.0 running in the other slot and marked valid | 57.0 s |
| First verified TRV reading on its existing endpoint, 0% and 1.1 s old | 59.7 s |
| OTA Requestor returned to Idle | 65.9 s |

Home Assistant displayed **S3 firmware 0.4.0**, **Idle** and **Running version
confirmed: 0.4.0**. An independent diagnostic confirmed Thread router role,
Wi-Fi uninitialized, valve-only regulation and the same bonded TRV. The H2
build checksum in the two inventories matched. This run measures one patch
and one network. Larger release differences can produce larger patches.

To reproduce the size check, run the following in a Python environment with
`detools==0.52.0` and two locally built S3 Matter images. The tool verifies
the ESP image digest and round-trips the patch in temporary storage.

```sh
python tools/measure_ota_delta.py old-s3.ota new-s3.ota
```

### Interrupted wireless update on December 2

A commissioned S3 running 0.4.0 in `ota_0` received a private 46,131-byte
patch from the HA manager. The candidate, `0.4.1-recovery.1` (Matter version
8), applied only to the exact version 7 image. The host decoder reproduced
the complete target SHA-256
`5190efd8d5152e4f03eb27403ccc94e81677d9af3b72bb154fd4b957a1946e20`.
The private build paused for up to 30 seconds before initializing the
application on a pending-verification boot. Once the window expires, the
fixture continues into the normal application startup code.

The S3 entered the ROM loader 13 seconds after its first observed Downloading
state. Two flash reads established that the transfer had written part of the
candidate into `ota_1`. Its first 512 bytes matched the target application
and its last 256 bytes still matched the previous contents of the slot. The test read the partition table and those
two samples, then released the S3 for normal boot.

The original 0.4.0 slot reported Valid and Idle. About six seconds after
interruption, the bridge was a Thread router with Wi-Fi uninitialized and
had recovered the verified identity on endpoint 11. The fresh BLE reading
was 0% open, 0.7 seconds old, with automatic regulation off.

The operator retried the same imported image. After about 59 seconds from
Downloading to Applying, the candidate booted from `ota_1` and reported
`ESP_OTA_IMG_PENDING_VERIFY`. A USB2 reset during its observation window
exercised the S3 bootloader's rollback path. The original 0.4.0 in `ota_0`
reported Valid and Idle 2.5 seconds after reset. At 7.5 seconds the router
reported the original endpoint identity and another bonded reading of 0%,
1.5 seconds old, with regulation still off. Both recoveries used the
existing application and enrollment without a repair flash or recommissioning.
The operator confirmed HA showed **Online**, **S3 firmware 0.4.0**, **Update
state Idle** and **Last install requested: 0.4.1-recovery.1** after rollback.

These tests cover a mid-download reset and a reset before first-boot
confirmation. They leave resets during boot-selection metadata writes,
runtime failures after confirmation and recovery with four TRVs untested.

### Build 12 failed before receiving build 13 on December 4

Matter Server 9.3.0 validated the local 0.8.1 image and offered it to the commissioned S3 over Thread. The S3 accepted the provider announcement and queried for the image. While still running 0.8.0, its OTA Requestor recorded **Checking → Downloading** for build 13, a **Download error** with **0 bytes received**, then **Downloading → Idle** with reason **Failure**. The report contained no platform error code. This attempt did not exercise patch reconstruction. The bridge continued answering Matter reads. [Read the S3 update status in Home Assistant](../updates.md#gateway-s3-ota)

After one in-place power cycle, the operator read **0.7.0-pilot.1 (build 10), Idle** from the S3. The same enrolled TRV reported reachable, 0% open, a 20 °C target, valve-only regulation, calibrated, firmware 1.5.2 and −56 dBm. Temperature and battery were unknown at that observation. The rollback established that build 12 had not been accepted by the bootloader. ESP-IDF blocks a new OTA while the running slot is pending verification.

The PSRAM-enabled SDK configuration had selected 1,024 OpenThread message buffers. The built-in pool occupied internal BSS. With 65 buffers the linked OpenThread instance shrank by 122,752 bytes. Build 14 also gives a pending application two minutes to complete a Matter publication and synchronize the BLE host before requesting bootloader rollback. [ESP-IDF rollback states](https://docs.espressif.com/projects/esp-idf/en/v6.1.1/esp32s3/api-reference/system/ota.html#app-rollback)

## Pending evidence and release gates

The [current board report](2026-11-24-board-bringup.md) establishes Thread attachment
and router election, Wi-Fi uninitialized, runtime heap and passive BLE reception
after successful HA commissioning. The user confirmed four simulated climates,
four valve controls and battery entities. Test-DCL trust is required on the controller
for this development image. Mesh forwarding performance, Wi-Fi RF inactivity,
device-type conformance and a full review of HA composition/grouping
remain open. The single-TRV tests above record BLE command durations,
position feedback and setpoint readback. Four-TRV latency and concurrency,
RF coexistence under Thread traffic, multi-TRV persistence through OTA,
downstream BLE update recovery and the 14-day pilot still require validation.
One physical TRV completed a [vendor firmware update](2026-12-03-trv-firmware-update.md#first-installation-from-ha).
The installed bridge has since reported the current vendor image ready and
the operator has confirmed [sensor recovery on build 16](#trv-152-temperature-and-battery).
The [capability matrix](../matter-mapping.md) identifies unresolved standard mappings.

Binary-library redistribution review remains incomplete. Current SDK source patches
are recorded in the dependency notices; no TRV firmware images were introduced.
SDK warnings about duplicate Kconfig definitions
and unused/uninitialized values in unused vendor clusters were observed; they did not
fail the builds. They are upstream warnings, not hardware qualification results.

At the foundation milestone the repository was private. Local checks and hosted
workflow results were recorded separately. GitHub's private-repository tier
returned 403 for branch protection and 404 for private vulnerability reporting.
See [maintainer responsibilities](../../MAINTAINERS.md) for the public project and
[development workflows](../development-versions.md) for current CI triggers.

## Wireless TRV maintenance in S3 0.5.0

Local S3 application SHA-256 `de7f67f0b351d3d9ecbae598d42152bf072bbecb494e337c2100af6b4268fb88`. The 128,766-byte Matter patch reconstructed this application from the original 0.4.0 application. The manager accepted the wrapped patch for numeric base 7 and target 9. Native host suites, Python checks, a mobile Chromium panel and a temporary HA Core 2026.11.3 instance with stock Shelly and BT 2.0.0 passed. The HA fixture exercised calibration dispatch, the protected mode switch in both directions, connected-link RSSI, and scoped percentage control. The [installed TRV observations](#maintenance-readings-on-one-installed-trv) cover the corresponding hardware checks.

For a mounted TRV on permanent power, first verify reachability, current position, mode, calibration and the dBm reading in HA. During a suitable service window, record initial settings, pause the selected room's competing commands, perform one calibration and wait for its receipt, then check reported position and mode. Exercise a deliberate regulator change and restoration, verifying the original setpoint, chosen opening and normal heating control afterward. [TRV maintenance](../manager.md#service-an-enrolled-trv)

### Installation from the running recovery build

On December 3 the operator observed **0.4.1-recovery.1** on the bridge card. Manager 0.5.0 rejected the patch for build 7 at import. The archived full recovery application (build 8) matched its recorded SHA-256. A new 129,210-byte patch reconstructed the same 0.5.0 application and passed the installed manager's checks for build 8. The patch file SHA-256 is `863cbc3b6fad332ed54d648712e264aceecd0de70f1e69fbc73d6ebac75d6faf`. With the board on permanent power, the operator installed it over Thread and confirmed S3 **0.5.0** and the enrolled TRV reachable in Home Assistant.

### Maintenance readings on one installed TRV

After the update, the operator read **Calibrated**, **−60 dBm** and **Valve only** on the enrolled TRV's manager card. The valve reported 0% open, an internal sensor reading of 18 °C, a target of 20 °C, 37% battery and a clear valve fault. The TRV reported firmware 1.5.0. These readings establish the baseline for testing a calibration request and a regulator-mode change.

The operator then started one mechanical calibration from **TRV maintenance**. The mounted TRV showed `C0` and the operator observed the motor move. The manager subsequently showed **Last calibration request → TRV confirmed calibrated**. This verifies command delivery and post-command calibration readback for one mounted TRV through Home Assistant.

On the same enrollment the operator applied **TRV regulation** and observed the **Regulation** reading change to **TRV**. After applying **Valve only**, the reading returned to **Valve only**. Both observations came from the reported mode on the TRV card.

At the end of the sequence, the read-only **Valve opening** and **Target** readings again showed 0% and 20 °C. The operator resumed Better Thermostat for this TRV. Intermediate openings during motor movement were unmeasured.

### Build 14 recovery and local TRV staging

On December 4 the installed bridge updated wirelessly from build 10 to build 14. The operator’s live S3 status showed **Applied build 14** and **Applying → Idle · Success**. The bonded TRV reported reachable, 0% opening, 20 °C target, valve-only regulation, calibrated and −56 dBm on firmware 1.5.2. Temperature and battery were unknown. The bridge reported no NAT64 route for its vendor lookup.

For build 15 the HA acquisition code fetched Shelly’s stable 496,348-byte GBL, bracketed by matching catalogue reads. The receiver’s container checks passed. Its SHA-256 was `3021de6071ccb740da71eff647548a87b0c9ac103dd26864eb4327441174e80c`. Local IPv6 and Matter fixtures exercised upload, independent checksum comparison and rejection of a changed catalogue. The firmware host tests rejected truncated and malformed uploads. The field check asks for **Ready** and a matching digest on the installed bridge with NAT64 off.

On the installed bridge the operator subsequently saw **TRV firmware staging → Ready** for `20261118-081429/v1.5.2@1cf4e423`, the same build that the enrolled TRV already ran. It remained reachable at 0% opening, with a 20 °C target, valve-only regulation, calibrated status, clear fault and −63 dBm. The card still showed **Unknown** for TRV temperature, battery percentage, regulator sensor and regulator reading. The pilot now confirms the ready state. The independent panel checksum, a subsequent real manufacturer release and interrupted downstream recovery remain open.

### TRV 1.5.2 temperature and battery

Three successive BLE advertisements from the enrolled TRV contained a 20.0 °C target, 17.3 °C measured temperature, 37% battery and a four-byte BTHome raw object. An independent read of the TRV’s Sample BTHome Data characteristic returned the same four-byte raw object and 17.3 °C with a later 36% battery reading. Build 15 required this object's payload to be exactly one byte. Replaying a captured frame in the host suite reproduced the rejected sample.

Build 16 consumes the raw object's declared length after checking that the full payload is present. Regression tests cover the captured frame, the earlier one-byte form, truncated objects and a following external-temperature reading. The BLE poll still uses the enrolled peer's bonded GATT sample and its packet freshness checks. [BTHome raw object format](https://bthome.io/format/#text-and-raw-sensors) · [Earlier physical sensor readings](2026-11-27-physical-sensors.md)

After installing S3 0.9.1 (build 16), the operator confirmed that **TRV temperature**, **Battery**, **Regulator sensor** and **Regulator reading** all appeared again in Home Assistant on the enrolled 1.5.2 TRV. The operator confirmed presence only. The numeric values above came from the earlier direct BLE observations.
