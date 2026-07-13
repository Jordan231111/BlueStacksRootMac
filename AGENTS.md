# Repository Guidelines

## Project Structure

Runtime code lives in `src/bluestacks_root/`. Keep host discovery in `discovery.py`, BlueStacks process and ADB handling in `lifecycle.py` and `adb.py`, initramfs transformation in `cpio.py` and `initrd.py`, persistent recovery state in `state.py`, and the Prep → Data → Clean → Finalize → Verify workflow in `pipeline.py`. The bundled Kitsune Magisk APK is `assets/MagiskMyStableBuild.apk`. Unit tests mirror these modules under `tests/`. `blueStackRoot.command` runs the source tree; `tools/build_onefile.py` creates the distributable in ignored `dist/`.

## Build, Test, and Development Commands

- `make check` compiles every Python module and runs all unit tests.
- `make test` runs `unittest` with `src/` on `PYTHONPATH`.
- `make build` creates the native, single-file `dist/blueStackRoot.command`.
- `./blueStackRoot.command doctor` performs read-only live discovery and compatibility validation.
- `./blueStackRoot.command list` prints discovered instances and runtime ADB ports.

Run `doctor` before any live mutation. Live root, unroot, and scrub tests require an initialized BlueStacks Air instance and may request administrator authorization for the narrowly scoped initramfs replacement.

## Coding Style and Naming

Target Python 3.9 or newer. Use four-space indentation, type annotations on public boundaries, `pathlib.Path` for paths, small single-purpose functions, and descriptive snake_case names. Keep shell snippets POSIX-compatible with the guest’s early-boot shell and BusyBox. Never add BlueStacks version tables, fixed ADB ports, user-specific paths, or silent fallback writes. Compatibility checks must fail closed before changing files.

## Testing Guidelines

Add deterministic `unittest` coverage for parsers, archive edits, discovery, rollback, and failure paths. Name tests `test_<behavior>`. For live changes, verify a cold boot, `su -c id`, Magisk version alignment, absence of competing/bootstrap `su`, built-in root flags off, per-instance isolation, and byte-exact full rollback. Record the tested matrix in `docs/TESTING.md`.

## Commits and Safety

Use concise conventional subjects such as `fix(initrd): preserve factory metadata`. Keep generated artifacts and machine state out of Git. Never commit passwords, state backups, ADB logs, or screenshots. Do not modify unrelated processes or Android instances; all privileged writes must remain hash-checked, backed up, and reversible.
