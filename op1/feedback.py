"""Passive interpretation of op1r 84 events. No state query or MIDI thru."""

import json
import sys
import time
from collections import Counter, deque
from contextlib import nullcontext
from datetime import UTC, datetime

from . import device, remote
from .files import local
from .score import number

PARAMETERS = {
    base + i: (group, i + 1) for group, (base, n) in remote.PARAMS.items() for i in range(n)
}
KEYS = {v: k for k, v in remote.KEYS.items()} | {
    5: "help",
    11: "T1",
    12: "T2",
    13: "T3",
    14: "T4",
    15: "lift",
    16: "drop",
    17: "scissors",
    38: "record",
    41: "left",
    42: "right",
    43: "shift",
    49: "com",
    **{v: f"slot{i}" for i, v in enumerate(remote.SLOTS, 1)},
}
ENCODERS = {v: k for k, v in remote.ENCODERS.items()}
# The controller can distinguish these even when a log was recorded with the
# wrong channel assumptions. Never use overlap (including CC43) as a clue.
_KEYS_ONLY = KEYS.keys() - PARAMETERS.keys()
_PARAM_ONLY = PARAMETERS.keys() - KEYS.keys() - ENCODERS.keys()
TRANSPORT = {device.START: "start", device.STOP: "stop", device.CONTINUE: "continue"}


def channels(channel, param_channel):
    number(channel, 1, 16, "keys channel", True)
    number(param_channel, 1, 16, "parameter channel", True)
    if channel == param_channel:
        raise ValueError("KEYS and PARAM need different channels. CC 102–105 overlap.")


def describe(data, channel, param_channel):
    """Classify supported input only. Never convert key traffic to outgoing events."""
    if not data or any(type(x) is not int or not 0 <= x < 128 for x in data[1:]):
        return None
    cmd = number(data[0], 128, 255, "MIDI status", True)
    if len(data) == 1 and cmd in TRANSPORT:
        return {"type": "transport", "message": TRANSPORT[cmd]}
    if cmd == 0xF2 and len(data) == 3:
        return {"type": "position", "sixteenths": data[1] + 128 * data[2]}
    if len(data) != 3:
        return None
    ch = (cmd & 15) + 1
    _, cc, v = data
    if cmd >> 4 in (8, 9):
        return {
            "type": "note",
            "channel": ch,
            "pitch": cc,
            "velocity": v,
            "pressed": cmd >> 4 == 9 and v != 0,
        }
    if cmd >> 4 != 11:
        return None
    base = {"channel": ch, "cc": cc, "value": v}
    if ch == param_channel and cc in PARAMETERS:
        group, i = PARAMETERS[cc]
        out = {"type": "parameter", **base, "target": group, "index": i}
        if group == "scene":
            out["scene_number"] = 1 + v // 8
        if group == "drum_target" and v < 24:
            out["pad"] = 1 + v
        if group == "mute":
            out["muted"] = v >= 64
        return out
    if ch == channel and cc in KEYS:
        return {"type": "key", **base, "key": KEYS[cc], "pressed": v >= 64}
    if ch == channel and cc in ENCODERS and v not in (0, 64):
        return {
            "type": "encoder",
            **base,
            "knob": ENCODERS[cc],
            "detents": v if v < 64 else v - 128,
        }
    return {"type": "other_cc", **base}


def _role_hint(raw):
    if len(raw) != 3 or raw[0] >> 4 != 11:
        return None
    if raw[1] in _KEYS_ONLY and raw[2] in (0, 127):
        return "keys"
    if raw[1] in _PARAM_ONLY:
        return "parameters"
    return None


def _conflict(raw, channel, param_channel):
    role = _role_hint(raw)
    return (
        role == "parameters"
        and raw[0] == 0xAF + channel
        or role == "keys"
        and raw[0] == 0xAF + param_channel
    )


def collect(stream, channel=1, param_channel=16, *, keep=False):
    channels(channel, param_channel)
    values, clock, counts = {}, [], Counter()
    hints = {"keys": set(), "parameters": set()}
    recent = deque(maxlen=64)
    log = []
    last_t = 0
    last_transport = None
    # Readback is historical. Only verify_channel on a fresh connection can
    # satisfy the separate timing requirement for a parameter write.
    mixer_times = {}
    burst_at = shift_up = None
    position = None
    for at, data, _ in stream:
        number(at, last_t, 86400, "event seconds")
        last_t = at
        if data == (device.CLOCK,):
            if len(clock) >= 100000:
                raise ValueError("Too many MIDI clocks")
            clock.append(at)
            continue
        item = describe(data, channel, param_channel)
        if item is None:
            continue
        if role := _role_hint(data):
            hints[role].add((data[0] & 15) + 1)
        timestamp = round(at, 6)
        if keep:
            if len(log) >= 40000:
                raise ValueError("Too many feedback events for one log")
            log.append([timestamp, list(data)])
        item["seconds"] = timestamp
        recent.append(item)
        kind = item["type"]
        counts[kind] += 1
        if kind == "transport":
            last_transport = item
        if kind == "position":
            position = item
        # A context change can leave values from a different program behind.
        # Missing re-emission does not establish a current value.
        if kind == "encoder" or (kind == "key" and item["pressed"]):
            for v in values.values():
                v["invalidated_by_observed_event"] = True
        if kind == "key" and item["key"] == "shift" and item["value"] == 0:
            shift_up = timestamp
        if kind == "parameter":
            if _mixer_burst(mixer_times, at, data, param_channel):
                burst_at = round(max(mixer_times.values()), 6)
            target = item["target"]
            if target == "drum_target":
                for old in values.values():
                    if old["target"] == "drum_engine":
                        old["pad_context_uncertain"] = True
                        old["invalidated_by_observed_event"] = True
            values[f"{target}.{item['index']}"] = {**item, "invalidated_by_observed_event": False}
    return {
        "channel": channel,
        "param_channel": param_channel,
        "readback": {
            "distinct_parameters": len(values),
            "last_mixer_burst_seconds": burst_at,
            "last_shift_release_seconds": shift_up,
        },
        "routing_hints": {
            "keys_candidates": sorted(hints["keys"]),
            "parameter_candidates": sorted(hints["parameters"]),
            "overlap": sorted(hints["keys"] & hints["parameters"]),
            "check_channels": bool(
                hints["keys"] - {channel} or hints["parameters"] - {param_channel}
            ),
            "basis": "Unambiguous CC numbers within the op1r key and parameter maps only. Other MIDI sources can mimic these. Verify on the panel.",
        },
        "clock": device.clock_stats(clock),
        "counts": dict(counts),
        "last_transport_event": last_transport,
        "last_position_event": position,
        "last_parameters": values,
        "recent": list(recent),
        "unknown": [
            "screen",
            "active_slot",
            "tape_arm",
            "tape_running",
            "album_arm",
            "sequencer_enabled",
            "midi_seq_arm",
            "input_source",
            "input_monitor_enabled",
            "fm_station",
            "monitor_level",
        ],
        "limits": "Historical MIDI observations only. Channels are assumptions. Injected controls are not echoed. Inactive targets may send nothing. Silence cannot establish feedback settings. Unflagged values can still be out of date. Never infer safe tape state.",
        **({"events": log} if keep else {}),
    }


def _rows(path):
    with local(path) as f:
        total = 0
        for i in range(40001):
            row = f.readline(1025)
            if not row:
                return
            total += len(row)
            if i == 40000 or len(row) > 1024 or total > 4 * 1024**2:
                raise ValueError("Feedback log too large")
            entry = json.loads(row)
            if not (
                isinstance(entry, list)
                and len(entry) == 2
                and isinstance(entry[1], list)
                and 1 <= len(entry[1]) <= 3
            ):
                raise ValueError("Expected one [seconds, [MIDI bytes]] per line")
            yield entry[0], tuple(entry[1]), 0


def _mixer_burst(seen, at, raw, param_channel):
    """Four pans and four binary mutes from the same half-second snapshot."""
    if len(raw) == 3 and raw[0] == 0xAF + param_channel:
        _, cc, value = raw
        if 106 <= cc <= 113 and 0 <= value <= 127 and (cc <= 109 or value in (0, 127)):
            seen[cc] = at
    return len(seen) == 8 and max(seen.values()) - min(seen.values()) <= 0.5


def _witness(stream, channel, param_channel, proof, *, stop_early=False, writing=False):
    # A full burst contains eight pan/mute messages never emitted by the KEYS map.
    # A physical Shift release must also be seen on the separately configured KEYS
    # channel. A late listener or stale log can never authorize a parameter change.
    seen = {}
    released = None
    conflict = False
    for at, raw, delta in stream:
        if writing and raw in ((device.START,), (device.CONTINUE,)):
            raise RuntimeError("Transport active. No parameters sent.")
        if _conflict(raw, channel, param_channel):
            if writing:
                raise RuntimeError(
                    "No fresh routing proof. Conflicting feedback on KEYS or PARAM. No parameters sent."
                )
            conflict = True
            proof.clear()
        if len(raw) == 3:
            status, cc, value = raw
            if status == 0xAF + channel and cc == 43:
                released = at if value == 0 else None
            complete = _mixer_burst(seen, at, raw, param_channel)
            if (
                not conflict
                and complete
                and released is not None
                and at - max(seen.values()) <= 5
                and at - released <= 0.6
            ):
                proof.update(
                    parameter_channel=param_channel,
                    keys_channel=channel,
                    feedback_ccs=sorted(seen),
                    shift_released_at=released,
                )
        yield at, raw, delta
        if proof and stop_early:
            return


def observe(
    seconds=5, *, channel=1, param_channel=16, source=None, output=None, until_paired=False
):
    channels(channel, param_channel)
    number(seconds, 0.1, 360, "seconds")
    if source is not None:
        if output is not None or until_paired:
            raise ValueError("Replay cannot create a live witness")
        return {
            "source": str(source),
            "live": False,
            **collect(_rows(source), channel, param_channel),
        }
    proof = {}
    dest = local(output, writing=True) if output is not None else nullcontext()
    with dest as file, device.connection() as (inp, out):
        if not out.op1r or out.op1r.get("version") != 84:
            raise ValueError("Expected live op1r 84")
        print(
            "Ready for OP-1 feedback. Toggle FEEDBACK off, then on and release Shift.",
            file=sys.stderr,
            flush=True,
        )
        start = datetime.now(UTC)
        stream = _witness(
            device.listen(inp, seconds), channel, param_channel, proof, stop_early=until_paired
        )
        data = collect(stream, channel, param_channel, keep=file is not None)
        elapsed = (datetime.now(UTC) - start).total_seconds()
        if file is not None:
            for row in data.pop("events"):
                file.write((json.dumps(row) + "\n").encode())
            data["event_log"] = str(output)
    return {
        "source": "op1r 84 MIDI input",
        "live": True,
        "started_utc": start.isoformat(),
        "seconds": elapsed,
        "channel_evidence": proof or None,
        **data,
    }


def verify_channel(inp, param_channel, channel=1):
    """Only the same live input used for the imminent send supplies evidence."""
    channels(channel, param_channel)
    print(
        f"Waiting 30s for PARAM CH {param_channel} and KEYS {channel}. On COM OP-1 toggle FEEDBACK off then on and release Shift.",
        file=sys.stderr,
        flush=True,
    )
    proof = {}
    for _ in _witness(
        device.listen(inp, 30), channel, param_channel, proof, stop_early=True, writing=True
    ):
        pass
    if not proof:
        raise RuntimeError(
            "No fresh pan/mute and Shift release feedback on the specified channels. No parameters sent."
        )
    return proof


def verify_keys(inp, channel, seconds=30):
    """A physical Help gesture (CC5) is distinct from all 77 parameter addresses."""
    number(channel, 1, 16, "KEYS channel", True)
    print(
        f"Waiting for KEYS CH {channel}. With FEEDBACK on, tap Help once without Shift on the confirmed page.",
        file=sys.stderr,
        flush=True,
    )
    down = None
    shift = False
    for at, raw, _ in device.listen(inp, seconds):
        if raw in ((device.START,), (device.CONTINUE,)):
            raise RuntimeError("Transport active. Physical Help verification cancelled.")
        if len(raw) != 3 or raw[0] != 0xAF + channel:
            continue
        if _role_hint(raw) == "parameters":
            raise RuntimeError("Parameter traffic on KEYS. Verify separate channels.")
        if raw[1] == 43:
            shift = raw[2] >= 64
            down = None
        elif raw[1:] == (5, 127) and not shift:
            down = at
        elif raw[1:] == (5, 0) and down is not None and 0 <= at - down <= 3:
            return {"keys_channel": channel, "physical_help_tap": True}
        elif raw[1] in KEYS:
            down = None
    raise RuntimeError("No fresh Help tap on the confirmed KEYS channel.")


def _quiet(inp, seconds):
    """Discard idle clocks only. A busy device or an unsolicited event stops setup."""
    for _, data, _ in device.listen(inp, seconds):
        if data != (device.CLOCK,):
            raise RuntimeError(
                "Unexpected MIDI activity. Check the panel and routing before setup."
            )


_SETUP_HELP_SECONDS = 90


def enable(
    *, channel, param_channel=None, param_off=False, send=False, op1r84=False, confirmed_com=False
):
    """One purpose-limited gesture. The operator establishes the COM page and channel routing.

    Injected events are suppressed by ccmap.c, so verification uses the subsequent
    parameter snapshot or an independent physical Help tap. This is never a write witness.
    """
    if any(type(flag) is not bool for flag in (param_off, send, op1r84, confirmed_com)):
        raise ValueError("Expected boolean confirmations")
    number(channel, 1, 16, "KEYS channel", True)
    if param_off != (param_channel is None):
        raise ValueError("Specify the current --param-channel or --param-off")
    if not param_off:
        channels(channel, param_channel)
    status = 0xAF + channel
    press, turn, release = (status, 43, 127), (status, 105, 4), (status, 43, 0)
    report = {
        "sent": False,
        "feedback_verified": False,
        "parameter_burst": False,
        "physical_help": False,
        "physical_shift_state": "unknown",
        "keys_channel_assumed": channel,
        "param_channel_assumed": param_channel,
        "requires": "Confirm COM > OP-1 is open, FEEDBACK off, KEYS and PARAM match, controls released, other MIDI routing idle, tape stopped, and audio, Album and MIDI recorders unarmed. A key can save pending sound edits. A wrong page or channel can edit a preset, move the playhead or start sequencer slots. FEEDBACK persists.",
        "packets": [bytes(m).hex(" ") for m in (press, turn, release)],
        "verification": f"Physical Help press and release within {_SETUP_HELP_SECONDS} s"
        if param_off
        else "Fresh pan and mute burst on the existing PARAM channel",
        "changes_channel": False,
    }
    if not send:
        return report
    if not (op1r84 and confirmed_com):
        raise ValueError("Requires --op1r84 and --confirmed-com. " + report["requires"])
    with device.progress(report), device.connection() as (inp, out):
        if not out.op1r or out.op1r.get("version") != 84:
            raise ValueError("Live op1r 84 identification required")
        report["build"] = out.op1r.get("label", "op1r 84")
        # op1r 84 bgsave.c queues pending slot changes after 1.5 s or a key
        # press. Leave time for earlier edits to settle before touching Shift.
        _quiet(inp, 2.0)
        device.check_cancel()
        report.update(
            shift_release_sent=False,
            turn_sent=False,
            recovery="Inspect Shift and FEEDBACK on the panel. Release Shift physically if needed. No automatic retry.",
        )
        rows = []

        def read_burst(seconds):
            for _, raw, delta in device.listen(inp, seconds):
                if raw == (device.CLOCK,):
                    continue
                if (
                    param_off
                    or len(raw) != 3
                    or raw[0] != 0xAF + param_channel
                    or raw[1] not in PARAMETERS
                    or len(rows) >= 256
                ):
                    raise RuntimeError("Unexpected traffic after the turn. Check routing manually.")
                rows.append((time.monotonic() - started, raw, delta))

        try:
            out.send_message(press)
            report["sent"] = True
            _quiet(inp, 0.2)
            device.check_cancel()
            out.send_message(turn)
            report["turn_sent"] = True
            # Listen while Shift is held so early and late CC arrivals keep
            # their actual spacing. Injected keys must not serve as proof.
            started = time.monotonic()
            read_burst(0.15)
        finally:
            out.send_message(release)
            report["shift_release_sent"] = True
        if param_off:
            print(
                f"Shift release sent. Check Shift is up. Listening for {_SETUP_HELP_SECONDS} seconds.",
                file=sys.stderr,
                flush=True,
            )
            verify_keys(inp, channel, seconds=_SETUP_HELP_SECONDS)
            report["physical_help"] = True
        else:
            read_burst(2)
            seen = {}
            report["observed"] = collect(rows, channel, param_channel)
            report["parameter_burst"] = any(
                _mixer_burst(seen, at, raw, param_channel) for at, raw, _ in rows
            )
            if not report["parameter_burst"]:
                raise RuntimeError(
                    "No complete pan and mute burst. FEEDBACK may already have changed. Inspect the panel without retrying."
                )
        report["feedback_verified"] = True
        report["verification_limit"] = (
            "Observed MIDI only. The setting may have been on already. Check Shift is released. No proof of channel settings after reboot, active page, current slot or tape arm. No later writes authorized."
        )
        report.pop("recovery")
    return report
