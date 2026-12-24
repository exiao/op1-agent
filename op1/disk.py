"""Read-only backup of an original OP-1 in disk mode."""

import hashlib
import os
import plistlib
import re
import stat
import subprocess
from pathlib import Path

from .device import usb_tree
from .files import local, new_directory, write_json


def tape_files(folder):
    if not folder.is_dir() or folder.is_symlink():
        return {}
    files = {}
    for path in folder.iterdir():
        match = re.fullmatch(r"track[_ ]?([1-4])\.aiff?", path.name, re.IGNORECASE)
        if match and path.is_file() and not path.is_symlink():
            track = match[1]
            if track in files:
                raise ValueError("Multiple files for the same tape track")
            files[track] = path
    return files


def _tape(root):
    folders = [p for p in root.iterdir() if p.name.lower() == "tape"]
    return tape_files(folders[0]) if len(folders) == 1 else {}


def _media_ids(tree):
    # The stock OP-1 can label its disk NO NAME. Don't select a generic
    # volume by label alone. Require the BSD device under the matching USB node.
    def walk(node):
        if re.fullmatch(r"disk[0-9]+(?:s[0-9]+)?", node.get("BSD Name", "")):
            yield node["BSD Name"]
        for child in node.get("IORegistryEntryChildren", []):
            yield from walk(child)

    return {
        identifier
        for item in tree
        if item.get("idVendor") == 0x2367
        and item.get("idProduct") == 2
        and item.get("USB Product Name", "").lower() in ("op-1", "op-1 disk")
        for identifier in walk(item)
    }


def mounted():
    tree = usb_tree()
    matches = []
    for disk in sorted(_media_ids(tree)):
        result = subprocess.run(
            ["/usr/sbin/diskutil", "info", "-plist", f"/dev/{disk}"],
            capture_output=True,
            timeout=15,
            check=False,
        )
        if result.returncode:
            continue
        info = plistlib.loads(result.stdout)
        if (
            info.get("DeviceIdentifier") != disk
            or info.get("BusProtocol") != "USB"
            or info.get("Internal", True)
            or not info.get("MountPoint")
        ):
            continue
        volume = Path(info["MountPoint"])
        if (
            volume.parent == Path("/Volumes")
            and not volume.is_symlink()
            and volume.is_mount()
            and len(_tape(volume)) == 4
        ):
            matches.append(volume)
    return matches


def backup(destination: Path, source=None):
    if source is None:
        choices = mounted()
        if len(choices) != 1:
            raise ValueError(
                "No unique OP-1 disk. Select Shift + Album (COM) → T3 DISK, then retry."
            )
        source = choices[0]
    source = Path(source).resolve(strict=True)
    if not source.is_dir() or len(_tape(source)) != 4:
        raise ValueError("Expected a disk root with tape/track_1.aif through track_4.aif")
    if destination.resolve().is_relative_to(source):
        raise ValueError("Destination must be outside the source")
    files = []
    total = 0

    def fail(error):
        raise error

    for base, dirs, names in os.walk(source, onerror=fail):
        dirs[:] = [n for n in dirs if not n.startswith(".")]
        for name in dirs + names:
            path = Path(base) / name
            if name.startswith("."):
                continue
            info = path.lstat()
            if info.st_dev != source.stat().st_dev or stat.S_ISLNK(info.st_mode):
                raise ValueError(f"Unexpected link or mount in backup: {name}")
            if stat.S_ISDIR(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"Unexpected special file: {name}")
            total += info.st_size
            files.append(path)
            if total > 2**31 or len(files) > 8192:
                raise ValueError("Data exceeds original OP-1 backup limits")
    new_directory(destination)
    records = []
    # The manifest is created last. A partial backup never reports success.
    for path in sorted(files):
        relative = path.relative_to(source)
        copy = destination / relative
        copy.parent.mkdir(exist_ok=True, parents=True)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as src, local(copy, writing=True) as dst:
            digest = hashlib.sha256()
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("Backup source changed")
            while block := src.read(1024**2):
                digest.update(block)
                dst.write(block)
            after = os.fstat(fd)
        with local(copy) as check:
            if (
                before.st_size != copy.stat().st_size
                or before.st_mtime_ns != after.st_mtime_ns
                or hashlib.file_digest(check, "sha256").digest() != digest.digest()
            ):
                raise OSError(f"Backup verification failed on {relative}")
        records.append(
            {"file": str(relative), "bytes": before.st_size, "sha256": digest.hexdigest()}
        )
    write_json(destination / ".op1-backup.json", records)
    tracks = {i: str(p) for i, p in _tape(destination).items()}
    return {
        "backup": str(destination),
        "verified_files": len(records),
        "bytes": total,
        "tracks": tracks,
        "manifest": str(destination / ".op1-backup.json"),
        "next": "Eject the mounted OP-1 in Finder before leaving disk mode.",
    }
