import copy
from contextlib import contextmanager
from unittest.mock import Mock

import pytest

from op1 import automation, cli, clockmatch, device, remote, voicing
from op1.files import ROOT, read_json


def pair(monkeypatch, version=84):
    inp, out = Mock(), Mock()
    inp.get_message.return_value = None
    out.op1r = {"version": version, "label": f"op1r {version}"}

    @contextmanager
    def link():
        yield inp, out

    monkeypatch.setattr(device, "connection", link)
    monkeypatch.setattr(
        device,
        "listen",
        lambda *_: iter(
            [(0.001, (176, 5, 127), 0), (0.005, (176, 5, 0), 0)]
            + [(0.01, (191, c, 0), 0) for c in range(106, 114)]
            + [(0.1, (176, 43, 0), 0)]
        ),
    )
    monkeypatch.setattr(device, "wait_until", lambda when: None)
    return inp, out


def program():
    return read_json(ROOT / "examples/motion.json")


@pytest.mark.parametrize("action", ["input", "input_page", "midi_seq"])
def test_sensitive_panel_commands_require_intent_before_usb(action, monkeypatch):
    monkeypatch.setattr(device, "usb", Mock(side_effect=AssertionError("no discovery")))
    monkeypatch.setattr(device, "connection", Mock(side_effect=AssertionError("no ports")))
    preview = remote.remote(action, channel=2)
    assert not preview["sent"] and not preview["effect_verified"]
    assert preview["required_permissions"] == ["allow_panel_edit"]
    assert ("private song" if action == "midi_seq" else "sampler") in preview["caution"]
    for value in (False, 1, "true"):
        with pytest.raises(ValueError, match="allow-panel-edit"):
            remote.remote(action, channel=2, send=True, op1r84=True, allow_panel_edit=value)


@pytest.mark.parametrize("action", sorted(remote.WRITES))
def test_tape_writes_cannot_be_authorized_by_panel_permission(action, monkeypatch):
    monkeypatch.setattr(device, "usb", Mock(side_effect=AssertionError("no discovery")))
    monkeypatch.setattr(device, "connection", Mock(side_effect=AssertionError("no ports")))
    value = 1 if action == "record" else None
    preview = remote.remote(action, channel=2, value=value)
    assert preview["edits_tape"] and not preview["sent"]
    if action == "record":
        assert "audio to Tape" in preview["caution"]
    if action == "copy":
        assert "Lift then Drop" in preview["caution"]
    with pytest.raises(ValueError, match="allow-tape-edit"):
        remote.remote(action, value=value, send=True, op1r84=True, allow_panel_edit=True)


@pytest.mark.parametrize("action", ["input", "input_page", "midi_seq"])
def test_authorized_panel_gesture_matches_preview_on_fake_port(monkeypatch, action):
    _, out = pair(monkeypatch)
    monkeypatch.setattr(device, "usb", lambda: [{"audio_streaming": True}])
    preview = remote.remote(action, channel=2)
    result = remote.remote(action, channel=2, send=True, op1r84=True, allow_panel_edit=True)
    assert result["sent"] and not result["effect_verified"]
    assert result["caution"] == preview["caution"]
    assert [bytes(c.args[0]).hex(" ") for c in out.send_message.call_args_list] == preview[
        "packets"
    ]


def test_motion_schedule(monkeypatch):
    spec = program()
    before = copy.deepcopy(spec)
    events, _, n = automation.compile_lanes(spec, 1, 16)
    assert len(events) == n + 12 == 110
    assert events[0] == (0, (191, 12, 30))
    assert events[2] == (0, (144, 58, 30))
    assert all(x[1][0] in (191, 144, 128) for x in events)
    assert spec == before
    inp, out = pair(monkeypatch)

    def run(port, messages, duration, **kw):
        assert port is out
        assert [m for _, m in messages] == [m for _, m in events]
        assert duration == pytest.approx(480 / 84)
        return {"preview": True}

    monkeypatch.setattr(automation.perform, "_run", run)
    assert not automation.automate(spec)["sent"]
    report = automation.automate(
        spec, send=True, confirmed_channel=True, op1r84=True, allow_sound_edit=True
    )
    assert report["sent"] and not report["transport"] and not report["effect_verified"]
    inp.ignore_types.assert_called_once()


@pytest.mark.parametrize(
    "patch",
    [
        {"target": "record"},
        {"target": "play"},
        {"target": "mute"},
        {"points": [[1, 1], [1, 2]]},
        {"points": [[0, 1], [0.0003, 1]]},
        {"points": [[0, 1], [8, 2]]},
        {"points": [[0, 128]]},
        {"points": [[0, -1]]},
        {"points": [[True, 20]]},
        {"index": 8},
        {"target": "drum_target", "curve": "step", "points": [[0, 24]]},
    ],
)
def test_reject_invalid_automation(patch):
    spec = program()
    spec["lanes"][0].update(patch)
    with pytest.raises((ValueError, TypeError)):
        automation.automate(spec)


def test_mixed_permissions_and_duplicate_lanes(monkeypatch):
    spec = program()
    spec["lanes"].append({"target": "volume", "points": [[0, 42]]})
    monkeypatch.setattr(device, "connection", Mock(side_effect=AssertionError("no ports")))
    for flags in [
        {},
        {"op1r84": True},
        {"op1r84": True, "confirmed_channel": True, "allow_sound_edit": True},
        {"op1r84": True, "confirmed_channel": True, "allow_mix_edit": True},
    ]:
        with pytest.raises(ValueError):
            automation.automate(spec, send=True, **flags)
    with pytest.raises(ValueError):
        automation.automate(spec, channel=16)
    spec["lanes"] *= 2
    with pytest.raises(ValueError, match="Duplicate"):
        automation.automate(spec)


@pytest.mark.parametrize(
    "field,value", [("slot", 2), ("controls", [[0, "cc1", 2]]), ("sample", "demo.aif")]
)
def test_no_slot_change_or_unscoped_cc(field, value):
    spec = program()
    spec["part"][field] = value
    with pytest.raises(ValueError):
        automation.automate(spec)


def test_drum_target_state_change_requires_settling():
    spec = {
        "bpm": 120,
        "bars": 1,
        "lanes": [
            {"target": "drum_engine", "points": [[0, 21]]},
            {"target": "drum_target", "points": [[0, 2]]},
        ],
    }
    with pytest.raises(ValueError, match="50 ms"):
        automation.automate(spec)
    spec["lanes"][0]["points"] = [[0.125, 21]]
    assert automation.automate(spec)["parameter_events"] == 2


def test_parameter_flood_refused():
    spec = {
        "bpm": 120,
        "bars": 1,
        "lanes": [
            {"target": t, "index": i, "points": [[0, 42]]}
            for t in ("engine", "fx", "lfo")
            for i in (1, 2, 3)
        ],
    }
    with pytest.raises(ValueError, match="Too many"):
        automation.automate(spec)


def test_motion_and_tempo_require_expected_version(monkeypatch):
    _, out = pair(monkeypatch, 83)
    with pytest.raises(ValueError):
        automation.automate(
            program(), send=True, op1r84=True, confirmed_channel=True, allow_sound_edit=True
        )
    with pytest.raises(ValueError):
        clockmatch.match(81, send=True, op1r84=True, confirmed_tempo=True)
    out.send_message.assert_not_called()


def test_tempo_remeasures_each_step_and_stops(monkeypatch):
    _, out = pair(monkeypatch)
    assert clockmatch.match(84)["sent"] is False
    with pytest.raises(ValueError):
        clockmatch.match(84, send=True, op1r84=True)
    for start, want in [
        ([76, 77, 78], 2),
        ([80, 79, 78], 2),
        ([78.03], 0),
        ([76, 76], 1),
        ([76, 74], 1),
    ]:
        out.send_message.reset_mock()
        monkeypatch.setattr(clockmatch, "_read", Mock(side_effect=start))
        report = clockmatch.match(78, send=True, op1r84=True, confirmed_tempo=True)
        assert out.send_message.call_count == want
        assert report["matched"] == (abs(start[-1] - 78) < 0.15)
        assert all(
            c.args[0] == (176, 102, 1 if start[0] < 78 else 127)
            for c in out.send_message.call_args_list
        )
    monkeypatch.setattr(clockmatch, "_read", Mock(return_value=122))
    with pytest.raises(ValueError, match="Too far"):
        clockmatch.match(78, send=True, op1r84=True, confirmed_tempo=True)


def test_no_bad_clock_or_active_start(monkeypatch):
    _, out = pair(monkeypatch)
    for stats in [
        {"bpm": None},
        {"bpm": 76, "unstable_intervals": 3},
        {"bpm": 76, "unstable_intervals": 0},
    ]:
        monkeypatch.setattr(
            device, "observe", lambda *args, s=stats: {"clock": s, "other_status_counts": {"fa": 1}}
        )
        with pytest.raises(RuntimeError):
            clockmatch.match(78, send=True, op1r84=True, confirmed_tempo=True)
        out.send_message.assert_not_called()


def test_gated_remote_success(monkeypatch):
    _, out = pair(monkeypatch)
    monkeypatch.setattr(device, "usb", lambda: [{"audio_streaming": True}])
    r = remote.remote(
        "engine",
        index=3,
        value=24,
        channel=1,
        param_channel=16,
        op1r84=True,
        send=True,
        allow_sound_edit=True,
        confirmed_channel=True,
    )
    assert r["sent"] and not r["effect_verified"]
    out.send_message.assert_called_once_with((191, 14, 24))


def test_saved_slots_are_not_current(tmp_path):
    src = tmp_path / "src"
    (src / "synth" / "user").mkdir(parents=True)
    with pytest.raises(ValueError):
        voicing.slots(src)
    (src / "drum").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="symlink"):
        voicing.slots(src)


def test_cli_refuses_abbreviated_sends():
    for argv in [
        ["fm-scan", "new", "--sen"],
        ["camera", "--ca"],
        ["automate", "x", "--allow-sound-e"],
        ["usb-play", "x", "--s"],
        ["tempo-match", "84", "--con"],
    ]:
        with pytest.raises(SystemExit):
            cli._parser().parse_args(argv)


def test_clock_error_after_step_keeps_movement(monkeypatch):
    _, out = pair(monkeypatch)
    monkeypatch.setattr(clockmatch, "_read", Mock(side_effect=[76, RuntimeError("lost clock")]))
    with pytest.raises(RuntimeError, match="lost clock") as err:
        clockmatch.match(78, send=True, op1r84=True, confirmed_tempo=True)
    partial = device.failure(err.value)["partial"]
    assert partial["sent"] and partial["steps"] == [1]
    out.send_message.assert_called_once()


def test_automation_partial_and_no_routing(monkeypatch):
    _, out = pair(monkeypatch)
    out.send_at.side_effect = [None, OSError("lost port")]
    with pytest.raises(OSError, match="lost port") as err:
        automation.automate(
            program(), op1r84=True, confirmed_channel=True, send=True, allow_sound_edit=True
        )
    partial = device.failure(err.value)["partial"]
    assert partial["sent"] and partial["queued_parameters"] == partial["queued_messages"] == 1
    out.send_at.reset_mock()
    monkeypatch.setattr(device, "listen", lambda *_: iter([]))
    with pytest.raises(RuntimeError, match="No fresh") as err:
        automation.automate(
            program(), op1r84=True, confirmed_channel=True, send=True, allow_sound_edit=True
        )
    out.send_at.assert_not_called()
    assert not device.failure(err.value)["partial"]["sent"]


def test_no_encoder_if_keys_channel_unwitnessed(monkeypatch):
    _, out = pair(monkeypatch)
    monkeypatch.setattr(device, "usb", lambda: [{"audio_streaming": True}])
    monkeypatch.setattr(
        device, "listen", lambda *_: iter([(0.2, (191, 5, 127), 0), (0.34, (191, 5, 0), 0)])
    )
    for action in remote.ENCODERS:
        with pytest.raises(RuntimeError, match="Help tap"):
            remote.remote(action, value=-1, allow_panel_edit=True, send=True, op1r84=True)
    with pytest.raises(RuntimeError, match="Help tap"):
        clockmatch.match(78, send=True, op1r84=True, confirmed_tempo=True)
    out.send_message.assert_not_called()
