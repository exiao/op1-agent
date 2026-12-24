"""Bounded op1r 84 operations after a confirmed setup, without replaying physical events.

The operator supplies the current PARAM channel and a known unmuted track. The
binary challenge is an actual unmute request, idempotent only under that assumption.
The subsequent Stop confirms the KEYS path. No authorization for arbitrary writes.
"""

import time
from statistics import median

from . import device, feedback, remote
from .score import number

ACTIONS = ("locate", "link", "snapshot", "tempo-test", "usb-out", "mute-test")
ROUTES = ("master", "pre", "post")
_REQUIRE = (
    "One original OP-1 on op1r 84 in normal mode. Tape, Album and MIDI SEQ stopped "
    "and unarmed, sequencer off, no held keys, unsaved edits or MIDI routing. Safe volume. "
    "Verify PARAM, FEEDBACK on and a currently unmuted track. The check sends an actual "
    "unmute for that track, then Tape and Stop. Start in Beat Match. No automatic retries."
)
_EFFECTS = {
    "link": "Verify normalized unmute and MIDI Stop. Ends on Tape.",
    "snapshot": "Cycle FEEDBACK on COM OP-1 to obtain a fresh parameter burst. Leave it on.",
    "tempo-test": "Check a two BPM change then restore. Tape speed may follow tempo.",
    "usb-out": "Change the persistent USB OUT mode. Verify using an active recording separately.",
    "mute-test": "Momentarily mute one known unmuted track. Restore and check its readback.",
}


def _receive(inp, seconds, *, cleanup=False):
    # Restoration readback has to work even after the user has interrupted the operation.
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not cleanup:
            device.check_cancel()
        event = inp.get_message()
        if event is None:
            time.sleep(0.001)
        elif tuple(event[0]) != (device.CLOCK,):
            yield tuple(event[0])


def _expect(inp, seconds, expected, report, *, cleanup=False, pending=None):
    rows = []
    for row in _receive(inp, seconds, cleanup=cleanup):
        rows.append(row)
        if pending is not None and rows == [pending]:
            continue
        if row != expected or len(rows) > 1 + int(pending is not None and rows[0] == pending):
            break
    report["replies"].extend(rows)
    if rows != [expected] and not (pending is not None and rows == [pending, expected]):
        raise RuntimeError(
            f"Expected {expected}, received {rows}. Stop and inspect routing before any more changes."
        )


def _button(inp, out, report, action):
    ch = report["channel"]
    if action == "t2":
        # Only on the clock page. Pressing twice would close USB OUT.
        packets = [((175 + ch, 12, 127), 0.08), ((175 + ch, 12, 0), 0.08)]
    elif action in ("tape", "stop", "tempo", "clock", "com_op1"):
        packets = remote.plan(action, channel=ch)
    else:
        raise ValueError("Unsupported panel button")
    device.check_cancel()
    report["steps"].append(action)
    remote._gesture(out, packets, action, ch)
    if action == "stop":
        _expect(inp, 0.36, (device.STOP,), report)
    else:
        feedback._quiet(inp, 0.4)


def _mute_packet(report, value):
    ((msg, _),) = remote.plan(
        "mute",
        index=report["unmuted_track"],
        channel=report["channel"],
        param_channel=report["param_channel"],
        value=value,
    )
    return msg


def _link(inp, out, report):
    """A mute value of 1 is below the threshold. op1r normalizes to 0 on return."""
    feedback._quiet(inp, 1.6)
    device.check_cancel()
    msg = _mute_packet(report, 1)
    report.update(sent=True)
    report["steps"].append("verify unmute")
    out.send_message(msg)
    _expect(inp, 0.4, (*msg[:2], 0), report)
    report["param_confirmed"] = True
    _button(inp, out, report, "tape")
    _button(inp, out, report, "stop")
    report["keys_confirmed"] = True


def _mute_test(inp, out, report):
    down, up = _mute_packet(report, 64), _mute_packet(report, 1)
    device.check_cancel()
    report["steps"].append("mute")
    report["recovery"] = "Mute state uncertain. Inspect that track. Do not replay."
    try:
        out.send_message(down)
        _expect(inp, 0.70, (*down[:2], 127), report)
    finally:
        out.send_message(up)
        report["steps"].append("unmute")
        # A cancellation may leave the initial mute reply in the receive queue.
        # Accept it once before the mandatory restoration reply, never after.
        _expect(inp, 0.33, (*up[:2], 0), report, cleanup=True, pending=(*down[:2], 127))
        report["restored"] = True
        report.pop("recovery", None)
    report["verified"] = True


def _snapshot(inp, out, report):
    # Anchor on Tape before entering COM. Shift and orange can change parameters
    # on a synth screen. No changes to KEYS, PARAM or the base MIDI channel.
    _button(inp, out, report, "com_op1")
    status = 175 + report["channel"]
    pc = 175 + report["param_channel"]
    rows = []

    def collect(span):
        for raw in _receive(inp, span, cleanup=True):
            if (
                len(raw) != 3
                or raw[0] != pc
                or raw[1] not in feedback.PARAMETERS
                or len(rows) >= 128
            ):
                raise RuntimeError("Unexpected traffic during the refresh. Check FEEDBACK.")
            rows.append((time.monotonic() - origin, raw, 0))

    report["recovery"] = "Check Shift release and FEEDBACK. No automatic retry."
    device.check_cancel()
    changing = False
    try:
        out.send_message((status, 43, 127))
        feedback._quiet(inp, 0.24)
        device.check_cancel()
        changing = True
        report["steps"].append("feedback off")
        for _ in range(2):
            out.send_message((status, 105, 127))
            feedback._quiet(inp, 0.15)
        feedback._quiet(inp, 0.17)
    finally:
        try:
            if changing:
                report["steps"].append("feedback on")
                origin = time.monotonic()
                for _ in range(2):
                    out.send_message((status, 105, 1))
                    time.sleep(0.10)
        finally:
            out.send_message((status, 43, 0))
            report["shift_release_sent"] = True
    collect(0.55)
    report["readback"] = feedback.collect(rows, report["channel"], report["param_channel"])
    report["replies"].extend(msg for _, msg, _ in rows)
    seen = set()
    for _, (_, cc, value), _ in rows:
        if cc in seen or 110 <= cc <= 113 and value not in (0, 127):
            raise RuntimeError("Ambiguous feedback. Check for overlapping gestures.")
        seen.add(cc)
    if not set(range(102, 119)) <= seen or rows[-1][0] - rows[0][0] > 0.5:
        raise RuntimeError("No complete mixer burst after refresh. Check FEEDBACK.")
    report["verified"] = True
    report.pop("recovery", None)


def _steady(times):
    """Compare full-beat intervals with the overall rate. Short USB batches can distort single ticks."""
    stat = device.clock_stats(times)
    if stat.get("bpm") is None:
        return stat
    usable = times[stat["startup_ticks_ignored"] :]
    beats = [60 / (b - a) for a, b in zip(usable, usable[24:]) if b > a]
    if len(beats) >= 10:
        estimate = median(beats)
        stat["beat_median_bpm"] = round(estimate, 3)
        stat["consistent"] = (
            abs(stat["bpm"] - estimate) <= 0.10
            and stat["unstable_intervals"] <= len(usable) * 0.05
            and sum(abs(rate - estimate) < 0.25 for rate in beats) >= 0.85 * len(beats)
        )
    return stat


def _clock(inp, report, *, cleanup=False):
    for _ in range(3):
        times = []
        started = time.monotonic()
        while time.monotonic() - started < 3.3:
            if not cleanup:
                device.check_cancel()
            item = inp.get_message()
            if item is None:
                time.sleep(0.0007)
            elif tuple(item[0]) == (device.CLOCK,):
                times.append(time.monotonic() - started)
            else:
                raise RuntimeError("Unexpected MIDI while measuring tempo. No further steps.")
        stat = _steady(times)
        report.setdefault("measurements", []).append(stat)
        if stat.get("consistent"):
            return stat["beat_median_bpm"]
    raise RuntimeError("No stable master clock. Check Beat Match.")


def _blue(inp, out, report, n, *, cleanup=False):
    ((packet, _),) = remote.plan("blue", value=n, channel=report["channel"])
    if not cleanup:
        device.check_cancel()
    report["steps"].append(f"blue {n:+}")
    out.send_message(packet)
    for raw in _receive(inp, 0.26, cleanup=cleanup):
        report["replies"].append(raw)
        raise RuntimeError("Unexpected response to encoder. Check the current page.")


def _tempo_test(inp, out, report):
    _button(inp, out, report, "tempo")
    before = _clock(inp, report)
    if abs(round(before) - before) > 0.10 or not 40 <= round(before) <= 218:
        raise RuntimeError("Need a steady whole BPM between 40 and 218.")
    report["recovery"] = f"Inspect TEMPO. Starting clock was {before} BPM."
    # One tick produced no measurable change on the original. Once submitted,
    # complete the measurement and verified reversal even on cooperative cancel.
    device.check_cancel()
    _blue(inp, out, report, 2, cleanup=True)
    mid = _clock(inp, report, cleanup=True)
    if abs(mid - before - 2) > 0.15:
        raise RuntimeError("Expected a two BPM increase. No more turns.")
    _blue(inp, out, report, -2, cleanup=True)
    after = _clock(inp, report, cleanup=True)
    report["clock_bpm"] = [before, mid, after]
    if abs(after - before) > 0.15:
        raise RuntimeError("Starting tempo was not confirmed after reversal.")
    report.update(restored=True, verified=True)
    report.pop("recovery", None)


def _usb_out(inp, out, report):
    _button(inp, out, report, "clock")
    _button(inp, out, report, "t2")
    report["recovery"] = "Verify USB OUT on the device before another change."
    # Blue saturates at MASTER. Two unit turns only reached PRE from POST
    # on the test unit. Use full turns and never move green or white.
    for n in [-2, -2, -2] + [2] * ROUTES.index(report["mode"]):
        _blue(inp, out, report, n)
    report.pop("recovery", None)
    report["verification"] = "Request sent. Confirm with known tape audio on USB inputs 3–6."


def check(
    action,
    *,
    param_channel,
    channel=None,
    unmuted_track=None,
    mode=None,
    send=False,
    op1r84=False,
    confirmed_idle=False,
):
    if action not in ACTIONS or any(type(f) is not bool for f in (send, op1r84, confirmed_idle)):
        raise ValueError("Invalid hands-free request")
    number(param_channel, 1, 16, "PARAM channel", True)
    if send and not (op1r84 and confirmed_idle):
        raise ValueError("Live use requires --op1r84 --confirmed-idle. " + _REQUIRE)
    if action == "locate":
        if (channel, unmuted_track, mode) != (None, None, None):
            raise ValueError("Locate takes only --param-channel and live confirmations")
        from .locator import locate

        return locate(
            param_channel=param_channel, send=send, op1r84=op1r84, confirmed_idle=confirmed_idle
        )
    feedback.channels(channel, param_channel)
    number(unmuted_track, 1, 4, "Known unmuted track", True)
    if (action == "usb-out" and mode not in ROUTES) or (action != "usb-out" and mode is not None):
        raise ValueError("Only usb-out requires --mode master, pre or post")
    report = {
        "action": action,
        "channel": channel,
        "param_channel": param_channel,
        "unmuted_track": unmuted_track,
        "mode": mode,
        "sent": False,
        "verified": False,
        "param_confirmed": False,
        "keys_confirmed": False,
        "requires": _REQUIRE,
        "effect": _EFFECTS[action],
        "steps": [],
        "replies": [],
    }
    if not send:
        return report
    with device.progress(report), device.connection() as (inp, out):
        if not out.op1r or out.op1r.get("version") != 84:
            raise ValueError("Hands-free controls require a live op1r 84 IDENT reply")
        _link(inp, out, report)
        if action == "link":
            report["verified"] = True
        else:
            {
                "snapshot": _snapshot,
                "mute-test": _mute_test,
                "tempo-test": _tempo_test,
                "usb-out": _usb_out,
            }[action](inp, out, report)
        device.check_cancel()
    return report
