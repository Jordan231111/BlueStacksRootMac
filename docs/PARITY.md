# Windows-to-macOS Parity

The macOS port preserves outcomes and transaction boundaries rather than transplanting Windows-only disk formats and executables.

| `blueStackRoot.cmd` behavior | macOS implementation |
|---|---|
| Registry/custom `DataDir` and install discovery | App-bundle metadata, running processes, Spotlight, config/Engine validation, plus exact `--app` and `--data-dir` overrides |
| Android-version menu and most-recent instance resolution | Enumerates every initialized `data.qcow2` instance; accepts dynamic internal/display names and uses last activity only when no explicit instance is given |
| BlueStacks-owned ADB with stale-transport healing | Bundled `hd-adb`, isolated random ADB server port, dynamic guest-port evidence, reconnects, and three stable shell probes |
| One embedded Magisk APK | APK embedded in the native one-file build, with adjacent/explicit override support and extraction validation |
| `Root.vhd` system hook plus `HD-Player.exe` integrity patch | BlueStacks Air’s structurally validated shared initramfs is patched with a managed early-boot hook; no Mac player-binary patch is required |
| Prep | Stop only BlueStacks bundle processes, preserve an immutable content-addressed factory image, construct and hash-check the new initramfs, then atomically install it |
| Data | Ordinary ADB shell installs the manager and writes a per-instance request; PID 1 atomically populates Magisk data and creates the private gate |
| Clean | Removes request state and proves there is no bootstrap `su` or script trace |
| Finalize | Forces BlueStacks’ per-instance/global built-in root settings off while retaining ADB access |
| Verify | Cold boot; prove UID 0 through Magisk, daemon/app/databin version alignment, manager presence, gate/policy presence, no competing `su`, no bootstrap trace, and built-in root off |
| Per-instance undo | Early privileged cleanup removes that data disk’s gate, Magisk data/database/modules/scripts, then emits a consumed attestation; manager uninstall is verified |
| Full host scrub | Attests cleanup of all initialized instances before restoring the byte-exact factory backup (or safely removing only the managed hook) |
| Antivirus exclusions and false-positive remediation | Deliberately omitted at the user’s request; no Defender/SmartScreen equivalent is manipulated |

## Version adaptability

There are no BlueStacks version numbers, fixed install paths, fixed instance names, or fixed ADB ports in the compatibility logic. “Version-adaptive” means the tool follows metadata and structural invariants and fails closed when those invariants change. It cannot honestly guarantee an unseen future format; it guarantees that an unknown format is rejected before a host write instead of being guessed at.

The current payload is ARM64, so an initialized guest reporting any other primary ABI is rejected before the initramfs is patched.
