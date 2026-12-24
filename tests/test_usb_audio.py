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
