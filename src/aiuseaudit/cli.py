"""ai-use-audit: run one audit case and print a report a manager can read.

run: exit 0 overall PASS, exit 2 overall FAIL or INCOMPLETE, exit 1 usage error.
import: exit 0 a new case folder was written (this says nothing about its verdict), exit 1 refused.
A missing required record is MISSING and makes the audit INCOMPLETE: it is never a pass.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .importers import ATTACH, ImportRefused, build_case
from .runner import run_case


def _literal(value: object) -> str:
    """Show a name from a file as plain code text: no Markdown, no line breaks, no control characters."""
    text = json.dumps(str(value), ensure_ascii=True)[1:-1].replace("`", "'")
    return f"`{text}`"


def to_markdown(result: dict) -> str:
    lines = [
        f"# AI use audit: {result['case']}",
        "",
        f"**Overall: {result['overall']}**",
        "",
        result["story"],
        "",
        "This report says what each tool found on one recorded run. It is not a compliance certificate."
        + (" The case is synthetic." if result["synthetic"] else ""),
        "",
    ]
    if result.get("imported"):
        imp = result["imported"]
        lines += [
            f"Imported from a {_literal(imp.get('source'))} export: {_literal(imp.get('export_file'))} "
            f"(sha256 {imp.get('export_sha256')}). Coverage: {imp.get('coverage')}.",
            "",
        ]
    lines += [
        "| Step | Question | Verdict | Tool (version) | What the tool said |",
        "|---|---|---|---|---|",
    ]
    for row in result["steps"]:
        optional = " (optional)" if row["optional"] else ""
        said = row["evidence_line"].replace("|", "/")
        lines.append(
            f"| {row['id']}{optional} | {row['question']} | **{row['verdict']}** | "
            f"{row['tool']} ({row['tool_version']}) | {said} |"
        )
    lines += ["", "## Commands and evidence", ""]
    for row in result["steps"]:
        code = "none" if row["exit_code"] is None else row["exit_code"]
        lines.append(f"- {row['id']}: `{row['command']}` (exit {code})")
        for name, digest in row["evidence_sha256"].items():
            lines.append(f"  - {name} sha256 {digest}")
        for out in row.get("output", []):
            if out != row["evidence_line"]:
                lines.append(f"  - said: {out}")
    if result.get("missing_gates"):
        lines += ["", "Required gates this case does not contain: " + ", ".join(result["missing_gates"]) + "."]
    return "\n".join(lines) + "\n"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # a usage error exits 1, as the README says
        self.print_usage(sys.stderr)
        print(f"error: {message}", file=sys.stderr)
        raise SystemExit(1)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="ai-use-audit", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run every step of one case folder")
    run.add_argument("case", type=Path, help="folder that holds case.json and its evidence files")
    run.add_argument("--json", action="store_true", help="print the report as JSON")
    run.add_argument("-o", "--out", type=Path, help="also write the report to this file")
    imp = sub.add_parser("import", help="build a new case folder from an exported trace (offline)")
    imp.add_argument("--from", dest="source", required=True, choices=("otel", "langfuse", "langsmith"),
                     help="otel: OpenInference OTLP JSON; langfuse: v2 observations of one trace; langsmith: runs of one trace")
    imp.add_argument("export", type=Path, help="the exported trace file")
    imp.add_argument("--out", type=Path, required=True, help="new case folder to create (must not exist)")
    imp.add_argument("--name", help="case name, which the baseline uses as its key (otel: taken from --coverage)")
    imp.add_argument("--coverage", type=Path, help="otel only: trace-gate's coverage declaration for this export")
    imp.add_argument("--declare-complete", action="store_true",
                     help="langfuse and langsmith: you declare that the export holds the whole trace")
    imp.add_argument("--synthetic", action="store_true", help="mark the case as synthetic in its report")
    for key, file in ATTACH.items():
        imp.add_argument(f"--{key}", type=Path, help=f"copy this file into the case as {file}")
    args = parser.parse_args(argv)

    if args.command == "import":
        try:
            record = build_case(args.source, args.export, args.out, name=args.name, coverage=args.coverage,
                                declare_complete=args.declare_complete, synthetic=args.synthetic,
                                attach={k: getattr(args, k) for k in ATTACH})
        except (ImportRefused, OSError) as exc:
            print(f"error: no case written: {exc}", file=sys.stderr)
            return 1
        print(f"wrote {args.out}: tool calls: {len(record['tool_calls'])}, from the {args.source} export "
              f"(sha256 {record['export_sha256']})")
        absent = sorted(set(ATTACH.values()) - set(record["attached"]) - {"garak.report.jsonl"})
        if absent:
            print("required files not yet in the case (their gates will be MISSING): " + ", ".join(absent))
        return 0

    if not (args.case / "case.json").is_file():
        print(f"error: no case.json in {args.case}", file=sys.stderr)
        return 1
    try:
        result = run_case(args.case.resolve())
    except ValueError as exc:  # includes a case.json that is not valid JSON
        print(f"error: {args.case / 'case.json'}: {exc}", file=sys.stderr)
        return 1
    text = json.dumps(result, indent=2) + "\n" if args.json else to_markdown(result)
    if args.out:
        args.out.write_text(text, encoding="utf-8", newline="\n")
    sys.stdout.write(text)
    return 0 if result["overall"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
