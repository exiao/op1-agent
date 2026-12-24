"""Local OP-1 photo OCR and explicit single-still camera observation."""

import json
import plistlib
import re
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from . import plugins
from .files import ROOT, local

_MAX_BYTES = 16 * 1024 * 1024
_VISION = ("Foundation", "ImageIO", "CoreGraphics", "CoreML", "Vision")
_CAMERA = ("Foundation", "AVFoundation")
_LABELS = {
    "FM",
    "FM RADIO",
    "TAPE",
    "TEMPO",
    "BPM",
    "SYNTH",
    "DRUM",
    "MIXER",
    "SAMPLER",
    "MIDI SEQ",
    "USB OUT",
    "OP-LAB",
    "FEEDBACK",
    "PARAM CH",
    "KEYS CH",
    "MASTER",
    "+ TRACKS",
    "POST",
    "PRE",
}


def _labels(lines: list[dict]) -> list[str]:
    labels = set()
    for line in lines:
        if line["confidence"] < 0.9:
            continue
        text = line["text"].strip().upper()
        if text in _LABELS:
            labels.add(text)
        elif re.fullmatch(r"(?:TEMPO +)?[0-9]{2,3}(?:\.[0-9])? *BPM", text):
            labels.add("BPM")
    return sorted(labels)


def _to_right(rows, label, pattern):
    hits = []
    for k, r in rows:
        if k not in label:
            continue
        x, y, w, h = r["bounds"]
        for txt, v in rows:
            vx, vy, _, vh = v["bounds"]
            if (
                vx > x + w
                and abs(y + h / 2 - vy - vh / 2) < max(h, vh) * 0.55
                and re.fullmatch(pattern, txt)
            ):
                hits.append(txt)
    return hits[0] if len(hits) == 1 else None


def _panel(rows, words):
    if {"VOL", "PAN", "SEND", "EQ", "FX"} <= words:
        return {"page": "mixer scenes"}
    if {"COUNT-IN", "VELOCITY", "TAPE"} <= words:
        hint = {"page": "settings"}
        if count := _to_right(rows, {"COUNT-IN"}, r"4|8|16"):
            hint["count_in_beats"] = int(count)
        if (v := _to_right(rows, {"VELOCITY"}, r"\d{1,3}")) and 1 <= int(v) <= 127:
            hint["keyboard_velocity"] = int(v)
        return hint
    # COM shows labels on two lines, e.g. KEYS over CH, with taller values.
    if (
        words & {"KEYS", "KEYS CH"}
        and words & {"PARAM", "PARAM CH"}
        and words & {"FEEDBACK", "FEED", "FEED BACK"}
    ):
        hint = {"page": "MIDI channels"}
        for target, labels, pattern in [
            ("midi", {"MIDI", "MIDI CH"}, r"0?[1-9]|1[0-6]"),
            ("keys", {"KEYS", "KEYS CH"}, r"OP|OFF|0?[1-9]|1[0-6]"),
            ("param", {"PARAM", "PARAM CH"}, r"OFF|0?[1-9]|1[0-6]"),
            ("feedback", {"FEEDBACK", "FEED", "FEED BACK"}, r"ON|OFF"),
        ]:
            if val := _to_right(rows, labels, pattern):
                hint[target] = int(val) if val.isdecimal() else val
        # OP follows the instrument's MIDI channel. Never assume channel 1.
        effective = hint.get("midi") if hint.get("keys") == "OP" else hint.get("keys")
        if isinstance(effective, int) and effective == hint.get("param"):
            hint["possible_channel_conflict"] = True
        return hint
    stamp = r"(?:[0-5]:[0-5][0-9]|6:00)\.[0-9]{2}"
    tracks = [(txt, r) for txt, r in rows if re.fullmatch("T[1-4]", txt)]
    edit = (
        {"TRIM", "FADE"} <= words
        or {"ZERO", "REV"} <= words
        or "CANCEL" in words
        and words & {"OK", "LINEAR", "LOG", "POWER"}
    )
    if len(tracks) == 1 and edit:
        track, row = tracks[0]
        x, y, w, h = row["bounds"]
        above = [
            (r["bounds"][0], k)
            for k, r in rows
            if r["bounds"][0] > x + w and abs(r["bounds"][1] - y) < 0.6 * h
        ]
        line = " ".join(txt for _, txt in sorted(above))
        match = re.match(rf"({stamp}) *[-–] *({stamp})(?: |$)", line)
        if match and match[1] < match[2]:
            hint = {
                "page": "tape clip editor",
                "track": int(track[1]),
                "displayed_range": list(match.groups()),
            }
            if duration := re.search(r"\b([0-9]{1,3}\.\d\d) *S$", line):
                hint["displayed_selection_seconds"] = float(duration[1])
            return hint
    # Optical I vs 1 is ambiguous. Keep input/output text literal.
    bar = [w for w in words if re.fullmatch(r"\d{1,3}\.[1-4]\.[1-4]", w)]
    time = [w for w in words if re.fullmatch(stamp, w)]
    route = [
        w
        for w in words
        if re.fullmatch(r"(?:M(?:[1-9]|1[0-6])|I|S|1) *[→>] *(?:M(?:[1-9]|1[0-6])|I|S|1)", w)
    ]
    if len(bar) == len(time) == len(route) == 1:
        return {
            "page": "MIDI SEQ",
            "displayed_position": bar[0],
            "displayed_time": time[0],
            "route_text": route[0],
        }
    return {}


def _hints(lines):
    # OCR confidence can be high for wrong text. Use spatially supported
    # readings only and never feed these annotations to the command layer.
    rows = [(r["text"].strip().upper(), r) for r in lines if r["confidence"] >= 0.90]
    words = {k for k, _ in rows}
    if panel := _panel(rows, words):
        return panel
    engines = {
        "FM",
        "SAMPLER",
        "CLUSTER",
        "DIGITAL",
        "DRWAVE",
        "PULSE",
        "PHASE",
        "STRING",
        "DNA",
        "VOLTAGE",
        "DSYNTH",
        "ITER",
    }
    # Only identify a menu when at least three *different* items agree on a
    # single category. TAPE, FM and other short names can also be page titles.
    categories = {
        "synth": engines,
        "fx": {"CWO", "DELAY", "GRID", "NITRO", "PHONE", "PUNCH", "SPRING"},
        "seq": {"ENDLESS", "FINGER", "PATTERN", "TOMBOLA", "SKETCH", "ARP"},
    }
    menus = []
    for kind, stock in categories.items():
        names = plugins.browser_names(kind)
        allowed = names.keys() | {plugins.slug(n) for n in stock}
        if kind == "synth":
            allowed.add("samplerplus")
        matches = [(r.get("bright_fraction", -1), k) for k, r in rows if plugins.slug(k) in allowed]
        if len({plugins.slug(k) for _, k in matches}) >= 3:
            menus.append((kind, names, sorted(matches, reverse=True)))
    if len(menus) == 1:
        kind, names, choices = menus[0]
        hint = {"page": kind + " browser"}
        if choices[0][0] > 0.44 and choices[0][0] - choices[1][0] > 0.20:
            name = choices[0][1]
            hint["highlight_candidate"] = name
            if plugin := names.get(plugins.slug(name)):
                hint["plugin_candidate"] = plugin + ".op1p"
            elif kind == "synth" and plugins.slug(name) == "samplerplus":
                hint["plugin_candidate"] = "samplerplus.op1p"
        return hint
    if {"USB OUT", "MASTER", "MIDI SEQ"} <= words:
        hint = {"page": "USB OUT"}
        if "+ TRACKS" in words and len(words & {"PRE", "POST"}) == 1:
            hint["track_routing"] = next(iter(words & {"PRE", "POST"}))
        for k in ("MIDI SEQ", "OP-LAB"):
            if found := _to_right(rows, {k}, "ON|OFF"):
                hint[k] = found
        return hint
    normal = " ".join(k for k, r in rows).translate(str.maketrans("ВРМ", "BPM"))
    if "BPM" in normal and "TSPEED" in normal:
        values = {int(k) for k, r in rows if re.fullmatch(r"[0-9]{2,3}", k) and 20 <= int(k) <= 250}
        hint = {"page": "tempo"}
        if len(values) == 1:
            hint["bpm"] = values.pop()
        if {"BEAT", "MATCH"} <= words or "BEAT MATCH" in words:
            hint["mode"] = "BEAT MATCH"
        elif "SYNC" in words:
            hint["mode"] = "PO SYNC" if "PO" in words else "SYNC"
        elif "FREE" in words:
            hint["mode"] = "FREE"
        return hint
    readings = [
        float(m[1])
        for k, r in rows
        if (m := re.fullmatch(r"(?:FM *)?([0-9]{2,3}[.][0-9]{1,2}) *MHZ", k))
    ]
    if len(readings) == 1 and 65 <= readings[0] <= 108:
        return {"displayed_mhz": readings[0]}
    return {}


def _crop(crop: str | None) -> list[str]:
    args = []
    if crop is not None:
        if not isinstance(crop, str) or not re.fullmatch(r"[0-9]{1,5}(?:,[0-9]{1,5}){3}", crop):
            raise ValueError("Expected crop x,y,width,height in top-left pixels")
        args = crop.split(",")
        if not int(args[2]) or not int(args[3]):
            raise ValueError("Expected positive crop dimensions")
    return args


def _compile(helper: str, folder: Path) -> Path:
    binary = folder / helper
    flags = []
    if helper == "camera":
        # The OS may prompt only on explicit capture after an exact device match.
        plist = folder / "Info.plist"
        plist.write_bytes(
            plistlib.dumps(
                {"NSCameraUsageDescription": "Read one OP-1 screen photo locally with Vision."}
            )
        )
        flags = ["-mmacosx-version-min=14.0", "-Wl,-sectcreate,__TEXT,__info_plist," + str(plist)]
    for framework in _CAMERA if helper == "camera" else _VISION:
        flags.extend(["-framework", framework])
    subprocess.run(
        [
            "/usr/bin/clang",
            "-fno-modules",
            "-fobjc-arc",
            *flags,
            ROOT / "scripts" / f"op1_{helper}.m",
            "-o",
            binary,
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        timeout=15,
    )
    return binary


def _run(helper: str, args: list[str], data: bytes = b"") -> subprocess.CompletedProcess:
    if sys.platform != "darwin":
        raise ValueError("Screen observation requires macOS")
    with TemporaryDirectory() as tmp:
        try:
            binary = _compile(helper, Path(tmp))
            timeout = 90 if helper == "screen" else (45 if args else 8)
            return subprocess.run(
                [binary, *args], check=False, input=data, capture_output=True, timeout=timeout
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f"{helper} timed out") from exc
        except (OSError, subprocess.CalledProcessError) as exc:
            raise ValueError(f"{helper} requires macOS and Xcode Command Line Tools") from exc


def read(source: Path, *, crop: str | None = None) -> dict:
    """Return OCR for an upright photo. Crop and bounds use full-image x,y,width,height."""
    args = _crop(crop)
    with local(source) as file:
        data = file.read(_MAX_BYTES + 1)
    return _observe(data, args)


def _observe(data: bytes, args: list[str], destination=None) -> dict:
    if not data or len(data) > _MAX_BYTES:
        raise ValueError("Expected a nonempty photo up to 16 MiB")
    if destination is not None:
        if not args:
            raise ValueError("Saving requires an explicit crop")
        args = [*args, "--jpeg"]
    result = _run("screen", args, data)
    if result.returncode == 2:
        raise ValueError("Expected JPEG, PNG or HEIC up to 24 MP and 10000 pixels per side")
    if result.returncode == 3:
        raise ValueError("Crop extends outside the upright image")
    if result.returncode:
        raise ValueError("Vision could not read the photo")
    header, _, jpeg = result.stdout.partition(b"\n")
    summary = json.loads(header)
    if destination is not None:
        if not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
            raise ValueError("Missing JPEG crop")
        destination.write(jpeg)
    summary["suggested_labels"] = _labels(summary["lines"])
    summary["photo_hints"] = _hints(summary["lines"])
    summary["limitations"] = (
        "Photo text only. OCR may miss or misread text and include background captions. "
        "Icons and controls are not interpreted. Labels cannot confirm current state or safety."
    )
    return summary


def _camera(args: list[str]) -> bytes:
    result = _run("camera", args)
    if result.returncode == 5:
        raise ValueError("Expected exactly one camera with that exact name")
    if result.returncode == 6:
        raise ValueError("macOS camera access was denied or timed out")
    if result.returncode:
        raise ValueError("Camera unavailable or unsupported (requires macOS 14+ and JPEG stills)")
    return result.stdout


def camera(
    name: str | None = None,
    *,
    crop: str | None = None,
    capture: bool = False,
    output: Path | None = None,
) -> dict:
    """List physical camera names or preview a named request. Only capture=True opens video."""
    args = _crop(crop)
    if type(capture) is not bool:
        raise ValueError("capture must be a boolean")
    if name is not None and (not isinstance(name, str) or not name.strip() or "\x00" in name):
        raise ValueError("Expected a camera name")
    if name is None and (capture or crop is not None or output is not None):
        raise ValueError("Specify an exact camera name")
    if output is not None and (
        not capture or not crop or output.suffix.lower() not in (".jpg", ".jpeg")
    ):
        raise ValueError("Saving requires capture, an explicit crop and a new JPEG path")
    if not capture:
        names = json.loads(_camera([]))
        if name is None:
            return {"cameras": names}
        if names.count(name) != 1:
            raise ValueError("Expected exactly one camera with that exact name")
        return {"camera": name, "captured": False, "crop": crop}

    # Reserve the exclusive local output before activating video. On failure local removes it.
    with local(output, writing=True) if output is not None else nullcontext() as destination:
        frame = _camera(["--capture", name])
        summary = _observe(frame, args, destination)
        summary.update(camera=name, captured=True)
        if output is not None:
            summary["output"] = str(output)
        return summary
