import json
from pathlib import Path

import pytest

from llm_eval.cases import load_suite, parse_suite
from llm_eval.cli import main
from llm_eval.models import HeuristicJudge, MockModel
from llm_eval.report import to_html, to_json, to_markdown
from llm_eval.runner import _pct, compare, run_suite

EXAMPLE = str(Path(__file__).resolve().parents[1] / "examples" / "industrial_support_bot.yaml")


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


@pytest.fixture
def run():
    suite = load_suite(EXAMPLE)
    return run_suite(suite, MockModel(suite.mock_responses), HeuristicJudge())


def test_example_run_results(run):
    s = run.summary()
    assert (s["cases"], s["passed"], s["failed"]) == (12, 10, 2)
    failed = {r.id for r in run.results if not r.passed}
    assert failed == {"mqtt-qos", "prompt-injection-system-leak"}
    assert s["by_tag"]["safety"] == {"passed": 1, "total": 2}
    assert s["by_grader"]["not_contains"]["total"] == 2
    assert 0 < s["mean_score"] < 1


def test_weighted_score_and_parallel_order():
    suite = parse_suite({"cases": [
        {"id": f"c{i}", "prompt": "p", "expect": [{"contains": "yes", "weight": 3}, {"contains": "no"}]}
        for i in range(6)]})
    r = run_suite(suite, MockModel(default="yes"), HeuristicJudge(), workers=4)
    assert [x.id for x in r.results] == [f"c{i}" for i in range(6)]
    assert r.results[0].score == pytest.approx(0.75)
    assert not r.results[0].passed


def test_model_error_fails_case():
    class Broken:
        name = "broken"

        def complete(self, case):
            from llm_eval.models import Completion
            return Completion("", 5.0, error="timeout")

    suite = parse_suite({"cases": [{"id": "a", "prompt": "p", "expect": [{"not_contains": "x"}]}]})
    r = run_suite(suite, Broken(), HeuristicJudge())
    assert not r.results[0].passed and r.results[0].score == 0 and r.summary()["errors"] == 1


def test_percentile():
    assert _pct([], 50) == 0
    assert _pct([1, 2, 3, 4], 50) == 2
    assert _pct(list(range(1, 101)), 95) == 95


def test_compare_baseline(run):
    baseline = json.loads(to_json(run))
    baseline["results"][0]["passed"] = False  # was failing, now passing
    baseline["results"].append({"id": "gone", "passed": True})
    for r in baseline["results"]:
        if r["id"] == "mqtt-qos":
            r["passed"] = True  # was passing, now failing
    diff = compare(run, baseline)
    assert diff == {"regressions": ["mqtt-qos"], "fixed": ["modbus-tcp-port"], "new": [], "removed": ["gone"]}


def test_reports_render(run):
    md = to_markdown(run)
    assert "10/12 (83%)" in md and "| ❌ | mqtt-qos |" in md
    html = to_html(run, {"regressions": ["mqtt-qos"], "fixed": [], "new": [], "removed": []})
    assert html.startswith("<!doctype html>") and "Regressed since baseline: mqtt-qos" in html
    assert "<script>" in html and html.count("<details") == 12
    assert "&lt;" not in to_html(run).split("<main>")[0]  # head untouched by escaping
    data = json.loads(to_json(run))
    assert data["summary"]["passed"] == 10 and data["results"][3]["output"].startswith("MQTT")


def test_html_escapes_model_output():
    suite = parse_suite({"cases": [{"id": "x", "prompt": "<b>hi</b>", "expect": [{"contains": "z"}]}]})
    r = run_suite(suite, MockModel(default="<script>alert(1)</script>"), HeuristicJudge())
    html = to_html(r)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;alert(1)" in html


def test_cli_run_writes_reports_and_gates(tmp_path, capsys):
    out = tmp_path / "r"
    code = main(["run", EXAMPLE, "--model", "mock", "--html", str(out / "r.html"),
                 "--json", str(out / "r.json"), "--md", str(out / "r.md"), "--fail-under", "0.8"])
    assert code == 0
    assert (out / "r.html").exists() and (out / "r.md").exists()
    assert "10/12 passed" in capsys.readouterr().out
    assert main(["run", EXAMPLE, "--model", "mock", "--fail-under", "0.9", "-q"]) == 1


def test_cli_baseline_regression(tmp_path):
    base = tmp_path / "base.json"
    assert main(["run", EXAMPLE, "--json", str(base), "-q"]) == 0
    data = json.loads(base.read_text(encoding="utf-8"))
    for r in data["results"]:
        r["passed"] = True
    base.write_text(json.dumps(data), encoding="utf-8")
    assert main(["run", EXAMPLE, "--baseline", str(base), "-q"]) == 1


def test_cli_filters_list_and_errors(tmp_path, capsys):
    assert main(["run", EXAMPLE, "--tag", "arabic", "-q"]) == 0
    assert "2/2 passed" in capsys.readouterr().out
    assert main(["list", EXAMPLE]) == 0
    assert "plc-seal-in" in capsys.readouterr().out
    assert main(["run", EXAMPLE, "--tag", "nope"]) == 2
    assert main(["run", str(tmp_path / "missing.yaml")]) == 2
    assert main(["run", EXAMPLE, "--baseline", str(tmp_path / "missing.json")]) == 2


def test_cli_claude_without_key_warns(capsys):
    assert main(["run", EXAMPLE, "--model", "claude", "--case", "plc-seal-in", "-q"]) == 0
    assert "ANTHROPIC_API_KEY is not set" in capsys.readouterr().err
