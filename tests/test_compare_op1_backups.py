"""Exercise the offline comparison CLI with four-frame synthetic tracks."""

import hashlib
import json
import sys

import numpy as np
import soundfile as sf

from scripts import compare_op1_backups as comparator

TRACK = "tape/track_1.aif"


def snapshot(root, last=0, *, annotate=False):
    path = root / TRACK
    path.parent.mkdir(parents=True)
    sf.write(path, np.array([0, 0, 0, last], dtype=np.int16), 44100, format="AIFF")
    data = path.read_bytes()
    if annotate:
        # Append one padded AIFF annotation without changing samples or regions.
        body = data[8:] + b"ANNO\x00\x00\x00\x01x\x00"
        data = b"FORM" + len(body).to_bytes(4, "big") + body
        path.write_bytes(data)
    record = {"file": TRACK, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    (root / ".op1-backup.json").write_text(json.dumps([record]))
    return root


def compare(monkeypatch, capsys, before, after, expected_exit):
    monkeypatch.setattr(sys, "argv", ["compare_op1_backups.py", str(before), str(after)])
    assert comparator.main() == expected_exit
    return json.loads(capsys.readouterr().out)


def test_identical_partial_inventories_still_report_missing_tracks(tmp_path, monkeypatch, capsys):
    before = snapshot(tmp_path / "before")
    after = snapshot(tmp_path / "after")
    result = compare(monkeypatch, capsys, before, after, 0)
    assert result["verified"] and result["identical_files"] == [TRACK]
    for report in result["manifests"]:
        assert "tape/track_2.aif" in report["missing_from_op1r84_layout"]
        assert TRACK not in report["missing_from_op1r84_layout"]


def test_annotation_only_change_is_unprotected(tmp_path, monkeypatch, capsys):
    before = snapshot(tmp_path / "before")
    after = snapshot(tmp_path / "after", annotate=True)
    result = compare(monkeypatch, capsys, before, after, 0)
    change = result["changed_files"][TRACK]
    assert change["representation_only"] and not change["pcm_changed"]
    assert result["protected_changes"] == []


def test_one_changed_value_is_protected(tmp_path, monkeypatch, capsys):
    before = snapshot(tmp_path / "before")
    after = snapshot(tmp_path / "after", last=1)
    result = compare(monkeypatch, capsys, before, after, 1)
    assert result["verified"] and result["protected_changes"] == [TRACK]
    assert result["changed_files"][TRACK]["pcm_changed"]


def test_stale_manifest_takes_precedence_over_protected_change(tmp_path, monkeypatch, capsys):
    before = snapshot(tmp_path / "before")
    after = snapshot(tmp_path / "after", last=1)
    manifest = ".op1-backup.json"
    (after / manifest).write_bytes((before / manifest).read_bytes())
    result = compare(monkeypatch, capsys, before, after, 2)
    assert not result["verified"] and result["protected_changes"] == [TRACK]
    assert result["manifests"][1]["mismatches"] == [TRACK]


def test_duplicate_manifest_record_is_unverified(tmp_path, monkeypatch, capsys):
    before = snapshot(tmp_path / "before")
    after = snapshot(tmp_path / "after")
    manifest = after / ".op1-backup.json"
    records = json.loads(manifest.read_text())
    manifest.write_text(json.dumps(records * 2))
    result = compare(monkeypatch, capsys, before, after, 2)
    assert not result["verified"] and "duplicate" in result["error"]
