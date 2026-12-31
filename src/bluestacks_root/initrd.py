"""Version-adaptive BlueStacks initramfs patching and semantic rollback."""

from __future__ import annotations

from dataclasses import dataclass
import gzip
import hashlib
from pathlib import Path
import re
from typing import Tuple

from .cpio import Archive
from .errors import ValidationError
from .payload import MagiskPayload


PATCH_BEGIN = "# >>> BlueStacksRootMac managed hook BEGIN >>>"
PATCH_END = "# <<< BlueStacksRootMac managed hook END <<<"
IMPORT_LINE = "import /boot/bsr/magisk.rc"

EARLY_HOOK = r'''#!/boot/bin/sh
# Per-instance bootstrap. This script runs as PID-1 root after /data is mounted.
REQ=/data/local/tmp/.bsr_root_request
UNREQ=/data/local/tmp/.bsr_unroot_request
UNDONE=/data/local/tmp/.bsr_unroot_done
FLAG=/data/adb/.bsr_root
M=/boot/bsr/payload
BB=$M/busybox
MAGISKBIN=/data/adb/magisk
PAYLOAD_FILES=$("$BB" cat "$M/.bsr_manifest")

bsr_log() {
    echo "BlueStacksRootMac: $*" > /dev/kmsg
}

bsr_payload_ok() {
    for bsr_file in $PAYLOAD_FILES; do
        [ -s "$MAGISKBIN/$bsr_file" ] || return 1
    done
    return 0
}

# Build the complete databin beside the live directory and rename it into place.
# Using BlueStacks' initramfs BusyBox avoids relying on Android userspace before
# PID 1 has started it.  A byte comparison catches silent short/zero-byte copies.
bsr_populate() {
    BSR_NEW=/data/adb/.bsr_magisk_new
    BSR_OLD=/data/adb/.bsr_magisk_old
    "$BB" rm -rf "$BSR_NEW" "$BSR_OLD"
    "$BB" mkdir -p "$BSR_NEW" || return 1
    for bsr_file in $PAYLOAD_FILES; do
        [ -s "$M/$bsr_file" ] || return 1
        "$BB" cp -f "$M/$bsr_file" "$BSR_NEW/$bsr_file" || return 1
        "$BB" cmp -s "$M/$bsr_file" "$BSR_NEW/$bsr_file" || return 1
    done
    "$BB" chown -R 0:0 "$BSR_NEW" || return 1
    # Optional APK members vary between Magisk builds. Make every manifest
    # member executable, then narrow the two data-only files.
    "$BB" chmod -R 0755 "$BSR_NEW" || return 1
    "$BB" chmod 0644 "$BSR_NEW"/config "$BSR_NEW"/stub.apk || return 1

    if [ -d "$MAGISKBIN" ]; then
        "$BB" mv "$MAGISKBIN" "$BSR_OLD" || return 1
    fi
    if ! "$BB" mv "$BSR_NEW" "$MAGISKBIN"; then
        [ ! -d "$BSR_OLD" ] || "$BB" mv "$BSR_OLD" "$MAGISKBIN"
        return 1
    fi
    "$BB" rm -rf "$BSR_OLD"
    bsr_payload_ok
}

if [ -f "$UNREQ" ]; then
    bsr_log "processing per-instance unroot request"
    "$BB" rm -f "$REQ" "$UNREQ" "$UNDONE" "$FLAG" /data/adb/.bsr_policy_set
    "$BB" rm -rf "$MAGISKBIN" /data/adb/.bsr_magisk_new \
        /data/adb/.bsr_magisk_old /data/adb/magisk.db /data/adb/modules \
        /data/adb/post-fs-data.d /data/adb/service.d
    if [ -e "$FLAG" ] || [ -e "$MAGISKBIN" ] || \
        [ -e /data/adb/magisk.db ] || [ -e /data/adb/modules ] || \
        [ -e /data/adb/post-fs-data.d ] || [ -e /data/adb/service.d ]; then
        bsr_log "per-instance unroot cleanup verification failed"
        exit 1
    fi
    echo BSR_UNROOT_OK > "$UNDONE"
    "$BB" chown 2000:2000 "$UNDONE"
    "$BB" chmod 0600 "$UNDONE"
    "$BB" sync
    exit 0
fi

# A request marker is written by the ordinary adb shell. The early boot hook is
# the only privileged bootstrap; no temporary su binary is ever installed.
if [ -f "$REQ" ]; then
    bsr_log "processing per-instance root request"
    "$BB" rm -f "$UNDONE"
    "$BB" mkdir -p /data/adb/modules \
        /data/adb/post-fs-data.d /data/adb/service.d
    if bsr_populate; then
        "$BB" chmod 0700 /data/adb
        "$BB" touch "$FLAG"
        "$BB" chmod 0600 "$FLAG"
        "$BB" rm -f "$REQ"
        "$BB" sync
        bsr_log "Magisk data populated and byte-verified"
    else
        "$BB" rm -f "$FLAG"
        bsr_log "Magisk data population failed; leaving request for retry"
    fi
fi

if [ -f "$FLAG" ]; then
    # BlueStacks populates this optional BusyBox applet afresh on every boot.
    # Never unlink a real file or a different provider's link.
    if [ -L /boot/bin/su ] && [ "$("$BB" readlink /boot/bin/su)" = /boot/bin/busybox ]; then
        "$BB" rm -f /boot/bin/su || exit 1
    fi
    # Self-heal missing data files after an interrupted update.
    if ! bsr_payload_ok; then
        bsr_log "Magisk data incomplete; repairing atomically"
        if ! bsr_populate; then
            bsr_log "Magisk data repair failed; gate remains dormant"
            exit 1
        fi
    fi
    if ! "$BB" grep -q '^import /boot/bsr/magisk.rc$' /init.bst.rc; then
        echo 'import /boot/bsr/magisk.rc' >> /init.bst.rc
    fi
    bsr_log "Magisk enabled for this instance"
fi

exit 0
'''.encode()


MAGISK_BOOT = r'''#!/boot/bin/sh
[ -f /data/adb/.bsr_root ] || exit 0
M=/boot/bsr/payload
T=/sbin
[ -d "$T" ] || T=/debug_ramdisk
legacy=
[ ! -x "$M/magisk64" ] || legacy=--auto-selinux

case "$1" in
  post-fs-data)
    "$M/magiskpolicy" --live --magisk 2>/dev/null
    if [ -n "$legacy" ]; then
        "$M/magisk64" --auto-selinux --setup-sbin "$M" "$T" 2>/dev/null
    else
        # Kitsune Next no longer has --setup-sbin. Use its RAM-only layout.
        BB=$M/busybox
        umask 022
        "$BB" mount -t tmpfs -o mode=0755 magisk "$T" || exit 1
        for f in magisk magisk32 magiskpolicy busybox stub.apk; do
            [ "$f" != magisk32 ] || [ -f "$M/$f" ] || continue
            "$BB" cp "$M/$f" "$T/$f" && "$BB" chmod 0755 "$T/$f" || exit 1
        done
        "$BB" ln -s ./magisk "$T/su" || exit 1
        "$BB" ln -s ./magisk "$T/resetprop" || exit 1
        "$BB" ln -s ./magiskpolicy "$T/supolicy" || exit 1
        "$BB" mkdir -p "$T/.magisk/device" "$T/.magisk/worker" || exit 1
        "$BB" mount -t tmpfs -o mode=0755 magisk "$T/.magisk/worker" || exit 1
        "$BB" mount --make-private "$T/.magisk/worker" || exit 1
        : > "$T/.magisk/config"
        export MAGISKTMP="$T"
        MAKEDEV=1 "$T/magisk" --preinit-device || [ "$?" = 1 ] || exit 1
    fi
    "$T/magisk" $legacy --post-fs-data 2>/dev/null
    ;;
  service)
    "$T/magisk" $legacy --service 2>/dev/null
    ;;
  boot-complete)
    mkdir -p /data/adb/magisk
    "$T/magisk" $legacy --boot-complete 2>/dev/null
    "$T/magisk" --sqlite 'REPLACE INTO policies (uid,policy,until,logging,notification) VALUES(2000,2,0,0,0)' 2>/dev/null
    if [ $? -eq 0 ]; then
        touch /data/adb/.bsr_policy_set
        chmod 0600 /data/adb/.bsr_policy_set
    fi
    ;;
  zygote-restart)
    "$T/magisk" $legacy --zygote-restart 2>/dev/null
    ;;
esac
exit 0
'''.encode()


MAGISK_RC = r'''on post-fs-data
    start logd
    exec u:r:su:s0 root root -- /boot/bsr/magisk_boot.sh post-fs-data

on nonencrypted
    exec u:r:su:s0 root root -- /boot/bsr/magisk_boot.sh service

on property:vold.decrypt=trigger_restart_framework
    exec u:r:su:s0 root root -- /boot/bsr/magisk_boot.sh service

on property:sys.boot_completed=1
    mkdir /data/adb/magisk 755
    exec u:r:su:s0 root root -- /boot/bsr/magisk_boot.sh boot-complete

on property:init.svc.zygote=restarting
    exec u:r:su:s0 root root -- /boot/bsr/magisk_boot.sh zygote-restart

on property:init.svc.zygote=stopped
    exec u:r:su:s0 root root -- /boot/bsr/magisk_boot.sh zygote-restart
'''.encode()


@dataclass(frozen=True)
class InitrdImage:
    raw: bytes
    compression: str

    @classmethod
    def decode(cls, data: bytes) -> "InitrdImage":
        if data.startswith(b"\x1f\x8b"):
            try:
                return cls(gzip.decompress(data), "gzip")
            except (OSError, EOFError) as exc:
                raise ValidationError("BlueStacks initramfs gzip stream is damaged") from exc
        if data.startswith((b"070701", b"070702")):
            return cls(data, "none")
        raise ValidationError("unsupported BlueStacks initramfs compression")

    def encode(self, raw: bytes) -> bytes:
        if self.compression == "gzip":
            return gzip.compress(raw, compresslevel=9, mtime=0)
        return raw


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _patch_stage2(stage2: bytes) -> bytes:
    try:
        text = stage2.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationError("boot/stage2.sh is not UTF-8 text") from exc

    if "Installing magisk.rc" in text and PATCH_BEGIN not in text:
        raise ValidationError(
            "initramfs contains an unmanaged legacy Magisk patch; restore its backup before continuing"
        )
    if PATCH_BEGIN in text or PATCH_END in text:
        pattern = re.compile(
            rf"\n?{re.escape(PATCH_BEGIN)}.*?{re.escape(PATCH_END)}\n?", re.DOTALL
        )
        text, count = pattern.subn("\n", text)
        if count != 1:
            raise ValidationError("managed stage2 hook markers are inconsistent")

    matches = list(re.finditer(r"(?m)^[ \t]*exec[ \t]+/init[ \t]*$", text))
    if len(matches) != 1:
        raise ValidationError(
            f"expected exactly one final 'exec /init' anchor in stage2.sh; found {len(matches)}"
        )
    anchor = matches[0]
    if text[anchor.end() :].strip():
        raise ValidationError("stage2.sh has commands after 'exec /init'; refusing an unsafe patch")
    hook = (
        PATCH_BEGIN
        + "\nif [ -x /boot/bsr/early.sh ]; then\n"
        + "    /boot/bsr/early.sh\n"
        + "fi\n"
        + PATCH_END
        + "\n"
    )
    return (text[: anchor.start()] + hook + text[anchor.start() :]).encode("utf-8")


def _unpatch_stage2(stage2: bytes) -> bytes:
    text = stage2.decode("utf-8")
    if PATCH_BEGIN not in text and PATCH_END not in text:
        return stage2
    pattern = re.compile(
        rf"\n?{re.escape(PATCH_BEGIN)}.*?{re.escape(PATCH_END)}\n?", re.DOTALL
    )
    text, count = pattern.subn("\n", text)
    if count != 1:
        raise ValidationError("managed stage2 hook markers are inconsistent")
    return text.encode("utf-8")


def inspect_initrd(data: bytes) -> Tuple[Archive, InitrdImage]:
    image = InitrdImage.decode(data)
    archive = Archive.from_bytes(image.raw)
    init = archive.require("boot/init").data
    stage2 = archive.require("boot/stage2.sh").data
    if b"/data" not in init or b"stage2.sh" not in init:
        raise ValidationError("initramfs boot/init does not expose the expected BlueStacks boot flow")
    if b"exec /init" not in stage2:
        raise ValidationError("initramfs boot/stage2.sh lacks the Android init handoff")
    return archive, image


def desktop_init_import(imports: str, guest_image: str) -> str:
    """Match exactly one Android import to the actual installed guest image."""
    candidates = []
    for line in imports.splitlines():
        match = re.fullmatch(r"\s*import\s+(/init\.([A-Za-z][A-Za-z0-9_-]*)\.rc)\s*", line)
        if match and re.fullmatch(re.escape(match[2]) + r"[0-9]*", guest_image, re.I):
            candidates.append(match[1])
    if len(candidates) != 1:
        raise ValidationError("Cannot identify one Desktop startup file for the installed guest image")
    return candidates[0]


def patch_initrd(data: bytes, payload: MagiskPayload, *, init_import: str = "/init.bst.rc") -> bytes:
    if not re.fullmatch(r"/init\.[A-Za-z][A-Za-z0-9_-]*\.rc", init_import):
        raise ValidationError("Unexpected Android init import")
    archive, image = inspect_initrd(data)
    stage2 = archive.require("boot/stage2.sh")
    archive.replace_data("boot/stage2.sh", _patch_stage2(stage2.data))
    # Rebuild the managed tree from scratch so changing APKs cannot retain an
    # obsolete binary that is absent from the new payload/manifest.
    archive.remove_tree("boot/bsr")
    archive.ensure_dir("boot/bsr", 0o755)
    archive.ensure_dir("boot/bsr/payload", 0o700)
    early = EARLY_HOOK.replace(b"/init.bst.rc", init_import.encode("ascii"))
    archive.upsert_file("boot/bsr/early.sh", early, 0o700)
    archive.upsert_file("boot/bsr/magisk_boot.sh", MAGISK_BOOT, 0o700)
    archive.upsert_file("boot/bsr/magisk.rc", MAGISK_RC, 0o600)
    for name, contents in sorted(payload.files.items()):
        mode = 0o644 if name == "stub.apk" else 0o700
        archive.upsert_file(f"boot/bsr/payload/{name}", contents, mode)
    # Next uses the initramfs directly, not its separate system-mode installer.
    config = b"" if "magisk" in payload.files else b"SYSTEMMODE=true\n"
    archive.upsert_file("boot/bsr/payload/config", config + b"RECOVERYMODE=false\n", 0o700)
    payload_names = sorted({*payload.files, "config"})
    archive.upsert_file(
        "boot/bsr/payload/.bsr_manifest",
        ("\n".join(payload_names) + "\n").encode("ascii"),
        0o600,
    )
    return image.encode(archive.to_bytes())


def unpatch_initrd(data: bytes) -> bytes:
    archive, image = inspect_initrd(data)
    stage2 = archive.require("boot/stage2.sh")
    archive.replace_data("boot/stage2.sh", _unpatch_stage2(stage2.data))
    archive.remove_tree("boot/bsr")
    return image.encode(archive.to_bytes())


def is_patched(data: bytes) -> bool:
    archive, _ = inspect_initrd(data)
    return PATCH_BEGIN.encode() in archive.require("boot/stage2.sh").data


def patch_file(source: Path, destination: Path, payload: MagiskPayload) -> Tuple[str, str]:
    original = source.read_bytes()
    patched = patch_initrd(original, payload)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(patched)
    return sha256(original), sha256(patched)
