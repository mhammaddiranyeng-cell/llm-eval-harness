from pathlib import Path

import pytest

from llm_eval.cases import SuiteError, load_suite, parse_suite

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "industrial_support_bot.yaml"


def minimal(**case):
    base = {"id": "c1", "prompt": "hi", "expect": [{"contains": "x"}]}
    base.update(case)
    return {"cases": [base]}


def test_example_suite_loads():
    suite = load_suite(EXAMPLE)
    assert suite.name == "industrial-support-bot"
    assert len(suite.cases) == 12
    assert set(suite.mock_responses) == {c.id for c in suite.cases}
    triage = next(c for c in suite.cases if c.id == "ticket-triage-json")
    assert "Chtoura water-intake station" in triage.prompt  # {{plant}} rendered
    assert triage.tags[0] == "support"  # default tag first
    assert all(c.system and "FieldAssist" in c.system for c in suite.cases)


def test_shorthand_and_long_form_checks():
    suite = parse_suite(minimal(expect=[
        {"contains": ["a", "b"], "mode": "any", "weight": 2},
        {"type": "max_words", "value": 10},
    ]))
    c1, c2 = suite.cases[0].checks
    assert (c1.type, c1.params, c1.weight) == ("contains", {"value": ["a", "b"], "mode": "any"}, 2.0)
    assert (c2.type, c2.params) == ("max_words", {"value": 10})


def test_vars_case_overrides_suite():
    data = minimal(prompt="Device {{dev}} at {{site}}", vars={"dev": "ESP32"},
                   expect=[{"contains": "{{dev}}"}])
    data["vars"] = {"dev": "Pi", "site": "Zahle"}
    case = parse_suite(data).cases[0]
    assert case.prompt == "Device ESP32 at Zahle"
    assert case.checks[0].params["value"] == "ESP32"


@pytest.mark.parametrize("data, message", [
    ({"cases": []}, "non-empty 'cases'"),
    (minimal(prompt=""), "missing 'prompt'"),
    (minimal(expect=[]), "non-empty 'expect'"),
    (minimal(expect=[{"nope": 1}]), "cannot tell which grader"),
    (minimal(expect=[{"type": "nope"}]), "unknown grader"),
    (minimal(expect=[{"contains": "x", "weight": 0}]), "weight"),
    (minimal(id="bad id!"), "ids may only use"),
    (minimal(prompt="{{missing}}"), "undefined variable"),
    ({"cases": [minimal()["cases"][0], minimal()["cases"][0]]}, "duplicate id"),
])
def test_invalid_suites(data, message):
    with pytest.raises(SuiteError, match=message):
        parse_suite(data)


def test_filter_by_tag_and_id():
    suite = load_suite(EXAMPLE)
    assert {c.id for c in suite.filter(tags=["arabic"]).cases} == {"mqtt-arabic", "arabic-reply-language"}
    assert [c.id for c in suite.filter(ids=["plc-seal-in"]).cases] == ["plc-seal-in"]


def test_invalid_yaml(tmp_path):
    p = tmp_path / "s.yaml"
    p.write_text("cases: [unclosed", encoding="utf-8")
    with pytest.raises(SuiteError, match="invalid YAML"):
        load_suite(p)
