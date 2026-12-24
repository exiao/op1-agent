"""Quick arrangement previews from OP-1 samples, without DSP emulation."""

from pathlib import Path

import numpy as np
import soundfile as sf

from . import factory, patch
from .files import local, new_directory, write_json
from .score import FIRST_PAD, PPQ, compile_score, export_midi

RATE = 44100
# Estimated roots of the recorded sources, measured from the factory PCM.
ROOTS = {
    "suitcase": 60,
    "punchsub": 36,
    "piano mid": 72,
    "m-glide": 33,
    "leader": 33,
    "acidrone": 36,
    "knorr": 35,
    "dist a log": 48,
    "designadrum": 60,
}


def _load(part):
    if part.sample:
        path = Path(part.sample)
        info = patch.inspect(path)
        if not info["sample_based"]:
            raise ValueError(
                "Engine preset requires the OP-1. Its PCM is a placeholder, not the sound."
            )
        if part.kind != info["kind"]:
            raise ValueError("Sample patch type and track kind differ")
        with local(path) as file:
            audio, _ = sf.read(file, dtype="float32")
        return audio, info["ranges"], 60, path.name
    row = factory.preset(part.kind, part.sound)
    settings = row["patch"]
    with local(factory.BANK / row["pcm"]) as file:
        audio = np.frombuffer(file.read(), dtype="<i2").astype(np.float32) / 32768
    name = settings["name"]
    if part.kind == "synth":
        return audio, [], ROOTS[name], name

    def frame(value):
        return round(value * (12 * RATE) / (2**31 - 1))

    ranges = [(frame(a), frame(b) + 1) for a, b in zip(settings["start"], settings["end"])]
    if any(a < 0 or b <= a or b > len(audio) for a, b in ranges):
        raise ValueError("A factory drum slice exceeds its PCM source")
    return audio, ranges, None, name


def _voice(audio, pitch, root, frames):
    ratio = 2 ** ((pitch - root) / 12)
    length = min(frames + int(0.05 * RATE), int(len(audio) / ratio))
    indices = np.arange(length) * ratio
    a = np.minimum(indices.astype(np.int32), len(audio) - 1)
    b = np.minimum(a + 1, len(audio) - 1)
    voice = (audio[a] + (audio[b] - audio[a]) * (indices - a)).astype(np.float32)
    attack = min(length, 60)
    voice[:attack] *= np.linspace(0, 1, attack)
    return voice


def _part(part, frames, per_tick):
    audio, bounds, root, label = _load(part)
    stem = np.zeros(frames, dtype=np.float32)
    for n in part.notes:
        start = round(per_tick * n.start)
        if part.kind == "drum":
            a, b = bounds[n.pitch - FIRST_PAD]
            voice = audio[a:b].copy()
            fade = 44
        else:
            voice = _voice(audio, n.pitch, root, round(per_tick * (n.stop - n.start)))
            fade = 2205
        voice = voice[: frames - start]
        if not len(voice):
            continue
        fade = min(fade, max(1, len(voice) // 2))
        voice[-fade:] *= np.linspace(1, 0, fade)
        stem[start : start + len(voice)] += voice * (n.velocity / 127)
    return stem * part.gain, label


def _audio(path, data, fmt, padded_frames=None):
    with (
        local(path, writing=True) as file,
        sf.SoundFile(
            file, "w", RATE, 1 if data.ndim == 1 else 2, format=fmt, subtype="PCM_16"
        ) as output,
    ):
        output.write(data)
        remaining = (padded_frames or 0) - len(data)
        if remaining > 0:
            silence = np.zeros(RATE, dtype=np.float32)
            while remaining > 0:
                output.write(silence[:remaining])
                remaining -= RATE


def render(spec, destination: Path, *, full_tape=False):
    score = compile_score(spec)
    frames = round(RATE * score.seconds)
    mix = np.zeros((frames, 2), dtype=np.float32)
    stems, sounds = [], []
    for part in score.tracks:
        data, label = _part(part, frames, RATE * 60 / (PPQ * score.bpm))
        mix[:, 0] += data * min(1, 1 - part.pan)
        mix[:, 1] += data * min(1, 1 + part.pan)
        stems.append(data)
        sounds.append(label)
    peak = max(float(np.abs(a).max()) for a in [*stems, mix])
    if not np.isfinite(peak) or peak < 1e-6:
        raise ValueError("The sample arrangement is silent")
    factor = min(1.0, 0.89 / peak)
    new_directory(destination)
    paths = []
    for i, stem in enumerate(stems):
        path = destination / f"track_{i + 1}.aif"
        _audio(path, stem * factor, "AIFF", 360 * RATE if full_tape else None)
        paths.append(str(path))
    _audio(destination / "mix.wav", mix * factor, "WAV")
    export_midi(score, destination / "song.mid")
    write_json(destination / "score.json", spec)
    report = {
        "source": "Local sample render. No live OP-1 recording, DSP or CC emulation.",
        "bpm": score.bpm,
        "frames": frames,
        "sample_rate": RATE,
        "seconds": frames / RATE,
        "master_gain": factor,
        "mix_peak": float(np.abs(mix).max()) * factor,
        "sounds": sounds,
        "mix": str(destination / "mix.wav"),
        "stems": paths,
        "midi": str(destination / "song.mid"),
        "six_minute_stems": full_tape,
    }
    write_json(destination / "render.json", report)
    return report
