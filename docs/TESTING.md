# Testing and Live Qualification

## Automated checks

Run the same entry point used for release qualification:

```sh
make check
```

The 25-test unit suite exercises lossless config edits and duplicate rejection, `newc` CPIO parsing/round trips, metadata-preserving initramfs replacement, managed hook patch/unpatch/idempotence, stale-payload removal, corrupt/traversal/unknown-layout rejection, dynamic instance/path/port discovery, package-name safety, Magisk-only `su` inventory rules, manager/databin/daemon alignment, immutable factory-baseline preservation, atomic state backups, shared-payload conflict rejection, and failed-transaction cleanup.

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

## Qualified installation

Live qualification on 2026-07-13 uses:

- macOS 26.5.1 on ARM64
- BlueStacks Air 5.21.780.7504
- Android 13 / ARM64 (`Tiramisu64` and `Tiramisu64_1`)
- Kitsune Magisk `31.0-kitsune` (`31000`)
- bundled APK SHA-256 `fac319d2de262fcfff1684e13e1a5c61c486d2a773a7a8ffcfdbfe6f763a7fd4`

The completed results and exact hashes are in [`LIVE_RESULTS.md`](LIVE_RESULTS.md).
Tests against one build are evidence for the structural compatibility gate, not a
hardcoded version promise.
