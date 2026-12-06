# Validation gates and roadmap

Evidence advances gates; documentation or a successful build does not establish RF,
controller or real-valve behavior. Do not start the complete BLE client until transport
feasibility has passed. Keep a spare TRV and vendor recovery option available.

| Gate | Work | Required evidence |
| --- | --- | --- |
| 0: Before hardware | English foundation, pinned toolchain, host tests, cross-build, full matrix | Reproducible checks, explicit mapping blockers and dependency inventory |
| 1: Transport | Commission simulator into existing Thread; Wi-Fi disabled; FTD and post-commission BLE | Matter access over Thread, resolved config, observed eligibility/roles, BLE scan/connection; forwarding when elected router |
| 2: Compatibility | Four climates/valves/batteries; grouping/conformance; stock BT through Shelly compatibility; automation migration; S3 OTA | Descriptor tree, HA entities, requested/reported behavior, 9.3.0 import/install/rollback report |
| 3: One real TRV | Bond/read/write/reconnect, manual changes, direct mode, maintenance | Original gateway off; reboot-retained bond/identity; confirmed position; every required function tested |
| 4: Four TRVs | Concurrent commands, absent valve, stale telemetry, interference, resets and interrupted updates | Independent recovery and no obsolete replay; memory/latency/error measurements |
| 5: Pilot | Four-valve installation for at least 14 consecutive days, then second gateway/seven valves | No manual recovery, recorded metrics and two unique bridges on the same Thread network |
| Full parity | All required matrix rows including TRV firmware updates | Legitimate standard-only mappings and passing acceptance evidence; otherwise stay experimental |

Every hardware run records command count, confirmed count, failure categories,
latency p50/p95/max, memory free/minimum, reconnect time, stale duration, S3/H2 reset
reasons and manual interventions. Set numeric service objectives after initial real
measurements; do not invent a single timeout for all BLE operations.
For a commissioned bridge, the [USB recorder](../real-trv-bringup.md#record-normal-heating-over-usb)
captures per-slot command counts, retained BLE readbacks, reachability and heap during normal heating.

Gate 3 includes direct onboarding without a Shelly app/account or vendor gateway:
test a reset previously registered valve and separately a never-registered new valve.
Verify physical reset semantics rather than assuming app/HA deletion erased bonds.
Leave the Matter bridge commissioned, enroll through USB, explicitly configure
valve-only control, and verify real child discovery in HA. Prove the regulator flag
survives S3 restart/TRV battery replacement, that other bits are preserved, and that
position control refuses an enabled/unknown regulator. A protected read failure must
not become an invented clear status. See the [test procedure](../real-trv-bringup.md).

Test absent/out-of-range valve, batteries removed/replaced, stale/invalid packets,
manual ring changes during delayed commands, rapid target replacement, gateway/HA/BR
restart, RCP reset, topology role changes, interrupted S3 and TRV updates, and retained
identities after OTA/fabric changes. When Router, demonstrate actual forwarding of
another node's traffic. Child/REED operation must retain Matter and BLE functionality.

Review local TRV behavior without gateway/HA, including external sensor fallback,
frost/window modes and schedules; no safety behavior is inferred from simulator output.
Use the [report template](report-template.md) and attach only sanitized evidence.

## Next field check after build 16

The installed day-zone relay renewed its 600-second lease after 312.63 seconds during ordinary heating. For the room-level check, capture a normal opening and closure of the enrolled TRV with the reported valve position, the thermostat's heating action and the zone decision at each transition. Other rooms can keep the relay on when this TRV closes. [Zone automation evidence](results.md#zone-automation-compatibility)

The operator identified a second installed TRV running vendor firmware 1.5.0 in valve-only mode. At the start of its maintenance window, recheck both TRVs' reachability and reported state. Record the second TRV's HA entity references, regulation mode, setpoint and opening before switching its control. Keep the vendor gateway serving its other rooms. Use **Add a TRV → Valve only** in the [HA manager](../manager.md#add-a-trv). Confirm that the second enrollment has its own identity and that both rooms receive the correct feedback while issuing overlapping commands. Check recovery of one unavailable TRV while the other continues to respond. Keep boiler leases and temperature locks active.

If the second TRV already has a genuine vendor update available, its normal **Settings → Updates → Shelly** installation can exercise the entire runtime-staging path on an eligible device. Observe the first TRV during that transfer. A later real vendor release and interrupted downstream recovery remain separate checks. [Firmware validation](2026-12-03-trv-firmware-update.md#acceptance-for-everyday-updates)
