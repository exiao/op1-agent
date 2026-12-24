import json
import struct

import pytest
import soundfile as sf

from op1 import patch
from op1.voicing import describe, vary


def chunk(tag, payload):
    return tag + struct.pack(">I", len(payload)) + payload + bytes(len(payload) % 2)


def fixture_patch(path, *, kind="synth", duplicate=False, **updates):
    # Independent big-endian AIFF, with odd-size chunks and a misleading embedded tag.
    m = patch._metadata("source", kind, 64, 2)
    m["extra"] = {"revision": 7, "opaque": [True, None, "π"]}
    m.update(updates)
    raw = json.dumps(m).encode()
    if duplicate:
        raw = b'{"fx_active":true,' + raw[1:]
    comm = struct.pack(">HIH", 1, 64, 16) + bytes.fromhex("400eac44000000000000")
    form = (
        b"AIFF"
        + chunk(b"COMM", comm)
        + chunk(b"APPL", b"testAPPLop-1!")
        + chunk(b"APPL", b"op-1" + raw)
        + chunk(b"ANNO", b"odd")
        + chunk(b"SSND", bytes(8) + bytes(range(128)))
    )
    path.write_bytes(chunk(b"FORM", form))
    return path


def test_synth_round_trip(tmp_path):
    src = fixture_patch(
        tmp_path / "old.aif",
        type="digital",
        knobs=[17408, 24320, 1535, 10240, 0, 0, 0, 0],
        fx_type="nitro",
        fx_params=[500, 15360, 15660, 10880, 1, 2, 3, 4],
    )
    original = src.read_bytes()
    edits = {
        "adsr": [576, 3648, 0, 4032],
        "knobs": [0, 5120, -32768, 9216],
        "fx_params": [64, -14336, 10323, 16448],
        "fx_active": True,
        "lfo_params": [5504, 17679, -294, 9513],
        "lfo_active": True,
        "octave": -2,
    }
    dest = tmp_path / "New.aiff"
    report = vary(src, dest, edits)
    assert report == describe(dest)
    assert src.read_bytes() == original
    expected = patch.inspect(src)["metadata"]
    for k, v in edits.items():
        if isinstance(v, list):
            expected[k][:4] = v
        else:
            expected[k] = v
    expected["name"] = "New"
    assert report["metadata"] == expected
    result = dest.read_bytes()
    assert original[8 : original.index(b"op-1{") - 4] == result[8 : result.index(b"op-1{") - 4]
    assert original[original.index(b"ANNO") :] == result[result.index(b"ANNO") :]
    assert sf.read(src, dtype="int16")[0].tolist() == sf.read(dest, dtype="int16")[0].tolist()


def test_sampler_and_kit_from_builder(tmp_path):
    wav = tmp_path / "recording.wav"
    sf.write(wav, [0.25, -0.25] * 64, 44100)
    for kind in ("synth", "drum"):
        src = tmp_path / f"{kind}.aif"
        before = patch.build(wav, src, kind)
        if kind == "synth":
            edits = {"adsr": [64, 1088, 32767, 3008]}
        else:
            edits = {"pads": {"1": {"pitch": -194}, "24": {"volume": 7116}}}
        out = tmp_path / f"{kind}2.aif"
        after = vary(src, out, edits)
        assert after["ranges"] == before["ranges"]
        assert after["encoding"] == "AIFC sowt"
        assert src.read_bytes().split(b"SSND")[1] == out.read_bytes().split(b"SSND")[1]
        m = after["metadata"]
        if kind == "synth":
            assert m["knobs"] == before["metadata"]["knobs"]
            assert m["adsr"][3] == 3008
        else:
            assert m["pitch"] == [-194] + [0] * 23
            assert m["volume"] == [8192] * 23 + [7116]


@pytest.mark.parametrize("marker", [0, 21249])
def test_iter_inspection_only(tmp_path, marker):
    src = fixture_patch(tmp_path / "iter.aif", type="iter", knobs=[100] * 4 + [marker, 0, 0, 0])
    report = describe(src)
    assert patch.inspect(src)["kind"] == "synth"
    assert not report["sample_based"] and report["editable"] == {}
    assert ("Marked" if marker else "Stock") in report["read_only"]
    with pytest.raises(ValueError, match="Read-only"):
        vary(src, tmp_path / "new.aif", {"fx_active": True})


@pytest.mark.parametrize(
    "changes",
    [
        {"duplicate": True},
        {"synth_version": True},
        {"fx_active": 1},
        {"lfo_params": [0] * 7},
        {"fx_params": [False] * 8},
        {"knobs": [0, 7, 4, 8, 0, 0, 0, 0]},
        {"extra": float("nan")},
        {"type": "unknown"},
        {"fx_type": "filter"},
        {"lfo_type": "unknown"},
        {"adsr": [-1] * 8},
        {"base_freq": 0},
        {"knobs": [65536] * 8},
    ],
)
def test_malformed_or_unverified_source(tmp_path, changes):
    src = fixture_patch(tmp_path / "old.aif", **changes)
    out = tmp_path / "new.aif"
    with pytest.raises(ValueError):
        vary(src, out, {"fx_active": True})
    assert not out.exists()


@pytest.mark.parametrize(
    "edits",
    [
        {},
        [],
        {"type": "digital"},
        {"fx_type": "cwo"},
        {"fx_active": 1},
        {"octave": True},
        {"octave": 5},
        {"adsr": [64, 100, 0, 16321]},
        {"adsr": [64, 100, False, 100]},
        {"knobs": [0, 0, 0, 1]},
        {"fx_params": [8000] * 8},
        {"lfo_params": [4000, 0, 0, 1.5]},
        {"pads": {"1": {"pitch": 0}}},
        {"fx_active": True, "fx_params": [8000, -1, 8000, 8000]},
    ],
)
def test_invalid_edits(tmp_path, edits):
    src = fixture_patch(tmp_path / "old.aif")
    dest = tmp_path / "new.aif"
    with pytest.raises(ValueError):
        vary(src, dest, edits)
    assert not dest.exists()


@pytest.mark.parametrize(
    "pads",
    [
        {},
        {"0": {"pitch": 0}},
        {"25": {"volume": 8000}},
        {"2": {"start": 0}},
        {"1": {"volume": 8193}},
        {"1": {"pitch": True}},
    ],
)
def test_pad_guards(tmp_path, pads):
    src = fixture_patch(tmp_path / "drums.aif", kind="drum")
    with pytest.raises(ValueError):
        vary(src, tmp_path / "new.aif", {"pads": pads})


def test_exclusive_local_files(tmp_path):
    src = fixture_patch(tmp_path / "old.aif")
    data = src.read_bytes()
    link = tmp_path / "alias.aif"
    link.symlink_to(src)
    for target in (src, link):
        with pytest.raises(FileExistsError):
            vary(src, target, {"fx_active": True})
    with pytest.raises(ValueError):
        describe(link)
    with pytest.raises(ValueError):
        vary(src, tmp_path / "bad.wav", {"fx_active": True})
    assert src.read_bytes() == data


def test_dbox_swap_uses_original_rows(tmp_path):
    rows = [[i] * 8 for i in range(24)]
    src = fixture_patch(tmp_path / "box.aif", kind="drum", type="dbox", dbox_data=rows)
    dest = tmp_path / "swap.aif"
    for bad in ({"volume": 8192}, {"copy_from": True}, {"copy_from": 25}):
        with pytest.raises(ValueError):
            vary(src, dest, {"pads": {"1": bad}})
    vary(src, dest, {"pads": {"1": {"copy_from": 24}, "24": {"copy_from": 1}}})
    assert patch.inspect(dest)["metadata"]["dbox_data"] == [rows[-1], *rows[1:-1], rows[0]]
