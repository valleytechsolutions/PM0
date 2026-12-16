# Connections

PM0 starts offline. A USB device appearing in Linux, a Bluetooth name, or a saved address is a candidate; it is not proof of the hardware model or a working link.

![Connections menu with an empty device list and the available connection actions](../../screenshots/connections.png)

The preview contains no actual device addresses. Discovered and saved candidates appear above these actions during normal use.

## USB

1. Power the Cardputer through USB-C2 for the initial check, set its USB switch to **Host**, and attach one Proxmark.
2. Close other clients using that device.
3. Open **Connections**, choose **Refresh USB** if needed, and select the candidate matching your Proxmark.
4. Use **I** to inspect USB identity/access and **Console → `hw version`** to read the live model and firmware. `hw status` provides module and hardware status.

USB descriptors alone never authorize a firmware profile. Prefer stable `/dev/serial/by-id/` entries when available.

## Simple Bluetooth setup

1. Turn on the BlueShark Bluetooth radio or PM5 BWM. Keep it close to the Cardputer for the first connection.
2. Open **Connections → Connect Bluetooth**, or press **C** in Connections.
3. PM0 performs a bounded active scan. A single recognized product is selected automatically; several matches open a chooser.
4. For an unpaired BlueShark, PM0 tries the factory PIN once. If it uses a different PIN, enter it in the retry screen.
5. PM5/BWM normally tries open BLE first. If pairing protection is enabled, use the passkey retry or select its BLE endpoint and press **P**.
6. PM0 checks the live `hw version` response before remembering an automatic or selected wireless connection. Open Console to use the selected endpoint.

Pairing codes are not saved in PM0's connection settings. A previously verified address can be recognized when its name is missing. Removing its saved endpoint with **D** also removes that automatic recognition. Fresh scan evidence is still required for automatic setup.

A generic HC-05 name or an unnamed new radio is not automatically treated as a Proxmark. Use **Scan Bluetooth**, identify the correct physical module, and explicitly select Classic or BLE. PM0 then checks its live hardware response. A nearby serial radio is not necessarily your device.

BlueShark uses Bluetooth Classic with `bt:<MAC>`; PM5/BWM uses BLE with `ble:<MAC>`. The documented BlueShark factory PIN is `1234`; the BWM passkey entry initially offers `123456`, which must match the module's actual configuration. See the [RRG BlueShark manual](https://github.com/RfidResearchGroup/proxmark3/blob/master/doc/bt_manual_v10.md) and [BWM guide](https://github.com/RfidResearchGroup/proxmark3/blob/master/doc/md/PM5_Start_Here/PM5-BWM-USAGE.md).

## Manual endpoints and BWM fallback

**Add endpoint** accepts supported `/dev/` serial paths and upstream `bt:`, `ble:`, `tcp:`, and `udp:` endpoints. A manually entered address is saved explicitly; it is not automatically promoted to a verified Bluetooth device.

For a selected BWM BLE entry, **B** starts the optional upstream Bleak bridge. It exposes only a temporary loopback TCP endpoint on the Cardputer. Press B again to stop it. It also stops when changing away from it, activating another client, or exiting PM0. Guided flashing is blocked through this fallback bridge; use a supported direct endpoint.

**Use offline console** closes the live selection and returns PM0 to offline use. Bluetooth needs a local radio link but no Internet access. Network endpoints need their local network even when no Internet service is available.

## Current acceptance limits

BlueShark on the test unit has not completed pairing. Its radio was visible but did not return a name; BlueZ failed before requesting a PIN, and the HCI result was Page Timeout. The official settings-reset command identified its UART module but stopped after the name-setting command was not acknowledged. This is unresolved, not a successful factory reset. PM5/BWM Bluetooth has not passed physical acceptance. [Status and limitations](Status-and-limitations.md) records tested behavior.
