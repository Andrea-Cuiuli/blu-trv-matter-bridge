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

The regression test uses distinct Matter, manager and stock Shelly config entries. It starts with the 0.6.0 manager-owned device, keeps the update entity ID through migration, and checks its attachment to a renamed Shelly TRV in an assigned area. It also exercises reload, compatibility disconnect and reconnect, with an independent second enrollment. The number alias stays on its Matter TRV. Chromium also opened the stock frontend (20261028.8) at `/config/updates` on the temporary HA instance. The externally installed updates section showed **Bathroom TRV**, **Test bathroom**, and **1.5.2** alongside the other TRV’s separate row. This check used fixture devices and a local test account. Physical HA OS display confirmation for this correction is pending.

## Transfer, progress and recovery

Installation from HA remains a release blocker. The original gateway exposes a per-TRV update RPC to its own clients. Implementing the same feature with an independent BLE central requires the following evidence.

| Stage | Established | Remaining acceptance test |
| --- | --- | --- |
| Select the application | Public model catalogue and encrypted GBL are accessible over trusted HTTPS. | Verify applicable hardware and bootloader, application identity and vendor validation rules. Define how to handle a catalogue change during acquisition. |
| Enter update mode | Shelly documents a reconnection-address characteristic. Silicon Labs describes a reference OTA service and an application-controlled handover. | Identify the supported handover on a bonded BLU TRV and reconnect to the selected device’s update service. Verify how authorization carries over. |
| Transfer and install | The reference bootloader supports GBL delivery. Shelly’s phone application supplies a supported update path. | Confirm transfer commands, accepted chunk sizes, acknowledgements, completion and error handling on this model. Report acknowledged progress and reread the full running build after restart. |
| Recover service | Shelly documents phone-based slow OTA recovery and the bootloader’s limited wake window. | On an isolated unit, interrupt transfer and verify recovery, bond, Matter endpoint, regulator mode, setpoint, valve position and independent control of other TRVs. |

[Shelly BLU update and app downloads](https://shelly-api-docs.shelly.cloud/docs-ble/common/#support-over-the-air-firmware-update-ota) · [Gen3 gateway update method](https://shelly-api-docs.shelly.cloud/gen2/Devices/Gen3/ShellyBluGwG3/#blutrvupdatefirmware) · [Silicon Labs Bluetooth OTA reference](https://www.silabs.com/documents/public/application-notes/an1086-gecko-bootloader-bluetooth.pdf) · [Shelly recovery procedure](https://support.shelly.cloud/en/support/solutions/articles/103000339395-shelly-blu-trv-unresponsive-after-firmware-update)

The next hardware check is read-only service discovery on an enrolled TRV in normal operating mode. Record the advertised OTA service and characteristic UUIDs and properties if present. For a first installation, reserve a service window, capture the starting heating state and retain the phone recovery path. After a successful transfer, verify the full running build and the same enrollment before reenabling competing commands. Keep credentials, provisioning exports and raw device logs private.

## Standard Matter exposure

The pinned Matter 1.6.1 model exposes the installed version on the bridged child. Its OTA Requestor addresses the commissioned node. The endpoint in an OTA provider announcement identifies the provider. The project still needs a conforming per-child installation and progress mapping for other controllers. HA’s native update entity covers the HA discovery interface. [Pinned OTA Requestor](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/data_model/1.6.1/clusters/OTARequestor.xml) · [Bridged Device Basic Information](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/data_model/1.6.1/clusters/BridgedDeviceBasicInformationCluster.xml) · [Stock HA Shelly update implementation](https://github.com/home-assistant/core/blob/2026.11.3/homeassistant/components/shelly/update.py)
