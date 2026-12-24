"""Re-read a mounted OP-1, independently verify a local copy and create a restore ZIP.

This never writes to the source. Run only after op1 backup has made a new local copy.
"""

import argparse
import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from op1.disk import tape_files
from op1.files import local, read_json, write_json

MAC_DIRS = {
    ".Spotlight-V100",
    ".Trashes",
    ".fseventsd",
    ".TemporaryItems",
    ".DocumentRevisions-V100",
}
MAC_FILES = {".DS_Store", ".metadata_never_index", ".VolumeIcon.icns"}


def walk(source):
    device = source.stat().st_dev

    def fail(error):
        raise error

    for base, children, names in os.walk(source, onerror=fail):
        children[:] = sorted(set(children) - MAC_DIRS)
        for name in children + sorted(names):
            if name in MAC_FILES or name.startswith("._"):
                continue
            item = Path(base) / name
            info = item.lstat()
            if info.st_dev != device or not (
                stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)
            ):
                raise ValueError(f"Unexpected filesystem entry {name}")
            relative = item.relative_to(source).as_posix()
            if "\\" in relative or relative.startswith("/"):
                raise ValueError("Invalid restore path")
            yield item, relative, stat.S_ISDIR(info.st_mode)


def digest(file):
    return hashlib.file_digest(file, "sha256").hexdigest()


def check_audio(path):
    with local(path) as stream, sf.SoundFile(stream) as sound:
        peak = 0
        count = 0
        for block in sound.blocks(blocksize=65536, dtype="float32", always_2d=True):
            count += len(block)
            if not np.isfinite(block).all():
                raise ValueError("Nonfinite audio")
            if len(block):
                peak = max(peak, float(np.abs(block).max()))
        if count != sound.frames:
            raise ValueError("Incomplete audio stream")
        return {
            "format": sound.format,
            "subtype": sound.subtype,
            "rate": sound.samplerate,
            "channels": sound.channels,
            "frames": count,
            "peak": round(peak, 6),
        }


def verify(source, copy, archive):
    source, copy = source.resolve(strict=True), copy.resolve(strict=True)
    if (
        source == copy
        or copy.is_relative_to(source)
        or source.is_relative_to(copy)
        or archive.resolve().is_relative_to(source)
        or archive.resolve().is_relative_to(copy)
    ):
        raise ValueError("Use separate source, backup and archive paths")
    manifest = read_json(copy / ".op1-backup.json")
    expected = {r["file"]: r for r in manifest}
    if not manifest or len(expected) != len(manifest):
        raise ValueError("Empty or duplicate backup manifest")
    local_visible = {rel for _, rel, isdir in walk(copy) if not isdir and rel != ".op1-backup.json"}
    if local_visible != set(expected):
        raise ValueError("Local file list does not match the backup manifest")
    tape_dir = next(p for p in copy.iterdir() if p.name.lower() == "tape" and p.is_dir())
    tracks = tape_files(tape_dir)
    if len(tracks) != 4:
        raise ValueError("Expected four separate tracks in the local copy")
    matching, hidden, hashes = set(), [], {}
    bytes_archived = 0
    with local(archive, writing=True) as output:
        with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=1) as z:
            for path, rel, is_dir in walk(source):
                if is_dir:
                    z.mkdir(rel + "/")
                    continue
                h = hashlib.sha256()
                size = 0
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as stream, z.open(rel, "w") as entry:
                    initial = os.fstat(fd)
                    if not stat.S_ISREG(initial.st_mode):
                        raise ValueError("Unexpected source type")
                    while data := stream.read(1024**2):
                        size += len(data)
                        h.update(data)
                        entry.write(data)
                    final = os.fstat(fd)
                if size != initial.st_size or final.st_mtime_ns != initial.st_mtime_ns:
                    raise ValueError(f"Source changed while reading {rel}")
                if rel in expected:
                    with local(copy / rel) as file:
                        copied = digest(file)
                    if (
                        expected[rel]["bytes"] != size
                        or expected[rel]["sha256"] != copied
                        or copied != h.hexdigest()
                    ):
                        raise ValueError(f"Copies disagree on {rel}")
                    matching.add(rel)
                elif any(p.startswith(".") for p in Path(rel).parts):
                    hidden.append(rel)
                else:
                    raise ValueError(f"Backup is missing {rel}")
                hashes[rel] = h.hexdigest()
                bytes_archived += size
        if matching != set(expected):
            raise ValueError("Source file list changed after first copy")
        output.flush()
        os.fsync(output.fileno())
        output.seek(0)
        with ZipFile(output, "r") as z:
            if {n.filename for n in z.infolist() if not n.is_dir()} != set(hashes):
                raise ValueError("Archive directory does not match source")
            for name, checksum in hashes.items():
                with z.open(name) as file:
                    if digest(file) != checksum:
                        raise ValueError("Failed archive round trip")
    audio = {}
    issues = []
    for rel in sorted(expected):
        path = copy / rel
        if path.suffix.lower() in (".aif", ".aiff", ".wav", ".aifc"):
            try:
                audio[rel] = check_audio(path)
            except (sf.LibsndfileError, OSError, ValueError) as exc:
                issues.append({"file": rel, "error": str(exc)})
    tape = {}
    for n, path in sorted(tracks.items()):
        info = audio.get(path.relative_to(copy).as_posix())
        if (
            not info
            or info["rate"] != 44100
            or info["channels"] != 1
            or info["subtype"] != "PCM_16"
            or info["format"] != "AIFF"
            or not 359 * 44100 <= info["frames"] <= 361 * 44100
        ):
            issues.append(
                {"file": path.name, "error": "Unexpected original OP-1 tape format or length"}
            )
        tape[n] = info
    with local(archive) as data:
        zip_hash = digest(data)
    return {
        "source_reread": True,
        "source_files": len(hashes),
        "bytes": bytes_archived,
        "verified_visible_files": len(matching),
        "hidden_data_in_archive": hidden,
        "archive_sha256": zip_hash,
        "decoded_audio_files": len(audio),
        "tracks": tape,
        "tape_db_present": "tape.db" in hashes,
        "review_issues": issues,
        "transfer_hashes": hashes,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("copy", type=Path)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    report = verify(args.source, args.copy, args.archive)
    write_json(args.archive.with_suffix(".audit.json"), report)
    print(
        json.dumps(
            {
                k: v
                for k, v in report.items()
                if k not in {"transfer_hashes", "hidden_data_in_archive"}
            },
            indent=2,
        )
    )
    if report["review_issues"]:
        raise SystemExit(2)
