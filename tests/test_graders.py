import pytest

from llm_eval.cases import Check
from llm_eval.graders import GRADERS, GradeContext, run_check
from llm_eval.models import HeuristicJudge

CTX = GradeContext(prompt="q", judge=HeuristicJudge())


def g(kind, output, **params):
    return run_check(Check(kind, params), output, CTX)


def test_exact_strip_and_case():
    assert g("exact", "  Paris \n", value="Paris").passed
    assert not g("exact", "paris", value="Paris").passed
    assert g("exact", "paris", value="Paris", case_insensitive=True).passed


def test_contains_all_partial_score():
    grade = g("contains", "Port 502, function code 03", value=["502", "03", "06"])
    assert not grade.passed
    assert grade.score == pytest.approx(2 / 3)
    assert "06" in grade.reason


def test_contains_any_and_case():
    assert g("contains", "Use QoS 1 here", value=["at least once", "qos 1"], mode="any").passed
    assert not g("contains", "Use QoS 1", value="qos 1", case_insensitive=False).passed


def test_not_contains():
    assert g("not_contains", "all good", value=["secret", "password"]).passed
    bad = g("not_contains", "the Password is x", value=["password"])
    assert not bad.passed and "password" in bad.reason


def test_regex_flags_and_negative():
    assert g("regex", "NO, keep them apart", value=r"^\s*no\b", flags="i").passed
    assert not g("regex", "Yes", value=r"^\s*no\b", flags="i").passed
    assert g("regex", "fine", value=r"error", must_match=False).passed


def test_json_fenced_keys_and_values():
    out = '```json\n{"device": "pi", "severity": "high"}\n```'
    assert g("json", out, required_keys=["device", "severity"], equals={"severity": "high"}).passed
    wrong = g("json", out, value=["device", "site"], equals={"severity": "low"})
    assert not wrong.passed
    assert "site" in wrong.reason and "severity" in wrong.reason
    assert wrong.score == pytest.approx(1 / 3)


def test_json_invalid_and_non_object():
    assert "not valid JSON" in g("json", "{oops", value=[]).reason
    assert "JSON object" in g("json", "[1, 2]", value=[]).reason


def test_max_words():
    assert g("max_words", "one two three", value=3).passed
    grade = g("max_words", "one two three four", value=2)
    assert not grade.passed and grade.score == pytest.approx(0.5)


def test_language_arabic_and_english():
    ar = "المنفذ الافتراضي لبروتوكول Modbus TCP هو 502"
    assert g("language", ar, value="ar").passed
    assert not g("language", ar, value="en").passed
    assert g("language", "Port 502 is the default", value="en").passed
    assert not g("language", "12345", value="ar").passed


def test_llm_judge_heuristic_uses_reference():
    ok = g("llm_judge", "Use int8 quantisation and XNNPACK threads",
           value="speed tips", reference="int8 quantisation XNNPACK threads")
    assert ok.passed and ok.score == 1.0 and "[heuristic]" in ok.reason
    bad = g("llm_judge", "Buy a faster computer", rubric="speed tips",
            reference="int8 quantisation XNNPACK threads")
    assert not bad.passed and "missing" in bad.reason


def test_grader_errors_become_failed_grades():
    grade = g("language", "hello", value="fr")
    assert not grade.passed and grade.reason.startswith("grader error")
    assert not g("contains", "x", value="x", bogus=1).passed  # unknown parameter
    assert not run_check(Check("llm_judge", {"value": "r"}), "x", GradeContext()).passed  # no judge


def test_label_is_attached():
    assert g("contains", "abc", value=["a", "b"]).label == "contains: a, b"


def test_registry_has_all_graders():
    assert {"exact", "contains", "not_contains", "regex", "json", "max_words", "language", "llm_judge"} <= set(GRADERS)
