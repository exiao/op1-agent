from unittest.mock import Mock

import mido
import pytest

from op1 import cli, device, feedback, listen, remote
from op1.files import local


def stream(*rows):
    for i, raw in enumerate(rows):
        yield i / 100, raw, 0


def test_overlap_and_last_seen():
    events = stream(
        (0xB0, 102, 127),
        (0xBF, 102, 127),
        (0xBF, 110, 64),
        (0xBF, 85, 24),
        (0xBF, 37, 1),
        (0xF2, 1, 1),
        (250,),
        (252,),
    )
    r = feedback.collect(events)
    assert r["recent"][0]["detents"] == -1
    assert r["last_parameters"]["volume.1"]["value"] == 127
    assert r["last_parameters"]["mute.1"]["muted"] is True
    assert r["last_parameters"]["scene.1"]["scene_number"] == 4
    assert r["last_parameters"]["drum_target.1"]["pad"] == 2
    assert r["last_position_event"]["sixteenths"] == 129
    assert r["last_transport_event"]["message"] == "stop" and "tape_arm" in r["unknown"]
    with pytest.raises(ValueError, match="different"):
        feedback.collect([], 1, 1)


def test_input_and_recorder_state_never_inferred_from_control_events():
    events = [
        (0.01, (177, 48, 127), 0),
        (0.02, (177, 48, 0), 0),
        (0.03, (191, 118, 42), 0),
        (0.04, (252,), 0),
    ]
    report = feedback.collect(events, channel=2, param_channel=16)
    assert report["recent"][0]["key"] == "input"
    assert report["recent"][2]["target"] == "tape_level"
    assert report["last_transport_event"]["message"] == "stop"
    assert {
        "input_source",
        "input_monitor_enabled",
        "fm_station",
        "album_arm",
        "tape_arm",
        "midi_seq_arm",
    } <= set(report["unknown"])


def test_stale_after_slot_and_hidden_targets():
    missing = feedback.collect([])
    assert missing["last_parameters"] == {} and missing["last_transport_event"] is None
    report = feedback.collect(
        stream((0xBF, 12, 21), (0xBF, 40, 90), (0xB0, 50, 127), (0xB0, 50, 0), (0xBF, 12, 29))
    )
    assert report["last_parameters"]["fx.1"]["invalidated_by_observed_event"]
    assert not report["last_parameters"]["engine.1"]["invalidated_by_observed_event"]
    assert report["recent"][2]["key"] == "slot1"
    assert "active_slot" in report["unknown"]


def test_all_cc_routes_and_gate_before_hardware(monkeypatch):
    assert len(feedback.PARAMETERS) == 77
    monkeypatch.setattr(device, "usb", Mock(side_effect=AssertionError("no hardware access")))
    for cc, (name, index) in feedback.PARAMETERS.items():
        params = {"index": index, "value": 12, "param_channel": 16}
        ((data, _),) = remote.plan(name, **params)
        item = feedback.describe(data, 1, 16)
        assert (item["target"], item["index"], item["cc"]) == (name, index, cc)
        with pytest.raises(ValueError, match="--allow-"):
            remote.remote(name, send=True, op1r84=True, **params)
    for action in remote.WRITES | set(remote.ENCODERS):
        value = 1 if action in remote.ENCODERS or action == "record" else None
        with pytest.raises(ValueError, match="--allow-"):
            remote.remote(action, value=value, send=True, op1r84=True)
    for action in remote.PARAMS:
        if action in {"scene", "crossfade"}:
            assert set(remote.required_flags(action)) == {"allow_mix_edit", "allow_sound_edit"}
            continue
        assert remote.required_flags(action) == (
            ["allow_mix_edit"] if action in remote.MIXER else ["allow_sound_edit"]
        )


def test_capture_excludes_panel_commands(tmp_path):
    dest = tmp_path / "notes.mid"
    messages = [(0xB0, 38, 127), (0xB0, 39, 127), (0xBF, 12, 55), (0xB0, 2, 64), (0x90, 60, 80)]
    with local(dest, writing=True) as f:
        result = listen.collect(stream(*messages), 1, output=f)
    assert result["excluded_cc"] == 3
    assert [m.control for m in mido.MidiFile(dest).tracks[0] if m.type == "control_change"] == [2]


def test_replay_never_opens_device(tmp_path, monkeypatch):
    monkeypatch.setattr(device, "connection", Mock(side_effect=AssertionError("offline")))
    p = tmp_path / "feedback.jsonl"
    p.write_text("[0.12,[191,12,64]]\n[0.24,[176,7,127]]\n")
    result = cli.run(cli._parser().parse_args(["observe", "--source", str(p)]))
    assert result["last_parameters"]["engine.1"]["invalidated_by_observed_event"]
    assert not result["live"]
    for row in [
        "{}",
        '[0,"x"]',
        "[0,[]]",
        "[-1,[176,7,127]]",
        "[0,[999]]",
        "[0,[176,7,127]]\n[0,[176,7,127]]" + " " * 1500,
    ]:
        p.write_text(row)
        with pytest.raises((ValueError, TypeError)):
            feedback.observe(source=p)


def test_cc37_does_not_bind_previous_drum_params_to_new_pad():
    r = feedback.collect(stream((191, 33, 40), (191, 37, 1)))
    assert r["last_parameters"]["drum_engine.1"]["pad_context_uncertain"]
    r = feedback.collect(stream((191, 12, 40), (176, 103, 3)))
    assert r["last_parameters"]["engine.1"]["invalidated_by_observed_event"]


def test_no_feedback_wrong_control_duplicate_or_stale(monkeypatch):
    for cc, channel, delay in [(102, 16, 0.01), (106, 1, 0.01), (106, 16, 0.21)]:
        rows = [(idx * delay, (175 + channel, cc + idx, 0), 0) for idx in range(8)]
        monkeypatch.setattr(device, "listen", lambda *args, r=rows: iter(r))
        with pytest.raises(RuntimeError, match="No fresh"):
            feedback.verify_channel(None, 16)


@pytest.mark.parametrize("action", ["play", "home", "end", "previous_bar", "next_bar"])
def test_transport_needs_intent_before_connect(action, monkeypatch):
    monkeypatch.setattr(device, "usb", Mock(side_effect=AssertionError("offline only")))
    with pytest.raises(ValueError, match="allow-transport"):
        remote.remote(action, send=True, op1r84=True)


def test_misrouted_engine_cc_never_left_host(monkeypatch):
    monkeypatch.setattr(device, "usb", Mock(side_effect=AssertionError("offline only")))
    with pytest.raises(ValueError, match="confirmed-channel"):
        remote.remote(
            "engine",
            index=4,
            value=100,
            param_channel=2,
            allow_sound_edit=True,
            send=True,
            op1r84=True,
        )


@pytest.mark.parametrize("key", [(), ((176, 43, 127),), ((177, 43, 0),), ((176, 43, 0),)])
def test_pair_needs_release_on_independent_channel(monkeypatch, key):
    params = [(191, c, 0) for c in range(106, 114)]
    monkeypatch.setattr(device, "listen", lambda *_: stream(*params, *key))
    if key == ((176, 43, 0),):
        assert feedback.verify_channel(None, 16)["keys_channel"] == 1
    else:
        with pytest.raises(RuntimeError, match="No fresh"):
            feedback.verify_channel(None, 16)


def test_observe_does_not_use_a_log_as_permission(tmp_path):
    with pytest.raises(ValueError):
        feedback.observe(source=tmp_path / "log", until_paired=True)


def test_discovery_ignores_overlap_and_never_changes_channel_assumptions():
    # Unlabelled panel is using KEYS 4 and PARAM 13. These clues are historical only.
    evidence = feedback.collect(
        stream(
            (179, 5, 127), (179, 5, 0), (188, 106, 72), (188, 110, 127), (191, 43, 0), (176, 102, 3)
        )
    )
    hints = evidence["routing_hints"]
    assert hints["keys_candidates"] == [4] and hints["parameter_candidates"] == [13]
    assert hints["check_channels"] and not hints["overlap"]
    assert (evidence["channel"], evidence["param_channel"]) == (1, 16)
    assert not feedback.collect(stream((176, 43, 0), (191, 102, 88)))["routing_hints"][
        "check_channels"
    ]


def test_observed_conflicts_prevent_pairing_and_encoder_sends(monkeypatch):
    raw = [(176, 5, 127), (176, 5, 0), (176, 78, 80), (176, 5, 127), (176, 5, 0)]
    raw.extend((191, c, 0) for c in range(106, 114))
    raw.append((176, 43, 0))
    proof = {}
    report = feedback.collect(feedback._witness(stream(*raw), 1, 16, proof))
    assert report["routing_hints"]["overlap"] == [1] and not proof
    monkeypatch.setattr(device, "listen", lambda *_: stream(*raw))
    with pytest.raises(RuntimeError, match="Conflicting"):
        feedback.verify_channel(None, 16)
    monkeypatch.setattr(device, "listen", lambda *_: stream(*raw[2:]))
    with pytest.raises(RuntimeError, match="Parameter traffic"):
        feedback.verify_keys(None, 1)


@pytest.mark.parametrize(
    "raw",
    [
        ((176, 43, 127), (176, 5, 127), (176, 5, 0)),
        ((176, 5, 127), (176, 43, 127), (176, 5, 0)),
        ((176, 5, 127), (176, 9, 127), (176, 5, 0)),
    ],
)
def test_modified_or_interrupted_help_cannot_authorize_encoder(raw, monkeypatch):
    monkeypatch.setattr(device, "listen", lambda *_: stream(*raw))
    with pytest.raises(RuntimeError, match="No fresh"):
        feedback.verify_keys(None, 1)


def test_delayed_shift_is_visible_without_authorizing_a_write(monkeypatch):
    # Recorded setup behavior: a fast mixer dump and a later physical release.
    rows = [(i * 0.003, (191, 106 + i, 64 if i < 4 else 0), 0) for i in range(8)]
    rows.append((7.8, (176, 43, 0), 0))
    proof = {}
    r = feedback.collect(feedback._witness(rows, 1, 16, proof))
    assert r["readback"] == {
        "distinct_parameters": 8,
        "last_mixer_burst_seconds": 0.021,
        "last_shift_release_seconds": 7.8,
    }
    assert not proof
    monkeypatch.setattr(device, "listen", lambda *_: iter(rows))
    with pytest.raises(RuntimeError, match="No fresh"):
        feedback.verify_channel(None, 16)
    assert feedback.collect(rows[1:])["readback"]["last_mixer_burst_seconds"] is None
