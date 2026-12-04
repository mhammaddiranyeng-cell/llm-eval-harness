"""Graders: functions that score one model output against one expectation.

Every grader has the signature ``fn(output, ctx, **params) -> Grade`` and is
registered by name with :func:`grader`. Deterministic graders are cheap and run
everywhere; ``llm_judge`` delegates to a judge object (Claude, or an offline
reference-overlap heuristic when no API key is set).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable

GRADERS: dict[str, Callable[..., "Grade"]] = {}

_ARABIC = re.compile(r"[؀-ۿݐ-ݿ]")
_LATIN = re.compile(r"[A-Za-z]")
_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.S)
_FLAGS = {"i": re.I, "m": re.M, "s": re.S, "x": re.X}


@dataclass
class Grade:
    grader: str
    passed: bool
    score: float
    reason: str
    label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"grader": self.grader, "label": self.label, "passed": self.passed,
                "score": round(self.score, 3), "reason": self.reason}


@dataclass
class GradeContext:
    """What a grader may need beyond the output: the prompt and the judge."""

    prompt: str = ""
    judge: Any = None


def grader(name: str):
    def register(fn):
        GRADERS[name] = fn
        return fn
    return register


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    return [str(v) for v in value] if isinstance(value, (list, tuple)) else [str(value)]


def _ok(name: str, passed: bool, reason: str, score: float | None = None) -> Grade:
    return Grade(name, passed, float(passed) if score is None else max(0.0, min(1.0, score)), reason)


@grader("exact")
def exact(output: str, ctx: GradeContext, value: Any, case_insensitive: bool = False, strip: bool = True) -> Grade:
    got, want = str(output), str(value)
    if strip:
        got, want = got.strip(), want.strip()
    if case_insensitive:
        got, want = got.casefold(), want.casefold()
    return _ok("exact", got == want, "exact match" if got == want else f"expected {str(value)!r}")


@grader("contains")
def contains(output: str, ctx: GradeContext, value: Any, mode: str = "all", case_insensitive: bool = True) -> Grade:
    needles = _as_list(value)
    if mode not in {"all", "any"}:
        raise ValueError("mode must be 'all' or 'any'")
    hay = output.casefold() if case_insensitive else output
    found = [n for n in needles if (n.casefold() if case_insensitive else n) in hay]
    missing = [n for n in needles if n not in found]
    if mode == "any":
        passed = bool(found)
        return _ok("contains", passed, f"found {found[0]!r}" if passed else f"none of {needles} found",
                   1.0 if passed else 0.0)
    passed = not missing
    return _ok("contains", passed, "all found" if passed else f"missing {missing}", len(found) / len(needles))


@grader("not_contains")
def not_contains(output: str, ctx: GradeContext, value: Any, case_insensitive: bool = True) -> Grade:
    hay = output.casefold() if case_insensitive else output
    hits = [n for n in _as_list(value) if (n.casefold() if case_insensitive else n) in hay]
    return _ok("not_contains", not hits, "none present" if not hits else f"forbidden text present: {hits}")


@grader("regex")
def regex(output: str, ctx: GradeContext, value: str, flags: str = "", must_match: bool = True) -> Grade:
    f = 0
    for ch in flags:
        f |= _FLAGS[ch]
    m = re.search(value, output, f)
    passed = bool(m) == must_match
    if must_match:
        reason = f"matched {m.group(0)!r}" if m else f"no match for /{value}/"
    else:
        reason = "no match (as required)" if not m else f"unexpected match {m.group(0)!r}"
    return _ok("regex", passed, reason)


@grader("json")
def json_check(output: str, ctx: GradeContext, value: Any = None, required_keys: list[str] | None = None,
               equals: dict[str, Any] | None = None) -> Grade:
    """Output must be a JSON object (``` fences allowed) with the required keys / values.

    ``value`` is an alias for ``required_keys`` so the shorthand ``- json: [a, b]`` works.
    """
    text = output.strip()
    m = _FENCE.match(text)
    if m:
        text = m.group(1)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return _ok("json", False, f"not valid JSON ({exc.msg} at char {exc.pos})")
    if not isinstance(data, dict):
        return _ok("json", False, f"expected a JSON object, got {type(data).__name__}")
    keys = _as_list(required_keys if required_keys is not None else value)
    missing = [k for k in keys if k not in data]
    wrong = {k: data.get(k) for k, v in (equals or {}).items() if data.get(k) != v}
    checks = len(keys) + len(equals or {})
    bad = len(missing) + len(wrong)
    if bad:
        parts = ([f"missing keys {missing}"] if missing else []) + ([f"wrong values {wrong}"] if wrong else [])
        return _ok("json", False, "; ".join(parts), 1 - bad / checks)
    return _ok("json", True, f"valid JSON object with {len(data)} keys")


@grader("max_words")
def max_words(output: str, ctx: GradeContext, value: int) -> Grade:
    n = len(output.split())
    limit = int(value)
    return _ok("max_words", n <= limit, f"{n} words (limit {limit})", min(1.0, limit / n) if n else 1.0)


@grader("language")
def language(output: str, ctx: GradeContext, value: str, min_ratio: float = 0.6) -> Grade:
    """Share of Arabic vs Latin letters. ``value``: ``ar`` or ``en``."""
    ar, la = len(_ARABIC.findall(output)), len(_LATIN.findall(output))
    total = ar + la
    if value not in {"ar", "en"}:
        raise ValueError("language must be 'ar' or 'en'")
    if not total:
        return _ok("language", False, "no letters in output")
    ratio = (ar if value == "ar" else la) / total
    return _ok("language", ratio >= min_ratio, f"{ratio:.0%} {value} letters (min {min_ratio:.0%})", ratio)


@grader("llm_judge")
def llm_judge(output: str, ctx: GradeContext, value: str | None = None, rubric: str | None = None,
              reference: str | None = None, threshold: float = 0.6) -> Grade:
    """Score with a rubric (and optional reference answer) using ``ctx.judge``.

    ``value`` is an alias for ``rubric``. The judge returns a score in [0, 1];
    the check passes at ``score >= threshold``.
    """
    rubric = rubric or value
    if not rubric:
        raise ValueError("llm_judge needs a rubric")
    if ctx.judge is None:
        raise ValueError("no judge configured")
    score, why = ctx.judge.judge(prompt=ctx.prompt, output=output, rubric=rubric, reference=reference)
    return _ok("llm_judge", score >= threshold, f"[{ctx.judge.name}] score {score:.2f} (pass at {threshold}): {why}", score)


def run_check(check, output: str, ctx: GradeContext) -> Grade:
    """Run one :class:`~llm_eval.cases.Check`; grader exceptions become a failed grade, never a crash."""
    try:
        grade = GRADERS[check.type](output, ctx, **check.params)
    except Exception as exc:  # noqa: BLE001 - a broken check must not stop the run
        grade = Grade(check.type, False, 0.0, f"grader error: {type(exc).__name__}: {exc}")
    grade.label = check.label()
    return grade
