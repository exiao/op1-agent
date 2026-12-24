"""Data-preservation checks without touching real disks or audio interfaces."""

from zipfile import ZipFile

import numpy as np
import pytest
import soundfile as sf

from op1.disk import backup
from scripts.check_device_backup import verify as check_archive
from scripts.compare_op1_backups import inventory


@pytest.fixture
def verify():
    return check_archive


def fixture(root):
    src = root / "OP-1"
    (src / "tape").mkdir(parents=True)
    (src / "synth" / "user").mkdir(parents=True)
    (src / "album").mkdir()
    (src / "synth" / "user" / "take.bin").write_bytes(b"user patch")
    for i in range(1, 5):
        sf.write(
            src / "tape" / f"track_{i}.aif", np.zeros(100, dtype=np.int16), 44100, format="AIFF"
        )
    return src


def test_copy_verifies_and_detects_same_size_corruption(tmp_path):
    src = fixture(tmp_path)
    copy = tmp_path / "copy"
    result = backup(copy, src)
    files, report = inventory(copy)
    assert result["verified_files"] == len(files) == 5
    assert not report["mismatches"]
    (copy / "synth/user/take.bin").write_bytes(b"corruption")
    assert inventory(copy)[1]["mismatches"] == ["synth/user/take.bin"]
    assert (src / "synth/user/take.bin").read_bytes() == b"user patch"


def test_backup_rejects_nested_destination_and_existing_copy(tmp_path):
    src = fixture(tmp_path)
    with pytest.raises(ValueError, match="outside"):
        backup(src / "nested", src)
    assert not (src / "nested").exists()
    copy = tmp_path / "copy"
    backup(copy, src)
    with pytest.raises(FileExistsError):
        backup(copy, src)


def test_second_read_catches_same_size_changes(tmp_path, verify):
    src = fixture(tmp_path)
    copy = tmp_path / "copy"
    backup(copy, src)
    (src / "synth" / "user" / "take.bin").write_bytes(b"corruption")
    with pytest.raises(ValueError, match="disagree"):
        verify(src, copy, tmp_path / "bad.zip")
    assert not (tmp_path / "bad.zip").exists()
    assert (copy / "synth" / "user" / "take.bin").read_bytes() == b"user patch"


def test_hidden_music_and_empty_folders_preserved_while_rejecting_short_tapes(tmp_path, verify):
    src = fixture(tmp_path)
    (src / "synth" / ".custom").write_bytes(b"data")
    (src / ".DS_Store").write_bytes(b"finder")
    backup(tmp_path / "copy", src)
    result = verify(src, tmp_path / "copy", tmp_path / "music.zip")
    assert len(result["review_issues"]) == 4
    with ZipFile(tmp_path / "music.zip") as z:
        assert "album/" in z.namelist()
        assert ".DS_Store" not in z.namelist()
        assert z.read("synth/.custom") == b"data"
    with pytest.raises(FileExistsError):
        verify(src, tmp_path / "copy", tmp_path / "music.zip")


def test_archive_destination_and_input_cannot_overlap(tmp_path, verify):
    src = fixture(tmp_path)
    copy = tmp_path / "copy"
    backup(copy, src)
    for unsafe in [src / "tape" / "music.zip", copy / "music.zip"]:
        with pytest.raises(ValueError, match="separate"):
            verify(src, copy, unsafe)
        assert not unsafe.exists()


def test_generic_volume_requires_an_original_op1_usb_parent():
    from op1.disk import _media_ids

    def node(vendor, product, name, disk):
        return {
            "idVendor": vendor,
            "idProduct": product,
            "USB Product Name": name,
            "IORegistryEntryChildren": [{"IORegistryEntryChildren": [{"BSD Name": disk}]}],
        }

    assert _media_ids(
        [
            node(0x2367, 2, "OP-1", "disk10"),
            node(0x2367, 2, "OP-1 field", "disk11"),
            node(0x2367, 4, "OP-1", "disk12"),
            node(0, 2, "OP-1", "disk13"),
        ]
    ) == {"disk10"}
