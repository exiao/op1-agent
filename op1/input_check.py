"""Short input monitor comparison for op1r 84. No source selection or tuning."""

import time
from contextlib import contextmanager, suppress

from . import capture, device, handsfree, usb_audio, usb_return


@contextmanager
def _alternate(out, report):
    # Input is a toggle. Never retry a press with ambiguous delivery.
    status = 175 + report["channel"]

    def tap():
        down = False
        try:
            out.send_message((status, 48, 127))
            down = True
            time.sleep(0.075)
        finally:
            try:
                out.send_message((status, 48, 0))
            except BaseException:
                # A release is idempotent. Never replay an uncertain press.
                with suppress(Exception):
                    out.send_message((status, 48, 0))
                raise
            if down:
                report["monitor_taps_submitted"] += 1

    device.check_cancel()
    report["recovery"] = (
        "Input may have changed. Inspect monitoring before any other change. Never repeat blindly."
    )
    report["monitor_taps_submitted"] = 0
    try:
        tap()
        device.check_cancel()
        yield
    finally:
        if report["monitor_taps_submitted"] == 1:
            # Give a release time to reach the panel even on an early abort.
            try:
                time.sleep(0.06)
            finally:
                tap()
            time.sleep(0.17)


def _interpret(report):
    a, b, c = [report["passes"][name]["return_check"] for name in ("before", "alternate", "after")]

    def strong(p):
        return p.get("measured") and usb_return.strength(p["channels"]) == "strong"

    def low(p):
        return p.get("measured") and all(f is None or abs(f["r"]) < 0.2 for f in p["channels"])

    base, other, end = [[max(level, 1e-6) for level in x["settled_ac_rms"]] for x in (a, b, c)]
    similar = all(max(x, y) <= 2 * min(x, y) for x, y in zip(base, end, strict=True))
    signal_change = similar and all(
        y >= max(0.00035, 4 * max(x, z)) for x, y, z in zip(base, other, end, strict=True)
    )
    positive = similar and (
        (low(a) and strong(b) and low(c)) or (strong(a) and low(b) and strong(c))
    )
    report.update(
        usb_monitor_contrast=bool(positive),
        level_contrast=signal_change,
        baseline_level_returned=similar,
        selector_readback=None,
        fm_verified=False,
        monitor_state_readback=None,
    )
    if positive:
        report["result"] = "The known USB waveform followed the monitor change."
    elif signal_change:
        report["result"] = "A different input level was measured. The signal source is unknown."
    else:
        report["result"] = "No conclusive monitor contrast. The source is unknown."
    report["recovery"] = (
        "Both taps were submitted. The starting levels returned, but USB cannot confirm the switch position."
        if similar
        else "The starting levels did not return. Check monitoring before any more changes."
    )


def check(
    source,
    *,
    channel,
    param_channel,
    unmuted_track,
    start=0,
    seconds=1.1,
    send=False,
    op1r84=False,
    confirmed_idle=False,
    allow_monitor=False,
):
    flags = (send, op1r84, confirmed_idle, allow_monitor)
    if not all(type(f) is bool for f in flags):
        raise ValueError("Expected boolean monitor confirmations")
    if send and not all(flags):
        raise ValueError(
            "Require --confirmed-idle --allow-monitor --op1r84 for the live comparison"
        )
    report = handsfree.check(
        "link", channel=channel, param_channel=param_channel, unmuted_track=unmuted_track
    )
    audio, preview = usb_audio.prepare(source, start, seconds, -42, True)
    usb_audio.validate_levels(preview["levels"])
    report.update(
        action="input-check",
        effect="Verify a known unmute and Tape/Stop. Compare the current monitor, toggle Input twice, and finish on Tape. This may briefly monitor the mic or radio. No source or tuning turns.",
        excerpt={
            k: preview[k]
            for k in ("start", "duration", "frames", "sample_rate", "level_db", "output_peak")
        },
        passes={},
        audio_saved=False,
        selector_readback=None,
        fm_verified=False,
        monitor_state_readback=None,
        monitor_restoration_verified=False,
        usb_monitor_contrast=False,
    )
    if not send:
        return report
    with device.progress(report), capture._driver() as sd:
        target = usb_audio._target(sd)
        if target["index"] in list(sd.default.device):
            raise RuntimeError("Use a dedicated OP-1 outside the system default audio route")
        with device.connection() as (inp, out):
            if not out.op1r or out.op1r.get("version") != 84:
                raise ValueError("Require a live op1r 84 reply")
            handsfree._link(inp, out, report)
            device.ignore_clock(inp)
            for stage in ("before", "alternate", "after"):
                result = {"sent": False, "return_check": usb_return.preview(audio, -42)}
                report["passes"][stage] = result
                mode = _alternate(out, report) if stage == "alternate" else None
                usb_return.measure(sd, target, inp, audio, result, alternate=mode)
            _interpret(report)
            report["verified"] = report["usb_monitor_contrast"]
    return report
