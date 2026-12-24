import json
import sqlite3
import struct
import wave
from contextlib import closing

import pytest

from op1.tapemap import describe, extract


def _aiff(samples, little):
    def chunk(tag, data):
        return tag + struct.pack(">I", len(data)) + data + b"\0" * (len(data) % 2)

    comm = struct.pack(">HIH", 1, len(samples), 16) + bytes.fromhex("400eac44000000000000")
    pcm = struct.pack(("<" if little else ">") + f"{len(samples)}h", *samples)
    form = (b"AIFC" if little else b"AIFF") + chunk(b"ANNO", b"x")
    form += chunk(b"COMM", comm + (b"sowt\0\0" if little else b""))
    form += chunk(b"SSND", struct.pack(">II", 2, 0) + b"xx" + pcm)
    return chunk(b"FORM", form)


def _sql(root, script):
    with closing(sqlite3.connect(root / "tape.db")) as db:
        db.executescript(script)


@pytest.fixture
def backup(tmp_path):
    root = tmp_path / "Files"
    (root / "tape").mkdir(parents=True)
    _sql(
        root,
        """
        CREATE TABLE clips(id, ch, start, stop);
        INSERT INTO clips VALUES (7,3,7,8),(0,0,0,2),(3,0,2,3),(4,1,1,5);
        CREATE TABLE tape(loop,loop_in,loop_out,pos,track);
        INSERT INTO tape VALUES (1,0,8,2,3);
    """,
    )
    for track in range(1, 5):
        samples = [-32768, 32767, -20, 3, 4, 5, 6, -track]
        (root / "tape" / f"track_{track}.aif").write_bytes(_aiff(samples, track == 1))
    return root


def test_snapshot_intersections_and_boundaries(backup):
    report = describe(backup)
    assert report["snapshot_only"] is True
    tape = report["tape"]
    assert tape["pos_raw"] == 2 and tape["pos_unit"] == "unknown"
    assert {"playhead_seconds", "playhead_frame"}.isdisjoint(tape)
    assert tape["loop_unit"] == "assumed frames"
    assert tape["loop_out_seconds"] == 8 / 44100
    assert tape["warnings"] == []
    assert report["tape"]["loop_out_frame"] == 8
    assert report["tape"]["track_raw"] == 3
    assert report["tracks"][0]["clip_ids"] == [0, 3]
    assert report["tracks"][2]["unoccupied"][0]["frames"] == 8
    assert [(s["start_frame"], s["stop_frame"]) for s in report["unoccupied_all_tracks"]] == [
        (5, 7)
    ]
    _sql(backup, "DELETE FROM clips; DELETE FROM tape;")
    empty = describe(backup)
    assert empty["tape"] == {}
    assert empty["unoccupied_all_tracks"][0]["frames"] == 8


@pytest.mark.parametrize(
    "pos,start,stop,flag,warning_count",
    [
        (8, 0, 8, 1, 0),
        (9, 0, 8, 1, 1),
        (2, 0, 9, 1, 1),
        (2, -1, 8, 0, 1),
        (2, 7, 6, 1, 1),
        (2, 0, 8, 2, 1),
        (512, 0, 512, 1, 2),
    ],
)
def test_uncertain_markers_preserve_clips(backup, tmp_path, pos, start, stop, flag, warning_count):
    _sql(backup, f"UPDATE tape SET pos={pos},loop_in={start},loop_out={stop},loop={flag}")
    tape = describe(backup)["tape"]
    assert tape["pos_raw"] == pos and tape["pos_unit"] == "unknown"
    assert (tape["loop_in_raw"], tape["loop_out_raw"], tape["loop_raw"]) == (start, stop, flag)
    assert len(tape["warnings"]) == warning_count
    if flag == 2:
        assert "loop" not in tape
    if (start, stop) == (0, 8):
        assert tape["loop_out_frame"] == 8
    else:
        assert {
            "loop_in_frame",
            "loop_out_frame",
            "loop_in_seconds",
            "loop_out_seconds",
        }.isdisjoint(tape)
    out = tmp_path / "out"
    result = extract(backup, out)
    assert json.loads((out / "manifest.json").read_text())["tape"] == tape
    assert len(list(out.glob("*.wav"))) == 4
    with wave.open(str(out / result["clips"][0]["file"])) as wav:
        assert wav.readframes(8) == struct.pack("<2h", -32768, 32767)


@pytest.mark.parametrize("selected", [None, 0])
def test_lossless_export(backup, tmp_path, selected):
    before = {p: p.read_bytes() for p in backup.rglob("*") if p.is_file()}
    out = tmp_path / "clips"
    result = extract(backup, out, clip=selected)
    assert json.loads((out / "manifest.json").read_text()) == result
    expected = {0: (-32768, 32767), 3: (-20,), 4: (32767, -20, 3, 4), 7: (-4,)}
    files = {c["id"]: out / c["file"] for c in result["clips"] if "file" in c}
    assert set(files) == (set(expected) if selected is None else {0})
    assert set(out.glob("*.wav")) == set(files.values())
    for cid, path in files.items():
        with wave.open(str(path)) as wav:
            assert wav.getparams()[:4] == (1, 2, 44100, len(expected[cid]))
            assert wav.readframes(8) == struct.pack(f"<{len(expected[cid])}h", *expected[cid])
    assert {p: p.read_bytes() for p in backup.rglob("*") if p.is_file()} == before
    with pytest.raises(FileExistsError):
        extract(backup, out)


@pytest.mark.parametrize("clip", [False, 1.0, -1, 8])
def test_invalid_selection(backup, tmp_path, clip):
    with pytest.raises(ValueError):
        extract(backup, tmp_path / "out", clip=clip)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "script",
    [
        "INSERT INTO clips VALUES (0,2,0,1)",
        "INSERT INTO clips VALUES (9,0,1,4)",
        "INSERT INTO clips VALUES (9,4,0,1)",
        "INSERT INTO clips VALUES (9,2,-1,1)",
        "INSERT INTO clips VALUES (9,2,8,8)",
        "INSERT INTO clips VALUES (9,2,7,9)",
        "INSERT INTO clips VALUES (9,2,0.5,2)",
        "UPDATE tape SET loop_out=NULL",
        "UPDATE tape SET pos=0.5",
        "UPDATE tape SET loop='yes'",
        "UPDATE tape SET track=4",
        "ALTER TABLE clips ADD COLUMN extra AS (id+1)",
        "INSERT INTO tape SELECT * FROM tape",
        "DROP TABLE clips; CREATE VIEW clips AS SELECT 0 id,0 ch,0 start,1 stop",
        (
            "WITH RECURSIVE n(x) AS (VALUES(0) UNION ALL SELECT x+1 FROM n WHERE x<4096) "
            "INSERT INTO clips SELECT x,1,x,x+1 FROM n"
        ),
    ],
)
def test_bad_metadata(backup, tmp_path, script):
    _sql(backup, script)
    with pytest.raises(ValueError):
        extract(backup, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("size", [32, 4194305])
def test_bad_database(backup, size):
    with (backup / "tape.db").open("wb") as f:
        f.truncate(size)
    with pytest.raises(ValueError):
        describe(backup)


@pytest.mark.parametrize("name", ["tape", "tape.db", "tape/track_1.aif"])
def test_reject_source_links(backup, tmp_path, name):
    target = backup / name
    other = tmp_path / "other"
    target.rename(other)
    target.symlink_to(other)
    with pytest.raises(ValueError):
        describe(backup)


def test_reject_output_inside_source_even_via_alias(backup, tmp_path):
    alias = tmp_path / "alias"
    alias.symlink_to(backup / "tape")
    for parent in (backup, alias):
        with pytest.raises(ValueError):
            extract(backup, parent / "out")
        assert not (parent / "out").exists()


@pytest.mark.parametrize("damage", ["codec", "rate", "truncated", "length", "offset", "size"])
def test_bad_track_even_when_unselected(backup, tmp_path, damage):
    path = backup / "tape/track_1.aif"
    data = path.read_bytes()
    if damage == "size":
        with path.open("wb") as f:
            f.truncate(34 * 1024**2)
    else:
        path.write_bytes(
            {
                "codec": data.replace(b"sowt", b"fl32"),
                "rate": data.replace(b"\xac\x44", b"\xbb\x80"),
                "truncated": data[:-2],
                "length": _aiff([1, 2, 3], True),
                "offset": data.replace(struct.pack(">II", 2, 0) + b"xx", b"\xff" * 10),
            }[damage]
        )
    with pytest.raises(ValueError):
        extract(backup, tmp_path / "out", clip=7)
    assert not (tmp_path / "out").exists()


def test_reject_incomplete_snapshot(backup):
    (backup / "tape.db-wal").touch()
    with pytest.raises(ValueError, match="standalone"):
        describe(backup)


def test_empty_embedded_list_is_checked_against_nonempty_db(backup):
    track = backup / "tape/track_1.aif"
    data = track.read_bytes()
    data = data + struct.pack(">4sII", b"regn", 4, 0)
    track.write_bytes(data[:4] + struct.pack(">I", len(data) - 8) + data[8:])
    with pytest.raises(ValueError, match="disagree"):
        describe(backup)


def test_timeline_view_and_window(backup, tmp_path):
    import xml.etree.ElementTree as et

    from op1 import tapeview

    target = tmp_path / "overview.svg"
    data = tapeview.draw(backup, target)
    assert data["snapshot_only"] and data["visible_clips"] == 4
    assert data["unmarked_samples_in_view"] == 24
    svg = et.parse(target).getroot()
    assert len(svg.findall(".//{*}rect/{*}title")) == 4
    assert not any(x.tag.endswith(("image", "script")) for x in svg.iter())
    assert "frames [7, 8)" in target.read_text()
    with pytest.raises(FileExistsError):
        tapeview.draw(backup, target)
    region = tapeview.draw(backup, tmp_path / "one.svg", start=2 / 44100, seconds=1 / 44100)
    assert region["visible_clips"] == 2 and region["unmarked_samples_in_view"] == 2
    assert (region["start_frame"], region["stop_frame"]) == (2, 3)


@pytest.mark.parametrize(
    ("start", "seconds"),
    [(0, 0), (float("nan"), None), (7 / 44100, 2 / 44100), (-0.01, 0.1), (1, None)],
)
def test_timeline_range_and_output_guards(backup, tmp_path, start, seconds):
    from op1 import tapeview

    with pytest.raises(ValueError):
        tapeview.draw(backup, tmp_path / "view.svg", start=start, seconds=seconds)
    assert not (tmp_path / "view.svg").exists()
    with pytest.raises(ValueError):
        tapeview.draw(backup, backup / "bad.svg")
    with pytest.raises(ValueError):
        tapeview.draw(backup, tmp_path / "bad.png")
