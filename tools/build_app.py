#!/usr/bin/env python3
"""Build, sign and verify an Apple silicon SwiftUI app and its private Python engine."""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import sysconfig
import tempfile

from build_onefile import ROOT, DEFAULT_OUTPUT, build_native

sys.path.insert(0, str(ROOT / "src"))
from bluestacks_root import __version__

NAME = "BlueStacks Root"
BUNDLE = NAME + ".app"
DIST = ROOT / "dist"
OUTPUT = DIST / BUNDLE
ARCHIVE = DIST / "BlueStacksRoot-Mac-arm64.zip"


def call(*args: object) -> None:
    subprocess.run(list(map(str, args)), cwd=ROOT, check=True)


def package(app: Path, archive: Path) -> None:
    call("/usr/bin/ditto", "-c", "-k", "--keepParent", "--norsrc", app, archive)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--notarize", action="store_true",
                        help="submit signed archive to Apple and staple the returned ticket")
    args = parser.parse_args()
    identity = os.environ.get("BSR_SIGN_IDENTITY", "")
    profile = os.environ.get("BSR_NOTARY_PROFILE")
    if args.notarize and (not identity or not profile):
        raise SystemExit("Notarization requires BSR_SIGN_IDENTITY and BSR_NOTARY_PROFILE.")
    if sys.platform != "darwin" or os.uname().machine != "arm64":
        raise SystemExit("Run this build on an Apple silicon Mac with native Python.")
    (ROOT / "build").mkdir(exist_ok=True)
    DIST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="app-", dir=ROOT / "build") as directory:
        work = Path(directory)
        app = work / BUNDLE
        contents = app / "Contents"
        for folder in ("MacOS", "Resources", "Helpers"):
            (contents / folder).mkdir(parents=True)
        engine = contents / "Helpers" / "blueStackRoot"
        build_native(engine, identity)
        info = {
            "CFBundleName": NAME, "CFBundleDisplayName": NAME, "CFBundleExecutable": "BlueStacksRoot",
            "CFBundleIdentifier": "io.bluestacksroot.mac", "CFBundlePackageType": "APPL",
            "CFBundleIconFile": "AppIcon", "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundleShortVersionString": __version__, "CFBundleVersion": __version__,
            "NSPrincipalClass": "NSApplication", "LSMinimumSystemVersion": "13.0",
            "NSHighResolutionCapable": True, "NSSupportsAutomaticTermination": False,
        }
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        resources = contents / "Resources"
        shutil.copyfile(ROOT / "LICENSE", resources / "LICENSE.txt")
        python_license = Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
        if python_license.is_file():
            shutil.copyfile(python_license, resources / "Python-LICENSE.txt")
        iconset = work / "AppIcon.iconset"
        iconset.mkdir()
        call("xcrun", "swift", ROOT / "tools/DrawIcon.swift", iconset)
        call("/usr/bin/iconutil", "-c", "icns", iconset, "-o", resources / "AppIcon.icns")
        ui = contents / "MacOS" / "BlueStacksRoot"
        call("xcrun", "swiftc", "-O", "-parse-as-library", "-swift-version", "5",
             "-target", "arm64-apple-macos13.0", *sorted((ROOT / "macOS").glob("*.swift")), "-o", ui)
        for binary in (engine, ui):
            call("xcrun", "lipo", "-verify_arch", "arm64", binary)
        # PyInstaller signs extracted libraries during assembly. Sign outer code last.
        call("/usr/bin/codesign", "--verify", "--strict", engine)
        call("/usr/bin/codesign", "--force", "--sign", identity or "-", "--options", "runtime",
             "--timestamp" if identity else "--timestamp=none", app)
        call("/usr/bin/codesign", "--verify", "--deep", "--strict", app)
        if args.notarize:
            submission = work / "submission.zip"
            package(app, submission)
            call("xcrun", "notarytool", "submit", submission, "--keychain-profile", profile, "--wait")
            call("xcrun", "stapler", "staple", app)
            call("xcrun", "stapler", "validate", app)
            call("/usr/sbin/spctl", "--assess", "--type", "execute", app)
        archive = work / ARCHIVE.name
        package(app, archive)
        unpacked = work / "unpacked"
        call("/usr/bin/ditto", "-x", "-k", archive, unpacked)
        call("/usr/bin/codesign", "--verify", "--strict", "--deep", unpacked / BUNDLE)
        packed_engine = unpacked / BUNDLE / "Contents/Helpers" / engine.name
        version = subprocess.check_output([packed_engine, "--version"], cwd=unpacked,
                                          env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
                                          timeout=30, text=True)
        if version.strip() != __version__:
            raise SystemExit("The bundled engine and app versions disagree")
        # Do not touch the previous release until the new bundle round-trips.
        cli = work / DEFAULT_OUTPUT.name
        shutil.copy2(engine, cli)
        if OUTPUT.exists():
            OUTPUT.rename(work / "previous.app")
        app.rename(OUTPUT)
        os.replace(cli, DEFAULT_OUTPUT)
        os.replace(archive, ARCHIVE)
        sums = [f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}"
                for path in (ARCHIVE, DEFAULT_OUTPUT)]
        (DIST / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
        print(f"Built {OUTPUT} ({'Developer ID' if identity else 'local ad hoc signature'})")
        print("\n".join(sums))


if __name__ == "__main__":
    main()
