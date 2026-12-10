"""Per-call token usage metrics and the per-request log line (inference.metrics,
inference.transport._post).

No vLLM: the model is scripted at the bare transport ``inference.transport._send`` —
exactly where every other suite scripts it — so ``_post`` (the slot, the
timer, the usage counters, the log line) runs for real.

  * ``call_kind`` maps every label a call site actually passes to the fixed
    kind set, and anything else to ``other`` — never a criterion name;
  * ``usage_counts`` reads vLLM's ``usage`` and never raises on a missing
    or odd one;
  * a successful request adds its tokens to the four per-kind, per-model
    counters and observes ``classifier_llm_call_seconds{kind, outcome="ok",
    model}``; a failed one observes ``outcome="error"`` and still raises;
  * one INFO line per request, retries included.
"""

from __future__ import annotations

import asyncio
import logging

import httpx
import pytest
from prometheus_client import REGISTRY

from common.chat import completion

from inference import calling, exceptions, transport
from inference import naming as inference_naming
from models.registry import get_registry
from service.log import logger


def _sample(name: str, **labels) -> float:
    """A metric sample; ``model`` defaults to the registry default — the
    model every call below goes to (none passes one)."""
    labels.setdefault("model", get_registry().default_id)
    return REGISTRY.get_sample_value(name, labels) or 0.0


def _response(content: str = '{"score": 9}', usage=None) -> dict:
    data = {"choices": [{"message": {"content": content}}]}
    if usage is not None:
        data["usage"] = usage
    return data


FULL_USAGE = {
    "prompt_tokens": 1200,
    "completion_tokens": 300,
    "total_tokens": 1500,
    "prompt_tokens_details": {"cached_tokens": 1024, "multimodal_tokens": {"image": 800}},
    "completion_tokens_details": {"reasoning_tokens": 250},
}


# ── call_kind ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("label, kind", [
    ("score/has solar panels", "score"),
    ("score/has solar panels/ref1", "score"),
    ("bbox/has solar panels#2", "ask"),
    ("refine/has solar panels#1", "refine"),
    ("verify/has solar panels#3", "verify"),
    ("reference/select#4", "select"),
    ("reference/describe", "describe"),
    ("answer/what kind of page", "answer"),          # a typed answer's reasoned call
    ("escalate_answer/what kind of page", "escalate_answer"),
    ("score/answer/x", "score"),                     # a rating criterion named "answer/x"
    ("refine/marks/has solar panels#1", "refine"),
    # The box loop under options.boxes.mode "fast" (ZT-603 phase 4).
    ("bbox_fast/has solar panels#1", "fast_ask"),
    ("refine_fast/has solar panels#1", "fast_refine"),
    ("refine_marks_fast/has solar panels#1", "fast_refine"),
    ("verify_fast/has solar panels#1", "fast_verify"),
    ("verify_partial_fast/has solar panels#1", "fast_verify"),
    ("bbox/fast/x#1", "ask"),                        # a reasoned criterion named "fast/x"
    ("refine/marks/fast/x#1", "refine"),
    ("verify/fast/x#1", "verify"),
    ("", "other"),
    ("has solar panels", "other"),  # a bare criterion name is never a kind
])
def test_call_kind(label, kind):
    assert inference_naming.call_kind(label) == kind
    assert kind in inference_naming.CALL_KINDS


# ── usage_counts ───────────────────────────────────────────────────────────


def test_usage_counts_reads_every_field():
    assert completion.usage_counts({"usage": FULL_USAGE}) == {
        "prompt": 1200, "cached": 1024, "completion": 300, "reasoning": 250,
    }


@pytest.mark.parametrize("data", [
    {},
    {"usage": None},
    {"usage": "lots"},
    {"usage": {"prompt_tokens": "12", "completion_tokens": -1,
               "prompt_tokens_details": None, "completion_tokens_details": []}},
    {"usage": {"prompt_tokens": True, "prompt_tokens_details": {"cached_tokens": None}}},
    None,
    [],
])
def test_usage_counts_never_raises_on_odd_usage(data):
    assert completion.usage_counts(data) == {
        "prompt": None, "cached": None, "completion": None, "reasoning": None,
    }


def test_usage_counts_partial():
    counts = completion.usage_counts({"usage": {"prompt_tokens": 10, "completion_tokens": 0}})
    assert counts == {"prompt": 10, "cached": None, "completion": 0, "reasoning": None}


# ── _post records by kind ──────────────────────────────────────────────────


def test_a_scoring_call_records_tokens_latency_and_one_log_line(monkeypatch, caplog):
    async def send(prompt):
        return _response(usage=FULL_USAGE)

    monkeypatch.setattr(transport, "_send", send)
    before = {
        "prompt": _sample("classifier_llm_prompt_tokens_total", kind="score"),
        "cached": _sample("classifier_llm_cached_prompt_tokens_total", kind="score"),
        "completion": _sample("classifier_llm_completion_tokens_total", kind="score"),
        "reasoning": _sample("classifier_llm_reasoning_tokens_total", kind="score"),
        "count": _sample("classifier_llm_call_seconds_count", kind="score", outcome="ok"),
    }
    with caplog.at_level(logging.INFO, logger=logger.name):
        answer = asyncio.run(calling.call_model({}, label="score/has a house"))
    # The default model's confidence is the stated number (models.yaml
    # muse-glimmer: method stated since ZT-603 phase 5): nothing is measured,
    # so the answer is the model's JSON exactly, with none of the private keys
    # llm.confidence reads. (A logprobs entry's response without them:
    # test_confidence.py::test_missing_logprobs_fall_back_to_stated.)
    assert get_registry().default.confidence.method == "stated"
    assert answer == {"score": 9}

    assert _sample("classifier_llm_prompt_tokens_total", kind="score") - before["prompt"] == 1200
    assert _sample("classifier_llm_cached_prompt_tokens_total", kind="score") - before["cached"] == 1024
    assert (_sample("classifier_llm_completion_tokens_total", kind="score")
            - before["completion"]) == 300
    assert (_sample("classifier_llm_reasoning_tokens_total", kind="score")
            - before["reasoning"]) == 250
    assert (_sample("classifier_llm_call_seconds_count", kind="score", outcome="ok")
            - before["count"]) == 1

    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("llm call ")]
    assert len(lines) == 1
    assert "kind=score" in lines[0] and "label=score/has a house" in lines[0]
    assert f"model={get_registry().default_id}" in lines[0]
    assert "prompt=1200 cached=1024 completion=300 reasoning=250" in lines[0]


def test_no_usage_records_no_tokens_and_does_not_raise(monkeypatch):
    async def send(prompt):
        return _response('{"bbox": null}')

    monkeypatch.setattr(transport, "_send", send)
    before = _sample("classifier_llm_prompt_tokens_total", kind="ask")
    count = _sample("classifier_llm_call_seconds_count", kind="ask", outcome="ok")
    assert asyncio.run(calling.call_model_json({}, label="bbox/x#1")) == {"bbox": None}
    assert _sample("classifier_llm_prompt_tokens_total", kind="ask") == before
    assert _sample("classifier_llm_call_seconds_count", kind="ask", outcome="ok") - count == 1


def test_every_retry_is_its_own_request(monkeypatch, caplog):
    answers = iter([_response("not json", {"prompt_tokens": 5, "completion_tokens": 7}),
                    _response('{"score": 3}', {"prompt_tokens": 5, "completion_tokens": 2})])

    async def send(prompt):
        return next(answers)

    monkeypatch.setattr(transport, "_send", send)
    before = _sample("classifier_llm_completion_tokens_total", kind="verify")
    count = _sample("classifier_llm_call_seconds_count", kind="verify", outcome="ok")
    with caplog.at_level(logging.INFO, logger=logger.name):
        assert asyncio.run(calling.call_model_json({}, label="verify/x#1")) == {"score": 3}
    # The failed parse still spent tokens; both requests are counted.
    assert _sample("classifier_llm_completion_tokens_total", kind="verify") - before == 9
    assert _sample("classifier_llm_call_seconds_count", kind="verify", outcome="ok") - count == 2
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("llm call ")]
    assert [("attempt=1" in m, "attempt=2" in m) for m in lines] == [(True, False), (False, True)]


def test_an_http_error_is_observed_as_error_and_still_fails_the_call(monkeypatch):
    async def down(prompt):
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(transport, "_send", down)
    count = _sample("classifier_llm_call_seconds_count", kind="describe", outcome="error")
    with pytest.raises(exceptions.LLMCallError):
        asyncio.run(calling.call_model({}, label="reference/describe"))
    assert (_sample("classifier_llm_call_seconds_count", kind="describe", outcome="error")
            - count) == 1
