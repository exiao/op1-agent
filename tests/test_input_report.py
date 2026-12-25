"""Re-evaluate saved measurements without hardware or media."""

import json
from unittest.mock import Mock

import pytest

from op1 import capture, cli, device
from op1.input_report import compare


def report(level=None):
    def phase(active=False):
        skipped = active and level is not None
        match = active and not skipped
        strength = -0.97 if match else 0.06
        fit = {"r": strength, "lag_frames": 3200, "matching_quarters": [0, 2] if match else []}
        data = {
            "measured": not skipped,
            "frames_submitted": 0 if skipped else 44100,
            "settled_ac_rms": [level if skipped else 0.0001] * 2,
        }
        if skipped:
            data["skipped_for_signal"] = True
        else:
            data["channels"] = [fit, dict(fit)]
        return {"sent": not skipped, "return_check": data}

    return {
        "action": "input-check",
        "monitor_taps_submitted": 2,
        "sent": True,
        "param_confirmed": True,
        "keys_confirmed": True,
        "verified": False,
        "usb_monitor_contrast": False,
        "excerpt": {
            "source": "CONFIDENTIAL",
            "sample_rate": 44100,
            "level_db": -42,
            "output_peak": 0.005,
            "start": 0,
            "frames": 44100,
        },
        "passes": {"before": phase(), "alternate": phase(True), "after": phase()},
    }


def write(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(json.dumps(data))
    return path


@pytest.fixture
def checks(tmp_path, monkeypatch):
    for mod, key in ((device, "connection"), (capture, "_driver")):
        monkeypatch.setattr(mod, key, Mock(side_effect=AssertionError("offline only")))
    return [
        write(tmp_path, name, report(level))
        for name, level in [("first.json", 0.06), ("middle.json", None), ("last.json", 0.059)]
    ]


def test_comparison_distinguishes_display_and_waveform(checks):
    args = ["input-report", *map(str, checks)]
    result = cli.run(cli._parser().parse_args(args))
    assert result["return_to_initial_source_consistent"] and not result["fm_signal_supported"]
    assert result["usb_return_supported"] and result["usb"]["lag_frames"] == [3200, 3200]
    assert result["initial"]["matches"] == ["weak", "skipped", "weak"]
    assert result["usb"]["matches"] == ["weak", "strong", "weak"]
    assert result["initial_to_final_monitor_delta_db"] == [-0.15, -0.15]
    assert not result["sent"] and not result["live"]
    assert "CONFIDENTIAL" not in json.dumps(result)
    result = cli.run(cli._parser().parse_args([*args, "--observed-fm"]))
    assert result["fm_signal_supported"] and result["source_readback"] is None
    assert result["frequency_readback"] is None


def test_amplitude_change_alone_never_proves_usb(tmp_path, checks):
    changes = report(0.04)
    changes["verified"] = changes["usb_monitor_contrast"] = True
    write(tmp_path, "middle.json", changes)
    result = compare(*checks, observed_fm=True)
    assert result["fm_signal_supported"] and not result["usb_return_supported"]
    assert not result["return_to_initial_source_consistent"]


@pytest.mark.parametrize(
    "kind", ["repeated", "partial", "no-release", "wrong-window", "nan", "bad-lag", "preview"]
)
def test_incomplete_or_incomparable_results_refused(tmp_path, checks, kind):
    changed = report()
    if kind == "repeated":
        changed = report(0.06)
    if kind == "partial":
        changed["passes"]["after"]["return_check"]["frames_submitted"] = 100
    if kind == "no-release":
        changed["monitor_taps_submitted"] = 1
    if kind == "wrong-window":
        changed["excerpt"]["start"] = 0.2
    if kind == "nan":
        changed["passes"]["alternate"]["return_check"]["settled_ac_rms"] = [float("nan"), 0]
    if kind == "bad-lag":
        changed["passes"]["before"]["return_check"]["channels"][0]["lag_frames"] = 50000
    if kind == "preview":
        changed["passes"] = {}
    write(tmp_path, "middle.json", changed)
    with pytest.raises(ValueError):
        compare(*checks)


def test_weaker_final_signal_leaves_restoration_open(tmp_path, checks):
    write(tmp_path, "last.json", report(0.012))
    result = compare(*checks, observed_fm=True)
    assert result["usb_return_supported"] and not result["return_to_initial_source_consistent"]
