"""Compare completed input checks offline. Never echo paths, raw packets or operator settings."""

from math import log10

from . import input_check, usb_return
from .files import read_json
from .score import number


def _require(condition):
    if not condition:
        raise ValueError("Expected a complete input-check report with consistent measurements")


def _validate_capture(result):
    _require(result["action"] == "input-check" and result["monitor_taps_submitted"] == 2)
    _require(all(result[k] is True for k in ("sent", "keys_confirmed", "param_confirmed")))
    excerpt = result["excerpt"]
    frames = number(excerpt["frames"], 22050, 88200, "frames", True)
    _require(excerpt["sample_rate"] == 44100 and excerpt["level_db"] == -42)
    number(excerpt["start"], 0, 1e12, "excerpt offset")
    number(excerpt["output_peak"], 1e-6, 0.008, "output peak")
    for step in ("before", "alternate", "after"):
        phase = result["passes"][step]
        r = phase["return_check"]
        _require(len(r["settled_ac_rms"]) == 2)
        for x in r["settled_ac_rms"]:
            number(x, 0, 1, "RMS")
        if r.get("skipped_for_signal") is True:
            _require(
                step == "alternate"
                and phase["sent"] is False
                and r["measured"] is False
                and r["frames_submitted"] == 0
            )
            continue
        _require(
            phase["sent"] is True and r["measured"] is True and r["frames_submitted"] == frames
        )
        _require(isinstance(r["channels"], list) and len(r["channels"]) == 2)
        for fit in r["channels"]:
            if fit is None:
                continue
            number(fit["r"], -1, 1, "correlation")
            number(fit["lag_frames"], 0, usb_return.MAX_LAG, "lag", True)
            parts = fit["matching_quarters"]
            _require(isinstance(parts, list) and len(parts) <= 4)
            for q in parts:
                number(q, 0, 3, "quarter", True)
            _require(parts == sorted(set(parts)))
    # Recompute contrast. Ignore summaries and flags from old checker versions.
    input_check._interpret(result)
    return tuple(excerpt[k] for k in ("start", "frames", "output_peak"))


def _levels(row):
    return [20 * log10(max(x, 1e-6)) for x in row["settled_ac_rms"]]


def _metrics(data):
    legs = [data["passes"][k]["return_check"] for k in ("before", "alternate", "after")]
    first, mid, last = map(_levels, legs)
    delta = [round(y - max(x, z), 2) for x, y, z in zip(first, mid, last, strict=True)]
    matches = [usb_return.strength(p["channels"]) if p["measured"] else "skipped" for p in legs]
    info = {
        "matches": matches,
        "monitor_rise_db": delta,
        "baseline_returned": data["baseline_level_returned"],
        "level_contrast": data["level_contrast"],
        "usb_monitor_contrast": data["usb_monitor_contrast"],
    }
    if data["usb_monitor_contrast"]:
        positive = legs[matches.index("strong")]["channels"]
        info["correlation"] = [round(ch["r"], 5) for ch in positive]
        info["lag_frames"] = [ch["lag_frames"] for ch in positive]
    return info, mid


def compare(initial, usb, restored, *, observed_fm=False):
    """Use measurements as evidence, never as authorization for another send."""
    data = [read_json(p) for p in (initial, usb, restored)]
    try:
        _require(type(observed_fm) is bool)
        refs = [_validate_capture(d) for d in data]
        if refs[0] != refs[1] or refs[1] != refs[2]:
            raise ValueError("Use the same excerpt and window for all three checks")
        if any(
            a["passes"] == b["passes"]
            for a, b in ((data[0], data[1]), (data[0], data[2]), (data[1], data[2]))
        ):
            raise ValueError("Use three independent input checks")
        (first, a), (test, _), (last, b) = map(_metrics, data)
    except (KeyError, IndexError, TypeError, OverflowError) as error:
        raise ValueError("Missing or invalid input-check measurements") from error
    distance = [y - x for x, y in zip(a, b, strict=True)]
    consistent = (
        first["level_contrast"]
        and last["level_contrast"]
        and test["usb_monitor_contrast"]
        and not first["usb_monitor_contrast"]
        and not last["usb_monitor_contrast"]
        and max(abs(v) for v in distance) <= 3
    )
    return {
        "live": False,
        "sent": False,
        "initial": first,
        "usb": test,
        "restored": last,
        "fm_label_observed_by_operator": observed_fm,
        "fm_signal_supported": observed_fm
        and first["level_contrast"]
        and not first["usb_monitor_contrast"],
        "usb_return_supported": test["usb_monitor_contrast"],
        "initial_to_final_monitor_delta_db": [round(v, 2) for v in distance],
        "return_to_initial_source_consistent": consistent,
        "source_readback": None,
        "frequency_readback": None,
        "limits": "A similar signal after switching back is supporting evidence only. The reports cannot identify the station, read the selector or guarantee that the same file was used.",
    }
