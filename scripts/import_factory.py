"""Index unmodified public OP-1 data files locally with REA. Never connect to hardware."""

import argparse
import hashlib
import io
import json
import lzma
import os
import shutil
import subprocess
import tarfile
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUPPORTED = {
    "f6b1095c488c457d3752c7674f70a412294a383e382eb9f616d7d1f15eb821cf": 242,
    "c5315218f825f143b415ca554516541898abee843d3a236df0b54c04e1fb13a9": 246,
}
TABLES = {
    "op1_factory": [
        "synth_types",
        "drum_types",
        "lfo_types",
        "fx_types",
        "seq_types",
        "synth_presets",
        "drum_presets",
    ],
    "op1": ["knobs", "synth_slots", "drum_slots", "sequencer", "drumseq", "endless", "okseq"],
    "tape": ["tape", "clips"],
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def index(image, destination):
    raw = image.read_bytes()
    version = SUPPORTED.get(sha(raw))
    if not version or zlib.crc32(raw[4:]) != int.from_bytes(raw[:4], "little"):
        raise ValueError("Supply the stock #242 or #246 .op1 file. No output was written.")
    bundled = ROOT / "tools" / "factory" / "node_modules" / ".bin" / "rea"
    exe = str(bundled) if bundled.is_file() else shutil.which("rea")
    if not exe:
        raise ValueError("See docs/factory.md for the optional REA CLI and Node version.")
    env = os.environ.copy()
    report = {
        "firmware": version,
        "sha256": sha(raw),
        "crc32": "matched",
        "rea": subprocess.check_output([exe, "--version"], text=True, env=env).strip(),
        "databases": {},
        "samples": {},
    }
    detail = ["--detail", "complete"] if int(report["rea"].split(".")[0]) >= 7 else []
    data = {"firmware": version}
    if destination.exists():
        raise FileExistsError(destination)
    archive = lzma.decompress(raw[4:], format=lzma.FORMAT_ALONE)
    with (
        tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar,
        tempfile.TemporaryDirectory(dir=destination.parent) as temporary,
    ):
        work = Path(temporary)
        for db, tables in TABLES.items():
            path = work / f"{db}.db"
            path.write_bytes(tar.extractfile(f"content/{path.name}").read())
            digest = sha(path.read_bytes())
            table_info = {}
            report["databases"][db] = {"sha256": digest, "tables": table_info}
            for table in tables:
                cmd = [
                    exe,
                    "inspect-sqlite-database",
                    str(path),
                    "--table",
                    table,
                    "--row-limit",
                    "250",
                    *detail,
                    "--format",
                    "json",
                ]
                run = subprocess.run(
                    cmd, env=env, capture_output=True, text=True, timeout=60, check=False
                )
                if run.returncode or not run.stdout.strip():
                    raise RuntimeError(f"REA failed on {table}. {run.stderr[:400]}")
                evidence = json.loads(run.stdout)
                if "normalized_result" not in evidence:
                    raise RuntimeError(
                        f"REA returned incomplete data for {table}. Check the installed version."
                    )
                result = evidence["normalized_result"]
                rows = result["rows"]
                if rows["truncated"] or result["artifact"]["sha256"] != digest:
                    raise ValueError(f"Incomplete or mismatched REA result for {table}")
                records = []
                for row in rows["values"]:
                    record = {col: cell.get("value") for col, cell in zip(rows["columns"], row)}
                    for col in ("data", "patch"):
                        if col in record:
                            record[col] = json.loads(record[col])
                    records.append(record)
                data[table] = records
                table_info[table] = {
                    "rows": len(records),
                    "columns": rows["columns"],
                    "evidence_id": evidence["evidence_id"],
                }
                (work / f"{table}.rea.json").write_text(run.stdout)
            path.unlink()
        speech = tar.extractfile("content/audio/speech/op1patch.raw").read()
        (work / "op1patch.raw").write_bytes(speech)
        report["hardware_patch_placeholder"] = {"frames": len(speech) // 2, "sha256": sha(speech)}
        for kind, engine in [("drum", "drum"), ("synth", "sampler")]:
            for preset in data[f"{kind}_presets"]:
                patch = preset["patch"]
                if patch["type"] != engine:
                    continue
                name = patch["name"]
                pcm = tar.extractfile(f"content/audio/factory_{kind}/{name}.raw").read()
                file = f"{kind}_{preset['id']}.raw"
                preset["pcm"] = file
                (work / file).write_bytes(pcm)
                report["samples"][f"{kind}/{name}"] = {"frames": len(pcm) // 2, "sha256": sha(pcm)}
        (work / "index.json").write_text(json.dumps(data, ensure_ascii=False))
        (work / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        work.rename(destination)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--destination", type=Path, default=ROOT / "research/factory")
    args = parser.parse_args()
    args.destination.parent.mkdir(exist_ok=True, parents=True)
    summary = index(args.image, args.destination)
    print(
        json.dumps(
            {
                "output": str(args.destination),
                "firmware": summary["firmware"],
                "sample_presets": len(summary["samples"]),
            }
        )
    )
