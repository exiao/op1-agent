"""Play each hardware slot through a single MIDI endpoint. Record USB main L/R."""

import time
from pathlib import Path

import numpy as np
import soundfile as sf

from . import capture, device, perform, remote
from .files import local, new_directory, write_json
from .score import PPQ, compile_score, export_midi, number

RATE = 44100


def _save(path, audio):
    with local(path, writing=True) as dest:
        sf.write(dest, audio, RATE, format="WAV", subtype="PCM_24")


def _stem(path, offset, frames):
    with local(path) as src:
        raw, rate = sf.read(src, always_2d=True, dtype="float32")
    if rate != RATE or raw.shape[1] != 2 or len(raw) < offset + frames:
        raise ValueError(f"Expected a full 44.1 kHz stereo take in {path}")
    # The synth can output a persistent DC level large enough to fool a peak check.
    y = raw[offset : offset + frames].copy()
    dc = y.mean(axis=0, dtype=np.float64)
    y -= dc
    peak = float(np.max(np.abs(y)))
    if not np.isfinite(peak) or peak < 0.001:
        raise ValueError(f"No useful AC signal in {path}. Check the target and MIDI channel.")
    if peak >= 1:
        raise ValueError(f"Insufficient headroom after DC removal in {path}. Check record gain.")
    # The untrimmed raw take preserves the full attack and final tail.
    fade = min(round(RATE * 0.015), frames // 2)
    y[-fade:] *= np.linspace(1, 0, fade)[:, None]
    before = raw[:offset]
    # Flag a possible early attack or a previous effect bleeding into preroll.
    early = len(before) > 1 and np.ptp(before, axis=0).max() > max(0.008, 0.05 * peak)
    return y, {"dc": dc.tolist(), "peak_after_dc": peak, "signal_before_trim": bool(early)}


def bounce(spec, output: Path, *, send=False, op1r84=False, channel=1, align_ms=83, tail=1.0):
    """Run one or more OP-1 passes with no tape, clock or transport commands."""
    score = compile_score(spec)
    number(channel, 1, 16, "channel", True)
    offset = round(RATE * number(align_ms, 0, 250, "align_ms") / 1000)
    frames = round(RATE * (score.seconds + number(tail, 0, 5, "tail")))
    duration = frames / RATE + 0.30
    if duration > 360:
        raise ValueError("Shorten the score or tail to fit six minutes including preroll")
    parts = []
    active = [track for track in score.tracks if track.gain > 0]
    if not active:
        raise ValueError("All tracks are muted")
    for track in active:
        if track.slot is None or not track.notes:
            raise ValueError(f"Every pass needs a hardware slot and notes. Check {track.name}")
        parts.append(track.cue())
    report = {
        "sent": False,
        "transport": False,
        "before_send": "Confirm tape stopped and unarmed, sequencer off, safe volume, KEYS and notes on the selected channel, PARAM off or separate. Misrouted slots can edit sounds. These states are not readable over USB.",
        "skipped_muted": [track.name for track in score.tracks if not track.gain],
        "source": "OP-1 USB main L/R. Slot numbers select the current hardware presets.",
        "bpm": score.bpm,
        "bars": score.bars,
        "channel": channel,
        "passes": parts,
        "sample_rate": RATE,
        "frames": frames,
        "align_ms": align_ms,
        "tail_seconds": tail,
        "output": str(output),
    }
    if not send:
        return report
    if not op1r84:
        raise ValueError("Use --op1r84 after verifying the installed firmware")
    source = capture._select(None)
    if source["max_input_channels"] != 6 or source["default_samplerate"] != RATE:
        raise ValueError("Expected one six-channel OP-1 USB input at 44100 Hz")
    with device.connection() as (inp, out):
        if not out.op1r or out.op1r["version"] != 84:
            raise ValueError("Hardware passes require a live op1r 84 IDENT reply")
        device.ignore_clock(inp)
        new_directory(output)
        write_json(output / "score.json", spec)
        export_midi(score, output / "song.mid")
        mix = np.zeros((frames, 2), dtype=np.float32)
        for index, (part, info) in enumerate(zip(active, parts), start=1):
            device.check_cancel()
            if capture._select(None) != source:
                raise ValueError("The OP-1 input changed between takes")
            raw = output / f"raw_{index}.wav"
            stem = output / f"stem_{index}.wav"
            # Reuse the verified op1r key map and the timestamped player. Only two
            # actions are reachable here because score kinds are synth or drum.
            keys = remote.plan(part.kind, value=part.slot, channel=channel)
            remote._gesture(out, keys, part.kind, channel)
            device.wait_until(time.monotonic() + 0.45)
            events = [(tick * 60 / (score.bpm * PPQ), msg) for tick, msg in part.messages(channel)]
            timing = {}

            def play(timing=timing, events=events):
                timing.update(perform._run(out, events, score.seconds))

            rec = capture.record(raw, duration, perform=play, device=source["name"])
            device.check_cancel()
            info.update(recording=rec, timing=timing)
            if rec["overflow"] or rec["clipping"]:
                raise ValueError(f"Overflow or clipping. Inspect {raw} before continuing")
            y, stats = _stem(raw, offset, frames)
            _save(stem, y)
            info.update(stem=str(stem), **stats)
            write_json(output / f"pass_{index}.json", info)
            mix += (
                y
                * np.array([min(1, 1 - part.pan), min(1, 1 + part.pan)], dtype=np.float32)
                * part.gain
            )
        device.check_cancel()
    peak = float(np.max(np.abs(mix)))
    if peak < 1e-6:
        raise ValueError("Silent mix. Inspect the stems and score gains")
    factor = min(0.87 / peak, 8)
    _save(output / "mix.wav", mix * factor)
    report.update(sent=True, mix=str(output / "mix.wav"), master_gain=factor)
    write_json(output / "bounce.json", report)
    return report
