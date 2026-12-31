# Changelog

## 0.2.0 - 2026-12-31

- Manage BlueStacks Desktop (Android 16) and BlueStacks Air in one native Mac app. Python and Magisk are included.
- Choose an instance, follow progress and see the verified result after restart.
- Keep Air and Desktop backups separate. Existing Air backups are preserved, and the app restores your previous ADB setting.

## 0.1.0 - 2026-07-13

- Initial macOS adaptation of the Prep → Data → Clean → Finalize → Verify pipeline.
- Added metadata- and structure-driven BlueStacks Air discovery with exact path overrides.
- Added an ARM64 Magisk initramfs payload with a private per-instance gate and no bootstrap `su`.
- Added verified per-instance unroot, all-instance full scrub, immutable backups, and atomic host/config writes.
- Added a bundled one-file build, deterministic unit coverage, and live two-instance qualification guidance.
