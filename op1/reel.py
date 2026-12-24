"""Stage an original OP-1 four-track set on the Mac only. Never restore or copy to disk mode."""

import itertools
import struct
from contextlib import ExitStack, suppress
from pathlib import Path

import numpy as np
import soundfile as sf

from . import patch, tapemap
from .files import local, new_directory, write_json
from .score import fields, number

RATE = 44100


def _group(row, length):
    fields(row, "name files channel", "gain")
    channel = row["channel"]
    if channel not in ("left", "right", "mono"):
        raise ValueError("Choose left, right or mono")
    if not isinstance(row["name"], str) or not 1 <= len(row["name"]) <= 80:
        raise ValueError("Name each tape track")
    if not isinstance(row["files"], list) or not 1 <= len(row["files"]) <= 16:
        raise ValueError("Use 1 to 16 files in a group")
    gain = number(row.get("gain", 1), 0, 4, "track gain")
    bus = None
    for name in row["files"]:
        if not isinstance(name, str) or not name:
            raise ValueError("Expected a filename")
        with local(Path(name)) as f, sf.SoundFile(f) as sound:
            if (
                sound.samplerate != RATE
                or sound.channels not in (1, 2)
                or not 1 <= len(sound) <= 360 * RATE
            ):
                raise ValueError(
                    "Expected nonempty audio up to 360 seconds of mono/stereo at 44100 Hz"
                )
            if length is None:
                length = len(sound)
            if len(sound) != length:
                raise ValueError("All sources must share a start point and length")
            if bus is None:
                bus = np.zeros(length)
            i = 0
            for block in sound.blocks(blocksize=65536, always_2d=True):
                if not np.isfinite(block).all():
                    raise ValueError("Non-finite sound")
                if channel == "mono":
                    x = block.mean(axis=1)
                elif sound.channels == 2:
                    x = block[:, int(channel == "right")]
                else:
                    raise ValueError("Use mono for a mono source")
                bus[i : i + len(x)] += x * gain
                i += len(x)
            if i != length:
                raise ValueError("Incomplete input")
    if bus.min() < -1 or bus.max() > 32767 / 32768:
        raise ValueError("Tape bus may clip. Reduce track gain.")
    return np.rint(bus * 32768).astype("<i2")


def _write(file, samples, regions):
    n = tapemap._MAX_FRAMES
    comm = struct.pack(">HIH", 1, n, 16) + patch._RATE80 + patch._SOWT
    marker = struct.pack(">I", len(regions)) + b"".join(tapemap._REGION.pack(*r) for r in regions)
    data = b"AIFC" + patch._chunk(b"FVER", patch._FVER) + patch._chunk(b"COMM", comm)
    tail = patch._chunk(b"regn", marker)
    file.write(b"FORM" + struct.pack(">I", len(data) + 16 + 2 * n + len(tail)) + data)
    file.write(b"SSND" + struct.pack(">III", 8 + 2 * n, 0, 0))
    file.write(samples.tobytes())
    file.seek((n - len(samples)) * 2, 1)
    file.write(tail)
    file.flush()
    file.seek(0)
    frames, (_, offset, little), stored = tapemap._track(file)
    if stored != regions or frames != n or not little:
        raise ValueError("Staged track metadata mismatch")
    file.seek(offset)
    if file.read(2 * len(samples)) != samples.tobytes():
        raise ValueError("Staged samples mismatch")


def build(spec: dict, output: Path, *, base: Path | None = None, at: float | None = None):
    if (base is None) != (at is None):
        raise ValueError("Specify both base and at (seconds) to stage in a backup")
    if base is None:
        return _build(spec, output, 0, None, None)
    if output.resolve().is_relative_to(base.resolve()):
        raise ValueError("Stage outside the backup")
    start = round(number(at, 0, 360, "insertion time") * RATE)
    with tapemap._snapshot(base) as (summary, sources):
        if summary["unmarked_audio_without_database"]:
            raise ValueError("Unmarked audio without tape.db. Cannot use this snapshot as a base.")
        if summary["track_frames"] != tapemap._MAX_FRAMES:
            raise ValueError("Need complete original OP-1 tracks")
        return _build(spec, output, start, summary, sources)


def _build(spec, output, start, summary, sources):
    fields(spec, "tracks", "cuts bpm")
    rows = spec["tracks"]
    if not isinstance(rows, list) or len(rows) != 4:
        raise ValueError("Supply four tape groups")
    scale = RATE * 60 / number(spec["bpm"], 20, 220, "bpm") if "bpm" in spec else RATE
    cuts = spec.get("cuts", [])
    if not isinstance(cuts, list) or len(cuts) > 63:
        raise ValueError("Use up to 63 interior cut positions")
    new_directory(output)
    folder = output / "tape"
    try:
        new_directory(folder)
        with ExitStack() as stack:
            tracks = []
            length = None
            for i, row in enumerate(rows, 1):
                samples = _group(row, length)
                if length is None:
                    length = len(samples)
                    boundaries = [
                        0,
                        *[round(number(t, 0, length / scale, "cut") * scale) for t in cuts],
                        length,
                    ]
                    boundaries = [start + b for b in boundaries]
                    regions = list(itertools.pairwise(boundaries))
                    if any(b <= a for a, b in regions):
                        raise ValueError("Cuts must be increasing and strictly inside the source")
                peak = float(np.max(np.abs(samples.astype(float))) / 32768)
                markers = regions
                if summary is not None:
                    stop = start + length
                    old = [
                        (c["start_frame"], c["stop_frame"])
                        for c in summary["clips"]
                        if c["track"] == i
                    ]
                    if stop > min(summary["track_frames"], RATE * 360) or any(
                        start < b and stop > a for a, b in old
                    ):
                        raise ValueError(
                            "New reel would overlap a saved clip or extend past six minutes"
                        )
                    src, offset, little = sources[i]
                    src.seek(offset)
                    prev = np.frombuffer(
                        src.read(tapemap._MAX_FRAMES * 2), dtype="<i2" if little else ">i2"
                    ).astype("<i2", copy=True)
                    if len(prev) != tapemap._MAX_FRAMES or np.any(prev[start:stop]):
                        raise ValueError("Not a verified zero-filled gap on all four backup tracks")
                    prev[start:stop] = samples
                    samples = prev
                    markers = sorted(old + regions)
                    if len(markers) > 64:
                        raise ValueError("Keep within 64 regions per staged track")
                path = folder / f"track_{i}.aif"
                dest = stack.enter_context(local(path, writing=True))
                _write(dest, samples, markers)
                tracks.append(
                    {
                        "track": i,
                        "name": row["name"],
                        "channel": row["channel"],
                        "file": str(path),
                        "added_peak": peak,
                        "total_regions": len(markers),
                    }
                )
            result = {
                "staged_only": True,
                "base_snapshot": summary["source"] if summary else None,
                "insertion_seconds": start / RATE,
                "base_clip_count": len(summary["clips"]) if summary else 0,
                "format": "AIFC sowt 16-bit mono 44100 Hz",
                "track_frames": tapemap._MAX_FRAMES,
                "music_frames": length,
                "seconds": length / RATE,
                "tracks": tracks,
                "added_regions_per_track": len(regions),
                "boundaries_frames": boundaries,
                "input": spec,
                "warning": "Local audio and clip markers only. No tape.db, clip IDs, mixer or loop state. Hardware import unverified. Copying would replace tape.",
            }
            write_json(output / "Reel.json", result)
            return result
    except BaseException:
        with suppress(OSError):
            folder.rmdir()
        with suppress(OSError):
            output.rmdir()
        raise
