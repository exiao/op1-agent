"""Real WAV round trips with MIDI and PortAudio replaced before any capture."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
import soundfile as sf

from op1 import capture, device


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(device, "connection", Mock(side_effect=AssertionError("MIDI access")))
    monkeypatch.setattr(capture, "_driver", Mock(side_effect=AssertionError("Audio access")))


@pytest.fixture
def tones():
    t = np.arange(4410)[:, None] / 44100
    return (0.4 * np.sin(2 * np.pi * t * [110, 220, 330, 440, 550, 660])).astype("float32")


def check_split(result, expected):
    assert result["frames"] == len(expected)
    assert result["warning"] is None
    files = result["files"]
    master, rate = sf.read(files["master"])
    assert master.shape == (len(expected), 2) and rate == 44100
    tracks = []
    for number in range(1, 5):
        mono, rate = sf.read(files[f"track{number}"])
        assert mono.shape == (len(expected),) and rate == 44100
        tracks.append(mono)
    np.testing.assert_array_equal(np.column_stack([master, *tracks]), expected)
    for level in result["levels"].values():
        assert level["usable_signal"]
        assert level["ac_rms"] == pytest.approx(0.4 / np.sqrt(2), abs=1e-5)


def test_file_roundtrip(tmp_path, tones):
    source = tmp_path / "six.wav"
    sf.write(source, tones, 44100, subtype="PCM_24")
    result = capture.multitrack(tmp_path / "take", 0.1, source=source)
    assert result["device"] is None
    check_split(result, sf.read(source)[0])


def test_silence_and_dc(tmp_path, tones):
    tones[:, 2] = 0
    tones[:, 5] = -0.25
    source = tmp_path / "six.wav"
    sf.write(source, tones, 44100)
    result = capture.multitrack(tmp_path / "take", 0.1, source=source)
    assert result["levels"]["track1"]["peak"] == 0
    assert result["levels"]["track4"] == {
        "peak": 0.25,
        "dc": -0.25,
        "ac_rms": 0,
        "usable_signal": False,
    }
    assert "track1, track4" in result["warning"]
    assert "USB routing" in result["warning"]


@pytest.fixture
def usb(monkeypatch, tones):
    class Stop(Exception):
        pass

    info = {"index": 7, "name": "OP-1", "max_input_channels": 6, "default_samplerate": 44100}
    out = SimpleNamespace(op1r={"version": 84})
    sd = SimpleNamespace(
        query_devices=Mock(return_value=[info]),
        InputStream=Mock(),
        CallbackStop=Stop,
        PortAudioError=OSError,
        info=info,
        inp=Mock(),
        out=out,
        overflow=False,
        data=tones,
    )

    def start():
        push = sd.InputStream.call_args.kwargs["callback"]
        try:
            push(sd.data[:123], 123, None, SimpleNamespace(input_overflow=sd.overflow))
            rest = np.pad(sd.data[123:], ((0, 15), (0, 0)))
            push(rest, len(rest), None, SimpleNamespace(input_overflow=False))
        except Stop:
            pass

    sd.InputStream.return_value.start.side_effect = start
    monkeypatch.setattr(capture, "_driver", lambda: nullcontext(sd))
    monkeypatch.setattr(device, "connection", lambda: nullcontext((sd.inp, out)))
    return sd


def test_record_stays_stereo_pcm16(tmp_path, usb, tones):
    result = capture.record(tmp_path / "ordinary.wav", 0.1)
    assert sf.info(result["path"]).subtype == "PCM_16"
    np.testing.assert_allclose(sf.read(result["path"])[0], tones[:, :2], atol=1 / 32768)


def test_stalled_stream(tmp_path, usb, monkeypatch):
    usb.data = usb.data[:200]
    monkeypatch.setattr(capture, "monotonic", Mock(side_effect=[0, 4, 4]))
    with pytest.raises(TimeoutError, match="stalled"):
        capture.multitrack(tmp_path / "take", 0.1)
    assert not (tmp_path / "take").exists()


def test_single_stream(tmp_path, usb, tones):
    usb.inp.ignore_types.side_effect = lambda **kwargs: usb.InputStream.assert_not_called()
    result = capture.multitrack(tmp_path / "take", 0.1)
    usb.inp.ignore_types.assert_called_once_with(sysex=True, timing=True, active_sense=True)
    usb.InputStream.assert_called_once()
    args = usb.InputStream.call_args.kwargs
    assert (args["device"], args["samplerate"], args["channels"]) == (7, 44100, 6)
    usb.InputStream.return_value.close.assert_called_once()
    check_split(result, tones)


@pytest.mark.parametrize(
    "change",
    [
        {"name": "OP-1 Field"},
        {"name": "USB Line In"},
        {"max_input_channels": 2},
        {"default_samplerate": 48000},
        {"index": -1},
    ],
)
def test_wrong_device(tmp_path, usb, change):
    usb.info.update(change)
    with pytest.raises(ValueError):
        capture.multitrack(tmp_path / "take", 0.1)
    usb.InputStream.assert_not_called()
    assert not (tmp_path / "take").exists()


@pytest.mark.parametrize("build", [None, {"version": 83}])
def test_wrong_identity(tmp_path, usb, build):
    usb.out.op1r = build
    with pytest.raises(ValueError, match="op1r 84"):
        capture.multitrack(tmp_path / "take", 0.1)
    usb.InputStream.assert_not_called()


def test_changed_input(tmp_path, usb):
    usb.query_devices.side_effect = [[usb.info], [dict(usb.info, index=8)]]
    with pytest.raises(ValueError, match="changed"):
        capture.multitrack(tmp_path / "take", 0.1)
    usb.InputStream.assert_not_called()


@pytest.mark.parametrize("failure", ["overflow", "mono", "nonfinite", "cancel", "short write"])
def test_failed_take_removed(tmp_path, usb, monkeypatch, failure):
    if failure == "overflow":
        usb.overflow = True
    elif failure == "mono":
        usb.data = usb.data[:, :1]
    elif failure == "nonfinite":
        usb.data[-1, -1] = np.nan
    elif failure == "cancel":
        monkeypatch.setattr(
            device, "check_cancel", Mock(side_effect=[None, RuntimeError("cancel")])
        )
    else:
        write = sf.write

        def shorten(file, data, *args, **kwargs):
            write(file, data[:-1] if data.ndim == 1 else data, *args, **kwargs)

        monkeypatch.setattr(sf, "write", shorten)
    with pytest.raises((ValueError, RuntimeError), match="overflow|Incomplete|Nonfinite|cancel"):
        capture.multitrack(tmp_path / "take", 0.1)
    usb.InputStream.return_value.close.assert_called_once()
    assert not (tmp_path / "take").exists()


@pytest.mark.parametrize(
    "frames,channels,rate", [(4409, 6, 44100), (4410, 2, 44100), (4410, 6, 48000)]
)
def test_wrong_wav(tmp_path, frames, channels, rate):
    source = tmp_path / "source.wav"
    sf.write(source, np.zeros((frames, channels)), rate)
    with pytest.raises(ValueError):
        capture.multitrack(tmp_path / "take", 0.1, source=source)
    assert not (tmp_path / "take").exists()


def test_preserve_existing_take(tmp_path):
    master = tmp_path / "master.wav"
    master.write_bytes(b"original")
    with pytest.raises(FileExistsError):
        capture.multitrack(tmp_path, 0.1)
    assert master.read_bytes() == b"original"


@pytest.mark.parametrize("seconds", [True, 0, -1, 1e-8, 361, float("nan"), float("inf")])
def test_invalid_duration(tmp_path, seconds):
    with pytest.raises(ValueError):
        capture.multitrack(tmp_path / "take", seconds)
