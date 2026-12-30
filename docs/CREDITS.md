# Credits and provenance

PM0 is maintained by Valleytech Custom Solutions. Its own application is licensed under [GPL-3.0-only](../LICENSE), with retained file-specific notices where applicable. [NOTICE](../NOTICE.md) is the concise attribution record; this registry explains where the code, bundled components, interface ideas, and dependencies come from.

Original contributors retain their authorship and licenses. Links to upstream author lists, source history, and file headers are authoritative; this registry does not replace them or claim to enumerate every person who contributed to a dependency.

## Direct sources and adaptations

| Project | Relationship and local evidence | Source and license record |
| --- | --- | --- |
| RfidResearchGroup / Proxmark3 | Separate pinned client, firmware, scripts, resources, tools, and corresponding source in upstream bundles. PM0 preserves exact command names and records its checked changes in the manifest. | [Project](https://github.com/RfidResearchGroup/proxmark3), [authors at the reviewed revision](https://github.com/RfidResearchGroup/proxmark3/blob/c2bde38b30870ef98ef8bba6b6763f6b113b3d86/AUTHORS.md), [license](https://github.com/RfidResearchGroup/proxmark3/blob/c2bde38b30870ef98ef8bba6b6763f6b113b3d86/LICENSE.txt), plus retained file-specific notices and history. |
| Quartermaster | `pm0/display.py` and `pm0/keys.py` adapted from its Cardputer Zero display and keyboard modules, copyright Valleytech Custom Solutions. PM0 adds its own console, key handling, and host-preview behavior. | [Project](https://github.com/valleytechsolutions/Quartermaster), [license](https://github.com/valleytechsolutions/Quartermaster/blob/main/LICENSE), and [PM0 notice](../NOTICE.md). The original import did not record an exact Quartermaster source commit; this provenance gap remains documented below. |
| PyAmiibo 0.2 | Unmodified vendored source by Toby Fleming, retained source archive, metadata, original headers, and license. Its Python package is copied into the bundle for an upstream script dependency. | [Project](https://github.com/tobywf/pyamiibo), [retained GPLv3 license](../vendor/pyamiibo-0.2/LICENSE.txt), [archive provenance](../vendor/pyamiibo-0.2/PM0-PROVENANCE.md). No master keys are included. |
| RaspyJack | Proxmark workflow organization and saved-file interface inspiration. PM0 descriptors and implementation are its own; no RaspyJack source, artwork, or transport driver is included. | [Reviewed revision](https://github.com/7h30th3r0n3/Raspyjack/tree/68e720576004e2fde5f7df9b28545346d756175f), copyright © 2025 7h30th3r0n3, [MIT license](https://github.com/7h30th3r0n3/Raspyjack/blob/68e720576004e2fde5f7df9b28545346d756175f/LICENSE), and [feature comparison](RASPYJACK.md). |
| RRG Linux USB rule | `packaging/pm0.rules` follows the upstream dialout/USB-management rule. | [Original rule](https://github.com/RfidResearchGroup/proxmark3/blob/c2bde38b30870ef98ef8bba6b6763f6b113b3d86/driver/77-pm3-usb-device-blacklist-dialout.rules) and retained RRG notices. |

The black and gold crown in `packaging/icon.svg` and its PNG exports is a distinct PM0 project mark. It is not the RRG logo and does not imply endorsement.

## Exact bundled provenance

The reviewed main RRG source is `c2bde38b30870ef98ef8bba6b6763f6b113b3d86`. Every bundle records its own actual repository, ref, full commit, build feature flags, firmware profiles, adaptations, and file SHA-256 hashes in `pm0-manifest.json`; the current channel name alone is not provenance.

Bundles declaring the legacy RDV4 probe include a separate RRG client from `v4.21611`, commit `aaacc75e9fc4eb8d0bca4d834423a57f9b90f36f`. It is used only for read-only older-device identity checks. Its corresponding source archive, original notices, manifest hash, and separate source-notice report must accompany redistribution of that binary.

The retained PyAmiibo 0.2 source archive is identified by SHA-256:

```text
63b0c26dd4a6805b3e8655797be93f195d13fe611548eb21111fec4890345542
```

Its [provenance record](../vendor/pyamiibo-0.2/PM0-PROVENANCE.md) links the exact original archive. The installed bundle retains both source and license; PM0 does not fetch a replacement from PyPI at runtime.

## PM0 changes applied to upstream bundles

These changes are recorded rather than attributed to upstream as unmodified behavior:

| PM0 source | Adaptation |
| --- | --- |
| `patches/guidummy_pm0.cpp` and `apply_graphics.py` | Local graph/picture bridge replacing the headless graphics shim for the Cardputer interface. The C++ bridge explicitly carries GPL-3.0-or-later and copyright © 2026 Valleytech Custom Solutions. |
| `patches/apply_scripts.py` | Checked script adaptations for deferred optional-tool lookup, a saved battery graph, and selected-client audio streaming when the upstream API supports it. |
| `patches/pm0_script_graphics.py` | Local saved-graph helper used by the checked script adaptation. |
| `patches/apply_tune_stream.py` | For compatible revisions, forwards tuning samples to the embedded stream callback. Stable `v4.23346` lacks the API and retains upstream behavior. |
| `patches/apply_bootloader_probe.py` | Adds the checked read-only bootloader evidence response used by the guarded RDV4 migration. |
| `pm0/updater.py` | Builds the pinned source, stages matching resources and generated Lua libraries, and records generator/input/output provenance and adaptations in the bundle. |

The original RRG code and its authors remain credited under their existing headers, author records, and licenses. Applying a patch does not transfer upstream authorship to PM0. The GPL-3.0-or-later notice on the bridge remains intact; PM0's project-level GPL-3.0-only statement does not erase that file-specific grant.

## Declared runtime and script dependencies

These are separately maintained dependencies, not code claimed as PM0's own. The Debian package builder declares the relevant packages; selected upstream scripts determine which dependencies they actually use. Versions and exact license material come from the installed Debian package and its `/usr/share/doc/<package>/copyright` record.

| Project | Use | Authoritative source / license |
| --- | --- | --- |
| Python / CPython and the Python Software Foundation | Application runtime and upstream Python scripting. | [CPython license and retained component notices](https://github.com/python/cpython/blob/main/LICENSE) |
| Pillow / PIL contributors | Display composition, images, previews, and packaging assets. | [Pillow license](https://github.com/python-pillow/Pillow/blob/main/LICENSE) |
| BlueZ contributors | Linux Bluetooth controller, discovery, pairing, and system transport services. | [BlueZ source and license files](https://github.com/bluez/bluez) |
| Bleak contributors | Upstream BLE support and optional BWM bridge. | [Bleak license](https://github.com/hbldh/bleak/blob/develop/LICENSE) |
| bitarray contributors | Upstream Python script dependency. | [bitarray license](https://github.com/ilanschnell/bitarray/blob/master/LICENSE) |
| Python Cryptographic Authority / cryptography contributors | Upstream and PyAmiibo dependency. | [cryptography license](https://github.com/pyca/cryptography/blob/main/LICENSE) |
| Matplotlib contributors | Upstream script plotting dependencies and saved graph handling. | [Matplotlib license](https://github.com/matplotlib/matplotlib/blob/main/LICENSE/LICENSE) |
| NumPy contributors | Upstream numeric/audio script dependencies. | [NumPy license](https://github.com/numpy/numpy/blob/main/LICENSE.txt) |
| PyAudio / Hubert Pham and contributors | Upstream audio script dependency. | [PyAudio source, license, and acknowledgements](https://people.csail.mit.edu/hubert/pyaudio/) |
| PortAudio contributors | Audio library used by PyAudio. | [PortAudio license and notices](https://github.com/PortAudio/portaudio/blob/master/LICENSE.txt) |
| PyCryptodome contributors | Upstream cryptographic Python script dependency. | [PyCryptodome license and retained notices](https://github.com/Legrandin/pycryptodome/blob/master/LICENSE.rst) |
| Requests / Python Software Foundation and contributors | Upstream Python scripts that use HTTP. | [Requests license](https://github.com/psf/requests/blob/main/LICENSE) |
| Lua / PUC-Rio and contributors | Upstream embedded Lua script engine and generated libraries. | [Lua license](https://www.lua.org/license.html) |

A declared dependency does not mean every dependent script has passed runtime testing. For example, the presence of Requests does not turn a network-dependent upstream operation into an Internet-free operation. The [script audit](SCRIPTS.md) separates direct, guarded, deferred, transitive, bundled, and unresolved dependencies.

## Platform and build ecosystem

PM0 targets stock Cardputer Zero OS and its APPLaunch application environment; the [CardputerZero AppBuilder project](https://github.com/CardputerZero/AppBuilder) provides the application packaging/submission ecosystem. This is a target-platform credit, not a claim that its implementation is copied into PM0.

The 0.1.26 listing review used the official [CardputerZero/packages metadata policy at e0f4ce5](https://github.com/CardputerZero/packages/blob/e0f4ce5fba511e0463da0da5618d043054c25215/.github/scripts/store_meta_policy.py) and [AppBuilder requirements at d024caa](https://github.com/CardputerZero/AppBuilder/blob/d024caa7286f993d5b48e187a8c0c5dae2975d90/docs/APP_BUILDER_JSON.md). Those validation tools were run separately; their implementation has not been copied into the PM0 application. Passing metadata validation is not store approval.

The interface's target-font previews use DejaVu Sans and DejaVu Sans Bold from the DejaVu font project. The images are produced by PM0's renderer with isolated sample state. Their [image inventory](../screenshots/README.md) records the source relationship and hashes; they are not attributed to RRG or RaspyJack as original screenshots of those applications.

Debian, the Linux kernel, GNU build tools, GCC/libstdc++, SWIG, the upstream client's linked libraries, and their contributors make the ARM64 build/runtime possible. See [Debian license information](https://www.debian.org/legal/licenses/), [GCC runtime license information](https://gcc.gnu.org/onlinedocs/libstdc++/manual/license.html), and [SWIG licensing](https://www.swig.org/legal.html). The actual binary dependencies are derived during packaging; their original package copyright files remain the authoritative installed notices.


The ARM64 build also explicitly installs these development libraries, as recorded in the bundle workflow:

| Project | Build dependency | Authoritative source / license |
| --- | --- | --- |
| Newlib contributors | Embedded C library for firmware builds. | [Newlib project and source](https://sourceware.org/newlib/) |
| GNU Readline contributors | Upstream interactive command editing and history. | [Readline project, authorship, and license](https://tiswww.cwru.edu/php/chet/readline/rltop.html) |
| bzip2 / libbzip2 contributors | Upstream compression library. | [bzip2 project and source](https://sourceware.org/bzip2/) |
| LZ4 contributors | Upstream compression library. | [LZ4 license files](https://github.com/lz4/lz4/blob/dev/LICENSE) |
| OpenSSL contributors | Upstream cryptographic library. | [OpenSSL license](https://github.com/openssl/openssl/blob/master/LICENSE.txt) |
| GD Graphics Library contributors | Upstream image library. | [libgd copyright and license notices](https://github.com/libgd/libgd/blob/master/COPYING) |

These build declarations identify source projects; the final binary/package dependency metadata determines which library versions are actually linked or installed.

The RRG source tree includes additional libraries, tools, firmware resources, and historical contributions with their own notices. Its corresponding source, `AUTHORS.md`, license files, and file headers must remain available with the bundle. This direct-source registry is not a complete transitive software bill of materials.

## Unresolved provenance and redistribution review

The original Quartermaster module import lacks an exact source revision. Its project, file relationship, copyright owner, and license are recorded; an immutable origin commit still needs to be established from original source history.

The reviewed RRG source-notice inventory identifies restrictive-use wording in these nine paths:

- `client/pyscripts/findbits.py`
- `client/pyscripts/xorcheck.py`
- `client/pyscripts/paxton_switch.py`
- `client/pyscripts/paxton_convert.py`
- `client/pyscripts/paxton_net.py`
- `tools/findbits.py`
- `tools/xorcheck.py`
- `tools/pm3_online_check.py`
- `tools/mfc/pm3_gen_dictionary.py`

The exact source-notice report records matched lines, file hashes, and source SHA. The scanner inventories wording; it does not decide license compatibility. Public bundled releases remain gated while review is unresolved. The optional legacy source archive must pass its own notice review. Original notices must not be removed merely to clear the gate.

A release-level transitive inventory still needs to reconcile the built binaries, packaged source, installed dependencies, and all retained component notices. Current project credits cover the evidenced direct adaptations, vendored package, declared dependencies, and interface inspiration; they do not claim that this remaining audit is complete.

## Maintaining this record

For any new imported or adapted component, preserve required headers and licenses, record the exact source URL/revision or archive hash, explain the local changes, and update this registry and NOTICE. For inspiration alone, describe the specific relationship without implying copied code. Keep a component's actual license and author record alongside its redistributed source.
