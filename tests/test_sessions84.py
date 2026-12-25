"""Verify prepared kits and supervised transfers without an external port."""

import json
from unittest.mock import Mock

import numpy as np
import pytest
import soundfile as sf

from op1 import device, fm, mseq, patch, patterns, perform
from op1.files import ROOT, read_json


@pytest.mark.parametrize("rate", [44100, 48000])
def test_harvest_on_grid(tmp_path, rate):
    src = tmp_path / "in.wav"
    sf.write(src, np.sin(2 * np.pi * 440 * np.arange(2 * rate) / rate) * 0.04, rate)
    r = fm.harvest(src, tmp_path / "kit", bpm=120, count=3)
    p = patch.inspect(tmp_path / "kit" / "Cuts.aif")
    assert r["unique_cells"] == 3 and r["pad_map"] == [1, 2, 3] * 8
    assert p["ranges"] == [[0, 22050], [22050, 44100], [44100, 66150]] * 8
    cells, sr = sf.read(r["audio"])
    assert sr == 44100
    for row in r["regions"]:
        assert round(row["start"] * 2) == row["start"] * 2
        assert cells[row["start_frame"]] == cells[row["end_frame_exclusive"] - 1] == 0.0
    assert json.loads((tmp_path / "kit/Map.json").read_text()) == r
    with pytest.raises(FileExistsError):
        fm.harvest(src, tmp_path / "kit", bpm=120, count=3)


@pytest.mark.parametrize(
    "bad",
    [
        {"seconds": 12, "count": 2},
        {"bpm": 120, "seconds": 0.5},
        {"count": 25},
        {"bpm": 0},
        {"seconds": 0.05},
    ],
)
def test_invalid_kit(tmp_path, bad):
    with pytest.raises(ValueError):
        fm.harvest(tmp_path / "missing", tmp_path / "out", **bad)
    assert not (tmp_path / "out").exists()


def test_no_output_if_silent(tmp_path):
    src = tmp_path / "in.wav"
    sf.write(src, np.zeros(44100), 44100)
    with pytest.raises(ValueError, match="No usable"):
        fm.harvest(src, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_seq_input_is_supervised(monkeypatch):
    monkeypatch.setattr(device, "connection", Mock(side_effect=AssertionError("no I/O")))
    spec = patterns.generate(read_json(ROOT / "examples/euclid.json"))
    preview = mseq.feed(spec)
    assert not preview["sent"] and not preview["recording_verified"]
    assert preview["may_write_private_song"] and "record arm" in preview["caution"]
    for missing in ["op1r84", "confirmed_sequencer", "allow_transport"]:
        flags = {"op1r84": True, "confirmed_sequencer": True, "allow_transport": True}
        flags[missing] = False
        with pytest.raises(ValueError):
            mseq.feed(spec, send=True, **flags)
    spec["tracks"][0]["controls"] = [[0, "cc2", 121]]
    with pytest.raises(ValueError):
        mseq.feed(spec)
    del spec["tracks"][0]["controls"]
    spec["tracks"][0]["notes"] = [[1, 1, 0.1, 58]]
    with pytest.raises(ValueError, match="leading"):
        mseq.feed(spec)


def test_control_requires_intended_transport(monkeypatch):
    monkeypatch.setattr(device, "connection", Mock(side_effect=AssertionError("no I/O")))
    for name in ["start", "continue", "seek"]:
        with pytest.raises(ValueError, match="allow-transport"):
            perform.control(name, value=0 if name == "seek" else None, send=True)
