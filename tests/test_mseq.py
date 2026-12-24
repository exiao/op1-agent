import json
from struct import pack_into
from zlib import crc32

import mido
import pytest

from op1.mseq import build, inspect


def score(**overrides):
    track = {"name": "keys", "kind": "synth", "notes": [[3, "C4", 1, 99]], **overrides}
    return {"bpm": 120, "bars": 1, "tracks": [track]}


def checksum(data, start, end, offset):
    pack_into("<I", data, offset, 0)
    pack_into("<I", data, offset, crc32(data[start:end]))


def fixture_bytes():
    # Track 4, page 1, file slot 8. Stale free space and slot tails are outside both CRCs.
    data = bytearray(4096 + 9 * 512)
    data[:8] = b"MSEQ\x01\0\0\0"
    data[15] = 15
    data[23] = 0x92
    data[24:1976] = b"\xff" * 1952
    data[1490:1492] = b"\x08\0"
    data[1977] = 1
    checksum(data, 0, 2236, 2232)
    data[4096:] = b"\xaa" * (9 * 512)
    data[8192:8224] = bytes.fromhex(
        "4d53 0800 03 02 01 00 0100 ffff 00000000 0000 00 3c 40 04 0000 ffff 01 01 00 09 0000"
    )
    checksum(data, 8192, 8224, 8204)
    return data


def test_sparse_copy(tmp_path):
    path = tmp_path / "copy.mseq"
    path.write_bytes(fixture_bytes())
    report = inspect(path, bpm=90)
    track = report["tracks"][3]
    assert track["channel"] == 16
    assert track["input"] == "midi" and track["input_channel"] == 10
    note, cc = track["events"]
    assert note["blocks"] == 0 and note["duration_samples"] == 512
    assert note["sample"] == 65536 and note["beat"] == pytest.approx(65536 / 29400)
    assert note["output_channel"] == 5
    assert cc["sample"] == 131071 and cc["output_channel"] == 10 and cc["value"] == 0
    assert path.read_bytes() == fixture_bytes()


def test_disk_layout_and_midi(tmp_path):
    path = tmp_path / "phrase.mseq"
    mid = tmp_path / "phrase.mid"
    spec = score(dest="midi", channel=16, input="midi", input_channel=8, controls=[[3, "cc2", 127]])
    report = build(spec, path)
    data = path.read_bytes()
    assert len(data) == 4608
    assert data[:24] == bytes.fromhex("4d534551 01000000 02000000 0f010203 00000000 72000000")
    assert data[24:28] == b"\xff\xff\0\0" and data[1976] == 1
    assert data[4096:4108] == bytes.fromhex("4d53 0000 00 02 01 00 0100 ffff")
    assert data[4112:4128] == bytes.fromhex("6602 01 02 7f 07 0000 6602 00 3c 63 00 5901")
    assert data[2232:2236] == crc32(data[:2232] + bytes(4)).to_bytes(4, "little")
    assert data[4108:4112] == crc32(data[4096:4108] + bytes(4) + data[4112:4128]).to_bytes(
        4, "little"
    )
    assert json.loads(json.dumps(report)) == inspect(path)
    assert inspect(path, midi=mid)["midi"] == str(mid)
    events = [e for e in mido.MidiFile(mid).tracks[1] if not e.is_meta]
    assert [(e.type, e.channel, e.time) for e in events] == [
        ("control_change", 15, 2880),
        ("note_on", 15, 0),
        ("note_off", 15, 961),
    ]
    with pytest.raises(FileExistsError):
        inspect(path, midi=mid)


def test_chain_and_muted_track(tmp_path):
    path = tmp_path / "dense.mseq"
    spec = score(notes=[], controls=[[i / 100, "cc1", i] for i in reversed(range(125))])
    spec["tracks"].append(
        {"name": "kit", "kind": "drum", "pads": {"1": "X... .... .... ...."}, "mute": True}
    )
    build(spec, path)
    report = inspect(path)
    assert report["slots"] == 4
    first, second = report["tracks"][:2]
    assert [e["value"] for e in first["events"]] == list(range(125))
    assert second["mute"] and second["events"][0]["note"] == 53
    assert path.read_bytes()[4106:4108] == b"\x01\0"


@pytest.mark.parametrize(
    ("offset", "value"),
    [
        (19, 2),
        (1977, 3),
        (1490, 9),
        (8196, 2),
        (8197, 63),
        (8198, 2),
        (8202, 8),
        (8210, 2),
        (8211, 128),
        (8212, 0),
        (8213, 16),
        (8222, 1),
    ],
)
def test_reject_even_with_valid_checksums(tmp_path, offset, value):
    data = fixture_bytes()
    data[offset] = value
    checksum(data, 0, 2236, 2232)
    checksum(data, 8192, 8224, 8204)
    path = tmp_path / "bad.mseq"
    path.write_bytes(data)
    with pytest.raises(ValueError):
        inspect(path)


def test_damage_and_file_guards(tmp_path):
    path = tmp_path / "bad.mseq"
    data = fixture_bytes()
    for bad in (data[:-1], data[:4096], bytes(4096 + 2048 * 512 + 1)):
        path.write_bytes(bad)
        with pytest.raises(ValueError):
            inspect(path)
    for offset in (8, 8211):
        bad = data.copy()
        bad[offset] ^= 1
        path.write_bytes(bad)
        with pytest.raises(ValueError, match="CRC"):
            inspect(path)
    with pytest.raises(FileExistsError):
        build(score(), path)
    assert path.read_bytes() == bad
    link = tmp_path / "link.mseq"
    link.symlink_to(path)
    with pytest.raises(ValueError, match="regular"):
        inspect(link)
    with pytest.raises(ValueError):
        build(score(), tmp_path / "song.wav")


@pytest.mark.parametrize(
    "options",
    [
        {"channel": 0},
        {"input_channel": 17},
        {"mute": 1},
        {"dest": "unknown"},
        {"controls": [[0, "pitch", 1]]},
        {"controls": [[0, "cc0", 1]]},
        {"dest": "seq", "controls": [[0, "cc1", 1]]},
        {"program": 3},
    ],
)
def test_reject_unsupported_spec(tmp_path, options):
    path = tmp_path / "bad.mseq"
    with pytest.raises(ValueError):
        build(score(**options), path)
    assert not path.exists()


def test_length_overflow_and_short_note(tmp_path):
    path = tmp_path / "bounds.mseq"
    spec = score(notes=[[0, 60, 191]])
    spec["bars"] = 48
    with pytest.raises(ValueError, match="blocks"):
        build(spec, path)
    assert not path.exists()
    assert build(score(notes=[[0, 60, 1 / 960]]), path)["tracks"][0]["events"][0]["blocks"] == 1


def test_untrusted_cc_inspect_only(tmp_path):
    path = tmp_path / "copy.mseq"
    mid = tmp_path / "copy.mid"
    data = fixture_bytes()
    data[8219] = 123
    checksum(data, 8192, 8224, 8204)
    path.write_bytes(data)
    assert inspect(path)["tracks"][3]["events"][1]["cc"] == 123
    with pytest.raises(ValueError, match="unsupported"):
        inspect(path, midi=mid)
    assert not mid.exists()


def test_header_only_and_last_position(tmp_path):
    path = tmp_path / "last.mseq"
    data = fixture_bytes()
    data[1490:1492] = b"\xff\xff"
    data[1977] = 0
    checksum(data, 0, 2236, 2232)
    path.write_bytes(data[:2236])
    assert inspect(path)["slots"] == 0
    data[1977] = 1
    pack_into("<H", data, 1488 + 242 * 2, 8)
    checksum(data, 0, 2236, 2232)
    data[8200] = 242
    for offset in (0xBFA0, 0xBFA1):
        pack_into("<H", data, 8216, offset)
        checksum(data, 8192, 8224, 8204)
        path.write_bytes(data)
        if offset == 0xBFA0:
            assert inspect(path)["tracks"][3]["events"][-1]["sample"] == 0xF2BFA0
        else:
            with pytest.raises(ValueError, match="position"):
                inspect(path)


def test_cache_limit_and_chain_order(tmp_path):
    path = tmp_path / "many.mseq"
    spec = score(notes=[], controls=[[i / 100, "cc1", 1] for i in range(63)])
    build(spec, path)
    data = bytearray(path.read_bytes())
    pack_into("<H", data, 4624, 1)
    checksum(data, 4608, 4632, 4620)
    path.write_bytes(data)
    with pytest.raises(ValueError, match="order"):
        inspect(path)
    dense = score(notes=[], controls=[[0, "cc1", 1]] * 5953)
    with pytest.raises(ValueError, match="cache"):
        build(dense, tmp_path / "dense.mseq")


def test_midi_retrigger_and_mute(tmp_path):
    path = tmp_path / "repeat.mseq"
    mid = tmp_path / "repeat.mid"
    spec = score(notes=[[0, 60, 1], [1, 60, 1]])
    spec["tracks"].append({"name": "silent", "kind": "synth", "notes": [[0, 70, 1]], "mute": True})
    build(spec, path)
    inspect(path, midi=mid)
    midi = mido.MidiFile(mid)
    assert len(midi.tracks) == 4
    assert [(m.type, m.note, m.time) for m in midi.tracks[1] if not m.is_meta] == [
        ("note_on", 60, 0),
        ("note_off", 60, 960),
        ("note_on", 60, 0),
        ("note_off", 60, 961),
    ]
