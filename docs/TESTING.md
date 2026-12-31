# Testing and Live Qualification

## Automated checks

Run the same entry point used for release qualification:

```sh
make check
```

The Python suite exercises lossless config edits and duplicate rejection, `newc` CPIO parsing/round trips, metadata-preserving initramfs replacement, managed hook patch/unpatch/idempotence, stale-payload removal, corrupt/traversal/unknown-layout rejection, dynamic instance/path/port discovery, package-name safety, Magisk-only `su` inventory rules, manager/databin/daemon alignment, immutable factory-baseline preservation, atomic state backups, shared-payload conflict rejection, and failed-transaction cleanup.

Build and smoke-test the distributable:

```sh
make build
./dist/blueStackRoot.command --version
./dist/blueStackRoot.command doctor
```

## Live end-to-end gate

A release is complete only after all of these pass on the installed BlueStacks:

1. Record the factory initramfs SHA-256 and confirm all built-in root flags are `0`.
2. Initialize two instances and run `doctor`/`list` without explicit paths.
3. Root the primary instance from the one-file artifact; require cold-boot `VERIFY PASS`.
4. Independently boot the second instance while the shared hook is installed; prove `su -c id` is not UID 0 and the Magisk manager package is absent.
5. Unroot and require the privileged cleanup attestation, failed `su`, removed manager, and consumed request markers.
6. Root again, then run `full-scrub`; require both instances clean and the host image byte-identical to the recorded factory SHA-256.
7. Root the intended final instance once more, verify after a cold boot, and inspect the Magisk home screen for `Installed` with no additional-setup dialog.

## Original qualified installation

Live qualification on 2026-07-13 uses:

- macOS 26.5.1 on ARM64
- BlueStacks Air 5.21.780.7504
- Android 13 / ARM64 (`Tiramisu64` and `Tiramisu64_1`)
- Kitsune Magisk `31.0-kitsune` (`31000`)
- bundled APK SHA-256 `fac319d2de262fcfff1684e13e1a5c61c486d2a773a7a8ffcfdbfe6f763a7fd4`

The completed results and exact hashes are in [`LIVE_RESULTS.md`](LIVE_RESULTS.md).
Tests against one build are evidence for the structural compatibility gate, not a
hardcoded version promise.

## December 9, 2026 live root check

| Component | Tested configuration |
| --- | --- |
| Host | macOS 26.7.3 on ARM64 |
| Emulator | BlueStacks Air 5.21.795.7549 |
| Guest | `Tiramisu64`, Android 13 on ARM64 |
| Root payload | Bundled Kitsune Magisk `31.0-kitsune` (`31000`) |
| Launcher | Source `blueStackRoot.command` |

`doctor` passed on the factory initramfs. After rooting and cold booting,
`su -c id` returned `uid=0(root)`. The Magisk manager, data files, and daemon
versions matched. Verification found the target's per-instance gate, both
BlueStacks built-in root flags off, and no competing or bootstrap `su`.

The saved factory initramfs matched the pre-root SHA-256. The run used the sole
initialized instance and ended with root active. A second-instance boot and live
full scrub are pending for release qualification on this build.

## December 31, 2026 · Release 0.2.0

| Configuration | Evidence |
| --- | --- |
| Host | macOS 26.7.3 on Apple silicon, Xcode 27.3, Python 3.11, PyInstaller 6.19.0 |
| Desktop | BlueStacks Desktop 16.0.7.7001, Android 16 ARM64, one existing instance and one temporary fresh instance made with Hub |
| Air | BlueStacks Air 5.21.795.7549, Android 13 ARM64, one previously rooted instance |
| Payload | Bundled Kitsune 31.0-kitsune (31000), SHA-256 `fac319d2de262fcfff1684e13e1a5c61c486d2a773a7a8ffcfdbfe6f763a7fd4` |

### Observed results

- Final checks ran with Python 3.9.6 and 3.11.16. Both runs passed 42 tests and skipped the optional live Air fixture after uninstallation. That fixture passed before removal. Swift framing, invalid-result rejection, and confirmation tests passed.
- Both products were present together. An original discovery failure paired Air with Desktop's newer machine configuration. The new inventory paired both players and found the real per-user Desktop disks. It ignored the machine template.
- A failed Desktop boot check exposed a different guest startup import. The failed run cleaned the guest, restored its ADB setting and returned the host to the exact original image. The corrected implementation validates the actual import before staging the manager.
- Desktop root and cold verification passed. The manager, data files and daemon reported the same build. `su -c id` returned UID 0. Built-in root stayed off and there were no competing or bootstrap binaries.
- Simultaneous two-Desktop isolation passed. The selected instance remained rooted, the other had no working `su` and no manager, and the original still returned UID 0 after switching back.
- The packaged engine passed per-instance unroot, repeat root, two-instance cleanup, and byte-for-byte factory restoration. A direct file comparison matched the pre-test copy. The temporary instance was then removed.
- Air's original manager reported a stale version. The verifier rejected the mismatch. After reinstalling the bundled manager, Air passed cold verification including version alignment and the inventory checks. Its state file and all three original backup hashes remained unchanged. This run did not repeat Air's full-scrub test.
- The final ZIP was extracted and the SwiftUI app launched from a path containing spaces. The single-Desktop inventory, diagnostics, cancellation before mutation, protected image approval, live progress, verified result and recovery menu passed. The app and engine ran as the ordinary user. Desktop ended rooted with ADB restored to off and no pending transaction.
- A separate launch through Hub after restoring ADB confirmed Kitsune Mask Home showed Magisk installed at 31.0-kitsune. Android presented a notification permission dialog. No additional setup request was visible.
- The CLI and app engine matched byte for byte. The bundle passed strict recursive code-signature verification. The extracted engine ran under a system-only search path without Python or Homebrew environment variables.

| File | SHA-256 |
| --- | --- |
| Desktop factory boot image | `15970c4d53d03f33f4648f8a9a369c91461fa336e39b0eb58ae4c3ef77e2f1da` |
| Desktop verified boot image | `a999d909c075bc14bc9001f6e3d2aba14ea5e36f62084957ede9fd76afa6190b` |
| Release ZIP | `dd1cfad58c641396b2d261db53c0bcde85f83969535c91dab5a0afdbfd049ea9` |
| Standalone CLI and private engine | `d19c0276f2429ef2e3cf79d24ea2d8a21a6a96f22875b700ee6292c5a7e23c39` |

### Distribution limits

The default artifacts use ad-hoc signatures. This development Mac had Gatekeeper assessments disabled before testing. No system security setting was changed for the test. The local assessment result cannot establish how a quarantined download opens elsewhere. Separate testing on a clean Mac with default Gatekeeper, no development tools or external Python, and an Internet-downloaded ZIP is still needed. Developer ID signing, Apple notarization and biometric approval were not tested. Authorization denial and cancellation at the system prompt were simulated in unit tests.

## KitsuneMagisk Next 0.1.1 · Initial Desktop test

The supplied APK (SHA-256 `95b3ab9a3a50fd775972128ff633519553a8fba3c7b0a3cc34c026b604bb3fc7`) declares manager code 31036 and Magisk compatibility code 31100. Python 3.9 and 3.11 each passed 44 tests with the installed-Air fixture skipped. Swift checks passed.

On Desktop 16.0.7.7001 (Android 16 ARM64), the first run started the daemon but failed the bare `su -c id` check. Cleanup restored the previous image byte for byte. Using the APK's BusyBox for the private worker mount fixed startup.

The rebuilt app's engine rooted `Baklava64_u1` and passed cold verification. `su -c id` returned UID 0, the versions matched the declared app and compatibility codes, and no competing or bootstrap `su` was present. Both built-in root settings and ADB were off afterward. The installed payload matched the supplied APK and the original factory backup remained intact. This initial run covered one Desktop. The expanded checks below supersede its shorter provider inventory.

## December 31, 2026 · Release 0.3.0

Tested on macOS 26.7.3, BlueStacks Desktop 16.0.7.7001, Android 16 ARM64 and the same KitsuneMagisk Next 0.1.1 APK. Air was not installed for this run.

The earlier inventory missed the vendor helper under `/system/xbin/bstk/su`. The stock file was visible to the ordinary ADB shell even with both BlueStacks root settings off. Its alternate path under `/boot/android/android/system` resolved to the same device and inode. Three process snapshots found no active copy. These observations do not prove that the vendor executable ever granted root.

| Check | Result |
| --- | --- |
| Automated tests | Python 3.9.6 and 3.11.16 each passed 54 tests. The installed-Air fixture skipped. Swift protocol and confirmation checks passed. |
| Offline removal | The live helper hash matched the offline regular ARM64 file. A separate QEMU extraction confirmed eight changed ext4 blocks and one fewer file. QEMU and read-only filesystem checks passed. |
| Original Desktop | Both shared images were replaced with verified files. After cold boot, the shell returned UID 0, and the running daemon, manager and data version checks passed. |
| Provider inventory | Only `/system/xbin/su` and `/debug_ramdisk/su` remained. Both were links to Magisk with matching contents. Neither vendor path, the BusyBox alias nor an active vendor helper was found. |
| Fresh guest isolation | While the original stayed rooted, a new Desktop had neither a working shell `su` nor a Magisk manager. The vendor file was absent. |
| Future instances | The packaged engine rooted the fresh guest without backup images or a host write, passed cold verification and then successfully unrooted it. The disposable instance was removed. |
| Recovery | On private copies of the two real disks, the restore workflow returned the boot and system images byte for byte to their originals. The test substituted guest cleanup and used the actual replacement script with unprivileged copies. |
| Packaging | The two tools extracted from the packaged engine passed code-signature checks and successfully cleaned an isolated copy of the factory system disk. The embedded APK matched the input. |
| After backup removal | The packaged verifier cold-booted the original Desktop, confirmed Kitsune Next, restored ADB to off and left no pending transaction. Full factory restore was disabled. |

The checks cover the specified paths and a process snapshot. They do not certify all Android processes or other BlueStacks layouts. System-image cleanup was not live-tested on Air. The distribution limitations from 0.2.0 still apply.

### Release checksums

| Artifact | SHA-256 |
| --- | --- |
| Apple silicon ZIP | `bf0b459a340450680d50a5c80d0b0d2d1222f20b183cf2b9e0a3e8ac7328815b` |
| Private engine and standalone command | `273b847f4619dbaade532f77722a21b3b15b0334997cfd79e8a8d0e4e8059a8c` |
