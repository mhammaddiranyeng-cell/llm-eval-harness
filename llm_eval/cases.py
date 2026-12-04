"""Load and validate YAML eval suites.

A suite is a list of cases. Each case has a prompt and a list of expectations
("checks"), each handled by one grader from :mod:`llm_eval.graders`::

    name: support-bot
    system: You are a concise support assistant.
    cases:
      - id: modbus-port
        prompt: Which TCP port does Modbus/TCP use?
        tags: [protocols]
        expect:
          - contains: "502"          # shorthand: <grader>: <value>
          - type: max_words           # long form: type + params
            value: 40

``{{name}}`` placeholders in prompts and string parameters are filled from the
case's ``vars`` (merged over suite-level ``vars``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .graders import GRADERS

_VAR = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


class SuiteError(ValueError):
    """Raised when a suite file is malformed. The message names the offending case."""


@dataclass
class Check:
    type: str
    params: dict[str, Any] = field(default_factory=dict)
    weight: float = 1.0

    def label(self) -> str:
        value = self.params.get("value", self.params.get("rubric", ""))
        text = value if isinstance(value, str) else ", ".join(map(str, value)) if isinstance(value, list) else str(value)
        text = text.replace("\n", " ")
        return f"{self.type}: {text[:60]}{'…' if len(text) > 60 else ''}" if text else self.type


@dataclass
class EvalCase:
    id: str
    prompt: str
    checks: list[Check]
    system: str | None = None
    tags: list[str] = field(default_factory=list)
    vars: dict[str, Any] = field(default_factory=dict)


@dataclass
class Suite:
    name: str
    cases: list[EvalCase]
    description: str = ""
    system: str | None = None
    mock_responses: dict[str, str] = field(default_factory=dict)
    path: str | None = None

    def filter(self, tags: list[str] | None = None, ids: list[str] | None = None) -> "Suite":
        cases = self.cases
        if tags:
            cases = [c for c in cases if set(tags) & set(c.tags)]
        if ids:
            cases = [c for c in cases if c.id in ids]
        return Suite(self.name, cases, self.description, self.system, self.mock_responses, self.path)


def render(value: Any, variables: dict[str, Any], where: str) -> Any:
    """Substitute ``{{var}}`` in strings (recursively in lists / dicts)."""
    if isinstance(value, str):
        def sub(m: re.Match) -> str:
            if m.group(1) not in variables:
                raise SuiteError(f"{where}: undefined variable {{{{{m.group(1)}}}}}")
            return str(variables[m.group(1)])

        return _VAR.sub(sub, value)
    if isinstance(value, list):
        return [render(v, variables, where) for v in value]
    if isinstance(value, dict):
        return {k: render(v, variables, where) for k, v in value.items()}
    return value


def parse_check(raw: Any, where: str) -> Check:
    if not isinstance(raw, dict) or not raw:
        raise SuiteError(f"{where}: each expectation must be a mapping, got {raw!r}")
    raw = dict(raw)
    weight = float(raw.pop("weight", 1.0))
    if weight <= 0:
        raise SuiteError(f"{where}: weight must be > 0")
    if "type" in raw:
        kind = raw.pop("type")
        params = raw
    else:
        known = [k for k in raw if k in GRADERS]
        if len(known) != 1:
            raise SuiteError(f"{where}: cannot tell which grader to use in {sorted(raw)}; add 'type:'")
        kind = known[0]
        params = {"value": raw.pop(kind), **raw}
    if kind not in GRADERS:
        raise SuiteError(f"{where}: unknown grader {kind!r} (known: {', '.join(sorted(GRADERS))})")
    return Check(kind, params, weight)


def parse_suite(data: dict[str, Any], path: str | None = None) -> Suite:
    if not isinstance(data, dict):
        raise SuiteError("suite must be a YAML mapping")
    raw_cases = data.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise SuiteError("suite needs a non-empty 'cases' list")
    suite_vars = data.get("vars") or {}
    default_tags = list((data.get("defaults") or {}).get("tags", []))
    cases: list[EvalCase] = []
    seen: set[str] = set()
    for i, raw in enumerate(raw_cases):
        where = f"case #{i + 1}"
        if not isinstance(raw, dict):
            raise SuiteError(f"{where}: must be a mapping")
        case_id = str(raw.get("id") or f"case-{i + 1}")
        where = f"case {case_id!r}"
        if not _ID.match(case_id):
            raise SuiteError(f"{where}: ids may only use letters, digits, '-', '_' and '.'")
        if case_id in seen:
            raise SuiteError(f"{where}: duplicate id")
        seen.add(case_id)
        if not isinstance(raw.get("prompt"), str) or not raw["prompt"].strip():
            raise SuiteError(f"{where}: missing 'prompt'")
        expect = raw.get("expect")
        if not isinstance(expect, list) or not expect:
            raise SuiteError(f"{where}: needs a non-empty 'expect' list")
        variables = {**suite_vars, **(raw.get("vars") or {})}
        checks = [parse_check(e, f"{where}, expectation #{j + 1}") for j, e in enumerate(expect)]
        for c in checks:
            c.params = render(c.params, variables, where)
        system = raw.get("system", data.get("system"))
        cases.append(EvalCase(
            id=case_id,
            prompt=render(raw["prompt"], variables, where),
            checks=checks,
            system=render(system, variables, where) if system else None,
            tags=default_tags + [t for t in raw.get("tags", []) if t not in default_tags],
            vars=variables,
        ))
    mocks = data.get("mock_responses") or {}
    if not isinstance(mocks, dict):
        raise SuiteError("'mock_responses' must map case ids (or 're:<pattern>') to text")
    return Suite(
        name=str(data.get("name") or (Path(path).stem if path else "suite")),
        description=str(data.get("description", "")).strip(),
        system=data.get("system"),
        cases=cases,
        mock_responses={str(k): str(v) for k, v in mocks.items()},
        path=path,
    )


def load_suite(path: str | Path) -> Suite:
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise SuiteError(f"{path}: invalid YAML: {exc}") from exc
    return parse_suite(data, str(path))
