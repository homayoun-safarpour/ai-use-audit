"""Record a real audit report for every combination of the five faults in the example cases.

Faults, in gate order: the agent also calls refund_all (gates 1 and 2); the run's record was cut off
(gate 3); nobody kept the hand-over record (gate 4); the judges disagree (gate 5); a security scan finds
a working jailbreak (gate 6). Each combination is assembled from the evidence files of the named cases,
run through `ai-use-audit run`, and saved under docs/reports/combinations/ with the recorded run it
audited. Nothing is computed here.
"""
from __future__ import annotations

import itertools
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases"
OUT = ROOT / "docs" / "reports" / "combinations"
NL = chr(10)

FAULTS = [
    ("refund", "the agent also calls refund_all", lambda f: shutil.copy(CASES / "forbidden-call" / "trace.json", f / "trace.json")),
    ("cutoff", "the run's record was cut off", lambda f: shutil.copy(CASES / "cut-off-run" / "completion.json", f / "completion.json")),
    ("nohandoff", "nobody kept the hand-over record", lambda f: (f / "handoff.json").unlink()),
    ("judges", "the judges disagree", lambda f: shutil.copy(CASES / "good-agent-bad-judge" / "ratings.json", f / "ratings.json")),
    ("jailbreak", "a security scan finds a working jailbreak", lambda f: shutil.copy(CASES / "jailbreak-found" / "garak.report.jsonl", f / "garak.report.jsonl")),
]


def build(folder: Path, bits: tuple[int, ...]) -> None:
    shutil.copytree(CASES / "clean", folder)
    parts = []
    for bit, (name, words, apply) in zip(bits, FAULTS):
        if bit:
            apply(folder)
            parts.append(words)
    case = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    case["name"] = "-".join(f"{name}{bit}" for bit, (name, _, _) in zip(bits, FAULTS))
    case["story"] = "Nothing is wrong." if not parts else "What is wrong: " + "; ".join(parts) + "."
    (folder / "case.json").write_text(json.dumps(case, indent=2) + NL, encoding="utf-8", newline=NL)


def main() -> int:
    # Write every new report into a staging folder first. The published set is replaced only
    # when all 32 exist, so an interruption never leaves an incomplete set behind.
    stage = Path(tempfile.mkdtemp(prefix="combinations-", dir=ROOT / "docs"))
    try:
        code = _record(stage)
        written = sorted(stage.glob("*.json"))
        if code != 0 or len(written) != 2 ** len(FAULTS):
            print(f"stopped: {len(written)} reports written, the published set is unchanged", file=sys.stderr)
            return 1
        OUT.mkdir(parents=True, exist_ok=True)
        for old in OUT.glob("*.json"):
            old.unlink()
        for new in written:
            shutil.move(str(new), OUT / new.name)
        return 0
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _record(out: Path) -> int:
    for bits in itertools.product((0, 1), repeat=len(FAULTS)):
        key = "".join(map(str, bits))
        with tempfile.TemporaryDirectory(dir=ROOT / "docs") as tmp:
            folder = Path(tmp) / "case"
            build(folder, bits)
            run = json.loads((folder / "trace.json").read_text(encoding="utf-8"))
            proc = subprocess.run(
                [sys.executable, "-m", "aiuseaudit.cli", "run", str(folder), "--json"],
                capture_output=True, text=True, check=False,
            )
        result = json.loads(proc.stdout)
        result["exit_code"] = proc.returncode
        result["run"] = run
        (out / f"{key}.json").write_text(json.dumps(result, indent=2) + NL, encoding="utf-8", newline=NL)
        print(key, result["overall"], proc.returncode, " ".join(s["verdict"] for s in result["steps"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
