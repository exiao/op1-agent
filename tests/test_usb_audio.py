"""USB audition tests. Never import or initialize PortAudio."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
import soundfile as sf

from op1 import capture, device, usb_audio

SEND = {"send": True, "op1r84": True, "confirmed_usb": True}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(capture, "_driver", Mock(side_effect=AssertionError("audio access")))
    monkeypatch.setattr(device, "connection", Mock(side_effect=AssertionError("MIDI access")))


@pytest.fixture
def mix(tmp_path):
    path = tmp_path / "mix.wav"
    t = np.arange(4410) / 44100
    sf.write(
        path,
        np.column_stack([np.cos(440 * np.pi * t), 0.1 * np.cos(660 * np.pi * t)]),
        44100,
        subtype="FLOAT",
    )
    return path


def test_default_preview(mix):
    report = usb_audio.play(mix)
    assert report["sent"] is False
    assert report["duration"] == 0.1 and report["frames"] == 4410
    assert report["levels"][1]["peak"] == pytest.approx(0.1)
    assert report["output_peak"] == pytest.approx(10 ** (-24 / 20))
    assert "feedback" in report["routing"] and "unarmed" in report["routing"]


@pytest.mark.parametrize(
    "args",
    [
        {"send": True},
        {"send": True, "op1r84": True},
        {"send": True, "confirmed_usb": True},
        {**SEND, "send": 1},
        {**SEND, "confirmed_usb": "yes"},
        {"level_db": -11.9},
        {"level_db": float("nan")},
        {"level_db": True},
        {"seconds": 0},
        {"start": -1},
        {"start": 0.05, "seconds": 0.1},
        {"seconds": 361},
    ],
)
def test_bad_options_precede_hardware(mix, args):
    with pytest.raises(ValueError):
        usb_audio.play(mix, **args)


@pytest.mark.parametrize(
    "rate,channels,level",
    [(48000, 2, 0.1), (44100, 6, 0.1), (44100, 2, 1.01), (44100, 1, np.nan), (44100, 2, np.inf)],
)
def test_unsafe_file(mix, rate, channels, level):
    sf.write(mix, np.full((441, channels), level), rate, subtype="FLOAT")
    with pytest.raises(ValueError):
        usb_audio.play(mix)


@pytest.mark.parametrize("level", [0.0, 0.2])
def test_no_dc_only_send(mix, level):
    sf.write(mix, np.full(441, level), 44100)
    assert not usb_audio.play(mix)["levels"][0]["usable_signal"]
    with pytest.raises(ValueError, match="DC"):
        usb_audio.play(mix, **SEND)


@pytest.fixture
def usb(monkeypatch):
    class Stop(Exception):
        pass

    class Abort(Exception):
        pass

    target = {
        "name": "OP-1",
        "index": 7,
        "hostapi": 0,
        "max_input_channels": 6,
        "max_output_channels": 2,
        "default_samplerate": 44100,
    }
    stream = Mock(device=7, channels=2, samplerate=44100, active=True)
    out = SimpleNamespace(op1r={"version": 84})
    sd = SimpleNamespace(
        query_devices=Mock(return_value=[{"name": "MacBook Speakers"}, target]),
        query_hostapis=Mock(return_value={"name": "Core Audio"}),
        CoreAudioSettings=Mock(),
        OutputStream=Mock(return_value=stream),
        CallbackStop=Stop,
        CallbackAbort=Abort,
        target=target,
        stream=stream,
        inp=Mock(),
        out=out,
        blocks=[],
        status=0,
    )

    def start():
        args = sd.OutputStream.call_args.kwargs
        try:
            for _ in range(20):
                block = np.full((256, 2), np.nan, dtype="float32")
                sd.blocks.append(block)
                args["callback"](block, 256, None, sd.status)
        except (Stop, Abort):
            args["finished_callback"]()

    stream.start.side_effect = start
    monkeypatch.setattr(capture, "_driver", lambda: nullcontext(sd))
    monkeypatch.setattr(device, "connection", lambda: nullcontext((sd.inp, out)))
    return sd


def test_explicit_output_window_and_fades(mix, usb):
    usb.inp.ignore_types.side_effect = lambda **kwargs: usb.OutputStream.assert_not_called()
    report = usb_audio.play(mix, start=0.02, seconds=0.05, level_db=-12, **SEND)
    usb.inp.ignore_types.assert_called_once_with(sysex=True, timing=True, active_sense=True)
    assert report["sent"] and report["index"] == 7
    args = usb.OutputStream.call_args.kwargs
    assert (args["device"], args["channels"], args["samplerate"]) == (7, 2, 44100)
    usb.CoreAudioSettings.assert_called_once_with(
        change_device_parameters=False, fail_if_conversion_required=True
    )
    audio = np.concatenate(usb.blocks)
    assert np.abs(audio).max() <= 10 ** (-12 / 20)
    assert np.all(audio[0] == 0) and np.all(audio[2204:] == 0)
    expected = sf.read(mix)[0][882:3087] * 10 ** (-12 / 20)
    np.testing.assert_allclose(audio[220:1985], expected[220:-220], atol=1e-7)
    assert abs(audio[1, 0]) < abs(expected[1, 0]) / 100
    usb.stream.close.assert_called_once()


@pytest.mark.parametrize("suffix", ["aiff", "flac"])
def test_quiet_mono_stays_quiet(tmp_path, usb, suffix):
    path = tmp_path / f"mono.{suffix}"
    sf.write(path, np.tile([0.01, -0.01], 500), 44100)
    report = usb_audio.play(path, **SEND)
    assert 0 < report["output_peak"] < 0.001
    audio = np.concatenate(usb.blocks)
    np.testing.assert_array_equal(audio[:, 0], audio[:, 1])


@pytest.mark.parametrize(
    "change",
    [
        {"name": "OP-1 Field"},
        {"name": "Virtual OP-1"},
        {"max_input_channels": 2},
        {"max_output_channels": 1},
        {"default_samplerate": 48000},
        {"index": -1},
        {"index": None},
    ],
)
def test_wrong_target(mix, usb, change):
    usb.target.update(change)
    with pytest.raises(ValueError):
        usb_audio.play(mix, **SEND)
    usb.OutputStream.assert_not_called()


@pytest.mark.parametrize("case", ["extra input", "extra output", "backend", "stock", "version"])
def test_ambiguous_or_unverified(mix, usb, case):
    if case.startswith("extra"):
        duplicate = dict(usb.target, index=8)
        duplicate["max_input_channels" if case == "extra output" else "max_output_channels"] = 0
        usb.query_devices.return_value.append(duplicate)
    elif case == "backend":
        usb.query_hostapis.return_value = {"name": "ALSA"}
    else:
        usb.out.op1r = None if case == "stock" else {"version": 83}
    with pytest.raises(ValueError):
        usb_audio.play(mix, **SEND)
    usb.OutputStream.assert_not_called()


@pytest.mark.parametrize("checks", [1, 2])
def test_reenumeration(mix, usb, checks):
    usb.query_devices.side_effect = [[usb.target]] * checks + [[dict(usb.target, index=2)]]
    with pytest.raises(RuntimeError, match="changed"):
        usb_audio.play(mix, **SEND)
    usb.stream.start.assert_not_called()


@pytest.mark.parametrize(
    "failure", ["drop", "overflow", "underflow", "cancel", "stall", "early finish"]
)
def test_failure_closes_stream(mix, usb, monkeypatch, failure):
    if failure in ("overflow", "underflow"):
        usb.status = failure
    else:
        usb.stream.start.side_effect = None
        if failure == "drop":
            usb.stream.active = False
        elif failure == "cancel":
            monkeypatch.setattr(
                device, "check_cancel", Mock(side_effect=[None, RuntimeError("cancel")])
            )
        elif failure == "stall":
            monkeypatch.setattr(usb_audio, "monotonic", Mock(side_effect=[0, 5]))
        else:
            usb.stream.start.side_effect = lambda: usb.OutputStream.call_args.kwargs[
                "finished_callback"
            ]()
    with pytest.raises((RuntimeError, TimeoutError), match="interrupted|cancel|stalled"):
        usb_audio.play(mix, **SEND)
    usb.stream.close.assert_called_once()


@pytest.mark.parametrize("change", [{"device": 0}, {"channels": 1}, {"samplerate": 48000}])
def test_opened_stream_must_match(mix, usb, change):
    usb.stream.configure_mock(**change)
    with pytest.raises(RuntimeError, match="changed"):
        usb_audio.play(mix, **SEND)
    usb.stream.start.assert_not_called()
    usb.stream.close.assert_called_once()


@pytest.fixture
def reference(tmp_path):
    # Sparse numerical markers in a throwaway file. No audio device.
    p = tmp_path / "markers.wav"
    values = np.zeros(44100, dtype="int16")
    values[[833, 1991, 3917, 15933, 28961, 39347]] = [4096, -8192, 4096, -2048, 4096, -8192]
    sf.write(p, values, 44100)
    return p


@pytest.mark.parametrize("change", [{"level_db": -29}, {"seconds": 0.49}, {"check_return": 1}])
def test_return_rejects_unbounded_checks(reference, change):
    opts = {"level_db": -30, "check_return": True, **change}
    with pytest.raises(ValueError):
        usb_audio.play(reference, **SEND, **opts)


def test_return_preview_is_silent(reference):
    result = usb_audio.play(reference, check_return=True, level_db=-30)
    assert not result["sent"] and not result["return_check"]["measured"]
    assert result["return_check"]["frames_submitted"] == 0
    with pytest.raises(ValueError, match="confirmed_usb"):
        usb_audio.play(reference, check_return=True, level_db=-30, send=True, op1r84=True)


def fake_duplex(usb):
    usb.inp.get_message.return_value = None
    usb.default = SimpleNamespace(device=[8, 9])
    usb.stream.device = (7, 7)
    usb.stream.channels = (6, 2)
    usb.Stream = Mock(return_value=usb.stream)
    usb.data = np.zeros((100000, 6), dtype="float32")
    usb.frames = 389
    usb.error_at = None
    usb.stream_status = SimpleNamespace(output_underflow=False)

    def start():
        kw = usb.Stream.call_args.kwargs
        try:
            for pos in range(0, len(usb.data) - usb.frames, usb.frames):
                block = np.full((usb.frames, 2), np.nan, dtype="float32")
                usb.blocks.append(block)
                status = usb.stream_status if pos == usb.error_at else 0
                kw["callback"](usb.data[pos : pos + usb.frames], block, usb.frames, None, status)
        except (usb.CallbackStop, usb.CallbackAbort):
            kw["finished_callback"]()

    usb.stream.start.side_effect = start


@pytest.mark.parametrize(
    "mode", ["matching", "silence", "opposite polarity", "inconsistent lag", "unrelated"]
)
def test_duplex_measures_only_the_master(reference, usb, mode):
    from op1.usb_return import START

    fake_duplex(usb)
    incoming = sf.read(reference, dtype="float32")[0] * (10 ** (-30 / 20))
    t = START + 2391
    if mode != "silence":
        for ch in range(2):
            start = t + (123 if mode == "inconsistent lag" and ch else 0)
            usb.data[start : start + len(incoming), ch] = (
                np.flip(incoming)
                if mode == "unrelated"
                else incoming * (-1 if ch and mode == "opposite polarity" else 1)
            )
    # An unrelated direct feed must never be returned to the speakers.
    usb.data[:, 2:] = 0.12
    result = usb_audio.play(reference, check_return=True, level_db=-30, **SEND)
    proof = result["return_check"]
    assert (
        result["sent"]
        and proof["measured"]
        and not proof["audio_saved"]
        and not proof["input_source_verified"]
    )
    assert proof["frames_submitted"] == len(incoming)
    if mode in ("matching", "opposite polarity"):
        assert proof["summary"].startswith("Strong")
        assert [d["lag_frames"] for d in proof["channels"]] == [2391, 2391]
        assert proof["channels"][1]["r"] == pytest.approx(-1 if mode == "opposite polarity" else 1)
    else:
        assert not proof["summary"].startswith("Strong")
    sent = np.concatenate(usb.blocks)
    assert not sent[:START].any() and not sent[START + len(incoming) :].any()
    np.testing.assert_allclose(
        sent[START : START + len(incoming)], np.column_stack([incoming, incoming])
    )
    assert usb.Stream.call_args.kwargs["device"] == (7, 7)
    assert usb.Stream.call_args.kwargs["channels"] == (6, 2)
    usb.OutputStream.assert_not_called()
    usb.stream.close.assert_called_once()


@pytest.mark.parametrize(
    "case",
    ["defaults", "transport", "busy", "shape", "nan", "rate", "interrupted", "cancel", "stalled"],
)
def test_duplex_aborts(reference, usb, case, monkeypatch):
    fake_duplex(usb)
    if case == "defaults":
        usb.default.device = [7, 9]
    elif case == "transport":
        usb.inp.get_message.return_value = ([0xFA], 0)
    elif case == "busy":
        usb.data[3000:9000, 0] = 0.01
    elif case == "shape":
        usb.data = usb.data[:, :1]
    elif case == "nan":
        usb.data[320, 0] = np.nan
    elif case == "rate":
        usb.stream.samplerate = 48000
    elif case == "interrupted":
        usb.error_at = usb.frames * 100
    elif case == "cancel":
        monkeypatch.setattr(
            device, "check_cancel", Mock(side_effect=[None, RuntimeError("cancel")])
        )
    elif case == "stalled":
        usb.stream.start.side_effect = None
        usb.stream.active = False
    with pytest.raises(RuntimeError) as failed:
        usb_audio.play(reference, check_return=True, level_db=-30, **SEND)
    info = failed.value.partial_result
    assert not info["return_check"]["measured"]
    if case == "interrupted":
        assert info["sent"] and 0 < info["return_check"]["frames_submitted"] < 44100
    else:
        assert not info["sent"] and all(not block.any() for block in usb.blocks)
    if case in ("defaults", "transport"):
        usb.Stream.assert_not_called()
    else:
        usb.stream.close.assert_called_once()


def test_no_sound_when_master_becomes_active_at_first_submission(reference, usb):
    from op1.usb_return import START

    fake_duplex(usb)
    usb.data[START : START + 100, 0] = 0.10
    with pytest.raises(RuntimeError, match="active"):
        usb_audio.play(reference, check_return=True, level_db=-42, **SEND)
    assert all(not block.any() for block in usb.blocks)


def test_one_coincident_click_cannot_establish_an_aligned_return():
    from op1.usb_return import causal_fit, return_summary

    template = np.zeros(30000)
    template[500] = 1
    template[25700] = 0.01
    observed = np.zeros(32000)
    observed[1000] = 1
    peak = causal_fit(observed, template, 0, 2000)
    assert peak["r"] > 0.99
    assert not return_summary([peak, peak]).startswith("Strong")


@pytest.mark.parametrize("failure", ["midi", "cancel", "route"])
def test_abort_latched_before_another_audio_callback(reference, usb, monkeypatch, failure):
    from op1.usb_return import START

    fake_duplex(usb)
    stream = usb.stream
    before = np.zeros((START, 2), dtype="float32")
    during_close = np.full((120, 2), np.nan, dtype="float32")

    def start():
        cb = usb.Stream.call_args.kwargs["callback"]
        cb(usb.data[:START], before, START, None, 0)
        if failure == "midi":
            usb.inp.get_message.return_value = ([250], 0)
        elif failure == "cancel":
            monkeypatch.setattr(device, "check_cancel", Mock(side_effect=RuntimeError("cancelled")))
        else:
            usb.default.device = [7, 1]
            stream.active = False

    def late():
        try:
            usb.Stream.call_args.kwargs["callback"](
                usb.data[START : START + 120], during_close, 120, None, 0
            )
        except usb.CallbackAbort:
            pass

    stream.start.side_effect = start
    stream.close.side_effect = late
    with pytest.raises(RuntimeError) as e:
        usb_audio.play(reference, check_return=True, level_db=-42, **SEND)
    assert not before.any() and not during_close.any()
    assert e.value.partial_result["return_check"]["frames_submitted"] == 0
    stream.abort.assert_called_once()


@pytest.mark.parametrize("duplex", [True, False])
def test_coreaudio_full_transfer_can_be_inactive_before_completion(reference, usb, duplex):
    from threading import Timer

    if duplex:
        fake_duplex(usb)
    api = usb.Stream if duplex else usb.OutputStream

    def start():
        kw = api.call_args.kwargs
        try:
            for _ in range(32):
                block = np.zeros((4096, 2), dtype="float32")
                if duplex:
                    kw["callback"](np.zeros((4096, 6), dtype="float32"), block, 4096, None, 0)
                else:
                    kw["callback"](block, 4096, None, 0)
        except usb.CallbackStop:
            usb.stream.active = False
            Timer(0.1, kw["finished_callback"]).start()

    usb.stream.start.side_effect = start
    result = usb_audio.play(reference, check_return=duplex, level_db=-42, **SEND)
    assert result["sent"]
    if duplex:
        assert result["return_check"]["measured"]


MONITOR = {"channel": 2, "param_channel": 16, "unmuted_track": 4, "seconds": 1}
PERMITTED = {**MONITOR, "op1r84": True, "send": True, "confirmed_idle": True, "allow_monitor": True}


def test_input_check_requires_explicit_current_setup(reference):
    from op1 import input_check

    assert not input_check.check(reference, **MONITOR)["sent"]
    for k in ["allow_monitor", "op1r84", "confirmed_idle"]:
        with pytest.raises(ValueError):
            input_check.check(reference, **{**PERMITTED, k: False})
    for change in ({"channel": 16}, {"unmuted_track": 0}, {"send": 1}):
        with pytest.raises(ValueError):
            input_check.check(reference, **{**PERMITTED, **change})


@pytest.mark.parametrize(
    "scenario",
    [
        "usb",
        "usb initially on",
        "active unknown",
        "quiet",
        "always",
        "cancel",
        "no stop",
        "disconnect",
        "busy before",
    ],
)
def test_monitor_comparison_and_cleanup(reference, usb, monkeypatch, scenario):
    from op1 import handsfree, input_check, usb_return

    fake_duplex(usb)
    packets = []
    usb.out.send_message = lambda m: packets.append(tuple(m))
    monkeypatch.setattr(handsfree.feedback, "_quiet", lambda *args: None)
    monkeypatch.setattr(device, "wait_until", lambda when: None)
    monkeypatch.setattr(input_check, "time", SimpleNamespace(sleep=lambda x: None))
    answers = [[(191, 113, 0)], [] if scenario == "no stop" else [(252,)]]
    monkeypatch.setattr(handsfree, "_receive", lambda *args, **kw: iter(answers.pop(0)))
    old = usb.stream.start.side_effect

    def run():
        stage = usb.stream.start.call_count
        usb.data.fill(0)
        if stage == 2 and scenario == "cancel":
            raise KeyboardInterrupt
        if stage == 2 and scenario == "disconnect":
            raise RuntimeError("disconnected")
        if (scenario == "active unknown" and stage == 2) or (
            scenario == "busy before" and stage == 1
        ):
            usb.data[::2, :2] = 0.025
        if (
            scenario == "always"
            or (stage == 2 and scenario == "usb")
            or (stage != 2 and scenario == "usb initially on")
        ):
            t = usb_return.START + 980
            usb.data[t : t + 44100, :2] = sf.read(reference, dtype="float32")[0][:, None] / 128
        old()

    usb.stream.start.side_effect = run
    if scenario in ("cancel", "disconnect", "no stop", "busy before"):
        with pytest.raises(KeyboardInterrupt if scenario == "cancel" else RuntimeError) as exc:
            input_check.check(reference, **PERMITTED)
        report = exc.value.partial_result
    else:
        report = input_check.check(reference, **PERMITTED)
    assert report["verified"] is (scenario in ("usb", "usb initially on"))
    assert not report["fm_verified"] and not report["audio_saved"]
    assert not report["monitor_restoration_verified"] and report["monitor_state_readback"] is None
    assert not ({"source", "routing", "return_check"} & report["excerpt"].keys())
    link = [(191, 113, 1), (177, 9, 127), (177, 9, 0), (177, 40, 127), (177, 40, 0)]
    if scenario in ("no stop", "busy before"):
        assert packets == link
    else:
        assert packets == link + [(177, 48, 127), (177, 48, 0)] * 2
        assert report["monitor_taps_submitted"] == 2
        if scenario == "active unknown":
            assert report["level_contrast"] and not report["passes"]["alternate"]["sent"]
            assert report["baseline_level_returned"] and report["recovery"]
        if scenario == "usb":
            assert report["passes"]["alternate"]["return_check"]["channels"][0]["lag_frames"] == 980


@pytest.mark.parametrize("at", [1, 2, 3, 4])
def test_uncertain_tap_never_replays_the_press(at, monkeypatch):
    from op1 import input_check

    history = []

    def transmit(msg):
        history.append(msg)
        if len(history) == at:
            raise OSError("failed transmission")

    monkeypatch.setattr(input_check, "time", SimpleNamespace(sleep=lambda t: None))
    report = {"channel": 2}
    with (
        pytest.raises(OSError, match="failed transmission"),
        input_check._alternate(SimpleNamespace(send_message=transmit), report),
    ):
        pass
    assert len([x for x in history if x[2] == 127]) == (1 if at <= 2 else 2)
    assert history[-1] == (177, 48, 0)
    assert report["monitor_taps_submitted"] == (0 if at <= 2 else 1)
    assert report["recovery"]


def test_interrupt_in_cleanup_still_requests_reverse(monkeypatch):
    from op1 import input_check

    def sleep(seconds):
        if seconds == 0.06:
            raise KeyboardInterrupt

    monkeypatch.setattr(input_check, "time", SimpleNamespace(sleep=sleep))
    out = Mock()
    with pytest.raises(KeyboardInterrupt), input_check._alternate(out, {"channel": 2}):
        pass
    assert [c.args[0] for c in out.send_message.call_args_list] == [
        (177, 48, 127),
        (177, 48, 0),
    ] * 2


@pytest.mark.parametrize("zone", ["settled", "last-block"])
def test_activity_late_in_lead_in_prevents_all_output(reference, usb, zone):
    from op1.usb_return import START

    fake_duplex(usb)
    usb.frames = 4096
    first = START // 2 if zone == "settled" else 7 * 4096
    usb.data[first : 8 * 4096, 0] = -0.00045
    usb.data[first : 8 * 4096 : 2, 0] = 0.00045
    with pytest.raises(RuntimeError, match="active") as exc:
        usb_audio.play(reference, check_return=True, level_db=-42, **SEND)
    assert not exc.value.partial_result["sent"] and all(not block.any() for block in usb.blocks)


def test_completion_during_device_poll_is_valid(reference, usb):
    from unittest.mock import PropertyMock

    fake_duplex(usb)
    run_callbacks = usb.stream.start.side_effect
    usb.stream.start.side_effect = None

    def finish():
        run_callbacks()
        return False

    type(usb.stream).active = PropertyMock(side_effect=finish)
    result = usb_audio.play(reference, check_return=True, level_db=-42, **SEND)
    assert result["return_check"]["measured"]
