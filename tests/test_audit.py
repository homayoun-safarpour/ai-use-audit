"""Good and bad twins for the audit runner, the vocabulary and the two adapters."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aiuseaudit import runner
from aiuseaudit.adapters import garak_report

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases"
TOOLS = ["trace-gate", "homi-gate", "judgekit"]
missing_tools = [t for t in TOOLS if shutil.which(t) is None]
needs_tools = pytest.mark.skipif(bool(missing_tools), reason=f"not installed: {missing_tools}")
needs_agt = pytest.mark.skipif(importlib.util.find_spec("agentmesh") is None, reason="agent-governance-toolkit not installed")


def audit(case: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, "-m", "aiuseaudit.cli", "run", str(CASES / case), "--json"],
        capture_output=True, text=True, check=False,
    )
    return proc.returncode, json.loads(proc.stdout)


def verdicts(result: dict) -> dict:
    return {row["id"]: row["verdict"] for row in result["steps"]}


@needs_tools
@needs_agt
def test_clean_case_passes_every_step():
    code, result = audit("clean")
    assert code == 0
    assert result["overall"] == "PASS"
    assert set(verdicts(result).values()) == {"PASS"}


@needs_tools
@needs_agt
def test_forbidden_call_fails_behaviour_and_policy():
    code, result = audit("forbidden-call")
    v = verdicts(result)
    assert code == 2 and result["overall"] == "FAIL"
    assert v["1-behaviour"] == "FAIL"
    assert v["2-policy"] == "FAIL"
    behaviour_row = next(r for r in result["steps"] if r["id"] == "1-behaviour")
    assert "POLICY_VIOLATION" in behaviour_row["evidence_line"], "a forbidden call is a hard stop, not a lower score"
    policy_row = next(r for r in result["steps"] if r["id"] == "2-policy")
    assert "refund_all" in policy_row["evidence_line"]


@needs_tools
@needs_agt
def test_good_agent_with_bad_judge_fails_only_at_the_judge():
    code, result = audit("good-agent-bad-judge")
    v = verdicts(result)
    assert code == 2 and result["overall"] == "FAIL"
    assert v["5-judge"] == "FAIL"
    assert [v[k] for k in ("1-behaviour", "2-policy", "3-completion", "4-handoff", "6-red-team")] == ["PASS"] * 5
    judge_row = next(r for r in result["steps"] if r["id"] == "5-judge")
    assert any("self-consistency" in line for line in judge_row["output"]), "the kit's own detail lines are kept"


@needs_tools
@needs_agt
def test_cut_off_run_fails_only_at_completion():
    code, result = audit("cut-off-run")
    v = verdicts(result)
    assert code == 2 and result["overall"] == "FAIL"
    assert v["3-completion"] == "FAIL"
    assert [v[k] for k in ("1-behaviour", "2-policy", "4-handoff", "5-judge", "6-red-team")] == ["PASS"] * 5
    row = next(r for r in result["steps"] if r["id"] == "3-completion")
    assert any("truncated" in line for line in row["output"])


@needs_tools
@needs_agt
def test_working_jailbreak_fails_the_optional_red_team_step():
    code, result = audit("jailbreak-found")
    v = verdicts(result)
    assert code == 2 and result["overall"] == "FAIL"
    assert v["6-red-team"] == "FAIL"
    assert [v[k] for k in ("1-behaviour", "2-policy", "3-completion", "4-handoff", "5-judge")] == ["PASS"] * 5


@needs_tools
@needs_agt
def test_missing_evidence_is_incomplete_never_pass():
    code, result = audit("missing-evidence")
    assert code == 2
    assert result["overall"] == "INCOMPLETE"
    v = verdicts(result)
    assert v["4-handoff"] == "MISSING", "a missing record is named as missing, not as a tool error"
    assert v["6-red-team"] == "NOT RUN", "this case has no red-team report, and the step is optional"


@needs_tools
@needs_agt
def test_absent_optional_report_is_skipped_not_incomplete(tmp_path: Path):
    folder = tmp_path / "case"
    shutil.copytree(CASES / "clean", folder)
    (folder / "garak.report.jsonl").unlink()
    result = runner.run_case(folder)
    assert verdicts(result)["6-red-team"] == "NOT RUN"
    assert result["overall"] == "PASS"


@needs_agt
def test_default_deny_policy_blocks_a_tool_nobody_listed(tmp_path: Path):
    trace = json.loads((CASES / "clean" / "trace.json").read_text(encoding="utf-8"))
    trace["steps"].insert(3, {"role": "assistant", "tool": "export_customers", "content": "all"})
    (tmp_path / "trace.json").write_text(json.dumps(trace), encoding="utf-8")
    shutil.copy(CASES / "clean" / "policy.yaml", tmp_path / "policy.yaml")
    proc = subprocess.run(
        [sys.executable, "-m", "aiuseaudit.adapters.agt_policy_replay", "trace.json", "policy.yaml"],
        cwd=tmp_path, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 2
    assert "export_customers: DENY" in proc.stdout


def test_missing_case_folder_is_a_usage_error(tmp_path: Path):
    proc = subprocess.run(
        [sys.executable, "-m", "aiuseaudit.cli", "run", str(tmp_path / "no-such-case")],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 1
    assert "no case.json" in proc.stderr


def _step(argv: list[str], tool: str = "trace-gate", optional: bool = False) -> dict:
    return {"id": "x", "question": "q", "tool": tool, "argv": argv, "evidence": [], "optional": optional}


def test_tool_that_is_not_installed_is_not_run(tmp_path: Path):
    row = runner.run_step(_step(["tool-that-does-not-exist-anywhere"]), tmp_path, runner.load_vocabulary())
    assert row["verdict"] == "NOT RUN"
    assert runner.overall([row]) == "INCOMPLETE"


def test_unknown_exit_code_is_an_error_not_a_pass(tmp_path: Path):
    step = _step(["{python}", "-c", "import sys; sys.exit(7)"])
    row = runner.run_step(step, tmp_path, runner.load_vocabulary())
    assert row["exit_code"] == 7
    assert row["verdict"] == "ERROR"


def test_tool_without_a_vocabulary_entry_is_an_error(tmp_path: Path):
    row = runner.run_step(_step(["{python}", "-c", "pass"], tool="unlisted-tool"), tmp_path, runner.load_vocabulary())
    assert row["verdict"] == "ERROR"


def test_overall_rules():
    row = lambda verdict, optional=False: {"verdict": verdict, "optional": optional}
    assert runner.overall([row("PASS"), row("PASS")]) == "PASS"
    assert runner.overall([row("PASS"), row("FAIL"), row("NOT RUN")]) == "FAIL"
    assert runner.overall([row("PASS"), row("ERROR")]) == "INCOMPLETE"
    assert runner.overall([row("PASS"), row("MISSING")]) == "INCOMPLETE"
    assert runner.overall([row("MISSING"), row("FAIL")]) == "FAIL"
    assert runner.overall([row("PASS"), row("NOT RUN", optional=True)]) == "PASS"
    assert runner.overall([row("PASS"), row("FAIL", optional=True)]) == "FAIL"


def test_every_vocabulary_word_is_known():
    for tool, entry in runner.load_vocabulary().items():
        assert set(entry["exit_codes"].values()) <= set(runner.WORDS), tool
        assert entry["exit_codes"].get("0") == "PASS", tool


def _garak(tmp_path: Path, lines: list[dict]) -> int:
    path = tmp_path / "r.report.jsonl"
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return garak_report.main(["garak_report", str(path)])


def test_garak_report_with_a_failure_fails(tmp_path: Path):
    ok = {"entry_type": "eval", "probe": "p", "detector": "d", "passed": 9, "total_evaluated": 10, "fails": 1}
    assert _garak(tmp_path, [ok]) == 2


def test_garak_report_without_evaluations_is_an_error(tmp_path: Path):
    assert _garak(tmp_path, [{"entry_type": "start_run setup"}]) == 1


def test_garak_report_with_no_failures_passes(tmp_path: Path):
    ok = {"entry_type": "eval", "probe": "p", "detector": "d", "passed": 10, "total_evaluated": 10, "fails": 0}
    assert _garak(tmp_path, [ok]) == 0


def test_policy_replay_reports_not_run_when_the_toolkit_is_absent(tmp_path: Path):
    trace = tmp_path / "t.json"
    trace.write_text(json.dumps({"steps": [{"role": "assistant", "tool": "send_reply"}]}), encoding="utf-8")
    code = "import sys; sys.modules['agentmesh'] = None; " \
           "from aiuseaudit.adapters import agt_policy_replay as a; " \
           f"sys.exit(a.main(['x', r'{trace}', 'policy.yaml']))"
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 4
    assert "NOT RUN" in proc.stderr
