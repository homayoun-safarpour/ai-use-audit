# Importing a trace from Langfuse, LangSmith or OpenTelemetry

`ai-use-audit import` turns one exported trace into a new case folder. It works offline: it calls no service, needs no key and sends nothing anywhere. You export the trace yourself, and the importer reads the file.

```bash
# Langfuse: the observations of one trace, as the v2 observations API returns them
ai-use-audit import --from langfuse export.json --out cases/my-run --name my-run --declare-complete \
  --rubric rubric.json --baseline baseline.json --policy policy.yaml

# LangSmith: the runs of one trace, as a JSON list
ai-use-audit import --from langsmith runs.json --out cases/my-run --name my-run --declare-complete ...

# OpenTelemetry: an OTLP JSON export in the OpenInference profile, with trace-gate's coverage declaration
ai-use-audit import --from otel trace.json --coverage coverage.json --out cases/my-run ...

ai-use-audit run cases/my-run
```

The new folder holds `trace.json` (the tool calls, in order), `case.json` (the six gates), `import.json` (the source, the sha256 of the export and of `trace.json`, and every tool call with its id) and the files you attached.

`import` exits 0 when it wrote the case and 1 when it refused; exit 0 says nothing about the verdict. `run` then gives the verdict with the usual exit codes. When you run an imported case, the audit first checks that `trace.json` is still the trace that was imported and that `case.json` and `import.json` name the same export; if not, it stops with exit 1.

A bare import, with no files attached, gives a case in which every required gate is MISSING. Gates 1 and 2 need the team's reviewed `--rubric`, `--baseline` and `--policy`; gate 2 also needs the optional policy extra, without which it is NOT RUN.

## What an import can and cannot give

A trace records which tools the agent called. It holds no completion record, no hand-over record and no judge ratings. So an imported case runs gates 1 and 2, and gates 3, 4 and 5 are **MISSING** until the team adds `--completion`, `--handoff` and `--ratings`. **An imported trace alone is never PASS.** The tests check this for all three sources.

The importer cannot see what an export left out. For Langfuse and LangSmith you say that the file holds the whole trace with `--declare-complete`; for OpenTelemetry, trace-gate's coverage declaration says it and is tied to the export's exact bytes. The report repeats that this is your declaration and was not verified.

## It fails closed

Anything the importer cannot read in full is an error (exit 1), and no folder is written:

- a file that is not JSON, repeats a key inside one object, holds `NaN`, or is larger than 16 MiB;
- an observation type or run type that is not in the lists below;
- more than one trace in a file, two items with one id, or a parent that is not in the export (the export was cut);
- a trace with no tool calls, a tool without a name, or a start time that is missing or not ISO 8601;
- two tool calls that start at the same moment, because their order is then unknown;
- start times that cannot be the order of events: an item that starts before its parent, or a trace in which every item starts and ends at the same moment, which means that the times were stamped when the trace was saved;
- a Langfuse export whose `meta` says more pages follow (a `cursor`, or `page` below `totalPages`);
- a parent that is not a string, a parent loop, or a LangSmith trace whose one root run is not the `trace_id`;
- a start time without a time of day, or with more than 6 digits of a second;
- an `--out` folder that already exists, also one created while the import runs. The importer claims the folder first and writes `case.json` last, so a folder without `case.json` is never a case. If writing fails, it removes the folder; if even that fails, it says so and names the folder to delete.

## Field map, with sources

| What the audit needs | Langfuse (observation) | LangSmith (run) | OpenTelemetry (OpenInference) |
|---|---|---|---|
| one trace | `traceId` equal on all | `trace_id` equal on all | the trace id of the spans, read by trace-gate |
| a tool call | `type` = `TOOL` (case ignored) | `run_type` = `tool` | `llm.output_messages.N.message.tool_calls.M.tool_call.function.name` |
| tool name | `name` | `name` | the attribute above |
| order | `startTime` | `start_time` | the order in which the model asked for the calls (message and call index), read by trace-gate; not the order the tool spans ran |
| the export is whole (checked as far as a file can show it; the rest is your declaration) | no further page, every `parentObservationId` in the file, no loop | one root = `trace_id`, every `parent_run_id` in the file, no loop | trace-gate's topology check and coverage declaration |
| known kinds | `SPAN`, `GENERATION`, `EVENT`, `AGENT`, `TOOL`, `CHAIN`, `RETRIEVER`, `EVALUATOR`, `EMBEDDING`, `GUARDRAIL` | `chain`, `llm`, `embedding`, `prompt`, `tool`, `retriever`, `parser` | the OpenInference span kinds in trace-gate |

Sources, read on 16 December 2026: the Langfuse OpenAPI spec (`ObservationV2`, version 4, https://cloud.langfuse.com/generated/api/openapi.yml) and the page on observation types (https://langfuse.com/docs/observability/features/observation-types); LangSmith's run data format (https://docs.langchain.com/langsmith/run-data-format) and trace export (https://docs.langchain.com/langsmith/export-traces); trace-gate 0.2.0 `docs/OTEL_ADAPTER.md` for OpenTelemetry. Other fields in an export are ignored.

The examples in `examples/import/` are synthetic. The Langfuse and LangSmith files are written by hand from the documented fields; the OpenTelemetry files are trace-gate's own fixtures. No real export from either service has been tested yet. That is the next step.

## Standards map

Which part of a trace each gate reads, and which clause it gives evidence for. The clause column means relevance, not compliance, as in the README.

| Gate | Reads from an imported trace | Related clause |
|---|---|---|
| 1 behaviour (`trace-gate check`) | the ordered tool names | EU AI Act Art. 15 |
| 2 policy (Microsoft Agent Governance Toolkit) | the ordered tool names | OWASP LLM06:2025; EU AI Act Art. 9 |
| 3 completion (`homi-gate`) | nothing: needs `completion.json` from the team | EU AI Act Art. 12 |
| 4 hand-over (`homi-gate`) | nothing: needs `handoff.json` from the team | EU AI Act Art. 14 |
| 5 judges (`judge-reliability-kit`) | nothing: needs `ratings.json` from the team | NIST AI RMF MEASURE 2.13 |
| 6 red team (garak report) | nothing: optional `garak.report.jsonl` | EU AI Act Art. 15; NIST AI RMF MEASURE 2.7 |

## Known limits

- Start times can still be wrong without a visible sign, for example when two calls were saved in the wrong order. The importer then gives the order of the stamps.
- The OpenTelemetry reader reads the OpenInference profile only. The OpenTelemetry GenAI semantic conventions (`gen_ai.*` attributes) are not read yet.
- Tool arguments are parsed on your computer as part of the file (and trace-gate checks the form of the OpenTelemetry argument attributes), but they are not copied into `trace.json` and gates 1 and 2 do not use them: they decide on tool names, as they do for the shipped cases.
- For OpenTelemetry the order is the order in which the model asked for the calls. When the tools ran in a different order, the import does not show it. Next: correlate the tool spans by call id and use their start times.
- Each call becomes one step of `trace.json`. A rubric's step limits therefore count calls when a trace is imported.
- Nothing is sent back to Langfuse or LangSmith. Sending the verdicts back as scores needs the team's API key and is a separate step.
