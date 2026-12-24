"""Offline variations of original OP-1 patches.

Use describe(source)["editable"] for inclusive integer limits. These are conservative
edit windows from #242/#246 factory presets/defaults and op1r 84 snapshots, not
calibrated hardware limits. Values are raw patch units, never seconds, dB or MIDI.
Example edits for a synth: {"adsr": [64, 1088, 32767, 6080], "fx_active": true}.
For a sampled kit: {"pads": {"1": {"pitch": 194, "volume": 7268}}}.
For DBox: {"pads": {"2": {"copy_from": 1}}} copies the original first pad.
"""

import json
from copy import deepcopy
from pathlib import Path

from . import patch
from .files import local

_ADSR = [[64, 13888], [64, 16320], [0, 32767], [64, 16320]]
_ENGINE = {
    "cluster": [[3072, 17408], [4000, 32767], [512, 21120], [3, 1638]],
    "digital": [[0, 31744], [2816, 24320], [-32768, 32767], [0, 30690]],
    "drwave": [[42, 24154], [204, 16000], [1336, 15609], [0, 28920]],
    "fm": [[0, 32767], [0, 32767], [1024, 17408], [0, 32767]],
    "phase": [[0, 32767], [0, 29491], [0, 32767], [0, 32767]],
    "pulse": [[15200, 23168], [6464, 16384], [0, 16384], [-9288, 6141]],
    "dna": [[-21299, 32767], [4608, 12800], [0, 32767], [0, 32767]],
    "string": [[64, 6720], [512, 24064], [0, 16384], [8256, 16448]],
    "dsynth": [[5576, 32767], [0, 32767], [0, 32767], [0, 32767]],
    "voltage": [[0, 22927], [0, 32767], [0, 27880], [0, 32767]],
}
_FX = {
    "grid": [[1344, 12824], [1344, 15120], [12136, 28165], [6854, 32767]],
    "punch": [[5344, 11538], [0, 28315], [3072, 25088], [13240, 32767]],
    "delay": [[3392, 11200], [3932, 32767], [0, 16384], [1332, 32767]],
    "phone": [[3996, 20480], [3072, 14720], [1536, 15456], [1024, 19455]],
    "spring": [[1344, 16448], [9920, 16448], [0, 16384], [2047, 26120]],
    "cwo": [[0, 22527], [0, 29055], [0, 32767], [0, 32767]],
    "nitro": [[64, 7744], [-31744, 23552], [0, 20643], [2880, 16448]],
}
_LFO = {
    "tremolo": [[2289, 29816], [-32767, 32767], [-18663, 32767], [0, 32767]],
    "value": [[0, 12776], [-32767, 32767], [1024, 11264], [1024, 15360]],
    "random": [[1023, 32767], [4000, 31743], [2000, 5120], [5248, 30129]],
    "element": [[1024, 7168], [-32767, 32767], [1024, 7168], [1024, 15360]],
    "midi": [[1024, 2000], [2000, 6304], [2000, 11120], [2000, 15360]],
    "bend": [[1024, 15360], [1024, 7168], [-12758, 32767], [-1664, 3584]],
    "crank": [[-2624, 7680], [16384, 30143], [1024, 5824], [1024, 15360]],
}
_PAD = {"pitch": [-970, 6208], "volume": [6806, 8192]}


def _integer(key, value, bounds):
    lo, hi = bounds
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{key} requires an integer from {lo} to {hi}")


def _controls(report):
    m = report["metadata"]
    engine = m["type"]
    if not isinstance(m.get("name"), str) or not m["name"].strip():
        raise ValueError("Missing patch name")
    _integer("octave", m.get("octave"), [-4, 4])
    controls = {}
    vectors = ["dyna_env"] if report["kind"] == "drum" else ["adsr", "knobs"]
    if engine == "drum":
        vectors.extend(["pitch", "volume", "reverse", "playmode"])
        controls["pads"] = _PAD
        for field, (lo, hi) in _PAD.items():
            if any(not lo <= v <= hi for v in m[field]):
                report["read_only"] = f"Pad {field} outside verified range"
    elif engine == "dbox":
        controls["pads"] = {"copy_from": [1, 24]}
        for row in m["dbox_data"]:
            for value in row:
                _integer("dbox_data", value, [-32768, 32767])
    else:
        controls.update(adsr=_ADSR, octave=[-4, 4])
        if engine == "sampler":
            freq = m.get("base_freq")
            if type(freq) not in (int, float) or not 0 < freq <= 22050:
                raise ValueError("Invalid sampler base_freq")
            start, loop_start, loop_end, end = m["knobs"][:4]
            if not start <= loop_start <= loop_end <= end:
                raise ValueError("Invalid sampler loop")
        elif engine in _ENGINE:
            controls["knobs"] = _ENGINE[engine]
        elif engine == "iter":
            report["read_only"] = (
                "Marked iter slot" if m["knobs"][4] or "opus" in m else "Stock iter slot"
            )
        else:
            raise ValueError("Unsupported engine")
    for group, modules in (("fx", _FX), ("lfo", _LFO)):
        module = m.get(group + "_type")
        active = group + "_active"
        params = group + "_params"
        if not isinstance(module, str) or type(m.get(active)) is not bool:
            raise ValueError(f"Invalid {group} type or activation")
        if module not in modules:
            report["read_only"] = f"Unsupported {group} module: {module}"
        else:
            controls[params] = modules[module]
            controls[active] = "boolean"
        vectors.append(params)
    for key in vectors:
        patch._vector(m, key, 24 if key in ("pitch", "volume", "reverse", "playmode") else 8)
        for value in m[key]:
            _integer(key, value, [-32768, 32767])
    if "read_only" in report:
        return {}
    for key in ("adsr", "knobs", "fx_params", "lfo_params"):
        if key in controls:
            for i, bounds in enumerate(controls[key]):
                if not bounds[0] <= m[key][i] <= bounds[1]:
                    report["read_only"] = f"{key}[{i}] outside verified range"
                    return {}
    return deepcopy(controls)


def _decode(data, path):
    if len(data) > 2**21:
        raise ValueError("Patch exceeds 2 MiB")
    report, span = patch._parse_with_span(data, path)
    # Reject non-finite JSON even in fields we won't edit.
    json.dumps(report["metadata"], allow_nan=False)
    report["editable"] = _controls(report)
    return report, span


def _read(source):
    with local(source) as file:
        data = file.read(2**21 + 1)
    report, span = _decode(data, source)
    return data, report, span


def describe(source: Path) -> dict:
    """Inspect a local patch and list allowed edits. Empty editable means read-only."""
    return _read(source)[1]


def _edit_pads(m, pads, limits):
    if not isinstance(pads, dict) or not pads:
        raise ValueError("Expected pad edits keyed by '1' through '24'")
    original = m["dbox_data"].copy() if m["type"] == "dbox" else None
    for pad, changes in pads.items():
        if pad not in {str(i) for i in range(1, 25)}:
            raise ValueError("Pad keys must be strings '1' through '24'")
        if not isinstance(changes, dict) or not changes or changes.keys() - limits.keys():
            raise ValueError("Expected pad edits from " + ", ".join(limits))
        for key, value in changes.items():
            _integer(key, value, limits[key])
            if original is not None:
                m["dbox_data"][int(pad) - 1] = original[value - 1]
            else:
                m[key][int(pad) - 1] = value


def vary(source: Path, output: Path, edits: dict) -> dict:
    """Create a new .aif/.aiff named from output.stem. Return describe(output).

    adsr (attack, decay, sustain, release), knobs, fx_params and lfo_params
    take exactly four raw integers in stored order. Slots 5–8 stay untouched.
    fx_active/lfo_active require booleans. octave is an integer shift in octaves.
    pads uses string keys "1"–"24" and raw pitch and/or volume integers for samples.
    DBox pads take copy_from (1–24), always relative to the original kit.
    """
    data, report, span = _read(source)
    if "read_only" in report:
        raise ValueError("Read-only patch: " + report["read_only"])
    patch.validate(output, report["kind"], 1)
    if not isinstance(edits, dict) or not edits:
        raise ValueError("Expected a nonempty edit object")
    m = report["metadata"]
    for key, value in edits.items():
        if key not in report["editable"]:
            raise ValueError(f"Unsupported edit: {key}")
        limits = report["editable"][key]
        if key == "pads":
            _edit_pads(m, value, limits)
        elif key in ("fx_active", "lfo_active"):
            if type(value) is not bool:
                raise ValueError(f"{key} requires a boolean")
            m[key] = value
        elif key == "octave":
            _integer(key, value, limits)
            m[key] = value
        else:
            patch._vector(edits, key, 4)
            for i, item in enumerate(value):
                _integer(f"{key}[{i}]", item, limits[i])
            m[key][:4] = value
    m["name"] = output.stem
    result = patch._chunk(b"FORM", data[8 : span.start] + patch._appl_chunk(m) + data[span.stop :])
    checked, _ = _decode(result, output)
    if checked["metadata"] != m:
        raise ValueError("Metadata did not round-trip")
    with local(output, writing=True) as file:
        file.write(result)
        file.seek(0)
        if file.read() != result:
            raise OSError("Patch write verification failed")
    return checked


def slots(source: Path) -> dict:
    """Read last-saved numbered slots only. No assumptions about a connected unit."""
    if not source.is_dir() or source.is_symlink():
        raise ValueError("Expected local OP-1 backup folder")
    rows = []
    for kind in ("synth", "drum"):
        parent = source / kind / "user"
        if parent.is_symlink() or parent.parent.is_symlink():
            raise ValueError("No symlinks in slot folders")
        for i in range(1, 9):
            path = parent / f"{i}.aif"
            if not path.exists():
                continue
            info = describe(path)
            if info["kind"] != kind:
                raise ValueError(f"Unexpected patch type at {path}")
            meta = info["metadata"]
            row = {
                "mode": kind,
                "slot": i,
                "name": meta["name"],
                "engine": meta["type"],
                "fx": meta["fx_type"] if meta["fx_active"] else None,
                "lfo": meta["lfo_type"] if meta["lfo_active"] else None,
                "sample_based": info["sample_based"],
                "path": str(path),
                "editable": list(info["editable"]),
            }
            if meta["type"] == "sampler":
                row["base_freq_hz"] = meta["base_freq"]
            rows.append(row)
    if not rows:
        raise ValueError("No numbered OP-1 patches in synth/user or drum/user")
    return {"snapshot_only": True, "active_slot": None, "slots": rows}
