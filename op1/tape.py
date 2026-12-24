"""Offline tape edits. See docs/tape.md for the JSON contract."""

from pathlib import Path

import numpy as np
import soundfile as sf

from .files import local, new_directory

_OP1_TRACK_FRAMES = 0xF28000  # op1r tools/op1tape.py
_FORMATS = {".aif": "AIFF", ".aiff": "AIFF", ".wav": "WAV"}
_FIELDS = {
    "copy": "track start end",
    "cut": "track start end",
    "paste": "track at",
    "overdub": "track at",
    "loop": "track start end count",
    "trim": "track start end",
    "reverse": "track start end",
    "fade": "track start end from to",
    "stems": "",
    "export": "track",
    "mixdown": "tracks",
}


def _fields(obj, required, optional=""):
    if (
        not isinstance(obj, dict)
        or set(required.split()) - obj.keys()
        or obj.keys() - (required + " " + optional).split()
    ):
        raise ValueError(f"Expected fields {required}, optional [{optional}]")


def _number(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"Expected a finite number from {low} to {high}")
    return value


def _read(path, rate):
    if path.suffix.lower() not in _FORMATS:
        raise ValueError("Expected .aif, .aiff or .wav input")
    with local(path) as file, sf.SoundFile(file) as source:
        if source.format not in ("AIFF", "WAV", "WAVEX") or source.channels not in (1, 2):
            raise ValueError("Expected mono or stereo AIFF/WAV")
        if rate is not None and rate != source.samplerate:
            raise ValueError("Sample rates must match")
        rate = source.samplerate
        full_tape = (
            rate == 44100
            and source.frames == _OP1_TRACK_FRAMES
            and source.channels == 1
            and source.format == "AIFF"
            and source.subtype == "PCM_16"
        )
        if not full_tape and not (1 <= rate <= 96000 and 0 < source.frames <= rate * 360):
            raise ValueError("Expected nonempty audio up to 360 seconds and 96000 Hz")
        data = source.read(dtype="float32", always_2d=True)
        if len(data) != source.frames or not np.isfinite(data).all() or np.abs(data).max() > 1:
            raise ValueError("Expected complete, normalized audio")
        return data, rate


def _track(tracks, key):
    if not isinstance(key, str) or key not in tracks:
        raise ValueError(f"Unknown track {key!r}")
    return tracks[key]


def _mix(tracks, settings):
    if not isinstance(settings, dict) or not settings:
        raise ValueError("Provide mixdown tracks")
    size = max(len(_track(tracks, key)) for key in settings)
    mix = np.zeros((size, 2), dtype=np.float32)
    for key, params in settings.items():
        _fields(params, "", "gain pan")
        gain = _number(params.get("gain", 1), 0, 4)
        pan = _number(params.get("pan", 0), -1, 1)
        weights = np.array([min(1, 1 - pan), min(1, 1 + pan)], dtype=np.float32)
        data = tracks[key]
        mix[: len(data)] += data * (weights * gain)
    return mix


def _render(tracks, operations, rate, bpm):
    scale = rate * 60 / bpm if bpm is not None else rate

    limits = {key: max(360 * rate, len(data)) for key, data in tracks.items()}

    def position(value, limit):
        return round(_number(value, 0, limit / scale) * scale)

    clip = None
    for index, op in enumerate(operations):
        if (
            not isinstance(op, dict)
            or not isinstance(kind := op.get("op"), str)
            or kind not in _FIELDS
        ):
            raise ValueError("Unknown tape operation")
        _fields(op, "op " + _FIELDS[kind])
        if (kind in ("mixdown", "export", "stems")) != (index == len(operations) - 1):
            raise ValueError("Finish with exactly one export, stems or mixdown")
        if kind == "stems":
            return tracks
        if kind == "mixdown":
            return _mix(tracks, op["tracks"])
        data = _track(tracks, op["track"])
        limit = limits[op["track"]]
        if kind == "export":
            return data
        if kind in ("paste", "overdub"):
            if clip is None or clip.shape[1] != data.shape[1]:
                raise ValueError("Copy or cut audio with matching channels first")
            start = position(op["at"], limit)
            audio = clip
        else:
            start = position(op["start"], limit)
            end = position(op["end"], limit)
            if not start < end <= len(data):
                raise ValueError("Select at least one frame within the track")
            region = data[start:end]
            if kind == "reverse":
                region[:] = region[::-1].copy()
                continue
            if kind == "fade":
                gains = np.linspace(
                    _number(op["from"], 0, 4),
                    _number(op["to"], 0, 4),
                    len(region),
                    dtype=np.float32,
                )
                region *= gains[:, None]
                continue
            if kind == "trim":
                tracks[op["track"]] = region.copy()
                continue
            if kind in ("copy", "cut"):
                clip = region.copy()
                if kind == "cut":
                    region.fill(0)
                continue
            count = op["count"]
            if type(count) is not int or not 2 <= count <= 1024:
                raise ValueError("Loop count must be an integer from 2 to 1024")
            # Round absolute boundaries so fractional frames at e.g. 76 BPM
            # don't accumulate a timing error over repeated bars.
            ends = [
                round((op["start"] + (op["end"] - op["start"]) * i) * scale)
                for i in range(count + 1)
            ]
            if ends[-1] > limit:
                raise ValueError("Loop exceeds track length limit")
            audio = np.empty((ends[-1] - start, data.shape[1]), dtype=data.dtype)
            for i in range(count):
                part = audio[ends[i] - start : ends[i + 1] - start]
                n = min(len(region), len(part))
                part[:n] = region[:n]
                part[n:] = region[-1]

        stop = start + len(audio)
        if stop > limit:
            raise ValueError("Edit exceeds track length limit")
        if stop > len(data):
            data = np.pad(data, ((0, stop - len(data)), (0, 0)))
            tracks[op["track"]] = data
        if kind == "overdub":
            data[start:stop] += audio
        else:
            data[start:stop] = audio


def edit(spec: dict, destination: Path) -> dict:
    """Render new local PCM16 files without modifying any source."""
    _fields(spec, "tracks operations", "bpm")
    bpm = _number(spec["bpm"], 20, 220) if "bpm" in spec else None
    sources, operations = spec["tracks"], spec["operations"]
    if not isinstance(sources, dict) or not 1 <= len(sources) <= 4:
        raise ValueError("Supply one to four tracks")
    if not isinstance(operations, list) or not 1 <= len(operations) <= 64:
        raise ValueError("Supply one to 64 operations")
    tracks = {}
    rate = None
    for key, name in sources.items():
        if key not in ("1", "2", "3", "4") or not isinstance(name, str):
            raise ValueError("Use track IDs 1 through 4 and file paths as strings")
        tracks[key], rate = _read(Path(name), rate)
    result = _render(tracks, operations, rate, bpm)
    if isinstance(result, dict):
        if any(not np.isfinite(a).all() for a in result.values()):
            raise ValueError("Nonfinite render")
        new_directory(destination)
        return {
            "stems": {
                k: _write(destination / f"track_{k}.aif", audio, rate)
                for k, audio in result.items()
            }
        }
    return _write(destination, result, rate)


def _write(destination, result, rate):
    fmt = _FORMATS.get(destination.suffix.lower())
    if not fmt:
        raise ValueError("Destination must be .aif, .aiff or .wav")
    peak = float(np.abs(result).max())
    if not np.isfinite(peak):
        raise ValueError("Nonfinite render")
    np.clip(result, -1, 32767 / 32768, out=result)
    with (
        local(destination, writing=True) as file,
        sf.SoundFile(file, "w", rate, result.shape[1], format=fmt, subtype="PCM_16") as output,
    ):
        output.write(result)
    return {
        "path": str(destination),
        "format": fmt,
        "subtype": "PCM_16",
        "sample_rate": rate,
        "frames": len(result),
        "channels": result.shape[1],
        "peak_before_clip": peak,
    }
