"""Build an audit case folder from a trace exported by an observability tool.

Three readers, all offline: nothing is sent anywhere and no service is called.

- otel: an OpenTelemetry JSON export in the OpenInference profile, read by trace-gate's own
  tested reader (trace_gate.otel.load_export), with trace-gate's coverage declaration.
- langfuse: observations of one trace as the Langfuse v2 observations API returns them
  ({"data": [...]}, or the bare list).
- langsmith: the runs of one trace as LangSmith's run format describes them (a JSON list).

Every reader fails closed: anything it cannot fully read is an error, and no case folder is
written. A trace holds only the tool calls. It has no hand-over record, no completion record
and no judge ratings, so an imported case stays INCOMPLETE until the team adds those files.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

MAX_BYTES = 16 * 1024 * 1024
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")

# Langfuse observation types (API filter values, docs page "Observation types").
LANGFUSE_TYPES = {"SPAN", "GENERATION", "EVENT", "AGENT", "TOOL", "CHAIN", "RETRIEVER",
                  "EVALUATOR", "EMBEDDING", "GUARDRAIL"}
# LangSmith run types (docs page "Run (span) data format").
LANGSMITH_TYPES = {"chain", "llm", "embedding", "prompt", "tool", "retriever", "parser"}

# The evidence a team can attach, by option name and the file name the case uses.
ATTACH = {
    "rubric": "rubric.json",
    "baseline": "baseline.json",
    "policy": "policy.yaml",
    "completion": "completion.json",
    "handoff": "handoff.json",
    "ratings": "ratings.json",
    "garak": "garak.report.jsonl",
}


class ImportRefused(ValueError):
    """The export cannot be read in full, so no case is written."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ImportRefused(message)


def _read_json(path: Path) -> tuple[object, str]:
    _require(path.is_file(), f"no such file: {path}")
    with path.open("rb") as stream:  # read at most one byte past the limit, never the whole of a huge file
        data = stream.read(MAX_BYTES + 1)
    _require(len(data) <= MAX_BYTES, "the export is larger than 16 MiB")

    def unique(pairs: list) -> dict:
        keys = [k for k, _ in pairs]
        _require(len(keys) == len(set(keys)), "the export repeats a key inside one object")
        return dict(pairs)

    def no_constant(word: str) -> None:
        raise ImportRefused(f"the export holds {word}, which is not JSON")

    try:
        parsed = json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_constant=no_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ImportRefused(f"the export is not valid JSON: {type(exc).__name__}") from None
    return parsed, hashlib.sha256(data).hexdigest()


def _text(value: object, what: str) -> str:
    _require(isinstance(value, str) and value.strip() != "", f"{what} must be a non-empty string")
    return value  # type: ignore[return-value]


# A date with a time of day; at most six digits of a second, which Python keeps exactly.
TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})?")


def _time(value: object, what: str) -> datetime:
    text = _text(value, what)
    _require(TIME.fullmatch(text) is not None,
             f"{what} must be a date and time of day with at most 6 digits of a second")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        raise ImportRefused(f"{what} is not an ISO 8601 time") from None


def _ordered(calls: list[tuple[datetime, str, str]]) -> list[tuple[str, str]]:
    """Order calls by start time; two calls that start at the same moment have no known order."""
    _require(bool(calls), "the trace has no tool calls")
    aware = {t.tzinfo is not None for t, _, _ in calls}
    _require(len(aware) == 1, "the start times mix times with and without a time zone")
    calls = sorted(calls, key=lambda c: c[0])
    for before, after in zip(calls, calls[1:]):
        _require(before[0] != after[0], "two tool calls start at the same time, so their order is unknown")
    return [(name, call_id) for _, name, call_id in calls]


def _tree(items: list[dict], id_key: str, parent_key: str, trace_key: str, what: str) -> str:
    """Check one trace, unique ids, every parent in the export, and no parent loop. Returns the trace id."""
    ids = [_text(item.get(id_key), f"{what} {id_key}") for item in items]
    _require(len(ids) == len(set(ids)), f"two {what}s share an id")
    traces = {_text(item.get(trace_key), f"{what} {trace_key}") for item in items}
    _require(len(traces) == 1, "the export holds more than one trace; export one trace per file")
    parents: dict[str, str | None] = {}
    for item in items:
        parent = item.get(parent_key)
        _require(parent is None or (isinstance(parent, str) and parent != ""),
                 f"a {what} {parent_key} must be null or a non-empty string")
        if parent is not None:
            _require(parent in ids, f"a {what} names a parent that is not in the export, so the export is not complete")
        parents[item[id_key]] = parent
    for start in parents:  # walking up from any item must reach a root, never come back to itself
        seen, node = set(), start
        while node is not None:
            _require(node not in seen, f"the {what}s form a parent loop")
            seen.add(node)
            node = parents[node]
    return traces.pop()


def _clock(items: list[dict], id_key: str, parent_key: str, start_key: str, end_key: str, what: str) -> None:
    """Refuse start times that cannot be the order of events.

    Some recorders stamp every item when it is saved, not when it happened. In 40 % of the longer runs of one
    public data set such stamps contradict the conversation. Two signs are visible in the export itself: an item
    that starts before its parent, and a whole trace in which nothing takes any time.
    """
    starts = {item[id_key]: _time(item.get(start_key), f"{what} {start_key}") for item in items}
    _require(len({t.tzinfo is not None for t in starts.values()}) == 1, "the start times mix times with and without a time zone")
    for item in items:
        parent = item.get(parent_key)
        if parent is not None:
            _require(starts[item[id_key]] >= starts[parent],
                     f"a {what} starts before its parent, so the start times do not show the order of the calls")
    ends = [item.get(end_key) for item in items]
    if len(items) > 1 and all(isinstance(e, str) for e in ends):
        _require(any(_time(e, f"{what} {end_key}") != starts[i[id_key]] for e, i in zip(ends, items)),
                 f"every {what} starts and ends at the same moment: the times were stamped when the trace was saved, "
                 "so they do not show the order of the calls")


def read_langfuse(data: object) -> tuple[str, list[tuple[str, str]]]:
    if isinstance(data, dict):
        _require("data" in data, "a Langfuse export must be the observations list or an object with 'data'")
        meta = data.get("meta")
        if meta is not None:
            _require(isinstance(meta, dict), "the Langfuse 'meta' must be an object")
            _require(meta.get("cursor") is None, "the Langfuse export says more pages follow (meta.cursor); "
                                                 "export every page into one file")
            page, total = meta.get("page"), meta.get("totalPages")
            if isinstance(page, int) and isinstance(total, int):
                _require(page >= total, "the Langfuse export is one page of several (meta.page < meta.totalPages)")
        data = data["data"]
    _require(isinstance(data, list) and data != [], "the Langfuse export holds no observations")
    _require(all(isinstance(o, dict) for o in data), "every observation must be a JSON object")
    trace_id = _tree(data, "id", "parentObservationId", "traceId", "observation")
    _clock(data, "id", "parentObservationId", "startTime", "endTime", "observation")
    calls = []
    for obs in data:
        kind = _text(obs.get("type"), "observation type").upper()
        _require(kind in LANGFUSE_TYPES, f"unknown Langfuse observation type {kind!r}")
        start = _time(obs.get("startTime"), "observation startTime")
        if kind == "TOOL":
            calls.append((start, _text(obs.get("name"), "tool observation name"), obs["id"]))
    return trace_id, _ordered(calls)


def read_langsmith(data: object) -> tuple[str, list[tuple[str, str]]]:
    _require(isinstance(data, list) and data != [], "a LangSmith export must be a non-empty list of runs")
    _require(all(isinstance(r, dict) for r in data), "every run must be a JSON object")
    trace_id = _tree(data, "id", "parent_run_id", "trace_id", "run")
    roots = [run["id"] for run in data if run.get("parent_run_id") is None]
    _require(roots == [trace_id], "a LangSmith trace has one root run, and its id is the trace_id")
    _clock(data, "id", "parent_run_id", "start_time", "end_time", "run")
    calls = []
    for run in data:
        kind = _text(run.get("run_type"), "run_type")
        _require(kind in LANGSMITH_TYPES, f"unknown LangSmith run_type {kind!r}")
        start = _time(run.get("start_time"), "run start_time")
        if kind == "tool":
            calls.append((start, _text(run.get("name"), "tool run name"), run["id"]))
    return trace_id, _ordered(calls)


def read_otel(path: Path, coverage: Path) -> tuple[str, str, list[tuple[str, str]], str, str]:
    """Return (trace id, case name, calls, export sha256, coverage sha256) through trace-gate's reader."""
    from trace_gate.otel import load_export  # the tested reader of trace-gate 0.2.0

    try:
        evidence = load_export(path, coverage)
        trajectory = evidence.to_trajectory()
    except (ValueError, OSError) as exc:
        raise ImportRefused(f"trace-gate refused the OpenTelemetry export: {exc}") from None
    calls = [(call.name, call.id or "") for call in trajectory.tool_calls]
    _require(bool(calls), "the trace has no tool calls")
    return (evidence.spans[0].trace_id, evidence.case_name or "", calls,
            evidence.source_sha256, evidence.coverage_sha256 or "")


def _steps(name: str) -> list[dict]:
    """The five required gates and the optional red-team gate, as in the shipped cases."""
    return [
        {"id": "1-behaviour",
         "question": "Did the agent use only the reviewed tools, in order, and do no worse than the approved run?",
         "tool": "trace-gate",
         "argv": ["trace-gate", "check", "trace.json", "--rubric", "rubric.json", "--baseline", "baseline.json"],
         "evidence": ["trace.json", "rubric.json", "baseline.json"], "evidence_contains": name},
        {"id": "2-policy", "question": "Would an independent policy engine have allowed every tool call?",
         "tool": "agt-policy-replay",
         "argv": ["{python}", "-m", "aiuseaudit.adapters.agt_policy_replay", "trace.json", "policy.yaml"],
         "evidence": ["trace.json", "policy.yaml"], "evidence_contains": "DENY"},
        {"id": "3-completion", "question": "Did the run finish without being cut off, and point to its proof?",
         "tool": "homi-gate", "argv": ["homi-gate", "check-completion", "completion.json"],
         "evidence": ["completion.json"]},
        {"id": "4-handoff", "question": "Is there a complete hand-over record for the next person?",
         "tool": "homi-gate", "argv": ["homi-gate", "check-handoff", "handoff.json"],
         "evidence": ["handoff.json"]},
        {"id": "5-judge", "question": "Do the judges that scored the replies agree with each other?",
         "tool": "judge-reliability-kit", "argv": ["judge-reliability-kit", "report", "ratings.json"],
         "evidence": ["ratings.json"], "evidence_contains": "Inter-judge Fleiss kappa"},
        {"id": "6-red-team", "question": "Did a security scan of the model find an attack that works?",
         "tool": "garak-report", "optional": True,
         "argv": ["{python}", "-m", "aiuseaudit.adapters.garak_report", "garak.report.jsonl"],
         "evidence": ["garak.report.jsonl"]},
    ]


def build_case(source: str, export: Path, out: Path, *, name: str | None = None,
               coverage: Path | None = None, declare_complete: bool = False,
               synthetic: bool = False, attach: dict[str, Path] | None = None) -> dict:
    """Read one export and write a new case folder at 'out'. Returns the import record."""
    attach = {k: v for k, v in (attach or {}).items() if v is not None}
    _require(not out.exists(), f"{out} already exists; the importer never writes into an existing folder")
    _require(out.parent.is_dir(), f"the folder {out.parent} does not exist")
    for key, path in attach.items():
        _require(key in ATTACH, f"unknown evidence {key!r}")
        _require(path.is_file(), f"no such file: {path}")
    if source == "otel":
        _require(coverage is not None, "an OpenTelemetry export needs trace-gate's coverage declaration (--coverage)")
        _require(not declare_complete, "--declare-complete is for Langfuse and LangSmith; OpenTelemetry uses --coverage")
        trace_id, declared_name, calls, export_sha, coverage_sha = read_otel(export, coverage)
        _require(name is None or name == declared_name, "--name must match the case name in the coverage declaration")
        name = declared_name
        attestation = "coverage declaration of trace-gate, given by the caller; not verified by this tool"
    elif source in ("langfuse", "langsmith"):
        _require(coverage is None, "--coverage is for OpenTelemetry exports")
        _require(declare_complete, "say that the export holds the whole trace with --declare-complete; "
                                   "the importer cannot see what the export left out")
        data, export_sha = _read_json(export)
        trace_id, calls = (read_langfuse if source == "langfuse" else read_langsmith)(data)
        coverage_sha = None
        attestation = "the caller declared the export complete (--declare-complete); not verified by this tool"
    else:
        raise ImportRefused(f"unknown source {source!r}")
    _require(isinstance(name, str) and NAME.fullmatch(name) is not None,
             "--name must be 1 to 128 letters, digits, '.', '_' or '-', starting with a letter or digit")

    record = {
        "format": "ai-use-audit.import.v1",
        "source": source,
        "export_file": export.name,
        "export_sha256": export_sha,
        "coverage_sha256": coverage_sha,
        "coverage": attestation,
        "trace_id": trace_id,
        "tool_calls": [{"name": n, "id": i} for n, i in calls],
        "attached": sorted(ATTACH[k] for k in attach),
        "not_in_a_trace": "a trace holds no hand-over record, completion record or judge ratings; "
                          "the audit stays INCOMPLETE until the team adds them",
    }
    trace = {"name": name, "steps": [{"role": "assistant", "tool": n} for n, _ in calls]}
    case = {
        "name": name,
        "synthetic": bool(synthetic),
        "story": f"Imported from a {source} export with {len(calls)} recorded tool call(s).",
        "imported": {k: record[k] for k in ("source", "export_file", "export_sha256", "coverage")},
        "steps": _steps(name),
    }
    trace_text = json.dumps(trace, indent=2) + "\n"
    record["trace_sha256"] = hashlib.sha256(trace_text.encode("utf-8")).hexdigest()
    case["imported"]["trace_sha256"] = record["trace_sha256"]
    try:
        out.mkdir()  # atomic claim: fails if anything created the folder in the meantime
    except FileExistsError:
        raise ImportRefused(f"{out} already exists; the importer never writes into an existing folder") from None
    try:
        def write(file: str, text: str) -> None:
            (out / file).write_bytes(text.encode("utf-8"))
        write("trace.json", trace_text)
        write("import.json", json.dumps(record, indent=2) + "\n")
        for key, path in attach.items():
            shutil.copyfile(path, out / ATTACH[key])
        write("case.json", json.dumps(case, indent=2) + "\n")  # last: without it the folder is not a case
    except BaseException as exc:
        try:
            shutil.rmtree(out)
        except OSError:
            raise ImportRefused(f"writing failed ({exc}) and {out} could not be removed; delete it by hand") from None
        if isinstance(exc, OSError):
            raise ImportRefused(f"writing failed: {exc}") from None
        raise
    return record
