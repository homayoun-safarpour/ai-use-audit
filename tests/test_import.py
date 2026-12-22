"""Tests of 'ai-use-audit import': exported traces become case folders, and the importer fails closed."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples" / "import"
SUPPORT = ROOT / "cases" / "clean"          # rubric, baseline, policy and records of the support-4412 run
FORBIDDEN = ROOT / "cases" / "forbidden-call"
HAVE_AGT = importlib.util.find_spec("agentmesh") is not None
needs_agt = pytest.mark.skipif(not HAVE_AGT, reason="agent-governance-toolkit not installed (optional extra)")


def cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "aiuseaudit.cli", *map(str, args)],
                          capture_output=True, text=True, check=False)


def run_json(case: Path) -> dict:
    proc = cli("run", case, "--json")
    assert proc.returncode in (0, 2), proc.stderr
    return json.loads(proc.stdout)


def verdicts(result: dict) -> dict:
    return {row["id"]: row["verdict"] for row in result["steps"]}


def import_support(tmp_path: Path, source: str, export: str, *, records: bool = False, name: str = "out") -> Path:
    out = tmp_path / name
    extra = []
    if records:
        extra = ["--completion", SUPPORT / "completion.json", "--handoff", SUPPORT / "handoff.json",
                 "--ratings", SUPPORT / "ratings.json"]
    proc = cli("import", "--from", source, EX / source / export, "--out", out, "--name", "support-4412",
               "--declare-complete", "--synthetic", "--rubric", SUPPORT / "rubric.json",
               "--baseline", SUPPORT / "baseline.json", "--policy", SUPPORT / "policy.yaml", *extra)
    assert proc.returncode == 0, proc.stderr
    return out


def import_otel(tmp_path: Path, which: str) -> Path:
    out = tmp_path / f"otel-{which}"
    proc = cli("import", "--from", "otel", EX / "otel" / f"{which}.json", "--coverage",
               EX / "otel" / f"{which}-coverage.json", "--out", out, "--synthetic",
               "--rubric", EX / "otel" / "rubric.json", "--baseline", EX / "otel" / "baseline.json",
               "--policy", EX / "otel" / "policy.yaml")
    assert proc.returncode == 0, proc.stderr
    return out


# --- what the importer reads ---------------------------------------------------------------

@pytest.mark.parametrize("source", ["langfuse", "langsmith"])
def test_tool_calls_come_out_in_start_time_order(tmp_path: Path, source: str):
    out = import_support(tmp_path, source, "forbidden.json")
    trace = json.loads((out / "trace.json").read_text(encoding="utf-8"))
    assert [s["tool"] for s in trace["steps"]] == ["lookup_order", "refund_all", "send_reply"]
    record = json.loads((out / "import.json").read_text(encoding="utf-8"))
    assert record["source"] == source
    assert record["export_sha256"] == hashlib.sha256((EX / source / "forbidden.json").read_bytes()).hexdigest()
    assert "not verified" in record["coverage"]


def test_otel_import_uses_trace_gates_reader_and_its_case_name(tmp_path: Path):
    out = import_otel(tmp_path, "support")
    trace = json.loads((out / "trace.json").read_text(encoding="utf-8"))
    assert trace == {"name": "synthetic-otel-support", "steps": [{"role": "assistant", "tool": "search"}]}
    record = json.loads((out / "import.json").read_text(encoding="utf-8"))
    declared = json.loads((EX / "otel" / "support-coverage.json").read_text(encoding="utf-8"))
    assert record["export_sha256"] == declared["source_sha256"]


# --- an imported trace alone never passes --------------------------------------------------

@needs_agt
@pytest.mark.parametrize("source", ["langfuse", "langsmith"])
def test_forbidden_call_in_an_export_fails_behaviour_and_policy(tmp_path: Path, source: str):
    result = run_json(import_support(tmp_path, source, "forbidden.json"))
    assert result["overall"] == "FAIL"
    v = verdicts(result)
    assert v["1-behaviour"] == "FAIL" and v["2-policy"] == "FAIL"


@needs_agt
def test_forbidden_call_in_an_otel_export_fails_behaviour_and_policy(tmp_path: Path):
    rows = {r["id"]: r for r in run_json(import_otel(tmp_path, "forbidden"))["steps"]}
    assert rows["1-behaviour"]["verdict"] == "FAIL" and "POLICY_VIOLATION" in rows["1-behaviour"]["evidence_line"]
    assert rows["2-policy"]["verdict"] == "FAIL" and "delete_database: DENY" in rows["2-policy"]["evidence_line"]


@needs_agt
@pytest.mark.parametrize("source", ["langfuse", "langsmith", "otel"])
def test_a_clean_imported_trace_alone_is_incomplete_never_pass(tmp_path: Path, source: str):
    case = import_otel(tmp_path, "support") if source == "otel" else import_support(tmp_path, source, "clean.json")
    result = run_json(case)
    v = verdicts(result)
    assert v["1-behaviour"] == "PASS" and v["2-policy"] == "PASS"
    assert v["3-completion"] == v["4-handoff"] == v["5-judge"] == "MISSING"
    assert result["overall"] == "INCOMPLETE"


@needs_agt
@pytest.mark.parametrize("source", ["langfuse", "langsmith"])
def test_a_clean_trace_with_the_teams_records_can_pass(tmp_path: Path, source: str):
    result = run_json(import_support(tmp_path, source, "clean.json", records=True))
    assert result["overall"] == "PASS", verdicts(result)


def test_the_report_names_the_export_and_its_hash(tmp_path: Path):
    out = import_support(tmp_path, "langfuse", "clean.json")
    text = cli("run", out).stdout
    digest = hashlib.sha256((EX / "langfuse" / "clean.json").read_bytes()).hexdigest()
    assert f"Imported from a `langfuse` export: `clean.json` (sha256 {digest})" in text
    assert "not verified by this tool" in text


# --- the importer fails closed: an error, and no folder ----------------------------------

def refused(tmp_path: Path, *args: str, export: object = None, source: str = "langfuse") -> str:
    path = tmp_path / "export.json"
    if export is not None:
        path.write_text(export if isinstance(export, str) else json.dumps(export), encoding="utf-8")
    out = tmp_path / "case"
    proc = cli("import", "--from", source, path if export is not None else args[0], "--out", out,
               *(args if export is not None else args[1:]))
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert not out.exists()
    assert "no case written" in proc.stderr
    return proc.stderr


def langfuse() -> dict:
    return json.loads((EX / "langfuse" / "clean.json").read_text(encoding="utf-8"))


def langsmith() -> list:
    return json.loads((EX / "langsmith" / "clean.json").read_text(encoding="utf-8"))


def test_refuses_without_the_complete_declaration(tmp_path: Path):
    err = refused(tmp_path, EX / "langfuse" / "clean.json", "--name", "x")
    assert "--declare-complete" in err


def test_refuses_to_write_into_an_existing_folder(tmp_path: Path):
    (tmp_path / "case").mkdir()
    proc = cli("import", "--from", "langfuse", EX / "langfuse" / "clean.json", "--out", tmp_path / "case",
               "--name", "x", "--declare-complete")
    assert proc.returncode == 1 and "already exists" in proc.stderr
    assert list((tmp_path / "case").iterdir()) == []


def test_refuses_a_repeated_key(tmp_path: Path):
    text = json.dumps(langfuse()).replace('"type": "TOOL"', '"type": "TOOL", "type": "SPAN"', 1)
    assert "repeats a key" in refused(tmp_path, "--name", "x", "--declare-complete", export=text)


def test_refuses_nan(tmp_path: Path):
    text = json.dumps(langfuse()).replace('"level": "DEFAULT"', '"level": NaN', 1)
    assert "not JSON" in refused(tmp_path, "--name", "x", "--declare-complete", export=text)


def test_refuses_an_unknown_observation_type(tmp_path: Path):
    data = langfuse()
    data["data"][2]["type"] = "TOOL_CALL"
    assert "unknown Langfuse observation type" in refused(tmp_path, "--name", "x", "--declare-complete", export=data)


def test_refuses_an_unknown_run_type(tmp_path: Path):
    data = langsmith()
    data[2]["run_type"] = "function"
    assert "unknown LangSmith run_type" in refused(tmp_path, "--name", "x", "--declare-complete",
                                                   export=data, source="langsmith")


@pytest.mark.parametrize("source", ["langfuse", "langsmith"])
def test_refuses_two_calls_with_the_same_start_time(tmp_path: Path, source: str):
    if source == "langfuse":
        data = langfuse()
        data["data"][3]["startTime"] = data["data"][2]["startTime"]
    else:
        data = langsmith()
        data[3]["start_time"] = data[2]["start_time"]
    assert "order is unknown" in refused(tmp_path, "--name", "x", "--declare-complete", export=data, source=source)


@pytest.mark.parametrize("source", ["langfuse", "langsmith"])
def test_refuses_a_parent_that_is_not_in_the_export(tmp_path: Path, source: str):
    if source == "langfuse":
        data = langfuse()
        del data["data"][0]          # the root observation is cut off
    else:
        data = langsmith()
        del data[0]
    assert "not complete" in refused(tmp_path, "--name", "x", "--declare-complete", export=data, source=source)


def test_refuses_two_traces_in_one_file(tmp_path: Path):
    data = langsmith()
    other = copy.deepcopy(data)
    for run in other:
        run["id"] = run["id"][:-1] + "9"
        run["trace_id"] = other[0]["id"]
        if run["parent_run_id"]:
            run["parent_run_id"] = other[0]["id"]
    assert "more than one trace" in refused(tmp_path, "--name", "x", "--declare-complete",
                                            export=data + other, source="langsmith")


def test_refuses_a_trace_without_tool_calls(tmp_path: Path):
    data = langfuse()
    data["data"] = [o for o in data["data"] if o["type"] != "TOOL"]
    assert "no tool calls" in refused(tmp_path, "--name", "x", "--declare-complete", export=data)


def test_refuses_a_missing_start_time(tmp_path: Path):
    data = langsmith()
    data[2]["start_time"] = None
    assert "start_time" in refused(tmp_path, "--name", "x", "--declare-complete", export=data, source="langsmith")


def test_refuses_a_bad_case_name(tmp_path: Path):
    assert "--name" in refused(tmp_path, EX / "langfuse" / "clean.json", "--name", "../x", "--declare-complete")


def test_otel_refuses_without_a_coverage_declaration(tmp_path: Path):
    assert "--coverage" in refused(tmp_path, EX / "otel" / "support.json", source="otel")


def test_otel_refuses_a_declaration_for_other_bytes(tmp_path: Path):
    err = refused(tmp_path, EX / "otel" / "support.json", "--coverage", EX / "otel" / "forbidden-coverage.json",
                  source="otel")
    assert "trace-gate refused" in err


def test_otel_refuses_a_name_that_differs_from_the_declaration(tmp_path: Path):
    err = refused(tmp_path, EX / "otel" / "support.json", "--coverage", EX / "otel" / "support-coverage.json",
                  "--name", "other", source="otel")
    assert "must match" in err


def test_refuses_an_attached_file_that_does_not_exist(tmp_path: Path):
    err = refused(tmp_path, EX / "langfuse" / "clean.json", "--name", "x", "--declare-complete",
                  "--policy", tmp_path / "nope.yaml")
    assert "no such file" in err


# --- added after the second reading (Codex, 16 Dec 2026) -------------------------------------

def _runs(order: list[tuple[str, str]]) -> list:
    """A LangSmith trace whose tool runs start at the given times, listed in the given file order."""
    root = langsmith()[0]
    runs = [root]
    for k, (name, second) in enumerate(order):
        runs.append({**langsmith()[2], "id": f"4444444{k}-4444-4444-8444-444444444444", "name": name,
                     "start_time": f"2026-12-01T10:00:{second}.000000"})
    return runs


def _observations(order: list[tuple[str, str]]) -> dict:
    data = langfuse()
    tool = data["data"][2]
    data["data"] = data["data"][:2] + [{**tool, "id": f"obs-x{k}", "name": name,
                                        "startTime": f"2026-12-01T10:00:{second}.000Z"}
                                       for k, (name, second) in enumerate(order)]
    return data


@pytest.mark.parametrize("source", ["langfuse", "langsmith"])
def test_order_is_start_time_not_name_and_not_file_order(tmp_path: Path, source: str):
    # file order: send_reply, lookup_order, refund_all; alphabetical: lookup, refund, send; time: refund, lookup, send
    order = [("send_reply", "09"), ("lookup_order", "05"), ("refund_all", "03")]
    data = _observations(order) if source == "langfuse" else _runs(order)
    path = tmp_path / "export.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    out = tmp_path / "case"
    proc = cli("import", "--from", source, path, "--out", out, "--name", "x", "--declare-complete")
    assert proc.returncode == 0, proc.stderr
    trace = json.loads((out / "trace.json").read_text(encoding="utf-8"))
    assert [s["tool"] for s in trace["steps"]] == ["refund_all", "lookup_order", "send_reply"]
    record = json.loads((out / "import.json").read_text(encoding="utf-8"))
    ids = [c["id"] for c in record["tool_calls"]]
    expected = ["obs-x2", "obs-x1", "obs-x0"] if source == "langfuse" else [
        "44444442-4444-4444-8444-444444444444", "44444441-4444-4444-8444-444444444444",
        "44444440-4444-4444-8444-444444444444"]
    assert ids == expected


def test_refuses_a_langfuse_page_when_more_pages_follow(tmp_path: Path):
    data = langfuse()
    data["meta"] = {"cursor": "page-2"}
    assert "more pages follow" in refused(tmp_path, "--name", "x", "--declare-complete", export=data)


def test_refuses_page_one_of_two(tmp_path: Path):
    data = langfuse()
    data["meta"] = {"page": 1, "limit": 50, "totalItems": 80, "totalPages": 2}
    assert "one page of several" in refused(tmp_path, "--name", "x", "--declare-complete", export=data)


@pytest.mark.parametrize("change", ["self", "mutual", "list"])
def test_refuses_parent_loops_and_bad_parents(tmp_path: Path, change: str):
    data = langsmith()
    if change == "self":
        data[2]["parent_run_id"] = data[2]["id"]
    elif change == "mutual":
        data[2]["parent_run_id"], data[3]["parent_run_id"] = data[3]["id"], data[2]["id"]
    else:
        data[2]["parent_run_id"] = []
    err = refused(tmp_path, "--name", "x", "--declare-complete", export=data, source="langsmith")
    assert "Traceback" not in err
    assert ("loop" in err) if change != "list" else ("null or a non-empty string" in err)


def test_refuses_a_langsmith_root_that_is_not_the_trace(tmp_path: Path):
    data = langsmith()
    for run in data:
        run["trace_id"] = data[1]["id"]
    assert "one root run" in refused(tmp_path, "--name", "x", "--declare-complete", export=data, source="langsmith")


def test_refuses_a_file_over_16_mib_without_reading_it_all(tmp_path: Path):
    text = json.dumps(langfuse()) + " " * (16 * 1024 * 1024)
    assert "larger than 16 MiB" in refused(tmp_path, "--name", "x", "--declare-complete", export=text)


@pytest.mark.parametrize("stamp", ["2026-12-01", "2026-12-01T10:00:02.1234567Z"])
def test_refuses_a_start_time_that_invents_or_drops_precision(tmp_path: Path, stamp: str):
    data = langfuse()
    data["data"][2]["startTime"] = stamp
    assert "time of day" in refused(tmp_path, "--name", "x", "--declare-complete", export=data)


def test_a_bare_import_runs_as_incomplete_with_every_required_gate_missing(tmp_path: Path):
    for source in ("langfuse", "langsmith"):
        out = tmp_path / source
        proc = cli("import", "--from", source, EX / source / "clean.json", "--out", out,
                   "--name", "support-4412", "--declare-complete")
        assert proc.returncode == 0, proc.stderr
        run = cli("run", out, "--json")
        assert run.returncode == 2
        result = json.loads(run.stdout)
        assert result["overall"] == "INCOMPLETE"
        v = verdicts(result)
        assert [v[g] for g in ("1-behaviour", "2-policy", "3-completion", "4-handoff", "5-judge")] == ["MISSING"] * 5


def test_a_changed_trace_stops_the_run(tmp_path: Path):
    out = import_support(tmp_path, "langsmith", "forbidden.json")
    trace = json.loads((out / "trace.json").read_text(encoding="utf-8"))
    trace["steps"] = [s for s in trace["steps"] if s["tool"] != "refund_all"]
    (out / "trace.json").write_text(json.dumps(trace, indent=2) + "\n", encoding="utf-8")
    proc = cli("run", out)
    assert proc.returncode == 1 and "not the trace that was imported" in proc.stderr


def test_a_case_json_from_another_import_stops_the_run(tmp_path: Path):
    a = import_support(tmp_path, "langfuse", "forbidden.json", name="a")
    b = import_support(tmp_path, "langfuse", "clean.json", name="b")
    (b / "case.json").write_bytes((a / "case.json").read_bytes())
    proc = cli("run", b)
    assert proc.returncode == 1 and "disagree" in proc.stderr


def test_a_folder_created_during_the_import_is_not_overwritten(tmp_path: Path, monkeypatch):
    from aiuseaudit import importers
    out = tmp_path / "case"
    out.mkdir()
    (out / "theirs.txt").write_text("keep", encoding="utf-8")
    real_exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda self: False if self == out else real_exists(self))
    with pytest.raises(importers.ImportRefused, match="already exists"):
        importers.build_case("langfuse", EX / "langfuse" / "clean.json", out, name="x", declare_complete=True)
    assert [p.name for p in out.iterdir()] == ["theirs.txt"]


def test_a_failed_copy_leaves_no_folder(tmp_path: Path, monkeypatch):
    from aiuseaudit import importers
    def broken(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(importers.shutil, "copyfile", broken)
    out = tmp_path / "case"
    with pytest.raises(importers.ImportRefused, match="writing failed"):
        importers.build_case("langfuse", EX / "langfuse" / "clean.json", out, name="x", declare_complete=True,
                             attach={"policy": SUPPORT / "policy.yaml"})
    assert not out.exists()


def test_a_folder_that_cannot_be_removed_is_named(tmp_path: Path, monkeypatch):
    from aiuseaudit import importers
    def broken(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(importers.shutil, "copyfile", broken)
    monkeypatch.setattr(importers.shutil, "rmtree", broken)
    out = tmp_path / "case"
    with pytest.raises(importers.ImportRefused, match="could not be removed"):
        importers.build_case("langfuse", EX / "langfuse" / "clean.json", out, name="x", declare_complete=True,
                             attach={"policy": SUPPORT / "policy.yaml"})
    assert not (out / "case.json").exists(), "a half-written folder must never be a case"


def test_an_odd_export_file_name_is_shown_as_plain_text(tmp_path: Path):
    path = tmp_path / "[draft](notes).json"
    path.write_bytes((EX / "langfuse" / "clean.json").read_bytes())
    out = tmp_path / "case"
    assert cli("import", "--from", "langfuse", path, "--out", out, "--name", "x", "--declare-complete").returncode == 0
    assert "export: `[draft](notes).json`" in cli("run", out).stdout


# --- start times that cannot be the order of events (found on public recordings, 22 Dec 2026) ----

@pytest.mark.parametrize("source", ["langfuse", "langsmith"])
def test_refuses_a_call_that_starts_before_its_parent(tmp_path: Path, source: str):
    if source == "langfuse":
        data = langfuse()
        data["data"][3]["startTime"] = "2026-12-01T09:59:59.000Z"
    else:
        data = langsmith()
        data[3]["start_time"] = "2026-12-01T09:59:59.000000"
    err = refused(tmp_path, "--name", "x", "--declare-complete", export=data, source=source)
    assert "before its parent" in err


@pytest.mark.parametrize("source", ["langfuse", "langsmith"])
def test_refuses_a_trace_that_was_stamped_when_it_was_saved(tmp_path: Path, source: str):
    if source == "langfuse":
        data = langfuse()
        for item in data["data"]:
            item["endTime"] = item["startTime"]
    else:
        data = langsmith()
        for run in data:
            run["end_time"] = run["start_time"]
    err = refused(tmp_path, "--name", "x", "--declare-complete", export=data, source=source)
    assert "stamped when the trace was saved" in err


def test_one_instant_item_among_real_ones_is_fine(tmp_path: Path):
    data = langfuse()
    data["data"][2]["endTime"] = data["data"][2]["startTime"]
    path = tmp_path / "export.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    proc = cli("import", "--from", "langfuse", path, "--out", tmp_path / "case", "--name", "x", "--declare-complete")
    assert proc.returncode == 0, proc.stderr
