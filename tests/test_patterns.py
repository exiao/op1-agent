import json
from pathlib import Path

import pytest

from op1.patterns import generate
from op1.score import PPQ, Note, compile_score


def pattern(engine, *lanes, kind="synth", bars=1):
    track = {"name": "part", "kind": kind, "engine": engine, "lanes": list(lanes)}
    return generate({"bars": bars, "bpm": 120, "tracks": [track]})


def notes(score):
    return compile_score(score).tracks[0].notes


def test_euclid_three_over_eight_and_rotated_backbeat():
    score = pattern(
        "euclid",
        {"steps": 8, "pulses": 3, "pad": 1, "rate": "1/8"},
        {"steps": 8, "pulses": 2, "pad": 3, "rate": "1/8", "rotation": 2},
        kind="drum",
    )
    assert [(n.start, n.pitch) for n in notes(score)] == [
        (0, 53),
        (960, 55),
        (1440, 53),
        (2880, 53),
        (2880, 55),
    ]


def test_muted_five_step_cycle_keeps_phase_through_bar_lines():
    lane = {
        "steps": 5,
        "pulses": 1,
        "note": "Bb3",
        "transpose": 12,
        "level": 57,
        "rate": "1/4",
        "gate": 75,
        "mute_bars": [2],
    }
    assert notes(pattern("euclid", lane, bars=3)) == [
        Note(0, 720, 70, 57),
        Note(9600, 10320, 70, 57),
    ]


def test_dots_triplets_rotate_across_bars_with_individual_levels():
    lane = {
        "steps": [1, None, {"pad": 3, "level": 33}, None, None],
        "rotation": -1,
        "rate": "1/8T",
    }
    events = notes(pattern("dots", lane, kind="drum", bars=2))
    assert [n.start for n in events] == [320 * i for i in [1, 4, 6, 9, 11, 14, 16, 19, 21]]
    assert [(n.pitch, n.velocity) for n in events[:2]] == [(55, 33), (53, 100)]


def test_dots_tie_skips_failed_condition_and_ends_at_mute_or_score_end():
    lane = {
        "rate": "1/4",
        "mute_bars": [3],
        "steps": [{"note": "C4", "gate": "tie"}, None, {"note": "G4", "condition": [1, 4]}, None],
    }
    assert notes(pattern("dots", lane, bars=4)) == [
        Note(0, 2 * PPQ, 60, 100),
        Note(2 * PPQ, 2400, 67, 100),
        Note(4 * PPQ, 8 * PPQ, 60, 100),
        Note(12 * PPQ, 16 * PPQ, 60, 100),
    ]


def test_odd_ratchets_fill_each_step_and_release_before_retrigger():
    lane = {"steps": [{"note": 60, "ratchet": 7, "gate": 100}], "rate": "1/16"}
    track = compile_score(pattern("dots", lane)).tracks[0]
    assert len(track.notes) == 16 * 7
    assert track.notes[7].start == 240
    assert track.notes[-1].stop == 4 * PPQ
    assert track.messages(1)[1:3] == [(40, (128, 60, 0)), (40, (144, 60, 100))]


@pytest.mark.parametrize(
    "engine,lane",
    [
        ("euclid", {"note": "C4", "steps": 8, "pulses": 9}),
        ("euclid", {"pad": 1, "steps": 8, "pulses": 1}),
        ("dots", {"steps": [60] * 65}),
        ("dots", {"steps": [127], "transpose": 1}),
        ("dots", {"steps": [60], "rate": "1/7"}),
        ("dots", {"steps": [60], "mute_bars": [0]}),
        ("dots", {"steps": [{"note": 60, "level": True}]}),
        ("dots", {"steps": [{"note": 60, "ratchet": 9}]}),
        ("dots", {"steps": [{"note": 60, "condition": [3, 2]}]}),
        ("dots", {"steps": [{"note": 60, "fx1": 20}]}),
        ("dots", {"steps": [None]}),
        ("dots", {"steps": [{"note": 60, "nudge": 13}]}),
        ("dots", {"steps": [{"note": 60, "chance": -1}]}),
        ("dots", {"steps": [{"note": 60, "ramp": "random"}]}),
        ("euclid", {"steps": 8, "pulses": 3, "note": 60, "octave": 3}),
    ],
)
def test_invalid_patterns_are_rejected(engine, lane):
    with pytest.raises(ValueError):
        pattern(engine, lane)


def test_track_limits_and_pitch_collisions():
    lane = {"steps": [60]}
    with pytest.raises(ValueError, match="six lanes"):
        pattern("dots", *[lane] * 7)
    with pytest.raises(ValueError, match="Overlapping"):
        pattern("dots", lane, lane)
    with pytest.raises(ValueError, match="8192"):
        pattern("dots", {"rate": "1/32T", "steps": [{"note": 60, "ratchet": 8}]}, bars=24)


@pytest.mark.parametrize("name,count", [("euclid", 50), ("dots", 32)])
def test_examples_round_trip_to_editable_score(name, count):
    path = Path(__file__).resolve().parents[1] / "examples" / f"{name}.json"
    spec = json.loads(path.read_text())
    score = json.loads(json.dumps(generate(spec)))
    assert spec == json.loads(path.read_text())
    assert len(notes(score)) == count
    score["tracks"][0]["notes"][0][3] = 42
    assert notes(score)[0].velocity == 42


def test_euclid_firmware_clockwise_triplet_trace():
    # eu_advance, 384 calls with inc=1<<14. Positive rotation wraps a hit to zero.
    lane = {
        "note": 52,
        "steps": 7,
        "pulses": 3,
        "rotation": 2,
        "rate": "1/8T",
        "gate": 55,
        "octave": 1,
    }
    assert notes(pattern("euclid", lane)) == [
        Note(10 * t, 10 * (t + 18), 64, 100) for t in [0, 64, 160, 224, 288]
    ]


def test_dots_firmware_decision_and_retrigger_trace():
    # Captured from dots.c dt_advance at 96 callbacks/beat, initial dt_rng.
    # Lane 2's draws interleave with lane 1 only after its condition passes.
    melody = {
        "steps": [
            {"note": 60, "level": 101, "ratchet": 3, "nudge": -4, "ramp": "up"},
            {"note": 61, "level": 73, "ratchet": 2, "gate": "tie", "nudge": 6, "ramp": "down"},
            {"note": 62, "level": 80, "gate": 80, "condition": [1, 2], "chance": 50, "nudge": -8},
            {"note": 63, "level": 50, "chance": 50},
        ]
    }
    pulse = {"steps": [{"note": 67, "chance": 50}]}
    events = notes(pattern("dots", melody, pulse))
    assert [n.start // 10 for n in events if n.pitch == 67] == [
        0,
        24,
        48,
        96,
        144,
        168,
        216,
        240,
        264,
        288,
        312,
        336,
    ]
    assert [
        (n.start // 10, n.stop // 10, n.pitch, n.velocity) for n in events if n.pitch != 67
    ] == [
        (0, 4, 60, 33),
        (8, 12, 60, 67),
        (16, 20, 60, 101),
        (30, 40, 61, 73),
        (40, 42, 62, 80),
        (42, 92, 61, 36),
        (92, 96, 60, 33),
        (100, 104, 60, 67),
        (108, 112, 60, 101),
        (126, 138, 61, 73),
        (138, 168, 61, 36),
        (168, 180, 63, 50),
        (188, 192, 60, 33),
        (196, 200, 60, 67),
        (204, 208, 60, 101),
        (222, 234, 61, 73),
        (234, 284, 61, 36),
        (284, 288, 60, 33),
        (292, 296, 60, 67),
        (300, 304, 60, 101),
        (318, 330, 61, 73),
        (330, 360, 61, 36),
        (360, 372, 63, 50),
        (380, 384, 60, 33),
    ]
    muted = notes(pattern("dots", dict(melody, mute_bars=[1]), pulse))
    assert muted == [n for n in events if n.pitch == 67]
