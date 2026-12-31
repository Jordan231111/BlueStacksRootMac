# Windows-to-macOS Parity

The SwiftUI app and the standalone CLI share one Python engine. The engine pairs each installation with its own player, configuration, boot image and recovery store.

| `blueStackRoot.cmd` behavior | macOS implementation |
|---|---|
| Registry/custom `DataDir` and install discovery | Bundle identity, process and Spotlight candidates, runtime and data validation, plus exact `--app` and `--data-dir` overrides |
| Android-version menu and most-recent instance resolution | Discovers initialized data disks, accepts internal and unique display names, and stops on ambiguity |
| BlueStacks-owned ADB with stale-transport healing | Bundled `hd-adb`, isolated random ADB server port, dynamic guest-port evidence, reconnects, and three stable shell probes |
| One embedded Magisk APK | APK embedded in the native one-file build, with adjacent/explicit override support and extraction validation |
| `Root.vhd` system hook plus `HD-Player.exe` integrity patch | Air and Desktop use separate validated boot images. The Desktop guest startup import is checked against its installed guest image before staging |
| Prep | Stop only the selected player, preserve the original images, check the vendor helper against the shared disk, and verify each staged replacement |
| Data | Ordinary ADB shell installs the manager and writes a per-instance request; PID 1 atomically populates Magisk data and creates the private gate |
| Clean | Removes request state and proves there is no bootstrap `su` or script trace |
| Finalize | Forces BlueStacks’ per-instance/global built-in root settings off and restores the previous ADB setting after verification |
| Verify | Cold boot; prove UID 0 through Magisk, daemon/app/databin version alignment, manager presence, gate/policy presence, no competing `su`, no bootstrap trace, and built-in root off |
| Per-instance undo | Early privileged cleanup removes that data disk’s gate, Magisk data/database/modules/scripts, then emits a consumed attestation; manager uninstall is verified |
| Full installation restore | Attests cleanup of all initialized instances before restoring matching boot and system images |
| Antivirus exclusions and false-positive remediation | Deliberately omitted at the user’s request; no Defender/SmartScreen equivalent is manipulated |

## Version adaptability

There are no BlueStacks version numbers, fixed install paths, fixed instance names, or fixed ADB ports in the compatibility logic. “Version-adaptive” means the tool follows metadata and structural invariants and fails closed when those invariants change. It cannot honestly guarantee an unseen future format; it guarantees that an unknown format is rejected before a host write instead of being guessed at.

The current payload is ARM64. Unsupported guest ABIs stop the operation before the boot image changes.

## Air and Desktop

Air ships the player, images and tools together. Desktop uses a launcher that refers to a separate runtime, a shared machine configuration and a private configuration for each user instance. Discovery reads the literal runtime path without evaluating the launcher. The machine template is never offered as an initialized Desktop. An operation requires the selected player to own the expected disk and ADB port.

The GUI invokes only its private packaged engine. Confirmation includes the installation and instance identity. Read-only discovery, status and diagnostics require no authorization. Actual image changes use the system administrator dialog with a fixed operation and separately quoted arguments. Before committing, the operation checks source, destination and backup hashes, preserves owner and mode, and verifies the resulting file. The standalone CLI can use its existing Terminal authorization flow.

## Vendor helper cleanup

The program checks both the shell view and the shared filesystem. When a vendor helper exists, the offline editor reads a restricted subset of the [QCOW2 format](https://www.qemu.org/docs/master/interop/qcow2.html) and builds a sparse copy of the guest partition. It compares the helper's checksum and attributes with the guest evidence, uses e2fsprogs to unlink that exact file, validates ext4 before and after, and writes changed data only to existing, unique clusters in a disposable copy.

Both images are prepared and checked before the first protected rename. Each rename is atomic. Recovery records permit reversing partial changes. Once the installation is clean, another instance using the same verified image needs no shared write. The program refuses unsupported layouts and reports unexpected providers for review.
