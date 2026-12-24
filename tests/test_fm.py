"""Synthetic audio, no MIDI, USB discovery or PortAudio initialization."""

import itertools
import json
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from op1 import fm, sampling


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected hardware access")

    monkeypatch.setattr(fm.device, "connection", forbidden)
    monkeypatch.setattr(fm.device, "usb", forbidden)
    monkeypatch.setattr(fm.capture, "_driver", forbidden)


@pytest.mark.parametrize("rate", [44100, 48000])
def test_rank_and_extract(tmp_path, rate):
    t = np.arange(rate) / rate
    tone = np.sin(2 * np.pi * 440 * t)
    noise = np.random.default_rng(1).normal(0, 0.24, rate)
    dynamic = tone * (0.2 + 0.16 * np.sin(4 * np.pi * t))
    silence = np.zeros_like(t)
    source = tmp_path / "tape.aiff"
    data = np.concatenate([noise, tone * 0.45, silence, dynamic, silence, tone * 2])
    sf.write(source, np.column_stack((data, data)), rate)
    regions = fm.analyze(source, seconds=1)["regions"]
    assert [r["start"] for r in regions] == [3, 1]
    best, steady = regions
    assert best["rms_dbfs"] < steady["rms_dbfs"]
    assert best["dynamics_db"] > steady["dynamics_db"]
    destination = tmp_path / "pick.aif"
    sampling.sample(
        destination, "synth", best["seconds"], source=Path(best["source"]), start=best["start"]
    )
    assert sf.info(destination).frames == 44100


def test_nonoverlapping_and_level(tmp_path):
    source = tmp_path / "music.wav"
    t = np.arange(48000) / 48000
    tone = np.sin(880 * np.pi * t)
    sf.write(source, np.concatenate([tone * 0.01, tone * 0.2, tone * 0.2, tone * 0.2]), 48000)
    regions = fm.analyze(source, seconds=1, count=3)["regions"]
    assert len(regions) == 3
    assert sorted(r["start"] for r in regions) == [1, 2, 3]


@pytest.mark.parametrize("kind", ["silence", "static", "clip", "phase", "dc"])
def test_no_usable_cut(tmp_path, kind):
    source = tmp_path / "bad.wav"
    tone = np.sin(2 * np.pi * 440 * np.arange(44100) / 44100)
    data = {
        "silence": tone * 0,
        "static": np.random.default_rng(12).normal(0, 0.15, len(tone)),
        "clip": tone * 2,
        "phase": np.column_stack((tone * 0.25, -tone * 0.25)),
        "dc": tone * 0 + 0.3,
    }[kind]
    sf.write(source, data, 44100)
    assert fm.analyze(source, seconds=0.5)["regions"] == []


def test_invalid_source(tmp_path):
    path = tmp_path / "bad.wav"
    for rate, channels in [(32000, 1), (44100, 3), (48000, 2)]:
        sf.write(path, np.full((rate, channels), np.nan), rate, subtype="FLOAT")
        with pytest.raises(ValueError):
            fm.analyze(path, seconds=1)


LIVE = {"send": True, "op1r84": True, "confirmed_fm": True}


def test_preview_and_guards(tmp_path):
    path = tmp_path / "scan"
    preview = fm.scan(path)
    assert not preview["sent"]
    assert [s["offset_detents"] for s in preview["plan"]] == list(range(5))
    for args in [
        {"op1r84": False},
        {"confirmed_fm": False},
        {"confirmed_fm": 1},
        {"send": "false"},
        {"return_to_start": 0},
        {"steps": 13},
        {"steps": 0},
        {"detents": 0},
        {"detents": 5},
        {"channel": 17},
        {"channel": True},
        {"seconds": float("nan")},
        {"seconds": 13},
    ]:
        with pytest.raises(ValueError):
            fm.scan(path, **(LIVE | args))
    assert not path.exists()


@pytest.fixture
def rig(monkeypatch):
    state = SimpleNamespace(
        op1r={"version": 84},
        key_status=176,
        locked=False,
        messages=[],
        takes=0,
        source={"name": "OP-1", "index": 7, "max_input_channels": 6, "default_samplerate": 48000},
    )

    @contextmanager
    def connection():
        assert not state.locked
        state.locked = True
        try:
            yield None, state
        finally:
            state.locked = False

    def send(packet):
        assert state.locked
        state.messages.append(packet)

    def take(sd, source, rate, audio, perform):
        assert state.locked and source == state.source and perform is None
        assert audio.shape[1] == 2
        state.takes += 1
        audio[:] = (0.05 * state.takes * np.sin(880 * np.pi * np.arange(len(audio)) / rate))[
            :, None
        ]
        return False

    state.send_message = send
    monkeypatch.setattr(fm.device, "connection", connection)
    monkeypatch.setattr(
        fm.device,
        "listen",
        lambda *_: iter(
            [(0.0, (state.key_status, 5, 127), 0), (0.04, (state.key_status, 5, 0), 0)]
        ),
    )
    monkeypatch.setattr(fm.device, "wait_until", lambda deadline: None)
    monkeypatch.setattr(fm.capture, "_sources", lambda allowed: [state.source])
    monkeypatch.setattr(fm.capture, "_driver", nullcontext)
    monkeypatch.setattr(fm.capture, "_take", take)
    monkeypatch.setattr(fm.time, "sleep", lambda seconds: None)
    return state


def test_locked_scan_and_restore(tmp_path, rig):
    output = tmp_path / "scan"
    rig.key_status = 179
    result = fm.scan(output, steps=3, seconds=0.25, channel=4, detents=-2, **LIVE)
    json.dumps(result, allow_nan=False)
    assert rig.messages == [(0xB3, 103, 126)] * 2 + [(0xB3, 103, 2)] * 2
    assert not rig.locked and result["sent"]
    assert [r["offset_detents"] for r in result["rankings"]] == [-4, -2, 0]
    for recording in result["recordings"]:
        assert sf.info(recording["path"]).channels == 2
    with pytest.raises(FileExistsError):
        fm.scan(output, channel=4, **LIVE)
    assert rig.takes == 3


@pytest.mark.parametrize("build", [None, {}, {"version": 83}])
def test_missing_live_identity(tmp_path, rig, build):
    rig.op1r = build
    with pytest.raises(ValueError, match="84"):
        fm.scan(tmp_path / "scan", **LIVE)
    assert not rig.messages and not rig.takes


def test_no_mono_fallback(tmp_path, rig):
    rig.source["max_input_channels"] = 1
    with pytest.raises(ValueError, match="L/R"):
        fm.scan(tmp_path / "scan", **LIVE)
    assert not rig.messages and not rig.takes


def test_cancel_during_settling(tmp_path, rig, monkeypatch):
    def cancel(deadline):
        raise RuntimeError("cancelled")

    monkeypatch.setattr(fm.device, "wait_until", cancel)
    with pytest.raises(RuntimeError, match="cancelled"):
        fm.scan(tmp_path / "scan", return_to_start=False, **LIVE)
    assert rig.messages == [(176, 103, 1), (176, 103, 127)]
    assert not rig.locked and rig.takes == 1


def test_capture_failure(tmp_path, rig, monkeypatch):
    take = fm.capture._take

    def interrupted(*args):
        if rig.takes == 2:
            raise KeyboardInterrupt
        return take(*args)

    monkeypatch.setattr(fm.capture, "_take", interrupted)
    output = tmp_path / "scan"
    with pytest.raises(KeyboardInterrupt):
        fm.scan(output, **LIVE)
    assert rig.messages == [(176, 103, 1)] * 2 + [(176, 103, 127)] * 2
    assert len(list(output.glob("*.wav"))) == 2
    assert not rig.locked


def test_failed_return_reported(tmp_path, rig):
    send = rig.send_message

    def fail(packet):
        if packet[2] == 127:
            raise OSError("disconnected")
        send(packet)

    rig.send_message = fail
    with pytest.raises(RuntimeError, match="return incomplete"):
        fm.scan(tmp_path / "scan", steps=2, **LIVE)
    assert not rig.locked


def test_cancel_during_audio_recheck(tmp_path, rig, monkeypatch):
    cancelled = False
    select = fm.capture._select

    def recheck(device):
        nonlocal cancelled
        if rig.takes:
            cancelled = True
        return select(device)

    def check():
        if cancelled:
            raise RuntimeError("cancelled")

    monkeypatch.setattr(fm.capture, "_select", recheck)
    with fm.device.worker(check), pytest.raises(RuntimeError, match="cancelled"):
        fm.scan(tmp_path / "scan", **LIVE)
    assert rig.takes == 1 and not rig.messages


def test_send_failure_only_reverses_completed_moves(tmp_path, rig):
    send = rig.send_message

    def fail(packet):
        if rig.messages and packet[2] == 1:
            raise OSError("send failed")
        send(packet)

    rig.send_message = fail
    with pytest.raises(OSError, match="send failed"):
        fm.scan(tmp_path / "scan", **LIVE)
    assert rig.messages == [(176, 103, 1), (176, 103, 127)]
    assert not rig.locked


def test_explicit_leave_at_last_stop(tmp_path, rig):
    fm.scan(tmp_path / "scan", steps=2, return_to_start=False, **LIVE)
    assert rig.messages == [(176, 103, 1)]


def test_fm_no_encoder_if_keys_channel_missing(tmp_path, rig, monkeypatch):
    monkeypatch.setattr(fm.device, "listen", lambda *_: iter([]))
    with pytest.raises(RuntimeError, match="Help tap"):
        fm.scan(tmp_path / "untouched", **LIVE)
    assert not rig.messages and not rig.takes
    assert not (tmp_path / "untouched").exists()


def test_fractional_grid_keeps_adjacent_cells(tmp_path):
    rate = 44100
    duration = 60 / 130
    source = tmp_path / "grid.wav"
    t = np.arange(round(rate * duration * 24))
    sf.write(source, 0.15 * np.sin(2 * np.pi * 440 * t / rate), rate)
    r = fm.harvest(source, tmp_path / "cuts", bpm=130, count=24)
    assert r["unique_cells"] == 24
    intervals = sorted((round(rate * x["start"]), round(rate * x["seconds"])) for x in r["regions"])
    assert intervals[-1][0] + intervals[-1][1] == len(t)
    assert all(a + n == b for (a, n), (b, _) in itertools.pairwise(intervals))
