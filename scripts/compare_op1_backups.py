"""Compare two offline OP-1 Files directories. Exit 1 for protected changes, 2 if unverified.

Check coverage separately. A pair of incomplete inventories can still match.
Even isolated engine preview differences retain exit code 1 for review.
"""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from op1.patch import _parse
from op1.tapemap import _track

MANIFEST = ".op1-backup.json"
OG_FILES = (
    {"tape.db", "album/side_a.aif", "album/side_b.aif"}
    | {f"tape/track_{n}.aif" for n in range(1, 5)}
    | {f"{bank}/user/{n}.aif" for n in range(1, 9) for bank in ("drum", "synth")}
)


def inventory(root):
    if len(root.parts) > 1 and root.parts[1] in {"Volumes", "dev", "mnt", "media"}:
        raise ValueError("Use a local Files directory")
    if (
        any(p.is_symlink() for p in reversed(root.parents) if p != Path("/var"))
        or root.is_symlink()
    ):
        raise ValueError("Unexpected link in backup path")
    if (root / MANIFEST).is_symlink() or not (root / MANIFEST).is_file():
        raise ValueError("Expected a local backup without links")
    records = json.loads((root / MANIFEST).read_bytes())
    expected = {r["file"]: (r["bytes"], r["sha256"]) for r in records}
    if not expected or len(expected) != len(records):
        raise ValueError("Empty or duplicate manifest entries")
    actual = {}

    def scan(folder):
        for path in folder.iterdir():
            if path.name.startswith("."):
                continue
            if path.is_symlink():
                raise ValueError(f"Unexpected link: {path}")
            if path.is_dir():
                scan(path)
            elif path.is_file():
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                actual[path.relative_to(root).as_posix()] = (path.stat().st_size, digest)
            else:
                raise ValueError(f"Unexpected special file: {path}")

    scan(root)
    errors = sorted(k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k))
    return actual, {
        "files": len(actual),
        "mismatches": errors,
        "missing_from_op1r84_layout": sorted(OG_FILES - actual.keys()),
    }


def tape(root, files):
    regions = {}
    embedded = []
    for i in range(4):
        name = f"tape/track_{i + 1}.aif"
        if name in files:
            with (root / name).open("rb") as stream:
                markers = _track(stream)[2]
            regions[name] = sorted(markers or [])
            embedded.extend((i, a, b) for a, b in markers or [])
    state = {"regions": regions, "clips": sorted(embedded)}
    if "tape.db" not in files:
        return state
    if files["tape.db"][0] > 4 * 1024**2 or any(name.startswith("tape.db-") for name in files):
        raise ValueError("Expected standalone tape.db")
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize((root / "tape.db").read_bytes())
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_VIEW, False)
        rows = db.execute("SELECT id,ch,start,stop FROM clips ORDER BY id").fetchall()
        (settings,) = db.execute("SELECT loop,loop_in,loop_out,pos,track FROM tape").fetchall()
    state.update(
        clips=sorted(r[1:] for r in rows),
        clip_ids=rows,
        loop=settings[:3],
        position=settings[3],
        track=settings[4],
    )
    return state


def decoded(path):
    digest = hashlib.sha256()
    with sf.SoundFile(path) as source:
        if source.subtype != "PCM_16":
            raise ValueError(f"Expected PCM16: {path}")
        for block in source.blocks(blocksize=65536, dtype="int16"):
            digest.update(block.astype("<i2", copy=False).tobytes())
        return digest.hexdigest(), (source.samplerate, source.channels, source.frames)


def patch_info(path):
    data = path.read_bytes()
    patch = _parse(data, path)
    # _parse validates chunk lengths, a unique SSND and zero offset/block size.
    # Compare every byte outside its PCM, including padding and unknown chunks.
    pos = 12
    while pos < len(data):
        size = int.from_bytes(data[pos + 4 : pos + 8], "big")
        if data[pos : pos + 4] == b"SSND":
            return patch, (data[: pos + 16], data[pos + 8 + size :])
        pos += 8 + size + size % 2
    raise ValueError("Missing SSND")


def compare(before, after):
    before, after = (Path(os.path.abspath(p)) for p in (before, after))
    left, first = inventory(before)
    right, second = inventory(after)
    verified = not (first["mismatches"] or second["mismatches"])
    result = {"manifests": [first, second], "verified": verified}
    try:
        return {**result, **differences(before, after, left, right)}
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error) as exc:
        return {
            **result,
            "verified": False,
            "error": str(exc),
            "changed_paths": sorted(
                k for k in left.keys() | right.keys() if left.get(k) != right.get(k)
            ),
        }


def differences(before, after, left, right):
    old, new = tape(before, left), tape(after, right)
    logical = {k: [old[k], new[k]] for k in sorted(old.keys() & new.keys()) if old[k] != new[k]}
    db = {
        "present": ["tape.db" in f for f in (left, right)],
        "bytes_changed": left.get("tape.db") != right.get("tape.db"),
        "clip_counts": [len(old["clips"]), len(new["clips"])],
        "logical_changes": logical,
        "unavailable_fields": sorted(
            {"clip_ids", "loop", "position", "track"} - (old.keys() & new.keys())
        ),
        "representation_only": left.get("tape.db") != right.get("tape.db") and old == new,
    }
    protected = []
    if logical.keys() - {"position", "track"} or db["present"] == [True, False]:
        protected.append("tape metadata")
    changes = {}
    for name in sorted(left.keys() | right.keys()):
        if left.get(name) == right.get(name) or name == "tape.db":
            continue
        group = name.split("/")[0]
        info = changes[name] = {}
        if name not in left or name not in right:
            info["status"] = "added" if name in right else "removed"
        elif name.lower().endswith((".aif", ".aiff", ".aifc")) and group in {
            "album",
            "tape",
            "synth",
            "drum",
        }:
            paths = [root / name for root in (before, after)]
            (a, fmt_a), (b, fmt_b) = map(decoded, paths)
            info.update(pcm_changed=a != b, pcm_sha256=[a, b])
            if fmt_a != fmt_b:
                info["format_change"] = [fmt_a, fmt_b]
            if group in {"synth", "drum"}:
                patches, other_bytes = zip(*(patch_info(p) for p in paths), strict=True)
                info["pcm_only"] = a != b and other_bytes[0] == other_bytes[1]
                info["engine"] = [p["metadata"]["type"] for p in patches]
                info["frames"] = [p["frames"] for p in patches]
                info["preset_changed"] = (
                    len({json.dumps(p["metadata"], sort_keys=True) for p in patches}) > 1
                )
                info["sample_based"] = any(p["sample_based"] for p in patches)
            if a == b and fmt_a == fmt_b and not info.get("preset_changed"):
                info["representation_only"] = old["regions"].get(name) == new["regions"].get(name)
                continue
        else:
            info["status"] = "bytes_changed"
        if group in {"album", "tape", "synth", "drum"}:
            protected.append(name)
    return {
        "identical_files": sorted(k for k in left.keys() & right.keys() if left[k] == right[k]),
        "changed_files": changes,
        "tape_db": db,
        "protected_changes": protected,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    try:
        result = compare(args.before, args.after)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error) as exc:
        print(json.dumps({"verified": False, "error": str(exc)}))
        return 2
    print(json.dumps(result, separators=(",", ":")))
    return int(bool(result["protected_changes"])) if result["verified"] else 2


if __name__ == "__main__":
    sys.exit(main())
