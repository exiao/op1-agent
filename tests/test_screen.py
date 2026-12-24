import json
import subprocess
import sys

import pytest

from op1 import screen


@pytest.mark.parametrize("crop", ["", "-1,0,2,3", "0,0,0,2", "1,2,3", "0,0,2,3;foo"])
def test_invalid_crop(tmp_path, crop):
    with pytest.raises(ValueError, match="crop"):
        screen.read(tmp_path / "missing.jpg", crop=crop)


def test_local_limits(tmp_path):
    photo = tmp_path / "photo.jpg"
    photo.touch()
    link = tmp_path / "link.jpg"
    link.symlink_to(photo)
    with pytest.raises(ValueError, match="regular local"):
        screen.read(link)
    with photo.open("wb") as f:
        f.truncate(16 * 1024 * 1024 + 1)
    with pytest.raises(ValueError, match="16 MiB"):
        screen.read(photo)


def test_label_evidence():
    lines = [{"text": s, "confidence": 1} for s in ("FM", "fm", "120 BPM", "I use tape", "84")]
    lines.append({"text": "TEMPO", "confidence": 0.7})
    assert screen._labels(lines) == ["BPM", "FM"]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Vision")
def test_photo(tmp_path, fake_camera):
    # Render a known chart entirely in memory with the system font.
    chart = tmp_path / "chart"
    subprocess.run(
        [
            "/usr/bin/clang",
            "-fno-modules",
            "-framework",
            "AppKit",
            "-x",
            "objective-c",
            "-",
            "-o",
            chart,
        ],
        check=True,
        input=b"""
#import <AppKit/AppKit.h>
int main() {
    @autoreleasepool {
        NSBitmapImageRep *rep = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL
            pixelsWide:900 pixelsHigh:600 bitsPerSample:8 samplesPerPixel:4 hasAlpha:YES
            isPlanar:NO colorSpaceName:NSDeviceRGBColorSpace bytesPerRow:0 bitsPerPixel:0];
        NSGraphicsContext.currentContext = [NSGraphicsContext graphicsContextWithBitmapImageRep:rep];
        [NSColor.whiteColor setFill];
        NSRectFill(NSMakeRect(0,0,900,600));
        NSDictionary *font = @{NSFontAttributeName: [NSFont boldSystemFontOfSize:72]};
        [@"TAPE" drawAtPoint:NSMakePoint(50,450) withAttributes:font];
        [@"TEMPO" drawAtPoint:NSMakePoint(350,180) withAttributes:font];
        [NSFileHandle.fileHandleWithStandardOutput writeData:
            [rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]];
    }
}
""",
    )
    path = tmp_path / "chart.png"
    path.write_bytes(subprocess.check_output([chart]))
    result = screen.read(path, crop="250,250,600,320")
    assert json.loads(json.dumps(result))["image_size"] == [900, 600]
    assert result["crop"] == [250, 250, 600, 320]
    assert result["suggested_labels"] == ["TEMPO"]
    (line,) = result["lines"]
    assert line["text"] == "TEMPO"
    x, y, w, h = line["bounds"]
    assert 320 < x < 380 and 325 < y < 385 and w > 150 and h > 30
    fake_camera["frame"] = path.read_bytes()
    output = tmp_path / "roi.jpg"
    shot = screen.camera("USB Cam", capture=True, crop="250,250,600,320", output=output)
    assert fake_camera["calls"] == [["--capture", "USB Cam"]]
    assert shot["captured"] and shot["suggested_labels"] == ["TEMPO"]
    assert output.read_bytes().startswith(b"\xff\xd8")
    saved = screen.read(output)
    assert saved["image_size"] == [600, 320]
    assert saved["suggested_labels"] == ["TEMPO"]
    with pytest.raises(ValueError, match="outside"):
        screen.read(path, crop="890,0,20,20")
    path.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="JPEG"):
        screen.read(path)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Vision")
def test_timeout(tmp_path, monkeypatch):
    photo = tmp_path / "photo.png"
    photo.write_bytes(b"image")

    def run(command, **kwargs):
        if kwargs.get("input") == b"image":
            assert str(photo) not in command
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="timed out"):
        screen.read(photo)


@pytest.fixture
def fake_camera(monkeypatch):
    # Intercept the native boundary. No AVFoundation helper may run in tests.
    state = {"calls": [], "frame": b"", "code": 0}
    run = screen._run

    def fake(helper, args, data=b""):
        if helper == "screen":
            return run(helper, args, data)
        assert helper == "camera"
        state["calls"].append(args)
        names = b'["USB Cam","Twin","Twin"]'
        return subprocess.CompletedProcess(args, state["code"], state["frame"] if args else names)

    monkeypatch.setattr(screen, "_run", fake)
    return state


def test_names_and_preview(fake_camera):
    assert screen.camera() == {"cameras": ["USB Cam", "Twin", "Twin"]}
    assert screen.camera("USB Cam")["captured"] is False
    for name in ("Twin", "usb cam", "USB"):
        with pytest.raises(ValueError, match="exact"):
            screen.camera(name)
    assert fake_camera["calls"] == [[]] * 5


def test_invalid_camera_requests(tmp_path, fake_camera):
    output = tmp_path / "roi.jpg"
    for options in (
        {"capture": True},
        {"name": " "},
        {"name": "USB Cam", "capture": 1},
        {"name": "USB Cam", "capture": True, "crop": "1,1,0,1"},
        {"name": "USB Cam", "output": output},
        {"name": "USB Cam", "capture": True, "output": output},
        {"name": "USB Cam", "capture": True, "crop": "1,1,2,2", "output": tmp_path / "x.png"},
    ):
        with pytest.raises(ValueError):
            screen.camera(**options)
    output.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        screen.camera("USB Cam", capture=True, crop="1,1,2,2", output=output)
    assert output.read_bytes() == b"keep"
    assert fake_camera["calls"] == []


@pytest.mark.parametrize(("code", "message"), [(5, "exact"), (6, "denied"), (7, "unavailable")])
def test_camera_failure(tmp_path, fake_camera, code, message):
    fake_camera["code"] = code
    output = tmp_path / "roi.jpg"
    with pytest.raises(ValueError, match=message):
        screen.camera("USB Cam", capture=True, crop="1,1,2,2", output=output)
    assert fake_camera["calls"] == [["--capture", "USB Cam"]]
    assert not output.exists()


def test_unsaved_camera_frame(tmp_path, fake_camera, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fake_camera["frame"] = b"one frame"

    def observe(data, args, destination):
        assert data == b"one frame" and not args and destination is None
        return {"lines": []}

    monkeypatch.setattr(screen, "_observe", observe)
    assert screen.camera("USB Cam", capture=True)["captured"]
    assert not list(tmp_path.iterdir())


def test_reading_requires_context_and_rejects_ambiguous_highlights():
    def frame(words):
        return [
            {"text": word, "confidence": 1, "bounds": [1, i * 21, 50, 20], "bright_fraction": 0.12}
            for i, word in enumerate(words)
        ]

    assert screen._hints(frame(["FM", "97.3"])) == {}
    assert screen._hints(frame(["97.3 MHz"])) == {"displayed_mhz": 97.3}
    menu = frame(["FM", "SAMPLER", "VOLTAGE"])
    menu[-1]["bright_fraction"] = 0.67
    assert screen._hints(menu) == {"page": "synth browser", "highlight_candidate": "VOLTAGE"}
    menu[0]["bright_fraction"] = 0.51
    assert screen._hints(menu) == {"page": "synth browser"}
    tempo = frame(["BPM -LINK TSPEED", "140", "BEAT", "MATCH"])
    assert screen._hints(tempo) == {"page": "tempo", "bpm": 140, "mode": "BEAT MATCH"}
    assert "bpm" not in screen._hints(tempo + frame(["110"]))


def test_panel_routing_labels_and_collision_hints():
    def pair(y, label, value):
        return [
            {"bounds": [3, y, 42, 8], "confidence": 1, "text": label},
            {"bounds": [79, y, 16, 17], "confidence": 1, "text": value},
        ]

    labels = pair(42, "KEYS", "01") + pair(68, "PARAM", "16") + pair(94, "FEED", "ON")
    assert screen._hints(labels) == {
        "page": "MIDI channels",
        "keys": 1,
        "param": 16,
        "feedback": "ON",
    }
    labels[3]["text"] = "01"
    assert screen._hints(labels)["possible_channel_conflict"]
    labels[1]["text"] = "OP"
    assert screen._hints(labels)["keys"] == "OP"
    assert "possible_channel_conflict" not in screen._hints(labels)
    collision = screen._hints(pair(16, "MIDI", "01") + labels)
    assert collision["midi"] == 1 and collision["possible_channel_conflict"]
    assert "possible_channel_conflict" not in screen._hints(pair(16, "MIDI", "02") + labels)
    assert "keys" not in screen._hints(labels + pair(42, "KEYS", "02"))
    assert not screen._hints(labels[:4])


def test_clip_timestamps_must_be_ordered_and_in_context():
    def line(x, y, t):
        return {"bounds": [x, y, 19, 18], "confidence": 1, "text": t}

    times = [
        line(10, 7, "T3"),
        line(50, 7, "0:04.60"),
        line(97, 7, "- 0:20.60"),
        line(410, 7, "1.90 S"),
    ]
    assert not screen._hints(times)
    items = [*times, line(17, 175, "TRIM"), line(300, 175, "FADE")]
    assert screen._hints(items) == {
        "page": "tape clip editor",
        "track": 3,
        "displayed_range": ["0:04.60", "0:20.60"],
        "displayed_selection_seconds": 1.9,
    }
    items[1]["text"] = "0:21.00"
    assert not screen._hints(items)
    items[1]["text"] = "0:01.00"
    items[1]["confidence"] = 0.6
    assert not screen._hints(items)


def test_ambiguous_midi_route_remains_raw():
    rows = [{"text": t, "confidence": 1} for t in ["2.2.1", "0:02.50", "M5 →1"]]
    assert not screen._hints(rows[:2])
    assert screen._hints(rows) == {
        "page": "MIDI SEQ",
        "displayed_position": "2.2.1",
        "displayed_time": "0:02.50",
        "route_text": "M5 →1",
    }
