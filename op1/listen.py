"""Record the OP-1 keyboard and its running sequencers without sending MIDI back."""

from collections import Counter
from contextlib import nullcontext
from pathlib import Path

import mido

from . import device
from .files import local
from .score import PPQ, number


def _save(output, messages, duration, bpm):
    file = mido.MidiFile(type=0, ticks_per_beat=PPQ)
    track = file.add_track("OP-1 performance")
    track.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm)))
    held = set()
    previous = 0
    for at, raw in messages:
        msg = mido.Message.from_bytes(raw)
        if msg.type == "note_on" and msg.velocity:
            held.add((msg.channel, msg.note))
        if msg.type == "note_off" or (msg.type == "note_on" and not msg.velocity):
            held.discard((msg.channel, msg.note))
        tick = round(at * bpm * PPQ / 60)
        track.append(msg.copy(time=tick - previous))
        previous = tick
    stop = max(previous, round(duration * bpm * PPQ / 60))
    for ch, pitch in sorted(held):
        track.append(
            mido.Message("note_off", channel=ch, note=pitch, velocity=0, time=stop - previous)
        )
        previous = stop
    track.append(mido.MetaMessage("end_of_track", time=stop - previous))
    file.save(file=output)


def collect(stream, seconds, *, output=None, bpm=None, include_cc=False):
    events, times = [], []
    status = Counter()
    for at, raw, _ in stream:
        if raw == (device.CLOCK,):
            times.append(at)
        elif raw and 0x80 <= raw[0] < 0xF0:
            if len(events) >= 100000:
                raise ValueError("Too many MIDI messages")
            events.append((at, raw))
            status[mido.Message.from_bytes(raw).type] += 1
        elif raw in ((device.START,), (device.STOP,), (device.CONTINUE,)):
            status[mido.Message.from_bytes(raw).type] += 1
    clock = device.clock_stats(times)
    result = {
        "seconds": seconds,
        "clock": clock,
        "received": dict(status),
        "channels": sorted({(raw[0] & 15) + 1 for _, raw in events}),
        "first_events": [
            {"seconds": round(t, 5), "hex": bytes(raw).hex(" ")} for t, raw in events[:32]
        ],
    }
    if output is not None:
        if not include_cc:
            # Never turn incoming panel events into a replayable tape gesture.
            safe = [(at, raw) for at, raw in events if raw[0] >> 4 != 11 or 1 <= raw[1] <= 4]
            result["excluded_cc"] = len(events) - len(safe)
            events = safe
        if not events:
            raise ValueError(
                "No performance messages recorded. Play notes, or use observe for feedback."
            )
        tempo = number(bpm if bpm is not None else (clock["bpm"] or 120), 10, 300, "bpm")
        _save(output, events, seconds, tempo)
        result.update(
            file_bpm=tempo,
            file_tempo_source="explicit" if bpm else "measured" if clock["bpm"] else "default",
        )
    return result


def capture(seconds, *, path=None, bpm=None, include_cc=False):
    number(seconds, 0.1, 360, "seconds")
    if bpm is not None:
        number(bpm, 10, 300, "bpm")
    if path is not None and path.suffix.lower() not in (".mid", ".midi"):
        raise ValueError("Use .mid for MIDI capture")
    reservation = local(path, writing=True) if path is not None else nullcontext()
    with reservation as output, device.input_port() as inp:
        result = collect(
            device.listen(inp, seconds), seconds, output=output, bpm=bpm, include_cc=include_cc
        )
        if path is not None:
            result["path"] = str(path)
        return result


def from_midi(source: Path, kind: str, *, index=1, bpm=None, sound=None, name="take"):
    """Translate one SMF note track. SysEx, program changes and transport are never replayed."""
    if kind not in ("synth", "drum"):
        raise ValueError("Use synth or drum")
    number(index, 1, 256, "note track", True)
    with local(source) as file:
        if file.seek(0, 2) > 4 * 1024 * 1024:
            raise ValueError("MIDI file exceeds 4 MiB")
        file.seek(0)
        if file.read(4) != b"MThd":
            raise ValueError("Not a standard MIDI file")
        file.seek(0)
        smf = mido.MidiFile(file=file, charset="latin1")
    if smf.ticks_per_beat <= 0 or smf.type == 2:
        raise ValueError("Use a metrical type 0 or 1 MIDI file")
    tempos = {m.tempo for part in smf.tracks for m in part if m.type == "set_tempo"}
    if bpm is None:
        if len(tempos) > 1:
            raise ValueError("Multiple tempos. Specify a fixed bpm to reinterpret beats.")
        tempo = next(iter(tempos), 500000)
        if tempo < 1:
            raise ValueError("Invalid MIDI tempo")
        bpm = round(60000000 / tempo, 5)
    parts = [t for t in smf.tracks if any(m.type == "note_on" and m.velocity for m in t)]
    if index > len(parts):
        raise ValueError(f"Only {len(parts)} tracks contain notes")
    active, notes, tick = {}, [], 0
    for message in parts[index - 1]:
        tick += message.time
        if message.type not in ("note_on", "note_off"):
            continue
        key = message.channel, message.note
        now = round(tick * PPQ / smf.ticks_per_beat)
        if key in active:
            start, velocity = active.pop(key)
            pitch = message.note if kind == "synth" else message.note - 52
            if kind == "drum":
                number(pitch, 1, 24, "OP-1 pad (MIDI 53–76)", True)
            notes.append([start / PPQ, pitch, max(1, now - start) / PPQ, velocity])
        if message.type == "note_on" and message.velocity:
            active[key] = now, message.velocity
    if active or not notes:
        raise ValueError("Incomplete or empty note pairs")
    ticks = round(tick * PPQ / smf.ticks_per_beat)
    bars = max(1, (ticks + 4 * PPQ - 1) // (4 * PPQ))
    track = {"kind": kind, "name": name, "notes": sorted(notes)}
    if sound:
        track["sound"] = sound
    from .score import compile_score

    spec = {"bpm": bpm, "bars": bars, "tracks": [track]}
    compile_score(spec)
    return spec
