# Manage the bridge in Home Assistant

The **BLU TRV Bridge** sidebar panel runs on Home Assistant. It uses the existing HA login, Matter controller and device registry. An administrator can manage multiple commissioned bridges. Closing the panel leaves each bridge operating independently. A Home Assistant thermostat can continue using its own room sensor and the standard valve entity.

## Install and open

1. Commission the bridge in HA's Matter integration. Previously enrolled TRVs can be discovered on earlier firmware. S3 **0.3.0** adds pairing from the HA panel. If an earlier build appears as TEST_PRODUCT, update the S3 and re-interview the parent in Matter.
2. Starting with Home Assistant 2026.11, HACS is built into **Settings → Marketplace**. Open it as an administrator and select **Add from link** in the upper-right corner. Connect GitHub if prompted.
3. Enter `acuiuli/shelly-blu-matter-bridge` in **GitHub link** and select **Add**. If asked for the type, choose **Integration**. Open **BLU TRV Bridge Manager** and select **Install**.
4. Complete the integration setup when it opens. If Home Assistant asks for a restart, follow the prompt. You can also finish setup under **Settings → Devices & services → Add integration → BLU TRV Bridge Manager**. Then open **BLU TRV Bridge** in the sidebar. [Home Assistant Marketplace instructions](https://www.home-assistant.io/integrations/marketplace/#custom-repositories)

Marketplace installs numbered [GitHub Releases](https://github.com/acuiuli/shelly-blu-matter-bridge/releases). If **Installed version** shows a commit such as `7353843` and **Latest version** shows `v0.2.1`, HA may say **Up-to-date** because it compares the digits in the commit as a build number. To switch, close the update dialog and open **Settings → Marketplace → BLU TRV Bridge Manager**. On the repository page select **⋮ → Install another version**, choose the numbered release, and select **Install**. Restart Home Assistant, then check that **Installed version** shows the tag. This updates the manager and preserves TRV enrollment. [Marketplace version selection](https://www.home-assistant.io/integrations/marketplace/#installing-another-version)

For a manual installation, copy the complete [blu_trv_bridge directory](../custom_components/blu_trv_bridge) into the HA configuration directory under `custom_components/blu_trv_bridge/`. Restart Home Assistant and add the integration under **Settings → Devices & services**.

HA Core 2026.11.3, its Matter Python client 1.5.5 and the JavaScript Matter Server 9.3.0 are the reference combination. The bridge needs power and its Thread connection. HA can run on another machine. The panel requires no USB passthrough, Shelly account, extra server or network key.

## Find an existing TRV

Open the commissioned bridge card. **Open bridge device** takes you to the bridge’s device page in Home Assistant. The manager lists physical TRVs automatically, including unavailable ones. If a TRV you previously enrolled is missing, choose **Refresh TRVs**. This re-interviews the bridge and reads its endpoint lists and TRV identities over Matter. An endpoint with incomplete identity information can appear with read-only readings until its identity is confirmed. Existing enrollments, bonds and settings survive this refresh.

## Add a TRV

1. Open **Add a TRV** on the intended bridge and choose **Valve only** or **TRV regulation**.
2. Short-press the button beside the battery cover on **one new TRV**. When it displays **bLE**, select **Start pairing** in HA. The commissioned bridge opens a bounded BLE scan over its existing Thread connection. With S3 0.2.0, the guide offers the older S3 BOOT procedure. Earlier S3 builds support enrollment through USB.
3. The manager waits for a newly enrolled TRV to reconnect over its bond and report the chosen mode. Select the confirmed TRV, enter its name, select its HA area and save.

The first four physical enrollments have slots independent of the simulators. The panel displays physical devices. A full table, multiple pairing advertisements, an installed peer, a PIN-protected device or a busy radio can prevent enrollment. The guide can refresh the Matter interview. A deliberate retry for the same pending peer reuses its reservation. USB diagnostics and identity-checked removal are described in [TRV bring-up](real-trv-bringup.md).

## Assign a room temperature sensor

Open **Regulator room sensor**, select a sensor by name and area, then select **Apply source**. A compatible source exposes Temperature Measurement on the same HA Matter fabric. The controller reads the temperature, grants the bridge View permission on that sensor endpoint when needed, writes the standard Binding, and reads the lists back. This also handles reassignment. Choose **Use internal sensor** to remove the assignment. An existing sensor permission created outside the manager stays under its owner's control.

**Assigned** describes the controller's verified binding. **Regulator sensor** and **Regulator reading** come from the TRV's BLE telemetry. Wait for **External** and a reading after assigning a sensor, and **Internal** after removing it. The firmware restores internal sensing if its external source expires. The separate **TRV temperature** remains available when an external reading is active. Arbitrary HA sensor entities can feed a software thermostat that controls the valve. Direct delivery into the TRV currently requires a Matter source.

## Read and control heating

On each TRV card, the opening, setpoint, temperatures, battery, regulator mode and general fault reflect the last available Matter report. **Last HA report** timestamps an HA entity update. USB diagnostics include the downstream BLE sample age. **Heating controls** calls the native HA valve and climate services on that enrolled device. **Open TRV device** takes you to that TRV’s Home Assistant device page, where you can find its entities, history and automations. A submitted command is confirmed when the TRV reports its new value.

## Update firmware

- **Bridge S3.** Build the project image below or obtain a trusted project release. Under **Bridge firmware**, import the `.ota` file, check the available update, review its version and confirm installation. Import checks the Matter header, VID/PID, version bounds, S3 application identity, software string, partition size and SHA-256. The checksum detects corruption. Verify the release's provenance before import. The panel retains the requested version across HA restart and compares it with the running build after the bridge returns. Progress depends on the requestor's reports. Matter Server needs a writable OTA provider directory and custom-image support. [Matter Server import](https://github.com/matter-js/matterjs-server/blob/v1.5.5/README.md#importing-custom-ota-firmware-files)
- **TRV.** **Check Shelly release notes** retrieves the manufacturer's public changelog on demand and compares its highest TRV-specific stable version with the build read from the valve. Only the changelog request uses the internet. The manufacturer app checks eligibility for the particular unit, installs the encrypted firmware over BLE and shows transfer progress. The card links to Shelly's app downloads. The bridge reads the installed build at its next hourly firmware check or an explicit USB reconnect. Installation through the bridge and Matter progress for each TRV remain open requirements. [Shelly release notes](https://shelly-api-docs.shelly.cloud/docs-ble/changelog_mg27/) · [Shelly BLE firmware update and recovery](https://shelly-api-docs.shelly.cloud/docs-ble/common/#support-over-the-air-firmware-update-ota)
- **H2 radio.** Service the pinned RCP separately over USB1. [Firmware updates](updates.md)

From the repository root, build the S3 OTA image locally:

```sh
./tools/dev.sh idf.py -C firmware build
./tools/dev.sh python3 tools/build_ota.py
```

The 0.3.0 build produces `firmware/build/blu-trv-bridge-s3-0.3.0.ota` with Matter software version 3. Use an image with a higher software version than the installed firmware.

## Validation

The regression suite covers fresh sensor and permission reads, unrelated entries, shared sensors, failed writes, restart cleanup and an offline source. The HA runtime test uses real panel registration and authorization with a fixture Matter controller. Chromium drives the mobile interface with fixture devices. Run the optional tests with HA Core 2026.11.3's Matter dependencies, the matching client, and Playwright with Chromium installed:

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
python tests/manager/runtime.py firmware/build/blu-trv-bridge-s3-0.3.0.ota
python tests/manager/panel.py
```

The next installation checks are HA-triggered enrollment on a spare or deliberately isolated TRV, persistent IKEA sensor assignment and removal, and S3 OTA installation and rollback with the same bonded identities. Run the four-TRV and 14-day pilot after the one-TRV checks. [Hardware validation results](validation/results.md)
