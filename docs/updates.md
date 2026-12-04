# Firmware updates: two independent investigations

## Gateway S3 OTA

The prototype enables the standard Matter OTA Requestor on endpoint 0. Two 0x3E0000
S3 application slots and OTA metadata support IDF boot rollback. H2 RCP firmware stays
pinned and USB-updatable; it is not embedded in the S3 OTA image. Never erase NVS or
`bridge_store` during an application update.

The [HA manager](manager.md#update-firmware) implements local image import, version selection, installation requests and running-version verification using the API shipped with JavaScript Matter Server 9.3.0. Controller fixtures cover these calls. A full 0.3.1 → 0.3.2 installation and an exact-base 0.4.0-rc.1 → 0.4.0 patch both passed on 9.3.0 with the enrolled TRV recovered. One bridge recovered its enrolled TRV after an interrupted transfer and again after a reset while the new image was pending verification. [Physical update](validation/results.md#physical-gateway-ota) [Matter Server 9.3.0](https://github.com/home-assistant/app-matter-server/releases/tag/9.3.0) · [Controller protocol](https://github.com/matter-js/matterjs-server/blob/v1.5.5/docs/websockets_api.md)

Use the pinned SDK OTA image tool to wrap the S3 application binary with its correct
vendor/product identifiers, monotonically increasing software version and version
string. The wrapper is not a flash image or H2 image. A release process must verify
that metadata agrees with the image, publish checksums and include notices. Signing,
anti-rollback policy, trust provisioning and recovery are required before production.
Default SDK development credentials are unsuitable for a production release.

Importing copies the image to Matter Server. Installing a full image transfers the whole
S3 application across Thread. The bridge uses the SDK's receiver-driven
transfer with a maximum block size of 1,024 bytes. The 1,651,793-byte 0.3.2
image therefore takes at least 1,614 blocks. The ESP32 requestor writes each
received block to flash and requests the next one. During this stage HA shows the installed
version alongside **Downloading** and the progress percentage. Elapsed time
between two progress readings gives an estimate for that installation.
[Pinned ESP32 image processor](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/src/platform/ESP32/OTAImageProcessorImpl.cpp)
· [Requestor block-size limit](https://github.com/espressif/connectedhomeip/blob/0998b87db7aeed765852b778e79cb7d2afb1f909/src/app/clusters/ota-requestor/DefaultOTARequestorDriver.h)

If an installation request leaves the parent at **Idle** on its previous build, open **Bridge firmware → Read S3 update status** in manager v0.8.2 or later. This reads the running build and update state directly from the online S3. With Matter Server schema 14, the panel also lists up to twelve retained OTA events, newest first. A **Download error** can include the target build, byte count and platform error code. Record the event sequence before retrying or restarting the bridge. Events may come from earlier attempts and can expire. The **Last install requested** label records Matter Server accepting the request. The **TRV firmware staging** row describes the separate download of a vendor image for a TRV.

From S3 build 14, a pending application has two minutes from boot to publish its Matter endpoints and synchronize the BLE host. A timer requests rollback if the trial fails and ESP-IDF can recover the previous slot. In manager v0.8.3, a fresh **Read S3 update status** can show **S3 ready for another update** after the boot check. The installed version can appear in HA before that check completes.

Acceptance: import the image on 9.3.0, discover it in HA, install, reboot and verify the
new S3 version, unchanged H2 checksum and retained endpoint ids/fabrics/bonds. Interrupt
download and installation separately; boot a deliberately unhealthy test image and
verify the previous application returns. In the prototype the image is marked valid
only after model and Thread initialization, a complete state publication and BLE host
synchronization succeed. That boot check alone does not prove network or valve health.
A pending-verification reset exercised the bootloader fallback on one
commissioned bridge. Resets during boot-selection metadata writes and
unhealthy behavior after confirmation remain open.
[Physical recovery test](validation/results.md#interrupted-wireless-update-on-december-2) · [ESP-IDF rollback states](https://docs.espressif.com/projects/esp-idf/en/v6.1.1/esp32s3/api-reference/system/ota.html#app-rollback)

## Smaller wireless updates

S3 software version 6 (0.4.0-rc.1) introduces the dual-format receiver.
A bridge running an earlier release needs one full image to gain patch support.
After that, import a patch for its installed build in **Bridge firmware**, check
the offered version, and confirm installation as usual. The filename ends in
`-from-N.ota`, where N is the installed numeric Matter software version. Use
the full image when the installed build has a different hash, even if it has the
same version label. The receiver writes the reconstructed application into the
inactive slot and validates it before selecting it for boot. A patch uses the
standard Matter OTA transfer over the existing Thread network.

Generate a patch from the exact distributed full images of two releases.
For an older development checkout, back up the generated `firmware/sdkconfig`
and regenerate it from this version's defaults using `idf.py -C firmware set-target esp32s3`
before building. The wrapper checks that patch reception is enabled.
Rebuilding the base from its tag can produce different bytes. Keep the two
original wrappers. In these commands set BASE and TARGET to their paths
relative to the project root.

```sh
./tools/dev.sh python3 -m pip install --target /workspace/.cache/ota-tools -r tools/ota-patch-requirements.txt
./tools/dev.sh env PYTHONPATH=/workspace/.cache/ota-tools python3 tools/build_delta_ota.py "$BASE" "$TARGET"
```

The generator verifies both full wrappers, reconstructs the target byte for byte,
and sets both Matter applicability bounds to the source version. Import only the
chosen variant for the update. If a patch fails the base check, import the full
image for that target and retry. A patch derived offline from 0.3.1 and 0.3.2
was 53,431 bytes before Matter wrapping, versus 1,651,712 application bytes.
Transfer time depends on patch size, flash writes and Thread conditions.
The 26,181-byte 0.4.0 patch took 66 seconds from update query to Idle on the
reference installation, including restart. [Full-image and wireless patch measurements](validation/results.md#physical-gateway-ota)

## TRV vendor firmware

The bridge reads the installed build ID from the enrolled TRV and publishes
it as `BridgedDeviceBasicInformation.SoftwareVersionString` on the TRV's
endpoint. Home Assistant uses this attribute for the child device's firmware field.
The parent device's firmware field identifies the S3 application.
[Hardware validation](validation/2026-11-28-installed-firmware.md) · [Home Assistant Matter adapter](https://github.com/home-assistant/core/blob/dev/homeassistant/components/matter/adapter.py)

Manager 0.6.0 publishes a native Home Assistant update entity on each identified BLU TRV. The model catalogue is fetched once for all enrollments, from Shelly’s public HTTPS repository. Each TRV supplies its own installed version over BLE. Open **Settings → Updates** to see a newer release. A catalogue outage makes the offered version unknown. Normal heating continues locally. [Manager instructions](manager.md#update-firmware)

### Local staging through Home Assistant

With manager v0.9.0 and S3 build 15 or later, Home Assistant can deliver Shelly’s stable SBTR-001AEU release to the bridge. Leave NAT64 off on the border router. Home Assistant needs HTTPS access to Shelly and a local IPv6 route to the commissioned bridge. The manager gets its IPv6 addresses from Matter Server. Heating continues over Matter and BLE while staging runs in the background.

After a fresh enrolled TRV becomes reachable and the catalogue is available, the manager fetches the model file from Shelly. It opens a one-transfer receiver on the S3 using an administrator-authenticated Matter action. The manager sends the file over TCP port 58271 on Thread. The S3 allocates up to 2 MiB of PSRAM, checks the GBL structure and CRC, and computes SHA-256. The manager reads the S3’s digest over Matter and rechecks the vendor catalogue before accepting those exact bytes with a separate, single-candidate action ID. An interrupted or unapproved upload expires. The bridge retains its previous verified image through a failed transfer.

An empty cache after a reboot and a newly published catalogue build trigger staging automatically. Open **BLU TRV Bridge → [TRV] → TRV firmware staging** for progress. Once it shows **Ready**, choose **TRV firmware → Check TRV firmware** for an independent digest comparison. An already-current TRV can stay in service for this check. Future eligible updates use **Settings → Updates → Shelly → [TRV name] → Install**. The operator’s install action starts the separate BLE transfer.

If local staging retries, check that HA Core can reach the bridge’s routable IPv6 address on TCP 58271. The receiver opens for 45 seconds after the authenticated action. The manager retries failed staging after five minutes while the bridge and an enrolled TRV are reachable. A successful local stage stays cached in RAM while HA checks the vendor catalogue every 12 hours.

### Automatic staging on S3 0.8.0

Automatic staging requires manager and S3 0.8.0 or later. Update the S3 through **Bridge firmware**. Build 12 starts checking Shelly’s stable SBTR-001AEU catalogue once it has an enrolled endpoint. From 0.8.1 (build 13), the S3 waits for a fresh bonded position reading from at least one enrolled TRV and an idle BLE operation before starting the background check. It checks again every 12 hours and retries failures with backoff. For each new eligible release the S3 downloads the encrypted application directly from Shelly into PSRAM. After a bridge restart it reacquires the image.

The reference board uses octal PSRAM. The existing Thread border router must provide outbound HTTPS and DNS resolution, including NAT64 for an IPv4-only vendor server. Home Assistant supplies the bridge clock through Matter Time Synchronization when needed. The **TRV firmware staging** reading shows progress or the reason for a retry. **TRV firmware → Check TRV firmware** compares the ready bridge digest with an independent HTTPS download. This read-only check also works when the TRV already runs the current release.

For an eligible update, open **Settings → Updates → Shelly → [TRV name] → Install**. The S3 compares the bonded TRV’s model, hardware ID 0, bootloader 5 and running firmware with the request before entering its bootloader. The manager checks the manufacturer’s current bytes and release ID again. A new stage or enrollment gets a new Matter StartAction ID. The transfer retains its selected bytes through completion and requires the restarted TRV to report the full expected build.

The supported model package is an encrypted GBL v3 application of at most 2 MiB. A new container profile or hardware revision requires review. The earlier 0.7.0 pilot used a private image embedded in the S3 application. Its manager compatibility remains available for that release pair. [Pilot results, recovery and staging validation](validation/2026-12-03-trv-firmware-update.md)

### When the card says to check DNS and NAT64

Build 12 shows this message when its OpenThread lookup returns no usable IPv6 address for `repo.shelly.cloud`. A parent that shows **Online** has a working local Matter connection. Reaching an IPv4-only firmware server also needs an IPv4 translation route. The Home Assistant OS **OpenThread Border Router** app defaults to `nat64: false`. You can read the setting under **Settings → Apps → OpenThread Border Router → Configuration**. [HA app configuration](https://github.com/home-assistant/addons/blob/master/openthread_border_router/config.yaml) · [OpenThread upstream DNS and NAT64](https://openthread.io/codelabs/openthread-border-router-nat64)

If you choose to provide IPv4 access to the Thread network, enable NAT64 on the existing border router during a suitable restart window. Its restart can briefly interrupt other Thread devices. The S3 retries automatically after failures, with a maximum interval of 16 minutes. Once staging shows **Ready**, select **Check TRV firmware** to compare the cached image with Shelly’s copy.

If the enrolled TRV also shows **Unavailable**, inspect **Open TRV device** and its Matter valve. HA has no confirmed opening while this state persists. With manager and S3 0.8.1, the **Last TRV Bluetooth poll** row on the unavailable TRV shows the last step, result and age reported by the online bridge. A phone scan can confirm the TRV is advertising. The bridge’s result shows how far its own bonded read progressed. Record the row while leaving the enrollment in place. **TRV firmware staging** reports the separate internet lookup. Build 13 identifies a missing NAT64 route when the lookup fails and no border router advertises one on Thread. [TRV link diagnostics](real-trv-bringup.md)
