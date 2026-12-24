"""One 4/4 score drives the USB performance, MIDI export and sample preview."""

import re
from dataclasses import dataclass
from pathlib import Path

import mido

from .files import local

PPQ = 960
FIRST_PAD = 53


def number(value, low, high, label, integer=False):
    if type(value) not in ((int,) if integer else (int, float)) or not low <= value <= high:
        hint = "an integer" if integer else "a number"
        raise ValueError(f"{label} must be {hint} from {low} to {high}")
    return value


def fields(obj, required, optional=""):
    if not isinstance(obj, dict):
        raise TypeError("Expected a JSON object")
    missing = set(required.split()) - obj.keys()
    extra = obj.keys() - (required + " " + optional).split()
    if missing or extra:
        raise ValueError(f"Missing fields {sorted(missing)}, unknown fields {sorted(extra)}")


def note_number(note):
    if isinstance(note, str):
        match = re.fullmatch(r"([A-Ga-g])([#b]?)(-?\d)", note)
        if not match:
            raise ValueError("Use a note such as C4, F#3, Bb2 or a MIDI number")
        letter, accidental, octave = match.groups()
        semitone = (0, 2, 4, 5, 7, 9, 11)["CDEFGAB".index(letter.upper())]
        note = 12 * (int(octave) + 1) + semitone + {"#": 1, "b": -1, "": 0}[accidental]
    return number(note, 0, 127, "MIDI note", True)


def pad_number(pad):
    return FIRST_PAD + number(pad, 1, 24, "drum pad", True) - 1


@dataclass(frozen=True, order=True)
class Note:
    start: int
    stop: int
    pitch: int
    velocity: int


@dataclass
class Track:
    name: str
    kind: str
    slot: int | None
    sound: str | None
    sample: str | None
    gain: float
    pan: float
    notes: list[Note]
    controls: list[tuple[int, str, int]]

    def messages(self, channel: int):
        status = number(channel, 1, 16, "channel", True) - 1
        events = []
        for n in self.notes:
            events.append((n.start, 2, (0x90 + status, n.pitch, n.velocity)))
            events.append((n.stop, 0, (0x80 + status, n.pitch, 0)))
        for tick, key, value in self.controls:
            if key == "pitch":
                raw = value + 8192
                msg = (0xE0 + status, raw & 127, raw >> 7)
            else:
                msg = (0xB0 + status, int(key[2:]), value)
            events.append((tick, 1, msg))
        # Stable ordering allows a release and retrigger at exactly the same tick.
        return [(tick, msg) for tick, _, msg in sorted(events, key=lambda e: e[:2])]

    def cue(self):
        return {
            "name": self.name,
            "select_on_op1": self.kind.upper()
            + (f" → {self.slot}" if self.slot else " (current slot)"),
            "preview_sound": self.sample or self.sound,
            "notes": len(self.notes),
            "control_changes": len(self.controls),
        }


@dataclass
class Score:
    bpm: float
    bars: int
    tracks: list[Track]

    @property
    def ticks(self):
        return self.bars * 4 * PPQ

    @property
    def seconds(self):
        return self.bars * 240 / self.bpm

    def select(self, name: str | None):
        if name is None and len(self.tracks) == 1:
            return self.tracks[0]
        for track in self.tracks:
            if track.name == name:
                return track
        raise ValueError(
            "Choose one live part with --track. Available tracks: "
            + ", ".join(t.name for t in self.tracks)
        )

    def plan(self):
        return {
            "bpm": self.bpm,
            "bars": self.bars,
            "seconds": round(self.seconds, 6),
            "parts": [t.cue() for t in self.tracks],
            "hardware": "One current sound per pass. Play uses the selected slot. Bounce selects each slot on op1r 84.",
        }


def _notes(track, kind, length, swing):
    notes = []
    rows = track.get("notes", [])
    if not isinstance(rows, list) or len(rows) > 8192:
        raise ValueError("notes must be a list with at most 8192 entries")
    for row in rows:
        if not isinstance(row, list) or len(row) not in (3, 4):
            raise ValueError("Use [beat, note or chord, duration in beats, optional velocity]")
        at, pitches, duration = row[:3]
        start = round(number(at, 0, length / PPQ, "beat") * PPQ)
        stop = start + round(number(duration, 1 / PPQ, length / PPQ, "duration") * PPQ)
        if stop > length:
            raise ValueError("A note runs beyond its loop or the end of the score")
        velocity = number(row[3] if len(row) == 4 else 90, 1, 127, "velocity", True)
        if not isinstance(pitches, list):
            pitches = [pitches]
        if not 1 <= len(pitches) <= 24:
            raise ValueError("A chord needs 1–24 notes")
        for key in pitches:
            pitch = pad_number(key) if kind == "drum" else note_number(key)
            notes.append(Note(start, stop, pitch, velocity))

    pads = track.get("pads", {})
    if not isinstance(pads, dict) or (kind != "drum" and pads):
        raise ValueError("Only a drum track can have a pads object")
    for key, grid in pads.items():
        if not isinstance(key, str) or not re.fullmatch(r"[1-9]|1[0-9]|2[0-4]", key):
            raise ValueError("Pad keys must be 1–24")
        pitch = pad_number(int(key))
        if not isinstance(grid, str):
            raise TypeError("Use a string for each pad's sixteenths")
        grid = grid.replace(" ", "").replace("|", "")
        if not grid or length != len(grid) * (PPQ // 4):
            raise ValueError("Each pad grid needs exactly 16 steps per bar of its loop")
        for step, symbol in enumerate(grid):
            if symbol in ".-":
                continue
            velocities = {"x": 87, "X": 115, "o": 48}
            if symbol not in velocities:
                raise ValueError("Use X, x, o or . for accent, hit, ghost or rest")
            start = step * (PPQ // 4)
            if step % 2:
                start += round((swing - 50) * PPQ / 200)
            notes.append(Note(start, start + PPQ // 10, pitch, velocities[symbol]))
    return notes


def _track(track, ticks):
    fields(track, "name kind", "sound sample slot gain pan notes pads swing loop controls")
    name, kind = track["name"], track["kind"]
    if not isinstance(name, str) or not name.strip() or len(name) > 64 or not name.isprintable():
        raise ValueError("Use a short, printable track name")
    if kind not in ("drum", "synth"):
        raise ValueError("kind must be synth or drum")
    slot = number(track["slot"], 1, 8, "slot", True) if "slot" in track else None
    if "sample" in track and "sound" in track:
        raise ValueError("Choose a factory sound or a local patch file")
    for field in ("sample", "sound"):
        if field in track and (not isinstance(track[field], str) or not track[field].strip()):
            raise ValueError(f"Expected {field} to be a name")
    gain = number(track.get("gain", 1), 0, 4, "gain")
    pan = number(track.get("pan", 0), -1, 1, "pan")
    loop = round(number(track.get("loop", ticks / PPQ), 0.25, ticks / PPQ, "loop in beats") * PPQ)
    swing = number(track.get("swing", 50), 50, 75, "sixteenth swing")
    notes = _notes(track, kind, loop, swing)
    controls = []
    rows = track.get("controls", [])
    if not isinstance(rows, list) or len(rows) > 8192:
        raise ValueError("controls must be a list of at most 8192 events")
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            raise ValueError("Use [beat, cc1..cc4 or pitch, value]")
        at, key, value = row
        tick = round(number(at, 0, (loop - 1) / PPQ, "control beat") * PPQ)
        if key == "pitch":
            number(value, -8192, 8191, key, True)
        elif key in ("cc1", "cc2", "cc3", "cc4"):
            number(value, 0, 127, key, True)
        else:
            raise ValueError("Only MIDI LFO cc1 through cc4 and pitch are supported")
        controls.append((tick, key, value))
    if not (controls or notes):
        raise ValueError(f"{name} is empty")
    if (len(notes) + len(controls)) * len(range(0, ticks, loop)) > 16384:
        raise ValueError("Too many events per track")
    expanded = []
    previous = {}
    for n in sorted(notes):
        if previous.get(n.pitch, 0) > n.start:
            raise ValueError(f"Overlapping copies of MIDI note {n.pitch} in {name}")
        previous[n.pitch] = n.stop
    for offset in range(0, ticks, loop):
        expanded.extend(
            Note(n.start + offset, min(ticks, n.stop + offset), n.pitch, n.velocity)
            for n in notes
            if n.start + offset < ticks
        )
    automation = [
        (at + offset, key, value)
        for offset in range(0, ticks, loop)
        for at, key, value in controls
        if at + offset < ticks
    ]
    return Track(
        name,
        kind,
        slot,
        track.get("sound"),
        track.get("sample"),
        gain,
        pan,
        sorted(expanded),
        automation,
    )


def compile_score(spec: dict):
    fields(spec, "bpm bars tracks")
    bpm = number(spec["bpm"], 20, 220, "bpm")
    bars = number(spec["bars"], 1, 256, "bars", True)
    if bars * 240 / bpm > 360:
        raise ValueError("Score exceeds six minutes at normal tape speed")
    if not isinstance(spec["tracks"], list) or not 1 <= len(spec["tracks"]) <= 4:
        raise ValueError("Supply one to four tracks")
    tracks = [_track(t, bars * 4 * PPQ) for t in spec["tracks"]]
    if len({t.name for t in tracks}) != len(tracks):
        raise ValueError("Track names must be unique")
    return Score(bpm, bars, tracks)


def export_midi(score: Score, path: Path):
    if path.suffix.lower() not in (".mid", ".midi"):
        raise ValueError("Use a .mid file")
    midi = mido.MidiFile(type=1, ticks_per_beat=PPQ, charset="utf8")
    tempo = midi.add_track("Tempo")
    tempo.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(score.bpm)))
    tempo.append(mido.MetaMessage("time_signature", numerator=4, denominator=4))
    tempo.append(mido.MetaMessage("end_of_track", time=score.ticks))
    for index, track in enumerate(score.tracks):
        part = midi.add_track(track.name)
        previous = 0
        for tick, packet in track.messages(index + 1):
            part.append(mido.Message.from_bytes(packet).copy(time=tick - previous))
            previous = tick
        if any(key == "pitch" for _, key, _ in track.controls):
            part.append(
                mido.Message("pitchwheel", channel=index, pitch=0, time=score.ticks - previous)
            )
            previous = score.ticks
        part.append(mido.MetaMessage("end_of_track", time=score.ticks - previous))
    with local(path, writing=True) as file:
        midi.save(file=file)
    return {
        "path": str(path),
        "format": "SMF 1",
        "channels": list(range(1, len(score.tracks) + 1)),
        "seconds": round(midi.length, 6),
    }
