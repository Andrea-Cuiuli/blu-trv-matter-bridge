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

Gateway OTA success says nothing about TRV updates. Retain the TRV vendor firmware.
Investigate each item independently and record evidence in the capability matrix:

1. Obtain the correct vendor image and metadata through an authorized acquisition
   path, including model/version compatibility, integrity and authenticity checks.
2. Establish redistribution terms. Do not mirror vendor images or include them in
   releases without permission; user-supplied acquisition may be necessary.
3. Document BLE transfer, authentication, chunking, progress, battery constraints,
   version confirmation and reconnect behavior on the actual installed TRV firmware.
4. Test interrupted transfer, lost power, wrong model and recovery with a spare TRV;
   preserve a vendor-supported recovery path.
5. Find legitimate standard Matter exposure for bridged update availability, initiation
   and progress. No vendor cluster, overloaded attribute or fake root OTA target.

No image acquisition/redistribution permission, BLE transfer implementation or standard
bridged update mapping has been established. These remain full-parity release blockers.
