import json
import struct
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from op1.patch import build, inspect


def recording(tmp_path, samples=44100, rate=44100):
    source = tmp_path / "radio.wav"
    sf.write(source, np.arange(samples, dtype=np.int16), rate)
    return source


def payload(path):
    # Walk the fixed output layout independently of the production parser.
    data = path.read_bytes()
    assert data[:4] == b"FORM" and data[8:16] == b"AIFCFVER"
    assert struct.unpack_from(">I", data, 4)[0] == len(data) - 8
    assert data[20:28] == bytes.fromhex("a2805140") + b"COMM"
    assert data[50:54] == b"sowt"
    tag, size, signature = struct.unpack_from(">4sI4s", data, 96)
    assert (tag, signature) == (b"APPL", b"op-1")
    assert data[104 + size : 108 + size] == b"SSND"
    return json.loads(data[108 : 104 + size])


def test_uneven_drum_preserves_pcm_and_covers_each_frame(tmp_path):
    src = recording(tmp_path, 44101)
    dest = tmp_path / "hits.aif"
    result = build(src, dest, "drum", 3)
    assert inspect(dest) == result
    patch = payload(dest)
    assert patch["type"] == "drum" and patch["drum_version"] == 2
    assert patch["name"] == "hits"
    assert patch["volume"] == [8192] * 24
    decoded, rate = sf.read(dest, dtype="int16")
    assert rate == 44100
    np.testing.assert_array_equal(decoded, np.arange(44101, dtype=np.int16))
    starts = np.rint(np.array(patch["start"]) * 12 * 44100 / 2**31)
    ends = np.rint(np.array(patch["end"]) * 12 * 44100 / 2**31)
    assert starts.tolist() == [0, 14700, 29400] * 8
    assert ends.tolist() == [14699, 29399, 44100] * 8
    assert result["ranges"] == [[0, 14700], [14700, 29400], [29400, 44101]] * 8


def test_factory_neoprene_coordinates(tmp_path):
    # First boundary and final frame of the OS 246 factory kit.
    dest = tmp_path / "kit.aif"
    build(recording(tmp_path, 6297 * 2), dest, "drum", 2)
    patch = payload(dest)
    assert abs(patch["end"][0] - 25549048) <= 3
    assert abs(patch["start"][1] - 25553106) <= 3
    dest = tmp_path / "whole.aif"
    build(recording(tmp_path, 253549), dest, "drum")
    assert abs(payload(dest)["end"][-1] - 1028893014) <= 3


@pytest.mark.parametrize("frames,end", [(20586, 2550), (77151, 9555), (264600, 32767)])
def test_factory_v2_sampler_end(tmp_path, frames, end):
    dest = tmp_path / "keys.aiff"
    build(recording(tmp_path, frames), dest, "synth")
    patch = payload(dest)
    assert patch["type"] == "sampler" and patch["synth_version"] == 2
    assert patch["knobs"][:4] == [0, 0, end, end]
    assert inspect(dest)["frames"] == frames


def test_48k_stereo_downmix_and_alias_rejection(tmp_path):
    src = tmp_path / "input.wav"
    dest = tmp_path / "sample.aif"
    t = np.arange(48000) / 48000
    sf.write(
        src, np.column_stack((np.sin(2 * np.pi * 440 * t), np.sin(2 * np.pi * 23500 * t))), 48000
    )
    build(src, dest, "synth")
    audio, rate = sf.read(dest)
    assert len(audio) == rate == 44100
    expected = 0.5 * np.sin(2 * np.pi * 440 * np.arange(rate) / rate)
    assert np.max(abs(audio - expected)[100:-100]) < 0.001


def test_maximum_drum_and_out_of_bounds_metadata(tmp_path):
    dest = tmp_path / "long.aif"
    build(recording(tmp_path, 529200), dest, "drum", 24)
    assert inspect(dest)["ranges"][-1] == [507150, 529200]
    data = dest.read_bytes()
    old = str(payload(dest)["end"][-1]).encode()
    bad = tmp_path / "bad.aif"
    bad.write_bytes(data.replace(old, b"2147483647"))
    with pytest.raises(ValueError, match="outside"):
        inspect(bad)


@pytest.mark.parametrize(
    "kind,count,frames,rate",
    [
        ("synth", 2, 100, 44100),
        ("drum", 25, 100, 44100),
        ("drum", 0, 100, 44100),
        ("synth", 1, 264601, 44100),
        ("drum", 1, 576001, 48000),
        ("synth", 1, 100, 22050),
        ("drum", 24, 10, 44100),
        ("other", 1, 100, 44100),
    ],
)
def test_invalid_requests_leave_no_output(tmp_path, kind, count, frames, rate):
    dest = tmp_path / "bad.aif"
    with pytest.raises(ValueError):
        build(recording(tmp_path, frames, rate), dest, kind, count)
    assert not dest.exists()


def test_protected_paths(tmp_path):
    src = recording(tmp_path)
    dest = tmp_path / "taken.aif"
    dest.write_bytes(b"keep")
    link = tmp_path / "alias.aif"
    link.symlink_to(dest)
    for target in (dest, link):
        with pytest.raises(FileExistsError):
            build(src, target, "synth")
    assert dest.read_bytes() == b"keep"
    with pytest.raises(ValueError, match="local"):
        build(src, Path("/Volumes/fictional/sample.aif"), "synth")


def test_missing_signature_and_truncation(tmp_path):
    dest = tmp_path / "kit.aif"
    build(recording(tmp_path), dest, "drum")
    data = dest.read_bytes()
    for name, damaged in [("short", data[:-1]), ("missing", data.replace(b"op-1", b"oops"))]:
        path = tmp_path / name
        path.write_bytes(damaged)
        with pytest.raises(ValueError):
            inspect(path)


def test_invalid_sampler_endpoint(tmp_path):
    dest = tmp_path / "sample.aif"
    build(recording(tmp_path), dest, "synth")
    bad = tmp_path / "bad.aif"
    bad.write_bytes(dest.read_bytes().replace(b",5462,5462,", b",5462,9999,"))
    with pytest.raises(ValueError, match="outside"):
        inspect(bad)


def test_different_filesystem_refused_before_creation(tmp_path, monkeypatch):
    import os
    from types import SimpleNamespace

    src = recording(tmp_path)
    dest = tmp_path / "local.aif"
    output = tmp_path / "output"
    output.mkdir()
    real_stat = os.fstat
    inode = output.stat().st_ino

    def fake_stat(fd):
        info = real_stat(fd)
        return SimpleNamespace(st_dev=-1) if info.st_ino == inode else info

    monkeypatch.setattr(os, "fstat", fake_stat)
    with pytest.raises(ValueError, match="startup disk"):
        build(src, output / dest.name, "drum")
    assert not list(output.iterdir())


def test_real_device_dbox_layout_uses_drum_version_and_half_rate_placeholder(tmp_path):
    # No user content. Rebuild just the layout seen in the original's user folder.
    def chunk(tag, data):
        return tag + struct.pack(">I", len(data)) + data + b"\0" * (len(data) % 2)

    info = {
        "type": "dbox",
        "drum_version": 2,
        "dbox_data": [[0] * 8 for _ in range(24)],
        "dyna_env": [0] * 8,
    }
    audio = bytes(28896 * 2)
    comm = (
        struct.pack(">HIH", 1, 28896, 16) + bytes.fromhex("400dac44000000000000") + b"sowt\x00\x00"
    )
    body = (
        b"AIFC"
        + chunk(b"FVER", bytes.fromhex("a2805140"))
        + chunk(b"COMM", comm)
        + chunk(b"APPL", b"op-1" + json.dumps(info).encode())
        + chunk(b"SSND", bytes(8) + audio)
    )
    path = tmp_path / "drum.aif"
    path.write_bytes(chunk(b"FORM", body))
    report = inspect(path)
    assert report["sample_rate"] == 22050 and report["seconds"] == pytest.approx(28896 / 22050)
    assert report["kind"] == "drum" and not report["sample_based"]
