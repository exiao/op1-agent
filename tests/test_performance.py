from contextlib import contextmanager
from itertools import chain, repeat
from unittest.mock import Mock

import mido
import pytest

from op1 import cli, device, listen, perform, remote
from op1.files import local
from op1.score import PPQ, compile_score, export_midi


def simple(**updates):
    track = {"name": "keys", "kind": "synth", "notes": [[0, "C4", 1], [1, "C4", 1]]}
    return compile_score({"bars": 1, "bpm": 120, "tracks": [{**track, **updates}]})


class Input:
    def __init__(self, stream):
        self.source = iter(stream)

    def get_message(self):
        return [next(self.source)], 0


class Output:
    def __init__(self):
        self.events = []

    def send_message(self, data):
        self.events.append(tuple(data))


@pytest.mark.parametrize(
    "args",
    [
        ["note", "C4", "--sen"],
        ["tempo", "76", "--t", "--s"],
        ["remote", "record", "5", "--op", "--a", "--s"],
    ],
)
def test_protected_switches_need_full_names(args):
    with pytest.raises(SystemExit):
        cli._parser().parse_args(args)


def test_previews_cannot_open_a_port(monkeypatch):
    connect = Mock(side_effect=AssertionError("Unexpected hardware!"))
    monkeypatch.setattr(device, "connection", connect)
    assert not perform.play(simple(), sync="send", transport=True)["sent"]
    assert not perform.hit("drum", 1)["sent"]
    assert not perform.control("start")["sent"]
    assert not remote.remote("record", value=1)["sent"]
    connect.assert_not_called()


def test_no_matching_usb_no_performance(monkeypatch):
    target = {"vid_pid": "2367:0004", "bcd_device": "0242"}
    for wrong in ([], [target, target], [{**target, "vid_pid": "2367:1234"}]):
        monkeypatch.setattr(device, "usb", lambda records=wrong: records)
        with pytest.raises(RuntimeError, match="2367:0004"):
            perform.hit("synth", "C4", send=True)
    monkeypatch.setattr(device, "usb", lambda: [target])
    with pytest.raises(ValueError, match="blocked"):
        remote.remote("synth", value=3, send=True, op1r84=True)


def test_legacy_identity_and_clock_startup_burst():
    legacy = bytes.fromhex("f0 7e 00 06 02 00 20 76 00 00 00 00 00 00 00 00 f7")
    target = {"bcd_device": "0242"}
    assert device._matches(device.identity_reply(legacy), target)
    for invalid in (legacy[:-1], legacy.replace(b"\x76", b"\x77"), legacy[:-2] + b"\x01\xf7"):
        assert not device._matches(device.identity_reply(invalid), target)
    times = [0, 0, 0, 0, 0.01] + [i * 0.025 for i in range(1, 100)]
    assert device.clock_stats(times)["bpm"] == 100


def test_audio_failure_still_reports_midi(monkeypatch):
    import op1.capture

    monkeypatch.setattr(op1.capture, "inputs", Mock(side_effect=RuntimeError("audio offline")))
    monkeypatch.setattr(device, "usb", lambda: [{"vid_pid": "2367:0004", "bcd_device": "0242"}])
    monkeypatch.setattr(device.rtmidi, "MidiIn", Mock(return_value=object()))
    monkeypatch.setattr(device.rtmidi, "MidiOut", Mock(return_value=object()))
    monkeypatch.setattr(device, "ports", lambda _: ["OP-1"])

    @contextmanager
    def both(**kwargs):
        yield None, None

    monkeypatch.setattr(device, "connection", both)
    monkeypatch.setattr(device, "observe", lambda *_: {"identity": {"legacy_zero_fields": True}})
    report = device.status()
    assert report["midi_verified"] and "offline" in report["audio_note"]


def test_follow_does_not_play_after_stop_before_clock():
    sink = Output()
    result = perform._follow(Input([250, 252, 248]), sink, [(0, (144, 60, 70))], PPQ, True)
    assert result["stopped_early"] and not sink.events and result["elapsed"] == 0


def test_follow_actual_pulses_hold_gate_and_release_on_early_stop(monkeypatch):
    monkeypatch.setattr(perform.time, "monotonic", iter(i / 40 for i in range(50)).__next__)
    sink = Output()
    source = Input(chain([248, 248, 250], repeat(248, 25), [252]))
    report = perform._follow(source, sink, simple().tracks[0].messages(1), 4 * PPQ, True)
    assert sink.events == [(144, 60, 90), (128, 60, 0), (144, 60, 90), (128, 60, 0)]
    assert report["stopped_early"] and report["clock_intervals"] == 24
    assert report["startup_ticks_ignored"] == 0


def test_follow_discards_buffered_clocks_before_uncued_playback(monkeypatch):
    now = iter([0] + [i * 0.000004 for i in range(769)] + [i / 40 for i in range(1, 29)])
    monkeypatch.setattr(perform.time, "monotonic", now.__next__)
    sink = Output()
    report = perform._follow(Input(repeat(248)), sink, [(0, (144, 60, 45))], PPQ, False)
    assert report["startup_ticks_ignored"] == 771
    assert report["clock_intervals"] == 24 and report["elapsed"] == pytest.approx(0.625)
    assert sink.events == [(144, 60, 45), (128, 60, 0)]


def test_follow_stops_and_releases_on_mid_take_burst(monkeypatch):
    now = iter([0, 0, 0.1, 0.125, 0.1251, 0.1252, 0.1253])
    monkeypatch.setattr(perform.time, "monotonic", now.__next__)
    sink = Output()
    with pytest.raises(RuntimeError, match="burst"):
        perform._follow(Input(chain([250], repeat(248))), sink, [(0, (144, 60, 45))], PPQ, True)
    assert sink.events == [(144, 60, 45), (128, 60, 0)]


def test_reject_subpulse_follow_gate():
    score = simple(notes=[[0, "C#4", 0.01]])
    with pytest.raises(ValueError, match="short"):
        perform.play(score, sync="follow")
    assert perform.play(score, sync="local")["preview"]


def test_cleanup_attempts_every_release_even_after_one_fails():
    out = Output()

    def fail(packet):
        out.events.append(packet)
        if packet[0] == 128:
            raise OSError("lost port")

    out.send_message = fail
    with pytest.raises(RuntimeError, match="Stop"), perform.releases(out) as send:
        for message in [(250,), (144, 60, 90), (145, 71, 127), (225, 0, 0)]:
            send(message)
        raise KeyboardInterrupt
    assert out.events[-4:] == [(128, 60, 0), (129, 71, 0), (225, 0, 64), (252,)]


def test_interrupted_op1r_record_attempts_stop_even_if_release_failed(monkeypatch):
    monkeypatch.setattr(remote.time, "sleep", lambda _: None)
    out = Output()

    def fail(packet):
        out.events.append(packet)
        if packet[1:] == (39, 0):
            raise OSError("lost play release")

    out.send_message = fail
    with pytest.raises(RuntimeError, match="Stop"):
        remote._gesture(out, remote.plan("record", value=0.2), "record", 1)
    assert out.events[-3:] == [(176, 38, 0), (176, 40, 127), (176, 40, 0)]


def test_grid_and_midi_export_round_trip(tmp_path):
    score = simple(
        kind="drum",
        notes=[],
        pads={"1": "X... .... .... ....", "24": ".x.. .... .... ...."},
        loop=4,
        swing=60,
    )
    target = tmp_path / "drums.mid"
    export_midi(score, target)
    midi = mido.MidiFile(target)
    assert midi.length == pytest.approx(2)
    assert [(m.note, m.velocity) for m in midi.tracks[1] if m.type == "note_on"] == [
        (53, 115),
        (76, 87),
    ]
    spec = listen.from_midi(target, "drum")
    assert spec["tracks"][0]["notes"] == [[0, 1, 0.1, 115], [0.3, 24, 0.1, 87]]
    assert score.tracks[0].notes == compile_score(spec).tracks[0].notes


def test_midi_take_ends_held_notes_and_omits_sysex(tmp_path):
    path = tmp_path / "take.mid"
    stream = [(0, (240, 126, 127, 6, 1, 247), 0), (0.125, (0x91, 64, 90), 0.125)]
    with local(path, writing=True) as file:
        listen.collect(stream, 1, output=file, bpm=120)
    saved = mido.MidiFile(path)
    assert [
        (msg.type, msg.channel, msg.note, msg.time) for msg in saved.tracks[0] if not msg.is_meta
    ] == [("note_on", 1, 64, 240), ("note_off", 1, 64, 1680)]


def test_midi_preflight_before_opening_input(tmp_path, monkeypatch):
    opened = Mock(side_effect=AssertionError("port should stay closed"))
    monkeypatch.setattr(device, "input_port", opened)
    for name, tempo in [("bad.wav", 100), ("bad.mid", 0), ("absent/take.mid", 100)]:
        with pytest.raises((ValueError, OSError)):
            listen.capture(30, path=tmp_path / name, bpm=tempo)
    opened.assert_not_called()


def test_overlaps_and_multiple_parts_do_not_silently_merge():
    with pytest.raises(ValueError, match="Overlapping"):
        simple(notes=[[0, "C#4", 1], [0.5, "Db4", 1]])
    score = compile_score(
        {
            "bars": 1,
            "bpm": 75,
            "tracks": [
                {"name": "bass", "kind": "synth", "notes": [[0, 36, 1]]},
                {"name": "lead", "kind": "synth", "notes": [[0, 60, 1]]},
            ],
        }
    )
    with pytest.raises(ValueError, match="Choose one"):
        perform.play(score)


def test_midi_clock_with_batched_notes_uses_elapsed_time():
    # The CoreMIDI backend can give adjacent messages the same nonzero delta.
    stream = []
    for i in range(96):
        stream.append((i * 0.025, (248,), 0.025))
        if i % 6 == 0:
            stream.append((i * 0.025, (144, 60, 72), 0.025))
            stream.append((i * 0.025, (144, 67, 72), 0.025))
    assert listen.collect(stream, 2.4)["clock"]["bpm"] == 100


def test_six_minute_score_needs_extra_time_for_recording(tmp_path, monkeypatch):
    score = compile_score(
        {
            "bpm": 60,
            "bars": 90,
            "tracks": [{"name": "keys", "kind": "synth", "notes": [[359, "C4", 1]]}],
        }
    )
    monkeypatch.setattr(
        device, "connection", Mock(side_effect=AssertionError("Should fail before MIDI"))
    )
    with pytest.raises(ValueError, match="preroll"):
        perform.play(score, send=True, take=tmp_path / "too-long.wav")


def test_ready_cue_only_after_connection_and_no_preview(monkeypatch):
    events = []

    @contextmanager
    def connect():
        events.append("opened")
        yield Input([250, 252]), Output()

    monkeypatch.setattr(device, "connection", connect)

    def ready():
        events.append("ready")

    for send in (False, True):
        result = perform.play(simple(), sync="follow", wait_start=True, send=send, on_ready=ready)
        assert not result["sent"]
        assert events == (["opened", "ready"] if send else [])


def test_failure_while_following_reports_dispatched_packets_and_releases(monkeypatch):
    monkeypatch.setattr(perform.time, "monotonic", iter(i / 40 for i in range(20)).__next__)

    class LostClock:
        ticks = 0

        def get_message(self):
            self.ticks += 1
            if self.ticks <= 4:
                return [248], 0
            raise RuntimeError("USB disconnected")

    sink = Output()

    @contextmanager
    def link():
        yield LostClock(), sink

    monkeypatch.setattr(device, "connection", link)
    with pytest.raises(RuntimeError, match="USB disconnected") as err:
        perform.play(simple(), send=True, sync="follow")
    assert sink.events == [(144, 60, 90), (128, 60, 0)]
    actual = device.failure(err.value)["partial"]
    assert actual["sent"] and actual["messages_sent"] == 1 and not actual["transport"]
