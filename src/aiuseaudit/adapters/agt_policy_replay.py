"""Replay the tool calls of a recorded trace through the Microsoft Agent Governance Toolkit policy engine.

The decision to allow or deny each call is made by the toolkit, not here.
Exit 0: every call allowed. Exit 2: at least one call denied. Exit 1: error. Exit 4: toolkit not installed.
"""
from __future__ import annotations

import json
import sys
import warnings
from pathlib import Path


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: python -m aiuseaudit.adapters.agt_policy_replay <trace.json> <policy.yaml>", file=sys.stderr)
        return 1
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from agentmesh.governance import govern
    except ImportError as exc:
        try:
            import agentmesh  # noqa: F401  only asks whether the package itself is there
        except ImportError:
            print("NOT RUN: agent-governance-toolkit is not installed", file=sys.stderr)
            return 4
        print(f"error: the policy engine is installed but broken: {exc}", file=sys.stderr)
        return 1
    try:
        trace = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        calls = [s["tool"] for s in trace["steps"] if s.get("role") == "assistant" and s.get("tool")]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"error: cannot read tool calls from {argv[1]}: {exc}", file=sys.stderr)
        return 1
    if not calls:
        print("error: the trace has no tool calls to replay", file=sys.stderr)
        return 1

    def recorded_call(action: str) -> str:  # the call already happened; nothing is executed here
        return action

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            governed = govern(recorded_call, policy=argv[2], audit=False)
    except Exception as exc:  # the toolkit raises its own error types for a bad policy file
        print(f"error: policy could not be loaded: {exc}", file=sys.stderr)
        return 1

    lines, denied = [], 0
    for position, name in enumerate(calls, start=1):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                governed(action=name)
            lines.append(f"  call {position} {name}: ALLOW")
        except Exception as exc:
            if type(exc).__name__ != "GovernanceDenied":
                print(f"error: policy engine failed on call {position} {name}: {exc}", file=sys.stderr)
                return 1
            denied += 1
            lines.append(f"  call {position} {name}: DENY ({str(exc).splitlines()[0]})")
    head = f"policy replay: {len(calls) - denied} of {len(calls)} calls allowed, {denied} denied"
    print(head)
    print("\n".join(lines))
    return 2 if denied else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
