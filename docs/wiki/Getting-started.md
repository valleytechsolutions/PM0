# Getting started

PM0's first target is stock Cardputer Zero OS on AArch64 Linux. The recorded hardware environment is Debian 13 ARM64. Gh0st OS and other handhelds have not passed this acceptance process.

## Prepare before going offline

1. Obtain a PM0 package from a trusted build and its adjacent `.sha256` file. It must contain a verified RRG client bundle if the Cardputer has no client installed already.
2. Obtain any newer client bundles you intend to import, with matching sidecars. Downloading upstream source alone does not produce a ready ARM64 PM0 bundle.
3. Install required Debian dependencies while network access is available, or arrange an offline Debian package source. A `.deb` does not contain every operating-system dependency.
4. Keep a previous known-working package and bundle available. Preparing a recovery method is separate from keeping an old file.

Public PM0 source is available, but a public bundled release and AppStore submission remain gated by hardware acceptance and redistribution review. A GitHub source archive is not an installable Cardputer package. The example below uses the last recorded private package, 0.1.25. The current 0.1.26 source changes do not update an already installed application; use the actual version and checksum of a separately reviewed package.

## Install on the Cardputer

Run the following in the **Cardputer's Linux shell**, in the directory containing the package and sidecar. Replace the version if your reviewed package differs.

```sh
sha256sum -c pm0_0.1.25_arm64.deb.sha256
sudo apt install --simulate --no-remove ./pm0_0.1.25_arm64.deb
```

Read the simulation. If it resolves dependencies and makes the intended changes, install and reload USB rules:

```sh
sudo apt install --no-remove ./pm0_0.1.25_arm64.deb
sudo udevadm control --reload-rules
dpkg-query -W pm0
pm0-update --status
```

An “unsupported file” or “no such file” error usually means the file is not in the current directory or was not transferred. Check with `ls -lh` before retrying. A Windows PowerShell transfer command belongs in Windows PowerShell, not in the Cardputer shell.

## First launch without a device

![Offline Home menu showing the main entry points](../../screenshots/home.png)

1. Open **PM-Zero** from APPLaunch. It starts offline and does not select a USB candidate automatically.
2. Open **All commands**. Search and help should work from the local catalog.
3. Open **Console** and enter `help`. Scroll with Fn+Up/Down. This is a Proxmark prompt, distinct from the Linux shell.
4. Open **Themes** to choose one of the five themes. Green-on-black is the default.
5. Open **System check** to inspect local app/client state. It does not connect to a Proxmark.

Commands such as `hw version` belong in PM0's **Console**. Typing them at a Linux prompt produces errors such as `hw: command not found`. Linux commands such as `ls`, `dpkg-query`, and `pm0-update` belong in the Linux shell.

The [visual tour](Visual-tour.md) shows each main screen with its route and controls. For routine checks and backups after installation, use [Maintenance and support](Maintenance-and-support.md).

## Connect USB

Set the Cardputer's USB switch to **Host**. For acceptance testing, keep Cardputer power on USB-C2 and attach the Proxmark through the host port. Replug the Proxmark after installing the USB rule. In **Connections**, select the intended USB candidate; **I** shows identity/access information. Close other applications holding the same serial port.

Read [Connections](Connections.md) before using wireless modules and [Firmware and recovery](Firmware-and-recovery.md) before changing firmware.
