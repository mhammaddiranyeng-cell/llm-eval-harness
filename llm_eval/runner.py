"""Run a suite against a model and aggregate the results."""
from __future__ import annotations

import math
import statistics
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .cases import EvalCase, Suite
from .graders import Grade, GradeContext, run_check


@dataclass
class CaseResult:
    id: str
    prompt: str
    output: str
    tags: list[str]
    grades: list[Grade]
    weights: list[float]
    latency_ms: float
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None

    @property
    def passed(self) -> bool:
        return self.error is None and all(g.passed for g in self.grades)

    @property
    def score(self) -> float:
        if self.error:
            return 0.0
        total = sum(self.weights)
        return sum(g.score * w for g, w in zip(self.grades, self.weights)) / total if total else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "passed": self.passed, "score": round(self.score, 3), "tags": self.tags,
                "prompt": self.prompt, "output": self.output, "error": self.error,
                "latency_ms": round(self.latency_ms, 1), "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens, "grades": [g.to_dict() for g in self.grades]}


@dataclass
class RunResult:
    suite: str
    model: str
    judge: str
    results: list[CaseResult]
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        n = len(self.results)
        passed = sum(r.passed for r in self.results)
        lat = sorted(r.latency_ms for r in self.results)
        by_tag: dict[str, list[int]] = {}
        by_grader: dict[str, list[int]] = {}
        for r in self.results:
            for t in r.tags or ["untagged"]:
                by_tag.setdefault(t, [0, 0])
                by_tag[t][0] += r.passed
                by_tag[t][1] += 1
            for g in r.grades:
                by_grader.setdefault(g.grader, [0, 0])
                by_grader[g.grader][0] += g.passed
                by_grader[g.grader][1] += 1
        return {
            "cases": n,
            "passed": passed,
            "failed": n - passed,
            "pass_rate": round(passed / n, 4) if n else 0.0,
            "mean_score": round(statistics.fmean(r.score for r in self.results), 4) if n else 0.0,
            "errors": sum(r.error is not None for r in self.results),
            "latency_ms_p50": round(_pct(lat, 50), 1),
            "latency_ms_p95": round(_pct(lat, 95), 1),
            "input_tokens": sum(r.input_tokens for r in self.results),
            "output_tokens": sum(r.output_tokens for r in self.results),
            "by_tag": {k: {"passed": v[0], "total": v[1]} for k, v in sorted(by_tag.items())},
            "by_grader": {k: {"passed": v[0], "total": v[1]} for k, v in sorted(by_grader.items())},
        }

    def to_dict(self) -> dict[str, Any]:
        return {"suite": self.suite, "model": self.model, "judge": self.judge, "started_at": self.started_at,
                "warnings": self.warnings, "summary": self.summary(), "results": [r.to_dict() for r in self.results]}


def _pct(sorted_values: list[float], p: float) -> float:
    """Nearest-rank percentile (0 for an empty list)."""
    if not sorted_values:
        return 0.0
    k = max(0, min(len(sorted_values) - 1, math.ceil(p / 100 * len(sorted_values)) - 1))
    return sorted_values[k]


def run_case(case: EvalCase, model, judge) -> CaseResult:
    completion = model.complete(case)
    ctx = GradeContext(prompt=case.prompt, judge=judge)
    grades = [] if completion.error and not completion.text else [run_check(c, completion.text, ctx) for c in case.checks]
    return CaseResult(
        id=case.id, prompt=case.prompt, output=completion.text, tags=list(case.tags), grades=grades,
        weights=[c.weight for c in case.checks][: len(grades)], latency_ms=completion.latency_ms,
        input_tokens=completion.input_tokens, output_tokens=completion.output_tokens, error=completion.error,
    )


def run_suite(suite: Suite, model, judge, workers: int = 1, warnings: list[str] | None = None) -> RunResult:
    """Run every case (in suite order, optionally in parallel threads)."""
    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda c: run_case(c, model, judge), suite.cases))
    else:
        results = [run_case(c, model, judge) for c in suite.cases]
    return RunResult(suite.name, getattr(model, "name", "model"), getattr(judge, "name", "judge"),
                     results, warnings=list(warnings or []))


def compare(current: RunResult, baseline: dict[str, Any]) -> dict[str, list[str]]:
    """Diff against a previous run's JSON: which cases regressed, got fixed, are new or removed."""
    before = {r["id"]: r["passed"] for r in baseline.get("results", [])}
    now = {r.id: r.passed for r in current.results}
    return {
        "regressions": [i for i, ok in now.items() if i in before and before[i] and not ok],
        "fixed": [i for i, ok in now.items() if i in before and not before[i] and ok],
        "new": [i for i in now if i not in before],
        "removed": [i for i in before if i not in now],
    }
