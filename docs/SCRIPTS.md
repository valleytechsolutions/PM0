# Script catalog and execution audit

PM0 indexes the `.lua`, `.cmd`, and `.py` files shipped with each selected
upstream client. The catalog preserves each filename and extension and offers
the upstream `script run <name>` command. A catalog entry means the file was
found in that source revision. It does **not** mean that every code path ran on
Cardputer Zero.

The ARM64 bundle workflow creates one temporary Lua, Python, and CMD script,
runs each through the built client in offline mode, and checks output. The
Lua/Python probes import the built-in `pm3` bindings. This checks script engine
and binding availability for that build. Hardware, graphical, external-tool,
and per-script behavior still require separate testing.

RRG also declares two generated Lua libraries in its client build:
`lualibs/pm3_cmd.lua` from `include/pm3_cmd.h`, and
`lualibs/mfc_default_keys.lua` from `client/dictionaries/mfc_default_keys.dic`.
They are not tracked source files. PM0's bundle builder now runs the pinned
upstream AWK generators, records generator, input, and output hashes in the
manifest, and tests both `require` calls using the staged client's offline Lua
engine. An older bundle assembled without these files can list scripts but
fails to run scripts that import `commands` or the default key list; select a
new verified bundle to obtain the generated libraries.

The workflow also builds four AArch64 CPU recovery helpers. The bundle places
them under the upstream `tools` tree, where `pm3_resources.find_tool()` searches
relative to the bundled `client/pyscripts` directory. Their paths and hashes
are recorded in the bundle manifest. PM0 applies a checked, recorded change to
`mfulc_counterfeit_recovery.py` so the script looks up only the CPU or CUDA
helper selected by the user. CUDA itself remains unavailable on Cardputer Zero.
PM0 also carries the unmodified PyAmiibo 0.2 source and license, pinned by file
hash, for the upstream `amiibo_change_uid.py` import. The app never downloads
Python packages at runtime.

For the pinned master client, PM0 applies a checked bundle-only adaptation to
`theremin.py` that uses the selected client's embedded
`pm3.pm3().console_stream()` connection. A small checked client source change
forwards `hf tune --value` progress samples to that callback; upstream
otherwise writes those samples directly to stdout. The ARM64 build imports the
script and exercises its callback with a simulated device. The adaptation
closes the PyAudio stream when tuning returns and avoids closing it twice if
the signal handler already did so. Stable `v4.23346` predates the embedded
stream API, so its bundle keeps the upstream theremin script unchanged. That
script starts a separate `pm3` client process and does not reuse PM0's selected
connection. The stable bundle records `theremin_stream: false` and does not
claim this adaptation.
Actual audio output, stopping the continuous tune command, and USB/wireless
timing still need physical acceptance.

## Machine-readable dependency fields

Every script entry in `pm0-catalog.json` has `script_execution` set to
`indexed_unverified`. Python entries also carry `script_imports`, a list of
third-party module roots found by parsing the source. Each item contains:

| Field | Meaning |
| --- | --- |
| `module` | Imported Python module root, such as `bitarray` or `Cryptodome`. |
| `usage` | `startup` for a direct import on the execution path; `guarded` for an import under an `ImportError` fallback; `deferred` for an import in a function; `transitive` for an import in a bundled Python helper module. |
| `debian_package` | A known Debian Trixie package that supplies the module, when identified. This is a hint, not an installed-package check. |
| `bundled_source` | A source package copied into this PM0 bundle, when present. |

`script_audit_error` records a source parse/read failure. An empty
`script_imports` list means the static scan found no third-party Python
imports, not that the script has no runtime dependencies. The scan does not
resolve dynamic imports, external executables, network services, desktop
features, user data files, or device commands. Lua and CMD dependencies are
not inferred. The ARM64 package declares Debian dependencies for Pillow,
bitarray, Bleak, cryptography, Matplotlib, NumPy, PyAudio, PyCryptodome, and
Requests. The build imports these modules on Debian Trixie ARM64. This does not
prove that a script's device, audio, or display behavior works on the stock OS.

At upstream commit `7c53d465498beaead1ce0bf901bb8d2ae577e29e`, examples
that need further acceptance work are:

| Script | Dependency or runtime issue |
| --- | --- |
| `client/pyscripts/amiibo_change_uid.py` | Imports the bundled, source-pinned PyAmiibo 0.2 package. The user must supply their own Amiibo master keys; PM0 does not include them. |
| `client/pyscripts/intertic.py` | Imports `bitarray` at startup. |
| `client/pyscripts/ntag22x_libsuncmac.py` and `ntag22x_suncmac_recovery.py` | Use `cryptography`, including through a bundled helper. |
| `client/pyscripts/fm11rf08s_full.py` | Uses `requests` and `Cryptodome` in specific code paths. |
| `client/pyscripts/pm5_battery_test_graph.py` | Imports `matplotlib` and `PIL` at startup. A checked PM0 adaptation sends its saved PNG to the local picture viewer when launched inside PM0 and preserves the upstream desktop viewer otherwise. Plotting and display on the real device remain unverified. |
| `client/pyscripts/theremin.py` | Imports `numpy` and `pyaudio` and requires audio output. On the pinned master build, PM0's checked adaptation reuses the selected embedded client connection and streams `hf tune --value` samples. Stable `v4.23346` retains upstream's separate-client behavior. Audio, interruption, and wireless timing remain physically unverified. |
| `client/pyscripts/fm11rf08s_recovery.py` | Resolves three `staticnested_*` tools at import time. The ARM64 workflow now builds and bundles these binaries; real card behavior is unverified. |
| `client/pyscripts/mfulc_counterfeit_recovery.py` | The CPU `mfulc_des_brute` tool is built and bundled. A checked PM0 adaptation defers tool lookup until `--cuda` is known. `--cuda` still requires an unsupported NVIDIA CUDA tool. |

For public redistribution, review the separate non-commercial wording in the
headers of `client/pyscripts/findbits.py`, `xorcheck.py`, `paxton_switch.py`,
`paxton_convert.py`, `paxton_net.py`; `tools/findbits.py`, `tools/xorcheck.py`,
`tools/pm3_online_check.py`, and `tools/mfc/pm3_gen_dictionary.py` against the
intended AppStore package. Those nine files are in the source-pinned bundle.
This inventory identifies the notices; it does not determine their legal effect.
