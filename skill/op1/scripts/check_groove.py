"""Inspect a score's kick/bass entrances and optionally verify exported MIDI or sum stems."""

import argparse
import json
import sys
from bisect import bisect_left
from pathlib import Path

import mido
import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from op1.files import local, read_json
from op1.score import FIRST_PAD, PPQ, compile_score, pad_number


def compare_midi(score, path):
    with local(path) as src:
        midi = mido.MidiFile(file=src, charset="utf8")
    if midi.type != 1 or midi.ticks_per_beat != PPQ or len(midi.tracks) != len(score.tracks) + 1:
        raise ValueError("Expected the original type-1 OP-1 score export at 960 PPQ")
    tempos = [
        (index, msg.tempo)
        for index, t in enumerate(midi.tracks)
        for msg in t
        if msg.type == "set_tempo"
    ]
    if tempos != [(0, mido.bpm2tempo(score.bpm))]:
        raise ValueError("MIDI tempo differs from the score")
    meters = []
    results = {}
    for index, track in enumerate(midi.tracks):
        tick = 0
        events = []
        for msg in track:
            tick += msg.time
            if msg.type == "set_tempo" and tick:
                raise ValueError("Expected a tempo event at tick zero")
            if msg.type == "time_signature":
                meters.append((index, tick, msg.numerator, msg.denominator))
            if not msg.is_meta:
                events.append((tick, tuple(msg.bytes())))
        if tick != score.ticks:
            raise ValueError(f"MIDI track {index} ends at the wrong tick")
        if not index:
            if events:
                raise ValueError("Unexpected performance events in the tempo track")
            continue
        part = score.tracks[index - 1]
        expected = part.messages(index)
        if any(k == "pitch" for _, k, _ in part.controls):
            expected.append((score.ticks, (0xE0 + index - 1, 0, 64)))
        if events != expected or track.name != part.name:
            raise ValueError(
                f"MIDI note, time, channel, controller or name mismatch in {part.name}"
            )
        results[part.name] = len(part.notes)
    if meters != [(0, 0, 4, 4)]:
        raise ValueError("Expected only a single 4/4 meter at tick zero")
    return results


def check_sum(master, stems):
    """24-bit stereo or mono prints, at unity gain with the same start and length."""
    from contextlib import ExitStack

    if not stems or len(stems) > 8:
        raise ValueError("Supply between one and eight printed stems")
    paths = [master, *stems]
    if len({p.resolve() for p in paths}) != len(paths):
        raise ValueError("Use distinct master and stem files")
    with ExitStack() as group:
        streams = [group.enter_context(sf.SoundFile(group.enter_context(local(p)))) for p in paths]
        layouts = {(s.samplerate, s.channels, s.frames) for s in streams}
        if len(layouts) != 1:
            raise ValueError("Stem layout, sample rate or duration differs from the master")
        sr, channels, frames = layouts.pop()
        if frames < 1 or channels > 2:
            raise ValueError("Expected nonempty mono or stereo audio")
        peaks = np.zeros(len(paths))
        residual = 0
        for start in range(0, frames, 32768):
            arr = np.stack([s.read(min(32768, frames - start), always_2d=True) for s in streams])
            if not np.isfinite(arr).all():
                raise ValueError("Non-finite audio")
            peaks = np.maximum(peaks, np.abs(arr).max(axis=(1, 2)))
            residual = max(residual, float(np.max(np.abs(arr[0] - arr[1:].sum(0)))))
        if peaks.min() == 0 or peaks.max() >= 1:
            raise ValueError("Empty file or peak at full scale")
        tol = sum(
            2 ** (1 - int(s.subtype[4:])) if s.subtype in ("PCM_16", "PCM_24", "PCM_32") else 2e-7
            for s in streams
        )
        if residual > tol:
            raise ValueError(
                f"Stem sum differs by {residual:.6g}, above the rounding allowance {tol:.6g}"
            )
        return {
            "frames": frames,
            "rate": sr,
            "channels": channels,
            "seconds": round(frames / sr, 6),
            "peaks": peaks.tolist(),
            "max_sum_error": residual,
            "allowance": tol,
        }


def entrances(score, drum_name, bass_name, pads, tolerance_ms):
    drum = score.select(drum_name)
    bass = score.select(bass_name)
    if drum.kind != "drum" or bass.kind != "synth":
        raise ValueError("Choose the drum part, then the pitched bass part")
    selected = {pad_number(n) for n in pads}
    kicks = [n for n in drum.notes if n.pitch in selected]
    low = sorted({n.start for n in bass.notes})
    if not kicks or not low:
        raise ValueError("No kick or bass events. Verify pad numbers and part names.")
    rows = []
    within = 0
    for hit in kicks:
        i = bisect_left(low, hit.start)
        delta = min(low[max(0, i - 1) : i + 1], key=lambda t: abs(t - hit.start)) - hit.start
        ms = delta * 60000 / score.bpm / PPQ
        within += int(abs(ms) <= tolerance_ms)
        rows.append(
            {
                "bar": hit.start // (4 * PPQ) + 1,
                "beat": round((hit.start % (4 * PPQ)) / PPQ + 1, 4),
                "pad": hit.pitch - FIRST_PAD + 1,
                "kick_tick": hit.start,
                "bass_minus_kick_ms": round(ms, 6),
            }
        )
    return {
        "kicks": len(rows),
        "within_window": within,
        "window_ms": tolerance_ms,
        "hits": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("score", type=Path)
    parser.add_argument("--drums", required=True)
    parser.add_argument("--bass", required=True)
    parser.add_argument(
        "--kick", type=int, nargs="+", required=True, help="Actual kick pad numbers in this kit"
    )
    parser.add_argument(
        "--ms", type=float, default=18, help="Comparison window, never an automatic quantizer"
    )
    parser.add_argument("--midi", type=Path)
    parser.add_argument("--mix", type=Path)
    parser.add_argument("--stems", type=Path, nargs="+")
    a = parser.parse_args()
    if bool(a.mix) != bool(a.stems) or not 0 <= a.ms <= 500:
        parser.error("Pair --mix with --stems and use a window of 0 to 500 ms")
    score = compile_score(read_json(a.score))
    report = {
        "bpm": score.bpm,
        "bars": score.bars,
        "units": "Bars and beats are 1-based. Positive means bass enters later. These are written attacks, not audio transients.",
    }
    report.update(entrances(score, a.drums, a.bass, a.kick, a.ms))
    if a.midi:
        report["midi_notes_verified"] = compare_midi(score, a.midi)
    if a.mix:
        report["audio"] = check_sum(a.mix, a.stems)
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, RuntimeError, OSError, EOFError) as e:
        raise SystemExit(str(e)) from e
