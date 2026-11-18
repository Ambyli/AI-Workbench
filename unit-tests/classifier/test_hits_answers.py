"""Hits answers on an llm criterion — ``options.answer`` ``{type: hits, pass: {min}, up_to}``
(ZT-603 phase 3b; API.md § Answers, Hits): the llm layer that reads a count.
The label answers' tests are ``test_label_answers.py``; the text criterion's hits are
``test_units.py`` / ``test_units_goldens.py``.

Pinned here (the llm layer, and — ``analysis.llm_eval``'s hits paths — end to end through
``analysis.analyze_document``):

  * **The path** — ``units.hits_need`` / ``llm.answers.hits_scheme`` over judged (min 1 / 9 /
    10, every rule pair incl. a mean) and unjudged (``up_to`` none / 5 / 9 / 10 / 50), with and
    without ``fast.prefill``: the path, the cap and the token budget; ``HitsSchemeError``'s
    sentence; the submit check (``HITS_NEEDS_PREFILL``).
  * **rate_hits** — the point is the likeliest value or "C or more" bucket (never an
    unresolved branch); censored; judged confidence from its own bands (under 50 allowed);
    unjudged; calibration on the one-digit path only; the reasons; ``HITS_DETAIL``'s keys.
  * **The reasoned validator** — ``3`` / ``3.0`` / ``"3"`` accepted, everything else retried;
    a missing confidence is ``stated_defaulted``; kind ``answer`` through ``call_model``.
  * **The prompts** — ``HITS_GOLDEN`` (reasoned) and ``FAST_HITS_GOLDEN`` (digit, number, a
    continuation body) by hash; the shared page prefix; the scaffold; ``strip_markers``.
  * **call_hits_readout** with a scripted ``_send`` — the digit path; a run-past digit under
    ``fast.min_coverage``; the number path resolving its open branches by continuations (each
    prefilled with the branch's EXACT text, ``[4`` after a ``[`` lead; call kind ``resolve``);
    a whitespace-led twin never posted; the ``min_mass`` / ``max_calls`` stops; a failed
    continuation left open; the coverage checked again over every readout read (whichever digit
    was written); a run-past digit counted by the cap; a lead token's room for the run-past check;
    the cap (``HITS_CAP_SUMMARY``, its parts each naming what moves them); the number path
    refused on a model without ``fast.prefill``.
  * **combine** — a hits level's ``detail.answer`` by text hits' formulas (sum / mean / any).
  * **End to end** — fast judged / unjudged digit (``up_to`` 9 → the one-digit path), the number
    path's continuations (kind ``resolve`` in ``llm_calls`` and the metric; ``up_to`` 10 → "10+"),
    a run-past digit and the cap → a fast unit error, a registry that lost ``fast.prefill`` →
    ``READOUT_SCHEME_CHANGED``, reasoned (kind ``answer``), adaptive (stands / escalates on
    confidence, run-past and cap / keeps the readout when the escalation fails), a fast ``sum``
    over two documents. Every aggregate rule judged and unjudged at both levels against the
    published schema: ``test_api_schemas.py`` (``llm-hits``).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
from fractions import Fraction

import httpx
import pytest
import yaml
from prometheus_client import REGISTRY

import config
import units
from common.logprobs import NumberReadout, OpenMass
from llm import answers as llm_answers
from llm import client as llm_client
from llm import models as llm_models
from llm.answers import HitsScheme, HitsSchemeError, hits_scheme, rate_hits, resolve
from llm.models import load_registry, parse_registry
from llm.prompts import HITS_SCAFFOLD, build_llm_prompt
from llm.validate import hits_validator


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _model_entry(served: str, **over) -> dict:
    entry = {
        "description": f"test model {served}", "url": f"http://{served}:8000/v1/chat/completions",
        "served_name": served, "vision": True, "max_images_per_prompt": 3,
        "reasoning": {"style": "none"},
        "max_tokens": {"score": 100, "box": 50, "select": 60, "describe": 70},
        "timeout_s": 5, "max_concurrent": 3, "text_char_budget": 1000,
    }
    entry.update(over)
    return entry


QUICK = {"chat_template_kwargs": {"enable_thinking": False}, "top_logprobs": 20}
HITS_REGISTRY = {
    "default": "pf",
    "models": {
        # The number path (fast.prefill, its defaults).
        "pf": _model_entry("pf", confidence={"method": "logprobs"}, fast={**QUICK, "prefill": {}}),
        # The one-digit path only (no fast.prefill).
        "dg": _model_entry("dg", confidence={"method": "logprobs"}, fast=QUICK),
        # A small resolution budget.
        "tight": _model_entry("tight", fast={**QUICK, "prefill": {"max_calls": 2}}),
    },
}


@pytest.fixture
def registry():
    reg = parse_registry(HITS_REGISTRY, env={})
    previous = llm_models.use_registry(reg)
    yield reg
    llm_models.use_registry(previous)


@pytest.fixture
def checked_in():
    reg = load_registry()
    previous = llm_models.use_registry(reg)
    yield reg
    llm_models.use_registry(previous)


@pytest.fixture
def with_prefill():
    """The checked-in models.yaml, whose qwen3.8-solo carries ``fast.prefill: {}`` (its box
    probe passed; qwen3.5-4b's failed, so it has none)."""
    reg = load_registry()
    assert reg.prefill_ids() == ["qwen3.8-solo"]
    previous = llm_models.use_registry(reg)
    yield reg
    llm_models.use_registry(previous)


def _without_prefill(model_id: str):
    """``model_id``'s checked-in entry with its ``fast.prefill`` taken away — the one-digit path
    on a vision entry (the first readout's body never reads the block, so its bytes are the
    same as with it)."""
    data = yaml.safe_load(llm_models.DEFAULT_PATH.read_text(encoding="utf-8"))
    data["models"][model_id]["fast"].pop("prefill", None)
    return parse_registry(data, path=llm_models.DEFAULT_PATH).get(model_id)


def _resolved(answer, judged=True) -> dict:
    return resolve(answer, judged, criterion_type="llm")


SUMS = {"pages": "sum", "documents": "sum"}


def _nr(values, *, bucket=0.0, cap=None, unresolved=(), steps=1, tokens=2, unlisted=0.0) -> NumberReadout:
    """A closed number readout, its totals computed as ``NumberTree.close`` does."""
    um = sum(u.mass for u in unresolved)
    coverage = min(1.0, sum(values.values()) + bucket + um)
    return NumberReadout(values=dict(values), bucket=bucket, cap=cap, unresolved=tuple(unresolved),
                         unresolved_mass=um, coverage=coverage, run_past=0.0, unlisted_bound=unlisted,
                         unseen_bound=min(1.0, um + unlisted), steps=steps, first_token="x", lead="",
                         sampled=None, tokens=tokens)


DIGIT = HitsScheme(kind="digit", cap=config.HITS_DIGIT_TOP, max_tokens=config.HITS_DIGIT_MAX_TOKENS, need=3)


# ===========================================================================
# The path: hits_need and hits_scheme
# ===========================================================================


@pytest.mark.parametrize("answer, judged, aggregate, need", [
    ({"type": "hits"}, True, SUMS, config.HITS_DEFAULT_PASS_MIN),
    ({"type": "hits", "pass": {"min": 9}}, True, {"pages": "any", "documents": "worst"}, 9),
    ({"type": "hits", "pass": {"min": 10}}, True, {"pages": "all", "documents": "sum"}, 10),
    ({"type": "hits", "pass": {"min": 3}}, True, {"pages": "mean", "documents": "sum"}, None),
    ({"type": "hits", "pass": {"min": 3}}, True, {"pages": "sum", "documents": "mean"}, None),
    ({"type": "hits"}, False, SUMS, None),
    ({"type": "hits", "up_to": 5}, False, SUMS, 5),
    ({"type": "hits", "up_to": 9}, False, {"pages": "mean", "documents": "mean"}, 9),
    ({"type": "hits", "up_to": 10}, False, SUMS, 10),
    ({"type": "hits", "up_to": 50}, False, SUMS, 50),
])
def test_the_need(answer, judged, aggregate, need):
    resolved = _resolved(answer, judged)
    assert units.hits_need(resolved, aggregate, judged) == need


@pytest.mark.parametrize("answer, judged, aggregate, digit, reason", [
    # (the one-digit path without fast.prefill?, else HitsSchemeError's reason)
    ({"type": "hits"}, True, SUMS, True, None),
    ({"type": "hits", "pass": {"min": 9}}, True, {"pages": "any", "documents": "all"}, True, None),
    ({"type": "hits", "pass": {"min": 10}}, True, SUMS, False, "judged"),
    ({"type": "hits", "pass": {"min": 1}}, True, {"pages": "mean", "documents": "sum"}, False, "mean"),
    ({"type": "hits"}, False, SUMS, False, "unjudged"),
    ({"type": "hits", "up_to": 5}, False, SUMS, True, None),
    ({"type": "hits", "up_to": 9}, False, SUMS, True, None),
    ({"type": "hits", "up_to": 10}, False, SUMS, False, "up_to"),
    ({"type": "hits", "up_to": 50}, False, SUMS, False, "up_to"),
])
def test_the_path_and_the_cap(registry, answer, judged, aggregate, digit, reason):
    resolved = _resolved(answer, judged)
    need = units.hits_need(resolved, aggregate, judged)
    # With fast.prefill: ALWAYS the number path, its "C or more" bucket at the need.
    for model_id in ("pf", "tight"):
        scheme = hits_scheme(resolved, aggregate, judged, registry.get(model_id).fast)
        assert scheme == HitsScheme(kind="number", cap=need, max_tokens=config.HITS_NUMBER_MAX_TOKENS, need=need)
    fast = registry.get("dg").fast
    if digit:
        assert hits_scheme(resolved, aggregate, judged, fast) == HitsScheme(
            kind="digit", cap=config.HITS_DIGIT_TOP, max_tokens=config.HITS_DIGIT_MAX_TOKENS, need=need)
    else:
        with pytest.raises(HitsSchemeError) as info:
            hits_scheme(resolved, aggregate, judged, fast)
        assert (info.value.need, info.value.reason) == (need, reason)


def test_the_budgets_spell_out_config():
    assert config.HITS_DIGIT_TOP == 9
    assert config.HITS_READOUT_MAX_DIGITS == len(str(config.HITS_CAP))
    assert config.HITS_NUMBER_MAX_TOKENS == config.HITS_READOUT_MAX_DIGITS + 2 * config.FAST_CODES_EXTRA_TOKENS


def test_the_scheme_error_sentence():
    err = HitsSchemeError(10, "judged")
    assert err.message("q", "dg", ["pf", "tight"]) == config.HITS_NEEDS_PREFILL.format(
        name="q", need="every count under pass.min 10", ids=["pf", "tight"], model="dg",
        accepts=config.ANSWER_ACCEPTS["hits"])
    assert "(GET /models: none)" in HitsSchemeError(None, "mean").message("q", "dg", [])
    assert "every count exactly (a mean level)" in HitsSchemeError(None, "mean").message("q", "dg", [])
    assert "the count exactly (score: false, no up_to)" in HitsSchemeError(None, "unjudged").message("q", "x", [])
    assert "every count under up_to 50" in HitsSchemeError(50, "up_to").message("q", "x", [])
    with pytest.raises(ValueError, match="unknown hits need"):
        HitsSchemeError(3, "censored")


# ── at submit (api/schemas.check_model_rules) ──────────────────────────────

from api.schemas import AssessRequest, validation_message  # noqa: E402
from pydantic import ValidationError  # noqa: E402

TXT_DOC = {"type": "text", "data": "Total due $5"}


def _hits_criterion(answer, *, score=True, model="qwen3.8-solo", mode="fast", **options) -> dict:
    return {"name": "q", "score": score, "options": {"model": model, "mode": mode, "answer": answer, **options}}


def _request_error(*criteria) -> str:
    with pytest.raises(ValidationError) as info:
        AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": list(criteria)})
    return validation_message(info.value)


@pytest.mark.parametrize("mode", ["fast", "adaptive"])
def test_the_number_path_without_prefill_is_a_400_at_submit(checked_in, mode):
    assert "qwen3.5-4b" not in checked_in.prefill_ids()       # its box probe failed
    message = _request_error(_hits_criterion({"type": "hits", "pass": {"min": 10}}, mode=mode,
                                             model="qwen3.5-4b"))
    assert config.HITS_NEEDS_PREFILL.format(
        name="q", need="every count under pass.min 10", ids=["qwen3.8-solo"], model="qwen3.5-4b",
        accepts=config.ANSWER_ACCEPTS["hits"]) in message
    mean = _request_error(_hits_criterion({"type": "hits", "pass": {"min": 2}}, mode=mode,
                                          model="qwen3.5-4b", aggregate={"pages": "mean"}))
    assert "every count exactly (a mean level)" in mean
    unjudged = _request_error(_hits_criterion({"type": "hits", "up_to": 12}, score=False, mode=mode,
                                              model="qwen3.5-4b"))
    assert "every count under up_to 12" in unjudged
    # What fits one digit (on the model without prefill), and every reasoned count, is accepted.
    AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _hits_criterion({"type": "hits", "pass": {"min": 9}}, mode=mode, model="qwen3.5-4b"),
        {**_hits_criterion({"type": "hits", "up_to": 9}, score=False, mode=mode, model="qwen3.5-4b"), "name": "u"},
        {**_hits_criterion({"type": "hits", "pass": {"min": 10}}, mode="reasoned"), "name": "r"}]})


def test_a_prefill_model_takes_the_number_path_at_submit(with_prefill):
    assert with_prefill.prefill_ids() == ["qwen3.8-solo"]
    AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _hits_criterion({"type": "hits", "pass": {"min": 10}}),
        {**_hits_criterion({"type": "hits"}, score=False), "name": "u"}]})
    message = _request_error(_hits_criterion({"type": "hits", "pass": {"min": 10}}, model="qwen3.5-4b"))
    assert "(GET /models: ['qwen3.8-solo'])" in message and "model 'qwen3.5-4b' has none" in message


# ===========================================================================
# rate_hits
# ===========================================================================


def test_a_judged_digit_readout():
    resolved = _resolved({"type": "hits", "pass": {"min": 3}})
    rated = rate_hits(_nr({3: 0.8, 2: 0.15, 4: 0.05}, cap=9), DIGIT, resolved, judged=True)
    assert (rated["score"], rated["verdict"], rated["count"]) == (config.SCORE_HI, "PASS", 3)
    assert rated["confidence"] == rated["signal"] == 85                    # P(count >= 3)
    assert rated["reason"] == "Fast readout (no reasoning): 3 0.8000, 2 0.1500, 4 0.0500; P(count >= 3) 0.8500."
    unit = rated["unit"]
    assert (unit.type, unit.point, unit.censored) == ("hits", 3, False)
    assert units.bands(unit, {"min": 3})["PASS"] == pytest.approx(0.85)
    assert rated["detail"] == {
        "type": "hits", "count": 3, "censored": False, "confidence": 85, "source": "readout",
        "calibrated": False, "coverage": 1.0, "unseen_bound": 0.0, "unresolved_mass": 0.0,
        "readout": "digit", "calls": 1, "tokens": 2, "stated_defaulted": None}
    assert list(rated["detail"]) == list(llm_answers.HITS_DETAIL)


def test_a_judged_confidence_may_be_under_half():
    # The likeliest count FAILs, but only 45% of its own mass is on the FAIL side.
    resolved = _resolved({"type": "hits", "pass": {"min": 3}})
    rated = rate_hits(_nr({2: 0.45, 3: 0.3, 4: 0.25}, cap=9), DIGIT, resolved, judged=True)
    assert (rated["verdict"], rated["count"], rated["confidence"]) == ("FAIL", 2, 45)
    assert rated["score"] == config.SCORE_LO
    assert rated["reason"].endswith("; P(count >= 3) 0.5500.")


def test_the_nine_or_more_bucket_is_censored():
    resolved = _resolved({"type": "hits", "pass": {"min": 9}})
    rated = rate_hits(_nr({8: 0.2}, bucket=0.8, cap=9), DIGIT, resolved, judged=True)
    assert (rated["count"], rated["verdict"], rated["confidence"]) == (9, "PASS", 80)
    assert rated["detail"]["censored"] is True and rated["unit"].censored is True
    assert rated["reason"] == "Fast readout (no reasoning): 9+ 0.8000, 8 0.2000; P(count >= 9) 0.8000."


def test_an_unjudged_readout_reports_the_count_and_its_own_bucket():
    resolved = _resolved({"type": "hits", "up_to": 5}, judged=False)
    rated = rate_hits(_nr({1: 0.2, 2: 0.7}, bucket=0.1, cap=9), DIGIT, resolved, judged=False)
    assert (rated["score"], rated["verdict"], rated["count"], rated["confidence"]) == (None, None, 2, 70)
    assert rated["reason"] == "Fast readout (no reasoning): 2 0.7000, 1 0.2000, 9+ 0.1000."
    assert units.bands(rated["unit"], None) is None


def test_an_unresolved_branch_is_never_the_point():
    # The number path, no cap: 0.45 left on the open branch "4" (4, 40-something, …).
    scheme = HitsScheme(kind="number", cap=None, max_tokens=config.HITS_NUMBER_MAX_TOKENS, need=None)
    readout = _nr({1: 0.3, 12: 0.25}, unresolved=(OpenMass(text="4", lo=4, mass=0.45, resolvable=False),),
                  steps=3, tokens=5)
    rated = rate_hits(readout, scheme, _resolved({"type": "hits"}, judged=False), judged=False)
    assert (rated["count"], rated["confidence"], rated["detail"]["censored"]) == (1, 30, False)
    assert rated["detail"]["unresolved_mass"] == 0.45 and rated["detail"]["unseen_bound"] == 0.45
    assert (rated["detail"]["readout"], rated["detail"]["calls"], rated["detail"]["tokens"]) == ("number", 3, 5)
    assert rated["reason"] == "Fast readout (no reasoning): 4+ 0.4500, 1 0.3000, 12 0.2500."
    # Judged at min 3: the open branch is certainly >= 3 — on the PASS side, yet never the point.
    judged = rate_hits(readout, scheme, _resolved({"type": "hits", "pass": {"min": 3}}), judged=True)
    assert (judged["count"], judged["verdict"], judged["confidence"]) == (1, "FAIL", 30)


def test_a_capped_number_reads_its_bucket():
    # Judged min 10 on the number path: "10 or more" is ONE bucket, exact for the verdict.
    scheme = HitsScheme(kind="number", cap=10, max_tokens=config.HITS_NUMBER_MAX_TOKENS, need=10)
    rated = rate_hits(_nr({1: 0.18, 2: 0.36}, bucket=0.46, cap=10, steps=2), scheme,
                      _resolved({"type": "hits", "pass": {"min": 10}}), judged=True)
    assert (rated["count"], rated["verdict"], rated["confidence"]) == (10, "PASS", 46)
    assert rated["detail"]["censored"] is True and rated["detail"]["calls"] == 2


def test_calibration_on_the_digit_path_only():
    resolved = _resolved({"type": "hits", "pass": {"min": 3}})
    readout = _nr({3: 0.8, 2: 0.15, 4: 0.05}, cap=9)
    cal = llm_models.FastCalibration(temperature=2.0)
    rated = rate_hits(readout, DIGIT, resolved, judged=True, calibration=cal)
    root = {d: math.sqrt(p) for d, p in {3: 0.8, 2: 0.15, 4: 0.05}.items()}
    z = sum(root.values())
    assert rated["detail"]["calibrated"] is True
    assert rated["confidence"] == round(100 * (root[3] + root[4]) / z)
    assert rated["count"] == 3
    # The bucket digit stays the bucket after scaling.
    nine = rate_hits(_nr({8: 0.3}, bucket=0.7, cap=9), DIGIT, _resolved({"type": "hits", "pass": {"min": 9}}),
                     judged=True, calibration=cal)
    assert nine["detail"]["censored"] is True and nine["count"] == 9
    number = HitsScheme(kind="number", cap=3, max_tokens=config.HITS_NUMBER_MAX_TOKENS, need=3)
    plain = rate_hits(_nr({2: 0.15}, bucket=0.85, cap=3), number, resolved, judged=True, calibration=cal)
    assert plain["detail"]["calibrated"] is False and plain["confidence"] == 85


def test_an_empty_readout_is_refused():
    with pytest.raises(ValueError, match="no mass"):
        rate_hits(_nr({}), DIGIT, _resolved({"type": "hits"}), judged=True)


# ===========================================================================
# The reasoned validator, the stated detail and unit
# ===========================================================================


@pytest.mark.parametrize("count, read", [(3, 3), (3.0, 3), ("3", 3), (" 12 ", 12), (0, 0), ("0", 0)])
def test_a_whole_number_is_read(count, read):
    parsed = hits_validator("q", _resolved({"type": "hits", "pass": {"min": 3}}), True)(
        {"count": count, "confidence": 70, "reason": "three stamps"})
    assert parsed == {"score": config.SCORE_HI if read >= 3 else config.SCORE_LO,
                      "verdict": "PASS" if read >= 3 else "FAIL", "confidence": 70,
                      "reason": "three stamps", "stated_defaulted": False, "count": read}


@pytest.mark.parametrize("raw", [
    {"count": -1}, {"count": 2.5}, {"count": True}, {"count": None}, {"count": [3]}, {"count": "three"},
    {"count": {"n": 3}}, {"count": float("inf")}, {"count": float("nan")}, {"count": "-1"}, {"count": "３"},
    {"answer": 3}, [3], "3",
])
def test_anything_else_is_a_retry(raw):
    with pytest.raises(ValueError):
        hits_validator("q", _resolved({"type": "hits"}), True)(raw)


def test_a_missing_confidence_is_defaulted_and_unjudged_has_no_verdict():
    judged = hits_validator("q", _resolved({"type": "hits", "pass": {"min": 2}}), True)({"count": 1})
    assert judged["stated_defaulted"] is True and judged["confidence"] == config.STATED_CONFIDENCE_DEFAULT
    assert (judged["verdict"], judged["reason"]) == ("FAIL", "")
    unjudged = hits_validator("q", _resolved({"type": "hits"}, judged=False), False)(
        {"count": 4, "confidence": 140, "reason": 7})
    assert (unjudged["score"], unjudged["verdict"], unjudged["count"]) == (None, None, 4)
    assert (unjudged["confidence"], unjudged["reason"]) == (100, "7")


def test_the_stated_detail_and_unit():
    parsed = {"score": config.SCORE_HI, "verdict": "PASS", "confidence": 60, "reason": "r",
              "stated_defaulted": True, "count": 4}
    detail = llm_answers.stated_hits_detail(parsed, _resolved({"type": "hits"}), True)
    assert detail == {"type": "hits", "count": 4, "censored": False, "confidence": 60, "source": "stated",
                      "calibrated": False, "coverage": None, "unseen_bound": None, "unresolved_mass": None,
                      "readout": None, "calls": None, "tokens": None, "stated_defaulted": True}
    assert list(detail) == list(llm_answers.HITS_DETAIL)
    unit = llm_answers.stated_hits_unit(parsed)
    assert (unit.type, unit.point, unit.censored) == ("hits", 4, False)
    assert units.bands(unit, {"min": 4}) == {"PASS": 1.0, "FAIL": 0.0, "unsettled": 0.0}


def test_the_declared_keys():
    nullable = {k for k, f in llm_answers.HITS_DETAIL.items() if f.nullable}
    assert nullable == {"coverage", "unseen_bound", "unresolved_mass", "readout", "calls", "tokens",
                        "stated_defaulted"}
    assert list(llm_answers.HITS_DETAIL)[0] == "type"


class _Script:
    """A scripted ``_send`` (the transport under ``_post``: the model's limit, the call kind and
    the metrics stay real): ``make(prompt)`` per call."""

    def __init__(self, make):
        self.make = make
        self.calls: list[dict] = []

    async def __call__(self, prompt):
        self.calls.append(prompt)
        await asyncio.sleep(0.002)
        return self.make(prompt)


def _json_reply(body: dict) -> dict:
    return {"choices": [{"message": {"content": json.dumps(body)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 10}}


def test_a_reasoned_count_is_one_answer_call(registry, monkeypatch):
    spec = registry.get("dg")
    script = _Script(lambda p: _json_reply({"count": "3", "confidence": 75, "reason": "three"}))
    monkeypatch.setattr(llm_client, "_send", script)
    resolved = _resolved({"type": "hits", "pass": {"min": 2}})
    out = asyncio.run(llm_client.call_model(
        spec.body([{"role": "user", "content": "q"}], "answer"), label="answer/q",
        validator=hits_validator("q", resolved, True), model=spec))
    assert len(script.calls) == 1 and out["count"] == 3 and out["verdict"] == "PASS"
    assert "logprobs" not in script.calls[0] and script.calls[0]["response_format"] == {"type": "json_object"}


def test_a_count_in_words_is_retried_then_unparsed(registry, monkeypatch):
    spec = registry.get("dg")
    script = _Script(lambda p: _json_reply({"count": "three", "confidence": 90}))
    monkeypatch.setattr(llm_client, "_send", script)
    with pytest.raises(llm_client.AnswerUnparsed):
        asyncio.run(llm_client.call_model(
            spec.body([{"role": "user", "content": "q"}], "answer"), label="escalate_answer/q",
            validator=hits_validator("q", _resolved({"type": "hits"}), True), model=spec))
    assert len(script.calls) == config.MAX_LLM_RETRIES


# ===========================================================================
# The prompts
# ===========================================================================


def _hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _text(prompt: dict) -> str:
    return prompt["messages"][1]["content"][-1]["text"]


H_JUDGED = {"type": "hits", "pass": {"min": 3}}
H_UNJUDGED = {"type": "hits", "up_to": 5}
IMG = ("ZmFrZQ==", "How many signatures are on the page?")
PDF = ("ZmFrZQ==", "How many meters are listed?", "auto", "Meter 1 … Meter 2 … Total due $5")

# sha256 of json.dumps(build_llm_prompt(..., answer=<resolved>), sort_keys=True,
# ensure_ascii=False) on the checked-in models.yaml, pinned when phase 3b added the hits
# prompts. The wording is config.py § Prompt wording, "Hits answers" (HITS_HEADING,
# HITS_INSTRUCTION, FAST_HITS_INSTRUCTION) and llm/prompts.py HITS_SCAFFOLD; regenerate on
# purpose, and say so.
HITS_GOLDEN = [
    ("muse-glimmer", IMG, {}, H_JUDGED, True, "83312c49ecf0e15ae1b25d49e6c1bdcfd8332a6106f2eaca34e29b76c5a66c9c"),
    ("qwen3.8-solo", PDF, {"document_kind": "pdf"}, H_UNJUDGED, False, "b3d13ed841fdbd4c1951b4586c2f9c5c98c87a5bffec4ca42c20f3694d1b7c2e"),
    # A text-only entry on a page with an image: SCORING_ANSWER_TEXT_ONLY_SENTENCE.
    ("qwen3.5-4b", PDF, {"document_kind": "pdf"}, H_JUDGED, True, "aee71d36120f598c3aaddd0c62dd9a04dddf55a159e5b1b2fba30842403def26"),
]
# The fast readouts: the one digit (an image page; a text-only entry — max_tokens
# HITS_DIGIT_MAX_TOKENS, 3), the number (qwen3.8-solo, which has fast.prefill), and a
# continuation body (the number prompt plus "[4").
FAST_HITS_GOLDEN = [
    ("qwen3.8-solo", IMG, {}, H_JUDGED, True, "digit", None, "4164c509548c590263e0dfd5fc62b9b21366736b40aa3d8ff7a2fe552b616272"),
    ("qwen3.5-4b", PDF, {"document_kind": "pdf"}, H_UNJUDGED, False, "digit", None, "1889fc0cce961776fb7fbe6b26f22e26b71a027c37fccd37dc344606d6746296"),
    ("qwen3.8-solo", PDF, {"document_kind": "pdf"}, {"type": "hits", "pass": {"min": 12}}, True, "number", None,
     "b4c79d420856d1f5555ba5f606a89590a1c3c9a6472531672ddb2fd6d92befc7"),
    ("qwen3.8-solo", PDF, {"document_kind": "pdf"}, {"type": "hits", "pass": {"min": 12}}, True, "number", "[4",
     "1824a45bf1ba2a6ecdf58b0eb15e7f79ddd0947dcf08719f641892aff79c4b57"),
]


@pytest.mark.parametrize("model_id, args, kwargs, answer, judged, digest", HITS_GOLDEN)
def test_the_reasoned_hits_prompt_is_pinned(checked_in, model_id, args, kwargs, answer, judged, digest):
    prompt = build_llm_prompt(*args, **kwargs, model=checked_in.get(model_id), answer=_resolved(answer, judged))
    assert _hash(prompt) == digest


@pytest.mark.parametrize("model_id, args, kwargs, answer, judged, kind, prefill, digest", FAST_HITS_GOLDEN)
def test_the_fast_hits_prompt_is_pinned(with_prefill, model_id, args, kwargs, answer, judged, kind, prefill,
                                        digest):
    spec = with_prefill.get(model_id)
    resolved = _resolved(answer, judged)
    if kind == "digit":
        # The one-digit path needs an entry without fast.prefill: qwen3.5-4b has none (its box
        # probe failed); qwen3.8-solo's is taken away (the prompt bytes do not depend on it).
        fast = _without_prefill(model_id).fast if model_id == "qwen3.8-solo" else spec.fast
    else:
        fast = spec.fast
    scheme = hits_scheme(resolved, SUMS, judged, fast)
    assert scheme.kind == kind
    prompt = build_llm_prompt(*args, **kwargs, model=spec, style="fast", answer=resolved, scheme=scheme)
    assert prompt["max_tokens"] == scheme.max_tokens
    if prefill is not None:
        prompt = spec.prefill_body(prompt["messages"], prefill, max_tokens=5)
    assert _hash(prompt) == digest


def test_a_hits_prompt_shares_the_page_prefix(with_prefill):
    spec = with_prefill.get("qwen3.8-solo")
    resolved = _resolved(H_JUDGED)
    rating = build_llm_prompt(*PDF, document_kind="pdf", model=spec)
    hits = build_llm_prompt(*PDF, document_kind="pdf", model=spec, answer=resolved)
    assert hits["messages"][0] == rating["messages"][0]                             # the system prompt
    assert hits["messages"][1]["content"][0] == rating["messages"][1]["content"][0]  # the image
    prefix = "\n\n".join(_text(rating).split("\n\n")[:2])                           # context + text block
    assert "DOCUMENT TEXT" in prefix
    text = _text(hits)
    assert text.startswith(prefix)
    assert text.index("CRITERION:") < text.index(config.HITS_HEADING) < text.index(config.HITS_INSTRUCTION)
    assert text.endswith(json.dumps(HITS_SCAFFOLD, indent=2))
    assert list(HITS_SCAFFOLD) == ["count", "confidence", "reason"]
    assert hits["max_tokens"] == spec.max_tokens["score"] and "logprobs" not in hits
    assert hits["response_format"] == {"type": "json_object"}
    # The reasoned prompt states no cap: judged or not, any pass, the same bytes.
    assert build_llm_prompt(*PDF, document_kind="pdf", model=spec, answer=_resolved(H_UNJUDGED, False)) == hits
    # Fast: the same prefix; one digit under FAST_SYSTEM_LINE, the number under FAST_CODES_SYSTEM_LINE.
    rating_fast = build_llm_prompt(*PDF, document_kind="pdf", model=spec, style="fast")
    for answer, kind, line in ((H_JUDGED, "digit", config.FAST_SYSTEM_LINE),
                               ({"type": "hits", "pass": {"min": 12}}, "number", config.FAST_CODES_SYSTEM_LINE)):
        resolved = _resolved(answer)
        scheme = (hits_scheme(resolved, SUMS, True, _without_prefill("qwen3.8-solo").fast) if kind == "digit"
                  else hits_scheme(resolved, SUMS, True, spec.fast))
        fast = build_llm_prompt(*PDF, document_kind="pdf", model=spec, style="fast", answer=resolved, scheme=scheme)
        assert fast["messages"][0]["content"].endswith(line)
        assert fast["messages"][1]["content"][0] == rating_fast["messages"][1]["content"][0]
        assert _text(fast).startswith("\n\n".join(_text(rating_fast).split("\n\n")[:2]))
        assert _text(fast).endswith(f"{config.HITS_HEADING}\n\n{config.FAST_HITS_INSTRUCTION[kind]}")
        assert fast["max_tokens"] == scheme.max_tokens and fast["logprobs"] is True


def test_a_continuation_body_is_the_readout_plus_the_prefill(with_prefill):
    spec = with_prefill.get("qwen3.8-solo")
    resolved = _resolved({"type": "hits", "pass": {"min": 12}})
    scheme = hits_scheme(resolved, SUMS, True, spec.fast)
    first = build_llm_prompt(*PDF, document_kind="pdf", model=spec, style="fast", answer=resolved, scheme=scheme)
    body = spec.prefill_body(first["messages"], "[4", max_tokens=5)
    assert body["messages"][:-1] == first["messages"]                              # the prefix, byte for byte
    assert body["messages"][-1] == {"role": "assistant", "content": "[4"}          # the prefill last
    for key, value in config.FAST_PREFILL_DEFAULT_BODY.items():
        assert body[key] == value
    assert list(body)[-1] == "chat_template_kwargs" and body["max_tokens"] == 5
    assert {k: v for k, v in body.items() if k not in ("messages", "max_tokens", *config.FAST_PREFILL_DEFAULT_BODY)} \
        == {k: v for k, v in first.items() if k not in ("messages", "max_tokens")}
    for bad in ("", " 4", "\n4"):
        with pytest.raises(ValueError, match="must not be empty or start with whitespace"):
            spec.prefill_body(first["messages"], bad, max_tokens=5)
    with pytest.raises(ValueError, match="no fast.prefill"):
        _without_prefill("qwen3.8-solo").prefill_body(first["messages"], "4", max_tokens=5)


def test_strip_markers_leave_a_fast_hits_prompt_only(checked_in):
    spec = checked_in.get("qwen3.8-solo")
    resolved = _resolved(H_JUDGED)
    scheme = hits_scheme(resolved, SUMS, True, spec.fast)
    fast = _text(build_llm_prompt("ZmFrZQ==", "<|think_low|>stamps", model=spec, style="fast", answer=resolved,
                                  scheme=scheme))
    assert "CRITERION: stamps" in fast and "<|think" not in fast
    assert "<|think_low|>stamps" in _text(build_llm_prompt("ZmFrZQ==", "<|think_low|>stamps", model=spec,
                                                           answer=resolved))


def test_the_hits_prompt_refusals(checked_in):
    from llm.prompts import ReferenceExample

    spec = checked_in.get("qwen3.8-solo")
    example = ReferenceExample("x", "PASS", 9, "", "ZmFrZQ==")
    with pytest.raises(ValueError, match="never reference-guided"):
        build_llm_prompt(*IMG, model=spec, answer=_resolved(H_JUDGED), references=[example])
    with pytest.raises(ValueError, match="needs its readout scheme"):
        build_llm_prompt(*IMG, model=spec, style="fast", answer=_resolved(H_JUDGED))
    with pytest.raises(ValueError, match="needs its readout scheme"):
        build_llm_prompt(*IMG, model=spec, style="fast", answer=_resolved(H_JUDGED),
                         scheme=llm_answers.readout_scheme(_resolved({"type": "label", "kind": "yesno"}), spec.fast))


# ===========================================================================
# call_hits_readout — a scripted _send answering each stream from a tree
# ===========================================================================


def _stream(*positions: list[tuple[str, float]]) -> dict:
    """A greedy readout over several positions: each ``[(token, p)]``, the first one written."""
    content = [{"token": top[0][0], "logprob": math.log(top[0][1]),
                "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in top]}
               for top in positions]
    return {"choices": [{"message": {"content": "".join(e["token"] for e in content)},
                         "finish_reason": "stop", "logprobs": {"content": content}}],
            "usage": {"prompt_tokens": 900, "completion_tokens": len(content)}}


END = "<|im_end|>"


class _Tree:
    """Answers the first readout with ``tree[""]`` and a continuation (its final assistant
    message, the prefill) with ``tree[<prefill>]``; a value that is an exception is raised."""

    def __init__(self, tree: dict):
        self.tree = tree
        self.prefills: list[str] = []
        self.calls: list[dict] = []

    async def __call__(self, prompt):
        self.calls.append(prompt)
        await asyncio.sleep(0.001)
        last = prompt["messages"][-1]
        key = last["content"] if last["role"] == "assistant" else ""
        if key:
            self.prefills.append(key)
        got = self.tree[key]
        if isinstance(got, BaseException):
            raise got
        return got


def _first_prompt(spec, scheme) -> dict:
    return spec.fast_body([{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
                          max_tokens=scheme.max_tokens)


def _seconds(kind: str, model: str, outcome: str = "ok") -> float:
    return REGISTRY.get_sample_value("classifier_llm_call_seconds_count",
                                     {"kind": kind, "outcome": outcome, "model": model}) or 0.0


def _incomplete(model: str, reason: str) -> float:
    return llm_client.readout_incomplete.labels(model=model, kind="fast", reason=reason)._value.get()


def _run(spec, scheme, tree, monkeypatch, label="fast/q") -> tuple:
    """``tree``: a dict (a new ``_Tree``) or a ``_Tree`` the caller keeps."""
    send = tree if isinstance(tree, _Tree) else _Tree(tree)
    monkeypatch.setattr(llm_client, "_send", send)
    readout = asyncio.run(llm_client.call_readout(_first_prompt(spec, scheme), label=label, model=spec, hits=scheme))
    return readout, send


def test_the_resolve_call_kind():
    assert llm_client.call_kind("resolve/q#1") == "resolve"
    assert "resolve" in llm_client.CALL_KINDS
    assert "resolve" not in llm_client._SCORING_KINDS


def test_a_digit_readout(registry, monkeypatch):
    spec = registry.get("dg")
    resolved = _resolved({"type": "hits", "pass": {"min": 3}})
    scheme = hits_scheme(resolved, SUMS, True, spec.fast)
    readout, send = _run(spec, scheme, {"": _stream([("3", 0.8), ("2", 0.15), ("4", 0.05)], [(END, 1.0)])},
                         monkeypatch)
    # The digit, with a lead token's and the run-past position's room (1 + 2 x FAST_CODES_EXTRA_TOKENS).
    assert len(send.calls) == 1 and send.calls[0]["max_tokens"] == 3 and not send.prefills
    assert readout.values == pytest.approx({3: 0.8, 2: 0.15, 4: 0.05})
    assert (readout.cap, readout.steps, readout.unresolved_mass) == (9, 1, 0.0)
    rated = rate_hits(readout, scheme, resolved, judged=True)
    assert (rated["count"], rated["verdict"], rated["confidence"]) == (3, "PASS", 85)
    assert rated["detail"]["readout"] == "digit" and rated["detail"]["calls"] == 1


def test_the_digit_nine_is_nine_or_more(registry, monkeypatch):
    spec = registry.get("dg")
    resolved = _resolved({"type": "hits", "up_to": 9}, judged=False)
    scheme = hits_scheme(resolved, SUMS, False, spec.fast)
    readout, _ = _run(spec, scheme, {"": _stream([("9", 0.7), ("8", 0.3)], [(END, 1.0)])}, monkeypatch)
    rated = rate_hits(readout, scheme, resolved, judged=False)
    assert (rated["count"], rated["detail"]["censored"], rated["confidence"]) == (9, True, 70)
    assert rated["reason"] == "Fast readout (no reasoning): 9+ 0.7000, 8 0.3000."


def test_a_digit_that_runs_past_is_incomplete(registry, monkeypatch):
    spec = registry.get("dg")
    scheme = hits_scheme(_resolved({"type": "hits"}), SUMS, True, spec.fast)
    before = _incomplete("dg", "coverage")
    with pytest.raises(llm_client.ReadoutIncomplete) as info:
        _run(spec, scheme, {"": _stream([("1", 0.9), ("2", 0.1)], [("2", 0.6), (END, 0.4)])}, monkeypatch)
    # "12" written: the run-past digit's 0.54 is outside coverage, leaving 0.36 + 0.1.
    assert info.value.summary == config.HITS_READOUT_INCOMPLETE.format(
        coverage="0.46", min_coverage=spec.fast.min_coverage, first="1", why=config.HITS_READOUT_RUN_PAST)
    assert info.value.readout.coverage == pytest.approx(0.46)
    assert _incomplete("dg", "coverage") == before + 1


def test_an_answer_that_is_not_a_number_is_incomplete(registry, monkeypatch):
    spec = registry.get("pf")
    scheme = hits_scheme(_resolved({"type": "hits"}), SUMS, True, spec.fast)
    with pytest.raises(llm_client.ReadoutIncomplete) as info:
        _run(spec, scheme, {"": _stream([("There", 0.7), ("3", 0.3)], [(" are", 1.0)])}, monkeypatch)
    assert info.value.summary.startswith("readout incomplete: coverage 0.30 < 0.5")
    assert config.HITS_READOUT_RUN_PAST not in info.value.summary


def test_the_number_path_resolves_its_branches(registry, monkeypatch):
    spec = registry.get("pf")
    resolved = _resolved({"type": "hits"}, judged=False)
    scheme = hits_scheme(resolved, SUMS, False, spec.fast)
    assert (scheme.kind, scheme.cap) == ("number", None)
    resolves = _seconds("resolve", "pf")
    readout, send = _run(spec, scheme, {
        # "1" then "12" written; "4" at the first position, unwritten.
        "": _stream([("1", 0.85), ("4", 0.15)], [("2", 0.8), (END, 0.2)], [(END, 1.0)]),
        # "4" ends, or goes on to "40".
        "4": _stream([(END, 0.9), ("0", 0.1)]),
        "40": _stream([(END, 1.0)]),
    }, monkeypatch)
    assert send.prefills == ["4", "40"]
    assert readout.values == pytest.approx({1: 0.17, 12: 0.68, 4: 0.135, 40: 0.015})
    assert (readout.steps, readout.unresolved_mass) == (3, 0.0) and readout.coverage == pytest.approx(1.0)
    first, *rest = send.calls
    assert first["max_tokens"] == config.HITS_NUMBER_MAX_TOKENS
    assert [c["max_tokens"] for c in rest] == [config.HITS_READOUT_MAX_DIGITS - 1 + 2 * config.FAST_CODES_EXTRA_TOKENS,
                                               config.HITS_READOUT_MAX_DIGITS - 2 + 2 * config.FAST_CODES_EXTRA_TOKENS]
    for body in rest:
        assert body["messages"][:-1] == first["messages"]
        assert body["continue_final_message"] is True and body["add_generation_prompt"] is False
    assert _seconds("resolve", "pf") == resolves + 2
    rated = rate_hits(readout, scheme, resolved, judged=False)
    assert (rated["count"], rated["confidence"], rated["detail"]["calls"]) == (12, 68, 3)
    assert rated["reason"] == "Fast readout (no reasoning): 12 0.6800, 1 0.1700, 4 0.1350."


def test_a_continuation_prefills_the_exact_branch_text(registry, monkeypatch):
    spec = registry.get("pf")
    resolved = _resolved({"type": "hits"}, judged=False)
    scheme = hits_scheme(resolved, SUMS, False, spec.fast)
    readout, send = _run(spec, scheme, {
        # A "[" lead: "1]" written; "4" unwritten — its branch's text is "[4", lead kept.
        "": _stream([("[", 1.0)], [("1", 0.8), ("4", 0.2)], [("]", 1.0)]),
        "[4": _stream([("]", 0.7), ("2", 0.3)]),
        "[42": _stream([("]", 1.0)]),
    }, monkeypatch)
    assert send.prefills == ["[4", "[42"]
    assert send.calls[1]["messages"][-1] == {"role": "assistant", "content": "[4"}
    assert readout.values == pytest.approx({1: 0.8, 4: 0.14, 42: 0.06})
    assert readout.lead == "[" and readout.steps == 3


def test_a_bucket_needs_no_continuation(registry, monkeypatch):
    # Judged min 3 on the number path: "4" at the first position is already "3 or more".
    spec = registry.get("pf")
    resolved = _resolved({"type": "hits", "pass": {"min": 3}})
    scheme = hits_scheme(resolved, SUMS, True, spec.fast)
    assert (scheme.kind, scheme.cap) == ("number", 3)
    readout, send = _run(spec, scheme, {"": _stream([("1", 0.7), ("4", 0.3)], [(END, 1.0)])}, monkeypatch)
    assert send.prefills == [] and readout.values == pytest.approx({1: 0.7})
    assert readout.bucket == pytest.approx(0.3) and readout.unresolved_mass == 0.0
    rated = rate_hits(readout, scheme, resolved, judged=True)
    assert (rated["count"], rated["verdict"], rated["confidence"]) == (1, "FAIL", 70)


def test_a_whitespace_led_twin_is_never_posted(registry, monkeypatch):
    spec = registry.get("pf")
    resolved = _resolved({"type": "hits"}, judged=False)
    scheme = hits_scheme(resolved, SUMS, False, spec.fast)
    readout, send = _run(spec, scheme, {
        "": _stream([("1", 0.85), ("4", 0.14), (" 4", 0.01)], [(END, 1.0)]),
        "4": _stream([(END, 1.0)]),
    }, monkeypatch)
    assert send.prefills == ["4"]
    assert readout.values == pytest.approx({1: 0.85, 4: 0.14})
    assert [(u.text, u.lo, u.resolvable) for u in readout.unresolved] == [(" 4", 4, False)]
    assert readout.unresolved_mass == pytest.approx(0.01) and readout.unseen_bound < spec.fast.max_unseen_mass


def test_a_branch_under_min_mass_is_not_followed(registry, monkeypatch):
    spec = registry.get("pf")
    resolved = _resolved({"type": "hits"}, judged=False)
    scheme = hits_scheme(resolved, SUMS, False, spec.fast)
    small = spec.fast.prefill.min_mass * 0.8
    readout, send = _run(spec, scheme, {
        "": _stream([("2", 1.0 - small), ("7", small)], [(END, 1.0)]),
    }, monkeypatch)
    assert send.prefills == [] and len(send.calls) == 1
    assert [(u.text, u.resolvable) for u in readout.unresolved] == [("7", True)]


def test_max_calls_stops_the_resolution_and_the_cap_decides(registry, monkeypatch):
    spec = registry.get("tight")
    resolved = _resolved({"type": "hits"}, judged=False)
    scheme = hits_scheme(resolved, SUMS, False, spec.fast)
    before = _incomplete("tight", "cap")
    send = _Tree({
        "": _stream([("1", 0.5), ("2", 0.2), ("3", 0.2), ("4", 0.1)], [(END, 1.0)]),
        "2": _stream([(END, 1.0)]),
        "3": _stream([(END, 1.0)]),
    })
    with pytest.raises(llm_client.ReadoutCapped) as info:
        _run(spec, scheme, send, monkeypatch)
    assert send.prefills == ["2", "3"]                                  # the largest first, then by text
    part = config.HITS_CAP_PARTS["unfollowed"].format(mass=0.1, calls=2, max_calls=2,
                                                      min_mass=spec.fast.prefill.min_mass)
    summary = config.HITS_CAP_SUMMARY.format(parts=part, cap=spec.fast.max_unseen_mass)
    assert info.value.summary == f"{summary}; {config.HITS_CAP_KNOBS}"
    assert info.value.readout.values == pytest.approx({1: 0.5, 2: 0.2, 3: 0.2})
    assert _incomplete("tight", "cap") == before + 1


def test_a_failed_continuation_is_left_open(registry, monkeypatch):
    spec = registry.get("pf")
    resolved = _resolved({"type": "hits"}, judged=False)
    scheme = hits_scheme(resolved, SUMS, False, spec.fast)
    errors = _seconds("resolve", "pf", "error")
    readout, send = _run(spec, scheme, {
        "": _stream([("1", 0.99), ("4", 0.01)], [(END, 1.0)]),
        "4": httpx.ConnectError("refused"),
    }, monkeypatch)
    assert send.prefills == ["4"]                                       # posted once, never retried
    assert [(u.text, u.resolvable) for u in readout.unresolved] == [("4", False)]
    assert readout.steps == 1 and _seconds("resolve", "pf", "error") == errors + 1
    with pytest.raises(llm_client.ReadoutCapped):
        _run(spec, scheme, {"": _stream([("1", 0.9), ("4", 0.1)], [(END, 1.0)]),
                            "4": httpx.ConnectError("refused")}, monkeypatch)


def test_a_digit_cap_names_the_unlisted_digits(registry, monkeypatch):
    spec = registry.get("dg")
    scheme = hits_scheme(_resolved({"type": "hits"}), SUMS, True, spec.fast)
    with pytest.raises(llm_client.ReadoutCapped) as info:
        # 0.9 on digits, a non-number's 0.1 outside coverage — the unlisted digits could hold it.
        _run(spec, scheme, {"": _stream([("1", 0.6), ("2", 0.3), ("x", 0.1)], [(END, 1.0)])}, monkeypatch)
    part = config.HITS_CAP_PARTS["unlisted"].format(mass=0.1, top_logprobs=spec.fast.top_logprobs)
    assert info.value.summary == (config.HITS_CAP_SUMMARY.format(parts=part, cap=spec.fast.max_unseen_mass)
                                  + f"; {config.HITS_CAP_KNOBS}")


def test_a_digit_run_past_under_the_coverage_line_is_the_cap(registry, monkeypatch):
    # The probe's qwen3.8-solo shape on a 12-dot page: "1" at 0.81, then the end, but 0.12 of the
    # stream ran on into "12" -- over fast.min_coverage, so only the cap can catch it (it does).
    spec = registry.get("dg")
    scheme = hits_scheme(_resolved({"type": "hits", "pass": {"min": 3}}), SUMS, True, spec.fast)
    before = _incomplete("dg", "cap")
    first = [("1", 0.81), ("9", 0.12)] + [(d, 0.00875) for d in "02345678"]
    with pytest.raises(llm_client.ReadoutCapped) as info:
        _run(spec, scheme, {"": _stream(first, [(END, 0.85), ("2", 0.15)])}, monkeypatch)
    readout = info.value.readout
    assert readout.run_past == pytest.approx(0.81 * 0.15) and readout.coverage > spec.fast.min_coverage
    part = config.HITS_CAP_PARTS["run_past"].format(mass=round(0.81 * 0.15, 4))
    assert info.value.summary == (config.HITS_CAP_SUMMARY.format(parts=part, cap=spec.fast.max_unseen_mass)
                                  + f"; {config.HITS_CAP_KNOBS}")
    assert _incomplete("dg", "cap") == before + 1


def test_a_lead_token_leaves_room_to_see_a_run_past(registry, monkeypatch):
    # "[" then "1" then "2": the digit path's allowance reaches the position after the digit, so
    # the run past into 12 is measured (with one token fewer it was never generated).
    spec = registry.get("dg")
    scheme = hits_scheme(_resolved({"type": "hits"}), SUMS, True, spec.fast)
    assert scheme.max_tokens == config.HITS_DIGIT_MAX_TOKENS == 3
    with pytest.raises(llm_client.ReadoutIncomplete):
        _run(spec, scheme, {"": _stream([("[", 1.0)], [("1", 0.95), ("9", 0.05)], [("2", 0.99), ("]", 0.01)])},
             monkeypatch)


def test_a_cap_names_each_part_with_what_moves_it(registry, monkeypatch):
    # A count of five digits (the ceiling, set by CLASSIFIER_HITS_CAP) and a branch written after
    # whitespace (no continuation can send it): neither part names the prefill knobs.
    spec = registry.get("pf")
    scheme = hits_scheme(_resolved({"type": "hits"}, judged=False), SUMS, False, spec.fast)
    digits = [[(d, 1.0)] for d in "1234"]
    with pytest.raises(llm_client.ReadoutCapped) as info:
        _run(spec, scheme, {"": _stream([("1", 0.9), (" 7", 0.1)], *digits, [(END, 1.0)])}, monkeypatch)
    summary = info.value.summary
    ceiling = config.HITS_CAP_PARTS["ceiling"].format(
        mass=0.9, ceiling=10 ** config.HITS_READOUT_MAX_DIGITS, digits=config.HITS_READOUT_MAX_DIGITS,
        env=config.HITS_CAP_ENV)
    unsendable = config.HITS_CAP_PARTS["unsendable"].format(mass=0.1)
    assert summary == (config.HITS_CAP_SUMMARY.format(
        parts=config.HITS_CAP_PART_SEP.join([unsendable, ceiling]), cap=spec.fast.max_unseen_mass)
        + f"; {config.HITS_CAP_KNOBS}")
    assert "fast.prefill" not in summary


def test_a_continuation_that_reads_no_number_is_incomplete_whichever_digit_was_written(registry, monkeypatch):
    # The same beliefs two ways: "1" (0.6, whose next token is "," -- 1,xxx -- at 0.95) and "2" (0.4,
    # ended). Written "1", the comma is on the first readout; written "2", a continuation of "1"
    # reads it. Both are incomplete: the closed coverage (0.43) is checked as the first one is.
    spec = registry.get("pf")
    scheme = hits_scheme(_resolved({"type": "hits", "pass": {"min": 5}}), SUMS, True, spec.fast)
    with pytest.raises(llm_client.ReadoutIncomplete) as one:
        _run(spec, scheme, {"": _stream([("1", 0.6), ("2", 0.4)], [(",", 0.95), (END, 0.05)])}, monkeypatch)
    assert one.value.readout.coverage == pytest.approx(0.43)
    with pytest.raises(llm_client.ReadoutIncomplete) as two:
        _run(spec, scheme, {"": _stream([("2", 0.4), ("1", 0.6)], [(END, 1.0)]),
                            "1": _stream([(",", 0.95), (END, 0.05)])}, monkeypatch)
    assert two.value.readout.coverage == pytest.approx(0.43)
    assert two.value.summary == config.HITS_READOUT_INCOMPLETE.format(
        coverage="0.43", min_coverage=spec.fast.min_coverage, first="2",
        why=config.HITS_READOUT_RESOLVED_OUTSIDE.format(calls=1))


def test_the_number_path_needs_prefill(registry, monkeypatch):
    spec = registry.get("dg")
    scheme = HitsScheme(kind="number", cap=None, max_tokens=config.HITS_NUMBER_MAX_TOKENS, need=None)
    monkeypatch.setattr(llm_client, "_send", _Tree({}))
    with pytest.raises(ValueError, match="no fast.prefill block"):
        asyncio.run(llm_client.call_hits_readout({"messages": []}, scheme, label="fast/q", model=spec))


# ===========================================================================
# combine — a hits level's detail.answer by text hits' formulas
# ===========================================================================


def _stated(count, *, defaulted=False) -> dict:
    return llm_answers.stated_hits_detail(
        {"count": count, "confidence": 70, "stated_defaulted": defaulted}, _resolved({"type": "hits"}), True)


def test_a_sum_of_stated_counts():
    answer = _resolved({"type": "hits", "pass": {"min": 3}})
    members = [_stated(2), _stated(5, defaulted=True)]
    unit = units.combine([units.hits_unit(2), units.hits_unit(5)], "sum", judged=True)
    out = llm_answers.combine(members, rule="sum", answer=answer, judged=True, unit=unit)
    # The members' lowest confidence (a text hits sum's rule).
    assert out == {"type": "hits", "count": 7, "censored": False, "confidence": 70, "source": "stated",
                   "calibrated": False, "coverage": None, "unseen_bound": None, "unresolved_mass": None,
                   "readout": None, "calls": None, "tokens": None, "stated_defaulted": True}


def test_a_mean_of_a_readout_and_a_stated_count():
    answer = _resolved({"type": "hits"}, judged=False)
    scheme = HitsScheme(kind="number", cap=None, max_tokens=config.HITS_NUMBER_MAX_TOKENS, need=None)
    read = rate_hits(_nr({2: 0.5, 4: 0.5}, steps=2, tokens=3), scheme, answer, judged=False)
    unit = units.combine([read["unit"], units.hits_unit(5)], "mean", judged=False)
    out = llm_answers.combine([read["detail"], _stated(5)], rule="mean", answer=answer, judged=False, unit=unit)
    assert unit.point == Fraction(7, 2) and out["count"] == 3.5
    assert (out["source"], out["readout"], out["calls"], out["tokens"]) == ("mixed", None, 2, None)
    assert (out["coverage"], out["unseen_bound"], out["stated_defaulted"]) == (1.0, 0.0, False)
    assert out["confidence"] == 50                                      # the members' lowest


def test_any_keeps_the_chosen_member():
    answer = _resolved({"type": "hits", "pass": {"min": 4}})
    a, b = units.hits_unit(2), units.hits_unit(5)
    unit = units.combine([a, b], "any", judged=True)
    chosen = units.pick_hits([a, b], "any")
    out = llm_answers.combine([_stated(2), _stated(5)], rule="any", answer=answer, judged=True, unit=unit,
                              chosen=chosen)
    # The kept member's answer, whole — its own confidence.
    assert chosen == 1 and out == _stated(5)
    with pytest.raises(ValueError, match="keeps the member its rule chose"):
        llm_answers.combine([_stated(2), _stated(5)], rule="any", answer=answer, judged=True, unit=unit)
    with pytest.raises(ValueError, match="with its level's result unit"):
        llm_answers.combine([_stated(2), _stated(5)], rule="sum", answer=answer, judged=True)


# ===========================================================================
# End to end — analysis.analyze_document over a scripted _send (llm_eval's hits paths, the
# aggregate, detail.unit)
# ===========================================================================


class _Answers(_Tree):
    """A ``_Tree`` that also answers a reasoned (JSON) call with ``stated`` — or raises it."""

    def __init__(self, tree: dict, stated=None):
        super().__init__(tree)
        self.stated = stated
        self.reasoned: list[dict] = []

    async def __call__(self, prompt):
        if "response_format" in prompt:
            self.calls.append(prompt)
            self.reasoned.append(prompt)
            if isinstance(self.stated, BaseException):
                raise self.stated
            return _json_reply(self.stated)
        # A fresh copy per call: several units read the same scripted answer.
        return json.loads(json.dumps(await super().__call__(prompt)))


class _Rows:
    """``llm.usage.usage_store`` that keeps each ``llm_calls`` row in memory."""

    def __init__(self):
        self.rows: list[dict] = []

    async def record(self, row):
        self.rows.append(row)


def _png(value: int = 170) -> bytes:
    import cv2
    import numpy as np

    return cv2.imencode(".png", np.full((300, 400, 3), value, dtype=np.uint8))[1].tobytes()


def _analyze(criteria, documents: int = 1) -> dict:
    import analysis

    docs = [analysis.load_document_bytes(_png(170 + i), f"p{i}.png", None, keep_source=True)
            for i in range(documents)]
    return asyncio.run(analysis.analyze_document(docs, criteria))


def _hits(answer: dict, *, score: bool = True, **options):
    from api.schemas import CriterionInput

    return CriterionInput.model_validate({"name": "how many meters", "type": "llm", "score": score,
                                         "options": {**options, "answer": answer}})


def _entry(result) -> dict:
    return result["assessment"]["per_criterion_scores"]["how many meters"]


def test_a_fast_judged_digit_end_to_end(registry, monkeypatch):
    send = _Answers({"": _stream([("3", 0.8), ("2", 0.15), ("4", 0.05)], [(END, 1.0)])})
    monkeypatch.setattr(llm_client, "_send", send)
    entry = _entry(_analyze([_hits({"type": "hits", "pass": {"min": 3}}, model="dg", mode="fast")]))
    assert (entry["status"], entry["score"], entry["verdict"], entry["confidence"]) == ("ok", 10, "PASS", 85)
    assert entry["options_used"]["answer"] == {"type": "hits", "pass": {"min": 3}, "up_to": None}
    detail = entry["detail"]
    assert detail["mode"] == "fast" and "confidence" not in detail and "hint" not in detail
    answer = detail["answer"]
    assert (answer["type"], answer["count"], answer["censored"], answer["source"], answer["readout"],
            answer["calls"]) == ("hits", 3, False, "readout", "digit", 1)
    unit = detail["unit"]
    assert (unit["type"], unit["point"], unit["censored"]) == ("hits", 3, False)
    assert unit["bands"]["PASS"] == pytest.approx(0.85) and unit["bands"]["FAIL"] == pytest.approx(0.15)
    # The one-digit path: one token (plus a lead's and the run-past position's room), no continuation.
    assert len(send.calls) == 1 and send.calls[0]["max_tokens"] == config.HITS_DIGIT_MAX_TOKENS
    assert not send.prefills and not send.reasoned


def test_an_unjudged_digit_end_to_end_up_to_nine(registry, monkeypatch):
    # up_to 9 is the one-digit path: "9" reads "9 or more".
    send = _Answers({"": _stream([("9", 0.7), ("8", 0.3)], [(END, 1.0)])})
    monkeypatch.setattr(llm_client, "_send", send)
    entry = _entry(_analyze([_hits({"type": "hits", "up_to": 9}, score=False, model="dg", mode="fast")]))
    assert (entry["status"], entry["score"], entry["verdict"], entry["confidence"]) == ("ok", None, None, None)
    answer = entry["detail"]["answer"]
    assert (answer["count"], answer["censored"], answer["confidence"], answer["readout"]) == (9, True, 70, "digit")
    unit = entry["detail"]["unit"]
    assert (unit["point"], unit["censored"], unit["bands"]) == (9, True, None)
    assert send.calls[0]["max_tokens"] == config.HITS_DIGIT_MAX_TOKENS


def test_a_digit_that_runs_past_errors_the_fast_unit(registry, monkeypatch):
    monkeypatch.setattr(llm_client, "_send", _Answers(
        {"": _stream([("1", 0.9), ("2", 0.1)], [("2", 0.6), (END, 0.4)])}))
    entry = _entry(_analyze([_hits({"type": "hits"}, model="dg", mode="fast")]))
    assert entry["status"] == "error" and entry["detail"] is None
    assert "readout incomplete: coverage 0.46 < " in entry["error"]
    assert entry["error"].endswith(config.FAST_UNIT_ERROR_FIX)


def test_the_number_path_end_to_end_resolves_by_continuations(registry, monkeypatch):
    from llm import usage as llm_usage

    rows = _Rows()
    monkeypatch.setattr(llm_usage, "usage_store", rows)
    resolves = _seconds("resolve", "pf")
    send = _Answers({
        "": _stream([("1", 0.85), ("4", 0.15)], [("2", 0.8), (END, 0.2)], [(END, 1.0)]),
        "4": _stream([(END, 0.9), ("0", 0.1)]),
        "40": _stream([(END, 1.0)]),
    })
    monkeypatch.setattr(llm_client, "_send", send)
    entry = _entry(_analyze([_hits({"type": "hits"}, score=False, model="pf", mode="fast")]))
    assert entry["status"] == "ok", entry["error"]
    assert send.prefills == ["4", "40"]
    assert send.calls[0]["max_tokens"] == config.HITS_NUMBER_MAX_TOKENS
    answer = entry["detail"]["answer"]
    assert (answer["count"], answer["confidence"], answer["readout"], answer["calls"]) == (12, 68, "number", 3)
    # Each continuation is its own call of kind `resolve` -- in llm_calls and the metric.
    assert [(r["kind"], r["label"]) for r in rows.rows] == [
        ("fast", "fast/how many meters"), ("resolve", "resolve/how many meters#1"),
        ("resolve", "resolve/how many meters#2")]
    assert {r["criterion"] for r in rows.rows} == {"how many meters"}
    assert _seconds("resolve", "pf") == resolves + 2


def test_up_to_ten_is_the_number_path_ten_or_more(registry, monkeypatch):
    # C = 10: 0-9 exact, "10+" one bucket -- "12" lands in it, "3" is followed to its end.
    send = _Answers({
        "": _stream([("1", 0.6), ("3", 0.4)], [("2", 0.9), (END, 0.1)], [(END, 1.0)]),
        "3": _stream([(END, 1.0)]),
    })
    monkeypatch.setattr(llm_client, "_send", send)
    entry = _entry(_analyze([_hits({"type": "hits", "up_to": 10}, score=False, model="pf", mode="fast")]))
    assert entry["status"] == "ok", entry["error"]
    assert send.prefills == ["3"] and send.calls[0]["max_tokens"] == config.HITS_NUMBER_MAX_TOKENS
    answer = entry["detail"]["answer"]
    assert (answer["count"], answer["censored"], answer["confidence"]) == (10, True, 54)
    assert entry["detail"]["unit"]["distribution"][-1] == {"lo": 10, "hi": None, "p": 0.54}


def test_the_number_path_cap_errors_the_fast_unit(registry, monkeypatch):
    spec = registry.get("tight")
    monkeypatch.setattr(llm_client, "_send", _Answers({
        "": _stream([("1", 0.5), ("2", 0.2), ("3", 0.2), ("4", 0.1)], [(END, 1.0)]),
        "2": _stream([(END, 1.0)]),
        "3": _stream([(END, 1.0)]),
    }))
    entry = _entry(_analyze([_hits({"type": "hits"}, score=False, model="tight", mode="fast")]))
    part = config.HITS_CAP_PARTS["unfollowed"].format(mass=0.1, calls=2, max_calls=2,
                                                      min_mass=spec.fast.prefill.min_mass)
    summary = config.HITS_CAP_SUMMARY.format(parts=part, cap=spec.fast.max_unseen_mass)
    assert entry["status"] == "error" and summary in entry["error"], entry["error"]


def test_a_registry_without_prefill_at_run_is_a_scheme_change(registry, monkeypatch):
    criterion = _hits({"type": "hits"}, score=False, model="pf", mode="fast")   # submitted: pf prefills
    data = json.loads(json.dumps(HITS_REGISTRY))
    del data["models"]["pf"]["fast"]["prefill"]
    llm_models.use_registry(parse_registry(data, env={}))                       # the fixture restores it
    send = _Answers({})
    monkeypatch.setattr(llm_client, "_send", send)
    entry = _entry(_analyze([criterion]))
    assert entry["status"] == "error" and not send.calls
    assert config.READOUT_SCHEME_CHANGED.split("{why}")[0].format(model="pf") in entry["error"]
    assert entry["error"].endswith(config.FAST_UNIT_ERROR_FIX)


def test_a_reasoned_count_end_to_end(registry, monkeypatch):
    from llm import usage as llm_usage

    rows = _Rows()
    monkeypatch.setattr(llm_usage, "usage_store", rows)
    send = _Answers({}, stated={"count": 4, "confidence": 70, "reason": "I count four meters."})
    monkeypatch.setattr(llm_client, "_send", send)
    entry = _entry(_analyze([_hits({"type": "hits", "pass": {"min": 3}}, model="dg")]))
    assert (entry["status"], entry["score"], entry["verdict"], entry["confidence"]) == ("ok", 10, "PASS", 70)
    answer = entry["detail"]["answer"]
    assert (answer["count"], answer["source"], answer["readout"], answer["calls"]) == (4, "stated", None, None)
    assert entry["detail"]["unit"]["distribution"] == [{"lo": 4, "hi": 4, "p": 1.0}]
    assert [r["kind"] for r in rows.rows] == ["answer"] and len(send.reasoned) == 1


@pytest.mark.parametrize("tree, stated, mode, escalated, why", [
    # Confident: the readout stands.
    ({"": _stream([("3", 0.9), ("2", 0.1)], [(END, 1.0)])}, None, "fast", False, None),
    # Unsure (P(>= 3) 0.6 < 80): escalates to the reasoned count.
    ({"": _stream([("3", 0.6), ("2", 0.4)], [(END, 1.0)])}, {"count": 1, "confidence": 90, "reason": "one"},
     "reasoned", True, config.ESCALATION_WHY_CONFIDENCE.format(signal=60, threshold=80)),
    # A digit that runs past: incomplete, escalates.
    ({"": _stream([("1", 0.9), ("2", 0.1)], [("2", 0.6), (END, 0.4)])},
     {"count": 4, "confidence": 90, "reason": "four"}, "reasoned", True, "readout incomplete: coverage 0.46"),
    # The one-digit cap: escalates.
    ({"": _stream([("1", 0.6), ("2", 0.3), ("x", 0.1)], [(END, 1.0)])},
     {"count": 4, "confidence": 90, "reason": "four"}, "reasoned", True, "probability cap reached"),
    # Unsure, and the escalation fails: the complete readout's answer stands.
    ({"": _stream([("3", 0.6), ("2", 0.4)], [(END, 1.0)])}, httpx.ConnectError("refused"),
     "fast", False, config.ESCALATION_WHY_CONFIDENCE.format(signal=60, threshold=80)),
])
def test_adaptive_hits(registry, monkeypatch, tree, stated, mode, escalated, why):
    send = _Answers(tree, stated=stated)
    monkeypatch.setattr(llm_client, "_send", send)
    entry = _entry(_analyze([_hits({"type": "hits", "pass": {"min": 3}}, model="dg", mode="adaptive")]))
    assert entry["status"] == "ok", entry["error"]
    detail = entry["detail"]
    escalation = detail["escalation"]
    assert (detail["mode"], escalation["escalated"], escalation["threshold"]) == (mode, escalated, 80)
    assert escalation["why"] is None if why is None else escalation["why"].startswith(why), escalation
    if escalated:
        count = stated["count"]
        assert (detail["model"], detail["answer"]["source"], detail["answer"]["count"]) == ("pf", "stated", count)
        assert entry["verdict"] == ("PASS" if count >= 3 else "FAIL")
        assert detail["unit"]["point"] == count
    else:
        assert detail["model"] == "dg" and detail["answer"]["source"] == "readout"
        assert detail["answer"]["count"] == 3 and entry["verdict"] == "PASS"
        assert (escalation["error"] is not None) == isinstance(stated, BaseException)
    if escalated and why.startswith("confidence"):
        fast = escalation["fast"]
        assert (fast["model"], fast["count"], fast["confidence"], fast["verdict"]) == ("dg", 3, 60, "PASS")
    assert len(send.reasoned) == (0 if stated is None else 1)


def test_a_fast_sum_over_two_documents(registry, monkeypatch):
    # Judged min 5 under sum / sum: each member needs only "5 or more" -- the digit path. Each
    # page reads 3 (0.8) or 2 (0.2): FAIL alone, at its own confidence 100 (P(count < 5)). The
    # documents' counts add to 6, PASS; the level's confidence is the members' lowest (text hits'
    # rule) and its unit the rule and the count -- each member's own is handed up.
    monkeypatch.setattr(llm_client, "_send", _Answers(
        {"": _stream([("3", 0.8), ("2", 0.2)], [(END, 1.0)])}))
    entry = _entry(_analyze([_hits({"type": "hits", "pass": {"min": 5}}, model="dg", mode="fast",
                                   aggregate={"pages": "sum", "documents": "sum"})], documents=2))
    assert (entry["status"], entry["score"], entry["verdict"], entry["confidence"]) == ("ok", 10, "PASS", 100)
    detail = entry["detail"]
    assert (detail["aggregate"]["rule"], detail["aggregate"]["from"]) == ("sum", None)
    assert detail["answer"]["count"] == 6 and detail["answer"]["confidence"] == 100
    assert detail["unit"] == {"type": "hits", "point": 6, "censored": False, "rule": "sum"}
    assert sorted(detail["aggregate"]["units"]) == ["document 0", "document 1"]
    for page, unit in zip(entry["items"], detail["aggregate"]["units"].values()):
        assert unit == page["detail"]["unit"]
        assert unit["distribution"] == [{"lo": 2, "hi": 2, "p": 0.2}, {"lo": 3, "hi": 3, "p": 0.8}]
        assert unit["bands"] == {"PASS": 0.0, "FAIL": 1.0, "unsettled": 0.0}
