"""Adjust the OP-1 master clock with bounded single steps and measured readback."""

import time

from . import device, remote
from .score import number


def _read(inp):
    # Ignore startup bursts and any pulses queued while the knob settled.
    for _ in range(4096):
        msg = inp.get_message()
        if not msg:
            break
        if tuple(msg[0]) in ((device.START,), (device.CONTINUE,)):
            raise RuntimeError("Transport start seen. No further tempo changes.")
    else:
        raise RuntimeError("MIDI queue is full. No further tempo steps.")
    result = device.observe(inp, 2.5)
    clock = result["clock"]
    if (
        clock.get("bpm") is None
        or clock["unstable_intervals"]
        or any(key in result["other_status_counts"] for key in ("fa", "fb"))
    ):
        raise RuntimeError(
            "Stopped adjusting. Need a steady OP-1 master clock and no transport start. Check the tempo page."
        )
    return clock["bpm"]


def match(bpm, *, channel=1, limit=8, send=False, op1r84=False, confirmed_tempo=False):
    number(bpm, 20, 220, "target bpm", True)
    number(limit, 1, 32, "max steps", True)
    number(channel, 1, 16, "keys channel", True)
    report = {
        "sent": False,
        "target": bpm,
        "limit": limit,
        "clock_bpm": [],
        "steps": [],
        "requires": "Display TEMPO in BEAT MATCH, stopped and unarmed. Confirm safe level, KEYS channel separate from PARAM, and permission to change internal tempo. Tape speed can be linked. No rollback or proof after reboot.",
    }
    if send is False:
        return report
    if send is not True or op1r84 is not True or confirmed_tempo is not True:
        raise ValueError("Confirm --op1r84 and --confirmed-tempo. " + report["requires"])
    with device.progress(report), device.connection() as (inp, out):
        if not out.op1r or out.op1r["version"] != 84:
            raise ValueError("Live op1r 84 required")
        from .feedback import verify_keys

        report["keys_evidence"] = verify_keys(inp, channel)
        current = _read(inp)
        report["clock_bpm"].append(current)
        if abs(current - bpm) > limit + 0.15:
            raise ValueError("Too far from measured clock for the chosen step limit")
        while len(report["steps"]) < limit and abs(current - bpm) > 0.15:
            change = 1 if bpm > current else -1
            if report["steps"] and report["steps"][-1] != change:
                break
            ((packet, _),) = remote.plan("blue", value=change, channel=channel)
            device.check_cancel()
            out.send_message(packet)
            report["steps"].append(change)
            report["sent"] = True
            device.wait_until(time.monotonic() + 0.22)
            after = _read(inp)
            report["clock_bpm"].append(after)
            if not 0.45 <= (after - current) * change <= 1.55:
                report["stopped_reason"] = (
                    "Unexpected motion. Check page, clock and channel manually."
                )
                break
            current = after
        report["matched"] = abs(report["clock_bpm"][-1] - bpm) <= 0.15
    return report
