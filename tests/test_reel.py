"""Independent checks on packed tracks and their read-only marker fallback."""

import sqlite3
import struct

import numpy as np
import pytest
import soundfile as sf

from op1 import reel, tapemap


@pytest.fixture()
def spec(tmp_path):
    wav = tmp_path / "in.wav"
    x = np.zeros((441, 2), dtype=np.int16)
    x[5, 0] = -32768
    x[13, 1] = 31913
    sf.write(wav, x, 44100)
    return {
        "cuts": [0.005],
        "tracks": [
            {"name": str(i), "channel": ch, "files": [str(wav)]}
            for i, ch in enumerate(("left", "right", "mono", "right"))
        ],
    }


def test_marker_bytes_and_extraction(tmp_path, spec):
    out = tmp_path / "stage"
    r = reel.build(spec, out)
    assert r["staged_only"] and r["added_regions_per_track"] == 2
    wav = out / "tape/track_1.aif"
    with wav.open("rb") as f:
        assert f.read(4) == b"FORM"
        f.seek(112 + 15892480 * 2)
        assert f.read(12) == b"regn" + struct.pack(">II", 180, 2)
        assert list(struct.iter_unpack(">22I", f.read()))[1][5:8] == (220, 0, 441)
    y, rate = sf.read(wav, frames=441, dtype="int16")
    assert y[5] == -32768 and rate == 44100
    report = tapemap.extract(out, tmp_path / "clips")
    assert len(report["clips"]) == 8 and report["clip_source"] == "AIFF regn"
    assert [k["stop_frame"] for k in report["clips"]] == [220, 441] * 4
    assert np.array_equal(
        np.concatenate(
            [sf.read(tmp_path / "clips" / c["file"], dtype="int16")[0] for c in report["clips"][:2]]
        ),
        y,
    )
    with pytest.raises(FileExistsError):
        reel.build(spec, out)
    with sqlite3.connect(out / "tape.db") as db:
        db.executescript(
            "CREATE TABLE clips(id,ch,start,stop); INSERT INTO clips VALUES(0,0,2,3); CREATE TABLE tape(loop,loop_in,loop_out,pos,track);"
        )
    with pytest.raises(ValueError, match="disagree"):
        tapemap.describe(out)


def test_protect_all_tracks_including_unmarked_pcm(tmp_path, spec):
    src = tmp_path / "src"
    reel.build(spec, src)
    with pytest.raises(ValueError, match="overlap"):
        reel.build(spec, tmp_path / "try", base=src, at=0.002)
    with pytest.raises(ValueError, match="outside"):
        reel.build(spec, src / "no", base=src, at=1)
    # Simulate audible data with no marker on last track. Earlier outputs must roll back.
    with (src / "tape/track_4.aif").open("r+b") as f:
        f.seek(112 + 44100 * 2)
        f.write(b"\x01\0")
    with pytest.raises(ValueError, match="zero-filled"):
        reel.build(spec, tmp_path / "try", base=src, at=1)
    assert not (tmp_path / "try").exists()
    r = reel.build(spec, tmp_path / "ok", base=src, at=2)
    assert r["base_clip_count"] == 8 and r["boundaries_frames"] == [88200, 88420, 88641]
    track, _ = sf.read(tmp_path / "ok/tape/track_4.aif", frames=89200, dtype="int16")
    assert track[44100] == 1 and track[13] == track[88213] == 31913


@pytest.mark.parametrize("cuts", [[0.001, 0.001], [0], [0.012], [-1], [float("nan")]])
def test_bad_cuts(tmp_path, spec, cuts):
    with pytest.raises(ValueError):
        reel.build({**spec, "cuts": cuts}, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_clip_and_mismatch(tmp_path, spec):
    spec["tracks"][0]["gain"] = 1.1
    with pytest.raises(ValueError, match="clip"):
        reel.build(spec, tmp_path / "out")
    spec["tracks"][0]["gain"] = 0.95
    wav = tmp_path / "bad.wav"
    sf.write(wav, np.zeros(43), 44100)
    spec["tracks"][2]["files"] = [str(wav)]
    with pytest.raises(ValueError, match="length"):
        reel.build(spec, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("issue", ["unsupported", "count", "order"])
def test_reject_inconsistent_regn(tmp_path, spec, issue):
    src = tmp_path / "src"
    reel.build(spec, src)
    with (src / "tape/track_4.aif").open("r+b") as f:
        f.seek(112 + 15892480 * 2 + {"unsupported": 12, "count": 8, "order": 12 + 88 + 20}[issue])
        f.write(struct.pack(">I", 6))
    with pytest.raises(ValueError):
        tapemap.describe(src)


def test_missing_markers_rejected_on_nonempty_audio(tmp_path, spec):
    src = tmp_path / "src"
    reel.build(spec, src)
    path = src / "tape" / "track_4.aif"
    end = 112 + 15892480 * 2
    with path.open("r+b") as f:
        f.seek(4)
        f.write(struct.pack(">I", end - 8))
        f.truncate(end)
    report = tapemap.describe(src)
    assert report["coverage_warning"] and report["unmarked_audio_without_database"] == [4]
    assert report["unoccupied_all_tracks"] == [] and not report["zero_pcm_whole_seconds"]
    with pytest.raises(ValueError, match="Unmarked audio"):
        reel.build(spec, tmp_path / "copy", base=src, at=1)
    with path.open("r+b") as f:
        f.seek(112)
        f.write(bytes(882))
    assert tapemap.describe(src)["unmarked_silent_tracks"] == [4]
