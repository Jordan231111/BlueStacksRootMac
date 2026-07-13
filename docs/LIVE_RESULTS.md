# Live Release Qualification

Release candidate `0.1.0` completed qualification on
2026-07-13 at 17:30 EDT.

## Checksums

| Item | SHA-256 |
|---|---|
| Factory `initrd_hvf.img` baseline | `2e2cb0c0b0f7c3ceba95fa242e768a0c59f9e582090981d3e0f41d998e6967d6` |
| Qualified managed `initrd_hvf.img` | `9d94ca8d41206fa3f1f75056cf7c1cab61fef7d3fb94a0add801d10424e57b37` |
| Bundled Magisk APK | `fac319d2de262fcfff1684e13e1a5c61c486d2a773a7a8ffcfdbfe6f763a7fd4` |
| Native `dist/blueStackRoot.command` | `b0aedc5a97c9588353ee395eabd783a23ff6d3879023a897d816197e2b1366cc` |

The native artifact is a 19,135,456-byte, ad-hoc-signed ARM64 Mach-O with
Python and the APK embedded.

## Passed gates

| Gate | Result |
|---|---|
| Source compile on Python 3.9 and 3.11 | PASS |
| Deterministic unit suite | PASS — 25/25 |
| Native `--version` and live `doctor` | PASS |
| Factory → root → cold verify | PASS |
| `su -c id` / Magisk version | UID 0 / `31.0-kitsune:MAGISK:R (31000)` |
| Manager/app/databin/daemon alignment | PASS — all `31.0-kitsune` / `31000` |
| Competing or bootstrap `su` traces | PASS — none |
| Built-in BlueStacks root flags | PASS — global and both instances off |
| Simultaneous rooted-primary / clean-clone isolation | PASS on ports discovered as 5555/5565 |
| Per-instance unroot privileged attestation | PASS |
| Two-instance full scrub | PASS |
| Byte-exact factory rollback | PASS — matched factory baseline |
| Repeat root preserving first factory backup | PASS |
| Alternate shared payload while rooted | PASS — rejected before host/guest mutation |
| Magisk Home visual check | PASS — Installed 31.0-kitsune (31000), no additional-setup dialog |

## Final machine state

`Tiramisu64` (display name “BlueStacks Air”) is rooted, cold-verified, and
running. `Tiramisu64_1` (“BlueStacks Air 1”) is clean and stopped. The shared
managed hook is installed, both BlueStacks built-in root flags remain `0`, and
the state store contains no pending transaction.
