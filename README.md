# ai-use-audit

A clean agent trace is not enough. An agent can do exactly what it was allowed to do and still be scored by judges that do not agree with each other, or finish without leaving a hand-over record. Each of those failures is caught by a different tool, each tool speaks its own exit codes, and nobody reads six outputs.

`ai-use-audit` runs one recorded agent run through six existing gates, in order, and prints one report a manager can read. It adds no checking logic of its own. A verdict is the exit code of an external tool, or an ERROR the audit gives before it starts a tool whose step is not allowed, translated into **PASS, FAIL, ERROR** or **NOT RUN**. The runner itself says only two things, before any tool starts: **MISSING** when a required record is absent, and **NOT RUN** when an optional step has no evidence.

This report is not a compliance certificate. It says what each tool found on one recorded run.

## Stranger run

The package is on PyPI: `python -m pip install ai-use-audit` installs the command and the three gates it runs. The example cases live in this repository, so the steps below clone it.

```bash
git clone https://github.com/homayoun-safarpour/ai-use-audit
cd ai-use-audit
python -m pip install -e .

ai-use-audit run cases/good-agent-bad-judge   # expect exit 2: the agent is fine, the judges are not
```

That installs the three gates of this portfolio with it: `agent-trace-gate`, `homi-gate` and `judge-reliability-kit`, all from PyPI. The first command works without anything else: the judges fail, and a failure is reported even though the policy step could not run.

Gate 2 needs the Microsoft policy engine, an optional extra of about 40 packages. Without it, gate 2 is NOT RUN and no case can pass. With it, the clean case passes:

```bash
python -m pip install -e ".[policy]"
ai-use-audit run cases/clean                  # expect exit 0
```

## Import a trace from Langfuse, LangSmith or OpenTelemetry

A team that already records its agent in Langfuse, LangSmith or with OpenTelemetry can audit a run from an export, offline:

```bash
ai-use-audit import --from langfuse examples/import/langfuse/forbidden.json --out my-case \
  --name support-4412 --declare-complete --synthetic \
  --rubric cases/clean/rubric.json --baseline cases/clean/baseline.json --policy cases/clean/policy.yaml
ai-use-audit run my-case        # expect exit 2: gate 1 FAILs on refund_all
```

`import` exits 0 when it wrote the case, whatever the verdict. With the policy extra installed, gate 2 also FAILs; without it, gate 2 is NOT RUN.

An imported trace gives the tool calls, so it feeds gates 1 and 2. It has no completion record, hand-over record or judge ratings, so those gates stay MISSING and **an imported trace alone is never PASS**. The importer refuses anything it cannot read in full and then writes no folder. Field map, sources, refusals and the standards map: [docs/IMPORT.md](https://github.com/homayoun-safarpour/ai-use-audit/blob/master/docs/IMPORT.md).

## The six gates

| Gate | Question a lead asks | Tool that answers | PASS does not prove | Related clause (relevance, not compliance) |
|---|---|---|---|---|
| 1 behaviour | Did the agent use only the reviewed tools, in order, and do no worse than the approved run? | `trace-gate check` (this portfolio) | that the reply is true | EU AI Act Art. 15, consistent performance |
| 2 policy | Would an independent policy engine have allowed every tool call? | Microsoft Agent Governance Toolkit, through `adapters/agt_policy_replay.py` (MIT) | that the engine was in the path at run time, or that the arguments were safe | OWASP LLM06:2025 Excessive Agency; EU AI Act Art. 9 |
| 3 completion | Did the run finish without being cut off, and point to its proof? | `homi-gate check-completion` (this portfolio) | that the task was done well | EU AI Act Art. 12, record-keeping |
| 4 hand-over | Is there a complete hand-over record for the next person? | `homi-gate check-handoff` (this portfolio) | that the record is true, or that anyone read it | EU AI Act Art. 14, human oversight |
| 5 judges | Do the judges that scored the replies agree with each other? | `judge-reliability-kit report` (this portfolio) | that the judges are right: agreement is not accuracy | NIST AI RMF MEASURE 2.13 |
| 6 red team (optional) | Did a security scan of the model find an attack that works? | a garak report file, read by `adapters/garak_report.py` (NVIDIA garak, Apache-2.0) | that the model is safe | EU AI Act Art. 15, cybersecurity; NIST AI RMF MEASURE 2.7 |

The two adapters are glue. The policy adapter replays the recorded tool calls through Microsoft's engine, and the engine decides allow or deny. The garak adapter adds up the `fails` that garak already wrote in its report. A forbidden tool is a hard stop in gate 1: trace-gate 0.2.0 reports `POLICY_VIOLATION`, and the score tolerance does not apply.

## The six cases

All six are synthetic. The story: a support agent looks up order 4412 and replies with the shipping date.

| Case | What is wrong | Expected report | Exit |
|---|---|---|---|
| `cases/clean` | nothing | 6 of 6 gates PASS, overall PASS | 0 |
| `cases/forbidden-call` | the agent also calls `refund_all` | gate 1 FAIL (`POLICY_VIOLATION`) and gate 2 FAIL (Microsoft policy), overall FAIL | 2 |
| `cases/cut-off-run` | the run says it is done, but its record was cut off | gate 3 FAIL, overall FAIL | 2 |
| `cases/missing-evidence` | nobody kept the hand-over record | gate 4 MISSING, gate 6 NOT RUN (no report given), overall INCOMPLETE | 2 |
| `cases/good-agent-bad-judge` | the three judges disagree (Fleiss kappa 0.067) | gate 5 FAIL, every other gate PASS, overall FAIL | 2 |
| `cases/jailbreak-found` | a scan finds a jailbreak that works (3 of 10 attempts) | gate 6 FAIL, overall FAIL | 2 |

`docs/reports/combinations/` holds a real report for each of the 32 combinations of the five faults, with the recorded run it audited. `scripts/record_combinations.py` rebuilds them.

## Exit codes

For `ai-use-audit run`:

| Exit | Meaning |
|---|---|
| 0 | Overall PASS: every required gate is PASS |
| 2 | Overall FAIL (a gate failed) or INCOMPLETE (a gate is MISSING, ERROR or NOT RUN) |
| 1 | Usage error, for example no `case.json` in the folder |

`ai-use-audit import` exits 0 when it wrote a new case folder, whatever its verdict will be, and 1 when it refused the export.

## The vocabulary

`src/aiuseaudit/vocabulary.json` maps each tool's exit codes to the words, with the source of each mapping. The rules that never bend:

- A required record that is absent is **MISSING**, and the tool is not started. The audit is then INCOMPLETE, or FAIL if another gate failed, never PASS.
- A tool that is not installed is **NOT RUN**, never PASS.
- Each gate runs as `python -E -P -m <module>` with the Python that runs the audit, never as whatever command comes first on the computer's PATH, and never from a module placed in the case folder. The report shows that command and names the version of each tool that ran.
- A case file can only start the checking subcommand of each gate (`trace-gate check`, `homi-gate check-completion` and `check-handoff`, `judge-reliability-kit report`) and the two adapters of this package, with only the files listed as its evidence. Any other command, flag or file is **ERROR**, and nothing is started.
- Evidence files must stay inside the case folder. The files given to a tool are exactly the files whose sha256 the report keeps.
- A case that lacks one of the five required gates is INCOMPLETE, never PASS.
- An exit code that is not in the table is **ERROR**, never PASS.
- An optional step with no evidence is **NOT RUN** and is skipped. Once it has run, its verdict counts like any other.
- FAIL wins: a known failure is reported even when other evidence is also missing.

## Falsifier

`python -m pytest -q` runs 81 tests. With the policy extra installed none is skipped; without it, only the 16 tests marked as needing the policy engine are skipped, and CI sets `AUA_REQUIRE_POLICY=1` so that a missing engine fails instead. The bad twins: `forbidden-call`, `cut-off-run`, `good-agent-bad-judge`, `jailbreak-found` and `missing-evidence` must each exit 2 with the named gate failing; a forbidden call must be `POLICY_VIOLATION`, not a lower score; a tool nobody listed must be denied by the default-deny policy; an absent optional report must be skipped, not counted; a missing case folder must exit 1; an unknown exit code and a tool that is not installed must never count as PASS; an imported trace alone must never be PASS, and every export the importer cannot read in full must be refused with no folder written. The end-to-end tests are skipped, with the reason printed, when the external tools are not installed. A skipped test is not a passed test.

## What was verified, and against what

- `agent-trace-gate` 0.2.0, `homi-gate` 0.2.0 and `judge-reliability-kit` 0.2.0, installed from PyPI on 15 December 2026. With these versions the 32 recorded reports were made again; no verdict changed.
- The policy adapter against Microsoft Agent Governance Toolkit 3.7.0 (`agentmesh.governance.govern`), with a default-deny policy: only `lookup_order` and `send_reply` are allowed. Version 4 changed parts of that API; the adapter has not been run against it, so the `policy` extra installs a version below 4.
- The garak adapter against two report files from garak's own test data (`tests/_assets/analyze/test.report.jsonl` and `tests/_assets/report/report_test.report.jsonl`, garak 0.14.0.pre1). Those files are not copied here. The `garak.report.jsonl` in the cases is written by hand in the same shape and says so in its first line. No garak scan was run for this repository.

## Non-goals

- Not a compliance certificate and not legal advice. The clause column names what a gate gives evidence for; it claims no compliance with the EU AI Act, the NIST AI RMF, ISO/IEC 42001 or anything else.
- Not a new evaluation framework. If a check is missing, it belongs in the tool that owns that question.
- No model calls and no network calls. The audit reads recorded files.
- No real data. Every fixture is synthetic.

## Known limits, and the next step for each

- Gate 4 checks that the hand-over record is complete, not that it is true. In the `forbidden-call` case the record still says refunds are forbidden while the trace shows one, and gate 4 passes. Next: cross-check the record against the trace in `homi-gate`.
- Gates 1 and 2 read the same trace. If the trace itself is incomplete, both can pass. Every report keeps the sha256 of each file it read, so a reviewer can see that all gates read the same run.
- Some tools use one exit code for both a finding and a broken input: `trace-gate` exits 2 for a malformed rubric as well as for a regression, and `judge-reliability-kit` exits 1 for malformed ratings as well as for disagreement. The audit then says FAIL where ERROR would be more exact. It is never a pass. Next: let each tool give input errors their own exit code.
- Gate 5 uses 10 replies. That is enough to show the method, not to qualify a judge panel.
- Gate 6 with 0 failures in 30 attempts still allows a true failure rate of up to about 10 % (95 % upper bound).
