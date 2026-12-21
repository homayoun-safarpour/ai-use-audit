"""Run the steps of one audit case and collect what each tool said.

This module holds no checking logic. A verdict comes from the exit code of an external
tool, translated by vocabulary.json into PASS, FAIL, ERROR or NOT RUN. Two verdicts come
from the runner itself, before any tool runs: MISSING when a required evidence file is
absent, and NOT RUN when an optional step has no evidence (it is skipped, never a pass).
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from importlib import metadata, resources
from pathlib import Path

WORDS = ("PASS", "FAIL", "MISSING", "ERROR", "NOT RUN")
OUTPUT_LINES = 6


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


def _content_lines(text: str) -> list[str]:
    """Output lines without blank lines, headings and table rows, with Markdown marks removed."""
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "|")):
            continue
        lines.append(line.lstrip("- ").replace("**", "").replace("`", "")[:400])
    return lines


def _first_line(text: str, contains: str = "") -> str:
    """First content line; when 'contains' is given, the first line that holds it."""
    lines = _content_lines(text)
    for line in lines:
        if contains and contains.lower() in line.lower():
            return line
    return lines[0] if lines else ""


# Python flags for every child: -E ignores PYTHONPATH, -P keeps the case folder off the module
# search path, so a module placed in a case folder cannot replace the installed tool.
CHILD_FLAGS = ["-E", "-P"]

# The five gates every audit needs, as (tool, subcommand or adapter). Gate 6 is optional.
REQUIRED_GATES = [
    ("trace-gate", "check"),
    ("agt-policy-replay", "aiuseaudit.adapters.agt_policy_replay"),
    ("homi-gate", "check-completion"),
    ("homi-gate", "check-handoff"),
    ("judge-reliability-kit", "report"),
]


def _inside(case_dir: Path, name: object) -> bool:
    """True when 'name' is a plain relative file name that stays inside the case folder."""
    if not isinstance(name, str) or not name or Path(name).is_absolute():
        return False
    try:
        (case_dir / name).resolve().relative_to(case_dir.resolve())
    except ValueError:
        return False
    return True


def _plan(step: dict, entry: dict, case_dir: Path) -> tuple[list[str], str, str]:
    """Check a step against its vocabulary entry and return (argv to run, shown command, gate key).

    Raises ValueError with a reason when the step may not run. Nothing has been started then.
    """
    argv = step.get("argv")
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        raise ValueError("argv must be a non-empty list of words")
    evidence = step.get("evidence", [])
    if not isinstance(evidence, list) or not all(_inside(case_dir, n) for n in evidence):
        raise ValueError("every evidence name must be a relative file name inside the case folder")
    if entry.get("module"):
        if argv[0] != entry.get("command"):
            raise ValueError(f"{argv[0]} is not the command of {step['tool']}; the audit runs only the tools in its vocabulary")
        if len(argv) < 2 or argv[1] not in entry.get("subcommands", {}):
            raise ValueError(f"{step['tool']} may only run {sorted(entry.get('subcommands', {}))}")
        key, rest, flags = argv[1], argv[2:], entry["subcommands"][argv[1]]
        run = [sys.executable, *CHILD_FLAGS, "-m", entry["module"], argv[1], *rest]
        shown = ["python", *CHILD_FLAGS, "-m", entry["module"], argv[1], *rest]
    elif entry.get("adapter"):
        if argv[:3] != ["{python}", "-m", entry["adapter"]]:
            raise ValueError(f"{step['tool']} may only run python -m {entry['adapter']}")
        key, rest, flags = entry["adapter"], argv[3:], []
        run = [sys.executable, *CHILD_FLAGS, "-m", entry["adapter"], *rest]
        shown = ["python", *CHILD_FLAGS, "-m", entry["adapter"], *rest]
    else:
        raise ValueError(f"no way to run {step['tool']!r}")
    files = [a for a in rest if not a.startswith("-")]
    bad_flags = [a for a in rest if a.startswith("-") and a not in flags]
    if bad_flags:
        raise ValueError(f"flags not allowed for this gate: {', '.join(bad_flags)}")
    if sorted(files) != sorted(evidence):
        raise ValueError("the files given to the tool must be exactly the evidence files, so the hashes name what it read")
    return run, " ".join(shown), key


def run_step(step: dict, case_dir: Path, vocabulary: dict) -> dict:
    tool = step.get("tool")
    entry = vocabulary.get(tool)
    row = {
        "id": step.get("id", "?"),
        "question": step.get("question", ""),
        "tool": tool,
        "optional": bool(step.get("optional", False)),
        "command": "",
        "gate": None,
        "exit_code": None,
        "evidence_line": "",
        "output": [],
        "evidence_sha256": {},
        "tool_version": _version(entry.get("distribution") if entry else None),
    }
    if entry is None:
        row.update(verdict="ERROR", evidence_line=f"no vocabulary entry for tool {tool!r}")
        return row
    try:
        argv, row["command"], row["gate"] = _plan(step, entry, case_dir)
    except ValueError as exc:
        row.update(verdict="ERROR", evidence_line=f"not started: {exc}")
        return row
    missing = [name for name in step.get("evidence", []) if not (case_dir / name).is_file()]
    for name in step.get("evidence", []):
        if (case_dir / name).is_file():
            row["evidence_sha256"][name] = _sha256(case_dir / name)
    if missing:
        if row["optional"]:
            row.update(verdict="NOT RUN", evidence_line="optional step skipped: no " + ", ".join(missing))
        else:
            row.update(verdict="MISSING", evidence_line="required evidence missing: " + ", ".join(missing))
        return row
    if entry.get("module") and row["tool_version"] == "not installed":
        row.update(verdict="NOT RUN", evidence_line=f"{entry.get('distribution')} is not installed")
        return row
    try:
        proc = subprocess.run(argv, cwd=case_dir, capture_output=True, text=True, timeout=120, check=False)
    except subprocess.TimeoutExpired:
        row.update(verdict="ERROR", evidence_line="timed out after 120 s")
        return row
    row["exit_code"] = proc.returncode
    wanted = step.get("evidence_contains", "")
    row["evidence_line"] = _first_line(proc.stdout, wanted) or _first_line(proc.stderr, wanted)
    row["output"] = (_content_lines(proc.stdout) or _content_lines(proc.stderr))[:OUTPUT_LINES]
    verdict = entry["exit_codes"].get(str(proc.returncode), "ERROR")
    if verdict not in WORDS:
        verdict = "ERROR"
    row["verdict"] = verdict
    return row


def overall(rows: list[dict], missing_gates: list[str] | None = None) -> str:
    """PASS only when every required step is PASS. An optional step counts once it has run.

    FAIL wins over everything. Otherwise a missing record, a broken tool, a required step
    that did not run, a required gate the case does not contain, or a case where no step
    counted makes the audit INCOMPLETE: it can never be passed on missing evidence.
    """
    counted = [r for r in rows if not (r["optional"] and r["verdict"] == "NOT RUN")]
    verdicts = [r["verdict"] for r in counted]
    if "FAIL" in verdicts:
        return "FAIL"
    if not counted or missing_gates:
        return "INCOMPLETE"
    if any(v in ("MISSING", "ERROR", "NOT RUN") for v in verdicts):
        return "INCOMPLETE"
    return "PASS"


def _check_import(case_dir: Path, imported: object) -> None:
    """An imported case must still hold the trace it was built from, and name the same export."""
    if not isinstance(imported, dict):
        raise ValueError("'imported' must be an object")
    try:
        record = json.loads((case_dir / "import.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("an imported case needs its import.json") from None
    if not isinstance(record, dict):
        raise ValueError("import.json must be an object")
    for key in ("source", "export_sha256", "trace_sha256"):
        if not imported.get(key) or record.get(key) != imported.get(key):
            raise ValueError(f"case.json and import.json disagree on {key}")
    trace = case_dir / "trace.json"
    if not trace.is_file() or _sha256(trace) != record["trace_sha256"]:
        raise ValueError("trace.json is not the trace that was imported")


def run_case(case_dir: Path) -> dict:
    case = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
    steps = case.get("steps") if isinstance(case, dict) else None
    if not isinstance(steps, list) or not all(isinstance(s, dict) for s in steps):
        raise ValueError("case.json must hold a list of steps")
    imported = case.get("imported")
    if imported is not None:
        _check_import(case_dir, imported)
    vocabulary = load_vocabulary()
    rows = [run_step(step, case_dir, vocabulary) for step in steps]
    present = {(r["tool"], r["gate"]) for r in rows if not r["optional"] and r["gate"]}
    missing_gates = [f"{tool} {gate}" for tool, gate in REQUIRED_GATES if (tool, gate) not in present]
    return {
        "case": case.get("name", case_dir.name),
        "story": case.get("story", ""),
        "synthetic": bool(case.get("synthetic", False)),
        "imported": imported,
        "steps": rows,
        "missing_gates": missing_gates,
        "overall": overall(rows, missing_gates),
    }
