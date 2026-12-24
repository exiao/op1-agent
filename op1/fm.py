"""Offline sample suggestions and an opt-in, relative FM tuning sweep."""

import time
from pathlib import Path

import numpy as np
import soundfile as sf

from . import capture, device, remote
from .files import local, new_directory
from .score import number


def _measure(audio, rate):
    # Match the patch converter's mono fold, but detect overload on either input.
    if not np.isfinite(audio).all():
        raise ValueError("Nonfinite audio samples")
    clipped = float(np.mean(np.abs(audio) >= 32767 / 32768))
    mono = audio.mean(axis=1)
    mono -= mono.mean()
    rms = float(np.sqrt(np.mean(mono**2)))
    if rms < 0.001 or clipped >= 0.01:
        return None

    # Spectral flatness on active 20 ms frames distinguishes broadband static
    # from pitched material without treating the pauses as hiss.
    size = rate // 50
    frames = mono[: len(mono) // size * size].reshape(-1, size)
    levels = 10 * np.log10(np.mean(frames**2, axis=1) + 1e-14)
    mask = levels >= max(-60, levels.max() - 20)
    active = frames[mask]
    if not len(active):
        return None
    power = abs(np.fft.rfft(active * np.hanning(size))) ** 2 + 1e-16
    flatness = float(np.mean(np.exp(np.log(power).mean(axis=1)) / power.mean(axis=1)))
    if flatness > 0.2:
        return None
    dynamics = float(np.diff(np.percentile(levels[mask], [10, 90]))[0])
    level = float(20 * np.log10(rms))
    score = (
        60
        + min(0, level + 18)
        + min(15, dynamics)
        + 15 * len(active) / len(frames)
        - 90 * flatness
        - min(40, 4000 * clipped)
    )
    return {
        "score": round(score, 3),
        "rms_dbfs": round(level, 2),
        "dynamics_db": round(dynamics, 2),
        "flatness": round(flatness, 4),
        "clipped_fraction": clipped,
    }


def analyze(source: Path, *, seconds: float = 3.0, count: int = 5, on_grid=False) -> dict:
    """Rank disjoint cuts within radio's start range. Cuts over 6s require drum mode."""
    number(seconds, 0.1, 12, "seconds")
    number(count, 1, 50, "count", True)
    candidates = []
    with local(source) as file, sf.SoundFile(file) as stream:
        rate = stream.samplerate
        if rate not in (44100, 48000) or stream.channels not in (1, 2):
            raise ValueError("Use mono or stereo at 44100 or 48000 Hz")
        length = round(seconds * rate)
        last = min(stream.frames - length, 360 * rate)
        if last < 0:
            raise ValueError("Recording shorter than requested sample")
        hop = (length + 3) // 4
        if on_grid:
            # Adjacent cells share one rounded boundary, even at fractional samples/beat.
            bounds = (round(i * seconds * rate) for i in range(int(360 / seconds) + 3))
            from itertools import pairwise

            windows = pairwise(bounds)
        else:
            windows = ((min(t, last), min(t, last) + length) for t in range(0, last + hop, hop))
        for start, end in windows:
            if start > 360 * rate or end > stream.frames:
                break
            stream.seek(start)
            data = stream.read(end - start, always_2d=True)
            if len(data) != end - start:
                raise ValueError("Incomplete audio")
            metrics = _measure(data, rate)
            if metrics:
                candidates.append((start, end, metrics))

    selected = []
    regions = []
    for start, end, metrics in sorted(candidates, key=lambda item: -item[2]["score"]):
        if any(start < b and end > a for a, b in selected):
            continue
        selected.append((start, end))
        regions.append(
            {
                "source": str(source),
                "start": start / rate,
                "seconds": (end - start) / rate if on_grid else seconds,
                **metrics,
            }
        )
        if len(regions) == count:
            break
    return {"source": str(source), "sample_rate": rate, "regions": regions}


def scan(
    output: Path,
    *,
    seconds=2.0,
    steps=5,
    detents=1,
    channel=1,
    send=False,
    op1r84=False,
    confirmed_fm=False,
    return_to_start=True,
) -> dict:
    """Record the current stop first. Only the user can verify page and CC routing."""
    number(seconds, 0.1, 12, "seconds")
    number(steps, 1, 12, "steps", True)
    number(detents, -4, 4, "detents", True)
    if any(type(flag) is not bool for flag in (send, op1r84, confirmed_fm, return_to_start)):
        raise ValueError("Scan flags must be booleans")
    ((forward, _),) = remote.plan("green", channel=channel, value=detents)
    ((reverse, delay),) = remote.plan("green", channel=channel, value=-detents)
    paths = [output / f"stop-{i + 1:02}.wav" for i in range(steps)]
    requires = (
        "Confirm original op1r 84, Input page open with FM monitored at safe level, "
        "stopped and unarmed, correct KEYS channel separate from parameter CCs. "
        "Keep the page and controls unchanged throughout."
    )
    result = {
        "sent": False,
        "requires": requires,
        "output": str(output),
        "channel": channel,
        "seconds": seconds,
        "return_to_start": return_to_start,
        "tuning": "Unverified relative green encoder offsets. Return is best effort only.",
        "plan": [
            {"path": str(path), "offset_detents": i * detents} for i, path in enumerate(paths)
        ],
        "recordings": [],
        "rankings": [],
    }
    if not send:
        return result
    if not op1r84 or not confirmed_fm:
        raise ValueError("Requires --op1r84 and --confirmed-fm. " + requires)

    result.update(moves_sent=0, reverse_sent=0, return_attempted=False)
    with device.progress(result), device.connection() as (inp, out):
        if not isinstance(out.op1r, dict) or out.op1r.get("version") != 84:
            raise ValueError("Live op1r 84 identification required")
        source = capture._select(None)
        if source["max_input_channels"] not in (2, 6) or source["default_samplerate"] not in (
            44100,
            48000,
        ):
            raise ValueError("Expected OP-1 USB L/R at 44100 or 48000 Hz")
        if steps > 1:
            from .feedback import verify_keys

            result["keys_evidence"] = verify_keys(inp, channel)
        device.ignore_clock(inp)
        new_directory(output)
        moved = 0
        complete = False
        try:
            for i, path in enumerate(paths):
                device.check_cancel()
                if capture._select(None) != source:
                    raise ValueError("OP-1 audio device changed")
                device.check_cancel()
                if i:
                    out.send_message(forward)
                    moved += 1
                    result.update(sent=True, moves_sent=moved)
                    device.wait_until(time.monotonic() + 0.25)
                take = capture.record(path, seconds, for_patch=True)
                if take["overflow"] or take["channels"] != 2:
                    raise ValueError(f"Incomplete OP-1 stereo recording at {path}")
                result["recordings"].append({**take, "offset_detents": i * detents})
                device.check_cancel()
                for region in analyze(path, seconds=seconds, count=1)["regions"]:
                    result["rankings"].append({**region, "offset_detents": i * detents})
            device.check_cancel()
            complete = True
        finally:
            # Never let a pending cooperative cancellation skip the undo packets.
            if return_to_start or not complete:
                try:
                    result["return_attempted"] = bool(moved)
                    for _ in range(moved):
                        out.send_message(reverse)
                        result["reverse_sent"] += 1
                        time.sleep(delay)
                except Exception as exc:
                    raise RuntimeError("FM return incomplete. Check tuning on the OP-1.") from exc
    result["captured"] = True
    result["rankings"].sort(key=lambda item: -item["score"])
    return result


def harvest(
    source: Path,
    output: Path,
    *,
    seconds: float | None = None,
    count: int = 12,
    bpm: float | None = None,
) -> dict:
    """Assemble distinct high-scoring excerpts into an equal-cell kit. Local only."""
    from . import patch
    from .files import write_json

    if seconds is not None and bpm is not None:
        raise ValueError("Use seconds or grid bpm, not both")
    if bpm is not None:
        seconds = 60 / number(bpm, 20, 220, "bpm")
    if seconds is None:
        seconds = 0.5
    number(seconds, 0.1, 12, "seconds")
    number(count, 1, 24, "count", True)
    size = round(seconds * 44100)
    if size * count > 12 * 44100:
        raise ValueError("Requested cells exceed the 12 second drum sampler")
    choices = analyze(source, seconds=seconds, count=count, on_grid=bpm is not None)
    if not choices["regions"]:
        raise ValueError("No usable regions. Check silence, phase, level or static.")
    rate = choices["sample_rate"]
    excerpts = []
    with local(source) as file, sf.SoundFile(file) as wav:
        if wav.samplerate != rate or wav.channels not in (1, 2):
            raise ValueError("Source layout changed")
        for i, row in enumerate(choices["regions"]):
            wav.seek(round(row["start"] * rate))
            n = round(row["seconds"] * rate)
            audio = wav.read(n, always_2d=True)
            if len(audio) != n or not np.isfinite(audio).all():
                raise ValueError("Incomplete or invalid source")
            x = audio.mean(axis=1)
            if rate == 48000:
                x = patch._from_48k(x)
            # Keep the cells exactly aligned in integer samples.
            x = np.pad(x[:size], (0, max(0, size - len(x))))
            x -= x.mean()
            edge = min(220, size // 8)
            ramp = np.linspace(0.0, 1.0, edge)
            x[:edge] *= ramp
            x[-edge:] *= ramp[::-1]
            row.update(pad=i + 1, start_frame=i * size, end_frame_exclusive=(i + 1) * size)
            excerpts.append(x)
    samples = np.concatenate(excerpts)
    peak = float(abs(samples).max())
    if not np.isfinite(peak) or peak < 0.001:
        raise ValueError("No usable signal")
    samples *= min(0.9 / peak, 1)
    new_directory(output)
    wav_path = output / "Cells.wav"
    with local(wav_path, writing=True) as file:
        sf.write(file, samples, 44100, format="WAV", subtype="PCM_24")
    built = patch.build(wav_path, output / "Cuts.aif", "drum", len(excerpts))
    expected = [[size * (i % len(excerpts)), size * (1 + i % len(excerpts))] for i in range(24)]
    if built["ranges"] != expected:
        raise RuntimeError("Patch boundaries did not round-trip")
    report = {
        **choices,
        "unique_cells": len(excerpts),
        "bpm": bpm,
        "seconds_per_cell": size / 44100,
        "patch": built["path"],
        "audio": str(wav_path),
        "pad_map": [1 + (i % len(excerpts)) for i in range(24)],
        "notes": "Cells are ranked by level, dynamics and noise. The remaining pads repeat in order. No hardware installation.",
    }
    write_json(output / "Map.json", report)
    return report
