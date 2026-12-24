import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from op1 import cli, firmware, plugins, remote, screen


@pytest.fixture
def snap():
    # Pin only public release filenames and sizes independently of the catalog loader.
    sizes = json.loads(Path(__file__).with_name("plugins84_sizes.json").read_text())
    return {"op1r": {"version": 84}, "plugins": sizes}


def test_catalog_matches_capabilities_and_inventory(monkeypatch, snap):
    monkeypatch.setattr(firmware, "probe", Mock(return_value=snap))
    result = cli.run(cli._parser().parse_args(["plugins", "--live"]))
    assert result["by_type"] == {
        "synth": 28,
        "fx": 21,
        "seq": 7,
        "drum": 2,
        "sampler": 1,
        "tool": 2,
    }
    assert result["inventory"]["matching_names_and_sizes"] == 61
    assert len({p["guide"] for p in result["plugins"]}) == 61
    assert {p["file"] for p in result["plugins"]} == set(snap["plugins"])
    for p in result["plugins"]:
        if p["kind"] in ("fx", "synth"):
            assert len(p["page_1"]) == 4
            assert len(p["candidate_cc"]) == (3 if p["kind"] == "fx" else 1)
            for group, ccs in p["candidate_cc"].items():
                for i, cc in enumerate(ccs, 1):
                    assert remote.plan(group, index=i, value=42, param_channel=16)[0][0] == (
                        191,
                        cc,
                        42,
                    )
        else:
            assert "candidate_cc" not in p


def test_local_query_and_aliases(monkeypatch):
    monkeypatch.setattr(firmware, "probe", Mock(side_effect=AssertionError("offline")))
    assert plugins.catalog("Tape", kind="fx")["plugins"][0]["page_1"]["green"] == "feedback"
    assert plugins.catalog("juni")["plugins"][0]["file"] == "juni.op1p"
    assert plugins.catalog("chorus")["matches"] > 1
    assert plugins.catalog("SamPLER+")["plugins"][0]["file"] == "samplerplus.op1p"
    assert plugins.catalog("PITCH DELAY")["plugins"][0]["file"] == "pitch_delay.op1p"
    assert plugins.catalog("in_a_room.op1p")["matches"] == 1
    assert not plugins.catalog("randomiser", kind="fx")["plugins"]
    for opts in [{"kind": "bogus"}, {"query": " "}, {"query": ["invalid"]}, {"live": 1}]:
        with pytest.raises(ValueError):
            plugins.catalog(**opts)


def test_unknown_files_and_stale_build(monkeypatch):
    mock = Mock(
        return_value={"op1r": {"version": 84}, "plugins": {"bonus.op1p": 1, "tape.op1p": 1}}
    )
    monkeypatch.setattr(firmware, "probe", mock)
    result = plugins.catalog(live=True)
    stats = result["inventory"]
    assert stats["other_files"] == ["bonus.op1p"] and stats["different_size"] == ["tape.op1p"]
    assert len(stats["missing"]) == 60
    assert not any("candidate_cc" in p for p in result["plugins"])
    for reply in [
        {"op1r": None},
        {"op1r": {"version": 83}, "plugins": {}},
        {"op1r": {"version": 84}},
    ]:
        mock.return_value = reply
        with pytest.raises(ValueError):
            plugins.catalog(live=True)


def frame(*words):
    return [
        {
            "text": w,
            "bounds": [1, 1 + i * 15, 60, 14],
            "confidence": 0.98,
            "bright_fraction": 0.58 if not i else 0.12,
        }
        for i, w in enumerate(words)
    ]


@pytest.mark.parametrize(
    "kind,words,file",
    [
        ("seq", ["DOTS", "EUCLID", "ENDLESS"], "dots.op1p"),
        ("synth", ["HOLLOW SAINT", "JUNI", "CLUSTER"], "hollowsaint.op1p"),
        ("synth", ["SAMPLER+", "JUNI", "FM"], "samplerplus.op1p"),
        ("fx", ["TAPE", "PITCH DELAY", "CWO"], "tape.op1p"),
    ],
)
def test_browser_recognizes_plugin_and_stock_mix(kind, words, file):
    assert screen._hints(frame(*words)) == {
        "page": kind + " browser",
        "highlight_candidate": words[0],
        "plugin_candidate": file,
    }


def test_browser_does_not_choose_between_multiple_lists_or_duplicates():
    assert screen._hints(frame("TAPE", "TAPE", "TAPE", "FX")) == {}
    assert screen._hints(frame("DOTS", "EUCLID", "ENDLESS", "VOLTAGE", "JUNI", "FM")) == {}
