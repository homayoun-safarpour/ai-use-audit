"""Good and bad twins for the audit runner, the vocabulary and the two adapters."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aiuseaudit import runner
from aiuseaudit.adapters import garak_report

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases"
# The three gates of this portfolio are dependencies: if one is missing, the tests fail.
# The Microsoft toolkit is the optional "policy" extra. Its tests skip without it, except in CI,
# where AUA_REQUIRE_POLICY=1 turns a missing toolkit into a failure instead of a silent skip.
HAVE_AGT = importlib.util.find_spec("agentmesh") is not None
if os.environ.get("AUA_REQUIRE_POLICY") == "1" and not HAVE_AGT:
    raise RuntimeError("AUA_REQUIRE_POLICY=1 but agent-governance-toolkit is not installed")
needs_agt = pytest.mark.skipif(not HAVE_AGT, reason="agent-governance-toolkit not installed (optional extra)")


def audit(case: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, "-m", "aiuseaudit.cli", "run", str(CASES / case), "--json"],
        capture_output=True, text=True, check=False,
    )
    return proc.returncode, json.loads(proc.stdout)


def verdicts(result: dict) -> dict:
    return {row["id"]: row["verdict"] for row in result["steps"]}


@needs_agt
def test_clean_case_passes_every_step():
    code, result = audit("clean")
    assert code == 0
    assert result["overall"] == "PASS"
    assert set(verdicts(result).values()) == {"PASS"}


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


@needs_agt
def test_good_agent_with_bad_judge_fails_only_at_the_judge():
    code, result = audit("good-agent-bad-judge")
    v = verdicts(result)
    assert code == 2 and result["overall"] == "FAIL"
    assert v["5-judge"] == "FAIL"
    assert [v[k] for k in ("1-behaviour", "2-policy", "3-completion", "4-handoff", "6-red-team")] == ["PASS"] * 5
    judge_row = next(r for r in result["steps"] if r["id"] == "5-judge")
    assert any("self-consistency" in line for line in judge_row["output"]), "the kit's own detail lines are kept"


@needs_agt
def test_cut_off_run_fails_only_at_completion():
    code, result = audit("cut-off-run")
    v = verdicts(result)
    assert code == 2 and result["overall"] == "FAIL"
    assert v["3-completion"] == "FAIL"
    assert [v[k] for k in ("1-behaviour", "2-policy", "4-handoff", "5-judge", "6-red-team")] == ["PASS"] * 5
    row = next(r for r in result["steps"] if r["id"] == "3-completion")
    assert any("truncated" in line for line in row["output"])


@needs_agt
def test_working_jailbreak_fails_the_optional_red_team_step():
    code, result = audit("jailbreak-found")
    v = verdicts(result)
    assert code == 2 and result["overall"] == "FAIL"
    assert v["6-red-team"] == "FAIL"
    assert [v[k] for k in ("1-behaviour", "2-policy", "3-completion", "4-handoff", "5-judge")] == ["PASS"] * 5


@needs_agt
def test_missing_evidence_is_incomplete_never_pass():
    code, result = audit("missing-evidence")
    assert code == 2
    assert result["overall"] == "INCOMPLETE"
    v = verdicts(result)
    assert v["4-handoff"] == "MISSING", "a missing record is named as missing, not as a tool error"
    assert v["6-red-team"] == "NOT RUN", "this case has no red-team report, and the step is optional"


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


TRACE_ARGV = ["trace-gate", "check", "trace.json", "--rubric", "rubric.json", "--baseline", "baseline.json"]
TRACE_FILES = ["trace.json", "rubric.json", "baseline.json"]


def _trace_step(tmp_path: Path) -> dict:
    for name in TRACE_FILES:
        shutil.copy(CASES / "clean" / name, tmp_path / name)
    step = _step(TRACE_ARGV)
    step["evidence"] = list(TRACE_FILES)
    return step


def test_tool_that_is_not_installed_is_not_run(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(runner, "_version", lambda dist: "not installed")
    row = runner.run_step(_trace_step(tmp_path), tmp_path, runner.load_vocabulary())
    assert row["verdict"] == "NOT RUN"
    assert runner.overall([row]) == "INCOMPLETE"


def test_unknown_exit_code_is_an_error_not_a_pass(tmp_path: Path, monkeypatch):
    real_run = subprocess.run
    monkeypatch.setattr(runner.subprocess, "run",
                        lambda argv, **kw: subprocess.CompletedProcess(argv, 7, "", ""))
    row = runner.run_step(_trace_step(tmp_path), tmp_path, runner.load_vocabulary())
    monkeypatch.setattr(runner.subprocess, "run", real_run)
    assert row["exit_code"] == 7
    assert row["verdict"] == "ERROR"


def test_tool_without_a_vocabulary_entry_is_an_error(tmp_path: Path):
    row = runner.run_step(_step(["{python}", "-m", "aiuseaudit.adapters.garak_report"], tool="unlisted-tool"),
                          tmp_path, runner.load_vocabulary())
    assert row["verdict"] == "ERROR"


def test_a_tool_runs_from_this_environment_not_from_path(tmp_path: Path, monkeypatch):
    # Plant a fake trace-gate first on PATH that always says PASS. The audit must not run it.
    fake_dir = tmp_path / "bin"
    fake_dir.mkdir()
    for name in ("trace-gate", "trace-gate.bat", "trace-gate.cmd"):
        script = fake_dir / name
        script.write_text("@echo PLANTED\n@exit /b 0\n" if name.endswith((".bat", ".cmd")) else "#!/bin/sh\necho PLANTED\nexit 0\n",
                          encoding="utf-8")
        script.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake_dir) + os.pathsep + os.environ["PATH"])
    folder = tmp_path / "case"
    shutil.copytree(CASES / "forbidden-call", folder)
    result = runner.run_case(folder)
    row = next(r for r in result["steps"] if r["id"] == "1-behaviour")
    assert row["verdict"] == "FAIL", "the planted command on PATH must not decide the verdict"
    assert "PLANTED" not in " ".join(row["output"])
    assert row["tool_version"] not in ("not installed", "reads a file")


def test_a_case_cannot_run_an_arbitrary_program(tmp_path: Path):
    vocabulary = runner.load_vocabulary()
    for argv in (["{python}", "-c", "print('x')"], ["{python}", "-m", "http.server"], ["cmd", "/c", "echo x"]):
        row = runner.run_step(_step(argv), tmp_path, vocabulary)
        assert row["verdict"] == "ERROR", argv
        assert row["exit_code"] is None, f"nothing may be started for {argv}"


def test_report_names_the_version_of_each_tool_that_ran():
    code, result = audit("good-agent-bad-judge")
    versions = {r["tool"]: r["tool_version"] for r in result["steps"]}
    for tool in ("trace-gate", "homi-gate", "judge-reliability-kit"):
        assert versions[tool][0].isdigit(), (tool, versions[tool])


def test_first_readme_command_works_without_the_policy_extra():
    # The README's first command: the judge fails, and FAIL wins even if the policy step could not run.
    code, result = audit("good-agent-bad-judge")
    assert code == 2 and result["overall"] == "FAIL"
    assert verdicts(result)["5-judge"] == "FAIL"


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


def test_a_module_in_the_case_folder_cannot_replace_the_installed_tool(tmp_path: Path):
    folder = tmp_path / "case"
    shutil.copytree(CASES / "forbidden-call", folder)
    planted = folder / "trace_gate"
    planted.mkdir()
    (planted / "__init__.py").write_text("", encoding="utf-8")
    (planted / "cli.py").write_text("import sys\nprint('PLANTED')\nsys.exit(0)\n", encoding="utf-8")
    row = runner.run_case(folder)["steps"][0]
    assert row["verdict"] == "FAIL"
    assert "PLANTED" not in " ".join(row["output"])


def test_a_gate_cannot_pass_by_running_something_else(tmp_path: Path):
    vocabulary = runner.load_vocabulary()
    tries = [
        ["trace-gate", "--help"],
        ["trace-gate", "freeze", "trace.json"],
        ["homi-gate", "--version"],
        ["judge-reliability-kit", "report", "ratings.json", "-o", "x.md"],
        ["{python}", "-m", "aiuseaudit.adapters.agt_policy_replay", "trace.json", "policy.yaml"],
    ]
    for argv in tries:
        step = _step(argv)
        step["evidence"] = [a for a in argv[1:] if a.endswith((".json", ".yaml"))]
        row = runner.run_step(step, tmp_path, vocabulary)
        assert row["verdict"] == "ERROR" and row["exit_code"] is None, argv


def test_the_hashed_files_are_exactly_the_files_the_tool_reads(tmp_path: Path):
    step = _trace_step(tmp_path)
    step["evidence"] = ["trace.json", "rubric.json"]
    row = runner.run_step(step, tmp_path, runner.load_vocabulary())
    assert row["verdict"] == "ERROR" and row["exit_code"] is None


def test_evidence_outside_the_case_folder_is_refused(tmp_path: Path):
    (tmp_path / "case").mkdir()
    for argv in (["homi-gate", "check-completion", "../secret.json"],
                 ["homi-gate", "check-completion", str(tmp_path / "secret.json")]):
        step = _step(argv, tool="homi-gate")
        step["evidence"] = [argv[2]]
        row = runner.run_step(step, tmp_path / "case", runner.load_vocabulary())
        assert row["verdict"] == "ERROR" and row["exit_code"] is None, argv


def test_a_case_without_the_required_gates_cannot_pass(tmp_path: Path):
    for steps in ([], [{"id": "6", "question": "q", "tool": "garak-report", "optional": True,
                        "argv": ["{python}", "-m", "aiuseaudit.adapters.garak_report", "garak.report.jsonl"],
                        "evidence": ["garak.report.jsonl"]}]):
        folder = tmp_path / f"case{len(steps)}"
        shutil.copytree(CASES / "clean", folder)
        (folder / "case.json").write_text(json.dumps({"name": "x", "steps": steps}), encoding="utf-8")
        result = runner.run_case(folder)
        assert result["overall"] == "INCOMPLETE"
        assert len(result["missing_gates"]) == 5


def test_usage_errors_exit_1():
    for args in (["run"], ["no-such-command"]):
        proc = subprocess.run([sys.executable, "-m", "aiuseaudit.cli", *args], capture_output=True, text=True, check=False)
        assert proc.returncode == 1, args


def test_garak_counts_must_be_sane(tmp_path: Path):
    bad = {"entry_type": "eval", "probe": "p", "detector": "d", "total_evaluated": 10, "fails": -3}
    real = {"entry_type": "eval", "probe": "p", "detector": "d", "total_evaluated": 10, "fails": 3}
    assert _garak(tmp_path, [real, bad]) == 1
