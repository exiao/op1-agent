"""Sparse step changes or ramps for op1r 84. Use a distinct, confirmed PARAM CH."""

from pathlib import Path

from . import capture, device, feedback, perform, remote
from .score import PPQ, compile_score, fields, number

_STEPPED = {"mute", "scene", "drum_target"}


def compile_lanes(spec, channel, param_channel):
    feedback.channels(channel, param_channel)
    fields(spec, "bpm bars lanes", "part")
    bars = number(spec["bars"], 1, 256, "bars", True)
    bpm = number(spec["bpm"], 20, 220, "bpm")
    ticks = 4 * PPQ * bars
    if 240 * bars / bpm > 360:
        raise ValueError("Automation exceeds 6 minutes")
    lanes = spec["lanes"]
    if not isinstance(lanes, list) or not 1 <= len(lanes) <= 16:
        raise ValueError("Use 1 to 16 automation lanes")
    seen = set()
    events = []
    actions = set()
    for lane in lanes:
        fields(lane, "target points", "index curve")
        target = lane["target"]
        idx = number(lane.get("index", 1), 1, 8, "index", True)
        if not isinstance(target, str) or target not in remote.PARAMS:
            raise ValueError("Unknown parameter target")
        if (target, idx) in seen:
            raise ValueError("Duplicate automation target")
        seen.add((target, idx))
        actions.add(target)
        curve = lane.get("curve", "step")
        if curve not in ("step", "linear") or target in _STEPPED and curve != "step":
            raise ValueError("Use step, or linear for continuous parameters")
        points = lane["points"]
        if not isinstance(points, list) or not 1 <= len(points) <= 4096:
            raise ValueError("Supply 1 to 4096 points")
        previous = None
        for point in points:
            if not isinstance(point, list) or len(point) != 2:
                raise ValueError("Expected [beat,value]")
            beat, value = point
            tick = round(number(beat, 0, bars * 4, "beat") * PPQ)
            if tick >= ticks:
                raise ValueError("Point beyond final tick")
            ((packet, _),) = remote.plan(
                target, index=idx, channel=channel, param_channel=param_channel, value=value
            )
            if previous is not None:
                start, old = previous
                if (tick - start) * 60 / (bpm * PPQ) < 0.02:
                    raise ValueError("Keep same-lane points ordered and at least 20 ms apart")
                if curve == "linear":
                    # At most one CC per 40 ms per lane. Never flood the hardware's key handler.
                    steps = min(abs(value - old), int((tick - start) * 60 / (bpm * PPQ * 0.04)))
                    for j in range(1, steps):
                        at = start + round((tick - start) * j / steps)
                        events.append((at, (*packet[:2], round(old + (value - old) * j / steps))))
            events.append((tick, packet))
            if len(events) > 16384:
                raise ValueError("Too many automation events")
            previous = tick, value
    events.sort()
    if "drum_engine" in actions and "drum_target" in actions:
        changes = [t for t, p in events if p[1] == 37]
        pads = [t for t, p in events if 33 <= p[1] <= 36]
        from bisect import bisect_right

        for t in pads:
            i = bisect_right(changes, t)
            if not i or any(abs(t - d) * 60 / (PPQ * bpm) < 0.05 for d in changes[i - 1 : i + 1]):
                raise ValueError(
                    "Select the drum pad first and keep target changes 50 ms away from drum engine events"
                )
    if any((t - events[i][0]) * 60 / (PPQ * bpm) < 0.02 for i, (t, _) in enumerate(events[8:])):
        raise ValueError("Too many parameter events within 20 ms")
    n_cc = len(events)
    if "part" in spec:
        part = compile_score({"tracks": [spec["part"]], "bars": bars, "bpm": bpm}).tracks[0]
        if part.controls or part.slot is not None or part.sample or part.sound:
            raise ValueError(
                "Use only notes or pads for the current sound. No slot changes or additional controllers."
            )
        events.extend(part.messages(channel))
        events.sort(key=lambda e: e[0])
    return events, actions, n_cc


def automate(
    spec,
    *,
    channel=1,
    param_channel=16,
    send=False,
    op1r84=False,
    allow_sound_edit=False,
    allow_mix_edit=False,
    confirmed_channel=False,
    take: Path | None = None,
):
    events, actions, n = compile_lanes(spec, channel, param_channel)
    seconds = spec["bars"] * 240 / spec["bpm"]
    schedule = [(round(t * 60 / (PPQ * spec["bpm"]), 9), msg) for t, msg in events]
    report = {
        "sent": False,
        "effect_verified": False,
        "transport": False,
        "seconds": seconds,
        "channel": channel,
        "param_channel": param_channel,
        "parameter_events": n,
        "requires_live_param_feedback": True,
        "note_events": len(events) - n,
        "targets": sorted(actions),
        "required_permissions": sorted({f for a in actions for f in remote.required_flags(a)}),
        "warning": "Uses the current sound. Changes may persist even on interruption. Confirm distinct KEYS and PARAM channels and safe stopped, unarmed tape. No automatic undo.",
        "first_events": [{"seconds": s, "midi": list(msg)} for s, msg in schedule[:8]],
        "last_event": {"seconds": schedule[-1][0], "midi": list(schedule[-1][1])},
    }
    if take is not None:
        if take.suffix.lower() != ".wav" or seconds + 0.5 > 360:
            raise ValueError("Use a new WAV and allow 500 ms for capture")
        report["take"] = str(take)
    if send is False:
        return report
    if send is not True or op1r84 is not True or confirmed_channel is not True:
        raise ValueError(
            "Specify --op1r84 and --confirmed-channel with the enabled PARAM CH verified on the panel"
        )
    remote.authorize(
        actions, {"allow_sound_edit": allow_sound_edit, "allow_mix_edit": allow_mix_edit}
    )
    report.update(queued_messages=0, queued_parameters=0)
    with device.progress(report), device.connection() as (inp, out):
        if not out.op1r or out.op1r["version"] != 84:
            raise ValueError("Live op1r 84 identification required")
        report["channel_evidence"] = feedback.verify_channel(inp, param_channel, channel)
        device.ignore_clock(inp)

        def play():
            report["timing"] = perform._run(out, schedule, seconds, progress=report)

        if take is None:
            play()
        else:
            report["recording"] = capture.record(take, seconds + 0.5, perform=play)
    report["sent"] = True
    return report
