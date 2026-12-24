"""Find a possible KEYS channel from an idle op1r 84 USB input."""

from time import monotonic, sleep

import numpy as np

from . import capture, device, feedback, usb_audio
from .score import number

_RATE = 44100
# Full-scale units. Leave room for idle noise and a small shift after returning to Synth.
_NEAR = 0.0004
_STEP = 0.002


def _idle(block):
    if (
        not len(block)
        or not np.isfinite(block).all()
        or np.abs(block[:, :2]).max() >= 0.01
        or np.abs(block[:, 2:]).max() > 0.00001
    ):
        raise RuntimeError("Missing or non-idle USB input")


def _level(audio, start, previous=None, end=None):
    # Allow the mode change to settle. Require the entire plateau on both sides.
    first = round((start + 0.15) * _RATE)
    last = round((start + 0.32) * _RATE)
    if end is not None:
        last = round(end * _RATE)
    if last > len(audio) or last <= first:
        raise RuntimeError("Incomplete USB observation")
    begin = round(start * _RATE)
    _idle(audio[begin:last])
    main = audio[first:last, :2]
    level = main.mean(axis=0, dtype=np.float64)
    if np.abs(main - level).max() > _NEAR or main.std(axis=0, dtype=np.float64).max() > 0.00015:
        raise RuntimeError("Unstable USB input")
    # Only the short transition may differ from the two adjacent idle levels.
    if previous is None:
        if np.abs(level).max() >= 0.005:
            raise RuntimeError("Expected quiet initial USB levels")
        previous = level
    transition = audio[begin:first, :2]
    low, high = np.minimum(previous, level), np.maximum(previous, level)
    if np.any(transition < low - _NEAR) or np.any(transition > high + _NEAR):
        raise RuntimeError("Unexpected USB activity during mode change")
    return level


def _detect(audio, pairs):
    """Require a single stereo excursion with all other observations near the initial DC."""
    baseline = previous = _level(audio, 0, end=pairs[0][1])
    candidate = None
    for i, (channel, drum, synth) in enumerate(pairs):
        end = pairs[i + 1][1] if i + 1 < len(pairs) else len(audio) / _RATE
        level = _level(audio, drum, previous, synth)
        previous = _level(audio, synth, level, end)
        offset = np.abs(level - baseline)
        if np.abs(previous - baseline).max() > _NEAR:
            return None
        if offset.max() <= _NEAR:
            continue
        if candidate is not None or offset.min() < _STEP:
            return None
        candidate = channel
    return candidate


def _tap(out, channel, cc, report):
    # Finish each release and the Synth restoration even with cancellation pending.
    status = 0xAF + channel
    try:
        out.send_message((status, cc, 127))
        report["sent"] = True
        sleep(0.045)
    finally:
        out.send_message((status, cc, 0))
        sleep(0.045)


def locate(*, param_channel, send=False, op1r84=False, confirmed_idle=False):
    """Preview by default. A candidate never authorizes subsequent commands."""
    number(param_channel, 1, 16, "PARAM channel", True)
    if any(type(flag) is not bool for flag in (send, op1r84, confirmed_idle)):
        raise ValueError("Expected boolean confirmations")
    channels = [n for n in range(1, 17) if n != param_channel]
    report = {
        "status": "preview",
        "sent": False,
        "param_channel": param_channel,
        "channels": channels,
        "keys_channel_candidate": None,
        "requires": (
            "Start on Synth with PARAM confirmed, controls released, sequencers off, tape "
            "stopped, recorders unarmed and other routing idle. Mode keys can save pending edits."
        ),
        "method": "Tap Drum CC8 then Synth CC7 on each listed channel and compare idle USB L/R.",
        "limits": "Some instruments have no detectable offset. A candidate grants no permission.",
    }
    if not send:
        return report
    if not (op1r84 and confirmed_idle):
        raise ValueError("Requires --op1r84 and --confirmed-idle. " + report["requires"])

    audio = np.full((15 * _RATE, 6), np.nan, dtype="float32")
    pairs = []
    report["status"] = "incomplete"
    with device.progress(report), device.connection() as (inp, out):
        if not out.op1r or out.op1r.get("version") != 84:
            raise ValueError("Live op1r 84 identification required")
        feedback._quiet(inp, 0.6)

        def scan():
            begin = monotonic()
            feedback._quiet(inp, 0.6)
            previous = _level(audio, 0, end=0.5)
            for channel in channels:
                device.check_cancel()
                drum = monotonic() - begin
                if drum + 0.9 > len(audio) / _RATE:
                    raise RuntimeError("USB scan exceeded the capture window")
                # Do not press Synth if the Drum release itself failed.
                _tap(out, channel, 8, report)
                try:
                    feedback._quiet(inp, 0.33)
                    level = _level(audio, drum, previous)
                finally:
                    synth = monotonic() - begin
                    _tap(out, channel, 7, report)
                feedback._quiet(inp, 0.33)
                previous = _level(audio, synth, level)
                pairs.append((channel, drum, synth))

        with capture._driver() as sd:
            source = capture._select(None)
            target = usb_audio._target(sd)
            if (
                source["index"] != target["index"]
                or source["index"] in list(sd.default.device)
                or capture._select(None) != source
            ):
                raise ValueError("Expected a stable, non-default OP-1 USB endpoint")
            if capture._take(sd, source, _RATE, audio, scan):
                raise RuntimeError("USB input overflow")
        feedback._quiet(inp, 0.1)
        candidate = _detect(audio, pairs)
        report.update(
            status="candidate" if candidate is not None else "inconclusive",
            keys_channel_candidate=candidate,
        )
    return report
