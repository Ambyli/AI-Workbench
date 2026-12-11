"""``options.mode: "adaptive"`` and the escalation model (ZT-603 phase 2).

No model server: requests are scripted at the bare transport
``inference.transport._send`` (the model's limit, the label → kind mapping and the
usage row stay real), with ``test_fast_mode.py``'s helpers. What is pinned:

  * **The escalation model** — ``CLASSIFIER_ESCALATION_MODEL`` read by
    ``parse_registry`` from its env mapping: unset / empty = the default, an
    id that is not an entry a ``RegistryError``, decided on static facts
    (no host is ever resolved at load — a resolver that always fails); an
    unavailable entry loads, ``startup_check`` WARNs beside the
    ``[escalation]`` marker and adaptive is a 400; it IS its entry (one
    ``ConcurrencyLimit``, ``total_concurrency`` unchanged); GET /models
    ``escalation`` and ``fast.escalate_below``; GET /criterion-types ``mode``.
  * **The flow** — a readout under the threshold, an incomplete one and a
    capped one escalate to the escalation model's REASONED call (label
    ``escalate/<name>``, kind ``escalate``, its text budget, vision and
    confidence method); one at or over the threshold stands;
    ``options.escalate_below`` beats the entry's ``fast.escalate_below``;
    ``detail.escalation`` in every case and under ``score: false``; a failed
    escalation keeps a complete readout; an incomplete readout whose
    escalation failed errors the unit; the metric; the box loop on the
    criterion's own model.
  * **Submit** — every named 400 (``escalate_below`` without adaptive, on
    another type, out of range; adaptive without a fast block; with the
    escalation model unavailable; a text-only escalation model on a photo with
    no OCR; a guided one whose escalation model cannot carry an example), the
    payload round trip, identity.
  * **References** — (ZT-603 phase 7b) guided like any criterion: the readout
    and the escalation shown the same examples (``test_reference_guidance.py``
    pins how); a criterion without ``options.reference`` gets no guide and no
    ``detail.reference``; (ZT-603 phase 7a) POST /references accepts
    explicit adaptive criteria and runs them as sent; ``from_job`` keeps mode /
    escalate_below and copies an adaptive unit whole whether it escalated or not
    — the escalated one's reasoned reason as ``expected.reason``, the readout's
    service sentence never (Postgres).
  * **Defaults unchanged** — a criterion without adaptive carries no new key,
    and the escalation env var changes no body.
  * **The calibration tool** — ``bin/confidence_calibration.py --mode fast`` on
    a scripted model: the temperature fit, the escalation curve, the block;
    a fixed temperature (``--temperature`` / ``--no-fit``: no fit, every
    calibrated number at it, the block printed as a holdout check, never to
    paste; no block without a complete readout); the holdout answer
    (``--escalate-below``, only on a fixed temperature, else ``--no-fit``'s
    entry's: ``checked_escalate_below``'s PASS / FAIL against the reasoned
    ``acc/all`` minus the loss, null with no baseline, its printed line; a
    fitted run without it); a refused readout keeps its
    probabilities; ``--max-unseen-mass`` moves the cap for the run only (the
    registry and the patched service functions are restored when ``run``
    returns); the flags' values and mode are checked through ``main``; an
    invalid criterion stops the run before any model call, named by position;
    no criterion text in any printed or recorded error, in either mode, and
    the scheduler's unit-failure line names its item.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import importlib.util
import json
import logging
import math
import pathlib
import re
import socket
import sys
import textwrap
import types

import httpx
import numpy as np
import pytest
import yaml

import config
from analysis import llm_eval, pipeline, scheduler
from api.schemas import AssessRequest, CriterionInput
from confidence import assessment as confidence_assessment
from documents import loading
from inference import naming as inference_naming
from inference import reading as inference_reading
from inference import transport
from llm import client as llm_client
from metrics import escalations_total
from models import _fast
from models import settings as models_settings
from models.registry import (
    DEFAULT_PATH,
    RegistryError,
    get_registry,
    load_registry,
    parse_registry,
    startup_check,
    use_registry,
)
from test_fast_mode import (
    CONFIDENT_9,
    LOW_COVERAGE,
    QUICK_FAST,
    REASONED_BODY_PINS,
    SPREAD,
    TXT,
    _analyze,
    _data,
    _entries,
    _entry,
    _hash,
    _png,
    _refusal,
    _user_text,
    _wait,
    is_readout,
    readout_response,
)
from test_hits_answers import END, _stream
from usage import ledger
from vocabulary import taxonomy

ENV = models_settings.ESCALATION_MODEL_ENV
UNSURE = {"9": 0.6, "1": 0.4}          # PASS 0.60 → confidence 60
NINETY = {"9": 0.9, "1": 0.1}          # PASS 0.90 → confidence 90

REGISTRY = _data(
    slow=_entry("http://slow:8000/v1/chat/completions", "slow-model",
                confidence={"method": "logprobs"}),
    quick=_entry("http://quick:8000/v1/chat/completions", "quick-model",
                 reasoning={"style": "chat_template_kwargs", "key": "reasoning_effort",
                            "value": "low"},
                 fast=QUICK_FAST),
    quicktext=_entry("http://quicktext:8000/v1/chat/completions", "quicktext-model",
                     vision=False, max_images_per_prompt=0, fast=QUICK_FAST),
    capped=_entry("http://capped:8000/v1/chat/completions", "capped-model",
                  fast={**QUICK_FAST, "top_logprobs": 11}),
    thresholded=_entry("http://thr:8000/v1/chat/completions", "thr-model",
                       fast={**QUICK_FAST, "escalate_below": {"rating": 95}}),
    # The escalation model: external (https), a small text budget, stated.
    reasoner=_entry("https://reasoner.example.com/v1/chat/completions", "reasoner-model",
                    text_char_budget=20),
    reasonertext=_entry("http://reasonertext:8000/v1/chat/completions", "rt-model",
                        vision=False, max_images_per_prompt=0, text_char_budget=10),
    keyed=_entry("https://claude.example.com/v1/chat/completions", "claude-x",
                 api_key_env="ESCALATION_TEST_KEY"),
)


def _registry(escalation: str | None = "reasoner", data=REGISTRY):
    return parse_registry(data, env={} if escalation is None else {ENV: escalation})


@pytest.fixture
def use():
    """``use(escalation)`` swaps the process registry for the test registry
    with that escalation model; restored afterwards."""
    previous = use_registry(None)
    use_registry(previous)

    def swap(escalation: str | None = "reasoner", data=REGISTRY):
        reg = _registry(escalation, data)
        use_registry(reg)
        return reg

    yield swap
    use_registry(previous)


@pytest.fixture
def registry(use):
    return use("reasoner")


def _criterion_of(prompt: dict) -> str:
    match = re.search(r"CRITERION: (.*)", _user_text(prompt))
    return match.group(1).strip() if match else ""


class Scripted:
    """A scripted ``_send``: a readout gets ``tops[criterion]`` (else
    ``top``); a reasoned scoring call ``answers[criterion]`` (else
    ``answer``); a box ask / verify JSON; a model id in ``fail`` raises on
    its JSON calls (its readouts still answer). Records ``(model id,
    prompt)``."""

    def __init__(self, top=CONFIDENT_9, *, tops=None, answer=(2, "FAIL", 70, "escalated: no"),
                 answers=None, fail=()):
        self.top = top
        self.tops = tops or {}
        self.answer = answer
        self.answers = answers or {}
        self.fail = set(fail)
        self.calls: list[tuple[str, dict]] = []

    def readouts(self) -> list[tuple[str, dict]]:
        return [(m, p) for m, p in self.calls if is_readout(p)]

    def reasoned(self) -> list[tuple[str, dict]]:
        return [(m, p) for m, p in self.calls if not is_readout(p)]

    async def __call__(self, prompt):
        spec = transport._target.get()
        self.calls.append((spec.id, prompt))
        if is_readout(prompt):
            return readout_response(self.tops.get(_criterion_of(prompt), self.top))
        if spec.id in self.fail:
            raise httpx.ConnectError("connection refused")
        system = prompt["messages"][0]["content"]
        if "You locate features" in system:
            body = {"bbox": [100, 200, 300, 400], "confidence": 90, "reason": "it is there"}
        elif "image crop" in system:
            body = {"score": 9, "reason": "it is there"}
        else:
            answer = self.answers.get(_criterion_of(prompt), self.answer)
            body = dict(zip(("score", "verdict", "confidence", "reason"), answer))
        return {"choices": [{"message": {"content": json.dumps(body)}, "finish_reason": "stop"}]}


def _ac(name="has a house", **options) -> CriterionInput:
    """An adaptive llm criterion on ``quick`` unless the options say otherwise."""
    return CriterionInput.model_validate({"name": name, "type": "llm", "options": {
        "model": "quick", "mode": "adaptive", **options}})


def _escalations(model: str, why: str, outcome: str) -> float:
    return escalations_total.labels(model=model, why=why, outcome=outcome)._value.get()


# ---------------------------------------------------------------------------
# The escalation model: CLASSIFIER_ESCALATION_MODEL
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("env", [{}, {ENV: ""}, {ENV: "   "}])
def test_unset_or_empty_is_the_default(env):
    reg = parse_registry(REGISTRY, env=env)
    assert reg.escalation_id == reg.default_id == "slow" and reg.escalation is reg.default


def test_the_escalation_model_is_named_by_the_env_var():
    reg = _registry("reasoner")
    assert reg.escalation_id == "reasoner" and reg.escalation is reg.get("reasoner")
    assert ENV == "CLASSIFIER_ESCALATION_MODEL"


def test_an_unknown_escalation_model_stops_startup():
    with pytest.raises(RegistryError) as info:
        parse_registry(REGISTRY, env={ENV: "gpt-9"})
    message = str(info.value)
    assert "CLASSIFIER_ESCALATION_MODEL='gpt-9' names no entry in models.yaml" in message
    assert "'reasoner'" in message and "the default 'slow'" in message


def test_the_escalation_model_is_its_entry_one_limit_one_pool_share():
    without = _registry(None)
    reg = _registry("reasoner")
    assert reg.escalation.limit is reg.get("reasoner").limit
    assert reg.total_concurrency() == without.total_concurrency()


def test_parse_registry_never_resolves_a_host(monkeypatch):
    """The image build and the offline registries call parse_registry: an
    external, keyed escalation model must load with no resolver at all."""
    def refuse(*args, **kwargs):
        raise AssertionError(f"parse_registry resolved a host: {args!r}")

    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "create_connection"):
        monkeypatch.setattr(socket, name, refuse)
    reg = parse_registry(REGISTRY, env={ENV: "keyed"})            # key unset: unavailable
    assert reg.escalation.id == "keyed" and not reg.escalation.available
    keyed = parse_registry(REGISTRY, env={ENV: "keyed", "ESCALATION_TEST_KEY": "k"})
    assert keyed.escalation.available and keyed.escalation.authenticated
    checked_in = load_registry(env={ENV: "qwen3.8-solo"})
    assert checked_in.escalation.id == "qwen3.8-solo"


def test_an_unavailable_escalation_model_warns_at_startup(use, caplog):
    use("keyed")
    with caplog.at_level(logging.INFO, logger="classifier"):
        startup_check()
    lines = [r.getMessage() for r in caplog.records]
    assert any(line.startswith("models: keyed [escalation] →") for line in lines)
    assert any(line.startswith("models: slow [default] →") for line in lines)
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING
                and "escalation" in r.getMessage()]
    assert len(warnings) == 1
    assert "the escalation model keyed [escalation] (CLASSIFIER_ESCALATION_MODEL)" in warnings[0]
    assert "ESCALATION_TEST_KEY" in warnings[0] and "'adaptive' is refused" in warnings[0]


def test_an_available_escalation_model_does_not_warn(use, caplog):
    use("reasoner")
    with caplog.at_level(logging.INFO, logger="classifier"):
        startup_check()
    assert not [r for r in caplog.records
                if r.levelno == logging.WARNING and "escalation" in r.getMessage()]
    assert any(r.getMessage().startswith("models: reasoner [escalation] →")
               for r in caplog.records)


def test_adaptive_is_a_400_while_the_escalation_model_is_unavailable(use):
    use("keyed")
    message = _refusal({"documents": [TXT], "criteria": [
        {"name": "x", "options": {"model": "quick", "mode": "adaptive"}}]})
    assert config.ADAPTIVE_ESCALATION_UNAVAILABLE.split("{")[0] in message
    assert "the escalation model 'keyed' (CLASSIFIER_ESCALATION_MODEL; GET /models escalation)" \
        in message
    assert "ESCALATION_TEST_KEY" in message
    # fast does not need it
    AssessRequest.model_validate({"documents": [TXT], "criteria": [
        {"name": "x", "options": {"model": "quick", "mode": "fast"}}]})


# ---------------------------------------------------------------------------
# models.yaml: fast.escalate_below
# ---------------------------------------------------------------------------


def _thresholds(rating=None, hits=None, value=None, **label):
    """A fast.escalate_below as GET /models serves it: every leaf, the default where unset
    (a value answer's leaf too, last)."""
    d = models_settings.FAST_DEFAULT_ESCALATE_BELOW
    return {"rating": d if rating is None else rating, "hits": d if hits is None else hits,
            "label": {k: label.get(k, d) for k in taxonomy.LABEL_KINDS},
            "value": d if value is None else value}


def test_escalate_below_defaults_per_answer_type_and_is_filled_in():
    """Keyed by answer type, then a label's kind; every leaf filled at load."""
    reg = _registry()
    default = models_settings.FAST_DEFAULT_ESCALATE_BELOW
    assert reg.get("quick").fast.escalate_below.model_dump() == _thresholds()
    assert models_settings.FAST_DEFAULT_ESCALATE_BELOW == 80
    assert reg.get("thresholded").fast.escalate_below_for("rating") == 95
    assert reg.get("thresholded").fast.escalate_below_for("label", "yesno") == default
    assert reg.get("thresholded").fast.escalate_below_for("hits") == default
    assert load_registry().get("qwen3.8-solo").fast.escalate_below.model_dump() == _thresholds(
        rating=50, choice=75)
    # A label kind (and hits) loads with its own threshold.
    typed = parse_registry(_data(a=_entry("http://a:1/x", "a", fast={
        **QUICK_FAST, "escalate_below": {"hits": 65, "label": {"yesno": 60, "levels": 70}}})), env={})
    assert typed.default.fast.escalate_below.model_dump() == _thresholds(hits=65, yesno=60, levels=70)
    assert typed.default.fast.escalate_below_for("label", "levels") == 70
    # A value answer has its own leaf (no calibration leaf: calibration_for("value") is None).
    assert typed.default.fast.escalate_below_for("value") == default
    valued = parse_registry(_data(a=_entry("http://a:1/x", "a", fast={
        **QUICK_FAST, "escalate_below": {"value": 55}})), env={})
    assert valued.default.fast.escalate_below.model_dump() == _thresholds(value=55)
    assert valued.default.fast.escalate_below_for("value") == 55
    assert valued.default.fast.calibration_for("value") is None
    assert valued.default.fast.calibrated()["value"] is False
    with pytest.raises(ValueError):
        typed.default.fast.escalate_below_for("value", "text")
    with pytest.raises(ValueError):
        typed.default.fast.escalate_below_for("label")
    with pytest.raises(ValueError):
        typed.default.fast.escalate_below_for("yesno")


@pytest.mark.parametrize("value, needle", [
    ({"rating": 101}, "less than or equal to 100"),
    ({"rating": -1}, "greater than or equal to 0"),
    ({"maybe": 50}, "escalate_below"),
    ({"rating": "high"}, "escalate_below"),
    ({"yesno": 50}, "escalate_below"),                      # phase 3's flat key: a label kind nests
    ({"label": {"maybe": 50}}, "escalate_below"),
    ({"label": {"yesno": 101}}, "less than or equal to 100"),
    ({"value": 101}, "less than or equal to 100"),
    ({"value": {"text": 50}}, "escalate_below"),            # a value's leaf is one threshold
])
def test_invalid_escalate_below_refuses_to_load(value, needle):
    with pytest.raises(RegistryError) as info:
        parse_registry(_data(a=_entry("http://a:1/x", "a",
                                      fast={**QUICK_FAST, "escalate_below": value})), env={})
    assert needle in str(info.value)


def test_escalate_below_bounds_are_accepted():
    for value in (models_settings.ESCALATE_BELOW_MIN, models_settings.ESCALATE_BELOW_MAX):
        fast = {**QUICK_FAST, "escalate_below": {"rating": value}}
        reg = parse_registry(_data(a=_entry("http://a:1/x", "a", fast=fast)), env={})
        assert reg.default.fast.escalate_below.model_dump() == _thresholds(rating=value)


# ---------------------------------------------------------------------------
# Introspection
# ---------------------------------------------------------------------------


def test_get_models_reports_the_escalation_model(registry):
    from api.introspection import list_models

    payload = json.loads(list_models().body.decode("utf-8"))
    assert list(payload) == ["default", "escalation", "models"]
    assert payload["escalation"] == {"id": "reasoner", "host": "reasoner.example.com",
                                     "authenticated": False, "available": True}
    by_id = {m["id"]: m for m in payload["models"]}
    assert by_id["quick"]["fast"]["escalate_below"] == _thresholds()
    assert by_id["thresholded"]["fast"]["escalate_below"] == _thresholds(rating=95)
    assert by_id["quick"]["fast"]["prefill"] is None


def test_get_models_reports_an_unavailable_external_escalation_model(use):
    from api.introspection import list_models

    use("keyed")
    payload = json.loads(list_models().body.decode("utf-8"))
    assert payload["escalation"] == {"id": "keyed", "host": "claude.example.com",
                                     "authenticated": True, "available": False}
    assert "ESCALATION_TEST_KEY=" not in json.dumps(payload["escalation"])


def test_get_models_on_the_checked_in_registry_escalates_to_the_default():
    from api.introspection import list_models

    previous = use_registry(load_registry(env={}))
    try:
        payload = json.loads(list_models().body.decode("utf-8"))
    finally:
        use_registry(previous)
    assert payload["escalation"] == {"id": "muse-glimmer", "host": "muse-glimmer",
                                     "authenticated": False, "available": True}


def test_get_criterion_types_has_adaptive(registry):
    from api.introspection import list_criterion_types

    payload = json.loads(list_criterion_types().body.decode("utf-8"))
    block = payload["mode"]
    assert block["values"] == ["reasoned", "fast", "adaptive"]
    assert block["adaptive"] == config.MODE_ADAPTIVE_SUMMARY
    assert block["fast"] == config.MODE_FAST_SUMMARY
    assert block["escalation"] == {"id": "reasoner", "available": True,
                                   "env": "CLASSIFIER_ESCALATION_MODEL",
                                   "catalog": "GET /models escalation"}
    assert block["escalate_below"] == {"minimum": 0, "maximum": 100, "default": 80,
                                       "resolution": config.ESCALATE_BELOW_RESOLUTION}
    assert block["identity"] == config.MODE_IDENTITY_NOTE
    llm = payload["types"]["llm"]
    assert "escalate_below" in llm["options_schema"]["properties"]
    assert "escalate_below" not in llm["defaults"] and "mode" not in llm["defaults"]
    assert "escalation" in llm["result"]["fields"]


# ---------------------------------------------------------------------------
# Submit: the named 400s, the payload, identity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("options", [
    {"model": "quick", "escalate_below": 70},
    {"model": "quick", "mode": "fast", "escalate_below": 70},
    {"model": "quick", "mode": "reasoned", "escalate_below": 70},
])
def test_escalate_below_needs_adaptive(registry, options):
    message = _refusal({"documents": [TXT], "criteria": [{"name": "x", "options": options}]})
    assert config.ESCALATE_BELOW_NEEDS_ADAPTIVE in message


@pytest.mark.parametrize("value, needle", [
    (101, "less than or equal to 100"), (-1, "greater than or equal to 0"),
    ("80", "options.escalate_below"), (80.5, "options.escalate_below"),
    (True, "options.escalate_below"),
])
def test_escalate_below_is_an_int_0_100(registry, value, needle):
    message = _refusal({"documents": [TXT], "criteria": [{"name": "x", "options": {
        "model": "quick", "mode": "adaptive", "escalate_below": value}}]})
    assert needle in message


@pytest.mark.parametrize("type_", ["cv", "text", "detector"])
def test_escalate_below_on_another_type_is_named(registry, type_):
    message = _refusal({"documents": [TXT], "criteria": [
        {"name": "sharpness", "type": type_, "options": {"escalate_below": 70}}]})
    assert f"options.escalate_below: {config.ESCALATE_BELOW_NOT_LLM}" in message


def test_a_null_escalate_below_is_unset(registry):
    c = CriterionInput.model_validate({"name": "x", "options": {
        "model": "quick", "escalate_below": None}})
    assert "escalate_below" not in c.resolved_options()


def test_adaptive_on_a_model_without_a_fast_block_is_named(registry):
    message = _refusal({"documents": [TXT], "criteria": [
        {"name": "x", "options": {"model": "slow", "mode": "adaptive"}}]})
    assert "criterion 'x' has options.mode 'adaptive', and its model 'slow' (its options.model)" \
        in message
    assert "(adaptive starts with the fast readout)" in message
    assert "fast-capable models: ['quick', 'quicktext', 'capped', 'thresholded']" in message


def test_a_reference_on_an_adaptive_criterion_needs_an_escalation_model_that_carries_one(use):
    """ZT-603 phase 7b, C: an adaptive criterion IS guided — its readout on its own model and
    its escalation on the escalation model, so BOTH must carry an example beside the candidate
    (REFERENCE_NEEDS_PAIR_MODEL, the escalation named by REFERENCE_ESCALATES_TO)."""
    body = {"documents": [TXT], "references": ["r0123456789ab"], "criteria": [
        {"name": "x", "options": {"model": "quick", "mode": "adaptive", "reference": {}}}]}
    use("reasoner")
    request = AssessRequest.model_validate(body)
    assert request.criteria[0].uses_references() and request.criteria[0].guided_by_llm()
    use("reasonertext")
    message = _refusal(body)
    assert config.REFERENCE_NEEDS_PAIR_MODEL.format(
        where=config.REFERENCE_ESCALATES_TO.format(name="x", model="reasonertext"),
        why="is text-only") in message
    # Unguided, a text-only escalation model is fine (no example to carry).
    AssessRequest.model_validate({"documents": [TXT], "references": ["r0123456789ab"], "criteria": [
        {"name": "x", "options": {"model": "quick", "mode": "adaptive"}},
        {"name": "y", "options": {"model": "quick", "reference": {}}}]})


def test_adaptive_is_accepted_and_echoed_only_when_sent(registry):
    req = AssessRequest.model_validate({"documents": [TXT], "criteria": [
        {"name": "a", "options": {"model": "quick", "mode": "adaptive", "escalate_below": 65}},
        {"name": "b", "options": {"model": "quick", "mode": "adaptive"}},
        {"name": "c", "options": {"model": "quick"}},
    ]})
    a, b, c = req.criteria
    assert a.is_adaptive() and a.reads_out() and not a.is_fast() and a.guided_by_llm()
    assert a.answered_by_model()
    ra, rb, rc = (x.resolved_options() for x in (a, b, c))
    assert (ra["mode"], ra["escalate_below"]) == ("adaptive", 65)
    # `answer` is always last (ZT-603 phase 3b: the resolved rating).
    assert list(ra)[-3:] == ["mode", "escalate_below", "answer"]
    assert rb["mode"] == "adaptive" and "escalate_below" not in rb
    assert "mode" not in rc and "escalate_below" not in rc


def test_adaptive_skips_the_references_image_rule(registry):
    # quicktext is text-only: a GUIDED criterion on it would be refused with
    # references on the request; an adaptive one without options.reference is not
    # guided (beside one that is — a request whose references would guide nothing
    # is REFERENCES_UNUSED).
    AssessRequest.model_validate({"documents": [TXT], "references": ["r0123456789ab"],
                                  "criteria": [{"name": "x", "options": {
                                      "model": "quicktext", "mode": "adaptive"}},
                                               {"name": "y", "options": {"reference": {}}}]})


def test_a_text_only_escalation_model_is_refused_on_a_photo_without_ocr(use):
    from fastapi import HTTPException

    from api.assess import _check_documents
    from documents.receipt import Upload

    use("reasonertext")
    photo = Upload(raw=_png(), filename="p.png", declared="image/png")
    req = AssessRequest.model_validate({"documents": [TXT], "criteria": [
        {"name": "q", "options": {"model": "quick", "mode": "adaptive"}}]})
    with pytest.raises(HTTPException) as info:
        _check_documents(req, [photo])        # the unit tests run with OCR engine "none"
    assert info.value.status_code == 400
    assert "'q' (escalation model 'reasonertext')" in info.value.detail
    assert "text-only model" in info.value.detail
    # A text document is fine; so is the same photo with a vision escalation model.
    _check_documents(req, [Upload(raw=b"Total due $5", filename="t.txt", declared=None)])
    use("reasoner")
    _check_documents(AssessRequest.model_validate({"documents": [TXT], "criteria": [
        {"name": "q", "options": {"model": "quick", "mode": "adaptive"}}]}), [photo])


def test_criteria_round_trip_through_the_payload(registry):
    from documents.receipt import SubmittedDocument
    from jobs.payloads import build_assess_payload

    req = AssessRequest.model_validate({"documents": [TXT], "criteria": [
        {"name": "adaptive", "options": {"model": "quick", "mode": "adaptive",
                                         "escalate_below": 70, "hint": "presence"}},
        {"name": "plain", "options": {"model": "quick", "mode": "adaptive"}},
        {"name": "fast", "options": {"model": "quick", "mode": "fast"}},
        {"name": "unset", "options": {"hint": "quality"}},
        {"name": "sharpness", "type": "cv"},
    ]})
    payload = build_assess_payload(req, [SubmittedDocument(b"x", "t.txt", None, "txt", 1)])
    again = [CriterionInput.model_validate(c) for c in json.loads(json.dumps(payload["criteria"]))]
    assert [c.resolved_options() for c in again] == [c.resolved_options() for c in req.criteria]
    assert [c.resolved_options().get("escalate_below") for c in again] == [70, None, None, None,
                                                                          None]
    assert [c.is_adaptive() for c in again] == [True, True, False, False, False]
    rebuilt = AssessRequest.model_validate({"documents": [TXT], "criteria": payload["criteria"]})
    assert [c.model_dump() for c in rebuilt.criteria] == payload["criteria"]


def test_identity_drops_mode_and_escalate_below(registry):
    from api.criterion_options import identity
    from api.references import _same_question
    from references.resolve import _same

    unset = CriterionInput.model_validate({"name": "x", "options": {"hint": "presence"}})
    for other in ({"mode": "adaptive", "model": "quick"},
                  {"mode": "adaptive", "model": "quick", "escalate_below": 55}):
        c = CriterionInput.model_validate({"name": "x", "options": {"hint": "presence", **other}})
        assert identity(c.resolved_options(), c.type) == identity(unset.resolved_options(), unset.type)
        assert _same(c, unset) and _same_question(c, unset)


def test_the_escalate_label_is_its_own_scoring_call_kind():
    assert inference_naming.call_kind("escalate/has a house") == "escalate"
    assert "escalate" in inference_naming.CALL_KINDS
    assert inference_naming.call_kind("score/escalate/x") == "score"
    # A rating criterion named "answer/x" escalates as a rating; a typed
    # answer escalates under its own prefix (never measured).
    assert inference_naming.call_kind("escalate/answer/x") == "escalate"
    assert inference_naming.call_kind("escalate_answer/x") == "escalate_answer"
    labels = [p for p, _ in inference_naming._KIND_PREFIXES]
    assert labels.index("escalate/") < labels.index("score/")


def test_the_literal_mode_spells_out_its_config_tuple():
    import typing

    from vocabulary import modality

    assert typing.get_args(modality.Mode) == modality.MODES
    assert "adaptive" in modality.MODES and modality.READOUT_MODES == ("fast", "adaptive")
    assert modality.PROMPT_STYLES == ("reasoned", "fast")      # adaptive has no prompt of its own


# ---------------------------------------------------------------------------
# The flow, end to end through analyze_document
# ---------------------------------------------------------------------------


def _detail(entry: dict) -> dict:
    return entry["detail"]


def test_a_confident_readout_stands(registry, monkeypatch):
    model = Scripted(CONFIDENT_9)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entries(_analyze(_png(), "p.png", [_ac(hint="presence")]))["has a house"]
    assert entry["status"] == "ok" and entry["score"] == 10 and entry["verdict"] == "PASS"
    assert entry["confidence"] == 98
    assert entry["reason"].startswith("Fast readout (no reasoning): PASS 0.98")
    detail = _detail(entry)
    assert detail["mode"] == "fast" and detail["model"] == "quick"
    assert detail["confidence"]["source"] == "readout"
    assert detail["escalation"] == {"escalated": False, "model": "reasoner", "threshold": 80,
                                    "signal": 98, "why": None, "error": None, "fast": None}
    assert entry["options_used"]["mode"] == "adaptive"
    assert "escalate_below" not in entry["options_used"]
    assert [m for m, _ in model.calls] == ["quick"] and len(model.readouts()) == 1


def test_low_confidence_escalates_to_the_reasoned_call(registry, monkeypatch):
    model = Scripted(UNSURE)
    monkeypatch.setattr(transport, "_send", model)
    rows = []

    class Store:
        async def record(self, row):
            rows.append(row)

    monkeypatch.setattr(ledger, "usage_store", Store())
    before = _escalations("reasoner", "confidence", "ok")
    entry = _entries(_analyze(_png(), "p.png", [_ac(hint="presence")]))["has a house"]
    assert entry["status"] == "ok"
    assert (entry["score"], entry["verdict"], entry["confidence"]) == (2, "FAIL", 70)
    assert entry["reason"] == "escalated: no"
    detail = _detail(entry)
    assert detail["mode"] == "reasoned" and detail["model"] == "reasoner"
    assert tuple(detail["confidence"]) == confidence_assessment.BLOCK_KEYS
    assert detail["confidence"]["source"] == "stated" and detail["confidence"]["stated"] == 70
    assert detail["escalation"] == {
        "escalated": True, "model": "reasoner", "threshold": 80, "signal": 60,
        "why": "confidence 60 < 80", "error": None,
        # `label` is a label answer's, `count` a hits answer's (phase 3b); null for the rating.
        "fast": {"model": "quick", "score": 10, "verdict": "PASS", "confidence": 60,
                 "label": None, "count": None, "coverage": 1.0},
    }
    assert [m for m, _ in model.calls] == ["quick", "reasoner"]
    assert [(r["kind"], r["label"], r["model_id"]) for r in rows] == [
        ("fast", "fast/has a house", "quick"),
        ("escalate", "escalate/has a house", "reasoner"),
    ]
    assert _escalations("reasoner", "confidence", "ok") == before + 1
    # The escalation is today's reasoned scoring call, on the escalation model.
    _, prompt = model.reasoned()[0]
    assert prompt["model"] == "reasoner-model"
    assert prompt["response_format"] == {"type": "json_object"} and prompt["max_tokens"] == 100
    assert "Score this one criterion" in _user_text(prompt)


@pytest.mark.parametrize("top, escalate_below, model_id, escalated", [
    (NINETY, None, "quick", False),          # 90 >= the entry's default 80
    (NINETY, None, "thresholded", True),     # 90 < the entry's 95
    (NINETY, 95, "quick", True),             # the criterion's own threshold wins …
    (NINETY, 50, "thresholded", False),      # … both ways
    (CONFIDENT_9, 99, "quick", True),
    (UNSURE, 60, "quick", False),            # at the threshold: stands (escalates UNDER it)
    (UNSURE, 0, "quick", False),             # 0: never on confidence
])
def test_the_threshold_is_the_criterions_else_its_models(registry, monkeypatch, top,
                                                         escalate_below, model_id, escalated):
    monkeypatch.setattr(transport, "_send", Scripted(top))
    options = {"model": model_id}
    if escalate_below is not None:
        options["escalate_below"] = escalate_below
    entry = _entries(_analyze(_png(), "p.png", [_ac(**options)]))["has a house"]
    escalation = _detail(entry)["escalation"]
    expected = escalate_below if escalate_below is not None else (95 if model_id == "thresholded"
                                                                  else 80)
    assert escalation["threshold"] == expected
    assert escalation["escalated"] is escalated
    assert _detail(entry)["mode"] == ("reasoned" if escalated else "fast")
    if escalate_below is not None:
        assert entry["options_used"]["escalate_below"] == escalate_below


@pytest.mark.parametrize("model_id, top, why, prefix", [
    ("quick", LOW_COVERAGE, "incomplete", "readout incomplete: coverage 0.20 < 0.5"),
    ("capped", SPREAD, "cap", "probability cap reached: 5 of 10 labels"),
])
def test_an_unreadable_readout_escalates(registry, monkeypatch, model_id, top, why, prefix):
    model = Scripted(top)
    monkeypatch.setattr(transport, "_send", model)
    before = _escalations("reasoner", why, "ok")
    entry = _entries(_analyze(_png(), "p.png", [_ac(model=model_id)]))["has a house"]
    assert entry["status"] == "ok" and entry["score"] == 2
    escalation = _detail(entry)["escalation"]
    assert escalation["escalated"] is True and escalation["signal"] is None
    assert escalation["why"].startswith(prefix)
    assert "use mode" not in escalation["why"]         # the summary, without the remedy
    fast = escalation["fast"]
    assert (fast["model"], fast["score"], fast["verdict"], fast["confidence"]) == (
        model_id, None, None, None)
    assert fast["coverage"] == pytest.approx(0.2 if why == "incomplete" else 0.6, abs=1e-4)
    assert _escalations("reasoner", why, "ok") == before + 1
    assert len(model.readouts()) == 1                   # never retried
    # The page's tally names the same reason as the metric's label.
    tally = _detail(entry)["escalations"]
    assert (tally["units"], tally["escalated"], tally["readout_failed"]) == (1, 1, 1)
    assert tally["why"] == {"confidence": 0, "incomplete": 0, "cap": 0, why: 1}


def test_a_readout_without_logprobs_escalates_with_no_coverage(registry, monkeypatch):
    async def send(prompt):
        spec = transport._target.get()
        if is_readout(prompt):
            return {"choices": [{"message": {"content": "9"}, "finish_reason": "length"}]}
        assert spec.id == "reasoner"
        return {"choices": [{"message": {"content": json.dumps(
            {"score": 8, "verdict": "PASS", "confidence": 75, "reason": "seen"})}}]}

    monkeypatch.setattr(transport, "_send", send)
    entry = _entries(_analyze(_png(), "p.png", [_ac()]))["has a house"]
    escalation = _detail(entry)["escalation"]
    assert entry["score"] == 8 and escalation["escalated"] is True
    assert escalation["why"].startswith("readout incomplete: the response carried no token")
    assert escalation["fast"]["coverage"] is None


def test_a_failed_escalation_keeps_a_complete_readout(registry, monkeypatch):
    model = Scripted(UNSURE, fail={"reasoner"})
    monkeypatch.setattr(transport, "_send", model)
    before = _escalations("reasoner", "confidence", "failed")
    entry = _entries(_analyze(_png(), "p.png", [_ac()]))["has a house"]
    assert entry["status"] == "ok" and entry["complete"] is not False
    assert (entry["score"], entry["verdict"], entry["confidence"]) == (10, "PASS", 60)
    detail = _detail(entry)
    assert detail["mode"] == "fast" and detail["model"] == "quick"
    escalation = detail["escalation"]
    assert escalation["escalated"] is False and escalation["fast"] is None
    assert escalation["why"] == "confidence 60 < 80" and escalation["signal"] == 60
    assert escalation["error"].startswith("model 'reasoner' call failed:")
    assert _escalations("reasoner", "confidence", "failed") == before + 1
    assert [m for m, _ in model.calls] == ["quick", "reasoner"]   # an HTTP error: no retry


def test_an_unreadable_readout_whose_escalation_failed_errors_the_unit(registry, monkeypatch):
    model = Scripted(LOW_COVERAGE, fail={"reasoner"})
    monkeypatch.setattr(transport, "_send", model)
    before = _escalations("reasoner", "incomplete", "failed")
    entry = _entries(_analyze(_png(), "p.png", [_ac()]))["has a house"]
    assert entry["status"] == "error"
    assert entry["error"].startswith("readout incomplete: coverage 0.20 < 0.5")
    assert "— and the escalation to model 'reasoner' failed: model 'reasoner' call failed" \
        in entry["error"]
    assert _escalations("reasoner", "incomplete", "failed") == before + 1


def test_an_escalation_model_unavailable_at_run_time_keeps_the_readout(use, monkeypatch):
    use("keyed")                     # submitted elsewhere; unavailable when it runs
    model = Scripted(UNSURE)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entries(_analyze(_png(), "p.png", [_ac()]))["has a house"]
    escalation = _detail(entry)["escalation"]
    assert entry["status"] == "ok" and escalation["escalated"] is False
    assert escalation["error"].startswith("escalation model 'keyed' is unavailable: its API key")
    assert [m for m, _ in model.calls] == ["quick"]


def test_the_escalation_uses_its_models_text_budget(registry, monkeypatch):
    model = Scripted(UNSURE)
    monkeypatch.setattr(transport, "_send", model)
    text = "Total due $5. " + "x" * 200
    doc = loading.load_document_bytes(text.encode(), "t.txt", None, keep_source=True)
    entry = _entries(asyncio.run(pipeline.analyze_document(doc, [_ac()])))["has a house"]
    assert _detail(entry)["escalation"]["escalated"] is True
    (_, readout), = model.readouts()
    (_, escalate), = model.reasoned()
    assert text.strip() in _user_text(readout)              # quick's budget is 1000
    assert text[:20] in _user_text(escalate) and text[:21] not in _user_text(escalate)
    assert "[text truncated at the configured character budget]" in _user_text(escalate)
    assert _detail(entry)["text_sent"] == {"chars": 20, "truncated": True, "budget": 20,
                                           "source": _detail(entry)["text_sent"]["source"]}
    assert _detail(entry)["image_sent"] is False


def test_the_escalation_sends_the_page_only_to_a_vision_model(use, monkeypatch):
    use("reasoner")
    model = Scripted(UNSURE)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entries(_analyze(_png(), "p.png", [_ac()]))["has a house"]
    (_, escalate), = model.reasoned()
    assert any(part["type"] == "image_url" for part in escalate["messages"][1]["content"])
    assert _detail(entry)["image_sent"] is True
    # A text-only escalation model on a photo with no text: it cannot answer,
    # so the complete readout stands, saying why.
    use("reasonertext")
    model = Scripted(UNSURE)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entries(_analyze(_png(), "p.png", [_ac()]))["has a house"]
    escalation = _detail(entry)["escalation"]
    assert escalation["escalated"] is False
    assert escalation["error"] == config.ESCALATION_NO_TEXT.format(
        model="reasonertext", source=_detail(entry)["text_sent"]["source"])
    assert not model.reasoned()


def test_the_escalation_is_measured_per_its_confidence_method(use, monkeypatch):
    use("slow")                      # confidence.method logprobs
    model = Scripted(UNSURE)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entries(_analyze(_png(), "p.png", [_ac()]))["has a house"]
    (_, escalate), = model.reasoned()
    assert escalate["logprobs"] is True and escalate["top_logprobs"] == 20
    block = _detail(entry)["confidence"]
    assert block["method"] == "logprobs" and block["note"]       # nothing came back to read


def _same_but_scored(monkeypatch, make_send, score_false: dict, **override) -> tuple[dict, dict]:
    """The entry of ``score_false`` (a ``score: false`` criterion) and of the same criterion with
    ``score: true``, each run alone with a fresh ``make_send()``: score only leaves the overall
    (ZT-603), so everything else an entry reports is the same."""
    entries = []
    for score in (False, True):
        monkeypatch.setattr(transport, "_send", make_send())
        c = CriterionInput.model_validate({**score_false, "score": score, **override})
        entries.append(_entries(_analyze(_png(), "p.png", [c]))[c.name])
    return entries[0], entries[1]


def _without_scored(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if k != "scored"}


def test_score_false_keeps_the_escalations_judgement(registry, monkeypatch):
    from llm import boxes as llm_boxes

    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)
    model = Scripted(UNSURE, answer=(9, "PASS", 70, "the escalation saw it"))
    monkeypatch.setattr(transport, "_send", model)
    raw = {"name": "has a house", "score": False, "options": {
        "hint": "presence", "boxes": True, "model": "quick", "mode": "adaptive"}}
    c = CriterionInput.model_validate(raw)
    entry = _entries(_analyze(_png(), "p.png", [c]))["has a house"]
    # Nothing is withheld: the escalation's score and verdict stand, with its confidence.
    assert (entry["score"], entry["verdict"]) == (9, "PASS") and entry["confidence"] is not None
    assert entry["scored"] is False
    detail = _detail(entry)
    assert detail["value"] == 9 and detail["confidence"] is not None
    escalation = detail["escalation"]
    assert escalation["escalated"] is True and escalation["signal"] is not None
    assert escalation["why"] == config.ESCALATION_WHY_CONFIDENCE.format(signal=escalation["signal"],
                                                                        threshold=80)
    fast = escalation["fast"]
    assert fast["model"] == "quick" and None not in (fast["score"], fast["verdict"], fast["confidence"])
    assert entry["reason"] == "the escalation saw it"           # a model-written reason stays
    # The box loop ran on the criterion's OWN model, reasoned, gated on the
    # escalated answer.
    loop = [(m, p) for m, p in model.reasoned() if "CRITERION:" not in _user_text(p)]
    assert loop and {m for m, _ in loop} == {"quick"}
    for _, prompt in loop:
        assert prompt["response_format"] == {"type": "json_object"}
        assert prompt["chat_template_kwargs"] == {"reasoning_effort": "low"}
    assert entry["localization"]["accepted_attempt"] == 1


def test_score_false_on_a_readout_that_stood(registry, monkeypatch):
    from llm import boxes as llm_boxes

    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)
    raw = {"name": "has a house", "options": {
        "hint": "presence", "boxes": True, "model": "quick", "mode": "adaptive"}}
    entry, scored = _same_but_scored(monkeypatch, lambda: Scripted(CONFIDENT_9), raw)
    # The band line, the readout's judgement and its signal — as with score: true.
    assert entry["reason"].startswith("Fast readout (no reasoning): PASS ")
    assert entry["verdict"] == "PASS" and entry["score"] is not None
    escalation = _detail(entry)["escalation"]
    assert escalation["escalated"] is False and escalation["signal"] == entry["confidence"]
    assert _without_scored(entry) == _without_scored(scored)
    assert (entry["scored"], scored["scored"]) == (False, True)


def _unparseable(top):
    """A scripted ``_send``: readouts get ``top``; every scoring answer states a
    verdict and a confidence but no score, so it never parses."""
    async def send(prompt):
        if is_readout(prompt):
            return readout_response(top)
        body = {"verdict": "PASS", "confidence": 95, "reason": "clearly a house, PASS"}
        return {"choices": [{"message": {"content": json.dumps(body)}, "finish_reason": "stop"}]}

    return send


@pytest.mark.parametrize("score", [True, False])
def test_an_unparseable_escalation_is_quoted_whatever_score_says(registry, monkeypatch, score):
    """The parse failure's own message quotes the answer's start — its verdict and confidence —
    under score: false too (nothing is withheld); the readout's answer stands."""
    monkeypatch.setattr(transport, "_send", _unparseable(UNSURE))
    c = CriterionInput.model_validate({"name": "has a house", "score": score, "options": {
        "hint": "presence", "model": "quick", "mode": "adaptive"}})
    entry = _entries(_analyze(_png(), "p.png", [c]))["has a house"]
    assert entry["status"] == "ok"
    escalation = _detail(entry)["escalation"]
    assert escalation["escalated"] is False
    assert escalation["error"].startswith("model 'reasoner''s answer could not be parsed")
    assert "'verdict': 'PASS'" in escalation["error"]
    assert entry["verdict"] is not None and entry["reason"].startswith("Fast readout (no reasoning): ")


def test_an_unreadable_readout_with_an_unparseable_escalation_under_score_false(registry,
                                                                             monkeypatch):
    monkeypatch.setattr(transport, "_send", _unparseable(LOW_COVERAGE))
    c = CriterionInput.model_validate({"name": "has a house", "score": False, "options": {
        "hint": "presence", "model": "quick", "mode": "adaptive"}})
    entry = _entries(_analyze(_png(), "p.png", [c]))["has a house"]
    assert entry["status"] == "error"
    # The call's own message, as under score: true.
    assert "model 'reasoner''s answer could not be parsed" in entry["error"]
    assert "'verdict': 'PASS'" in entry["error"]


def test_the_adaptive_detail_matches_its_declaration(registry, monkeypatch):
    from api.criterion_specs import specs

    spec = specs()["llm"]
    for top in (CONFIDENT_9, UNSURE):
        monkeypatch.setattr(transport, "_send", Scripted(top))
        detail = _detail(_entries(_analyze(_png(), "p.png", [_ac()]))["has a house"])
        assert set(detail) <= set(spec.fields) and spec.required() <= set(detail)
        assert tuple(detail["escalation"]) == llm_eval.ESCALATION_KEYS
        if detail["escalation"]["fast"] is not None:
            assert tuple(detail["escalation"]["fast"]) == llm_eval.ESCALATION_FAST_KEYS
        assert tuple(detail["escalations"]) == llm_eval.ESCALATIONS_KEYS
        assert tuple(detail["escalations"]["why"]) == llm_eval.ESCALATIONS_WHY_KEYS
    field = spec.fields["escalation"]
    assert field.kind == "object" and field.when and not field.stable
    for key in llm_eval.ESCALATION_KEYS + llm_eval.ESCALATION_FAST_KEYS:
        assert key in field.description, key
    # The tally: present on the same condition, REBUILT (never stable), by
    # the combiner declared beside it; served as `rebuilt: true`.
    tally = spec.fields["escalations"]
    assert tally.kind == "object" and tally.when == field.when and not tally.stable
    assert tally.rebuild is llm_eval.combine_escalations
    # ... beside a hits / label answer's detail.answer (llm_eval.combine_answers) and every
    # type's detail.unit (results.specification.combine_unit).
    assert spec.rebuilt() == {"escalations", "answer", "unit"}
    assert spec.as_dict()["fields"]["escalations"]["rebuilt"] is True
    for key in llm_eval.ESCALATIONS_KEYS + llm_eval.ESCALATIONS_WHY_KEYS:
        assert key in tally.description, key


def test_a_criterion_without_adaptive_carries_no_new_key(registry, monkeypatch):
    monkeypatch.setattr(transport, "_send", Scripted(CONFIDENT_9,
                                                     answer=(9, "PASS", 80, "reasoned")))
    result = _analyze(_png(), "p.png", [
        CriterionInput.model_validate({"name": "plain", "options": {"model": "quick"}}),
        CriterionInput.model_validate({"name": "fast", "options": {"model": "quick",
                                                                    "mode": "fast"}}),
    ])
    for name in ("plain", "fast"):
        entry = _entries(result)[name]
        assert "escalation" not in entry["detail"] and "escalate_below" not in entry["options_used"]
        assert "escalations" not in entry["detail"]
    plain = _entries(result)["plain"]
    assert "mode" not in plain["detail"] and "mode" not in plain["options_used"]
    # Every result's detail gains `unit` (ZT-603 phase 3b) — the one new key.
    assert list(plain["detail"]) == ["metric", "value", "hint", "model", "image_sent",
                                     "text_sent", "confidence", "unit"]


@pytest.mark.parametrize("key, digest", sorted(REASONED_BODY_PINS.items()))
def test_the_escalation_env_var_changes_no_body(key, digest):
    """Naming an escalation model changes nothing a request carries."""
    data = yaml.safe_load(DEFAULT_PATH.read_text(encoding="utf-8"))
    reg = parse_registry(data, env={ENV: "qwen3.8-solo"})
    model_id, kind = key
    assert _hash(reg.get(model_id).body([{"role": "user", "content": "x"}], kind)) == digest


# ---------------------------------------------------------------------------
# Across pages and documents: detail.escalations
# ---------------------------------------------------------------------------


def _marked_doc(first: int, count: int, filename: str = "scan.pdf"):
    """A ``count``-page PDF-kind document whose page k's native text starts
    with ``page-<first + k>-marker`` — what :class:`PerPage` reads a page
    off (20+ characters, so ``ocr: auto`` keeps the native text, no OCR; the
    marker survives the escalation model's 20-character budget)."""
    from common.documents import Document, Page

    pages = [
        Page(index=k, image_bgr=np.full((300, 400, 3), 170, dtype=np.uint8), width=400,
             height=300, text=f"page-{first + k}-marker: the account number is printed here.",
             text_source="native")
        for k in range(count)
    ]
    return Document(kind="pdf", filename=filename, pages=pages)


class PerPage:
    """A scripted ``_send`` keyed by the PAGE (units run concurrently, so not
    by call order): a readout gets ``tops[page]`` (else CONFIDENT_9, which
    stands); a reasoned call — the escalation, or a reasoned criterion's
    scoring call — ``answer``, or a connection error on a page in
    ``fail``."""

    def __init__(self, tops: dict, *, fail=(), answer=(2, "FAIL", 70, "escalated: no")):
        self.tops, self.fail, self.answer = tops, set(fail), answer

    async def __call__(self, prompt):
        page = int(re.search(r"page-(\d+)-marker", _user_text(prompt)).group(1))
        if is_readout(prompt):
            return readout_response(self.tops.get(page, CONFIDENT_9))
        if page in self.fail:
            raise httpx.ConnectError("connection refused")
        body = dict(zip(("score", "verdict", "confidence", "reason"), self.answer))
        return {"choices": [{"message": {"content": json.dumps(body)}, "finish_reason": "stop"}]}


def _run(docs, criteria) -> dict:
    return asyncio.run(pipeline.analyze_document(docs, criteria))


# Five pages, two escalated: page 1 on confidence (60 < 80), page 3 on an
# incomplete readout; the rest stand.
FIVE_PAGES = {1: UNSURE, 3: LOW_COVERAGE}
TWO_OF_FIVE = {
    "units": 5, "escalated": 2, "escalation_failed": 0, "readout_failed": 1,
    "why": {"confidence": 1, "incomplete": 1, "cap": 0}, "models": ["reasoner"],
    "summary": "escalated on 2 of 5 pages",
}


@pytest.mark.parametrize("rule", ["mean", "any", "worst", "all"])
def test_a_criterion_over_five_pages_counts_its_escalations(registry, monkeypatch, rule):
    """The criterion's detail.escalations is rebuilt from ALL five pages
    under every rule — never the chosen page's (any / worst / all keep that
    page's detail whole otherwise) nor the first's (mean keeps its stable
    keys)."""
    monkeypatch.setattr(transport, "_send", PerPage(FIVE_PAGES))
    entry = _entries(_run(_marked_doc(0, 5), [_ac(aggregate=rule)]))["has a house"]
    assert entry["status"] == "ok" and entry["complete"] is True
    detail = _detail(entry)
    assert (detail["aggregate"]["rule"], detail["aggregate"]["level"]) == (rule, "pages")
    assert detail["escalations"] == TWO_OF_FIVE
    assert tuple(detail["escalations"]) == llm_eval.ESCALATIONS_KEYS
    # Each page keeps its own tally (units 1) beside its escalation block.
    pages = [unit["detail"]["escalations"] for unit in entry["items"]]
    assert [(t["units"], t["escalated"]) for t in pages] == [(1, 0), (1, 1), (1, 0), (1, 1), (1, 0)]
    assert pages[1]["why"]["confidence"] == 1 and pages[3]["why"]["incomplete"] == 1
    assert pages[3]["readout_failed"] == 1 and pages[1]["readout_failed"] == 0
    assert pages[0]["summary"] == "escalated on 0 of 1 page"
    assert [unit["detail"]["escalation"]["escalated"] for unit in entry["items"]] == [
        False, True, False, True, False]
    if rule == "mean":
        assert "escalation" not in detail                      # per page: items[] only
        assert detail["model"] == "quick" and detail["mode"] == "fast"     # the first page's
    else:
        chosen = "item 0" if rule == "any" else "item 1"       # the first on a tie
        assert detail["aggregate"]["from"] == chosen
        own = entry["items"][int(chosen.split()[1])]["detail"]
        assert detail["escalation"] == own["escalation"]       # the chosen page's, whole …
        assert own["escalations"]["units"] == 1                # … but not its tally


@pytest.mark.parametrize("rules", [
    "mean", "worst",
    {"pages": "mean", "documents": "any"},
    {"pages": "any", "documents": "mean"},
])
def test_two_documents_add_their_pages_never_count_documents(registry, monkeypatch, rules):
    """Document a (pages 0-2) escalates page 0, document b (pages 3-4) page
    4: each document's tally counts its pages, and the criterion's adds
    them — 5 units, the pages, not 2 documents."""
    captured = []
    real = pipeline.aggregate_criterion

    def capture(c, units, groups):
        captured.append(real(c, units, groups))
        return captured[-1]

    monkeypatch.setattr(pipeline, "aggregate_criterion", capture)
    monkeypatch.setattr(transport, "_send", PerPage({0: UNSURE, 4: LOW_COVERAGE}))
    docs = [_marked_doc(0, 3, "a.pdf"), _marked_doc(3, 2, "b.pdf")]
    entry = _entries(_run(docs, [_ac(aggregate=rules)]))["has a house"]
    detail = _detail(entry)
    assert detail["aggregate"]["level"] == "documents"
    assert detail["escalations"] == TWO_OF_FIVE
    (aggregated,) = captured
    per_document = [o.detail["escalations"] for o in aggregated.per_document]
    assert [(t["units"], t["escalated"], t["why"]) for t in per_document] == [
        (3, 1, {"confidence": 1, "incomplete": 0, "cap": 0}),
        (2, 1, {"confidence": 0, "incomplete": 1, "cap": 0}),
    ]
    assert [t["summary"] for t in per_document] == [
        "escalated on 1 of 3 pages", "escalated on 1 of 2 pages"]
    assert aggregated.final.detail["escalations"] == TWO_OF_FIVE


def test_a_single_page_criterion_reads_the_same_key(registry, monkeypatch):
    """One page passes straight through: the criterion's detail IS the
    page's, tally included (units 1, the singular noun)."""
    monkeypatch.setattr(transport, "_send", PerPage({0: UNSURE}))
    entry = _entries(_run(_marked_doc(0, 1), [_ac()]))["has a house"]
    detail = _detail(entry)
    assert "aggregate" not in detail and detail == entry["items"][0]["detail"]
    assert detail["escalations"] == {
        "units": 1, "escalated": 1, "escalation_failed": 0, "readout_failed": 0,
        "why": {"confidence": 1, "incomplete": 0, "cap": 0}, "models": ["reasoner"],
        "summary": "escalated on 1 of 1 page",
    }
    monkeypatch.setattr(transport, "_send", PerPage({}))
    stood = _detail(_entries(_run(_marked_doc(0, 1), [_ac()]))["has a house"])
    assert stood["escalations"] == {
        "units": 1, "escalated": 0, "escalation_failed": 0, "readout_failed": 0,
        "why": {"confidence": 0, "incomplete": 0, "cap": 0}, "models": [],
        "summary": "escalated on 0 of 1 page",
    }


def test_score_false_keeps_the_counts(registry, monkeypatch):
    """Under ``score: false`` nothing goes (ZT-603): the judgement (value, each page's signal
    and readout) and the counts all stay, as with ``score: true``."""
    entries = {}
    for score in (False, True):
        monkeypatch.setattr(transport, "_send", PerPage(FIVE_PAGES))
        c = CriterionInput.model_validate({"name": "has a house", "score": score, "options": {
            "hint": "presence", "model": "quick", "mode": "adaptive"}})
        entries[score] = _entries(_run(_marked_doc(0, 5), [c]))["has a house"]
    entry = entries[False]
    assert entry["status"] == "ok" and entry["score"] is not None and entry["scored"] is False
    detail = _detail(entry)
    assert detail["value"] == entry["score"] and detail["escalations"] == TWO_OF_FIVE
    # Each page's signal is reported (null only where the readout itself could not be read).
    assert sum(unit["detail"]["escalation"]["signal"] is not None for unit in entry["items"]) >= 4
    signal = entry["items"][1]["detail"]["escalation"]["signal"]
    assert entry["items"][1]["detail"]["escalation"]["why"] == config.ESCALATION_WHY_CONFIDENCE.format(
        signal=signal, threshold=80)
    assert {k: v for k, v in entry.items() if k != "scored"} == {
        k: v for k, v in entries[True].items() if k != "scored"}


def test_a_failed_escalation_is_counted_and_an_errored_page_is_not(registry, monkeypatch):
    """Page 0 stands; page 1 is unsure and its escalation fails (its readout
    stands: counted as escalation_failed); page 2 is incomplete and
    escalates; page 3 is incomplete AND its escalation fails — the page
    errors and, as from the aggregate's score and `values`, is excluded."""
    monkeypatch.setattr(transport, "_send", PerPage(
        {1: UNSURE, 2: LOW_COVERAGE, 3: LOW_COVERAGE}, fail={1, 3}))
    entry = _entries(_run(_marked_doc(0, 4), [_ac(aggregate="mean")]))["has a house"]
    assert entry["status"] == "ok" and entry["complete"] is False
    assert [unit["status"] for unit in entry["items"]] == ["ok", "ok", "ok", "error"]
    assert "(1 item(s) errored and are excluded)" in entry["reason"]
    assert _detail(entry)["escalations"] == {
        "units": 3, "escalated": 1, "escalation_failed": 1, "readout_failed": 1,
        "why": {"confidence": 1, "incomplete": 1, "cap": 0}, "models": ["reasoner"],
        "summary": "escalated on 1 of 3 pages and 1 escalation failed",
    }
    assert list(_detail(entry)["aggregate"]["values"]) == ["item 0", "item 1", "item 2"]


def test_the_summary_is_configs_wording_and_the_levels_nest():
    stood = llm_eval._unit_escalations()
    failed = llm_eval._unit_escalations(why="confidence")
    capped = llm_eval._unit_escalations(why="cap", answered_by="reasoner", readout_failed=True)
    assert failed["summary"] == "escalated on 0 of 1 page and 1 escalation failed"
    three = llm_eval.combine_escalations([failed, failed, stood])
    assert three["summary"] == (
        config.ESCALATIONS_SUMMARY.format(
            escalated=0, units=3, unit_noun=config.ESCALATIONS_UNIT_NOUNS[1])
        + config.ESCALATIONS_SUMMARY_FAILED.format(
            failed=2, failed_noun=config.ESCALATIONS_FAILED_NOUNS[1])
    ) == "escalated on 0 of 3 pages and 2 escalations failed"
    # A document's tally combines like its pages: (a + b) + c == a + b + c.
    assert llm_eval.combine_escalations([three, capped]) == llm_eval.combine_escalations(
        [failed, failed, stood, capped])
    four = llm_eval.combine_escalations([three, capped])
    assert four["why"] == {"confidence": 2, "incomplete": 0, "cap": 1}
    assert four["models"] == ["reasoner"]
    assert four["summary"] == "escalated on 1 of 4 pages and 2 escalations failed"


# The detail a reasoned criterion over two documents of 3 and 2 pages
# (pages mean, documents any; every page answering 9) had before
# detail.escalations existed — no rebuilt key may appear or move a byte.
# Every level's detail.unit (ZT-603 phase 3b): the documents any's result (the kept pages
# mean of 9s), and every page's own unit handed up, nested under its document's mean.
_UNIT_9 = {"type": "rating", "point": 9, "distribution": [{"lo": 9, "hi": 9, "p": 1.0}],
           "bands": {"PASS": 1.0, "MARGINAL": 0.0, "FAIL": 0.0, "unsettled": 0.0}}
_MEAN_9 = {"type": "rating", "point": 9, "rule": "mean"}
REASONED_TWO_DOCUMENTS = {
    "metric": "score", "hint": "auto", "model": "quick", "image_sent": True, "value": 9.0,
    "unit": {"type": "rating", "point": 9, "rule": "any"},
    "aggregate": {"rule": "any", "level": "documents", "from": "document 0",
                  "values": {"document 0": 9.0, "document 1": 9.0},
                  "units": {"document 0": {**_MEAN_9, "units": {f"item {i}": _UNIT_9 for i in (0, 1, 2)}},
                            "document 1": {**_MEAN_9, "units": {f"item {i}": _UNIT_9 for i in (3, 4)}}}},
}


@pytest.mark.parametrize("mode", [None, "reasoned", "fast"])
def test_a_criterion_without_adaptive_has_no_tally_across_pages(registry, monkeypatch, mode):
    monkeypatch.setattr(transport, "_send", PerPage({1: UNSURE},
                                                    answer=(9, "PASS", 80, "reasoned")))
    options = {"model": "quick", "aggregate": {"pages": "mean", "documents": "any"}}
    if mode is not None:
        options["mode"] = mode
    c = CriterionInput.model_validate({"name": "has a house", "options": options})
    docs = [_marked_doc(0, 3, "a.pdf"), _marked_doc(3, 2, "b.pdf")]
    entry = _entries(_run(docs, [c]))["has a house"]
    for detail in [entry["detail"]] + [unit["detail"] for unit in entry["items"]]:
        assert "escalations" not in detail and "escalation" not in detail
    if mode is None:
        assert json.dumps(entry["detail"]) == json.dumps(REASONED_TWO_DOCUMENTS)
    else:
        assert list(entry["detail"]) == ["metric", "hint", "model", "image_sent", "mode", "value",
                                         "unit", "aggregate"]
        assert entry["detail"]["mode"] == mode


# ---------------------------------------------------------------------------
# References: guided only with options.reference (test_reference_guidance.py pins how)
# ---------------------------------------------------------------------------


def test_an_adaptive_criterion_without_options_reference_gets_no_guide(registry):
    from analysis.references import JobReferences

    for mode in ("explicit", "auto"):
        refs = JobReferences(plan={"mode": mode, "criteria": {}})
        assert refs.guide(_ac(), 0) is None
        assert not refs.needs_selection(_ac())
        guided = _ac(reference={})
        assert guided.uses_references() and refs.needs_selection(guided) is (mode == "auto")


def test_an_adaptive_unit_without_options_reference_in_a_request_with_references(registry,
                                                                              monkeypatch):
    monkeypatch.setattr(transport, "_send", Scripted(UNSURE))
    entry = _entries(_analyze(_png(), "p.png", [_ac()],
                              references_plan={"mode": "explicit", "criteria": {}}))["has a house"]
    assert "reference" not in _detail(entry)
    assert _detail(entry)["escalation"]["escalated"] is True


def test_explicit_adaptive_criteria_on_post_references_are_accepted(registry):
    """ZT-603 phase 7a: POST /references takes an adaptive criterion as sent."""
    from api.reference_schemas import ReferenceRequest

    request = ReferenceRequest.model_validate({
        "document": {"type": "base64", "data": base64.b64encode(_png()).decode()},
        "criteria": [{"name": "x", "options": {"model": "quick", "mode": "adaptive",
                                               "escalate_below": 70}}],
    })
    (c,) = request.criteria
    assert c.is_adaptive() and c.options.escalate_below == 70


def test_from_job_keeps_mode_and_escalate_below(registry):
    from api.references import _as_reference_criterion

    c = _ac(escalate_below=70)
    assert _as_reference_criterion(c) is c
    again = CriterionInput.model_validate(c.model_dump())      # validates as stored
    assert again.resolved_options() == c.resolved_options() and again.is_adaptive()


@pytest.mark.parametrize("unit, reason", [
    # Escalated: the escalation model's reasoned answer — its reason is the model's.
    ({"status": "ok", "method": "llm", "score": 9, "verdict": "PASS", "reason": "reasoned",
      "detail": {"mode": "reasoned", "escalation": {"escalated": True}}}, "reasoned"),
    # The readout stood: its reason is the service's sentence — never the answer key's.
    ({"status": "ok", "method": "llm", "score": 9, "verdict": "PASS",
      "reason": "Fast readout (no reasoning): …",
      "detail": {"mode": "fast", "escalation": {"escalated": False}}}, None),
])
def test_a_readouts_reason_never_becomes_the_expected_reason(registry, unit, reason):
    from references.finalize import observed_expected

    expected = observed_expected(_ac(), unit)
    assert expected["answer"] == {"type": "rating", "score": 9}
    assert expected["reason"] == reason
    assert expected["reason_source"] == ("model" if reason else None)
    # An errored unit holds no answer.
    assert observed_expected(_ac(), {"status": "error", "detail": {}}) is None


# ---------------------------------------------------------------------------
# (Postgres) through the API: from_job against an adaptive job
# ---------------------------------------------------------------------------

HOUSE = "has a house"
ROOF = "has a roof"


@pytest.fixture(scope="module")
def client(need_postgres):
    from fastapi.testclient import TestClient

    import main

    with TestClient(main.app) as c:
        yield c


def test_from_job_copies_an_adaptive_unit_whole_escalated_or_not(client, monkeypatch):
    from llm import boxes as llm_boxes

    previous = use_registry(load_registry(env={}))   # escalation: muse-glimmer
    try:
        monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
        monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)
        model = Scripted(tops={HOUSE: CONFIDENT_9, ROOF: UNSURE},
                         answer=(9, "PASS", 85, "the escalation reasoned"))
        monkeypatch.setattr(transport, "_send", model)
        doc = {"type": "base64", "data": base64.b64encode(_png()).decode("ascii"),
               "filename": "house.png"}
        options = {"hint": "presence", "boxes": True, "model": "qwen3.8-solo",
                   "mode": "adaptive", "escalate_below": 75}
        r = client.post("/assess", json={"document": doc, "criteria": [
            {"name": HOUSE, "options": options}, {"name": ROOF, "options": options}]})
        assert r.status_code == 202, r.text
        job = _wait(client, f"/jobs/{r.json()['job_id']}", ("completed", "failed"), "phase")
        assert job["phase"] == "completed", job
        per = job["result"]["assessment"]["per_criterion_scores"]
        assert per[HOUSE]["detail"]["escalation"]["escalated"] is False
        assert per[ROOF]["detail"]["escalation"]["escalated"] is True
        assert per[ROOF]["detail"]["model"] == "muse-glimmer"
        stored = {c["name"]: c for c in job["result"]["request"]["criteria"]}
        assert stored[HOUSE]["options"]["escalate_below"] == 75

        model.calls.clear()
        r = client.post("/references", json={"from_job": job["job_id"], "description": "x"})
        assert r.status_code == 202, r.text
        ref = _wait(client, f"/references/{r.json()['reference_id']}", ("ready", "failed"),
                    "status")
        assert ref["status"] == "ready", ref
        record = ref["record"]
        for name in (HOUSE, ROOF):
            entry = record["criteria"][name]
            options = entry["input"]["options"]
            assert options["mode"] == "adaptive" and options["escalate_below"] == 75
            # Both units are copied whole, escalated or not.
            unit = next(u for u in per[name]["items"] if u["item"] == 0)
            assert entry["observed"] == {"job_id": job["job_id"], "method": "llm", **unit}
            assert entry["expected"]["source"] == "pipeline" and entry["usable"] is True
        # The escalated unit's reason is the escalation model's …
        assert record["criteria"][ROOF]["expected"]["reason"] == "the escalation reasoned"
        assert record["criteria"][ROOF]["expected"]["reason_source"] == "model"
        # … the readout that stood keeps its service sentence in observed only.
        house = record["criteria"][HOUSE]
        assert house["observed"]["reason"].startswith("Fast readout")
        assert house["expected"]["reason"] is None and house["expected"]["reason_source"] is None
        assert not record["warnings"]
        assert model.calls == []                   # answers and boxes were all there

        # POST runs an explicit adaptive criterion as sent: its readout first.
        r = client.post("/references", json={"document": doc, "description": "x",
                                             "criteria": [{"name": HOUSE, "options": {
                                                 "model": "qwen3.8-solo", "mode": "adaptive"}}],
                                             "regions": {HOUSE: []}})
        assert r.status_code == 202, r.text
        ref = _wait(client, f"/references/{r.json()['reference_id']}", ("ready", "failed"),
                    "status")
        assert ref["status"] == "ready", ref
        assert model.readouts()
        assert ref["record"]["criteria"][HOUSE]["observed"]["detail"]["escalation"]
    finally:
        use_registry(previous)


# ---------------------------------------------------------------------------
# bin/confidence_calibration.py --mode fast
# ---------------------------------------------------------------------------

_TOOL = pathlib.Path(__file__).resolve().parents[2] / "ai" / "classifier" / "bin" / \
    "confidence_calibration.py"
_tool_spec = importlib.util.spec_from_file_location("confidence_calibration", _TOOL)
cc = importlib.util.module_from_spec(_tool_spec)
_tool_spec.loader.exec_module(cc)


def _row(logprobs: dict, label: str) -> dict:
    return {"logprobs": logprobs, "label": label, "coverage": 1.0, "unseen_bound": 0.0}


def test_the_temperature_fit_flattens_an_overconfident_readout():
    import math

    # Always 0.95 sure, right half the time: a temperature > 1 lowers the loss.
    rows = [_row({"9": math.log(0.95), "0": math.log(0.05)}, "PASS"),
            _row({"9": math.log(0.95), "0": math.log(0.05)}, "FAIL")] * 5
    fit = cc._fit_temperature(rows)
    assert fit["temperature"] > 1.0 and fit["log_loss"] < fit["log_loss_raw"]
    assert fit["temperature"] in cc.TEMPERATURE_GRID and fit["n"] == 10


def test_the_temperature_fit_sharpens_an_underconfident_readout():
    import math

    rows = [_row({"9": math.log(0.6), "0": math.log(0.4)}, "PASS")] * 6
    fit = cc._fit_temperature(rows)
    assert fit["temperature"] < 1.0 and fit["log_loss"] < fit["log_loss_raw"]
    assert cc._fit_temperature([]) is None
    assert 1.0 in cc.TEMPERATURE_GRID


def test_the_calibration_tool_fast_mode_on_a_scripted_model(use, monkeypatch, tmp_path, capsys):
    use("reasoner")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "p.png").write_bytes(_png())
    door = "has a door"
    criteria = tmp_path / "criteria.json"
    criteria.write_text(json.dumps([{"name": HOUSE, "options": {"hint": "presence"}},
                                    {"name": ROOF, "options": {"hint": "presence"}},
                                    {"name": door, "options": {"hint": "presence"}}]),
                        encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"p.png": {HOUSE: "PASS", ROOF: "fail", door: "PASS"}}),
                      encoding="utf-8")
    model = Scripted(tops={HOUSE: CONFIDENT_9, ROOF: UNSURE, door: LOW_COVERAGE},
                     answers={HOUSE: (9, "PASS", 90, "y"), ROOF: (2, "FAIL", 80, "n"),
                              door: (8, "PASS", 85, "y")})
    monkeypatch.setattr(transport, "_send", model)
    # The tool installs its meter and readout capture process-wide; restored here.
    monkeypatch.setattr(inference_reading, "call_readout", inference_reading.call_readout)
    monkeypatch.setattr(llm_client, "call_hits_readout", llm_client.call_hits_readout)
    monkeypatch.setattr(ledger, "usage_store", ledger.usage_store)
    out = tmp_path / "out.json"
    args = argparse.Namespace(
        docs=str(docs), criteria=str(criteria), labels=str(labels), model="quick",
        escalation_model=None, concurrency=1, samples=1, export_labels=None,
        deliberate_reasoning="xhigh", deliberate_max_tokens=32768, deliberate_timeout=900,
        out=str(out), mode="fast", max_accuracy_loss=0.01, ground_truth="human",
    )
    summary = asyncio.run(cc.run(args))

    assert (summary["mode"], summary["model"], summary["escalation_model"]) == (
        "fast", "quick", "reasoner")
    assert summary["labelled"] == 3 and summary["unreadable"] == {"incomplete": 1}
    rows = summary["rows"]
    assert rows["fast_raw"]["n"] == 2 and rows["fast_raw"]["accuracy"] == 0.5
    assert rows["reasoned"]["n"] == 3 and rows["reasoned"]["accuracy"] == 1.0
    assert rows["reasoned"]["model"] == "reasoner"
    fit = summary["temperature_fit"]
    assert fit["temperature"] in cc.TEMPERATURE_GRID and fit["log_loss"] <= fit["log_loss_raw"]
    assert rows["fast_calibrated"]["temperature"] == fit["temperature"]
    # The default fits, under the entry's own cap.
    assert summary["temperature_source"] == "fitted"
    assert (summary["max_unseen_mass"], summary["max_unseen_mass_source"]) == (
        models_settings.FAST_DEFAULT_MAX_UNSEEN_MASS, "configured")
    # Each pass ran where it should: readouts on quick, reasoned calls on reasoner.
    assert {m for m, _ in model.readouts()} == {"quick"}
    assert {m for m, _ in model.reasoned()} == {"reasoner"}

    curve = summary["curve"]
    assert [c["threshold"] for c in curve] == list(range(50, 100, 5))
    rates = [c["escalation_rate"] for c in curve]
    assert rates == sorted(rates) and rates[0] >= round(1 / 3, 4)      # the door always escalates
    assert curve[0]["accuracy"] == pytest.approx(2 / 3, abs=1e-4)      # the roof stood, wrongly
    assert curve[-1]["accuracy"] == 1.0
    suggested = summary["suggested_escalate_below"]
    assert suggested == next(c["threshold"] for c in curve if c["accuracy"] >= 0.99)
    assert suggested > 50
    block = summary["fast_block"]
    assert block["calibration"]["rating"]["temperature"] == fit["temperature"]
    assert block["calibration"]["rating"]["ground_truth"] == "human"
    assert block["escalate_below"] == {"rating": suggested}

    # The printed block is a valid models.yaml `fast:` block.
    printed = capsys.readouterr().out
    assert "Escalation curve" in printed and "suggested escalate_below" in printed
    tail = printed[printed.index("      calibration:"):].splitlines()
    snippet = "\n".join(line for line in tail[:tail.index("")] if line.startswith("      "))
    loaded = yaml.safe_load(textwrap.dedent(snippet))
    fast = _fast.FastConfig.model_validate({**QUICK_FAST, **loaded})
    assert fast.calibration_for("rating").temperature == fit["temperature"]
    # The tool prints the rating's threshold only; hits and the label kinds load
    # with the default (FastConfig fills every leaf).
    assert fast.escalate_below.model_dump() == _thresholds(rating=suggested)

    report = json.loads(out.read_text(encoding="utf-8"))
    by_name = {r["criterion"]: r for r in report["records"]}
    assert by_name[HOUSE]["readout"] == "ok" and set(by_name[HOUSE]["logprobs"]) >= {"9"}
    # A refused readout that was read keeps its probabilities, as a complete one does.
    assert by_name[door]["readout"] == "incomplete" and set(by_name[door]["logprobs"]) == {"8", "9"}
    assert by_name[door]["coverage"] == pytest.approx(0.2, abs=1e-4)
    assert by_name[door]["unseen_bound"] is not None
    assert by_name[ROOF]["reasoned"] == {"verdict": "FAIL", "confidence": 80}
    assert all(r["fast_seconds"] >= 0 and r["reasoned_seconds"] >= 0 for r in report["records"])


def _tool_args(tmp_path, docs, criteria, labels, out=None, **extra) -> argparse.Namespace:
    """The tool's arguments without the flags added since (``extra`` adds
    them): the defaults must hold when a caller does not set them."""
    return argparse.Namespace(**{
        "docs": str(docs), "criteria": str(criteria), "labels": str(labels), "model": "quick",
        "escalation_model": None, "concurrency": 1, "samples": 1, "export_labels": None,
        "deliberate_reasoning": "xhigh", "deliberate_max_tokens": 32768,
        "deliberate_timeout": 900, "out": str(out) if out else None, "mode": "fast",
        "max_accuracy_loss": 0.01, "ground_truth": "human", **extra,
    })


def test_the_calibration_tool_times_each_file_on_its_own(use, monkeypatch, tmp_path):
    """Item indices restart at 0 in every file, so a criterion shared by
    several files must not carry an earlier file's seconds."""
    use("reasoner")
    docs = tmp_path / "docs"
    docs.mkdir()
    names = ("a.png", "b.png", "c.png")
    for name in names:
        (docs / name).write_bytes(_png())
    criteria = tmp_path / "criteria.json"
    criteria.write_text(json.dumps([{"name": HOUSE, "options": {"hint": "presence"}}]),
                        encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({n: {HOUSE: "PASS"} for n in names}), encoding="utf-8")
    # A clock only the scripted model moves: every call takes exactly 1 s.
    clock = [0.0]
    scripted = Scripted(UNSURE, answer=(9, "PASS", 90, "y"))

    async def send(prompt):
        clock[0] += 1.0
        return await scripted(prompt)

    monkeypatch.setattr(cc, "time", argparse.Namespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(transport, "_send", send)
    monkeypatch.setattr(inference_reading, "call_readout", inference_reading.call_readout)
    monkeypatch.setattr(llm_client, "call_hits_readout", llm_client.call_hits_readout)
    monkeypatch.setattr(ledger, "usage_store", ledger.usage_store)
    out = tmp_path / "out.json"
    asyncio.run(cc.run(_tool_args(tmp_path, docs, criteria, labels, out)))
    records = json.loads(out.read_text(encoding="utf-8"))["records"]
    assert [(r["file"], r["fast_seconds"], r["reasoned_seconds"]) for r in records] == [
        (name, 1.0, 1.0) for name in names]
    assert all(c["model_seconds_per_item"] in (1.0, 2.0)
               for c in json.loads(out.read_text(encoding="utf-8"))["summary"]["curve"])


def _record(readout: str, label: str, logprobs=None, reasoned=None) -> dict:
    return {"readout": readout, "label": label, "logprobs": logprobs,
            "coverage": 1.0 if logprobs else None, "unseen_bound": 0.0 if logprobs else None,
            "fast_seconds": 1.0, "reasoned_seconds": 2.0 if reasoned else 0.0,
            "reasoned": reasoned}


def test_the_calibration_curve_and_baseline_count_the_same_units():
    """Production's adaptive, unit by unit: a readout whose own request
    failed (``error``) is not escalated — the unit errors and counts wrong;
    every row's ``accuracy_all`` and the curve divide by every labelled unit,
    a failed reasoned call counting wrong."""
    import math
    import types

    confident = {"9": math.log(0.98), "1": math.log(0.02)}       # PASS, confidence 98
    unsure = {"9": math.log(0.6), "1": math.log(0.4)}            # PASS, confidence 60
    records = [
        # stands at every threshold, right
        _record("ok", "PASS", confident, {"verdict": "PASS", "confidence": 90}),
        # the readout's request failed: the unit errors (its reasoned answer is
        # right, but adaptive never asks for it)
        _record("error", "PASS", None, {"verdict": "PASS", "confidence": 90}),
        # unsure and wrong; its reasoned call failed, so the readout stands
        _record("ok", "FAIL", unsure, None),
    ]
    curve = {c["threshold"]: c for c in cc._curve(records, 1.0)}
    assert curve[50] == {"threshold": 50, "escalation_rate": 0.0,
                         "accuracy": round(1 / 3, 4), "model_seconds_per_item": 1.0}
    assert curve[95] == {"threshold": 95, "escalation_rate": round(1 / 3, 4),
                         "accuracy": round(1 / 3, 4), "model_seconds_per_item": 1.0}

    args = types.SimpleNamespace(max_accuracy_loss=0.01, ground_truth="human")
    meter = types.SimpleNamespace(summary=lambda: {})
    spec = types.SimpleNamespace(id="quick", fast=_fast.FastConfig.model_validate(dict(QUICK_FAST)))
    summary = cc._summarise_fast(records, spec, types.SimpleNamespace(id="reasoner"), args,
                                 meter, 0.0)
    rows = summary["rows"]
    assert (rows["fast_raw"]["n"], rows["fast_raw"]["accuracy"]) == (2, 0.5)
    assert rows["fast_raw"]["accuracy_all"] == round(1 / 3, 4)
    assert (rows["reasoned"]["n"], rows["reasoned"]["accuracy"]) == (2, 1.0)
    assert rows["reasoned"]["accuracy_all"] == round(2 / 3, 4)    # the failed call counts wrong
    assert summary["reasoned_failed"] == 1 and summary["unreadable"] == {"error": 1}


def test_the_calibration_tool_fast_mode_needs_labels_and_a_fast_model(use, tmp_path):
    use("reasoner")
    docs = tmp_path / "docs"
    docs.mkdir()
    criteria = tmp_path / "criteria.json"
    criteria.write_text("[]", encoding="utf-8")
    base = dict(docs=str(docs), criteria=str(criteria), labels=None, model="quick",
                escalation_model=None, concurrency=1, samples=1, export_labels=None, out=None,
                mode="fast", max_accuracy_loss=0.01, ground_truth="human")
    with pytest.raises(SystemExit, match="needs --labels"):
        asyncio.run(cc.run(argparse.Namespace(**base)))
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"p.png": {"x": "PASS"}}), encoding="utf-8")
    with pytest.raises(SystemExit, match="has no fast block"):
        asyncio.run(cc.run(argparse.Namespace(**{**base, "labels": str(labels), "model": "slow"})))


# A fast entry with a fitted temperature, for --no-fit's "configured" — and a
# threshold off the curve's 50..95 grid, for its checked_escalate_below.
TUNED = {"temperature": 2.0, "n": 50, "fitted_on": "2026-11-01", "ground_truth": "human"}
TUNED_ESCALATE_BELOW = 77
TUNED_REGISTRY = {"default": REGISTRY["default"], "models": {
    **REGISTRY["models"],
    "tuned": _entry("http://tuned:8000/v1/chat/completions", "tuned-model",
                    fast={**QUICK_FAST, "calibration": {"rating": TUNED},
                          "escalate_below": {"rating": TUNED_ESCALATE_BELOW}}),
}}
DOOR = "has a door"


def _three_units(tmp_path, monkeypatch, **extra) -> tuple[dict, dict]:
    """The scripted three-criterion page (the house sure and right, the roof
    unsure and wrong, the door unreadable) through ``cc.run``; ``extra`` are
    the tool's arguments. ``(summary, the --out report)``."""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "p.png").write_bytes(_png())
    criteria = tmp_path / "criteria.json"
    criteria.write_text(json.dumps([{"name": n, "options": {"hint": "presence"}}
                                    for n in (HOUSE, ROOF, DOOR)]), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"p.png": {HOUSE: "PASS", ROOF: "FAIL", DOOR: "PASS"}}),
                      encoding="utf-8")
    model = Scripted(tops={HOUSE: CONFIDENT_9, ROOF: UNSURE, DOOR: LOW_COVERAGE},
                     answers={HOUSE: (9, "PASS", 90, "y"), ROOF: (2, "FAIL", 80, "n"),
                              DOOR: (8, "PASS", 85, "y")})
    monkeypatch.setattr(transport, "_send", model)
    monkeypatch.setattr(inference_reading, "call_readout", inference_reading.call_readout)
    monkeypatch.setattr(llm_client, "call_hits_readout", llm_client.call_hits_readout)
    monkeypatch.setattr(ledger, "usage_store", ledger.usage_store)
    out = tmp_path / "out.json"
    summary = asyncio.run(cc.run(_tool_args(tmp_path, docs, criteria, labels, out, **extra)))
    return summary, json.loads(out.read_text(encoding="utf-8"))


def _printed_block(printed: str) -> dict:
    """The printed ``fast:`` block, parsed."""
    tail = printed[printed.index("      calibration:"):].splitlines()
    snippet = "\n".join(line for line in tail[:tail.index("")] if line.startswith("      "))
    return yaml.safe_load(textwrap.dedent(snippet))


@pytest.mark.parametrize("model, extra, temperature, source", [
    ("quick", {}, None, "fitted"),
    ("tuned", {}, None, "fitted"),              # a configured entry still fits by default
    ("quick", {"temperature": 2.0}, 2.0, "given"),
    ("tuned", {"temperature": 0.5}, 0.5, "given"),
    ("tuned", {"no_fit": True}, 2.0, "configured"),
    ("quick", {"no_fit": True}, 1.0, "identity"),
])
def test_a_fixed_temperature_is_used_everywhere_and_nothing_is_fitted(
        use, monkeypatch, tmp_path, capsys, model, extra, temperature, source):
    use("reasoner", data=TUNED_REGISTRY)
    fits = []
    real_fit = cc._fit_temperature

    def spy(rows):
        fits.append(len(rows))
        return real_fit(rows)

    monkeypatch.setattr(cc, "_fit_temperature", spy)
    summary, report = _three_units(tmp_path, monkeypatch, model=model, **extra)
    printed = capsys.readouterr().out

    assert summary["temperature_source"] == source
    if source == "fitted":
        assert fits == [2] and summary["temperature_fit"] is not None
        temperature = summary["temperature_fit"]["temperature"]
    else:
        assert fits == [] and summary["temperature_fit"] is None
        assert f"temperature {temperature}: " in printed and "not fitted on this run" in printed
    # The calibrated row, the curve and the suggested threshold are at it.
    labelled = [r for r in report["records"] if r["label"]]
    complete = [r for r in labelled if r["readout"] == "ok"]
    calibrated = summary["rows"]["fast_calibrated"]
    assert calibrated["temperature"] == temperature
    rated = [(cc._rate(r, temperature), r) for r in complete]
    expected = cc._metrics([x["confidence"] / 100.0 for x, _ in rated],
                           [x["verdict"] == r["label"] for x, r in rated])
    assert {k: calibrated[k] for k in expected} == expected
    assert summary["rows"]["fast_raw"]["temperature"] == 1.0
    curve = summary["curve"]
    assert curve == cc._curve(labelled, temperature)
    if temperature != 1.0:
        assert curve != cc._curve(labelled, 1.0)          # the roof's 60 moves
    floor = summary["rows"]["reasoned"]["accuracy_all"] - 0.01
    assert summary["suggested_escalate_below"] == next(
        (c["threshold"] for c in curve if c["accuracy"] >= floor), curve[-1]["threshold"])

    # The block (summary and printed) carries that temperature.
    block = summary["fast_block"]
    want = {
        "fitted": {"temperature": temperature, "n": 2, "fitted_on": block["calibration"].get(
            "rating", {}).get("fitted_on"), "ground_truth": "human"},
        "given": {"temperature": temperature},
        "configured": TUNED,
        "identity": None,
    }[source]
    assert block["calibration"] == ({"rating": want} if want else {})
    assert block["escalate_below"] == {"rating": summary["suggested_escalate_below"]}
    assert "max_unseen_mass" not in block
    # Only a fitted block is to be merged; a fixed temperature's is a holdout
    # check (its threshold was picked on holdout), naming its T and cap.
    if source == "fitted":
        assert "Merge under the" in printed and "Holdout check" not in printed
    else:
        assert "Merge under" not in printed and "Holdout check" in printed
        assert "do NOT paste" in printed
        assert (f"Measured at T={temperature} under max_unseen_mass "
                f"{models_settings.FAST_DEFAULT_MAX_UNSEEN_MASS} (the entry's)") in printed
    # --no-fit also checks the curve at the entry's own threshold (77 is off the grid).
    if extra.get("no_fit"):
        threshold = (TUNED_ESCALATE_BELOW if model == "tuned"
                     else models_settings.FAST_DEFAULT_ESCALATE_BELOW)
        check = summary["checked_escalate_below"]
        point = cc._curve_point(labelled, temperature, threshold)
        assert {k: check[k] for k in point} == point and check["source"] == "configured"
        assert f"\nat escalate_below {threshold} (configured, the entry's): accuracy " in printed
    else:
        assert "checked_escalate_below" not in summary
    loaded = _printed_block(printed)
    fast = _fast.FastConfig.model_validate({**QUICK_FAST, **loaded})
    if want is None:
        assert fast.calibration.model_dump() == _fast.FastCalibrations().model_dump()
    else:
        assert fast.calibration_for("rating").temperature == temperature
    # The tool prints the rating's threshold only; hits and the label kinds load
    # with the default (FastConfig fills every leaf).
    assert fast.escalate_below.model_dump() == _thresholds(rating=summary["suggested_escalate_below"])


def test_temperature_and_no_fit_exclude_each_other(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", [
        "confidence_calibration.py", "--docs", "d", "--criteria", "c.json", "--mode", "fast",
        "--labels", "l.json", "--temperature", "1.5", "--no-fit"])
    with pytest.raises(SystemExit) as exc:
        cc.main()
    assert exc.value.code == 2
    assert "not allowed with argument" in capsys.readouterr().err
    # A direct caller is refused too, before any model call.
    with pytest.raises(SystemExit, match="exclude each other"):
        cc._check_fast_args(argparse.Namespace(temperature=1.5, no_fit=True))


_FAST_ARGV = ["confidence_calibration.py", "--docs", "d", "--criteria", "c.json",
              "--labels", "l.json"]
# Each one would pass `not x > 0` / `0 < x` alone, or is out of range: inf and
# 1e400 (= inf) and 1e-320 (subnormal) would only crash after every model call.
BAD_TEMPERATURES = ["0", "-1", "nan", "inf", "1e400", "1e-320", "0.001", "101"]
BAD_CAPS = ["0", "-0.1", "1.0000001", "nan", "inf"]


@pytest.mark.parametrize("flag, value", [
    *(("--temperature", v) for v in BAD_TEMPERATURES),
    *(("--max-unseen-mass", v) for v in BAD_CAPS),
])
def test_main_refuses_a_bad_temperature_or_cap_before_running(monkeypatch, capsys, flag, value):
    ran = []

    async def run(args):
        ran.append(args)

    monkeypatch.setattr(cc, "run", run)
    monkeypatch.setattr(sys, "argv", [*_FAST_ARGV, "--mode", "fast", f"{flag}={value}"])
    with pytest.raises(SystemExit) as exc:
        cc.main()
    assert exc.value.code == 2 and not ran
    assert f"{flag} must be" in capsys.readouterr().err
    # The same rule for a direct caller.
    dest = flag[2:].replace("-", "_")
    with pytest.raises(SystemExit, match=f"{flag} must be"):
        cc._check_fast_args(argparse.Namespace(**{dest: float(value)}))


@pytest.mark.parametrize("argv, attr, expected", [
    (["--temperature", "0.01"], "temperature", 0.01),
    (["--temperature", "100"], "temperature", 100.0),
    (["--temperature", "1.4142"], "temperature", 1.4142),
    (["--max-unseen-mass", "1"], "max_unseen_mass", 1.0),
    (["--max-unseen-mass", "0.05"], "max_unseen_mass", 0.05),
    (["--no-fit"], "no_fit", True),
])
def test_main_accepts_a_temperature_and_cap_in_range(monkeypatch, argv, attr, expected):
    ran = []

    async def run(args):
        ran.append(args)

    monkeypatch.setattr(cc, "run", run)
    monkeypatch.setattr(sys, "argv", [*_FAST_ARGV, "--mode", "fast", *argv])
    cc.main()
    assert getattr(ran[0], attr) == expected
    cc._check_fast_args(ran[0])


@pytest.mark.parametrize("argv", [
    ["--temperature", "1.5"], ["--no-fit"], ["--max-unseen-mass", "0.2"],
    ["--mode", "reasoned", "--max-unseen-mass", "0.2", "--no-fit"],
    ["--escalate-below", "80"],
    ["--escalate-below", "0"],          # set, though 0 == False
])
def test_the_fast_only_flags_need_mode_fast(monkeypatch, capsys, tmp_path, argv):
    """Forgetting --mode fast on the holdout run must not silently run the
    long default (reasoned + deliberate) pass with the flags ignored."""
    ran = []
    real_run = cc.run

    async def run(args):
        ran.append(args)

    monkeypatch.setattr(cc, "run", run)
    monkeypatch.setattr(sys, "argv", [*_FAST_ARGV, *argv])
    with pytest.raises(SystemExit) as exc:
        cc.main()
    assert exc.value.code == 2 and not ran
    assert "--mode fast only" in capsys.readouterr().err
    # A direct caller of the default mode is refused too, before any file is read.
    args = argparse.Namespace(**{"mode": "reasoned", "docs": str(tmp_path / "none"),
                                 "temperature": 1.5, "no_fit": False, "max_unseen_mass": None})
    with pytest.raises(SystemExit, match=r"^--temperature: --mode fast only$"):
        asyncio.run(real_run(args))


@pytest.mark.parametrize("cap, readout, source", [
    (None, "cap", "configured"),     # the entry's 0.02: the unseen digits could hold 0.25
    (0.3, "ok", "given"),            # under a 0.3 cap the same readout stands
])
def test_a_capped_readout_keeps_its_probabilities_and_the_cap_is_a_flag(
        use, monkeypatch, tmp_path, capsys, cap, readout, source):
    reg = use("reasoner")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "p.png").write_bytes(_png())
    criteria = tmp_path / "criteria.json"
    criteria.write_text(json.dumps([HOUSE]), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"p.png": {HOUSE: "PASS"}}), encoding="utf-8")
    monkeypatch.setattr(transport, "_send", Scripted(SPREAD, answer=(9, "PASS", 90, "y")))
    monkeypatch.setattr(inference_reading, "call_readout", inference_reading.call_readout)
    monkeypatch.setattr(llm_client, "call_hits_readout", llm_client.call_hits_readout)
    monkeypatch.setattr(ledger, "usage_store", ledger.usage_store)
    out = tmp_path / "out.json"
    extra = {} if cap is None else {"max_unseen_mass": cap}
    summary = asyncio.run(cc.run(_tool_args(tmp_path, docs, criteria, labels, out,
                                            model="capped", **extra)))
    [record] = json.loads(out.read_text(encoding="utf-8"))["records"]

    assert record["readout"] == readout
    # Capped or not, the record has the readout's probabilities.
    assert record["logprobs"] == pytest.approx({d: math.log(0.12) for d in "02468"}, abs=1e-6)
    assert record["coverage"] == pytest.approx(0.6, abs=1e-4)
    assert record["unseen_bound"] == pytest.approx(0.25, abs=1e-6)
    expected_cap = models_settings.FAST_DEFAULT_MAX_UNSEEN_MASS if cap is None else cap
    assert (summary["max_unseen_mass"], summary["max_unseen_mass_source"]) == (
        expected_cap, source)
    assert summary["unreadable"] == ({"cap": 1} if readout == "cap" else {})
    printed = capsys.readouterr().out
    if cap is None:
        assert "max_unseen_mass" not in printed
    else:
        assert f"max_unseen_mass {cap} (--max-unseen-mass)" in printed
        assert summary["fast_block"]["max_unseen_mass"] == cap
        assert _printed_block(printed)["max_unseen_mass"] == cap
    # For the run only: the entry itself is untouched.
    assert reg.models["capped"].fast.max_unseen_mass == models_settings.FAST_DEFAULT_MAX_UNSEEN_MASS


SENTINEL = "Zq7 customer-text sentinel"


def test_a_run_puts_back_the_registry_and_the_service_so_its_cap_ends_with_it(
        use, monkeypatch, tmp_path):
    """--max-unseen-mass is for its run only: a second run in the same process
    (a direct caller) without it runs under the entry's own cap and says so,
    and everything a run swaps process-wide is the service's own again."""
    reg = use("reasoner")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "p.png").write_bytes(_png())
    criteria = tmp_path / "criteria.json"
    criteria.write_text(json.dumps([HOUSE]), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"p.png": {HOUSE: "PASS"}}), encoding="utf-8")
    scripted = Scripted(SPREAD, answer=(9, "PASS", 90, "y"))
    monkeypatch.setattr(transport, "_send", scripted)
    monkeypatch.setattr(inference_reading, "call_readout", inference_reading.call_readout)
    monkeypatch.setattr(llm_client, "call_hits_readout", llm_client.call_hits_readout)
    monkeypatch.setattr(ledger, "usage_store", ledger.usage_store)
    monkeypatch.setattr(scheduler, "_evaluate", scheduler._evaluate)
    service = (inference_reading.call_readout, llm_client.call_hits_readout, ledger.usage_store,
               scheduler._evaluate)

    seen = []
    for run, extra in enumerate(({"max_unseen_mass": 0.3}, {})):
        out = tmp_path / f"out{run}.json"
        summary = asyncio.run(cc.run(_tool_args(tmp_path, docs, criteria, labels, out,
                                                model="capped", **extra)))
        [record] = json.loads(out.read_text(encoding="utf-8"))["records"]
        seen.append((record["readout"], summary["max_unseen_mass"],
                     summary["max_unseen_mass_source"]))
        assert get_registry() is reg
        assert transport._send is scripted
        assert all(a is b for a, b in zip(
            (inference_reading.call_readout, llm_client.call_hits_readout, ledger.usage_store,
             scheduler._evaluate), service))
    # The SPREAD readout's unseen_bound 0.25: under 0.3 it stands; the entry's 0.02 caps it.
    assert seen == [("ok", 0.3, "given"),
                    ("cap", models_settings.FAST_DEFAULT_MAX_UNSEEN_MASS, "configured")]


COUNT = "how many doors"


def test_the_calibration_tool_captures_a_hits_readout(use, monkeypatch, tmp_path):
    """A hits answer's readout is posted through ``llm.client.call_hits_readout``, not
    ``call_readout``: the tool captures it all the same, so its unit is a readout that was
    read — ``incomplete``, as the tool fits rating readouts only — never ``error`` (a request
    that failed, which the curve counts wrong and never escalates)."""
    use("reasoner")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "p.png").write_bytes(_png())
    criteria = tmp_path / "criteria.json"
    criteria.write_text(json.dumps([{"name": COUNT, "options": {
        "answer": {"type": "hits", "pass": {"min": 3}, "up_to": 9}}}]), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"p.png": {COUNT: "PASS"}}), encoding="utf-8")
    scripted = Scripted(answer=(9, "PASS", 90, "y"))
    hits_readouts = []

    async def send(prompt):
        # quick has no fast.prefill: the one-digit path, with its own max_tokens.
        if prompt.get("logprobs") is True and prompt.get("max_tokens") == config.HITS_DIGIT_MAX_TOKENS:
            hits_readouts.append(prompt)
            return _stream([("3", 0.8), ("2", 0.15), ("4", 0.05)], [(END, 1.0)])
        return await scripted(prompt)

    monkeypatch.setattr(transport, "_send", send)
    monkeypatch.setattr(inference_reading, "call_readout", inference_reading.call_readout)
    monkeypatch.setattr(llm_client, "call_hits_readout", llm_client.call_hits_readout)
    monkeypatch.setattr(ledger, "usage_store", ledger.usage_store)
    service = llm_client.call_hits_readout
    out = tmp_path / "out.json"
    summary = asyncio.run(cc.run(_tool_args(tmp_path, docs, criteria, labels, out)))
    [record] = json.loads(out.read_text(encoding="utf-8"))["records"]

    assert len(hits_readouts) == 1
    assert record["criterion"] == COUNT and record["fast"]["verdict"] == "PASS"
    assert record["readout"] == "incomplete"
    assert summary["unreadable"] == {"incomplete": 1}
    assert llm_client.call_hits_readout is service


def test_a_fixed_temperature_with_no_complete_readout_prints_no_block(capsys):
    """Nothing rated, every curve row the same: no block to paste or check,
    as in the default mode."""
    records = [_record("incomplete", "PASS", None, {"verdict": "PASS", "confidence": 90}),
               _record("cap", "FAIL", None, {"verdict": "FAIL", "confidence": 80})]
    spec = types.SimpleNamespace(id="quick", fast=_fast.FastConfig.model_validate(
        {**QUICK_FAST, "escalate_below": {"rating": 80}}))
    meter = types.SimpleNamespace(summary=lambda: {})
    for fixed in ({"temperature": 2.0}, {"no_fit": True}, {}):
        args = types.SimpleNamespace(max_accuracy_loss=0.01, ground_truth="human", **fixed)
        summary = cc._summarise_fast(records, spec, types.SimpleNamespace(id="reasoner"), args,
                                     meter, 0.0)
        assert summary["fast_block"] is None
        cc._print_fast_summary(summary)
        printed = capsys.readouterr().out
        assert "No calibration: no labelled unit had a complete readout." in printed
        assert "Merge under" not in printed and "Holdout check" not in printed
        assert "      calibration:" not in printed and "escalate_below: {" not in printed


# --- The holdout answer: --escalate-below and checked_escalate_below ---------

CHECK_KEYS = ["threshold", "source", "escalation_rate", "accuracy", "model_seconds_per_item",
              "reasoned_accuracy_all", "floor", "verdict"]
# A fitted (tune) run's summary, key for key: no check, as before the flag.
FITTED_SUMMARY_KEYS = [
    "mode", "model", "escalation_model", "units", "labelled", "unreadable", "reasoned_failed",
    "max_unseen_mass", "max_unseen_mass_source", "temperature_fit", "temperature_source",
    "rows", "curve", "max_accuracy_loss", "suggested_escalate_below", "fast_block", "calls",
    "elapsed_seconds",
]
SURE = {"9": math.log(0.98), "1": math.log(0.02)}          # PASS, confidence 98
SURE_90 = {"9": math.log(0.9), "1": math.log(0.1)}         # PASS, confidence 90
NO_ANSWER_HINT = ("No PASS / FAIL: pass --escalate-below <the tune run's suggested "
                  "escalate_below> to check it.")


def _ten_units() -> list[dict]:
    """Ten labelled units at T=1: seven sure and right; three wrong readouts
    at 90, which stand at 80 and escalate at 95 — one to a right reasoned
    answer, two to wrong ones. Adaptive is right on 7 at 80 (0.7), on 8 at
    95 (0.8); the reasoned acc/all is 0.8."""
    return ([_record("ok", "PASS", SURE, {"verdict": "PASS", "confidence": 90})] * 7
            + [_record("ok", "FAIL", SURE_90, {"verdict": "FAIL", "confidence": 90})]
            + [_record("ok", "FAIL", SURE_90, {"verdict": "PASS", "confidence": 90})] * 2)


def _check_summary(records: list[dict], loss: float = 0.01, configured: int = 95,
                   **fixed) -> dict:
    """``_summarise_fast`` on ``records``: a readout entry whose own
    ``fast.escalate_below.rating`` is ``configured``; ``fixed`` the flags."""
    spec = types.SimpleNamespace(id="quick", fast=_fast.FastConfig.model_validate(
        {**QUICK_FAST, "escalate_below": {"rating": configured}}))
    args = types.SimpleNamespace(max_accuracy_loss=loss, ground_truth="human", **fixed)
    return cc._summarise_fast(records, spec, types.SimpleNamespace(id="reasoner"), args,
                              types.SimpleNamespace(summary=lambda: {}), 0.0)


@pytest.mark.parametrize("loss, suggested", [
    (0.1, 50),     # the floor is exactly 0.7: unrounded (0.7000000000000001) it skipped 50-90
    (0.09, 95),    # the floor is 0.71: only 95 (0.8) is within it
])
def test_the_suggestion_uses_the_checked_floor(loss, suggested):
    """``suggested_escalate_below`` and ``checked_escalate_below`` share one
    floor (FLOOR_DIGITS), so the suggestion never skips a threshold whose
    check PASSes: on ``_ten_units`` adaptive is 0.7 up to 90 and 0.8 at 95,
    against a reasoned acc/all of 0.8 (at T=1, so the curve is that one)."""
    summary = _check_summary(_ten_units(), loss, temperature=1.0)
    assert summary["suggested_escalate_below"] == suggested
    check = _check_summary(_ten_units(), loss, temperature=1.0,
                           escalate_below=suggested)["checked_escalate_below"]
    assert check["verdict"] == "PASS"


def _last_lines(printed: str, count: int = 1) -> list[str]:
    return [line for line in printed.splitlines() if line][-count:]


@pytest.mark.parametrize("value, argv", [
    (80, []),
    (80, ["--max-unseen-mass", "0.2"]),     # a cap fixes no temperature
    (0, []),                                # set, though 0 == False
])
def test_escalate_below_needs_a_fixed_temperature(use, monkeypatch, capsys, tmp_path, value,
                                                  argv):
    """A fitted (tune) run picks its own threshold: --escalate-below there is
    refused through main, by the checks a direct caller runs, and by ``run``
    before any model call."""
    ran = []
    real_run = cc.run

    async def run(args):
        ran.append(args)

    monkeypatch.setattr(cc, "run", run)
    monkeypatch.setattr(sys, "argv", [*_FAST_ARGV, "--mode", "fast", "--escalate-below",
                                      str(value), *argv])
    with pytest.raises(SystemExit) as exc:
        cc.main()
    assert exc.value.code == 2 and not ran
    needs = "--escalate-below needs a fixed temperature (--temperature or --no-fit)"
    assert needs in capsys.readouterr().err
    with pytest.raises(SystemExit, match=re.escape(needs)):
        cc._check_fast_args(argparse.Namespace(escalate_below=value))
    with pytest.raises(SystemExit, match=re.escape(needs)):
        cc._check_fast_args(argparse.Namespace(escalate_below=value, temperature=None,
                                               no_fit=False, max_unseen_mass=0.2))

    use("reasoner")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "p.png").write_bytes(_png())
    criteria = tmp_path / "criteria.json"
    criteria.write_text(json.dumps([HOUSE]), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"p.png": {HOUSE: "PASS"}}), encoding="utf-8")
    calls = []
    monkeypatch.setattr(transport, "_send", _failing_send(calls))
    with pytest.raises(SystemExit, match=re.escape(needs)):
        asyncio.run(real_run(_tool_args(tmp_path, docs, criteria, labels,
                                        escalate_below=value)))
    assert calls == []


@pytest.mark.parametrize("value", ["-1", "101", "1000"])
@pytest.mark.parametrize("fixed", [["--temperature", "1.5"], ["--no-fit"]])
def test_main_refuses_an_escalate_below_out_of_range(monkeypatch, capsys, value, fixed):
    ran = []

    async def run(args):
        ran.append(args)

    monkeypatch.setattr(cc, "run", run)
    monkeypatch.setattr(sys, "argv", [*_FAST_ARGV, "--mode", "fast", *fixed,
                                      f"--escalate-below={value}"])
    with pytest.raises(SystemExit) as exc:
        cc.main()
    assert exc.value.code == 2 and not ran
    assert f"--escalate-below must be an integer in [0, 100], got {value}" in (
        capsys.readouterr().err)


@pytest.mark.parametrize("value", ["80.5", "eighty", ""])
def test_main_refuses_an_escalate_below_that_is_not_an_integer(monkeypatch, capsys, value):
    ran = []

    async def run(args):
        ran.append(args)

    monkeypatch.setattr(cc, "run", run)
    monkeypatch.setattr(sys, "argv", [*_FAST_ARGV, "--mode", "fast", "--temperature", "1.5",
                                      f"--escalate-below={value}"])
    with pytest.raises(SystemExit) as exc:
        cc.main()
    assert exc.value.code == 2 and not ran
    assert "--escalate-below: invalid int value" in capsys.readouterr().err


@pytest.mark.parametrize("value", [-1, 101, 80.5, 80.0, True, "80", math.nan])
@pytest.mark.parametrize("fixed", [{"temperature": 1.5}, {"no_fit": True}])
def test_a_direct_caller_is_refused_an_escalate_below_out_of_range(value, fixed):
    with pytest.raises(SystemExit, match=re.escape("--escalate-below must be an integer in "
                                                   "[0, 100], got ")):
        cc._check_fast_args(argparse.Namespace(escalate_below=value, **fixed))


@pytest.mark.parametrize("argv, expected", [
    (["--temperature", "1.5", "--escalate-below", "0"], 0),
    (["--temperature", "1.5", "--escalate-below", "100"], 100),
    (["--temperature", "1.5", "--escalate-below", "80"], 80),
    (["--no-fit", "--escalate-below", "77"], 77),
    (["--no-fit"], None),
    (["--temperature", "1.5"], None),
])
def test_main_accepts_an_escalate_below_on_a_fixed_temperature(monkeypatch, argv, expected):
    ran = []

    async def run(args):
        ran.append(args)

    monkeypatch.setattr(cc, "run", run)
    monkeypatch.setattr(sys, "argv", [*_FAST_ARGV, "--mode", "fast", *argv])
    cc.main()
    assert ran[0].escalate_below == expected
    assert expected is None or type(ran[0].escalate_below) is int
    cc._check_fast_args(ran[0])


def test_a_direct_caller_of_the_default_mode_is_refused_escalate_below(tmp_path):
    args = argparse.Namespace(mode="reasoned", docs=str(tmp_path / "none"), escalate_below=0)
    with pytest.raises(SystemExit, match=r"^--escalate-below: --mode fast only$"):
        asyncio.run(cc.run(args))


@pytest.mark.parametrize("loss, floor, verdict", [
    (0.09, 0.71, "FAIL"),         # just below the floor
    (0.1, 0.7, "PASS"),           # at it: 0.8 - 0.1 is 0.7000000000000001 unrounded
    (0.11, 0.69, "PASS"),         # just above
])
def test_the_verdict_is_pass_iff_the_accuracy_reaches_the_floor(capsys, loss, floor, verdict):
    records = _ten_units()
    summary = _check_summary(records, loss, temperature=1.0, escalate_below=80)
    check = summary["checked_escalate_below"]
    assert list(check) == CHECK_KEYS
    assert check == {"threshold": 80, "source": "given", "escalation_rate": 0.0,
                     "accuracy": 0.7, "model_seconds_per_item": 1.0,
                     "reasoned_accuracy_all": 0.8, "floor": floor, "verdict": verdict}
    # The curve's own row at that threshold: the same units, the same temperature.
    row = next(c for c in summary["curve"] if c["threshold"] == 80)
    assert {k: check[k] for k in row} == row == cc._curve_point(records, 1.0, 80)
    assert summary["rows"]["reasoned"]["accuracy_all"] == check["reasoned_accuracy_all"]

    cc._print_fast_summary(summary)
    printed = capsys.readouterr().out
    # The answer is the summary's last line, after the holdout block as it
    # was (whose escalate_below is this run's own suggestion, never the
    # one checked).
    block_line, answer = _last_lines(printed, 2)
    assert block_line == (f"      escalate_below: {{rating: "
                          f"{summary['suggested_escalate_below']}}}")
    assert answer == (
        f"at escalate_below 80 (given, from tune): accuracy 0.7 vs reasoned 0.8 - {loss} = "
        f"{floor} -> {verdict}; escalated 0.0%, 1.00 model-s/item")
    assert ("Holdout check — compare with the tune run's block; do NOT paste this one"
            in printed)


def test_no_fit_checks_the_entrys_threshold_and_the_flag_beats_it(capsys):
    """Off the curve's grid (93) and on it (95), with escalations: three
    readouts at 90 escalate, one to a right answer."""
    expected = {"escalation_rate": 0.3, "accuracy": 0.8, "model_seconds_per_item": 1.6,
                "reasoned_accuracy_all": 0.8, "floor": 0.79, "verdict": "PASS"}
    configured = _check_summary(_ten_units(), configured=95, no_fit=True)
    assert configured["temperature_source"] == "identity"
    assert configured["checked_escalate_below"] == {"threshold": 95, "source": "configured",
                                                    **expected}
    given = _check_summary(_ten_units(), configured=95, no_fit=True, escalate_below=93)
    assert given["checked_escalate_below"] == {"threshold": 93, "source": "given", **expected}
    assert 93 not in [c["threshold"] for c in given["curve"]]
    cc._print_fast_summary(configured)
    assert _last_lines(capsys.readouterr().out) == [
        "at escalate_below 95 (configured, the entry's): accuracy 0.8 vs reasoned 0.8 - 0.01 "
        "= 0.79 -> PASS; escalated 30.0%, 1.60 model-s/item"]
    # A --temperature run without the flag checks nothing, and says how to.
    unchecked = _check_summary(_ten_units(), temperature=1.0)
    assert "checked_escalate_below" not in unchecked
    cc._print_fast_summary(unchecked)
    assert _last_lines(capsys.readouterr().out) == [NO_ANSWER_HINT]


@pytest.mark.parametrize("fixed", [{"temperature": 1.0}, {"no_fit": True}])
def test_an_escalate_below_of_0_is_checked_not_taken_for_unset(capsys, fixed):
    """0 == False: a check that read the flag by truth would record nothing on
    a --temperature run, and the entry's 95 under --no-fit. At 0 nothing
    escalates: the three wrong readouts stand."""
    records = _ten_units()
    summary = _check_summary(records, configured=95, escalate_below=0, **fixed)
    assert summary["checked_escalate_below"] == {
        "threshold": 0, "source": "given", "escalation_rate": 0.0, "accuracy": 0.7,
        "model_seconds_per_item": 1.0, "reasoned_accuracy_all": 0.8, "floor": 0.79,
        "verdict": "FAIL"}
    row = cc._curve_point(records, 1.0, 0)
    assert {k: summary["checked_escalate_below"][k] for k in row} == row
    cc._print_fast_summary(summary)
    assert _last_lines(capsys.readouterr().out) == [
        "at escalate_below 0 (given, from tune): accuracy 0.7 vs reasoned 0.8 - 0.01 = 0.79 "
        "-> FAIL; escalated 0.0%, 1.00 model-s/item"]


def test_no_baseline_or_no_labelled_unit_is_no_verdict(capsys):
    # Every reasoned call failed: its acc/all is 0.0, which any threshold
    # would pass — no baseline, so no verdict.
    records = [_record("ok", "PASS", SURE, None), _record("ok", "FAIL", SURE_90, None)]
    summary = _check_summary(records, temperature=1.0, escalate_below=80)
    assert summary["rows"]["reasoned"]["accuracy_all"] == 0.0
    assert summary["checked_escalate_below"] == {
        "threshold": 80, "source": "given", "escalation_rate": 0.0, "accuracy": 0.5,
        "model_seconds_per_item": 1.0, "reasoned_accuracy_all": None, "floor": None,
        "verdict": None}
    cc._print_fast_summary(summary)
    assert _last_lines(capsys.readouterr().out) == [
        "at escalate_below 80 (given, from tune): accuracy 0.5 -> no verdict (no reasoned "
        "answer to compare with); escalated 0.0%, 1.00 model-s/item"]

    # No labelled unit: nothing at all — and no block, but still the answer.
    records = [_record("ok", None, SURE, {"verdict": "PASS", "confidence": 90})]
    summary = _check_summary(records, no_fit=True)
    assert summary["fast_block"] is None
    assert summary["checked_escalate_below"] == {
        "threshold": 95, "source": "configured", "escalation_rate": None, "accuracy": None,
        "model_seconds_per_item": None, "reasoned_accuracy_all": None, "floor": None,
        "verdict": None}
    cc._print_fast_summary(summary)
    assert _last_lines(capsys.readouterr().out, 2) == [
        "No calibration: no labelled unit had a complete readout.",
        "at escalate_below 95 (configured, the entry's): accuracy n/a -> no verdict (no "
        "labelled unit); escalated n/a, n/a model-s/item"]


def test_a_reasoned_baseline_of_zero_still_gets_a_verdict(capsys):
    """Every reasoned call answered and every answer was wrong: acc/all 0.0
    is a baseline, unlike no reasoned answer at all, so the floor is
    0.0 - 0.01 and the check has a verdict."""
    records = [_record("ok", "PASS", SURE, {"verdict": "FAIL", "confidence": 90}),
               _record("ok", "FAIL", SURE, {"verdict": "PASS", "confidence": 90})]
    summary = _check_summary(records, temperature=1.0, escalate_below=80)
    assert summary["reasoned_failed"] == 0
    assert summary["rows"]["reasoned"]["accuracy_all"] == 0.0
    assert summary["checked_escalate_below"] == {
        "threshold": 80, "source": "given", "escalation_rate": 0.0, "accuracy": 0.5,
        "model_seconds_per_item": 1.0, "reasoned_accuracy_all": 0.0, "floor": -0.01,
        "verdict": "PASS"}
    cc._print_fast_summary(summary)
    assert _last_lines(capsys.readouterr().out) == [
        "at escalate_below 80 (given, from tune): accuracy 0.5 vs reasoned 0.0 - 0.01 = -0.01 "
        "-> PASS; escalated 0.0%, 1.00 model-s/item"]


@pytest.mark.parametrize("model, extra, threshold, source, verdict", [
    ("quick", {"temperature": 2.0, "escalate_below": 77}, 77, "given", "PASS"),
    ("quick", {"temperature": 1.0, "escalate_below": 50}, 50, "given", "FAIL"),  # the roof stands
    ("tuned", {"no_fit": True}, TUNED_ESCALATE_BELOW, "configured", "PASS"),
    ("quick", {"no_fit": True}, models_settings.FAST_DEFAULT_ESCALATE_BELOW, "configured", "PASS"),
    ("tuned", {"no_fit": True, "escalate_below": 60}, 60, "given", "PASS"),    # the flag wins
    ("quick", {"temperature": 2.0}, None, None, None),                         # nothing checked
])
def test_a_holdout_run_ends_with_its_answer(use, monkeypatch, tmp_path, capsys, model, extra,
                                            threshold, source, verdict):
    use("reasoner", data=TUNED_REGISTRY)
    summary, report = _three_units(tmp_path, monkeypatch, model=model, **extra)
    printed = capsys.readouterr().out
    last, wrote = _last_lines(printed, 2)
    assert wrote.startswith("wrote ")
    assert "Holdout check — compare with the tune run's block; do NOT paste" in printed
    if threshold is None:
        assert "checked_escalate_below" not in summary and last == NO_ANSWER_HINT
        return
    labelled = [r for r in report["records"] if r["label"]]
    temperature = summary["rows"]["fast_calibrated"]["temperature"]
    baseline = summary["rows"]["reasoned"]["accuracy_all"]
    check = summary["checked_escalate_below"]
    assert list(check) == CHECK_KEYS
    assert check == {**cc._curve_point(labelled, temperature, threshold), "source": source,
                     "reasoned_accuracy_all": baseline, "floor": round(baseline - 0.01, 10),
                     "verdict": verdict}
    assert report["summary"]["checked_escalate_below"] == check
    wording = {"given": "given, from tune", "configured": "configured, the entry's"}[source]
    assert last == (
        f"at escalate_below {threshold} ({wording}): accuracy {check['accuracy']} vs reasoned "
        f"{baseline} - 0.01 = {check['floor']} -> {verdict}; escalated "
        f"{check['escalation_rate']:.1%}, {check['model_seconds_per_item']:.2f} model-s/item")


@pytest.mark.parametrize("model", ["quick", "tuned"])   # tuned: an entry with its own threshold
def test_a_fitted_run_is_unchanged_with_no_check_and_no_answer(use, monkeypatch, tmp_path,
                                                                capsys, model):
    use("reasoner", data=TUNED_REGISTRY)
    summary, report = _three_units(tmp_path, monkeypatch, model=model)
    printed = capsys.readouterr().out
    assert summary["temperature_source"] == "fitted"
    assert list(summary) == FITTED_SUMMARY_KEYS == list(report["summary"])
    # The block is still the last thing printed before the report is written.
    assert _last_lines(printed, 2) == [
        f"      escalate_below: {{rating: {summary['suggested_escalate_below']}}}",
        f"wrote {tmp_path / 'out.json'}"]
    for text in ("at escalate_below", "-> PASS", "-> FAIL", "no verdict", NO_ANSWER_HINT):
        assert text not in printed
    # And without a fixed temperature nothing is checked, given the entry's or not.
    assert "checked_escalate_below" not in _check_summary(_ten_units())


def _failing_send(calls: list):
    async def send(prompt):
        # Every call fails, quoting its criterion.
        calls.append(prompt)
        raise httpx.ConnectError(f"refused while scoring {_criterion_of(prompt)!r}")

    return send


@pytest.mark.parametrize("mode", ["fast", "reasoned"])
def test_no_criterion_text_in_any_printed_or_recorded_error(use, monkeypatch, tmp_path, capsys,
                                                            mode):
    """A model error and a load error both quote customer text; the tool
    prints neither message — only the exception type, the file and the item
    — and the service's own warnings are printed redacted, the scheduler's
    unit-failure line with its item."""
    use("reasoner")
    docs = tmp_path / "docs"
    docs.mkdir()
    for name in ("b.png", "c.png"):
        (docs / name).write_bytes(_png())
    criteria = tmp_path / "criteria.json"
    criteria.write_text(json.dumps({"b.png": [{"name": SENTINEL, "options": {"hint": "presence"}}],
                                    "c.png": [SENTINEL]}), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"b.png": {SENTINEL: "PASS"}, "c.png": {SENTINEL: "PASS"}}),
                      encoding="utf-8")
    load = loading.load_document_bytes

    def load_or_fail(raw, name, *args, **kwargs):
        if name == "c.png":
            raise ValueError(f"cannot read the page about {SENTINEL}")
        return load(raw, name, *args, **kwargs)

    monkeypatch.setattr(loading, "load_document_bytes", load_or_fail)
    monkeypatch.setattr(transport, "_send", _failing_send([]))
    monkeypatch.setattr(inference_reading, "call_readout", inference_reading.call_readout)
    monkeypatch.setattr(llm_client, "call_hits_readout", llm_client.call_hits_readout)
    monkeypatch.setattr(ledger, "usage_store", ledger.usage_store)
    out = tmp_path / "out.json"
    summary = asyncio.run(cc.run(_tool_args(tmp_path, docs, criteria, labels, out, mode=mode)))
    captured = capsys.readouterr()

    printed = captured.out + captured.err
    assert SENTINEL not in printed
    assert "c.png: skipped — ValueError" in captured.err.splitlines()
    # The unit's failure, as the scheduler logged it, redacted and placed —
    # its item too, though the scheduler logs it after the unit's scope ends.
    assert "b.png item 0: warning: scheduler: '<str>' (<str>) failed: LLMCallError" in (
        captured.err.splitlines())
    assert "b.png item 0: error: " in captured.err and "ConnectError" in captured.err
    assert all(line.startswith(("b.png item 0: ", "c.png: skipped"))
               for line in captured.err.splitlines())
    report = json.loads(out.read_text(encoding="utf-8"))
    assert SENTINEL not in json.dumps(summary) and SENTINEL not in json.dumps(report["summary"])
    for record in report["records"]:   # the record's key is the criterion; nothing else
        assert SENTINEL not in json.dumps({k: v for k, v in record.items() if k != "criterion"})


TOO_LONG = f"{SENTINEL} " + "x" * 300                   # pydantic quotes it in its error


@pytest.mark.parametrize("mode", ["fast", "reasoned"])
@pytest.mark.parametrize("criteria, lines", [
    # The bare list: one bad criterion would fail every file — named once, by index.
    ([HOUSE, TOO_LONG], ["criterion 1 of the list{how}: name string_too_long"]),
    # An options error by its own path; an unknown key is input, so never named.
    ({"a.png": [HOUSE, {"name": SENTINEL, "options": {"hint": "not-a-hint"}}],
      "b.png": [{"name": SENTINEL, "options": {SENTINEL: True}}]},
     ["criterion 1 of a.png{how}: options.hint literal_error",
      "criterion 0 of b.png{how}: options.<key> extra_forbidden"]),
])
def test_an_invalid_criterion_stops_the_run_before_any_model_call(
        use, monkeypatch, tmp_path, capsys, mode, criteria, lines):
    use("reasoner")
    docs = tmp_path / "docs"
    docs.mkdir()
    for name in ("a.png", "b.png"):
        (docs / name).write_bytes(_png())
    path = tmp_path / "criteria.json"
    path.write_text(json.dumps(criteria), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"a.png": {HOUSE: "PASS"}}), encoding="utf-8")
    calls = []
    monkeypatch.setattr(transport, "_send", _failing_send(calls))
    with pytest.raises(SystemExit) as exc:
        asyncio.run(cc.run(_tool_args(tmp_path, docs, path, labels, mode=mode)))
    message = str(exc.value)
    captured = capsys.readouterr()

    assert calls == [] and "skipped" not in captured.err
    assert SENTINEL not in message + captured.out + captured.err
    count = f"{len(lines)} invalid criteri{'on' if len(lines) == 1 else 'a'}"
    assert message.startswith(f"criteria.json: {count}, nothing was run")
    how = " (as the fast readout)" if mode == "fast" else ""
    assert message.splitlines()[1:] == [f"  {line.format(how=how)}" for line in lines]


def test_a_criterion_only_one_pass_refuses_is_named_with_its_pass(use, monkeypatch, tmp_path):
    """A criterion only the escalation's reasoned pass refuses (a debiased answer makes no
    readout there — ANSWER_DEBIAS_NEEDS_READOUT; ZT-603 phase 7b took away the fast pass's own
    refusal, ``options.reference``): named by position and pass only, never quoting it."""
    use("reasoner")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.png").write_bytes(_png())
    debiased = {"name": SENTINEL, "options": {"answer": {"type": "label", "kind": "yesno",
                                                         "debias": True}}}
    path = tmp_path / "criteria.json"
    path.write_text(json.dumps([debiased]), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"a.png": {SENTINEL: "PASS"}}), encoding="utf-8")
    calls = []
    monkeypatch.setattr(transport, "_send", _failing_send(calls))
    with pytest.raises(SystemExit) as exc:
        asyncio.run(cc.run(_tool_args(tmp_path, docs, path, labels)))
    assert calls == [] and SENTINEL not in str(exc.value)
    assert str(exc.value).splitlines()[1:] == [
        "  criterion 0 of the list (as the escalation's reasoned call): options value_error"]
    # The pass is what refuses it: as the fast readout sends it, it is valid.
    assert cc._invalid_criteria([debiased], "x", (cc.FAST_PASSES[0],)) == []


def test_a_redacted_log_line_keeps_no_argument_but_numbers_and_types():
    def record(msg, args, exc_info=None):
        return logging.LogRecord("classifier", logging.WARNING, "scheduler.py", 250, msg, args,
                                 exc_info)

    assert cc._redacted(record("'%s' failed (item %d, %.2f, %s): %s",
                               (SENTINEL, 3, 0.5, None, ValueError(SENTINEL)))) == (
        "'<str>' failed (item 3, 0.50, None): ValueError")
    try:
        raise RuntimeError(SENTINEL)
    except RuntimeError:
        info = sys.exc_info()
    assert cc._redacted(record("plain %r", (SENTINEL,), info)) == "plain '<str>' [RuntimeError]"
    # No arguments, a mapping, or a format the redacted ones break: the call site only.
    assert cc._redacted(record(SENTINEL, ())) == "scheduler:250"
    assert cc._redacted(record("%(name)s", ({"name": SENTINEL},))) == "scheduler:250"
    assert cc._redacted(record("%d", (SENTINEL,))) == "scheduler:250"


@pytest.mark.parametrize("data, message", [
    ({"a.png": [HOUSE, {"nmae": SENTINEL}]},
     "criteria.json: criterion 1 of a.png is of type dict — a criterion is a name or "
     "{name, options}"),
    # A file's value must be a list: a string is not iterated letter by letter,
    # nor a single criterion object key by key.
    ({"a.png": SENTINEL}, "criteria.json: the criteria of a.png are of type str, not a list"),
    ({"a.png": {"name": SENTINEL, "options": {}}},
     "criteria.json: the criteria of a.png are of type dict, not a list"),
    ({"a.png": 5}, "criteria.json: the criteria of a.png are of type int, not a list"),
    ([HOUSE, {"name": SENTINEL, "options": SENTINEL}],
     "criteria.json: criterion 1 of the list has options of type str — options are an object"),
    ([{"name": SENTINEL, "options": [["hint", "presence"]]}],
     "criteria.json: criterion 0 of the list has options of type list — options are an object"),
])
def test_a_malformed_criterion_is_named_by_position_not_quoted(tmp_path, data, message):
    path = tmp_path / "criteria.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        cc._criteria(path, ["a.png"])
    assert str(exc.value) == message


def test_criteria_absent_for_a_file_are_none_not_an_error(tmp_path):
    path = tmp_path / "criteria.json"
    path.write_text(json.dumps({"a.png": [HOUSE], "b.png": None}), encoding="utf-8")
    assert cc._criteria(path, ["a.png", "b.png", "c.png"]) == {
        "a.png": [{"name": HOUSE, "options": {}}], "b.png": [], "c.png": []}
