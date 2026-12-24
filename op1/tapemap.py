"""Read an original OP-1 backup. Clip bounds are frames, stop exclusive."""

import os
import sqlite3
import struct
import wave
from array import array
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path

import numpy as np

from .files import local, local_parent, new_directory, write_json

_RATE = 44100
_MAX_FRAMES = 0xF28000  # op1r tools/op1tape.py
_MAX_DB = 4 * 1024 * 1024
_MAX_CLIPS = 4096
# Both original backups store a big-endian count, followed by 88-byte records.
# The observed start/stop frame numbers are at byte offsets 20 and 28.
_REGION = struct.Struct(">20xI4xI56x")


def _metadata(path):
    with local(path) as file:
        data = file.read(_MAX_DB + 1)
    if not data or len(data) > _MAX_DB:
        raise ValueError("Expected a nonempty tape.db up to 4 MiB")

    if data[18:20] != b"\x01\x01" or any(
        os.path.lexists(path.with_name(path.name + suffix)) for suffix in ("-wal", "-journal")
    ):
        raise ValueError("Expected a standalone tape.db without journals")

    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(data)
            db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_LOAD_EXTENSION, False)
            db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
            db.setconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False)
            db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_VIEW, False)
            db.execute("PRAGMA query_only=ON")
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 16384)
            db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 32)
            db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
            db.set_progress_handler(lambda: 1, 500_000)
            tables = db.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND rootpage>0 "
                "AND name IN ('clips','tape') LIMIT 3"
            ).fetchall()
            if sorted(tables) != [("clips",), ("tape",)]:
                raise ValueError("Expected clips and tape tables")
            for table in ("clips", "tape"):
                if any(row[6] for row in db.execute(f"PRAGMA table_xinfo({table})")):
                    raise ValueError("Unexpected hidden or generated columns")
            clips = []
            for row in db.execute("SELECT id,ch,start,stop FROM clips"):
                if len(clips) >= _MAX_CLIPS or any(type(v) is not int for v in row):
                    raise ValueError("Invalid or excessive clip records")
                clips.append(row)
            tape = db.execute("SELECT loop,loop_in,loop_out,pos,track FROM tape LIMIT 2").fetchall()
            return clips, tape
    except sqlite3.Error as exc:
        raise ValueError("Invalid tape.db") from exc


def _track(file):
    """Validate the AIFF chunks before seeking directly to PCM, including AIFC sowt."""
    size = os.fstat(file.fileno()).st_size
    header = file.read(12)
    kind = header[8:]
    if (
        size > 32 * 1024**2
        or header[:4] != b"FORM"
        or kind not in (b"AIFF", b"AIFC")
        or int.from_bytes(header[4:8], "big") + 8 != size
    ):
        raise ValueError("Invalid or oversized AIFF track")
    frames = offset = regions = None
    for _ in range(128):
        if file.tell() == size:
            break
        chunk = file.read(8)
        length = int.from_bytes(chunk[4:], "big")
        end = file.tell() + length + (length & 1)
        if len(chunk) != 8 or end > size:
            raise ValueError("Truncated AIFF chunk")
        if chunk[:4] == b"COMM":
            count = 22 if kind == b"AIFC" else 18
            fmt = file.read(count)
            if frames is not None or length < count or len(fmt) != count:
                raise ValueError("Invalid AIFF COMM")
            channels, frames, bits, rate = struct.unpack(">HIH10s", fmt[:18])
            codec = fmt[18:] or b"NONE"
            if (
                channels != 1
                or bits != 16
                or rate != bytes.fromhex("400eac44000000000000")
                or codec not in (b"sowt", b"NONE")
                or not 0 < frames <= _MAX_FRAMES
            ):
                raise ValueError("Expected mono 16-bit 44100 Hz OP-1 PCM")
        elif chunk[:4] == b"regn":
            if regions is not None or not 4 <= length <= 4 + _REGION.size * _MAX_CLIPS:
                raise ValueError("Invalid regn size or duplicate")
            count = int.from_bytes(file.read(4), "big")
            if length != 4 + _REGION.size * count:
                raise ValueError("Invalid regn count")
            body = file.read(length - 4)
            if len(body) != length - 4:
                raise ValueError("Truncated regn")
            regions = list(_REGION.iter_unpack(body))
            if any(
                _REGION.pack(*r) != body[i * _REGION.size : (i + 1) * _REGION.size]
                for i, r in enumerate(regions)
            ):
                raise ValueError("Unknown regn fields. Refusing to guess clip positions.")
        elif chunk[:4] == b"SSND":
            sound = file.read(8)
            if offset is not None or length < 8 or len(sound) != 8:
                raise ValueError("Invalid AIFF SSND")
            skip = int.from_bytes(sound[:4], "big")
            offset = file.tell() + skip
            pcm_size = length - 8 - skip
        file.seek(end)
    if file.tell() != size or frames is None or offset is None or pcm_size != 2 * frames:
        raise ValueError("Incomplete AIFF track")
    return frames, (file, offset, codec == b"sowt"), regions


def _span(start, stop):
    return {
        "start_frame": start,
        "stop_frame": stop,
        "frames": stop - start,
        "start_seconds": start / _RATE,
        "stop_seconds": stop / _RATE,
        "seconds": (stop - start) / _RATE,
    }


def _gaps(clips, frames):
    cursor = 0
    for c in sorted(clips, key=lambda c: c["start_frame"]):
        if cursor < c["start_frame"]:
            yield _span(cursor, c["start_frame"])
        cursor = max(cursor, c["stop_frame"])
    if cursor < frames:
        yield _span(cursor, frames)


def _markers(rows, frames):
    if not rows:
        return {}
    if len(rows) != 1 or any(type(v) is not int for v in rows[0]):
        raise ValueError("Invalid tape metadata")
    loop, start, stop, pos, track = rows[0]
    if track not in range(4):
        raise ValueError("Invalid tape track")
    warnings = []
    markers = {
        "pos_raw": pos,
        "pos_unit": "unknown",
        "loop_raw": loop,
        "loop_in_raw": start,
        "loop_out_raw": stop,
        "loop_unit": "assumed frames",
        "track_raw": track,
        "warnings": warnings,
    }
    if not 0 <= pos <= frames:
        warnings.append("pos_raw falls outside the track frame range. Its unit is unknown.")
    if loop in (0, 1):
        markers["loop"] = bool(loop)
    else:
        warnings.append("Unexpected loop flag. Loop enablement is unknown.")
    if 0 <= start <= stop <= frames:
        markers.update(
            loop_in_frame=start,
            loop_out_frame=stop,
            loop_in_seconds=start / _RATE,
            loop_out_seconds=stop / _RATE,
        )
    else:
        warnings.append("Loop markers are reversed or outside the assumed frame range.")
    return markers


@contextmanager
def _snapshot(source):
    with ExitStack() as stack:
        with local_parent(source / "tape.db"):
            if source.is_symlink() or (source / "tape").is_symlink():
                raise ValueError("Expected real backup and tape directories")
        db = source / "tape.db"
        has_db = os.path.lexists(db)
        rows, tape = _metadata(db) if has_db else ([], [])
        embedded = []
        has_embedded = False
        unmarked_silent = []
        incomplete = []
        audio = {}
        frames = None
        for track in range(1, 5):
            file = stack.enter_context(local(source / "tape" / f"track_{track}.aif"))
            count, audio[track], regions = _track(file)
            has_embedded |= regions is not None
            embedded.extend((track - 1, a, b) for a, b in regions or [])
            if frames is not None and count != frames:
                raise ValueError("Unequal track lengths")
            frames = count

        if len(embedded) > _MAX_CLIPS:
            raise ValueError("Too many embedded regions")
        if not has_db:
            if not embedded:
                raise ValueError("No tape.db or recognized embedded clip markers")
            rows = [(i, *row) for i, row in enumerate(sorted(embedded, key=lambda r: (r[1], r[0])))]
        elif has_embedded and sorted(embedded) != sorted(r[1:] for r in rows):
            raise ValueError(
                "tape.db and embedded regions disagree. Inspect the backup before editing."
            )
        clips = []
        ids = set()
        ends = [0] * 4
        for cid, ch, start, stop in sorted(rows, key=lambda r: (r[1], r[2])):
            if (
                cid < 0
                or cid in ids
                or ch not in range(4)
                or not ends[ch] <= start < stop <= frames
            ):
                raise ValueError("Invalid, duplicate or overlapping clip")
            ids.add(cid)
            ends[ch] = stop
            clips.append(dict(id=cid, track=ch + 1, **_span(start, stop)))
        tracks = []
        # A silent region outside every marker is a candidate for staging on
        # the backup only. Inspect its PCM too, including partial 64-sample tails.
        occupied = np.zeros(frames, dtype=bool)
        for track, (file, offset, _) in audio.items():
            mine = [c for c in clips if c["track"] == track]
            file.seek(offset)
            data = file.read(frames * 2)
            if len(data) != frames * 2:
                raise ValueError("Incomplete tape track")
            nonzero = np.frombuffer(data, dtype=np.int16) != 0
            for c in mine:
                start, stop = c["start_frame"], c["stop_frame"]
                nonzero[start:stop] = False
                occupied[start:stop] = True
            count = int(nonzero.sum())
            occupied |= nonzero
            if not mine:
                if not count:
                    unmarked_silent.append(track)
                elif not has_db:
                    incomplete.append(track)
            tracks.append(
                {
                    "track": track,
                    "nonzero_samples_outside_regions": count,
                    "clip_ids": [c["id"] for c in mine],
                    "unoccupied": list(_gaps(mine, frames)),
                }
            )
        # Longest silent span, bounded in memory even for pathological
        # alternating audio. Consider only complete one-second blocks.
        whole = frames // _RATE
        free = ~occupied[: whole * _RATE].reshape(whole, _RATE).any(axis=1)
        transitions = np.flatnonzero(np.diff(np.r_[False, free, False])).reshape(-1, 2)
        quiet = (
            [_span(int(a) * _RATE, int(b) * _RATE) for a, b in transitions]
            if not incomplete
            else []
        )
        yield (
            {
                "unmarked_audio_without_database": incomplete,
                "coverage_warning": "Some tracks have audio but no clip index. Only marked clips can be extracted. Cannot use as a staging base."
                if incomplete
                else None,
                "zero_pcm_whole_seconds": quiet,
                "snapshot_only": True,
                "clip_source": "tape.db" if has_db else "AIFF regn",
                "checked_both": has_db and has_embedded,
                "unmarked_silent_tracks": unmarked_silent,
                "clip_ids": "saved" if has_db else "local, generated by time then track",
                "unoccupied_basis": "No saved clip records. Does not establish silence or live tape state.",
                "stop_exclusive": True,
                "source": str(source),
                "rate": _RATE,
                "track_frames": frames,
                "track_seconds": frames / _RATE,
                "tape": _markers(tape, frames),
                "clips": clips,
                "tracks": tracks,
                "unoccupied_all_tracks": [] if incomplete else list(_gaps(clips, frames)),
            },
            audio,
        )


def describe(source: Path) -> dict:
    """Gaps indicate absent clip records only. They say nothing about live tape or silence."""
    with _snapshot(source) as (report, _):
        return report


def _write_clip(path, audio, clip):
    file, offset, little = audio
    file.seek(offset + 2 * clip["start_frame"])
    remaining = clip["frames"] * 2
    with local(path, writing=True) as dest, wave.open(dest, "wb") as wav:
        wav.setparams((1, 2, _RATE, clip["frames"], "NONE", "not compressed"))
        while remaining:
            block = file.read(min(remaining, 65536))
            if not block or len(block) % 2:
                raise ValueError("Incomplete track samples")
            remaining -= len(block)
            if not little:
                samples = array("h", block)
                samples.byteswap()
                block = samples.tobytes()
            wav.writeframesraw(block)


def extract(source: Path, output: Path, *, clip: int | None = None) -> dict:
    """Export selected PCM and the complete snapshot map. Only exported clips have a file."""
    with _snapshot(source) as (report, audio):
        selected = [c for c in report["clips"] if clip is None or c["id"] == clip]
        if clip is not None and (type(clip) is not int or not selected):
            raise ValueError("Unknown clip id")
        with local_parent(output):
            parent = output.absolute().parent.resolve(strict=True)
            if any(source.samefile(p) for p in (parent, *parent.parents)):
                raise ValueError("Export outside the backup")
        output = parent / output.name
        new_directory(output)
        for c in selected:
            c["file"] = f"clip_{c['id']:03d}_track{c['track']}.wav"
            _write_clip(output / c["file"], audio[c["track"]], c)
        report["manifest"] = str(output / "manifest.json")
        write_json(output / "manifest.json", report)
        return report
