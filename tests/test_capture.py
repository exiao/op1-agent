"""No PortAudio initialization. Only WAV writing and reading use real audio libraries."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
import soundfile as sf

from op1 import capture


def source(name="OP-1", index=7, channels=2):
    return {
        "name": name,
        "index": index,
        "max_input_channels": channels,
        "default_samplerate": 48000.0,
    }


class Stop(Exception):
    pass


@pytest.fixture
def backend(monkeypatch):
    devices = [source("MacBook Microphone", 0), source()]
    stream = Mock()
    sd = SimpleNamespace(
        query_devices=lambda: devices,
        devices=devices,
        stream=stream,
        InputStream=Mock(return_value=stream),
        CallbackStop=Stop,
        PortAudioError=type("AudioError", (Exception,), {}),
    )
    stream.start.side_effect = lambda: push(
        sd, [[0.7] * sd.InputStream.call_args.kwargs["channels"]]
    )
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    return sd


def push(backend, block, overflow=False):
    callback = backend.InputStream.call_args.kwargs["callback"]
    callback(
        np.array(block, dtype="float32"), len(block), None, SimpleNamespace(input_overflow=overflow)
    )


@pytest.mark.parametrize(
    "name",
    [
        "OP-1 Field",
        "OP-1 field USB Audio",
        "OP1",
        "OP-1 Mic",
        "Virtual OP-1",
        "MacBook Microphone",
        "OP-1 Loopback",
        "USB Audio",
        "Line In",
        "External Line In Mic",
        "USB Line Input (Virtual)",
        "OP-1\n",
        "default",
    ],
)
def test_no_fallback_or_explicit_bypass(backend, tmp_path, name):
    backend.devices[:] = [source(name), source("OP-1", 4, 0)]
    assert capture.inputs() == []
    perform = Mock()
    for device in (None, name):
        with pytest.raises(ValueError):
            capture.record(tmp_path / "take.wav", 1, perform=perform, device=device)
    backend.InputStream.assert_not_called()
    perform.assert_not_called()


def test_ambiguous_and_invalid_indices(backend, tmp_path):
    backend.devices.append(source(index=8))
    assert capture.inputs() == ["OP-1", "OP-1"]
    for device in (None, "OP-1"):
        with pytest.raises(ValueError):
            capture.record(tmp_path / "take.wav", 1, device=device)
    backend.devices[:] = [source(index=-1)]
    with pytest.raises(ValueError):
        capture.record(tmp_path / "take.wav", 1)
    backend.InputStream.assert_not_called()


def test_immediate_performance_waits_for_last_partial_block(backend, tmp_path, monkeypatch):
    destination = tmp_path / "beat.wav"
    perform = Mock()
    done = Mock()
    done.is_set.return_value = False
    ready = capture.Event()
    events = iter((ready, done))
    monkeypatch.setattr(capture, "Event", lambda: next(events))

    def finish(timeout):
        assert 0 < timeout < 3
        perform.assert_called_once_with()
        backend.stream.close.assert_not_called()
        push(backend, [[0.5, -0.5]] * 32, overflow=True)
        with pytest.raises(Stop):
            push(backend, [[1, -1]] * 16 + [[0, 0]] * 16)
        done.set.assert_called_once()
        return True

    done.wait.side_effect = finish
    perform.side_effect = lambda: backend.stream.start.assert_called_once_with()
    result = capture.record(destination, 0.001, perform=perform)
    backend.stream.close.assert_called_once()
    assert backend.InputStream.call_args.kwargs["device"] == 7
    assert result["frames"] == 48 and result["duration"] == 0.001
    assert result["overflow"] and result["clipping"] and not result["low_signal"]
    assert result["peak"] == 1 and result["rms"] == pytest.approx(np.sqrt(0.5))
    samples, rate = sf.read(result["path"], dtype="int16")
    assert rate == 48000
    np.testing.assert_array_equal(samples, [[16384, -16384]] * 32 + [[32767, -32768]] * 16)


@pytest.mark.parametrize("level", [0, 0.0001])
def test_explicit_line_input_finishes_during_performance(backend, tmp_path, level):
    backend.devices[:] = [source("USB Line In", 0, 1)]
    assert capture.inputs() == []
    destination = tmp_path / "line.wav"
    for device in (None, "USB Line", "usb line in"):
        with pytest.raises(ValueError):
            capture.record(destination, 1, device=device)
    backend.InputStream.assert_not_called()

    def perform():
        with pytest.raises(Stop):
            push(backend, [[level]] * 64)

    result = capture.record(destination, 0.001, device="USB Line In", perform=perform)
    assert backend.InputStream.call_args.kwargs["device"] == 0
    assert result["low_signal"] and result["empty"] == (level == 0)
    assert not result["overflow"] and not result["clipping"]
    assert sf.info(destination).channels == 1 and sf.info(destination).frames == 48


def test_preflight(backend, tmp_path):
    perform = Mock()
    path = tmp_path / "take.wav"
    for seconds in (0, -1, True, 1e-9, float("nan"), float("inf"), 361):
        with pytest.raises(ValueError):
            capture.record(path, seconds, perform=perform)
    with pytest.raises(ValueError):
        capture.record(path.with_suffix(".aif"), 1, perform=perform)
    path.write_bytes(b"original")
    with pytest.raises(FileExistsError):
        capture.record(path, 1, perform=perform)
    assert path.read_bytes() == b"original"
    backend.InputStream.assert_not_called()
    perform.assert_not_called()


@pytest.mark.parametrize("stage", ["open", "start", "perform"])
def test_failure_cleanup(backend, tmp_path, stage):
    perform = Mock()
    target = {"open": backend.InputStream, "start": backend.stream.start, "perform": perform}
    target[stage].side_effect = RuntimeError(stage)
    path = tmp_path / "failed.wav"
    with pytest.raises(RuntimeError, match=stage):
        capture.record(path, 1, perform=perform)
    assert not path.exists()
    assert perform.call_count == int(stage == "perform")
    if stage != "open":
        backend.stream.close.assert_called_once()


def test_stalled_input(backend, tmp_path, monkeypatch):
    done = Mock()
    backend.stream.start.side_effect = None
    done.wait.return_value = False
    monkeypatch.setattr(capture, "Event", lambda: done)
    path = tmp_path / "failed.wav"
    with pytest.raises(TimeoutError):
        capture.record(path, 1)
    backend.stream.close.assert_called_once()
    assert not path.exists()


def test_changed_device_before_open(backend, tmp_path):
    backend.query_devices = Mock(side_effect=[[source()], [source(index=8), source("Mac Mic", 7)]])
    perform = Mock()
    path = tmp_path / "changed.wav"
    with pytest.raises(ValueError, match="changed"):
        capture.record(path, 1, perform=perform)
    assert not path.exists()
    backend.InputStream.assert_not_called()
    perform.assert_not_called()


def test_stalled_preflight_does_not_play(backend, tmp_path, monkeypatch):
    wait = Mock()
    wait.wait.return_value = False
    monkeypatch.setattr(capture, "Event", lambda: wait)
    backend.stream.start.side_effect = None
    perform = Mock()
    path = tmp_path / "no-frames.wav"
    with pytest.raises(TimeoutError, match="cancelled"):
        capture.record(path, 0.5, perform=perform)
    perform.assert_not_called()
    assert not path.exists()


def test_preflight_before_live_patch(backend, tmp_path):
    from op1.sampling import sample

    backend.devices[-1]["default_samplerate"] = 96000
    for name in ["bad.wav", "no-rate.aif"]:
        target = tmp_path / name
        with pytest.raises(ValueError):
            sample(target, "drum", 2, live=True)
        assert not target.exists()
    backend.InputStream.assert_not_called()


def test_backend_failure_is_readable(backend):
    backend.query_devices = Mock(side_effect=backend.PortAudioError("offline"))
    with pytest.raises(RuntimeError, match="Audio device unavailable"):
        capture.inputs()


@pytest.mark.parametrize("for_patch", [False, True])
def test_op1r_main_pair_only(backend, tmp_path, for_patch):
    backend.devices[-1].update(max_input_channels=6, default_samplerate=44100.0)
    assert capture.inputs() == ["OP-1"]

    def deliver():
        with pytest.raises(Stop):
            push(backend, [[0.25, -0.5, 1, -1, 1, -1]] * 450)

    if for_patch:
        backend.stream.start.side_effect = deliver
        perform = None
    else:
        backend.stream.start.side_effect = lambda: push(backend, [[0.7] * 6])
        perform = deliver
    result = capture.record(tmp_path / "main.wav", 0.01, perform=perform, for_patch=for_patch)
    assert backend.InputStream.call_args.kwargs["channels"] == 6
    assert result["channels"] == 2 and result["peak"] == 0.5 and not result["clipping"]
    samples, rate = sf.read(result["path"], dtype="int16")
    assert rate == 44100
    np.testing.assert_array_equal(samples, [[8192, -16384]] * 441)


@pytest.mark.parametrize(
    "name, channels",
    [
        ("OP-1", 4),
        ("OP-1", 8),
        ("USB Line In", 6),
        ("USB Audio", 6),
        ("OP-1 Mic", 6),
        ("OP-1 Field", 6),
        ("Virtual OP-1", 6),
    ],
)
def test_rejected_multichannel_inputs(backend, tmp_path, name, channels):
    backend.devices[:] = [source(name, channels=channels)]
    assert capture.inputs() == []
    for device in (None, name):
        with pytest.raises(ValueError):
            capture.record(tmp_path / "unsafe.wav", 1, device=device)
    backend.InputStream.assert_not_called()


@pytest.mark.parametrize("n", [1, 2, 5, 7])
def test_unexpected_layout_blocks_first_note(backend, tmp_path, n):
    backend.devices[-1]["max_input_channels"] = 6

    def malformed():
        with pytest.raises(Stop):
            push(backend, [[0.1] * n])

    backend.stream.start.side_effect = malformed
    perform = Mock()
    with pytest.raises(RuntimeError, match="before playback"):
        capture.record(tmp_path / "short.wav", 0.02, perform=perform)
    perform.assert_not_called()
    assert not (tmp_path / "short.wav").exists()
