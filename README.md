# blueStackRoot for macOS

A macOS-native adaptation of `blueStackRoot.cmd` for BlueStacks Air. It preserves the original Prep → Data → Clean → Finalize → Verify behavior, per-instance Magisk gate, per-instance undo, full host scrub, bundled Magisk payload, automatic discovery, and cold-boot verification. Windows antivirus/Defender handling is intentionally omitted.

The implementation does not whitelist BlueStacks versions. It discovers the app bundle, data directory, initialized instances, ADB/aapt tools, runtime ports, and active initramfs from bundle metadata and live/on-disk evidence. It then validates the initramfs structure before writing anything and aborts on an unknown layout.

## Requirements

- Apple-silicon Mac with an initialized BlueStacks Air instance
- ARM64 Android guest (the bundled Magisk payload is ARM64)
- Python 3.9+ for the source launcher, or the native one-file build from `make build`
- Administrator authorization when installing or restoring the shared host initramfs hook

BlueStacks’ own root setting stays off. The tool does not install a temporary `su`: an early PID 1 hook handles a shell-written request marker and enables Magisk only when that instance’s private data disk contains `/data/adb/.bsr_root`.

## Quick start

From this directory:

```sh
./blueStackRoot.command doctor
./blueStackRoot.command list
./blueStackRoot.command root --instance Tiramisu64 --yes
./blueStackRoot.command verify --instance Tiramisu64
```

Double-click `blueStackRoot.command` for the interactive menu. An internal name or exact display name is accepted by `--instance`; without it, the most recently used initialized instance is selected.

Undo only one instance:

```sh
./blueStackRoot.command unroot --instance Tiramisu64 --yes
```

Remove Magisk from every initialized instance and restore the shared host image:

```sh
./blueStackRoot.command full-scrub --yes
```

`full-scrub` restores the original content-addressed backup when it matches the current installation. Otherwise it only performs a structurally verified removal of this project’s managed hook. It never blind-patches or removes an unknown modification.

## Custom installs and payloads

Pass exact locations when automatic discovery is not appropriate:

```sh
./blueStackRoot.command \
  --app "/Applications/BlueStacks.app" \
  --data-dir "/path/to/folder/containing/bluestacks.conf" \
  doctor
```

`BSR_APP` and `BSR_DATA_DIR` provide the same overrides. `root --apk /path/to/Magisk.apk` overrides the bundled APK; one adjacent `Magisk*.apk` is also recognized. Every APK is ZIP-tested, member-checked, ARM64 ELF-checked, package-name validated with BlueStacks’ bundled `aapt`, and SHA-256 recorded before use.

## Build and recovery

```sh
make check
make build
./dist/blueStackRoot.command doctor
```

Backups and transaction state live in `~/Library/Application Support/BlueStacksRootMac/` with user-only permissions. A BlueStacks app update may replace its initramfs; rerun `doctor`, then `root`, so the new structure is validated and a new version-scoped factory baseline is captured.

See [parity details](docs/PARITY.md), the [test runbook](docs/TESTING.md), and
the [exact live release results](docs/LIVE_RESULTS.md).
