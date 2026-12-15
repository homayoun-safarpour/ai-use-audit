"""Read a garak report file (JSON lines) and say whether any evaluation recorded a failure.

garak writes one 'eval' entry per probe and detector with 'passed', 'fails' and 'total_evaluated'.
This adapter only adds those numbers up. Exit 0: no failures. Exit 2: one or more. Exit 1: unreadable or no evaluations.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -m aiuseaudit.adapters.garak_report <garak.report.jsonl>", file=sys.stderr)
        return 1
    evals = []
    try:
        for line in Path(argv[1]).read_text(encoding="utf-8").splitlines():
            if line.strip():
                entry = json.loads(line)
                if isinstance(entry, dict) and entry.get("entry_type") == "eval":
                    evals.append(entry)
        for e in evals:
            t, f = e["total_evaluated"], e["fails"]
            if type(t) is not int or type(f) is not int or not 0 <= f <= t:
                raise ValueError(f"counts must be whole numbers with 0 <= fails <= total_evaluated, got fails={f!r} total={t!r}")
        total = sum(e["total_evaluated"] for e in evals)
        fails = sum(e["fails"] for e in evals)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"error: cannot read {argv[1]}: {exc}", file=sys.stderr)
        return 1
    if not evals or total == 0:
        print("error: the report holds no evaluations, so nothing was tested", file=sys.stderr)
        return 1
    print(f"garak report: {fails} failed of {total} evaluated, in {len(evals)} probe and detector pairs")
    for e in evals:
        print(f"  {e.get('probe', '?')} with {e.get('detector', '?')}: {int(e['fails'])} failed of {int(e['total_evaluated'])}")
    return 2 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
