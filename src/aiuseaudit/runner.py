"""Run the steps of one audit case and collect what each tool said.

This module holds no checking logic. Every verdict comes from the exit code of an
external tool, translated by vocabulary.json into PASS, FAIL, ERROR or NOT RUN.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from importlib import metadata, resources
from pathlib import Path

WORDS = ("PASS", "FAIL", "ERROR", "NOT RUN")


def load_vocabulary() -> dict:
    text = resources.files("aiuseaudit").joinpath("vocabulary.json").read_text(encoding="utf-8")
    return json.loads(text)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _version(dist: str | None) -> str:
    if not dist:
        return "reads a file"
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return "not installed"


def _first_line(text: str, contains: str = "") -> str:
    """First non-empty output line; when 'contains' is given, the first line that holds it."""
    lines = [line.strip().lstrip("-# ").replace("**", "") for line in text.splitlines() if line.strip()]
    for line in lines:
        if contains and contains.lower() in line.lower():
            return line[:200]
    return lines[0][:200] if lines else ""


def run_step(step: dict, case_dir: Path, vocabulary: dict) -> dict:
    tool = step["tool"]
    entry = vocabulary.get(tool)
    row = {
        "id": step["id"],
        "question": step["question"],
        "tool": tool,
        "optional": bool(step.get("optional", False)),
        "command": " ".join("python" if a == "{python}" else a for a in step["argv"]),
        "exit_code": None,
        "evidence_line": "",
        "evidence_sha256": {},
        "tool_version": _version(entry.get("distribution") if entry else None),
    }
    if entry is None:
        row.update(verdict="ERROR", evidence_line=f"no vocabulary entry for tool {tool!r}")
        return row
    missing = [name for name in step.get("evidence", []) if not (case_dir / name).is_file()]
    for name in step.get("evidence", []):
        if (case_dir / name).is_file():
            row["evidence_sha256"][name] = _sha256(case_dir / name)
    if missing:
        row.update(verdict="ERROR", evidence_line="evidence file missing: " + ", ".join(missing))
        return row
    argv = [sys.executable if a == "{python}" else a for a in step["argv"]]
    if argv[0] != sys.executable and shutil.which(argv[0]) is None:
        row.update(verdict="NOT RUN", evidence_line=f"{argv[0]} is not installed")
        return row
    try:
        proc = subprocess.run(argv, cwd=case_dir, capture_output=True, text=True, timeout=120, check=False)
    except subprocess.TimeoutExpired:
        row.update(verdict="ERROR", evidence_line="timed out after 120 s")
        return row
    row["exit_code"] = proc.returncode
    wanted = step.get("evidence_contains", "")
    row["evidence_line"] = _first_line(proc.stdout, wanted) or _first_line(proc.stderr, wanted)
    verdict = entry["exit_codes"].get(str(proc.returncode), "ERROR")
    if verdict not in WORDS:
        verdict = "ERROR"
    row["verdict"] = verdict
    return row


def overall(rows: list[dict]) -> str:
    """PASS only when every required step is PASS. An optional step counts once it has run."""
    counted = [r for r in rows if not (r["optional"] and r["verdict"] == "NOT RUN")]
    verdicts = [r["verdict"] for r in counted]
    if "FAIL" in verdicts:
        return "FAIL"
    if any(v in ("ERROR", "NOT RUN") for v in verdicts):
        return "INCOMPLETE"
    return "PASS"


def run_case(case_dir: Path) -> dict:
    case = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
    vocabulary = load_vocabulary()
    rows = [run_step(step, case_dir, vocabulary) for step in case["steps"]]
    return {
        "case": case["name"],
        "story": case.get("story", ""),
        "synthetic": bool(case.get("synthetic", False)),
        "steps": rows,
        "overall": overall(rows),
    }
