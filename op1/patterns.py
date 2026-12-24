"""Expand host-side Euclid and Dots lanes into editable 4/4 score notes only.

Reference: op1r 84 synth_sdk/seq/{euclid,dots}.c, MIDI START at beat zero.
Euclid uses 1–16 steps, clockwise rotation, 1/4 1/8 1/8T 1/16 1/16T 1/32,
10–100% gate and synth octave -2..2. Dots uses fixed 1/16, 1–64 steps,
5–100% gate or tie and conditions up to four cycles. Both default to gate
50 and velocity 100. Chance restarts from the firmware seed per score track,
so repeated renders agree. A live device can have prior random draws.

Host extensions: one-based mute_bars, synth transpose in semitones, signed
rotation, longer Euclid cycles, arbitrary Dots rates/rotation, 1/4T and 1/32T,
shorter gates and longer conditions. Each lane releases at its next hit,
mute or score end. Same-tick retriggers keep the last onset.
Minimum duration is one 96th of a beat, even for sub-tick gates.
No live edits, onboard programming, parameter locks or control output.
"""

from dataclasses import dataclass
from heapq import merge
from math import ceil

from .score import compile_score, fields, note_number, number, pad_number

# Both firmware players advance at 96 callbacks per beat. T means triplet.
_BAR = 4 * 96
_RATES = {
    "1/4": 96,
    "1/8": 48,
    "1/8T": 32,
    "1/16": 24,
    "1/16T": 16,
    "1/32": 12,
    "1/4T": 64,
    "1/32T": 8,
}


@dataclass(frozen=True)
class _Hit:
    pitch: int
    level: int
    gate: float | str
    repeats: int = 1
    condition: tuple[int, int] = (1, 1)
    chance: int = 100
    nudge: int = 0
    ramp: str = "off"


def _cycle(lane, engine, kind):
    key = "pad" if kind == "drum" else "note"
    required = f"steps pulses {key}" if engine == "euclid" else "steps"
    options = "rate rotation gate level mute_bars"
    if engine == "euclid" and kind == "synth":
        options += " octave"
    fields(lane, required, options if kind == "drum" else options + " transpose")
    transpose = number(lane.get("transpose", 0), -127, 127, "transpose", True)
    transpose += 12 * number(lane.get("octave", 0), -2, 2, "octave", True)
    level = number(lane.get("level", 100), 1, 127, "level", True)
    gate = number(lane.get("gate", 50), 1, 100, "gate")

    def pitch(value):
        if kind == "drum":
            pad_number(value)
            return value  # Score rows use pad numbers, not MIDI pitches.
        return note_number(note_number(value) + transpose)

    steps = lane["steps"]
    if engine == "euclid":
        size = number(steps, 1, 64, "steps", True)
        pulses = number(lane["pulses"], 0, size, "pulses", True)
        hit = _Hit(pitch(lane[key]), level, gate)
        # Evenly spaced pulse crossings, anchored on the first step.
        return [hit if i * pulses % size < pulses else None for i in range(size)]

    if not isinstance(steps, list) or not 1 <= len(steps) <= 64:
        raise ValueError("Dots needs a list of 1–64 steps")
    cycle = []
    for step in steps:
        if step is None:
            cycle.append(None)
            continue
        if not isinstance(step, dict):
            step = {key: step}
        fields(step, key, "level gate ratchet condition chance nudge ramp")
        velocity = number(step.get("level", level), 1, 127, "level", True)
        repeats = number(step.get("ratchet", 1), 1, 8, "ratchet", True)
        length = step.get("gate", gate)
        if length != "tie":
            number(length, 1, 100, "gate")
        condition = step.get("condition", [1, 1])
        if not isinstance(condition, list) or len(condition) != 2:
            raise ValueError("Use [loop, total] for condition")
        total = number(condition[1], 1, 256, "total loops", True)
        loop = number(condition[0], 1, total, "loop", True)
        chance = number(step.get("chance", 100), 0, 100, "chance", True)
        nudge = number(step.get("nudge", 0), -12, 12, "nudge", True)
        ramp = step.get("ramp", "off")
        if ramp not in ("off", "up", "down"):
            raise ValueError("ramp must be off, up or down")
        cycle.append(
            _Hit(pitch(step[key]), velocity, length, repeats, (loop, total), chance, nudge, ramp)
        )
    return cycle


def _decisions(slot, lane, engine, kind, bars):
    cycle = _cycle(lane, engine, kind)
    rate = lane.get("rate", "1/16")
    if not isinstance(rate, str) or rate not in _RATES:
        raise ValueError(f"rate must be one of {', '.join(_RATES)}")
    ticks = _RATES[rate]
    rotation = number(lane.get("rotation", 0), -64, 64, "rotation", True)
    muted = lane.get("mute_bars", [])
    if not isinstance(muted, list):
        raise TypeError("mute_bars must be a list of bar numbers")
    muted = {number(bar, 1, bars, "muted bar", True) for bar in muted}

    # dt_advance looks half a step ahead, even across a bar boundary.
    for index, grid in enumerate(range(0, bars * _BAR + 1, ticks)):
        hit = cycle[(index - rotation) % len(cycle)]
        if hit is None:
            continue
        loop, total = hit.condition
        if index // len(cycle) % total == loop - 1:
            yield max(0, grid - ticks // 2), slot, grid, ticks, hit, muted


def _schedule(lanes, engine, kind, bars):
    end = bars * _BAR
    rng = 0x2545F491
    plans = [_decisions(i, lane, engine, kind, bars) for i, lane in enumerate(lanes)]
    voices = [{} for _ in lanes]
    count = 0
    # dt_decide draws in clock then slot order, including muted slots.
    for _, slot, grid, ticks, hit, muted in merge(*plans):
        if hit.chance < 100:
            rng = (rng * 1664525 + 1013904223) & 0xFFFFFFFF
            if (rng >> 16) % 100 >= hit.chance:
                continue
        first = max(0, grid + hit.nudge)
        for j in range(hit.repeats):
            # The callback fires on or after the fractional hit/release time.
            due = first + ticks * j / hit.repeats
            at = ceil(due)
            if at >= end or at // _BAR + 1 in muted:
                continue
            stop = end
            if hit.gate != "tie":
                stop = first + ceil(ticks * (100 * j + hit.gate) / (100 * hit.repeats))
            level = hit.level
            if hit.ramp == "up":
                level = level * (j + 1) // hit.repeats
            elif hit.ramp == "down":
                level = level * (hit.repeats - j) // hit.repeats
            voice = voices[slot]
            if at not in voice:
                count += 1
                if count > 8192:
                    raise ValueError("Pattern exceeds 8192 notes per track")
            elif voice[at][0] > due:
                continue
            voice[at] = (due, stop, hit.pitch, max(1, level))

    rows = []
    for lane, voice in zip(lanes, voices):
        # A late ratchet can follow the next step's early hit. Work backwards
        # in actual time so each onset cuts the preceding voice, including ties.
        boundary = end
        for bar in lane.get("mute_bars", []):
            voice[(bar - 1) * _BAR] = None
        for at in sorted(voice, reverse=True):
            if voice[at] is not None:
                _, stop, pitch, level = voice[at]
                duration = min(boundary, max(at + 1, stop)) - at
                rows.append([at / 96, pitch, duration / 96, level])
            boundary = at
    return sorted(rows)


def generate(spec: dict) -> dict:
    """Return validated score JSON. Each track has engine euclid or dots and 1–6 lanes.

    Euclid lanes take steps, pulses and note (synth) or pad (drum). Dots steps
    are null rests, bare notes/pads, or objects with note/pad and optional level,
    gate (including "tie" to next trigger), ratchet (1–8), condition [a, b]
    (play on cycle a of every b, counting from 1), chance (0–100 percent),
    nudge (-12..12 in 1/96 beats) and ramp ("off", "up", "down" over repeats).
    See examples/{euclid,dots}.json.
    """
    fields(spec, "bpm bars tracks")
    bars = number(spec["bars"], 1, 256, "bars", True)
    if not isinstance(spec["tracks"], list) or not 1 <= len(spec["tracks"]) <= 4:
        raise ValueError("Supply one to four tracks")
    score = {"bpm": spec["bpm"], "bars": bars, "tracks": []}
    for track in spec["tracks"]:
        fields(track, "name kind engine lanes", "slot sound sample gain pan")
        engine, lanes = track["engine"], track["lanes"]
        if engine not in ("euclid", "dots"):
            raise ValueError("engine must be euclid or dots")
        if not isinstance(lanes, list) or not 1 <= len(lanes) <= 6:
            raise ValueError("Supply one to six lanes per track")
        part = {k: v for k, v in track.items() if k not in ("engine", "lanes")}
        part["notes"] = _schedule(lanes, engine, track["kind"], bars)
        score["tracks"].append(part)
    compile_score(score)
    return score
