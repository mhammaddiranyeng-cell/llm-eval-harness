import json
from types import SimpleNamespace as NS

import pytest

from llm_eval.cases import EvalCase
from llm_eval.models import (MODEL, ClaudeJudge, ClaudeModel, HeuristicJudge, MockModel, content_terms,
                             resolve)


class FakeClient:
    """Stands in for ``anthropic.Anthropic()``: records calls, returns queued replies."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def reply(text, stop="end_turn"):
    return NS(content=[NS(type="text", text=text)], stop_reason=stop,
              usage=NS(input_tokens=11, output_tokens=7))


CASE = EvalCase(id="c1", prompt="What port does Modbus use?", checks=[], system="Be brief.")


def test_mock_by_id_regex_and_default():
    m = MockModel({"c1": "502", "re:modbus": "regex hit"}, default="dunno")
    assert m.complete(CASE).text == "502"
    other = EvalCase(id="c2", prompt="Explain MODBUS RTU", checks=[])
    assert m.complete(other).text == "regex hit"
    assert m.complete(EvalCase(id="c3", prompt="hello", checks=[])).text == "dunno"
    out = m.complete(CASE)
    assert out.input_tokens > 0 and out.output_tokens > 0 and out.error is None


def test_claude_model_call_shape_and_usage():
    client = FakeClient(reply("Port 502."))
    out = ClaudeModel(client=client).complete(CASE)
    assert out.text == "Port 502." and (out.input_tokens, out.output_tokens) == (11, 7)
    call = client.calls[0]
    assert call["model"] == MODEL == "claude-opus-5-5"
    assert call["system"] == "Be brief."
    assert call["messages"] == [{"role": "user", "content": CASE.prompt}]


def test_claude_model_errors_and_refusal():
    out = ClaudeModel(client=FakeClient(RuntimeError("network down"))).complete(CASE)
    assert out.text == "" and "network down" in out.error
    refused = ClaudeModel(client=FakeClient(reply("", stop="refusal"))).complete(CASE)
    assert refused.error == "refusal"


def test_claude_judge_parses_structured_score():
    client = FakeClient(reply(json.dumps({"reasoning": "Correct and complete.", "score": 5})))
    score, why = ClaudeJudge(client=client).judge("q", "a", "rubric", reference="ref")
    assert score == 1.0 and why.startswith("5/5")
    call = client.calls[0]
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert "<reference>" in call["messages"][0]["content"]


@pytest.mark.parametrize("bad", [RuntimeError("boom"), reply("not json"), reply("{}", stop="refusal")])
def test_claude_judge_falls_back_to_heuristic(bad):
    score, why = ClaudeJudge(client=FakeClient(bad)).judge("q", "int8 quantisation", "r", reference="int8 quantisation")
    assert score == 1.0 and "heuristic" in why


def test_heuristic_judge_and_terms():
    assert content_terms("The int8 model, the INT8 model!") == ["int8", "model"]
    assert "وسيط" in content_terms("يعمل عبر وسيط")
    score, why = HeuristicJudge().judge("q", "uses int8", "r", reference="int8 xnnpack")
    assert score == 0.5 and "xnnpack" in why
    assert HeuristicJudge().judge("q", "x", "a an the")[0] == 0.0


def test_resolve(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    model, judge, warnings = resolve("auto", {"c1": "x"})
    assert isinstance(model, MockModel) and isinstance(judge, HeuristicJudge) and not warnings
    model, _, warnings = resolve("claude")
    assert isinstance(model, MockModel) and "ANTHROPIC_API_KEY" in warnings[0]
    model, judge, _ = resolve("auto", client=FakeClient())
    assert isinstance(model, ClaudeModel) and isinstance(judge, ClaudeJudge)
    model, _, _ = resolve("mock", client=FakeClient())
    assert isinstance(model, MockModel)
    with pytest.raises(ValueError):
        resolve("gpt")
