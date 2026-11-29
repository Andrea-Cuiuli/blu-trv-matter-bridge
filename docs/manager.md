# Manage the bridge in Home Assistant

The **BLU TRV Bridge** sidebar panel runs on Home Assistant. It uses the existing HA login, Matter controller and device registry. An administrator can manage multiple commissioned bridges. Closing the panel leaves each bridge operating independently. A Home Assistant thermostat can continue using its own room sensor and the standard valve entity.

## Install and open

1. Commission the bridge in HA's Matter integration. Use S3 firmware **0.2.0** for the physical pairing button and confirmed regulator temperature source. If an earlier build appears as TEST_PRODUCT, update the S3 and re-interview the parent in Matter.
2. Starting with Home Assistant 2026.11, HACS is built into **Settings → Marketplace**. Open it as an administrator and select **Add from link** in the upper-right corner. Connect GitHub if prompted.
3. Enter `acuiuli/shelly-blu-matter-bridge` in **GitHub link** and select **Add**. If asked for the type, choose **Integration**. Open **BLU TRV Bridge Manager** and select **Install**.
4. Complete the integration setup when it opens. If Home Assistant asks for a restart, follow the prompt. You can also finish setup under **Settings → Devices & services → Add integration → BLU TRV Bridge Manager**. Then open **BLU TRV Bridge** in the sidebar. [Home Assistant Marketplace instructions](https://www.home-assistant.io/integrations/marketplace/#custom-repositories)

For a manual installation, copy the complete [blu_trv_bridge directory](../custom_components/blu_trv_bridge) into the HA configuration directory under `custom_components/blu_trv_bridge/`. Restart Home Assistant and add the integration under **Settings → Devices & services**.

HA Core 2026.11.3, its Matter Python client 1.5.5 and the JavaScript Matter Server 9.3.0 are the reference combination. The bridge needs power and its Thread connection. HA can run on another machine. The panel requires no USB passthrough, Shelly account, extra server or network key.

## Add a radiator

1. On the intended bridge card, select **Add a radiator** and choose **Valve only** or **Radiator regulation**. Valve only suits a thermostat that issues percentage commands. Radiator regulation lets the TRV act on its target temperature.
2. Put **one** Shelly BLU TRV into pairing mode with a short press of the button beside the battery cover. On the running bridge, hold **S3 BOOT** for **2 seconds** for valve only or **6 seconds** for radiator regulation, then release. Leave the board powered and its reset button alone.
3. The bridge scans for 12 seconds, checks the model, reserves a slot, bonds, reads the protected characteristics and verifies the regulator flag. A separate bonded connection supplies the position and control mode. The guide looks for a new reachable radiator with the chosen mode. Confirm the radiator, enter its name, select its HA area and save.

The first four physical enrollments have slots independent of the simulators. The panel displays physical devices. A full table, multiple pairing advertisements, an installed peer, a PIN-protected device or a busy radio can prevent enrollment. The guide can refresh the Matter interview. A deliberate retry for the same pending peer reuses its reservation. USB diagnostics and identity-checked removal are described in [radiator bring-up](real-trv-bringup.md).

## Assign a room temperature sensor

Open **Regulator room sensor**, select a sensor by name and area, then select **Apply source**. A compatible source exposes Temperature Measurement on the same HA Matter fabric. The controller reads the temperature, grants the bridge View permission on that sensor endpoint when needed, writes the standard Binding, and reads the lists back. This also handles reassignment. Choose **Use internal sensor** to remove the assignment. An existing sensor permission created outside the manager stays under its owner's control.

**Assigned** describes the controller's verified binding. **Regulator sensor** and **Regulator reading** come from the TRV's BLE telemetry. Wait for **External** and a reading after assigning a sensor, and **Internal** after removing it. The firmware restores internal sensing if its external source expires. The separate **Radiator temperature** remains available when an external reading is active. Arbitrary HA sensor entities can feed a software thermostat that controls the valve. Direct delivery into the radiator currently requires a Matter source.

## Read and control heating

On each radiator card, the opening, setpoint, temperatures, battery, regulator mode and general fault reflect the last available Matter report. **Last HA report** timestamps an HA entity update. USB diagnostics include the downstream BLE sample age. **Heating controls** calls the native HA valve and climate services on that enrolled device. **HA radiator device** opens its standard entities, history and automation controls. A submitted command is confirmed when the radiator reports its new value.

## Update firmware

- **Bridge S3.** Build the project image below or obtain a trusted project release. Under **Bridge firmware**, import the `.ota` file, check the available update, review its version and confirm installation. Import checks the Matter header, VID/PID, version bounds, S3 application identity, software string, partition size and SHA-256. The checksum detects corruption. Verify the release's provenance before import. The panel retains the requested version across HA restart and compares it with the running build after the bridge returns. Progress depends on the requestor's reports. Matter Server needs a writable OTA provider directory and custom-image support. [Matter Server import](https://github.com/matter-js/matterjs-server/blob/v1.5.5/README.md#importing-custom-ota-firmware-files)
- **Radiator.** **Check Shelly release notes** retrieves the manufacturer's public changelog on demand and compares its highest TRV-specific stable version with the build read from the valve. Only the changelog request uses the internet. The manufacturer app checks eligibility for the particular unit, installs the encrypted firmware over BLE and shows transfer progress. The card links to Shelly's app downloads. The bridge reads the installed build at its next hourly firmware check or an explicit USB reconnect. Installation through the bridge and Matter progress for each radiator remain open requirements. [Shelly release notes](https://shelly-api-docs.shelly.cloud/docs-ble/changelog_mg27/) · [Shelly BLE firmware update and recovery](https://shelly-api-docs.shelly.cloud/docs-ble/common/#support-over-the-air-firmware-update-ota)
- **H2 radio.** Service the pinned RCP separately over USB1. [Firmware updates](updates.md)

From the repository root, build the S3 OTA image locally:

```sh
./tools/dev.sh idf.py -C firmware build
./tools/dev.sh python3 tools/build_ota.py
```

The 0.2.0 build produces `firmware/build/blu-trv-bridge-s3-0.2.0.ota` with Matter software version 2. Use an image with a higher software version than the installed firmware.

## Validation

The regression suite covers fresh sensor and permission reads, unrelated entries, shared sensors, failed writes, restart cleanup and an offline source. The HA runtime test uses real panel registration and authorization with a fixture Matter controller. Chromium drives the mobile interface with fixture devices. Run the optional tests with HA Core 2026.11.3's Matter dependencies, the matching client, and Playwright with Chromium installed:

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
python tests/manager/runtime.py firmware/build/blu-trv-bridge-s3-0.2.0.ota
python tests/manager/panel.py
```

The next installation checks are button enrollment on a spare or deliberately isolated radiator, persistent IKEA sensor assignment and removal, and S3 OTA installation and rollback with the same bonded identities. Run the four-radiator and 14-day pilot after the one-radiator checks. [Hardware validation results](validation/results.md)
