# Manage the bridge in Home Assistant

The **BLU TRV Bridge** sidebar panel runs on Home Assistant. It uses the existing HA login, Matter controller and device registry. An administrator can manage multiple commissioned bridges. Closing the panel leaves each bridge operating independently. A Home Assistant thermostat can continue using its own room sensor and the standard valve entity.

## Install and open

1. Commission the bridge in HA's Matter integration. Previously enrolled TRVs can be discovered on earlier firmware. S3 **0.3.0** adds pairing from the HA panel. If an earlier build appears as TEST_PRODUCT, update the S3 and re-interview the parent in Matter.
2. Starting with Home Assistant 2026.11, HACS is built into **Settings → Marketplace**. Open it as an administrator and select **Add from link** in the upper-right corner. Connect GitHub if prompted.
3. Enter `Andrea-Cuiuli/blu-trv-matter-bridge` in **GitHub link** and select **Add**. If asked for the type, choose **Integration**. Open **BLU TRV Bridge Manager** and select **Install**.
4. Complete the integration setup when it opens. If Home Assistant asks for a restart, follow the prompt. You can also finish setup under **Settings → Devices & services → Add integration → BLU TRV Bridge Manager**. Then open **BLU TRV Bridge** in the sidebar. [Home Assistant Marketplace instructions](https://www.home-assistant.io/integrations/marketplace/#custom-repositories)

Marketplace installs numbered [GitHub Releases](https://github.com/Andrea-Cuiuli/blu-trv-matter-bridge/releases). If **Installed version** shows a commit such as `7353843` and **Latest version** shows `v0.2.1`, HA may say **Up-to-date** because it compares the digits in the commit as a build number. To switch, close the update dialog and open **Settings → Marketplace → BLU TRV Bridge Manager**. On the repository page select **⋮ → Install another version**, choose the numbered release, and select **Install**. Restart Home Assistant, then check that **Installed version** shows the tag. This updates the manager and preserves TRV enrollment. [Marketplace version selection](https://www.home-assistant.io/integrations/marketplace/#installing-another-version)

If a new release is missing from **Settings → Updates**, open **Settings → Marketplace → BLU TRV Bridge Manager → ⋮ → Refresh information**. Check Updates again. The manager and the S3 application have separate install steps.

For a manual installation, copy the complete [blu_trv_bridge directory](../custom_components/blu_trv_bridge) into the HA configuration directory under `custom_components/blu_trv_bridge/`. Restart Home Assistant and add the integration under **Settings → Devices & services**.

HA Core 2026.11.3, its Matter Python client 1.5.5 and the JavaScript Matter Server 9.3.0 are the reference combination. The bridge needs power and its Thread connection. HA can run on another machine. The panel requires no USB passthrough, Shelly account, extra server or network key.

## Find an existing TRV

Open the commissioned bridge card. **Open bridge device** takes you to the bridge’s device page in Home Assistant. The manager lists physical TRVs automatically, including unavailable ones. If a TRV you previously enrolled is missing, choose **Refresh TRVs**. This re-interviews the bridge and reads its endpoint lists and TRV identities over Matter. An endpoint with incomplete identity information can appear with read-only readings until its identity is confirmed. Existing enrollments, bonds and settings survive this refresh.

If S3 **0.3.0** shows a reachable TRV with a position and the message **confirm its identity**, that firmware created the Matter UniqueID attribute with an empty value. Install S3 **0.3.1** or later and choose **Refresh TRVs** once. The corrected firmware uses the TRV's existing enrollment ID. You can use manager 0.3.0 with the fixed S3. Manager 0.3.1 also explains this condition on the card. [Board verification](validation/results.md#s3-031-enrollment-identity)

## Add a TRV

1. Open **Add a TRV** on the intended bridge and choose **Valve only** or **TRV regulation**.
2. Short-press the button beside the battery cover on **one new TRV**. When it displays **bLE**, select **Start pairing** in HA. The commissioned bridge opens a bounded BLE scan over its existing Thread connection. With S3 0.2.0, the guide offers the older S3 BOOT procedure. Earlier S3 builds support enrollment through USB.
3. The manager waits for a newly enrolled TRV to reconnect over its bond and report the chosen mode. Select the confirmed TRV, enter its name, select its HA area and save.

The first four physical enrollments have slots independent of the simulators. The panel displays physical devices. A full table, multiple pairing advertisements, an installed peer, a PIN-protected device or a busy radio can prevent enrollment. The guide can refresh the Matter interview. A deliberate retry for the same pending peer reuses its reservation. USB diagnostics and identity-checked removal are described in [TRV bring-up](real-trv-bringup.md).

## Rename a TRV in Home Assistant

Open **BLU TRV Bridge → [your TRV] → Device names and room**. Edit **Matter TRV name** for the device with the native valve. If you have connected the TRV through **Shelly compatibility**, edit **Shelly-compatible TRV name** for the device with the stock Shelly climate, valve-position number and firmware update. Select **Save changes**. You can edit either name or both together. **Matter TRV room** assigns the native device to a Home Assistant area.

These are Home Assistant device display names. Existing entity IDs, Better Thermostat selections and automation references keep their values. If an automation still references a removed gateway's entities, use the climate and valve-position IDs on **Open Shelly TRV device** to update that automation. [Automation migration](home-assistant.md#automation-migration)

## Assign a room temperature sensor

Open **Regulator room sensor**, select a sensor by name and area, then select **Apply source**. A compatible source exposes Temperature Measurement on the same HA Matter fabric. The controller reads the temperature, grants the bridge View permission on that sensor endpoint when needed, writes the standard Binding, and reads the lists back. This also handles reassignment. Choose **Use internal sensor** to remove the assignment. An existing sensor permission created outside the manager stays under its owner's control.

**Assigned** describes the controller's verified binding. **Regulator sensor** and **Regulator reading** come from the TRV's BLE telemetry. Wait for **External** and a reading after assigning a sensor, and **Internal** after removing it. The firmware restores internal sensing if its external source expires. The separate **TRV temperature** remains available when an external reading is active. Arbitrary HA sensor entities can feed a software thermostat that controls the valve. Direct delivery into the TRV currently requires a Matter source.

## Read and control heating

**Heating controls** uses the native HA valve and climate services. **Open TRV device** opens the TRV's entities, history and automations. **Last HA report** timestamps an HA entity change. Use **Last TRV Bluetooth poll** on S3 build 17 to check the scheduled downstream read independently.

### Check a valve that does not open

When a room calls for heat, compare the room thermostat's demand with **Valve opening** and **Last completed valve request**. A shared zone can be heating another room while this TRV is closed. **Unknown** followed by **0%** after a failed request means the bridge withheld the previous reading and later measured zero. The requested percentage alone cannot confirm movement.

On S3 builds 17 and 18, **Failed at target read (code 10)** means the bridge could not use the TRV temperature setpoint data before submitting a position command. S3 0.10.4 (build 19) reads only the four valve control fields for direct Open and Close. No change to the TRV's temperature settings is needed. If a failure persists, record the new stage, code, poll result and actual opening before restarting.

Manager 0.10.4 watches accepted opening requests through the manager, its number and Shelly compatibility. It creates a persistent HA notification if no positive opening has been confirmed after one minute. Repeated positive requests share the deadline. A confirmed positive percentage or a new Close ends the watch. This detects a valve staying closed or unknown. Compare the delayed result with the actual request to check the exact percentage. The watch runs in memory and does not send phone messages by itself.

To check Better Thermostat, observe a normal heating cycle without issuing a separate valve command. Compare its requested percentage with the bridge's delayed result, the native Matter valve's `current_position` and the Shelly-compatible number. Require a later confirmed zero when demand ends. Keep the room guard and shared boiler interlock enabled.

### Bluetooth disconnected before acknowledgement

Code 7 at **write acknowledgement** means the S3 submitted a write and lost the Bluetooth connection before it received a successful reply. The TRV may have moved. **Last completed valve request** keeps this history until another operation finishes or the S3 restarts. **Valve opening** comes from a separate observation. For example, a 100% request can lose its acknowledgement while a later poll reads 100%. The panel then says **Current reading matches**. A later position can also reflect a manual change.

Leave the controls alone and watch **Last TRV Bluetooth poll** for a fresh completed read. Starting with build 20, a submitted write without settled feedback keeps the opening unknown for at least twelve seconds before the bridge can publish a recovery reading. If the opening stays unknown or differs from demand, keep safety interlocks enabled and record the request, poll age, reported opening and any fault. Do not send repeated commands to clear a historical error. A percentage alone cannot verify water flow.

### Check a valve that does not close

Starting with manager 0.10.2, a Close sent through the manager, its number or its Shelly compatibility endpoint starts a one-minute watch. A repeated Close keeps the original deadline. An unconfirmed closure raises one persistent HA notification per affected TRV on the next manager refresh. Confirmed 0% or a later accepted opening request ends the watch. The watch runs in memory while the manager is loaded. It cannot observe commands sent directly to the Matter valve by another controller. For phone alerts and protection across manager restarts, separately monitor the actual safety interlock in your heating automation.

Install the manager before S3 build 17. On that build, an identical pending Close shares the current operation. The opening is unknown during motion. The S3 keeps the immediate read for diagnostics and publishes the settled read taken about twelve seconds later. **Last completed valve request** shows the target and the result of that operation, even if a later manual adjustment has changed **Valve opening**. A failed stage and numeric code help distinguish an incomplete Bluetooth preflight, write rejection, missing readback and a position mismatch. **Minimum opening**, **Valve boost** and **Temperature override** are read-only observations from scheduled polls.

The manager checks the enrolled identity and reads the bridge's time-limited position observation in its support log. With builds 9–16 it reads the valve state, opening, targets and identity directly instead. A missing or inconsistent result becomes unknown. If closure is required, check power, mounting, calibration, signal and faults. For a valve-only TRV intended to be closed, verify its own percentage display and confirm 0% in HA. Keep safety interlocks enabled. A reported percentage cannot prove hydraulic isolation.

### When Better Thermostat reports a missing climate entity

If the same climate entity comes and goes, first check the TRV's **Availability**, **Last TRV Bluetooth poll** and **Last completed valve request**. Copy the readings before restarting. A failed valve operation and a lost connection require different checks.

S3 0.10.3 (build 18) keeps the thermostat reachable while the last authenticated contact is fresh. A failed position check withdraws the opening and schedules a read after about two seconds. A missing opening must never count as zero. If no further contact succeeds, the original 630-second timeout still applies. Manager 0.10.3 asks the stock Shelly integration to reconnect when the enrolled TRV returns. This preserves entity IDs and sends no valve commands.

If the TRV is **Reachable** and its climate is still unavailable, compare the native Matter and compatibility entities and check HA Core logs for the compatibility gateway. If the TRV itself stays unavailable, check the last poll result, power and BLE range. Keep the existing safety interlock enabled.

### Use a percentage number

Open **Open TRV device** and find **Valve opening**. The manager adds this number automatically for each identified physical TRV. Automations can call `number.set_value` with a whole percentage from 0 to 100. Zero sends Matter Close. Its state follows the reported opening. It becomes unavailable if confirmed position is unknown, the TRV is unreachable, or its own temperature regulator is enabled. Fresh enrollment creates a new identity.

### Use Better Thermostat 2.0.0

1. On the TRV card, expand **Shelly compatibility → Connect to Shelly integration**. The TRV must be reachable in valve-only mode with a confirmed position. If these readings are missing, choose **Refresh TRVs** on the bridge card.
2. Select **Open Shelly TRV device**. HA's built-in Shelly integration creates a climate entity and a **Valve position** number on that device. Its default name ends in **(Shelly compatibility)**. Compare the number with **Valve opening** and the native valve's `current_position` under **Open TRV device**.
3. In Better Thermostat, configure this room to use that device's climate as its controlled TRV. BT selects its stock Shelly adapter and detects valve-only control. In its advanced settings keep your existing controller that produces a valve position, such as PID, MPC or TPI. Keep the room sensor, heating rules and boiler lease for that room. Transfer control from the old climate when ready. Existing automations that target a vendor entity ID need their target changed once.
4. For a field test, observe a BT-requested opening and closure on both device pages. Record the requested opening, confirmed position, closure and availability. Other rooms can continue using the original gateway.

The manager runs the Shelly API on `127.0.0.1` inside Home Assistant Core. It saves a separate port and identity for each enrollment. Closing the panel has no effect on operation. **Stop Shelly compatibility** closes the local endpoint. To remove its HA entities too, delete the matching **compatibility gateway** entry from the Shelly integration. Use the Matter device and manager for setpoints, room-sensor assignment and firmware. The compatibility API implements the valve-position write used by BT. Manager and S3 0.5.0 also support mechanical calibration, confirmed regulator settings and a heating target in regulated mode. Stock Shelly may also display generic firmware or external-temperature controls which this endpoint cannot operate.

## Service an enrolled TRV

Use manager and S3 **0.5.0** or later. Open the enrolled TRV card and read **Calibration** and **TRV Bluetooth signal**. The signal is the S3's connected BLE reading in dBm. The usual BLE poll interval is five minutes. Missing or expired samples appear as **Unknown**. If the bridge has just gained the new firmware and diagnostics stay unknown, choose **Refresh TRVs** once to refresh its Matter interview.

- **Change the regulator.** Under **TRV maintenance → Automatic temperature control**, choose **Valve only** or **TRV regulation**, select **Apply control mode**, and confirm. Check **Regulation** for the reported mode. Enabling regulation lets the TRV move according to its current temperature target. Switching off regulation leaves direct opening control available. Use **Close valve** when a confirmed zero opening is required.
- **Calibrate.** Keep the TRV mounted and choose a service window. Pause competing writes for that TRV, record its opening and mode, then select **Calibrate TRV** once and confirm. The bridge checks its bond and error bits, sends one mechanical command, waits at least 12 seconds after submission and requests a fresh health read. **Last calibration request** distinguishes waiting, TRV-confirmed calibration, failure and uncertain delivery. Recheck opening and mode before resuming control. The last-request receipt lasts until bridge restart. **Calibration** is the TRV's current independent state.
- **Use the Shelly integration.** The compatibility device exposes the standard Shelly calibration button, calibration problem and BLE signal fields. The stock signal entity may need enabling in the device's diagnostic entities. The stock calibration problem entity follows the vendor error bit. Home Assistant can display clear when an optional error list is missing. Use the manager's three-state **Calibration** reading and request receipt when checking completion. An existing integration may need a reload to discover new optional entities.

The bridge uses the standard Actions, Diagnostic Logs and Thermostat clusters. Calibration is a named device action. The manager decodes a bridge-specific support-log format. A generic Matter controller needs knowledge of that format to display individual calibration and RSSI fields. Direct valve writes still require valve-only operation.

## Update firmware

- **Bridge S3.** Build the project image below or obtain a trusted project release. Under **Bridge firmware**, import the `.ota` file, check the available update, review its version and confirm installation. Import checks the Matter header, VID/PID, version bounds, S3 application identity, software string, partition size and SHA-256. The checksum detects corruption. Verify the release's provenance before import. The panel retains the requested version across HA restart and compares it with the running build after the bridge returns. Progress depends on the requestor's reports. Matter Server needs a writable OTA provider directory and custom-image support. [Matter Server import](https://github.com/matter-js/matterjs-server/blob/v1.5.5/README.md#importing-custom-ota-firmware-files)
- **TRV.** With manager 0.6.0 or later, open **Settings → Updates** for a pending firmware release on an enrolled TRV. Discovery-only offers appear in the section for updates installed outside HA. The manager checks Shelly’s model catalogue when it discovers the first enrolled TRV and every 12 hours thereafter. For an immediate check, open the TRV card and select **TRV firmware → Check TRV firmware**. HA reads the installed version from the Matter child. A failed catalogue check gives an unknown update state. The manager also checks the manufacturer’s complete model image at installation. Shelly BLE Debug can install releases on a nearby TRV. [Vendor update guide and app downloads](https://shelly-api-docs.shelly.cloud/docs-ble/common/#support-over-the-air-firmware-update-ota) · [Downstream update validation](validation/2026-12-03-trv-firmware-update.md)
- **H2 radio.** Service the pinned RCP separately over USB1. [Firmware updates](updates.md)

**Which TRV is the update for?** Manager 0.6.1 attaches the firmware notification to the existing Shelly-compatible TRV when connected, using its Home Assistant device name and room. Otherwise it uses the enrolled Matter TRV. Upgrading from 0.6.0 corrects an existing notification labelled “BLU TRV Bridge Manager” on the next inventory refresh. The same update entity follows the TRV through this change. A separate Marketplace update for the manager has its own integration version.

With manager v0.9.0 and S3 build 15, Home Assistant can stage Shelly’s firmware on the bridge over local IPv6 with NAT64 disabled. The catalogue check and transfer run automatically while the TRV stays in service. [Local staging and verification](updates.md#local-staging-through-home-assistant)

With manager and S3 0.8.0, an enrolled device connected through **Shelly compatibility** receives a stock Shelly update when the S3 stages a newer stable model image. **TRV firmware staging** shows the bridge’s result. Choose **TRV firmware → Check TRV firmware** to compare a ready image against Shelly. Open **Settings → Updates → Shelly → [your TRV name]** to install an eligible update. The manager suppresses the duplicate notification once the matching stock offer appears. Older S3 receivers with discovery-only capability continue to report the catalogue. [Staging requirements](updates.md#automatic-staging-on-s3-080)

From the repository root, build the S3 OTA image locally:

```sh
./tools/dev.sh idf.py -C firmware build
./tools/dev.sh python3 tools/build_ota.py
```

The generated file is `firmware/build/blu-trv-bridge-s3-<version>.ota`. For a bridge running Matter software version 6 or later, the manager also accepts a smaller update for the exact installed base. Select the corresponding `-from-N.ota` file and use the same import and install controls. [Build and select a wireless patch](updates.md#smaller-wireless-updates)

Manager **0.5.1** shows the numeric S3 build on the bridge card and reads it directly from the bridge when validating an import. For example, S3 **0.4.0** is build **7**, and **0.4.1-recovery.1** is build **8**. An update from the latter needs a patch generated from that exact recovery image, ending in `-from-8.ota`. The full target image is an alternative when a matching patch is unavailable. The manager’s own Marketplace version identifies the HA integration.

## Validation

The regression suite covers fresh sensor and permission reads, unrelated entries, shared sensors, failed writes, restart cleanup and an offline source. The HA runtime test uses real panel registration and authorization with a fixture Matter controller. Chromium drives the mobile interface with fixture devices. Run the optional tests with HA Core 2026.11.3's Matter dependencies, the matching client, and Playwright with Chromium installed:

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
python tests/manager/runtime.py firmware/build/blu-trv-bridge-s3-0.3.2.ota
python tests/manager/panel.py
```

To reproduce the stock Shelly and BT test, use the same HA environment with the requirements listed by HA Core's built-in Shelly integration and BT 2.0.0 (including NumPy) installed. Extract BT's source tag into a separate directory. From the bridge repository, pass the directory containing BT's `custom_components/` on the Python path. The test starts a temporary HA instance on loopback and supplies two simulated Matter TRVs.

```sh
PYTHONPATH="/path/to/better_thermostat-2.0.0:." python tests/manager/shelly_compatibility.py
```

The next installation checks are HA-triggered enrollment on a spare or deliberately isolated TRV, persistent IKEA sensor assignment and removal, and OTA recovery with multiple bonded TRVs. Run the four-TRV and 14-day pilot after the one-TRV checks. [Hardware validation results](validation/results.md)
