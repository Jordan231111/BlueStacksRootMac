# BlueStacks Root for Mac

**[Download BlueStacks Root.app for Apple silicon](https://github.com/Jordan231111/BlueStacksRootMac/releases/latest/download/BlueStacksRoot-Mac-arm64.zip)** · [Release notes](https://github.com/Jordan231111/BlueStacksRootMac/releases/latest)

BlueStacks Root is a native SwiftUI app for Apple silicon Macs running macOS 13 or newer. It manages ARM64 Android instances in BlueStacks Air and BlueStacks Desktop. The app includes its Python engine and KitsuneMagisk Next 0.1.1. End users need no Python, pip, Homebrew, Xcode or Terminal setup.

## Upgrading from 0.2.0

If you have instances rooted with the previous Magisk build, use **More** to unroot those instances first. Unrooting removes their Magisk modules, scripts and manager settings. Back up anything you need to keep. After the last old instance is unrooted, choose **Root** for the instances you want to use with Kitsune Next.

## Use the app

1. Install BlueStacks and open each instance you want to manage at least once. Save your work and close the other instances of the same product.
2. Extract `BlueStacksRoot-Mac-arm64.zip` and open **BlueStacks Root.app**.
3. Find the instance by its product, display name and internal ID. Choose **Root** or **Verify** and review the confirmation. A single instance has its action directly on the main screen.
4. Leave the window open through the restarts. If an image replacement is necessary, approve the named installation in the macOS dialog. The app never receives or saves your password.
5. Look for the verified result. A recorded status reflects the last saved operation. **Verify** starts Android again and checks the current state. If ADB was off, BlueStacks may close again to restore that setting.

Root changes Android's security model. Back up any important guest data before proceeding. The tool's boot image backup does not include your Android apps or personal files. Changes to an installation's shared boot image can affect all users of that installation. Root activation is scoped to each guest data disk. Copies of an already rooted disk can inherit its state.

### Opening the free build

The default ZIP contains an ad-hoc signed app. It has no verified publisher identity or Apple notarization. Gatekeeper may block an Internet download. Compare the ZIP's SHA-256 with the checksum supplied by a trusted release source. If you trust the build, follow [Apple's guidance on opening apps](https://support.apple.com/en-us/102445). On supported Macs, **System Settings → Privacy & Security** may offer **Open Anyway** after a blocked attempt. Managed Macs may restrict that choice. Leave system-wide security settings enabled.

### What changes on the Mac

The app checks for BlueStacks’ separate root helper at `/system/xbin/bstk/su`. If present, it verifies that file against a private copy of the selected installation’s system image, removes just that file from the copy and checks the filesystem. This changes the shared image for **every current and future instance of that installation**, including unrooted ones. It can affect BlueStacks features that depend on its built-in root helper. An update can replace the images. Recheck after updates.

The system image editor accepts a clean, standalone QCOW2 v3 disk with a single aligned Linux partition, the expected ext4 layout, and exclusively allocated, uncompressed clusters. It refuses ambiguous data, unrelated binaries, linked targets, backing chains and snapshots. Allow free space of roughly three times the physical system image size plus 512 MiB for staging. Neither the GUI nor the engine runs as administrator. The macOS prompt authorizes only the checked image replacement.

After cold boot the app checks the shell's selected `su`, both vendor paths, the boot tools, the installed manager, daemon, Magisk data and common Android binary directories. An unexpected provider fails verification. The app does not remove arbitrary files with similar names or stop unrelated system services. The check samples running helpers at verification time.

## Undo and recovery

- **More → Diagnostics** shows the exact app, disk, version, settings, image and APK hashes, recovery folder and recent operation messages. Review these details if a check fails.
- **More → [installation and instance] → Unroot** removes that guest's Magisk manager, modules and scripts. Other instances can keep using the shared image.
- **More → Restore all [product] instances** removes Magisk from every discovered instance of that installation and restores the original boot image and any system image changed by the tool. This reinstates the factory vendor helper if the original image included it. Close all its instances first. Review the names in the confirmation. This operation also removes modules and scripts.
- If an operation stops midway, keep the recovery files. Review diagnostics and use the installation-specific restore when appropriate. A damaged backup or unexpected image stops the operation.

Air keeps its existing records under `~/Library/Application Support/BlueStacksRootMac/`. Desktop uses `installations/<installation ID>/` below that directory. The two products have separate locks, transaction records, working files and backups. The first matching factory image is preserved across repeated operations. Older Air installations without a backup can use a structural removal of this tool's managed hook. That recovery cannot guarantee byte identity. Desktop requires matching backups for full restore. If factory images have been deliberately discarded and only the verified installation record remains, the app can still verify, unroot and reuse the unchanged images to root another guest. Full restore is unavailable. A missing or damaged backup without that explicit state remains an error.

## Command line

The standalone `dist/blueStackRoot.command` includes Python. Double-click it for the text menu or run it from Terminal. The source launcher `./blueStackRoot.command` requires Python 3.9 or newer. Both front ends use the same engine.

```sh
./dist/blueStackRoot.command doctor
./dist/blueStackRoot.command list
./dist/blueStackRoot.command --product desktop status
./dist/blueStackRoot.command --product desktop root --instance "My Desktop"
./dist/blueStackRoot.command --product desktop verify --instance "My Desktop"
./dist/blueStackRoot.command --product air unroot --instance "My Air"
./dist/blueStackRoot.command --product air full-scrub
```

Use the internal ID or an exact, unique display name from `list`. The names above are examples. Ambiguous actions require a product or instance even with `--yes`. Run `doctor` before live operations. It validates installed components and the transformation in memory. It cannot establish root access without booting a guest.

Global options precede the command. `--app` and `--data-dir` (or `BSR_APP` and `BSR_DATA_DIR`) select exact locations. Desktop derives its runtime and per-user disk directory from its launcher and rejects a conflicting machine data path. The CLI can override the bundled APK with `root --apk FILE` or one adjacent `Magisk*.apk`. The app always uses its embedded APK.

The CLI normally requests administrator approval via `sudo` for image changes. `--native` selects the macOS system dialog. It never falls back to Terminal after cancellation. `--events doctor` returns a versioned JSON inventory. The GUI sends the exact product, app, internal ID and inventory snapshot back to the engine. Event-mode changes require `--yes` and `--snapshot`. The engine checks the target again after acquiring the operation lock and emits progress, log and result or error events, one JSON object per line.

## Development and packaging

Use an Apple silicon Mac with Xcode, a native build interpreter and PyInstaller 6. Install build dependencies in the development environment with `python3 -m pip install -e '.[build]'`. Build with `make build` before running system-image maintenance from source. The build downloads a checksum-pinned [e2fsprogs](https://e2fsprogs.sourceforge.net/) source archive once, compiles standalone `debugfs` and `e2fsck`, and includes both tools, the matching source archive, build script and notices inside the packaged engine. No filesystem tools need to be installed by end users.

```sh
make check
make build
(cd dist && shasum -a 256 -c SHA256SUMS)
```

`make check` runs Python compilation, unit tests and the Swift protocol checks on macOS. `make build` creates the ad-hoc signed app, its ZIP, the standalone CLI and `SHA256SUMS` in ignored `dist/`. The build validates the app signature, extracts the ZIP, checks the signature again and runs the embedded engine with a system-only search path. `make cli` builds only the command-line program.

Developer ID signing is optional. Set `BSR_SIGN_IDENTITY` for a signed build. To submit the release to Apple, also set `BSR_NOTARY_PROFILE` to a configured Keychain profile and run `make release`. This explicitly uploads the signed archive, staples and validates the ticket, and rebuilds the ZIP. Keep credentials and machine state outside the repository.

See [test results and remaining checks](docs/TESTING.md), [implementation notes](docs/PARITY.md) and [the original Air test run](docs/LIVE_RESULTS.md).
