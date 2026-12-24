"""Timed, bounded MIDI performances, with note releases on exit."""

import time
from contextlib import contextmanager

import rtmidi

from . import device
from .score import PPQ, Score, note_number, number, pad_number

CLOCK_TICK = PPQ // 24


@contextmanager
def releases(out):
    """Only release the notes, pitch wheels and transport we touched."""
    held, bent = set(), set()
    started = False

    def send(packet, when=None):
        nonlocal started
        status = packet[0]
        command, channel = status & 0xF0, status & 0x0F
        if command == 0x90 and packet[2]:
            held.add((channel, packet[1]))
        if command == 0xE0:
            bent.add(channel)
        if status in (device.START, device.CONTINUE):
            started = True
        if when is not None:
            out.send_at(packet, when)
        else:
            out.send_message(packet)
        if command == 0x80 or (command == 0x90 and not packet[2]):
            held.discard((channel, packet[1]))
        if status == device.STOP:
            started = False

    try:
        yield send
    finally:
        cleanup = [(0x80 + ch, pitch, 0) for ch, pitch in sorted(held)]
        cleanup += [(0xE0 + ch, 0, 64) for ch in sorted(bent)]
        if started:
            cleanup.append((device.STOP,))
        problems = []
        for packet in cleanup:
            try:
                out.send_message(packet)
            except (OSError, RuntimeError, rtmidi.RtMidiError) as exc:
                problems.append(str(exc))
        if problems:
            raise RuntimeError("MIDI cleanup failed. Stop the OP-1 manually. " + problems[0])


def _run(out, events, duration, *, progress=None):
    # Keep the queue short so an interruption releases notes promptly. We wait
    # for our own queued packets instead of flushing another client's music.
    lead = 0.075
    origin = time.monotonic() + lead
    queued_until = 0.0
    worst = 0.0
    with releases(out) as send:
        try:
            for when, packet in events:
                deadline = origin + when
                device.wait_until(deadline - lead)
                delay = time.monotonic() - deadline
                if delay > 0.10:
                    raise RuntimeError("Missed the MIDI queue window. Playback stopped.")
                worst = max(delay, worst)
                queued_until = deadline
                send(packet, deadline)
                if progress is not None:
                    progress["sent"] = True
                    progress["queued_messages"] += 1
                    if packet[0] >> 4 == 11:
                        progress["queued_parameters"] += 1
            device.wait_until(origin + duration)
        finally:
            if (remaining := queued_until - time.monotonic()) > 0:
                time.sleep(remaining)
    return {
        "elapsed": round(time.monotonic() - origin, 5),
        "preroll_ms": int(lead * 1000),
        "timing": "CoreMIDI timestamps",
        "max_late_ms": round(worst * 1000, 3),
    }


def _follow(inp, out, notes, ticks, wait_start, *, progress=None):
    # The OP-1 is master. Quantize to the nearest incoming 1/24 beat, never echo the clock.
    due = [(round(tick / CLOCK_TICK), packet) for tick, packet in notes]
    due.sort(key=lambda event: event[0])
    index = 0
    start = last = None
    at = -1
    armed = not wait_start
    cue = False
    previous = None
    stable = skipped = bunched = 0
    deadline = time.monotonic() + (30 if wait_start else 2)
    with releases(out) as send:
        while at < ticks // CLOCK_TICK:
            device.check_cancel()
            now = time.monotonic()
            if last is not None and now - last > 0.7:
                raise TimeoutError("Lost OP-1 clock. Check Beat Match mode.")
            if start is None and now > deadline:
                raise TimeoutError("No OP-1 start/clock received. Check Beat Match and press Play.")
            if start is not None and now - start > 361:
                raise TimeoutError("OP-1 performance exceeded six minutes")
            item = inp.get_message()
            if not item:
                time.sleep(0.0005)
                continue
            packet = tuple(item[0])
            if packet == (device.STOP,) and armed:
                break
            if packet in ((device.START,), (device.CONTINUE,)):
                armed = True
                cue = True
            if packet != (device.CLOCK,) or not armed:
                continue
            # After opening a port, CoreMIDI can dump several bars of old F8s
            # in milliseconds. An uncued take needs real spacing before beat
            # zero. A live Play/Continue cue still uses its first clock.
            gap = now - previous if previous is not None else 0.0
            previous = now
            if start is None and not cue:
                stable = stable + 1 if 0.005 <= gap <= 0.25 else 0
                if stable < 3:
                    skipped += 1
                    continue
            if start is not None:
                # Allow occasional batched ticks, but stop a sustained burst.
                bunched = bunched + 1 if gap < 0.005 else 0
                if bunched >= 3:
                    raise RuntimeError("OP-1 clocks arrived in a burst. Playback stopped.")
            if start is None:
                start = now
            last = now
            at += 1
            while index < len(due) and due[index][0] <= at:
                send(due[index][1])
                index += 1
                if progress is not None:
                    progress.update(sent=True, messages_sent=index, clock_intervals=at)
    return {
        "elapsed": round(time.monotonic() - start, 5) if start is not None else 0,
        "clock_intervals": max(0, at),
        "startup_ticks_ignored": skipped,
        "stopped_early": at < ticks // CLOCK_TICK,
        "messages_sent": index,
    }


def clock_check(bars=2):
    """Time the real follow path using only an input port. No MIDI output or transport."""
    number(bars, 1, 16, "bars", True)
    device._target(device.usb())
    with device.exclusive(), device.input_port() as inp:
        timing = _follow(inp, None, (), 4 * bars * PPQ, False)
    complete = not timing["stopped_early"] and timing["elapsed"] > 0
    return {
        "bars": bars,
        "input_only": True,
        "measured_bpm": round(bars * 240 / timing["elapsed"], 3) if complete else None,
        **timing,
    }


def schedule(score, track, channel, sync, transport):
    if sync not in ("local", "send", "follow"):
        raise ValueError("Choose local, send or follow sync")
    if transport and sync != "send":
        raise ValueError("Transport requires sending clock. It can start an armed tape.")
    events = track.messages(channel) if track else []
    if sync == "follow" and track:
        for note in track.notes:
            if round(note.start / CLOCK_TICK) == round(note.stop / CLOCK_TICK):
                raise ValueError(
                    "Note too short for 24 PPQN follow mode. Lengthen it or use local sync."
                )
    if sync == "send":
        if transport:
            events.extend([(0, (device.START,)), (score.ticks, (device.STOP,))])
        events.extend((i, (device.CLOCK,)) for i in range(0, score.ticks, CLOCK_TICK))
        # Start precedes pulse zero. Timing pulses precede their notes.
        events.sort(key=lambda e: (e[0], {device.START: -2, device.CLOCK: -1}.get(e[1][0], 0)))
    return events


def play(
    score: Score,
    track_name=None,
    *,
    channel=1,
    sync="local",
    transport=False,
    wait_start=False,
    send=False,
    clock_only=False,
    take=None,
    audio_input=None,
    on_ready=None,
):
    part = None if clock_only else score.select(track_name)
    if wait_start and sync != "follow":
        raise ValueError("--wait-start requires --sync follow")
    if take is not None and sync == "follow":
        raise ValueError("A timed WAV take needs a fixed duration. Use local or send sync.")
    if take is not None and score.seconds + 0.25 > 360:
        raise ValueError(
            "A WAV take needs 250 ms for MIDI preroll and release. Shorten this score."
        )
    if audio_input and take is None:
        raise ValueError("Specify a take destination to select an audio input")
    events = schedule(score, part, channel, sync, transport)
    seconds = [(tick * 60 / (score.bpm * PPQ), packet) for tick, packet in events]
    result = {
        "sent": False,
        "bpm": score.bpm if sync != "follow" else "OP-1 master",
        "bars": score.bars,
        "channel": channel,
        "sync": sync,
        "wait_start": wait_start,
        "transport": transport,
        "clock_pulses_out": score.bars * 96 if sync == "send" else 0,
        "preview": [{"tick": t, "hex": bytes(msg).hex(" ")} for t, msg in events if len(msg) > 1][
            :6
        ],
    }
    if part:
        result.update(part.cue())
        result["panel"] = (
            "Use the current slot, or select it first on op1r. Disable the sequencer for direct notes."
        )
    if sync == "send":
        result["tempo_setup"] = (
            "TEMPO → green encoder → SYNC. External tempo lasts while clock runs."
        )
    if sync == "follow":
        result["tempo_setup"] = "TEMPO → BEAT MATCH. Incoming pulses set tempo at 24 PPQN."
    if transport:
        result["transport_warning"] = "Start/Stop affects tape and may record if armed."
    if not send:
        return result
    if sync != "follow":
        result.update(queued_messages=0, queued_parameters=0)
    with device.progress(result), device.connection() as (inp, out):
        if sync != "follow":
            device.ignore_clock(inp)

        def perform():
            if sync == "follow":
                if wait_start and on_ready is not None:
                    on_ready()
                result.update(_follow(inp, out, events, score.ticks, wait_start, progress=result))
            else:
                result.update(_run(out, seconds, score.seconds, progress=result))

        if take is not None:
            from .capture import record

            result["recording"] = record(
                take, score.seconds + 0.25, perform=perform, device=audio_input
            )
        else:
            perform()
    result["sent"] = result.get("messages_sent", 1) > 0
    return result


def hit(kind, key, *, channel=1, velocity=54, seconds=0.2, send=False):
    if kind not in ("synth", "drum", "trigger"):
        raise ValueError("Choose synth, drum or trigger")
    number(velocity, 1, 127, "velocity", True)
    number(seconds, 0.02, 60, "seconds")
    channel0 = number(channel, 1, 16, "channel", True) - 1
    pitch = pad_number(key) if kind == "drum" else note_number(key)
    messages = [(0, (0x90 + channel0, pitch, velocity)), (seconds, (0x80 + channel0, pitch, 0))]
    cue = {
        "synth": "Select Synth and disable the internal sequencer.",
        "drum": "Select Drum and disable the internal sequencer.",
        "trigger": "Experimental gate for a selected sequencer. MIDI may play a direct note instead. Turn Hold off.",
    }
    result = {
        "sent": False,
        "kind": kind,
        "channel": channel,
        "midi_note": pitch,
        "seconds": seconds,
        "packets": [bytes(msg).hex(" ") for _, msg in messages],
        "panel": cue[kind],
    }
    if send:
        with device.connection() as (_, out):
            result.update(_run(out, messages, seconds))
        result["sent"] = True
    return result


def control(action, *, channel=1, value=None, send=False, allow_transport=False):
    ch = number(channel, 1, 16, "channel", True) - 1
    messages = {"stop": (device.STOP,), "start": (device.START,), "continue": (device.CONTINUE,)}
    if action == "seek":
        step = number(value, 0, 16383, "song position in sixteenths", True)
        packet = (0xF2, step & 127, step >> 7)
    elif action in ("cc1", "cc2", "cc3", "cc4"):
        packet = (0xB0 + ch, int(action[2]), number(value, 0, 127, "value", True))
    elif action in messages and value is None:
        packet = messages[action]
    else:
        raise ValueError("Use start, continue, stop, seek (sixteenths), or cc1..cc4 (0–127)")
    result = {"sent": False, "action": action, "hex": bytes(packet).hex(" ")}
    if action.startswith("cc"):
        result["panel"] = "Requires the corresponding active MIDI LFO assignment (Shift + T4)."
    else:
        result["panel"] = (
            "Requires Sync. This addresses tape. Start may record if armed. "
            "Seek is conditional on Song Position Pointer support."
        )
    result["requires_transport_permission"] = action in ("seek", "start", "continue")
    if send:
        if result["requires_transport_permission"] and allow_transport is not True:
            raise ValueError("Confirm unarmed tape and intended motion with --allow-transport")
        with device.connection() as (_, out):
            out.send_message(packet)
        result["sent"] = True
    return result
