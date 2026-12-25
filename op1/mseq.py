"""Offline op1r 84 MSEQ v1 music files. See seqdev/ms_core.h, ms_core.c and ms_fw.c.

Build accepts an op1.score spec. Each track may also set dest/input (instr,
seq, midi), channel/input_channel (1..16) and mute (bool). Score names,
sounds, slots, mix settings and tempo have no representation in the file.
"""

from pathlib import Path
from struct import Struct, pack_into, unpack_from
from zlib import crc32

import mido

from .files import local
from .score import PPQ, compile_score, number

_RATE = 44100
_MAX_POS = 0xF2BFA0
_PAGES = 244
_NONE = 0xFFFF
_FIRST = 24
_USED = _FIRST + 4 * _PAGES * 2
_HEAD = _USED + 256 + 4
_BASE = 4096
_LIMIT = _BASE + 2048 * 512
_SLOT = Struct("<2sHBBBBHHI")
_EVENT = Struct("<HBBBBH")
_ROUTES = ("instr", "seq", "midi")


def _first(track, page):
    return _FIRST + 2 * (track * _PAGES + page)


def _route(value):
    if value not in _ROUTES:
        raise ValueError("Use instr, seq or midi for dest and input")
    return _ROUTES.index(value)


def _events(track, bpm, dest, incoming):
    def sample(tick):
        return round(tick * _RATE * 60 / (PPQ * bpm))

    events = []
    for tick, key, value in track.controls:
        if key not in ("cc1", "cc2", "cc3", "cc4") or dest == 1:
            raise ValueError("MSEQ supports cc1..cc4 only on instr and midi destinations")
        events.append((sample(tick), 1, int(key[2:]), value, incoming, 0))
    for note in track.notes:
        start = sample(note.start)
        blocks = (sample(note.stop) - start + 63) // 64
        number(blocks, 1, 65535, "note length in 64-sample blocks", True)
        # ms_fw_block records notes with channel byte zero, unlike CCs.
        events.append((start, 0, note.pitch, note.velocity, 0, blocks))
    return sorted(events, key=lambda event: event[0])


def _encode(spec):
    routing = ("dest", "channel", "input", "input_channel", "mute")
    if not isinstance(spec, dict) or not isinstance(spec.get("tracks"), list):
        raise TypeError("Expected a score with tracks")
    tracks = spec["tracks"]
    if not 1 <= len(tracks) <= 4 or not all(isinstance(t, dict) for t in tracks):
        raise ValueError("Supply one to four track objects")
    parts = [{k: v for k, v in t.items() if k not in routing} for t in tracks]
    score = compile_score({**spec, "tracks": parts})
    data = bytearray(_BASE)
    pack_into("<4sI", data, 0, b"MSEQ", 1)
    data[12:16] = bytes(range(4))
    data[_FIRST:_USED] = b"\xff" * (_USED - _FIRST)
    slots = 0
    density = [0] * _PAGES
    for t, track in enumerate(score.tracks):
        params = tracks[t]
        dest = _route(params.get("dest", "instr"))
        source = _route(params.get("input", "instr"))
        channel = number(params.get("channel", t + 1), 1, 16, "channel", True) - 1
        incoming = number(params.get("input_channel", 1), 1, 16, "input_channel", True) - 1
        mute = params.get("mute", False)
        if type(mute) is not bool:
            raise ValueError("mute must be boolean")
        data[8 + t], data[12 + t], data[16 + t], data[20 + t] = (
            dest,
            channel,
            mute,
            incoming << 4 | source,
        )
        pages = {}
        for pos, *event in _events(track, score.bpm, dest, incoming):
            page, offset = divmod(pos, 65536)
            pages.setdefault(page, []).append(_EVENT.pack(offset, *event))
        for page, rows in pages.items():
            pack_into("<H", data, _first(t, page), slots)
            for i in range(0, len(rows), 62):
                if slots >= 2048:
                    raise ValueError("MSEQ exceeds 2048 slots")
                chunk = rows[i : i + 62]
                link = slots + 1 if i + 62 < len(rows) else _NONE
                slot = bytearray(_SLOT.pack(b"MS", slots, t, len(chunk), 1, 0, page, link, 0))
                slot.extend(b"".join(chunk))
                pack_into("<I", slot, 12, crc32(slot))
                data.extend(slot.ljust(512, b"\0"))
                data[_USED + slots // 8] |= 1 << (slots % 8)
                density[page] += 1
                slots += 1
    # ms_service prefetches five adjacent pages across all tracks.
    if any(sum(density[p : p + 5]) > 96 for p in range(_PAGES)):
        raise ValueError("Five-page window exceeds the 96-slot playback cache")
    pack_into("<I", data, _HEAD - 4, crc32(data[:_HEAD]))
    return data


def _chain(data, t, page, seen):
    (index,) = unpack_from("<H", data, _first(t, page))
    previous = -1
    while index != _NONE:
        start = _BASE + index * 512
        if start + 512 > len(data) or index in seen:
            raise ValueError("Missing, cyclic or shared MSEQ slot")
        seen.add(index)
        slot = data[start : start + 512]
        magic, own, track, count, version, _, p, link, check = _SLOT.unpack_from(slot)
        if (magic, own, track, version, p) != (b"MS", index, t, 1, page) or count > 62:
            raise ValueError("Invalid MSEQ slot header")
        pack_into("<I", slot, 12, 0)
        end = 16 + 8 * count
        if check != crc32(slot[:end]):
            raise ValueError("Invalid MSEQ slot CRC")
        for offset, kind, a, b, ch, length in _EVENT.iter_unpack(slot[16:end]):
            pos = page * 65536 + offset
            if offset < previous or pos > _MAX_POS:
                raise ValueError("Invalid MSEQ event position or order")
            previous = offset
            if (
                kind > 1
                or max(a, b) > 127
                or ch > 15
                or (kind == 1 and length != 0)
                or (kind == 0 and b == 0)
            ):
                raise ValueError("Invalid MSEQ note or CC")
            yield pos, kind, a, b, ch, length
        index = link


def _report(data, path, bpm):
    if len(data) != _HEAD and (len(data) < _BASE or len(data) > _LIMIT or len(data) % 512):
        raise ValueError("Invalid MSEQ file size")
    head = data[:_HEAD]
    (check,) = unpack_from("<I", head, _HEAD - 4)
    pack_into("<I", head, _HEAD - 4, 0)
    if unpack_from("<4sI", head) != (b"MSEQ", 1) or check != crc32(head):
        raise ValueError("Invalid MSEQ header or CRC")
    tracks = []
    seen = set()
    for t in range(4):
        dest, channel, mute, incoming = head[8 + t : 24 : 4]
        if dest > 2 or channel > 15 or mute > 1 or incoming & 15 > 2:
            raise ValueError("Invalid MSEQ track routing")
        events = []
        for page in range(_PAGES):
            for pos, kind, a, b, ch, length in _chain(data, t, page, seen):
                event = {
                    "sample": pos,
                    "beat": pos * bpm / (_RATE * 60),
                    "channel": ch + 1,
                    "output_channel": (channel if dest == 2 else ch) + 1,
                }
                if kind:
                    event.update(cc=a, value=b)
                else:
                    event.update(
                        note=a, velocity=b, blocks=length, duration_samples=(length or 8) * 64
                    )
                events.append(event)
        notes = sum("note" in e for e in events)
        tracks.append(
            {
                "track": t + 1,
                "dest": _ROUTES[dest],
                "channel": channel + 1,
                "mute": bool(mute),
                "input": _ROUTES[incoming & 15],
                "input_channel": (incoming >> 4) + 1,
                "notes": notes,
                "control_changes": len(events) - notes,
                "events": events,
            }
        )
    allocated = {i for i in range(2048) if head[_USED + i // 8] & (1 << (i % 8))}
    if seen != allocated:
        raise ValueError("MSEQ allocation bitmap disagrees with slot chains")
    return {
        "path": str(path),
        "format": "MSEQ",
        "version": 1,
        "bpm": bpm,
        "sample_rate": _RATE,
        "slots": len(seen),
        "tracks": tracks,
    }


def build(spec: dict, output: Path) -> dict:
    """Validate and create a new local file, returning the decoded stored events."""
    if output.suffix.lower() != ".mseq":
        raise ValueError("Use a .mseq file")
    data = _encode(spec)
    report = _report(data, output, spec["bpm"])
    with local(output, writing=True) as file:
        file.write(data)
    return report


def inspect(source: Path, *, bpm: float = 120, midi: Path | None = None) -> dict:
    """Check a local copy. Tempo is for display and optional SMF export only."""
    number(bpm, 20, 220, "bpm")
    if source.suffix.lower() != ".mseq":
        raise ValueError("Use a .mseq file")
    with local(source) as file:
        data = bytearray(file.read(_LIMIT + 1))
    report = _report(data, source, bpm)
    if midi is not None:
        _export(report, midi)
        report["midi"] = str(midi)
    return report


def _export(report, path):
    """Forward-time transcription of unmuted tracks, without device key remapping."""
    if path.suffix.lower() not in (".mid", ".midi"):
        raise ValueError("Use a .mid file")
    midi = mido.MidiFile(type=1, ticks_per_beat=PPQ)
    bpm = report["bpm"]
    midi.add_track("Tempo").append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm)))
    for track in report["tracks"]:
        if track["mute"]:
            continue
        part = midi.add_track(f"Track {track['track']}")
        messages = []
        releases = {}
        for event in track["events"]:
            pos = event["sample"]
            channel = event["output_channel"] - 1
            if "cc" in event:
                if track["dest"] == "seq" or event["cc"] not in (1, 2, 3, 4):
                    raise ValueError("Cannot export unsupported MSEQ control")
                messages.append(
                    (
                        pos,
                        mido.Message(
                            "control_change",
                            channel=channel,
                            control=event["cc"],
                            value=event["value"],
                        ),
                    )
                )
                continue
            note = event["note"]
            if note in releases:
                i = releases[note]
                stop, off = messages[i]
                messages[i] = min(pos, stop), off
            on = mido.Message("note_on", channel=channel, note=note, velocity=event["velocity"])
            messages.append((pos, on))
            releases[note] = len(messages)
            off = mido.Message("note_off", channel=channel, note=note, velocity=64)
            messages.append((pos + event["duration_samples"], off))
        previous = 0
        for pos, msg in sorted(messages, key=lambda pair: pair[0]):
            tick = round(pos * bpm * PPQ / (_RATE * 60))
            part.append(msg.copy(time=tick - previous))
            previous = tick
    with local(path, writing=True) as file:
        midi.save(file=file)


def feed(
    spec: dict,
    *,
    track=None,
    channel=2,
    send=False,
    op1r84=False,
    confirmed_sequencer=False,
    allow_transport=False,
):
    """Send only notes to a manually prepared M1–16 input. The user operates REC and STOP."""
    from . import device, perform

    score = compile_score(spec)
    part = score.select(track)
    number(channel, 1, 16, "sequencer input channel", True)
    if part.controls or not part.notes:
        raise ValueError(
            "Provide a nonempty notes-only track. No pitch, CC, program or transport messages."
        )
    hits = part.messages(channel)
    if hits[0][0] != 0:
        raise ValueError(
            "The first note starts the tape. Trim leading rests or use clock-follow with a physical Play cue instead."
        )
    # ms_fw uses a 64-entry ring and ms_core has 32 held-note slots.
    active = 0
    for i, (tick, packet) in enumerate(hits):
        active += 1 if packet[0] >> 4 == 9 else -1
        if active > 32 or (i >= 60 and (tick - hits[i - 60][0]) * 60 / (score.bpm * PPQ) < 0.003):
            raise ValueError("Too dense for the native MIDI recorder. Thin the part.")
    report = {
        "sent": False,
        "recording_verified": False,
        "may_write_private_song": True,
        "caution": (
            "Loading MIDI SEQ can create or repair the private song. A normal USB export "
            "does not cover it. Leaving the view may preserve an earlier record arm."
        ),
        "messages": "note on/off only",
        "may_start_tape": True,
        "part": part.name,
        "notes": len(part.notes),
        "input": f"M{channel}",
        "seconds": score.seconds,
        "bpm": score.bpm,
        "requires": "User must enable MIDI SEQ, confirm empty area, normal tape speed, MIDI input on this track (different from instrument channel), quantization off, no loop, safe volume and audio tape unarmed. User arms MIDI SEQ and must press physical Stop. No automatic undo.",
    }
    if send is False:
        return report
    if not all(flag is True for flag in (send, op1r84, confirmed_sequencer, allow_transport)):
        raise ValueError(
            "Need --op1r84 --confirmed-sequencer --allow-transport. " + report["requires"]
        )
    if len(part.notes) > 256:
        raise ValueError("Split into takes of at most 256 notes for the recorder")
    events = [(tick * 60 / (score.bpm * PPQ), msg) for tick, msg in hits]
    report.update(queued_messages=0, queued_parameters=0)
    with device.progress(report), device.connection() as (inp, out):
        if not out.op1r or out.op1r["version"] != 84:
            raise ValueError("Live op1r 84 required")
        device.ignore_clock(inp)
        report["timing"] = perform._run(out, events, score.seconds, progress=report)
    return report
