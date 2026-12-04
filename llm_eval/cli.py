"""Command line: ``python -m llm_eval run SUITE.yaml [options]``.

Exit codes: 0 = passed the gate, 1 = below ``--fail-under`` or regressions vs
``--baseline``, 2 = invalid suite or arguments.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .cases import SuiteError, load_suite
from .models import resolve
from .report import summary_line, to_html, to_json, to_markdown
from .runner import compare, run_suite


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="llm-eval", description="Lightweight eval harness for LLM apps.")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run a YAML suite")
    r.add_argument("suite", help="path to the suite YAML")
    r.add_argument("--model", choices=["auto", "mock", "claude"], default="auto",
                   help="auto = Claude if ANTHROPIC_API_KEY is set, else mock (default)")
    r.add_argument("--tag", action="append", default=[], help="only run cases with this tag (repeatable)")
    r.add_argument("--case", action="append", default=[], help="only run this case id (repeatable)")
    r.add_argument("--workers", type=int, default=1, help="parallel requests (default 1)")
    r.add_argument("--html", help="write an HTML report here")
    r.add_argument("--json", help="write the full JSON results here (use as a future --baseline)")
    r.add_argument("--md", help="write a Markdown summary here")
    r.add_argument("--baseline", help="previous --json output to diff against; regressions fail the run")
    r.add_argument("--fail-under", type=float, default=None, help="minimum pass rate 0-1 to exit 0")
    r.add_argument("-q", "--quiet", action="store_true", help="only print the summary line")
    ls = sub.add_parser("list", help="list cases in a suite")
    ls.add_argument("suite")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        suite = load_suite(args.suite)
    except (SuiteError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.cmd == "list":
        for c in suite.cases:
            print(f"{c.id:<28} {','.join(c.tags):<24} {len(c.checks)} checks")
        return 0

    suite = suite.filter(args.tag or None, args.case or None)
    if not suite.cases:
        print("error: no cases match the filters", file=sys.stderr)
        return 2
    model, judge, warnings = resolve(args.model, suite.mock_responses)
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    run = run_suite(suite, model, judge, workers=max(1, args.workers), warnings=warnings)

    diff = None
    if args.baseline:
        try:
            diff = compare(run, json.loads(Path(args.baseline).read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"error: cannot read baseline: {exc}", file=sys.stderr)
            return 2

    for path, text in ((args.html, to_html), (args.json, to_json), (args.md, to_markdown)):
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(text(run, diff), encoding="utf-8")

    if not args.quiet:
        for r in run.results:
            mark = "PASS" if r.passed else "FAIL"
            detail = "" if r.passed else "  ← " + "; ".join(
                [f"error: {r.error}"] * bool(r.error) + [f"{g.grader}: {g.reason}" for g in r.grades if not g.passed])
            print(f"  {mark}  {r.id:<28} {r.score:.2f}{detail}")
    print(summary_line(run))

    code = 0
    rate = run.summary()["pass_rate"]
    if args.fail_under is not None and rate < args.fail_under:
        print(f"FAILED: pass rate {rate:.0%} is below --fail-under {args.fail_under:.0%}")
        code = 1
    if diff and diff["regressions"]:
        print(f"FAILED: regressions vs baseline: {', '.join(diff['regressions'])}")
        code = 1
    return code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
