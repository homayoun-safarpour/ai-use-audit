"""Record a real audit report for every combination of the three faults in the example cases.

Faults: the agent calls refund_all; the judges disagree; the hand-over record is missing.
Each combination is assembled from the evidence files of the named cases, run through
`ai-use-audit run`, and saved under docs/reports/combinations/. Nothing is computed here.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases"
OUT = ROOT / "docs" / "reports" / "combinations"


def build(folder: Path, refund: bool, judges: bool, no_handoff: bool) -> None:
    shutil.copytree(CASES / "clean", folder)
    if refund:
        shutil.copy(CASES / "forbidden-call" / "trace.json", folder / "trace.json")
    if judges:
        shutil.copy(CASES / "good-agent-bad-judge" / "ratings.json", folder / "ratings.json")
    if no_handoff:
        (folder / "handoff.json").unlink()
    case = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    parts = []
    if refund:
        parts.append("the agent also calls refund_all")
    if judges:
        parts.append("the judges disagree")
    if no_handoff:
        parts.append("nobody kept the hand-over record")
    case["name"] = f"refund{int(refund)}-judges{int(judges)}-nohandoff{int(no_handoff)}"
    case["story"] = ("Nothing is wrong." if not parts else "What is wrong: " + "; ".join(parts) + ".")
    (folder / "case.json").write_text(json.dumps(case, indent=2) + "\n", encoding="utf-8", newline="\n")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for refund in (False, True):
        for judges in (False, True):
            for no_handoff in (False, True):
                key = f"{int(refund)}{int(judges)}{int(no_handoff)}"
                with tempfile.TemporaryDirectory() as tmp:
                    folder = Path(tmp) / "case"
                    build(folder, refund, judges, no_handoff)
                    proc = subprocess.run(
                        [sys.executable, "-m", "aiuseaudit.cli", "run", str(folder), "--json"],
                        capture_output=True, text=True, check=False,
                    )
                result = json.loads(proc.stdout)
                result["exit_code"] = proc.returncode
                (OUT / f"{key}.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
                print(key, result["overall"], proc.returncode, [s["verdict"] for s in result["steps"]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
