# Updating the firmware in an enrolled Shelly BLU TRV

## Which image belongs to this TRV?

On December 3, 2026 the following checks agreed for model `SBTR-001AEU`. The pilot TRV had hardware ID 0, bootloader 5 and application `20260728-102342/v1.5.0@aa8644cc`. Its Matter child reported the same installed build. [TRV device information](https://shelly-api-docs.shelly.cloud/docs-ble/Devices/BLU_ZB/trv/#shellygetdeviceinfo) · [Installed-build verification](2026-11-28-installed-firmware.md)

| Source | Observation |
| --- | --- |
| Shelly BLE Debug on Android, with the enrolled TRV selected | Offered **1.5.2**. The operator left 1.5.0 installed. |
| Original Gen3 gateway, parameterless `BluTrv.CheckForUpdates` | Returned `20261118-081429/v1.5.2@1cf4e423`. A temporary local diagnostic log identified the model catalogue. Logging was restored to its prior setting and verified. |
| Independent HTTPS request from the manager | The same full build ID came directly from Shelly’s model catalogue, without credentials or a gateway. |
| Model application image on the same vendor host | Retrieved 496,348 bytes. The Gecko Bootloader (GBL) v3 container marked its contents encrypted and passed its container CRC. Local SHA-256 was `3021de6071ccb740da71eff647548a87b0c9ac103dd26864eb4327441174e80c`. |

The public catalogue lists a model build. The phone supplied the per-device offer on this hardware. The text file contained no image digest or hardware-revision list. The local SHA-256 identifies the bytes inspected. Establishing eligibility for other hardware and verifying an installed application require separate evidence. Vendor firmware remains hosted by Shelly. [Model catalogue](https://repo.shelly.cloud/firmware/BLE_DEVICES/SBTR-001AEU.txt) · [Vendor application image](https://repo.shelly.cloud/firmware/BLE_DEVICES/SBTR-001AEU.gbl) · [Gateway check](https://shelly-api-docs.shelly.cloud/gen2/Devices/Gen3/ShellyBluGwG3/#blutrvcheckforupdates)

Shelly previously announced 1.5.1 with calibration changes for hardware ID 1. Its public technical changelog had listed 1.5.0 when the manager’s earlier changelog-based check was tested. Manager 0.6.0 uses the same model catalogue as the stock gateway. [Technical changelog](https://shelly-api-docs.shelly.cloud/docs-ble/changelog_mg27/) · [Shelly 1.5.1 announcement](https://community.shelly.cloud/announcement/53-new-blu-trv-firmware-v151-released/)

## Home Assistant Settings → Updates

Manager 0.6.0 introduced a firmware update entity for each identified, enrolled TRV. Its unique ID includes the fabric, node, endpoint and enrollment identity. Discovery works without enabling Shelly compatibility. HA shares one release lookup across the TRVs, checks again every 12 hours and accepts an immediate check from the manager panel. Heating control and installed-version reporting use the local network. [Manager instructions](../manager.md#update-firmware)

A local HA Core 2026.11.3 instance with two enrolled-device fixtures reported an update for installed 1.5.0 and offered 1.5.2. After one child reported the new build, HA cleared only that child’s offer. A failed catalogue fetch produced an unknown candidate, and the next successful fetch restored it. The mobile browser test checked the panel’s release result and its link to Settings → Updates. On the pilot HA OS screen, the notification appeared in the expected section but displayed “BLU TRV Bridge Manager”. The 0.6.0 test registered the Matter fixture under the manager’s configuration entry, which hid the device association error. [HA update entity API](https://developers.home-assistant.io/docs/core/entity/update/) · [HA Settings implementation](https://github.com/home-assistant/frontend/blob/dev/src/panels/config/core/ha-config-section-updates.ts)

### Device association in manager 0.6.1

HA scopes device identifiers to a configuration entry. In 0.6.0 the manager registered a second device using the Matter TRV identifier. HA assigned it the manager’s name. In 0.6.1 the manager resolves the original Matter registry device under the Matter entry. The update entity attaches to the existing Shelly TRV when compatibility is connected, and to the Matter TRV otherwise. HA reads the row’s heading and area directly from that device. The owner of a custom update entity remains the manager. [HA update row rendering](https://github.com/home-assistant/frontend/blob/20261028.8/src/panels/config/dashboard/ha-config-updates.ts) · [HA update grouping](https://github.com/home-assistant/frontend/blob/20261028.8/src/panels/config/core/ha-config-section-updates.ts)

The regression test uses distinct Matter, manager and stock Shelly config entries. It starts with the 0.6.0 manager-owned device, keeps the update entity ID through migration, and checks its attachment to a renamed Shelly TRV in an assigned area. It also exercises reload, compatibility disconnect and reconnect, with an independent second enrollment. The number alias stays on its Matter TRV. Chromium also opened the stock frontend (20261028.8) at `/config/updates` on the temporary HA instance. The externally installed updates section showed **Bathroom TRV**, **Test bathroom**, and **1.5.2** alongside the other TRV’s separate row. This check used fixture devices and a local test account. The operator subsequently confirmed the TRV name on the physical HA OS installation.

## Transfer, progress and recovery

The pilot completed one physical 1.5.0 → 1.5.2 update through the stock HA Shelly integration. The remaining release gates include acquiring future images on the running bridge and recovering from an interrupted transfer.

| Stage | Established | Remaining acceptance test |
| --- | --- | --- |
| Select the application | Public model catalogue and encrypted GBL are accessible over trusted HTTPS. | Verify applicable hardware and bootloader, application identity and vendor validation rules. Define how to handle a catalogue change during acquisition. |
| Enter update mode | The pilot used the OTA service and the TRV’s documented reconnection address to update one bonded TRV. | Verify handling of failed handover and reconnection on other supported hardware. |
| Transfer and install | One enrolled TRV reported the full 1.5.2 build after a physical install from HA. | Measure elapsed transfer time and progress on hardware and exercise the error paths. |
| Recover service | Shelly documents phone-based slow OTA recovery and the bootloader’s limited wake window. | On an isolated unit, interrupt transfer and verify recovery, bond, Matter endpoint, regulator mode, setpoint, valve position and independent control of other TRVs. |

[Shelly BLU update and app downloads](https://shelly-api-docs.shelly.cloud/docs-ble/common/#support-over-the-air-firmware-update-ota) · [Gen3 gateway update method](https://shelly-api-docs.shelly.cloud/gen2/Devices/Gen3/ShellyBluGwG3/#blutrvupdatefirmware) · [Silicon Labs Bluetooth OTA reference](https://www.silabs.com/documents/public/application-notes/an1086-gecko-bootloader-bluetooth.pdf) · [Shelly recovery procedure](https://support.shelly.cloud/en/support/solutions/articles/103000339395-shelly-blu-trv-unresponsive-after-firmware-update)

On the mounted 1.5.0 TRV, the operator found the Silicon Labs OTA service in normal mode. Its control characteristic advertised Write and Write Without Response. The installation below exercised that interface on the same TRV.

### First installation from HA

Manager 0.7.0 and local S3 `0.7.0-pilot.1` exercise **Settings → Updates → Shelly → [TRV name] → Install**. The update entity belongs to the stock Shelly integration on the existing device. The receiver restricts the trial to the observed 1.5.0 application, hardware ID 0, bootloader 5 and the staged 1.5.2 image. HA reads the current official catalogue, downloads the model image over HTTPS, compares its SHA-256 with the staged copy and checks the catalogue again before dispatch. Ordinary heating stays local.

The S3 checks the enrolled peer and running firmware before requesting handover, reads its documented reconnection address, discovers the OTA service again and counts acknowledged data writes. A fresh bonded read of the complete target build confirms success. An interrupted or uncertain write requires operator inspection. The pilot serializes BLE operations on the bridge during transfer.

In a local HA Core 2026.11.3 test, the renamed Shelly device acquired a stock update entity. HA issued an install through aioshelly, displayed acknowledged transfer progress and returned to up-to-date after the fixture reported the complete new build. The second fixture kept its own pending update. A changed catalogue was rejected before the Matter action. A separate HTTPS check compared the complete official image with the receiver's digest.

On the pilot HA OS installation the operator saw **1.5.2** on the enrolled Shelly-compatible TRV in **Settings → Updates → Shelly**. After installing the offer, the operator read **Reachable** and **`20261118-081429/v1.5.2@1cf4e423`** on that TRV’s bridge card. This is the build the bridge reads over bonded BLE and publishes on the Matter child. It matches the vendor target and confirms the physical 1.5.0 → 1.5.2 update for this device.

| Reading after the update | Observed value |
| --- | --- |
| Valve opening, target and regulation | 0%, 20 °C, Valve only |
| TRV temperature and regulator reading | 18.9 °C on both, internal sensor |
| Battery and BLE signal | 37%, −60 dBm |
| Valve fault and calibration | Clear, Calibrated |

For the mounted-device test, record the opening, target, regulation and endpoint, pause its room thermostat and start one install on the named TRV. After restart check the full build, bond, same endpoint and heating readbacks before resuming control. If transfer stops, inspect the TRV and follow the manufacturer's recovery instructions. The phone recovery procedure can use a fresh battery. [Shelly recovery instructions](https://support.shelly.cloud/en/support/solutions/articles/103000339395-shelly-blu-trv-unresponsive-after-firmware-update)

### Acceptance for everyday updates

The manager 0.10.1 HA Core test drops the first Matter progress reply after an accepted start and the first read of the installed version after transfer. The stock Shelly update entity recovers progress and completes after reading the full target build. The fixture records exactly one start for that install. A missed read does not extend the existing 260-second progress deadline. Interruption of the physical BLE transfer still needs a separate recovery test.

Use the same installed HA manager and S3 firmware to discover and install a subsequent eligible model release. The user should only select the named TRV under **Settings → Updates → Shelly** and confirm. HA or the bridge must acquire and stage the official image at runtime, check applicable hardware, handle a changed or unavailable catalogue, and verify the restarted TRV. Manual imports, a newly compiled S3 application, phone pairing and an original Shelly gateway are outside the everyday workflow. Validate interruption, recovery and availability of other enrolled TRVs before deployment. The local pilot exercises one release pair and still requires its image to be staged at build time.

In the 0.7.0 pilot the HA download verifies the vendor file against the SHA-256 advertised by the S3. The manager discards those downloaded bytes after hashing. The S3 reads its BLE transfer bytes from a file linked into its application, and its advertised target is compiled as the full 1.5.2 build ID. Staging a subsequent release requires a change to the receiver.

A second-release test ran against the same receiver fixture after it reported 1.5.2. When its simulated catalogue advanced to 1.5.3, the manager reported the new version, the Shelly RPC returned an empty offer, and the fixture received no additional install action. 1.5.3 was a test value. The next staging test must start with an empty receiver cache, deliver official image bytes after boot, and compare the receiver's full build ID and digest with the downloaded file before enabling installation. The same 1.5.2 file can exercise this staging check on an already updated TRV without another BLE write.

### Runtime staging in 0.8.0

The production staging routine ran in the host harness with an empty cache and two distinct synthetic releases. It kept the first transfer’s bytes across publication of the second, skipped repeat downloads, and rejected corrupt, partial, relabelled and downgraded images and a catalogue change during acquisition. The same container parser accepted a fresh 496,348-byte download of Shelly’s current 1.5.2 file. HA Core 2026.11.3 exercised an existing renamed stock Shelly device. After simulated runtime staging it offered 1.5.3, accepted one operator install and cleared the offer on full-build readback. The 1.5.3 fixture is synthetic.

For the installed system, upgrade the S3 once and wait for **TRV firmware staging → Ready**. Select **Check TRV firmware** and compare the reported verified digest to the current vendor file. An already-current TRV can stay in service. Staging over the installation’s Thread route, the next real manufacturer release and interrupted BLE recovery require field evidence.

On December 4 the installed parent reported S3 0.8.0, build 12, online and idle. Staging reported a DNS lookup failure. The installation’s HA OpenThread Border Router app was running with NAT64 disabled. A LAN lookup returned an A record and no AAAA record for the vendor host, and HTTPS from the development machine returned the 1.5.2 build ID. The native Matter valve also showed unavailable after an interview refresh. From beside the powered bridge, the operator’s phone saw the TRV advertising at approximately −50 dBm. The BLE reconnect result on this installation and a successful download over its Thread route remain to be verified. [Staging troubleshooting](../updates.md#when-the-card-says-to-check-dns-and-nat64)

## Standard Matter exposure

The pinned Matter 1.6.1 model exposes the installed version on the bridged child. Its OTA Requestor addresses the commissioned node. The endpoint in an OTA provider announcement identifies the provider. The project still needs a conforming per-child installation and progress mapping for other controllers. HA’s native update entity covers the HA discovery interface. [Pinned OTA Requestor](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/data_model/1.6.1/clusters/OTARequestor.xml) · [Bridged Device Basic Information](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/data_model/1.6.1/clusters/BridgedDeviceBasicInformationCluster.xml) · [Stock HA Shelly update implementation](https://github.com/home-assistant/core/blob/2026.11.3/homeassistant/components/shelly/update.py)
