# Command line and development

For the Mac app, start with the [quick guide](../README.md#use-the-app). For installation problems or help removing root, see [troubleshooting and recovery](HELP.md).

## Command line

The SwiftUI app and command-line tool share one engine. The source launcher `./blueStackRoot.command` needs Python 3.9 or later. The standalone `dist/blueStackRoot.command` includes Python. Build it locally with `make build`, then double-click it for the text menu or run it from Terminal.

Start with the read-only checks. Run `doctor` before a live operation. It checks the installation and tests the image transformation in memory. A live root check requires restarting Android.

```sh
./dist/blueStackRoot.command doctor
./dist/blueStackRoot.command list
./dist/blueStackRoot.command --product desktop status
```

Use the internal ID or exact, unique display name from `list`. These examples show separate operations. Choose only the one you intend to run. [Review what each removal option does](HELP.md#removing-root) before using it.

| Action | Example |
| --- | --- |
| Root one Desktop instance | `./dist/blueStackRoot.command --product desktop root --instance "My Desktop"` |
| Restart and verify root | `./dist/blueStackRoot.command --product desktop verify --instance "My Desktop"` |
| Unroot one Air instance | `./dist/blueStackRoot.command --product air unroot --instance "My Air"` |
| Unroot and restore the entire Air installation | `./dist/blueStackRoot.command --product air full-scrub` |

### Options and automation

- Global options precede the command. Use `--app` and `--data-dir` or the environment variables `BSR_APP` and `BSR_DATA_DIR` to select specific locations. Desktop derives its runtime and per-user disk directory from its launcher. A conflicting machine data path stops the operation.
- The CLI accepts `root --apk FILE` or one adjacent `Magisk*.apk` as an override. The Mac app always uses its bundled APK.
- The CLI normally requests administrator approval with `sudo` for image changes. Use `--native` for the macOS dialog. Cancelling that dialog stops approval.
- `--events doctor` returns a versioned JSON inventory. The app supplies the product, app path, internal ID and inventory snapshot when it starts an operation. Event-mode changes require `--yes` and `--snapshot`. Ambiguous targets are rejected even with `--yes`.
- The engine checks the target after acquiring the operation lock. It writes one JSON object per line for progress, logs, results and errors.

## Image changes

The engine checks for BlueStacks' own root helper at `/system/xbin/bstk/su`. If present, it verifies the file against a private copy of the selected installation's system image, removes that file from the copy and checks the filesystem. The installation shares this image across all its instances.

The editor accepts standalone QCOW2 v3 disks with a single aligned Linux partition, the expected ext4 layout and exclusively allocated, uncompressed clusters. It rejects ambiguous layouts, unrelated binaries, linked targets, backing chains and snapshots. For staging, allow about three times the system image's physical size plus 512 MiB.

Both the app and the engine run as the current user. Administrator approval covers only the checked image replacement. After a cold boot, verification checks the selected `su`, both vendor paths, common Android binary directories, boot tools, the installed manager, the daemon and Magisk data. An unexpected provider fails verification. The running-process check is a sample taken during verification.

## Recovery files

The recovery directory is `~/Library/Application Support/BlueStacksRootMac/`. Air uses that location directly. Desktop keeps records under `installations/<installation ID>/` within it. Each product has its own operation lock, transaction records, working files and backups.

Repeated runs preserve the first matching factory image. With older Air installations, the engine can remove its managed hook structurally when there is no backup. It cannot guarantee a byte-for-byte factory image in that case.

Desktop needs matching original backups for a full restore. If the recovery record explicitly says the backups were discarded, the app can still verify, unroot or reuse unchanged images to root another instance. A missing or damaged backup without that recorded state stops the operation.

## Building on macOS

Use an Apple silicon Mac with Xcode, a native Python interpreter and PyInstaller 6. In your development environment, run the following from the repository root.

```sh
python3 -m pip install -e '.[build]'
make check
make build
(cd dist && shasum -a 256 -c SHA256SUMS)
```

- `make check` compiles the Python modules and runs the unit tests and Swift protocol checks.
- `make build` creates the ad hoc signed app, ZIP, standalone CLI and `SHA256SUMS` under `dist/`. It verifies the app signature before and after extracting the ZIP and runs the packaged engine with a system-only search path.
- `make cli` builds only the standalone command.

Build before running system-image maintenance from source. The build downloads a checksum-pinned [e2fsprogs](https://e2fsprogs.sourceforge.net/) archive, compiles standalone `debugfs` and `e2fsck` tools, and bundles them with the matching source archive, build script and notices.

### Optional signing and notarization

Set `BSR_SIGN_IDENTITY` to sign with Developer ID. To submit the app to Apple, also set `BSR_NOTARY_PROFILE` to a configured Keychain profile and run `make release`. That target uploads the signed archive to Apple, staples and validates the ticket, and rebuilds the ZIP. Keep credentials and machine state out of Git.

[Test results](TESTING.md) · [Implementation notes](PARITY.md) · [Original Air test](LIVE_RESULTS.md)
