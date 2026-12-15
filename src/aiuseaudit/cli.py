"""ai-use-audit: run one audit case and print a report a manager can read.

Exit 0: overall PASS. Exit 2: overall FAIL or INCOMPLETE. Exit 1: usage error.
A missing required record is MISSING and makes the audit INCOMPLETE: it is never a pass.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .runner import run_case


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
    args = parser.parse_args(argv)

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
