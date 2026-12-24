"""Local original OP-1 sample patches. See docs/patch.md for format evidence."""

import json
import math
import os
import struct
from pathlib import Path

import numpy as np
import soundfile as sf

from .files import local as _local

_RATE = 44100
_LIMIT = {"synth": 6 * _RATE, "drum": 12 * _RATE}
_FULL = 2**31 - 1
_RATE80 = bytes.fromhex("400eac44000000000000")
_FVER = bytes.fromhex("a2805140")
_SOWT = b"sowt\x29Signed integer (little-endian) linear PCM"
_SYNTHS = {
    "cluster",
    "digital",
    "drwave",
    "fm",
    "phase",
    "pulse",
    "dna",
    "string",
    "dsynth",
    "voltage",
    "sampler",
    "iter",  # Inspection only. Plugins can share this slot.
}


def _from_48k(samples):
    # 147 output phases, each with a windowed low-pass sinc interpolation kernel.
    offsets = np.arange(-47, 49)
    distance = offsets - np.arange(147)[:, None] / 147
    cutoff = 0.875
    weights = np.sinc(distance * cutoff) * np.sinc(distance / 48)
    weights /= weights.sum(axis=1, keepdims=True)
    out = np.empty((len(samples) * 147 + 80) // 160)
    padded = np.pad(samples, (47, 48), mode="edge")
    for i in range(0, len(out), 4096):
        indices, phase = divmod(np.arange(i, min(i + 4096, len(out))) * 160, 147)
        block = padded[indices[:, None] + offsets + 47]
        out[i : i + 4096] = np.einsum("ij,ij->i", block, weights[phase])
    return out


def _audio(source, kind):
    with _local(source) as file:
        try:
            with sf.SoundFile(file) as sound:
                rate = sound.samplerate
                if sound.format not in ("WAV", "WAVEX", "AIFF", "FLAC") or sound.channels > 2:
                    raise ValueError("Expected mono or stereo WAV, AIFF or FLAC")
                if rate not in (_RATE, 48000):
                    raise ValueError("Expected 44100 or 48000 Hz audio")
                limit = _LIMIT[kind] // _RATE
                if not 0 < sound.frames <= limit * rate:
                    raise ValueError(f"Expected nonempty {kind} audio up to {limit} seconds")
                samples = sound.read(always_2d=True).mean(axis=1)
                if len(samples) != sound.frames or not np.isfinite(samples).all():
                    raise ValueError("Incomplete or non-finite audio")
        except sf.LibsndfileError as exc:
            raise ValueError(f"Cannot decode audio: {exc}") from exc
    if rate == 48000:
        samples = _from_48k(samples)
    return np.rint(np.clip(samples, -1, 1) * 32768).clip(-32768, 32767).astype("<i2")


def _position(frame):
    return frame * _FULL // _LIMIT["drum"]


def _metadata(name, kind, frames, slices):
    patch = {
        "name": name,
        "octave": 0,
        "fx_active": False,
        "fx_type": "delay",
        "fx_params": [8000] * 4 + [0] * 4,
        "lfo_active": False,
        "lfo_type": "tremolo",
        "lfo_params": [16000, 0, 0, 16000, 0, 0, 0, 0],
    }
    if kind == "synth":
        end = min(32767, math.ceil(frames * 32768 / _LIMIT["synth"]))
        patch.update(
            type="sampler",
            synth_version=2,
            base_freq=261.6253662109375,
            adsr=[64, 1088, 32767, 6080, 4000, 64, 4000, 4000],
            knobs=[0, 0, end, end, 12000, 0, 0, 8192],
        )
    else:
        edges = [i * frames // slices for i in range(slices + 1)]
        keys = [i % slices for i in range(24)]
        patch.update(
            type="drum",
            drum_version=2,
            dyna_env=[0, 8192, 0, 8192, 0, 0, 0, 0],
            pitch=[0] * 24,
            playmode=[8192] * 24,
            reverse=[8192] * 24,
            volume=[8192] * 24,
            start=[_position(edges[k]) for k in keys],
            end=[_position(edges[k + 1] - 1) for k in keys],
        )
    return patch


def _chunk(tag, data):
    return tag + struct.pack(">I", len(data)) + data + bytes(len(data) % 2)


def build(source: Path, destination: Path, kind: str, slices: int = 1, **options) -> dict:
    """Create a new local patch and return the serialized patch's inspection."""
    if options:
        raise ValueError(f"Unsupported patch options: {', '.join(options)}")
    validate(destination, kind, slices)
    with _local(destination, writing=True) as file:
        return write_patch(file, source, destination, kind, slices)


def validate(destination, kind, slices):
    if kind not in ("synth", "drum"):
        raise ValueError("Expected synth or drum")
    if type(slices) is not int or not 1 <= slices <= (24 if kind == "drum" else 1):
        raise ValueError("Expected 1 synth slice or 1 to 24 drum slices")
    if destination.suffix.lower() not in (".aif", ".aiff"):
        raise ValueError("Destination must end in .aif or .aiff")
    name = destination.stem
    if not name.isascii() or not name.isprintable() or not name.strip() or len(name) > 31:
        raise ValueError("Use a patch name of 1 to 31 printable ASCII characters")


def write_patch(file, source, destination, kind, slices):
    audio = _audio(source, kind)
    frames = len(audio)
    if frames < slices * 16:
        raise ValueError("Provide at least 16 output frames per slice")
    patch = _metadata(destination.stem, kind, frames, slices)
    return _serialize(file, destination, patch, audio.tobytes())


def _appl_chunk(patch):
    appl = (
        b"op-1"
        + json.dumps(patch, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
        + b"\n"
    )
    return _chunk(b"APPL", appl + b" " * (len(appl) % 2))


def _serialize(file, destination, patch, pcm):
    # Original hardware snapshots wrap little-endian PCM in FORM/AIFC.
    if patch.get("type") == "iter":
        raise ValueError("The iter slot is read-only")
    comm = struct.pack(">HIH", 1, len(pcm) // 2, 16) + _RATE80 + _SOWT
    form = (
        b"AIFC"
        + _chunk(b"FVER", _FVER)
        + _chunk(b"COMM", comm)
        + _appl_chunk(patch)
        + _chunk(b"SSND", bytes(8) + pcm)
    )
    data = _chunk(b"FORM", form)
    result = _parse(data, destination)
    file.write(data)
    return result


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate patch field")
    return fields


def _parse(data, path):
    return _parse_with_span(data, path)[0]


def _parse_with_span(data, path):
    """Return the inspection and byte span of the validated OP-1 chunk, including padding."""
    span = None
    if (
        data[:4] != b"FORM"
        or data[8:12] not in (b"AIFF", b"AIFC")
        or int.from_bytes(data[4:8], "big") != len(data) - 8
    ):
        raise ValueError("Invalid AIFF FORM or length")
    chunks = {}
    pos = 12
    while pos < len(data):
        if pos + 8 > len(data):
            raise ValueError("Truncated AIFF chunk header")
        tag = data[pos : pos + 4]
        size = int.from_bytes(data[pos + 4 : pos + 8], "big")
        pos += 8
        end = pos + size
        if end + size % 2 > len(data):
            raise ValueError("Truncated AIFF chunk")
        if tag in (b"COMM", b"SSND", b"FVER") or (
            tag == b"APPL" and data[pos:end].startswith(b"op-1")
        ):
            if tag in chunks:
                raise ValueError("Duplicate AIFF patch chunk")
            chunks[tag] = data[pos:end]
            if tag == b"APPL":
                span = slice(pos - 8, end + size % 2)
        pos = end + size % 2
    comm = chunks.get(b"COMM", b"")
    frames = int.from_bytes(comm[2:6], "big")
    # OG DBox snapshots can wrap the stock voice placeholder at 22.05 kHz.
    rate = 22050 if comm[8:18] == bytes.fromhex("400dac44000000000000") else _RATE
    if (
        not frames
        or comm[:8] != struct.pack(">HIH", 1, frames, 16)
        or (rate == _RATE and comm[8:18] != _RATE80)
    ):
        raise ValueError("Expected mono PCM16 OP-1 audio")
    encoding = "AIFF PCM16 BE"
    if data[8:12] == b"AIFC":
        if chunks.get(b"FVER") != _FVER or comm[18:22] not in (b"sowt", b"NONE", b"twos"):
            raise ValueError("Unsupported AIFC compression or version")
        encoding = "AIFC " + comm[18:22].decode("ascii")
    elif len(comm) != 18:
        raise ValueError("Unexpected AIFF COMM fields")
    sound = chunks.get(b"SSND", b"")
    if len(sound) != 8 + frames * 2 or sound[:8] != bytes(8):
        raise ValueError("Invalid SSND offset, block size or frame count")
    try:
        patch = json.loads(
            chunks[b"APPL"][4:].rstrip(b"\0 ").decode("utf-8"), object_pairs_hook=_unique_fields
        )
    except (KeyError, ValueError, RecursionError) as exc:
        raise ValueError("Missing or invalid APPL/op-1 JSON") from exc
    engine = patch.get("type") if isinstance(patch, dict) else None
    if not isinstance(engine, str) or engine not in _SYNTHS | {"drum", "dbox"}:
        raise ValueError("Unsupported original OP-1 patch type")
    kind = "synth" if engine in _SYNTHS else "drum"
    if frames > _LIMIT[kind]:
        raise ValueError("Patch exceeds sampler duration")
    if rate != _RATE and engine != "dbox":
        raise ValueError("Expected 44100 Hz for a sample or synth")
    version = patch.get(kind + "_version")
    if engine == "dbox" and version is None:
        version = patch.get("synth_version")  # original factory DB spelling
    if type(version) is not int or version not in (1, 2):
        raise ValueError("Unsupported OP-1 patch version")
    bounds = []
    if kind == "drum":
        _vector(patch, "dyna_env", 8)
    if engine == "dbox":
        values = patch.get("dbox_data")
        if not isinstance(values, list) or len(values) != 24:
            raise ValueError("Expected 24 DBox pads")
        for row in values:
            _vector({"pad": row}, "pad", 8)
    elif engine == "drum":
        for key in ("start", "end", "volume", "pitch", "reverse", "playmode"):
            _vector(patch, key, 24)
        bounds = []
        for start, end in zip(patch["start"], patch["end"]):
            if not 0 <= start <= end <= _FULL:
                raise ValueError("Invalid drum position")
            first, last = [round(p * _LIMIT["drum"] / _FULL) for p in (start, end)]
            if last >= frames:
                raise ValueError("Drum slice outside audio")
            bounds.append((first, last + 1))
    else:
        _vector(patch, "knobs", 8)
        _vector(patch, "adsr", 8)
        if engine == "sampler":
            start, _, _, end = patch["knobs"][:4]
            if not 0 <= start < end <= math.ceil(frames * 32768 / _LIMIT["synth"]):
                raise ValueError("Sampler position outside audio")
            bounds = [(0, frames)]
    return {
        "path": str(path),
        "kind": kind,
        "encoding": encoding,
        "sample_based": engine in ("drum", "sampler"),
        "frames": frames,
        "sample_rate": rate,
        "seconds": frames / rate,
        "slices": len(set(bounds)),
        "ranges": [list(pair) for pair in bounds],
        "metadata": patch,
    }, span


def _vector(patch, key, count):
    values = patch.get(key)
    if (
        not isinstance(values, list)
        or len(values) != count
        or any(type(v) is not int for v in values)
    ):
        raise ValueError(f"Expected {count} integers in {key}")


def inspect(path: Path) -> dict:
    """Read a local AIFF and report ranges in half-open PCM frames."""
    with _local(path) as file:
        if os.fstat(file.fileno()).st_size > 2**21:
            raise ValueError("Patch exceeds 2 MiB")
        return _parse(file.read(2**21 + 1), path)


def instrument(name: str, destination: Path, kind: str, *, fx=None, lfo=None, octave=None):
    """Build a new disk-mode patch from one stock preset. No writes to the device."""
    from . import factory
    from .score import number

    validate(destination, kind, 1)
    row = factory.preset(kind, name, require_pcm=False)
    metadata = dict(row["patch"], name=destination.stem)
    for group, selection in (("fx", fx), ("lfo", lfo)):
        if selection is None:
            continue
        metadata[group + "_active"] = selection != "off"
        if selection == "off":
            continue
        choices = {r["type"]: r["default_params"] for r in factory.bank()[group + "_types"]}
        if selection not in choices:
            raise ValueError(f"Unknown {group}. Choose off or " + ", ".join(choices))
        metadata[group + "_type"] = selection
        metadata[group + "_params"] = json.loads(choices[selection])
    if octave is not None:
        if kind != "synth":
            raise ValueError("Octave is a synth setting")
        metadata["octave"] = number(octave, -4, 4, "octave", True)
    with _local(factory.BANK / row.get("pcm", "op1patch.raw")) as source:
        pcm = source.read()
    with _local(destination, writing=True) as file:
        return _serialize(file, destination, metadata, pcm)
