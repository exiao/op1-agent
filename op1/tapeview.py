"""Read-only timeline of a saved reel, with peak envelopes and embedded boundaries."""

import math
from pathlib import Path

import numpy as np

from . import tapemap
from .files import local
from .score import number

_LEFT, _WIDTH, _RATE = 124, 1260, 44100
_COLORS = ("#69b9ff", "#53e0b1", "#eef2f5", "#ff9569")


def _stamp(frames):
    minutes, cs = divmod(round(frames * 100 / _RATE), 6000)
    return f"{minutes}:{cs // 100:02d}.{cs % 100:02d}"


def _envelope(samples, x, middle):
    # One min/max column per pixel, including both end samples. Never average
    # away a short transient. Use the same vertical scale on all four tracks.
    edges = np.linspace(0, len(samples), min(_WIDTH, len(samples)) + 1, dtype=int)
    highs = np.maximum.reduceat(samples, edges[:-1])
    lows = np.minimum.reduceat(samples, edges[:-1])
    parts = []
    for start, high, low in zip(edges[:-1], highs, lows, strict=True):
        if low or high:
            a = middle - max(0, int(high)) * 33 / 32768
            b = middle - min(0, int(low)) * 33 / 32768
            parts.append(f"M{x(start):.1f} {a:.2f}V{max(a + 0.5, b):.2f}")
    return "".join(parts)


def draw(source: Path, output: Path, *, start=0, seconds=None):
    if output.suffix.lower() != ".svg" or output.resolve().is_relative_to(source.resolve()):
        raise ValueError("Use a new .svg file outside the source backup")
    with tapemap._snapshot(source) as (m, audio):
        end = m["track_frames"]
        first = round(number(start, 0, end / _RATE, "start") * _RATE)
        if seconds is not None:
            end = first + round(number(seconds, 0, m["track_seconds"], "seconds") * _RATE)
        if end > m["track_frames"] or end <= first:
            raise ValueError("Invalid time range for this backup")
        length = end - first

        def xpos(frame):
            return _LEFT + (frame - first) * _WIDTH / length

        clips = [c for c in m["clips"] if c["start_frame"] < end and c["stop_frame"] > first]
        label_source = (
            "Database · saved IDs"
            if m["clip_source"] == "tape.db"
            else "Embedded markers · local IDs"
        )
        data = [
            '<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="616" viewBox="0 0 1440 616" role="img">',
            "<title>Original OP-1 · saved four-track tape</title>",
            "<desc>Signed peak levels and clip boundaries from a local copy. Orange ticks indicate nonzero samples outside clips.</desc>",
            '<rect width="1440" height="616" fill="#14181c"/>',
            '<g font-family="Helvetica Neue,Arial,sans-serif" fill="#f3f5f6">',
            '<text x="48" y="54" font-weight="600" font-size="29">OP–1   /   Tape</text>',
            '<text x="48" y="82" font-size="15" fill="#acb9c4">Local snapshot   ·   44.1 kHz   ·   16 bit</text>',
            f'<text x="1384" y="54" text-anchor="end" font-size="26" font-family="Menlo,monospace">{_stamp(first)}  –  {_stamp(end)}</text>',
            f'<text x="1384" y="82" text-anchor="end" font-size="15" fill="#acb9c4">{len(clips)} visible clips   ·   {label_source}</text>',
        ]
        add = data.append
        for i in range(4):
            y = 149 + 95 * i
            add(f'<rect x="{_LEFT}" y="{y}" width="{_WIDTH}" height="83" rx="4" fill="#20262b"/>')
        # Choose a ruler close to 10 divisions, anchored to absolute tape time.
        step = next(
            (
                v
                for v in [0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60]
                if v * 12 * _RATE >= length
            ),
            60,
        )
        for k in range(math.ceil(first / (_RATE * step)), math.floor(end / (_RATE * step)) + 1):
            f = round(k * step * _RATE)
            x = xpos(f)
            label = _stamp(f)
            if step >= 1:
                label = label[:-3]
            add(f'<path d="M{x:.2f} 137V517" stroke="#40494e" stroke-opacity=".6"/>')
            add(
                f'<text x="{x:.2f}" y="128" font-size="14" text-anchor="middle" fill="#c2cdd5" font-family="Menlo,monospace">{label}</text>'
            )
        orphan_total = 0
        for i, color in enumerate(_COLORS, 1):
            y = 149 + 95 * (i - 1)
            middle = y + 42
            add(
                f'<text font-size="32" font-family="Menlo,monospace" fill="{color}" x="46" y="{middle + 10}">{i:02d}</text>'
            )
            add(f'<path d="M{_LEFT} {middle}h{_WIDTH}" stroke="#566168"/>')
            file, offset, little = audio[i]
            file.seek(offset + 2 * first)
            samples = np.frombuffer(file.read(2 * length), dtype="<i2" if little else ">i2")
            if len(samples) != length:
                raise ValueError("Incomplete audio in tape view")
            orphan = samples != 0
            borders = []
            for c in clips:
                if c["track"] != i:
                    continue
                a, b = c["start_frame"], c["stop_frame"]
                lo, hi = max(a, first), min(b, end)
                orphan[lo - first : hi - first] = False
                left = xpos(lo)
                width = xpos(hi) - left
                add(
                    f'<rect x="{left:.3f}" y="{y}" width="{width:.3f}" height="83" fill="{color}" fill-opacity=".13"><title>T{i} · clip {c["id"]} · {_stamp(a)} – {_stamp(b)} · frames [{a}, {b})</title></rect>'
                )
                if width > max(40, 18 + len(str(c["id"])) * 8):
                    borders.append(
                        f'<text x="{left + 6:.2f}" y="{y + 16}" font-size="12" fill="{color}">#{c["id"]}</text>'
                    )
                for f in (a, b):
                    if first <= f <= end:
                        borders.append(
                            f'<path d="M{xpos(f):.2f} {y}v83" stroke="{color}" stroke-opacity=".85"/>'
                        )
            path = _envelope(samples, lambda v: xpos(v + first) + 0.5, middle)
            if path:
                add(f'<path d="{path}" stroke="{color}" fill="none" stroke-width="1.02"/>')
            data.extend(borders)
            orphan_total += int(orphan.sum())
            edges = np.linspace(0, length, min(length, _WIDTH) + 1, dtype=int)
            for col in np.flatnonzero(np.logical_or.reduceat(orphan, edges[:-1])):
                add(
                    f'<path d="M{xpos(first + edges[col]):.1f} {y + 71}v12" stroke="#ffbd4a" stroke-width="3"/>'
                )
        add('<rect x="48" y="555" width="4" height="14" fill="#ffbd4a"/>')
        add(
            f'<text x="65" y="568" font-size="16">{orphan_total:,} nonzero samples outside clip markers</text>'
        )
        status = (
            "Marker coverage incomplete"
            if m["coverage_warning"]
            else "Local copy only   ·   No live playhead"
        )
        add(
            f'<text x="1384" y="568" font-size="16" fill="#c2cdd5" text-anchor="end">{status}</text>'
        )
        add("</g></svg>")
        with local(output, writing=True) as f:
            f.write(("\n".join(data) + "\n").encode())
    return {
        "snapshot_only": True,
        "path": str(output),
        "start_frame": first,
        "stop_frame": end,
        "visible_clips": len(clips),
        "unmarked_samples_in_view": orphan_total,
        "coverage_warning": m["coverage_warning"],
    }
