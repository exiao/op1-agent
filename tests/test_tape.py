import json
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from op1.tape import edit


def take(path, samples, rate=8000):
    sf.write(
        path,
        np.array(samples, dtype="int16"),
        rate,
        subtype="PCM_16",
        format="AIFF" if str(path).endswith(".aif") else "WAV",
    )
    return str(path)


def test_cut_stays_in_time_and_paste_uses_snapshot(tmp_path):
    source = tmp_path / "track_1.aif"
    tracks = {"1": take(source, [10, 20, 30, 40, 50])}
    before = source.read_bytes()
    output = tmp_path / "out.aif"
    report = edit(
        {
            "tracks": tracks,
            "operations": [
                {"op": "cut", "track": "1", "start": 1 / 8000, "end": 3 / 8000},
                {"op": "paste", "track": "1", "at": 4 / 8000},
                {"op": "export", "track": "1"},
            ],
        },
        output,
    )
    assert source.read_bytes() == before
    assert report["frames"] == 6
    assert sf.info(output).format == "AIFF"
    assert sf.info(output).subtype == "PCM_16"
    audio, rate = sf.read(output, dtype="int16")
    assert rate == 8000
    np.testing.assert_array_equal(audio, [10, 0, 0, 40, 20, 30])


def test_cross_track_gap_trim_and_saturation(tmp_path):
    tracks = {
        "1": take(tmp_path / "a.wav", [-30000, 30000]),
        "2": take(tmp_path / "b.wav", [0, -5000, 5000]),
    }
    output = tmp_path / "out.wav"
    edit(
        {
            "tracks": tracks,
            "operations": [
                {"op": "copy", "track": "1", "start": 0, "end": 2 / 8000},
                {"op": "overdub", "track": "2", "at": 1 / 8000},
                {"op": "paste", "track": "2", "at": 4 / 8000},
                {"op": "trim", "track": "2", "start": 1 / 8000, "end": 5 / 8000},
                {"op": "export", "track": "2"},
            ],
        },
        output,
    )
    np.testing.assert_array_equal(sf.read(output, dtype="int16")[0], [-32768, 32767, 0, -30000])


def test_example_loop_mix_and_short_track_padding(tmp_path, monkeypatch):
    spec = json.loads((Path(__file__).resolve().parents[1] / "examples/edit.json").read_text())
    monkeypatch.chdir(tmp_path)
    take("track_1.aif", [1000] * 44100, 44100)
    take("track_2.wav", [200] * 88200, 44100)
    result = edit(spec, Path("mix.wav"))
    audio, rate = sf.read(result["path"], dtype="int16")
    assert rate == 44100
    assert audio.shape == (176400, 2)
    np.testing.assert_array_equal(audio[:, 0], np.repeat([500, 0], [44100, 132300]))
    np.testing.assert_array_equal(audio[:, 1], np.repeat([100, 600], [44100, 132300]))


EXPORT = {"op": "export", "track": "1"}


@pytest.mark.parametrize(
    "operations",
    [
        [{"op": "paste", "track": "1", "at": 0}, EXPORT],
        [{"op": "cut", "track": "1", "start": -1, "end": 1}, EXPORT],
        [{"op": "copy", "track": "1", "start": 0, "end": 2}, EXPORT],
        [{"op": "loop", "track": "1", "start": 0, "end": 1, "count": 361}, EXPORT],
        [{"op": "trim", "track": "1", "start": 0, "end": float("nan")}, EXPORT],
        [{"op": "mixdown", "tracks": {"1": {"gain": float("inf")}}}],
        [{"op": "mixdown", "tracks": {"1": {"pan": 2}}}],
        [EXPORT, EXPORT],
        [dict(EXPORT, typo=True)],
        [dict(EXPORT, track="5")],
    ],
)
def test_bad_operations_leave_no_output(tmp_path, operations):
    path = take(tmp_path / "a.wav", [1] * 8000)
    with pytest.raises(ValueError):
        edit({"tracks": {"1": path}, "operations": operations}, tmp_path / "out.wav")
    assert not (tmp_path / "out.wav").exists()


def test_no_clobber_or_symlink_following(tmp_path):
    source = tmp_path / "a.wav"
    spec = {"tracks": {"1": take(source, [99])}, "operations": [EXPORT]}
    before = source.read_bytes()
    link = tmp_path / "link.wav"
    link.symlink_to(source)
    for target in (source, link):
        with pytest.raises(FileExistsError):
            edit(spec, target)
    assert source.read_bytes() == before


def test_mismatched_rates(tmp_path):
    tracks = {"1": take(tmp_path / "a.wav", [1]), "2": take(tmp_path / "b.wav", [1], 44100)}
    with pytest.raises(ValueError, match="rates"):
        edit({"tracks": tracks, "operations": [EXPORT]}, tmp_path / "out.wav")


def test_reject_foreign_filesystem_before_creation(tmp_path, monkeypatch):
    import os
    import stat
    from types import SimpleNamespace

    spec = {"tracks": {"1": take(tmp_path / "a.wav", [1])}, "operations": [EXPORT]}
    folder = tmp_path / "external"
    folder.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(folder)
    inode = folder.stat().st_ino
    real_fstat = os.fstat

    def fake_mount(fd):
        info = real_fstat(fd)
        if stat.S_ISDIR(info.st_mode) and info.st_ino == inode:
            return SimpleNamespace(st_dev=-1)
        return info

    monkeypatch.setattr(os, "fstat", fake_mount)
    with pytest.raises(ValueError, match="startup disk"):
        edit(spec, alias / "out.wav")
    assert not list(folder.iterdir())


def test_export_all_tracks_cut_and_paste_and_short_fades(tmp_path):
    saved = tmp_path / "stems"
    spec = {
        "tracks": {
            "1": take(tmp_path / "one.wav", [10, 20, 30, 40]),
            "2": take(tmp_path / "two.wav", [0] * 4),
        },
        "operations": [
            {"op": "cut", "track": "1", "start": 0, "end": 4 / 8000},
            {"op": "paste", "track": "2", "at": 0},
            {"op": "reverse", "track": "2", "start": 0, "end": 4 / 8000},
            {"op": "fade", "track": "2", "start": 0, "end": 2 / 8000, "from": 0, "to": 1},
            {"op": "stems"},
        ],
    }
    edit(spec, saved)
    np.testing.assert_array_equal(sf.read(saved / "track_1.aif", dtype="int16")[0], [0] * 4)
    np.testing.assert_array_equal(sf.read(saved / "track_2.aif", dtype="int16")[0], [0, 30, 20, 10])
    with pytest.raises(FileExistsError):
        edit(spec, saved)


def test_fractional_loop_is_on_the_beat_after_many_repeats(tmp_path):
    source = tmp_path / "click.wav"
    click = np.zeros(44100, dtype="int16")
    click[0] = 20000
    sf.write(source, click, 44100)
    spec = {
        "bpm": 76,
        "tracks": {"1": str(source)},
        "operations": [{"op": "loop", "track": "1", "start": 0, "end": 1, "count": 63}, EXPORT],
    }
    path = tmp_path / "loop.aif"
    result = edit(spec, path)
    assert result["frames"] == round(63 * 60 * 44100 / 76)
    np.testing.assert_array_equal(
        np.flatnonzero(sf.read(path)[0]), [round(i * 44100 * 60 / 76) for i in range(63)]
    )


def test_physical_tape_tail_in_beats(tmp_path):
    frames = 0xF28000
    source = tmp_path / "track_1.aif"
    samples = np.zeros(frames, dtype="int16")
    samples[-4:] = [123, -456, 789, 111]
    sf.write(source, samples, 44100, format="AIFF", subtype="PCM_16")

    def beat(offset):
        return (frames + offset) * 2 / 44100

    spec = {
        "tracks": {"1": str(source)},
        "bpm": 120,
        "operations": [
            {"op": "loop", "track": "1", "start": beat(-4), "end": beat(-2), "count": 2},
            {"op": "trim", "track": "1", "start": beat(-4), "end": beat(0)},
            {"op": "stems"},
        ],
    }
    saved = tmp_path / "stems"
    edit(spec, saved)
    audio, rate = sf.read(saved / "track_1.aif", dtype="int16")
    assert rate == 44100
    np.testing.assert_array_equal(audio, [123, -456, 123, -456])
    np.testing.assert_array_equal(sf.read(source, dtype="int16")[0], samples)


@pytest.mark.parametrize(
    "fmt, frames", [("WAV", 0xF28000), ("AIFF", 0xF28001), ("AIFF", 360 * 44100 + 1)]
)
def test_no_extra_time_for_other_audio(tmp_path, fmt, frames):
    source = tmp_path / ("take.wav" if fmt == "WAV" else "track_1.aif")
    sf.write(source, np.zeros(frames, dtype="int16"), 44100, format=fmt, subtype="PCM_16")
    with pytest.raises(ValueError, match="360 seconds"):
        edit({"tracks": {"1": str(source)}, "operations": [EXPORT]}, tmp_path / "out.aif")
