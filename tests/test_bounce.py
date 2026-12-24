"""Exercise the public pass workflow while substituting only hardware endpoints."""

from contextlib import contextmanager
from types import SimpleNamespace

import mido
import numpy as np
import pytest
import soundfile as sf

from op1 import bounce, capture, device, perform
from op1.cli import _parser, run


@pytest.fixture
def song():
    return {
        "bpm": 120,
        "bars": 1,
        "tracks": [
            {"name": "keys", "kind": "synth", "slot": 7, "notes": [[0, "C4", 0.4, 45]]},
            {"name": "beat", "kind": "drum", "slot": 4, "notes": [[1, 1, 0.1, 48]]},
        ],
    }


@pytest.fixture
def rig(monkeypatch):
    sent = []
    onsets = []
    out = SimpleNamespace(op1r={"version": 84}, send_message=sent.append)
    source = {"name": "OP-1", "max_input_channels": 6, "default_samplerate": 44100}

    @contextmanager
    def connect():
        yield None, out

    def record(path, seconds, *, perform, device):
        assert device == "OP-1"
        perform()
        wav = np.full((round(seconds * 44100), 2), 0.012)
        delay = 0.085 if path.name == "raw_1.wav" else 0.088
        pos = round((onsets.pop(0) + delay) * 44100)
        wav[pos : pos + 16] += [0.25, 0.15]
        sf.write(path, wav, 44100)
        return {"overflow": False, "clipping": False}

    def schedule(endpoint, events, seconds):
        assert endpoint is out and seconds == 2
        onsets.append(next(t for t, msg in events if msg[0] & 0xF0 == 0x90))
        sent.extend(packet for _, packet in events)
        return {"max_late_ms": 0}

    monkeypatch.setattr(device, "connection", connect)
    monkeypatch.setattr(device, "wait_until", lambda _: None)
    monkeypatch.setattr(perform, "_run", schedule)
    monkeypatch.setattr(capture, "_select", lambda _: source)
    monkeypatch.setattr(capture, "record", record)
    return sent, out, source


def test_bounce_preview_is_offline(song, tmp_path, monkeypatch):
    import json

    spec = tmp_path / "score.json"
    spec.write_text(json.dumps(song))
    monkeypatch.setattr(capture, "_select", lambda _: pytest.fail("unexpected recording"))
    dest = tmp_path / "music"
    result = run(_parser().parse_args(["bounce", str(spec), str(dest)]))
    assert not result["sent"] and not dest.exists()
    with pytest.raises(ValueError, match="op1r84"):
        bounce.bounce(song, dest, send=True)
    del song["tracks"][1]["slot"]
    with pytest.raises(ValueError, match="needs a hardware slot"):
        bounce.bounce(song, dest, send=True, op1r84=True)


def test_wrong_target_never_gets_keys(song, tmp_path, rig):
    sent, out, source = rig
    for version in (None, {"version": 83}):
        out.op1r = version
        with pytest.raises(ValueError, match="IDENT"):
            bounce.bounce(song, tmp_path / "test", send=True, op1r84=True)
    source["max_input_channels"] = 2
    with pytest.raises(ValueError, match="six-channel"):
        bounce.bounce(song, tmp_path / "test", send=True, op1r84=True)
    assert not sent and not (tmp_path / "test").exists()


def test_aligned_passes_with_midi(song, tmp_path, rig):
    sent, _, _ = rig
    dest = tmp_path / "full"
    result = bounce.bounce(song, dest, send=True, op1r84=True, channel=2, tail=0)
    assert result["sent"] and not result["transport"]
    assert [m for m in sent if m[0] == 0xB1 and m[2]] == [
        (0xB1, 7, 127),
        (0xB1, 24, 127),
        (0xB1, 8, 127),
        (0xB1, 21, 127),
    ]
    assert [m[1] for m in sent if m[0] == 0x91] == [60, 53]
    assert not any(m[0] >= 0xF0 for m in sent)
    assert len(mido.MidiFile(dest / "song.mid").tracks) == 3
    for n, at in [(1, 88), (2, 22271)]:
        y, sr = sf.read(dest / f"stem_{n}.wav")
        assert y.shape == (88200, 2) and sr == 44100
        assert abs(np.flatnonzero(y[:, 0] > 0.1)[0] - at) <= 1
        assert np.max(np.abs(y.mean(axis=0))) < 1e-5
        assert y[at + 1, 0] > y[at + 1, 1] > 0.1
    mix, _ = sf.read(result["mix"])
    assert np.abs(mix).max() == pytest.approx(0.87, abs=1e-5)
    before = list(sent)
    with pytest.raises(FileExistsError):
        bounce.bounce(song, dest, send=True, op1r84=True)
    assert before == sent


def test_constant_dc_cannot_count_as_sound(tmp_path):
    path = tmp_path / "dc.wav"
    sf.write(path, np.full((44100, 2), 0.012), 44100)
    with pytest.raises(ValueError, match="AC signal"):
        bounce._stem(path, 0, 44100)


def test_muted_parts_are_silent_on_the_device(song, tmp_path, rig):
    sent, _, _ = rig
    song["tracks"][1]["gain"] = 0
    info = bounce.bounce(song, tmp_path / "one", send=True, op1r84=True)
    assert info["skipped_muted"] == ["beat"]
    assert [m[1] for m in sent if m[0] == 0x90] == [60]
    song["tracks"][0]["gain"] = 0
    with pytest.raises(ValueError, match="muted"):
        bounce.bounce(song, tmp_path / "silent", send=True, op1r84=True)


def test_trim_risk_is_reported(tmp_path):
    path = tmp_path / "early.wav"
    y = np.zeros((44100, 2))
    y[256:300] = 0.4
    y[4200:4400] = 0.5
    sf.write(path, y, 44100)
    assert bounce._stem(path, 3500, 40000)[1]["signal_before_trim"]
    assert not bounce._stem(path, 128, 40000)[1]["signal_before_trim"]
