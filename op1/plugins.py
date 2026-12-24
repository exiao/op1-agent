"""Searchable, read-only guide to op1r 84. File sizes are hints, never identities."""

import json
import re
from collections import Counter
from functools import cache
from pathlib import Path

from . import firmware, remote

_REV = "62a3a9db02f635c992e692d9adffffa6a27cf21a"
_MANUAL = f"https://github.com/pcppcp/op1r/blob/{_REV}/docs/"
COLORS = ("blue", "green", "white", "orange")
KINDS = ("synth", "drum", "sampler", "fx", "seq", "tool")
_GROUPS = {"synth": ("engine",), "fx": ("fx", "drum_fx", "master_fx")}


@cache
def _data():
    # filename stem -> release bytes, kind, description, manual page, four primary knobs
    return json.loads(Path(__file__).with_name("plugins84.json").read_text())


def slug(name):
    return re.sub("[^a-z0-9]", "", name.lower().removesuffix(".op1p").replace("+", "plus"))


def browser_names(kind):
    return {slug(name): name for name, (_, k, *_) in _data().items() if k == kind}


def catalog(query="", *, kind=None, live=False):
    """Lookup is offline by default. Live mode uses only the existing IDENT and LIST requests."""
    if not isinstance(query, str) or len(query) > 100 or (query and not slug(query)):
        raise ValueError("Search with a plug-in name, sound or control")
    if kind is not None and kind not in KINDS:
        raise ValueError("Unknown plug-in type")
    if type(live) is not bool:
        raise ValueError("live must be a boolean")
    inventory = None
    if live:
        answer = firmware.probe(plugins=True)
        if (answer.get("op1r") or {}).get("version") != 84 or "plugins" not in answer:
            raise ValueError("Plug-in matching requires live op1r 84")
        inventory = answer["plugins"]
    rows = []
    term = slug(query.strip())
    reference = {name + ".op1p": data[0] for name, data in _data().items()}
    for name, (size, k, role, manual, knobs) in _data().items():
        if kind and k != kind:
            continue
        if term and not any(term in slug(t) for t in (name, role, *knobs)):
            continue
        file = name + ".op1p"
        available = inventory is None or inventory.get(file) == size
        item = {"file": file, "kind": k, "use": role, "guide": _MANUAL + manual + ".md"}
        if inventory is not None:
            item["listed_bytes"] = inventory.get(file)
            item["matches_release_size"] = available
        if knobs:
            item["page_1"] = dict(zip(COLORS, knobs, strict=True))
            if available:
                item["candidate_cc"] = {
                    target: [remote.PARAMS[target][0] + i for i in range(4)]
                    for target in _GROUPS[k]
                }
        rows.append(item)
    rows.sort(key=lambda row: slug(row["file"]) != term)
    result = {
        "reference": "op1r 84",
        "live": live,
        "matches": len(rows),
        "by_type": dict(Counter(r["kind"] for r in rows)),
        "limits": "Reference only. Listed names and sizes cannot verify content, current selection, or audible effect. CC arrays follow blue, green, white, orange (indices 1–4). A matching active engine or enabled effect and separate PARAM channel are required. Panel edits can persist.",
        "plugins": rows,
    }
    if inventory is not None:
        result["inventory"] = {
            "listed": len(inventory),
            "matching_names_and_sizes": sum(inventory.get(f) == n for f, n in reference.items()),
            "other_files": sorted(set(inventory) - set(reference)),
            "missing": sorted(set(reference) - set(inventory)),
            "different_size": sorted(
                f for f in inventory if f in reference and inventory[f] != reference[f]
            ),
        }
    return result
