"""Read the REA-derived factory index. These are factory defaults, never live device state."""

from functools import lru_cache

from .files import ROOT, read_json
from .score import FIRST_PAD, compile_score, number

BANK = ROOT / "research" / "factory"


@lru_cache(maxsize=1)
def bank():
    try:
        return read_json(BANK / "index.json")
    except FileNotFoundError as exc:
        raise ValueError(
            "Factory bank missing. Run scripts/import_factory.py with a stock image."
        ) from exc


def catalog(all_presets=False):
    db = bank()
    result = {
        "source": f"Factory defaults #{db['firmware']}. Current user slots are unknown.",
        "sequencers": [r["type"] for r in db["seq_types"]],
        "effects": [r["type"] for r in db["fx_types"]],
        "lfos": [r["type"] for r in db["lfo_types"]],
    }
    for kind in ("drum", "synth"):
        slots = {int(r["id"]) + 1: r["patch"]["name"] for r in db[kind + "_slots"]}
        presets = db[kind + "_presets"]
        result[kind] = {
            "factory_slots": slots,
            "preset_count": len(presets),
            "renderable": [r["patch"]["name"] for r in presets if "pcm" in r],
        }
        if all_presets:
            result[kind]["presets"] = [
                {"name": r["patch"]["name"], "engine": r["patch"]["type"], "folder": r["folder"]}
                for r in presets
            ]
    return result


def preset(kind, name, *, require_pcm=True):
    name = name or ("peek" if kind == "drum" else "suitcase")
    for row in bank()[kind + "_presets"]:
        if row["patch"]["name"].casefold() == name.casefold():
            if require_pcm and "pcm" not in row:
                raise ValueError(
                    f"{name} uses the hardware {row['patch']['type']} engine. "
                    "Select it on the OP-1 or choose a sample in op1 sounds."
                )
            return row
    raise ValueError(f"Unknown factory {kind} sound: {name}. See op1 sounds.")


def sequence(engine, kind, *, bpm=76, bars=4, key=1, sound=None):
    """Reconstruct a factory sequence as editable host notes. Timing is a 16th-note interpretation."""
    if kind not in ("drum", "synth") or engine not in ("finger", "pattern", "endless"):
        raise ValueError("Choose drum or synth and finger, pattern or endless")
    number(key, 1, 14 if engine == "finger" else 1, "Finger key", True)
    db = bank()
    table = {"finger": "okseq", "pattern": "drumseq", "endless": "endless"}[engine]
    data = next(r["data"] for r in db[table] if r["is_synth"] == str(int(kind == "synth")))
    if engine == "finger":
        start = (key - 1) * 64
        steps = [
            [n for n in data["notes"][i : i + 2] if n >= 0]
            for i in range(start, start + 2 * data["length"][key - 1], 2)
        ]
    elif engine == "pattern":
        steps = [
            [FIRST_PAD + i for i in range(24) if mask & (1 << i)]
            for mask in data["notes"][: data["length"]]
        ]
    else:
        steps = [[FIRST_PAD + step[0]] if step else [] for step in data["steps"]]
    length = min(len(steps), 16 * number(bars, 1, 256, "bars", True))
    notes = []
    for i, pitches in enumerate(steps[:length]):
        if not pitches:
            continue
        if kind == "drum":
            pitches = [n - FIRST_PAD + 1 for n in pitches]
        beat = i * 0.25 + (i % 2) * ((data["swing"] - 50) / 200)
        notes.append([round(beat, 5), sorted(set(pitches)), 0.1 if kind == "drum" else 0.18, 85])
    sound = sound or ("peek" if kind == "drum" else "suitcase")
    part = {"name": engine, "kind": kind, "sound": sound, "loop": length / 4, "notes": notes}
    spec = {"bpm": bpm, "bars": bars, "tracks": [part]}
    compile_score(spec)
    return spec
