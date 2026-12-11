"""Value answers on an llm criterion — ``options.answer`` ``{type: value, format: text | number |
date}`` (ZT-603; API.md § Answers, Values): the value the criterion names, read off the page,
reported as ``detail.answer.value`` — PASS when found, FAIL when not. The label and hits answers'
tests are ``test_label_answers.py`` / ``test_hits_answers.py``.

Pinned here:

  * **The request** — ``resolve`` (``format`` filled, ``text`` when unset; part of the identity);
    ``hint`` belongs to the rating alone (a typed answer's echo shows it null, its
    ``options_used`` carries none, ANY hint on it is a 400; a rating's is filled ``auto``); the
    400s — ``pass``, an unknown ``format``, ``mean`` / ``sum``, ``debias``, a value on text / cv /
    detector, ``options.reference``, fast / adaptive on a model without a ``fast`` block; what
    is accepted (``boxes``, ``depends_on`` on a value, ``score: false``, fast / adaptive on a
    fast-capable model whatever its readout scheme, and — ZT-603 phase 7a — POST /references
    with a value criterion; ``from_job`` copies a value answer whole, Postgres).
  * **parse_value** — each format's parse and refusal (number: separators, a sign, a decimal
    point; never a unit, a credit marker, a range, an exponent or a lossy decimal — and the JSON
    number never written with an exponent; date: a full, valid ISO date only; text: kept exactly,
    trimmed at both ends).
  * **The reasoned answer** — ``read_stated_value`` / ``value_validator`` (null and blank = not
    found, a JSON number taken as written, anything unparseable a retry, then ``AnswerUnparsed``
    — never stored as text); kind ``answer``.
  * **The fast answer** — ``read_written_value`` (the ceiling; an empty answer = not found when
    its end token is listed, unreadable when no token is listed or a token before the end token
    writes text; no token probabilities; an unparseable value; "not found" written out is text),
    ``rate_written_value`` (confidence = 100 × the product of the written tokens' probabilities,
    the service's reason, the tokens kept).
  * **The prompts** — ``VALUE_GOLDEN`` (reasoned) and ``FAST_VALUE_GOLDEN`` (fast) by hash, each
    format; the shared page prefix; ``strip_markers`` in fast only; the refusals.
  * **End to end** — reasoned found / not found / unparseable, fast found / not found / ceiling /
    unparseable, adaptive (stands, escalates on low confidence and on an unreadable answer, a
    failed escalation, both failed), the box gate (``found``), ``depends_on`` on a value,
    ``score: false``; every aggregate rule over pages and documents — the top-level answer, score,
    verdict, confidence and reason from ONE page (``detail.aggregate.from``), every page's own
    answer in ``items[]``, the level recomputed from ``aggregate.units`` alone.
  * **Discovery** — ``GET /answer-types`` (``value``, ``allows``, ``accepts``, ``hint`` on every
    typed answer), ``GET /criterion-types``, ``GET /models`` (``fast.escalate_below.value``);
    ``VALUE_DETAIL`` = what every producer emits.

The Operations Assistant's requirements are each a test here (``test_oa_*``).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

import config
from inference import calling, exceptions, transport
from inference import settings as inference_settings
from llm import answers as llm_answers
from llm.prompts import VALUE_SCAFFOLD, build_llm_prompt
from llm.validate import value_validator
from models import settings as models_settings
from models.registry import load_registry, parse_registry, use_registry
from units import answering
from units import detail as units_detail
from units import settings as units_settings
from units import unit as units_unit
from usage import attribution, ledger
from vocabulary import ruleset, taxonomy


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
VALUE_REGISTRY = {
    "default": "rs",
    "models": {
        # The reasoned model and the escalation model (the registry default): no fast block.
        "rs": _model_entry("rs"),
        # A fast-capable model — a value's fast answer needs only the block (no scheme).
        "fq": _model_entry("fq", fast=QUICK),
        # A fast-capable model whose escalate_below.value is set.
        "fv": _model_entry("fv", fast={**QUICK, "escalate_below": {"value": 50}}),
    },
}


@pytest.fixture
def registry():
    reg = parse_registry(VALUE_REGISTRY, env={})
    previous = use_registry(reg)
    yield reg
    use_registry(previous)


@pytest.fixture
def checked_in():
    reg = load_registry()
    previous = use_registry(reg)
    yield reg
    use_registry(previous)


def _resolved(answer) -> dict:
    return llm_answers.resolve(answer, criterion_type="llm")


V_TEXT = {"type": "value"}
V_NUMBER = {"type": "value", "format": "number"}
V_DATE = {"type": "value", "format": "date"}
END = "<|im_end|>"


class _Written:
    """``inference.reading.Written`` as a test builds one."""

    def __init__(self, text, tokens, finish="stop"):
        self.text = text
        self.finish_reason = finish
        self.tokens = tokens


def _written_reply(tokens: list[tuple[str, float]], *, finish: str = "stop", end: bool = True,
                   logprobs: bool = True, end_p: float = 1.0) -> dict:
    """A greedy written answer as a server sends it: the content (the end token not written into
    it), the finish reason and — ``logprobs`` — every generated token with its logprob, the end
    token listed last (``end``, its probability ``end_p``). ``tokens`` empty is the empty answer
    (not found): the model ended its answer at once."""
    listed = list(tokens) + ([(END, end_p)] if end else [])
    choice = {"message": {"content": "".join(t for t, _ in tokens)}, "finish_reason": finish}
    if logprobs:
        choice["logprobs"] = {"content": [{"token": t, "logprob": math.log(p),
                                           "top_logprobs": [{"token": t, "logprob": math.log(p)}]}
                                          for t, p in listed]}
    return {"choices": [choice], "usage": {"prompt_tokens": 400, "completion_tokens": len(listed)}}


def _json_reply(body: dict) -> dict:
    return {"choices": [{"message": {"content": json.dumps(body)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 10}}


class _Script:
    """A scripted ``_send`` (the transport under ``_post``: the model's limit, the call kind and
    the metrics stay real). A written (fast) answer — a body without ``response_format`` — is
    ``written[item]`` (or ``written[None]``); a reasoned one ``stated[item]`` (or
    ``stated[None]``), a JSON body, or an exception raised. The unit's item is read from
    ``usage.attribution.unit_var`` (units run concurrently). Records ``(model, label kind,
    prompt)``."""

    def __init__(self, written=None, stated=None):
        self.written = written or {}
        self.stated = stated or {}
        self.calls: list[tuple[str, dict]] = []

    @staticmethod
    def _pick(table: dict, item):
        return table[item] if item in table else table[None]

    async def __call__(self, prompt):
        spec = transport._target.get()
        self.calls.append((spec.id, prompt))
        await asyncio.sleep(0.001)
        item = (attribution.unit_var.get() or {}).get("item")
        if "response_format" in prompt:
            got = self._pick(self.stated, item)
            if isinstance(got, BaseException):
                raise got
            return _json_reply(got)
        got = self._pick(self.written, item)
        if isinstance(got, BaseException):
            raise got
        return json.loads(json.dumps(got))

    def reasoned(self) -> list[dict]:
        return [p for _, p in self.calls if "response_format" in p]

    def fast(self) -> list[dict]:
        return [p for _, p in self.calls if "response_format" not in p]


class _Rows:
    """``usage.ledger.usage_store`` that keeps each ``llm_calls`` row in memory."""

    def __init__(self):
        self.rows: list[dict] = []

    async def record(self, row):
        self.rows.append(row)


def _png(value: int = 170) -> bytes:
    import cv2
    import numpy as np

    return cv2.imencode(".png", np.full((300, 400, 3), value, dtype=np.uint8))[1].tobytes()


DOCS = Path(__file__).resolve().parent / "documents"


def _analyze(criteria, documents: int = 1, *, two_page: bool = False) -> dict:
    from analysis import pipeline as analysis_pipeline
    from documents import loading

    if two_page:
        raw = (DOCS / "invoice_two_page.pdf").read_bytes()
        docs = [loading.load_document_bytes(raw, f"d{i}.pdf", None, keep_source=True) for i in range(documents)]
    else:
        docs = [loading.load_document_bytes(_png(170 + i), f"p{i}.png", None, keep_source=True)
                for i in range(documents)]
    return asyncio.run(analysis_pipeline.analyze_document(docs, criteria))


NAME = "the electric meter's number as printed"


def _value(answer: dict = None, *, name: str = NAME, score: bool = True, **options):
    from api.schemas import CriterionInput

    return CriterionInput.model_validate({"name": name, "type": "llm", "score": score,
                                         "options": {**options, "answer": answer or V_TEXT}})


def _entry(result, name: str = NAME) -> dict:
    entry = result["assessment"]["per_criterion_scores"][name]
    _carries_its_answer(entry)
    return entry


def _carries_its_answer(entry: dict) -> None:
    """The Operations Assistant's rule: an evaluated value criterion with status ok ALWAYS carries
    ``detail.answer`` — the entry's and every ok item's — each a closed VALUE_DETAIL."""
    if entry["options_used"]["answer"]["type"] != "value":
        return
    for e in [entry, *entry["items"]]:
        if e["status"] == "ok":
            answer = e["detail"]["answer"]
            assert answer["type"] == "value" and list(answer) == list(llm_answers.VALUE_DETAIL), e
            assert answer["found"] is (answer["value"] is not None), answer
            assert e["verdict"] == ("PASS" if answer["found"] else "FAIL") and e["score"] in (1, 10)
            assert e["detail"]["unit"]["type"] == "value"


def _hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _text(prompt: dict) -> str:
    return prompt["messages"][1]["content"][-1]["text"]


TXT_DOC = {"type": "text", "data": "Meter 12345678"}


def _request_error(*criteria, **request) -> str:
    from api.schemas import AssessRequest
    from common import validation

    with pytest.raises(ValidationError) as info:
        AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": list(criteria), **request})
    return validation.validation_message(info.value)


def _c(name="q", score=True, **options) -> dict:
    return {"name": name, "score": score, "options": options}


A = "options.answer: "
_ACC = config.ANSWER_ACCEPTS["value"]


# ===========================================================================
# The request
# ===========================================================================


def test_resolve_fills_the_format_and_it_is_part_of_the_identity():
    from api.criterion_options import identity

    assert _resolved(V_TEXT) == {"type": "value", "format": "text"}
    assert _resolved(V_NUMBER) == {"type": "value", "format": "number"}
    assert _resolved({"type": "value", "format": None}) == {"type": "value", "format": "text"}
    text, number = _value(V_TEXT), _value(V_NUMBER)
    assert text.answer_type() == "value" and text.reports_answer() and text.has_verdict()
    assert text.guided_by_llm()                     # ZT-603 phase 7b: every answer type
    assert identity(text.resolved_options(), "llm") != identity(number.resolved_options(), "llm")
    # An explicit default format = unset.
    assert (identity(_value({"type": "value", "format": "text"}).resolved_options(), "llm")
            == identity(text.resolved_options(), "llm"))
    # The dump re-validates (the payload round trip).
    from api.schemas import CriterionInput
    again = CriterionInput.model_validate(text.model_dump())
    assert again.resolved_options() == text.resolved_options()
    # Its default aggregate (vocabulary.ruleset.VALUE_AGGREGATE) and its unit's pass block
    # (none: found).
    assert text.aggregate_rules() == ruleset.VALUE_AGGREGATE == {"pages": "any", "documents": "any"}
    assert answering.pass_block("llm", text.resolved_options()) == {}


def test_hint_belongs_to_the_rating_alone():
    """A typed answer's echo shows hint null (unset) and its options_used carries none; ANY hint
    on it — auto included — is a 400; a rating's resolved hint is auto when unset (as before)."""
    from api.schemas import CriterionInput

    for answer in (V_TEXT, {"type": "hits"}, {"type": "label", "kind": "yesno"}):
        c = CriterionInput.model_validate({"name": "q", "options": {"answer": answer}})
        assert c.model_dump()["options"]["hint"] is None
        assert "hint" not in c.resolved_options()
        what = answer["type"] if answer["type"] != "label" else "label yesno"
        for hint in ("auto", "presence", "quality"):
            assert "options: " + config.ANSWER_HINT_REFUSED.format(hint=hint, type=what) in _request_error(
                _c(hint=hint, answer=answer))
    rating = CriterionInput.model_validate({"name": "q"})
    assert rating.model_dump()["options"]["hint"] is None
    assert rating.resolved_options()["hint"] == config.DEFAULT_HINT == "auto"
    assert list(rating.resolved_options())[0] == "hint"
    presence = CriterionInput.model_validate({"name": "q", "options": {"hint": "presence", "answer": {
        "type": "rating", "pass": {"min": 8}}}})
    assert presence.resolved_options()["hint"] == "presence"
    assert presence.aggregate_rules() == {"pages": "any", "documents": "all"}


@pytest.mark.parametrize("criterion, fragment", [
    # pass: a value's verdict is whether it was found.
    (_c(answer={"type": "value", "pass": {}}), A + config.VALUE_PASS_REFUSED.format(accepts=_ACC)),
    (_c(answer={"type": "value", "pass": {"min": 1}}), A + config.VALUE_PASS_REFUSED.format(accepts=_ACC)),
    # format: one of text, number, date (or null).
    (_c(answer={"type": "value", "format": "csv"}), A + config.ANSWER_FIELD_TYPE.format(
        key="format", expected=config.ANSWER_FIELD_EXPECTED["format"], got="'csv'", accepts=_ACC)),
    (_c(answer={"type": "value", "format": 3}), A + config.ANSWER_FIELD_TYPE.format(
        key="format", expected=config.ANSWER_FIELD_EXPECTED["format"], got="3", accepts=_ACC)),
    (_c(answer={"type": "value", "kind": "yesno"}),
     A + config.ANSWER_UNKNOWN_KEY.format(key="kind", what="value", accepts=_ACC)),
    # debias: no list to reverse.
    (_c(answer={"type": "value", "debias": True}), A + config.ANSWER_DEBIAS_KIND.format(
        what="value", why=config.ANSWER_DEBIAS_WHY["value"], accepts=_ACC)),
    # mean / sum: a value has no mean (any / worst / all only).
    (_c(answer=V_TEXT, aggregate="mean"), "options: " + config.AGGREGATE_RULE_REFUSED.format(
        rule="mean", type="value", why=config.ANSWER_RULE_WHY["value"], accepts=_ACC)),
    (_c(answer=V_NUMBER, aggregate={"documents": "sum"}), "options: " + config.AGGREGATE_RULE_REFUSED.format(
        rule="sum", type="value", why=config.ANSWER_RULE_WHY["value"], accepts=_ACC)),
    # A value is llm only.
    ({"name": "q", "type": "text", "options": {"answer": V_TEXT}}, A + config.TEXT_ANSWER_TYPE_REFUSED.format(
        type="value", why=config.TEXT_ANSWER_TYPE_WHY["value"], criterion_accepts=config.CRITERION_ACCEPTS["text"],
        accepts_hits=config.ANSWER_ACCEPTS["hits"], accepts_rating=config.ANSWER_ACCEPTS["rating"])),
    ({"name": "q", "type": "detector", "options": {"answer": V_TEXT}},
     A + config.ANSWER_FIXED_RATING["detector"]),
    ({"name": "sharpness", "type": "cv", "options": {"answer": V_TEXT}}, A + config.ANSWER_FIXED_RATING["cv"]),
    # Guided (ZT-603 phase 7b), but a value has no mean: its guided calls combine by any / all.
    (_c(reference={"combine": "mean"}, answer=V_TEXT),
     "options: " + config.REFERENCE_COMBINE_REFUSED.format(
         combine="mean", what="a text value", rules="any, all",
         why=config.REFERENCE_COMBINE_WHY["value"])),
])
def test_every_value_400_reads_as_its_config_sentence(checked_in, criterion, fragment):
    message = _request_error(criterion)
    assert fragment in message, message
    assert "options.answer.value" not in message and "answer: answer: " not in message, message


def test_fast_and_adaptive_need_a_fast_block(checked_in):
    """A value's fast answer is written out (no readout scheme): any model with a fast block
    takes it — the ``fast`` block is the one need (READOUT_NO_FAST_BLOCK on Muse Glimmer)."""
    for mode in ("fast", "adaptive"):
        message = _request_error(_c(answer=V_DATE, mode=mode, model="muse-glimmer"))
        assert "has no `fast` block in models.yaml" in message and "qwen3.8-solo" in message, message
    from api.schemas import AssessRequest
    ok = AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _c("fast", answer=V_NUMBER, mode="fast", model="qwen3.8-solo"),
        _c("small", answer=V_DATE, mode="fast", model="qwen3.5-4b"),        # no fast.prefill: no matter
        _c("adaptive", answer=V_TEXT, mode="adaptive", model="qwen3.8-solo", escalate_below=60),
    ]})
    assert [c.reads_out() for c in ok.criteria] == [True, True, True]


def test_what_the_request_accepts(checked_in):
    from api.schemas import AssessRequest

    ok = AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _c("meter", answer=V_TEXT, boxes=True),
        _c("watts", score=False, answer=V_NUMBER, aggregate={"pages": "worst", "documents": "all"}),
        {"name": "after meter", "depends_on": "meter", "options": {}},
        {"name": "after watts", "depends_on": "watts", "options": {"answer": V_DATE}},
        _c("date", answer={"type": "value", "format": "date"}, aggregate="any"),
    ]})
    by_name = {c.name: c for c in ok.criteria}
    assert all(by_name[n].has_verdict() for n in by_name)
    assert by_name["meter"].resolved_options()["boxes"] is not None
    assert by_name["watts"].aggregate_rules() == {"pages": "worst", "documents": "all"}


def test_post_references_accepts_an_explicit_value(checked_in):
    """ZT-603 phase 7a: a reference stores a value criterion as sent."""
    import base64

    from api.reference_schemas import ReferenceRequest

    request = ReferenceRequest.model_validate({
        "document": {"type": "base64", "data": base64.b64encode(_png()).decode()},
        "criteria": [{"name": "x", "options": {"answer": V_NUMBER}}, {"name": "y"}],
    })
    assert request.criteria[0].answer_type() == "value"


def test_a_value_is_guided_only_with_options_reference():
    """ZT-603 phase 7b: a value criterion is guided like any other — only with
    options.reference; its combine defaults to any."""
    from analysis.references import JobReferences

    refs = JobReferences(plan={"mode": "explicit", "criteria": {}})
    assert refs.guide(_value(), 0) is None
    guided = _value(reference={})
    guide = refs.guide(guided, 0)
    assert guide is not None and guide.applied is False
    assert guide.note == config.REFERENCE_NOT_IN_PLAN_NOTE
    assert guided.resolved_options()["reference"]["combine"] == "any"


# ===========================================================================
# parse_value — the one normalisation
# ===========================================================================


@pytest.mark.parametrize("text, want", [
    ("1200", 1200), ("1,200", 1200), ("12,345,678", 12345678), ("-12.5", -12.5), ("+7", 7),
    ("7.60", 7.6), ("1,200.50", 1200.5), ("0.5", 0.5), (".5", 0.5), ("1200.00", 1200),
    ("0.0001", 0.0001), ("0.12345", 0.12345), ("400", 400),
    ("123456789012345678901234567890", 123456789012345678901234567890),
])
def test_a_number_parses_to_a_plain_json_number(text, want):
    got = llm_answers.parse_value(text, "number")
    assert got == want and type(got) is type(want)
    dumped = json.dumps(got)
    assert "e" not in dumped.lower(), dumped                   # never an exponent


@pytest.mark.parametrize("text, reason", [
    ("12.30 CR", "number"), ("400W", "number"), ("$45.20", "number"), ("100-200", "number"),
    ("12,00", "number"), ("1,2345", "number"), ("1e5", "number"), ("1.", "number"), ("", "number"),
    ("one", "number"), ("1 200", "number"), ("−5", "number"),
    # Exact plain JSON numbers only: a decimal under 0.0001, or more digits than a double keeps.
    ("0.00001", "number_plain"), ("0.1234567890123456789", "number_plain"),
    ("12345678901234567.5", "number_plain"),
])
def test_a_number_that_does_not_parse_is_refused(text, reason):
    with pytest.raises(llm_answers.ValueUnparsed) as info:
        llm_answers.parse_value(text, "number")
    assert info.value.reason == reason and str(info.value) == config.VALUE_UNPARSED[reason]
    assert isinstance(info.value, ValueError)                  # a reasoned call's retry


@pytest.mark.parametrize("text, want", [("2024-02-29", "2024-02-29"), ("2026-12-01", "2026-12-01")])
def test_a_date_parses_to_iso(text, want):
    assert llm_answers.parse_value(text, "date") == want


@pytest.mark.parametrize("text", ["2023-02-29", "2024-13-01", "02/03/2024", "2024-2-3", "2024-02",
                                  "March 2024", "2024/02/03", "20240203", "2024-02-03T00:00"])
def test_a_date_that_is_not_a_full_iso_date_is_refused(text):
    with pytest.raises(llm_answers.ValueUnparsed) as info:
        llm_answers.parse_value(text, "date")
    assert info.value.reason == "date"


def test_text_is_kept_exactly():
    for text in ("12345678", "PG&E E-1 (Residential)", "123 Main St\nSpringfield, IL 62701", "Ø 7.60 kW",
                 "NONE", "  inner  spaces kept  ".strip()):
        assert llm_answers.parse_value(text, "text") == text


# ===========================================================================
# The reasoned answer — read_stated_value and value_validator
# ===========================================================================


@pytest.mark.parametrize("raw, fmt, want", [
    (None, "text", (None, None, False)),
    ("  12345678 ", "text", ("  12345678 ", "12345678", True)),
    ("", "text", ("", None, False)),
    ("   ", "number", ("   ", None, False)),
    ("1,200", "number", ("1,200", 1200, True)),
    ("7.60", "number", ("7.60", 7.6, True)),
    (1200, "number", ("1200", 1200, True)),
    (7.6, "number", ("7.6", 7.6, True)),
    (1200, "text", ("1200", "1200", True)),
    ("2024-02-29", "date", ("2024-02-29", "2024-02-29", True)),
    ("line one\nline two", "text", ("line one\nline two", "line one\nline two", True)),
])
def test_a_stated_value_is_read(raw, fmt, want):
    assert llm_answers.read_stated_value(raw, fmt) == want


@pytest.mark.parametrize("raw, fmt", [
    (True, "text"), (["a"], "text"), ({"v": 1}, "text"), (float("nan"), "number"),
    ("12.30 CR", "number"), ("02/03/2024", "date"), (20240203, "date"), (0.00001, "number"),
])
def test_an_unparseable_stated_value_is_a_retry(raw, fmt):
    with pytest.raises(ValueError):
        llm_answers.read_stated_value(raw, fmt)


def test_the_value_validator():
    validate = value_validator("q", _resolved(V_NUMBER))
    out = validate({"value": "1,200", "confidence": 88, "reason": "The summary sheet says 1,200 W."})
    assert out == {"score": 10, "verdict": "PASS", "confidence": 88,
                   "reason": "The summary sheet says 1,200 W.", "stated_defaulted": False,
                   "value": 1200, "found": True, "written": "1,200"}
    missing = validate({"value": None, "reason": "No module rating is printed."})
    assert (missing["score"], missing["verdict"], missing["found"], missing["value"], missing["written"]) == (
        1, "FAIL", False, None, None)
    assert missing["confidence"] == config.STATED_CONFIDENCE_DEFAULT and missing["stated_defaulted"] is True
    for bad in ({"no": "value"}, ["value"], {"value": "about 400"}, {"value": True}):
        with pytest.raises(ValueError):
            validate(bad)


def test_a_reasoned_value_is_one_answer_call_and_unparseable_is_retried(registry, monkeypatch):
    spec = registry.get("rs")
    script = _Script(stated={None: {"value": "2024-02-29", "confidence": 75, "reason": "Issued 2024-02-29."}})
    monkeypatch.setattr(transport, "_send", script)
    out = asyncio.run(calling.call_model(
        spec.body([{"role": "user", "content": "q"}], "answer"), label="answer/q",
        validator=value_validator("q", _resolved(V_DATE)), model=spec))
    assert len(script.calls) == 1 and out["value"] == "2024-02-29" and out["verdict"] == "PASS"
    assert "logprobs" not in script.calls[0][1]
    script = _Script(stated={None: {"value": "Feb 29, 2024", "confidence": 90, "reason": "x"}})
    monkeypatch.setattr(transport, "_send", script)
    with pytest.raises(exceptions.AnswerUnparsed):
        asyncio.run(calling.call_model(
            spec.body([{"role": "user", "content": "q"}], "answer"), label="escalate_answer/q",
            validator=value_validator("q", _resolved(V_DATE)), model=spec))
    assert len(script.calls) == inference_settings.MAX_LLM_RETRIES


# ===========================================================================
# The fast answer — read_written_value and rate_written_value
# ===========================================================================


def test_a_written_value_is_read_and_rated():
    tokens = [("1", 0.9), (",", 0.95), ("200", 0.99), (END, 0.98)]
    read = llm_answers.read_written_value(_Written("1,200", tokens), _resolved(V_NUMBER))
    p = 0.9 * 0.95 * 0.99 * 0.98
    assert read == {"written": "1,200", "text": "1,200", "value": 1200, "found": True,
                    "p": pytest.approx(p), "tokens": tokens}
    rated = llm_answers.rate_written_value(read, _resolved(V_NUMBER))
    confidence = round(100 * p)
    assert (rated["score"], rated["verdict"], rated["confidence"], rated["signal"]) == (10, "PASS", confidence, confidence)
    assert rated["reason"] == config.FAST_VALUE_REASON.format(
        written='"1,200"', p=p, decimals=units_settings.DETAIL_FLOAT_DECIMALS)
    assert rated["detail"] == {
        "type": "value", "format": "number", "value": 1200, "written": "1,200", "found": True,
        "confidence": confidence, "source": "readout",
        "written_tokens": [
            {"token": t, "p": round(q, units_settings.DETAIL_FLOAT_DECIMALS)} for t, q in tokens],
        "stated_defaulted": None}
    assert rated["unit"] == units_unit.value_unit(1200, found=True, format="number")
    assert units_detail.report(rated["unit"], {}) == {
        "type": "value", "format": "number", "value": 1200, "found": True}


@pytest.mark.parametrize("fmt", ["text", "number", "date"])
@pytest.mark.parametrize("text, tokens, p", [
    # The model ended its answer at once: the end token alone, its probability listed.
    ("", [(END, 0.97)], 0.97),
    # A server that sends a null content for the empty answer: the same.
    (None, [(END, 0.97)], 0.97),
    # Whitespace before the end token: still empty — the product of every listed token.
    ("\n", [("\n", 0.9), (END, 0.95)], 0.9 * 0.95),
    # An end token listed as an empty string.
    ("", [("", 0.8)], 0.8),
])
def test_the_not_found_answer_is_an_empty_answer(fmt, text, tokens, p):
    """Not on the page = the model writes NOTHING (it ends its answer at once): an empty answer
    whose token probabilities the server lists is not found — value null, written '' (the empty
    answer as written; whitespace kept), FAIL 1, confidence 100 × the listed tokens' product."""
    answer = {"type": "value", "format": fmt}
    read = llm_answers.read_written_value(_Written(text, tokens), _resolved(answer))
    assert (read["found"], read["value"], read["written"], read["text"]) == (False, None, text or "", "")
    assert read["p"] == pytest.approx(p)
    rated = llm_answers.rate_written_value(read, _resolved(answer))
    assert (rated["score"], rated["verdict"], rated["confidence"]) == (1, "FAIL", round(100 * p))
    assert rated["reason"] == config.FAST_VALUE_REASON_NONE.format(
        p=p, decimals=units_settings.DETAIL_FLOAT_DECIMALS)
    assert rated["detail"] == {
        "type": "value", "format": fmt, "value": None, "written": text or "", "found": False,
        "confidence": round(100 * p), "source": "readout",
        "written_tokens": [
            {"token": t, "p": round(q, units_settings.DETAIL_FLOAT_DECIMALS)} for t, q in tokens],
        "stated_defaulted": None}
    assert rated["unit"] == units_unit.value_unit(None, found=False, format=fmt)


def test_the_not_found_reason_names_no_sentinel():
    """The not-found reason is the service's sentence over the empty answer's probability — no
    written word is quoted (there is none)."""
    read = llm_answers.read_written_value(_Written("", [(END, 0.97)]), _resolved(V_TEXT))
    reason = llm_answers.rate_written_value(read, _resolved(V_TEXT))["reason"]
    assert reason == "Fast readout (no reasoning): not on the page (an empty answer, 0.9700)."
    assert not hasattr(config, "VALUE_NONE") and "NOT FOUND" not in config.FAST_VALUE_INSTRUCTION


@pytest.mark.parametrize("text", ["NOT FOUND", "Not found.", "(not found)"])
def test_not_found_written_out_is_text(text):
    """There is no sentinel: a model that writes "not found" anyway has written text — found, for
    format text (as written); a number or a date that it is not is unreadable."""
    tokens = [(text, 0.8), (END, 0.9)]
    read = llm_answers.read_written_value(_Written(text, tokens), _resolved(V_TEXT))
    assert (read["found"], read["value"], read["written"]) == (True, text, text)
    rated = llm_answers.rate_written_value(read, _resolved(V_TEXT))
    assert (rated["score"], rated["verdict"], rated["confidence"]) == (10, "PASS", 72)
    for answer in (V_NUMBER, V_DATE):
        with pytest.raises(llm_answers.ValueUnreadable):
            llm_answers.read_written_value(_Written(text, tokens), _resolved(answer))


def test_a_text_value_keeps_its_line_breaks_and_symbols():
    text = "123 Main St\nSpringfield, IL"
    tokens = [("123 Main St", 0.9), ("\n", 0.9), ("Springfield, IL", 0.9)]
    read = llm_answers.read_written_value(_Written(text + "\n", tokens), _resolved(V_TEXT))
    assert read["value"] == text and read["written"] == text + "\n"
    rated = llm_answers.rate_written_value(read, _resolved(V_TEXT))
    assert rated["reason"].startswith(f"Fast readout (no reasoning): {json.dumps(text)} ")


@pytest.mark.parametrize("written, summary", [
    (_Written("12345", [("1", 0.9)], finish="length"),
     config.VALUE_READOUT_CEILING.format(n=config.VALUE_FAST_MAX_TOKENS)),
    # An empty answer with no listed token probability (not even the end token's): unreadable.
    (_Written("", None), config.VALUE_READOUT_NO_PROBABILITIES),
    (_Written("", []), config.VALUE_READOUT_NO_PROBABILITIES),
    (_Written(None, None), config.VALUE_READOUT_NO_PROBABILITIES),
    (_Written("  \n", []), config.VALUE_READOUT_NO_PROBABILITIES),
    # An empty content whose listed tokens, before the end token, write text: the answer was
    # filed outside the content (as reasoning) — never read as not found.
    (_Written(None, [("12", 0.9), ("345", 0.9), (END, 0.9)]), config.VALUE_READOUT_HIDDEN),
    (_Written("", [("Acct", 0.9), (END, 0.9)]), config.VALUE_READOUT_HIDDEN),
    # An empty answer that reached the ceiling: the ceiling first.
    (_Written("", [(" ", 0.5)], finish="length"),
     config.VALUE_READOUT_CEILING.format(n=config.VALUE_FAST_MAX_TOKENS)),
    (_Written("12345", None), config.VALUE_READOUT_NO_PROBABILITIES),
    (_Written("12345", []), config.VALUE_READOUT_NO_PROBABILITIES),
    (_Written("about 400 W", [("about 400 W", 0.9)]),
     config.VALUE_READOUT_UNPARSED.format(chars=11, format="number", why=config.VALUE_UNPARSED["number"])),
])
def test_an_unreadable_written_value(written, summary):
    fmt = "number" if "about" in (written.text or "") else "text"
    with pytest.raises(llm_answers.ValueUnreadable) as info:
        llm_answers.read_written_value(written, _resolved({"type": "value", "format": fmt}))
    assert info.value.summary == summary
    assert not isinstance(info.value, ValueError)              # posted once, never retried
    assert summary.startswith("readout incomplete: ")
    assert "about" not in summary                              # its shape, never its text


def test_the_declared_keys_are_what_every_producer_emits():
    keys = list(llm_answers.VALUE_DETAIL)
    rated = llm_answers.rate_written_value(
        llm_answers.read_written_value(_Written("A1", [("A1", 0.5)]), _resolved(V_TEXT)), _resolved(V_TEXT))
    parsed = value_validator("q", _resolved(V_TEXT))({"value": None, "confidence": 60, "reason": "absent"})
    produced = [rated["detail"], llm_answers.stated_value_detail(parsed, _resolved(V_TEXT))]
    nullable = {k for k, f in llm_answers.VALUE_DETAIL.items() if f.nullable}
    for detail in produced:
        assert list(detail) == keys
        assert {k for k, v in detail.items() if v is None} <= nullable
    from analysis.llm_eval import VALUE_DETAIL_FIELDS
    assert list(VALUE_DETAIL_FIELDS) == keys and VALUE_DETAIL_FIELDS["value"].kind == "string_or_number"


def test_the_box_gate_is_found():
    assert llm_answers.wants_boxes({"type": "value", "found": True})
    assert not llm_answers.wants_boxes({"type": "value", "found": False})
    assert not llm_answers.wants_boxes({"type": "hits", "count": 3})


# ===========================================================================
# The prompts
# ===========================================================================


IMG = ("ZmFrZQ==", "the electric meter's number as printed")
PDF = ("ZmFrZQ==", "the date this bill was issued (not the due date)", None,
       "Statement date 02/29/2024 … Due 03/20/2024 … Meter 12345678")
PDF_NUMBER = ("ZmFrZQ==", "the PV module's rated power in watts", None,
              "System summary … Module: ACME 400 W … Inverter: 7.60 kW AC")

# sha256 of json.dumps(build_llm_prompt(..., answer=<resolved>), sort_keys=True,
# ensure_ascii=False) on the checked-in models.yaml, pinned when the value answer was added
# (ZT-603). The wording is config.py § Prompt wording, "Value answers" (VALUE_HEADING,
# VALUE_FORMAT_LINES, VALUE_INSTRUCTION, FAST_VALUE_INSTRUCTION,
# FAST_VALUE_SYSTEM_LINE) and llm/prompts.py VALUE_SCAFFOLD; regenerate on purpose, and say so.
VALUE_GOLDEN = [
    ("muse-glimmer", IMG, {}, V_TEXT, "4f264ba3bdc8854a1022992925e38c309c74197cc88058b35f5907f7d5694e8d"),
    ("qwen3.8-solo", PDF, {"document_kind": "pdf"}, V_DATE, "ed00b0c88c0cba5482d4284b42ccb56546b949a2768dfee5dae6afb11cc37e9f"),
    # A text-only entry on a page with an image: SCORING_ANSWER_TEXT_ONLY_SENTENCE.
    ("qwen3.5-4b", PDF_NUMBER, {"document_kind": "pdf"}, V_NUMBER, "730e6766bfb360999240438db6da11353187540b32cfc6c84ff3d26e7234bc99"),
]
FAST_VALUE_GOLDEN = [
    ("qwen3.8-solo", IMG, {}, V_TEXT, "cc794dc3c4c4d03b765ce45961d8b6de174b29aef0dcd792dc4167d4c4396363"),
    ("qwen3.8-solo", PDF, {"document_kind": "pdf"}, V_DATE, "27b2df759e6bc6ada9ecb19e0878e939018d81bd01aa22f5b5efd255d594290f"),
    ("qwen3.5-4b", PDF_NUMBER, {"document_kind": "pdf"}, V_NUMBER, "20ebc05fb0bbabf81072481c31abf1b6a4f8aae752088c0676357d525c9cd55d"),
]


@pytest.mark.parametrize("model_id, args, kwargs, answer, digest", VALUE_GOLDEN)
def test_the_reasoned_value_prompt_is_pinned(checked_in, model_id, args, kwargs, answer, digest):
    prompt = build_llm_prompt(*args, **kwargs, model=checked_in.get(model_id), answer=_resolved(answer))
    assert _hash(prompt) == digest


@pytest.mark.parametrize("model_id, args, kwargs, answer, digest", FAST_VALUE_GOLDEN)
def test_the_fast_value_prompt_is_pinned(checked_in, model_id, args, kwargs, answer, digest):
    prompt = build_llm_prompt(*args, **kwargs, model=checked_in.get(model_id), style="fast",
                              answer=_resolved(answer))
    assert prompt["max_tokens"] == config.VALUE_FAST_MAX_TOKENS
    assert _hash(prompt) == digest


def test_a_value_prompt_shares_the_page_prefix(checked_in):
    spec = checked_in.get("qwen3.8-solo")
    rating = build_llm_prompt(*PDF[:2], "auto", PDF[3], document_kind="pdf", model=spec)
    for answer in (V_TEXT, V_NUMBER, V_DATE):
        resolved = _resolved(answer)
        value = build_llm_prompt(*PDF, document_kind="pdf", model=spec, answer=resolved)
        assert value["messages"][0] == rating["messages"][0]                             # the system prompt
        assert value["messages"][1]["content"][0] == rating["messages"][1]["content"][0]  # the image
        prefix = "\n\n".join(_text(rating).split("\n\n")[:2])                            # context + text block
        assert "DOCUMENT TEXT" in prefix and _text(value).startswith(prefix)
        lines = f"{config.VALUE_HEADING}\n{config.VALUE_FORMAT_LINES[resolved['format']]}"
        assert _text(value).endswith(f"CRITERION: {PDF[1]}\n\n{lines}\n\n{config.VALUE_INSTRUCTION}\n\n"
                                     + json.dumps(VALUE_SCAFFOLD, indent=2))
        assert list(VALUE_SCAFFOLD) == ["value", "confidence", "reason"]
        assert value["max_tokens"] == spec.max_tokens["score"] and "logprobs" not in value
        assert value["response_format"] == {"type": "json_object"}
        # Fast: the same prefix; the written answer under FAST_VALUE_SYSTEM_LINE.
        fast = build_llm_prompt(*PDF, document_kind="pdf", model=spec, style="fast", answer=resolved)
        rating_fast = build_llm_prompt(*PDF[:2], "auto", PDF[3], document_kind="pdf", model=spec, style="fast")
        assert fast["messages"][0]["content"].endswith(config.FAST_VALUE_SYSTEM_LINE)
        assert fast["messages"][1]["content"][0] == rating_fast["messages"][1]["content"][0]
        assert _text(fast).endswith(f"CRITERION: {PDF[1]}\n\n{lines}\n\n{config.FAST_VALUE_INSTRUCTION}")
        assert "write nothing" in config.FAST_VALUE_INSTRUCTION and "NOT FOUND" not in _text(fast)
        assert fast["max_tokens"] == config.VALUE_FAST_MAX_TOKENS and fast["logprobs"] is True
        assert "response_format" not in fast


def test_strip_markers_leave_a_fast_value_prompt_only(checked_in):
    spec = checked_in.get("qwen3.8-solo")
    fast = _text(build_llm_prompt("ZmFrZQ==", "<|think_low|>meter", model=spec, style="fast",
                                  answer=_resolved(V_TEXT)))
    assert "CRITERION: meter" in fast and "<|think" not in fast
    assert "<|think_low|>meter" in _text(build_llm_prompt("ZmFrZQ==", "<|think_low|>meter", model=spec,
                                                           answer=_resolved(V_TEXT)))


def test_the_value_prompt_refusals(checked_in):
    from prompt.exemplar import ReferenceExample

    spec = checked_in.get("qwen3.8-solo")
    # A value answer takes references (ZT-603 phase 7b; test_reference_guidance.py pins them).
    example = ReferenceExample("x", "FAIL", None, "", "ZmFrZQ==",
                               answer={"type": "value", "format": "text", "value": None,
                                       "found": False})
    guided = build_llm_prompt(*IMG, model=spec, answer=_resolved(V_TEXT), references=[example])
    assert guided["messages"][1]["content"][0]["text"].startswith(
        "REFERENCE EXAMPLE — in this reference 'x' was not on the page;")
    with pytest.raises(ValueError, match="read reversed"):
        build_llm_prompt(*IMG, model=spec, style="fast", answer=_resolved(V_TEXT), reverse=True)


# ===========================================================================
# End to end — analysis.pipeline.analyze_document over a scripted _send
# ===========================================================================


def test_a_reasoned_value_end_to_end(registry, monkeypatch):
    rows = _Rows()
    monkeypatch.setattr(ledger, "usage_store", rows)
    script = _Script(stated={None: {"value": " 12345678 ", "confidence": 82,
                                    "reason": "The meter box reads 12345678."}})
    monkeypatch.setattr(transport, "_send", script)
    entry = _entry(_analyze([_value(V_TEXT)]))
    assert (entry["status"], entry["score"], entry["verdict"], entry["confidence"]) == ("ok", 10, "PASS", 82)
    # The reason is the model's evidence, never the value's carrier.
    assert entry["reason"] == "The meter box reads 12345678."
    detail = entry["detail"]
    assert "hint" not in detail and "confidence" not in detail and detail["value"] == 10
    assert detail["answer"] == {"type": "value", "format": "text", "value": "12345678", "written": " 12345678 ",
                                "found": True, "confidence": 82, "source": "stated", "written_tokens": None,
                                "stated_defaulted": False}
    assert detail["unit"] == {"type": "value", "format": "text", "value": "12345678", "found": True}
    assert entry["options_used"]["answer"] == {"type": "value", "format": "text"}
    assert "hint" not in entry["options_used"]
    assert [r["kind"] for r in rows.rows] == ["answer"] and len(script.reasoned()) == 1


def test_a_reasoned_value_not_found(registry, monkeypatch):
    monkeypatch.setattr(transport, "_send", _Script(stated={None: {
        "value": None, "confidence": 90, "reason": "No module rating is printed on this sheet."}}))
    entry = _entry(_analyze([_value(V_NUMBER)]))
    assert (entry["status"], entry["score"], entry["verdict"], entry["confidence"]) == ("ok", 1, "FAIL", 90)
    answer = entry["detail"]["answer"]
    assert (answer["value"], answer["written"], answer["found"]) == (None, None, False)
    assert entry["detail"]["unit"] == {"type": "value", "format": "number", "value": None, "found": False}


def test_a_reasoned_value_that_never_parses_errors_the_unit(registry, monkeypatch):
    script = _Script(stated={None: {"value": "12.30 CR", "confidence": 90, "reason": "x"}})
    monkeypatch.setattr(transport, "_send", script)
    entry = _entry(_analyze([_value(V_NUMBER)]))
    assert (
        entry["status"] == "error" and len(script.reasoned()) == inference_settings.MAX_LLM_RETRIES)


def test_a_fast_value_end_to_end(registry, monkeypatch):
    rows = _Rows()
    monkeypatch.setattr(ledger, "usage_store", rows)
    tokens = [("1", 0.97), (",", 0.95), ("200", 0.99)]
    script = _Script(written={None: _written_reply(tokens)})
    monkeypatch.setattr(transport, "_send", script)
    entry = _entry(_analyze([_value(V_NUMBER, model="fq", mode="fast")]))
    p = 0.97 * 0.95 * 0.99 * 1.0
    assert (entry["status"], entry["score"], entry["verdict"]) == ("ok", 10, "PASS")
    assert entry["confidence"] == round(100 * p)
    assert entry["reason"] == config.FAST_VALUE_REASON.format(
        written='"1,200"', p=p, decimals=units_settings.DETAIL_FLOAT_DECIMALS)
    answer = entry["detail"]["answer"]
    assert (answer["value"], answer["written"], answer["source"]) == (1200, "1,200", "readout")
    assert answer["written_tokens"] == [{"token": "1", "p": 0.97}, {"token": ",", "p": 0.95},
                                        {"token": "200", "p": 0.99}, {"token": END, "p": 1.0}]
    assert entry["detail"]["mode"] == "fast"
    # One written answer: greedy, posted once, kind fast; no reasoned call.
    assert len(script.calls) == 1 and not script.reasoned()
    sent = script.fast()[0]
    assert sent["max_tokens"] == config.VALUE_FAST_MAX_TOKENS and sent["temperature"] == 0
    assert [(r["kind"], r["label"]) for r in rows.rows] == [("fast", f"fast/{NAME}")]


def test_a_fast_value_not_found(registry, monkeypatch):
    """Not on the page: the model ends its answer at once — the end token alone, its probability
    listed — FAIL 1, confidence 100 × that probability, written ''."""
    monkeypatch.setattr(transport, "_send", _Script(written={None: _written_reply([], end_p=0.9)}))
    entry = _entry(_analyze([_value(V_DATE, model="fq", mode="fast")]))
    assert (entry["status"], entry["score"], entry["verdict"], entry["confidence"]) == ("ok", 1, "FAIL", 90)
    assert entry["reason"] == config.FAST_VALUE_REASON_NONE.format(
        p=0.9, decimals=units_settings.DETAIL_FLOAT_DECIMALS)
    answer = entry["detail"]["answer"]
    assert (answer["value"], answer["written"], answer["found"], answer["confidence"]) == (None, "", False, 90)
    assert answer["written_tokens"] == [{"token": END, "p": 0.9}]


@pytest.mark.parametrize("reply, needle", [
    (_written_reply([("1", 0.9)] * 3, finish="length"), config.VALUE_READOUT_CEILING.format(
        n=config.VALUE_FAST_MAX_TOKENS)),
    (_written_reply([("about 400 W", 0.9)]), "readout incomplete: the written value (11 characters) is not a number"),
    (_written_reply([("400", 0.9)], logprobs=False), config.VALUE_READOUT_NO_PROBABILITIES),
    # An empty answer with no listed token probability — no end token listed, or no logprobs at
    # all: its probability cannot be read, so it is never read as not found.
    (_written_reply([], end=False), config.VALUE_READOUT_NO_PROBABILITIES),
    (_written_reply([], logprobs=False), config.VALUE_READOUT_NO_PROBABILITIES),
])
def test_an_unreadable_fast_value_errors_the_unit(registry, monkeypatch, reply, needle):
    monkeypatch.setattr(transport, "_send", _Script(written={None: reply}))
    entry = _entry(_analyze([_value(V_NUMBER, model="fq", mode="fast")]))
    assert entry["status"] == "error" and needle in entry["error"], entry["error"]
    assert entry["error"].endswith(config.FAST_UNIT_ERROR_FIX)


@pytest.mark.parametrize("model, written, stated, mode, escalated, why", [
    # Confident (0.9 >= 80): the readout stands.
    ("fq", _written_reply([("12345678", 0.9)]), None, "fast", False, None),
    # Unsure (0.6 < 80): escalates to the reasoned value call on the escalation model.
    ("fq", _written_reply([("12345678", 0.6)]), {"value": "12345679", "confidence": 85, "reason": "r"},
     "reasoned", True, config.ESCALATION_WHY_CONFIDENCE.format(signal=60, threshold=80)),
    # The entry's own escalate_below.value (50): 0.6 stands there.
    ("fv", _written_reply([("12345678", 0.6)]), None, "fast", False, None),
    # Unreadable (the ceiling): escalates, its why the sentence.
    ("fq", _written_reply([("1", 0.99)] * 5, finish="length"), {"value": "12345679", "confidence": 85, "reason": "r"},
     "reasoned", True, config.VALUE_READOUT_CEILING.format(n=config.VALUE_FAST_MAX_TOKENS)),
    # Unsure, and the escalation fails: the complete readout's answer stands.
    ("fq", _written_reply([("12345678", 0.6)]), httpx.ConnectError("refused"),
     "fast", False, config.ESCALATION_WHY_CONFIDENCE.format(signal=60, threshold=80)),
    # An empty answer with no listed end token: unreadable — escalates, its why the sentence.
    ("fq", _written_reply([], end=False), {"value": "12345679", "confidence": 85, "reason": "r"},
     "reasoned", True, config.VALUE_READOUT_NO_PROBABILITIES),
])
def test_adaptive_value(registry, monkeypatch, model, written, stated, mode, escalated, why):
    script = _Script(written={None: written}, stated={None: stated})
    monkeypatch.setattr(transport, "_send", script)
    entry = _entry(_analyze([_value(V_TEXT, model=model, mode="adaptive")]))
    assert entry["status"] == "ok", entry["error"]
    detail = entry["detail"]
    escalation = detail["escalation"]
    assert (detail["mode"], escalation["escalated"]) == (mode, escalated)
    assert escalation["threshold"] == (50 if model == "fv" else 80)
    assert escalation["why"] is None if why is None else escalation["why"] == why, escalation
    answer = detail["answer"]
    if escalated:
        assert (detail["model"], answer["source"], answer["value"]) == ("rs", "stated", "12345679")
        assert entry["confidence"] == 85 and entry["reason"] == "r"
        fast = escalation["fast"]
        assert tuple(fast) == __import__("analysis.llm_eval", fromlist=["x"]).ESCALATION_FAST_VALUE_KEYS
        assert fast["coverage"] is None and fast["label"] is None and fast["count"] is None
        if why.startswith("confidence"):
            assert (fast["model"], fast["value"], fast["confidence"], fast["verdict"]) == (model, "12345678", 60, "PASS")
        else:
            assert (fast["value"], fast["confidence"], fast["verdict"]) == (None, None, None)
        assert len(script.reasoned()) == 1
    else:
        assert detail["model"] == model and answer["source"] == "readout" and answer["value"] == "12345678"
        assert (escalation["error"] is not None) == isinstance(stated, BaseException)


@pytest.mark.parametrize("end_p, escalated", [(0.97, False), (0.6, True)])
def test_adaptive_an_empty_answer_is_not_found(registry, monkeypatch, end_p, escalated):
    """An empty answer (the end token alone, listed) is a READ answer — not found — so it stands
    when confident and escalates on its confidence like any readout."""
    script = _Script(written={None: _written_reply([], end_p=end_p)},
                     stated={None: {"value": "12345679", "confidence": 85, "reason": "r"}})
    monkeypatch.setattr(transport, "_send", script)
    entry = _entry(_analyze([_value(V_TEXT, model="fq", mode="adaptive")]))
    assert entry["status"] == "ok", entry["error"]
    escalation = entry["detail"]["escalation"]
    assert escalation["escalated"] is escalated
    if escalated:
        assert escalation["why"] == config.ESCALATION_WHY_CONFIDENCE.format(signal=60, threshold=80)
        fast = escalation["fast"]
        assert (fast["value"], fast["confidence"], fast["verdict"]) == (None, 60, "FAIL")
        assert entry["detail"]["answer"]["value"] == "12345679"
    else:
        answer = entry["detail"]["answer"]
        assert (answer["value"], answer["found"], answer["written"], answer["source"]) == (None, False, "", "readout")
        assert (entry["verdict"], entry["score"], entry["confidence"]) == ("FAIL", 1, 97)
        assert not script.reasoned()


def test_adaptive_both_failed_errors_the_unit(registry, monkeypatch):
    monkeypatch.setattr(transport, "_send", _Script(
        written={None: _written_reply([("x", 0.9)], logprobs=False)}, stated={None: httpx.ConnectError("refused")}))
    entry = _entry(_analyze([_value(V_TEXT, model="fq", mode="adaptive")]))
    assert entry["status"] == "error"
    assert config.ADAPTIVE_BOTH_FAILED.split("{readout}")[1].split("{model")[0] in entry["error"]
    assert config.VALUE_READOUT_NO_PROBABILITIES in entry["error"]


def test_the_box_loop_runs_where_the_value_was_found(registry, monkeypatch):
    from llm import boxes as llm_boxes

    located: list[str] = []

    async def locate(name, **kwargs):
        located.append(name)
        return [], llm_boxes.Localization()

    monkeypatch.setattr(llm_boxes, "locate_criterion", locate)
    monkeypatch.setattr(transport, "_send", _Script(stated={
        None: {"value": "12345678", "confidence": 80, "reason": "r"}}))
    _entry(_analyze([_value(V_TEXT, name="found", boxes=True)], ), "found")
    assert located == ["found"]
    monkeypatch.setattr(transport, "_send", _Script(stated={None: {"value": None, "confidence": 80, "reason": "r"}}))
    _entry(_analyze([_value(V_TEXT, name="absent", boxes=True)]), "absent")
    assert located == ["found"]                                # not found: never located


def test_depends_on_a_value_gate(registry, monkeypatch):
    from api.schemas import CriterionInput

    def run(found: bool) -> dict:
        monkeypatch.setattr(transport, "_send", _Script(stated={None: (
            {"value": "12345678" if found else None, "confidence": 80, "reason": "r"})}))
        dependant = CriterionInput.model_validate({"name": "after", "depends_on": NAME, "options": {
            "answer": V_TEXT}})
        return _analyze([_value(V_TEXT), dependant])["assessment"]["per_criterion_scores"]

    assert run(True)["after"]["status"] == "ok"
    assert run(False)["after"]["status"] == "skipped"


def test_a_score_false_value_keeps_its_verdict(registry, monkeypatch):
    monkeypatch.setattr(transport, "_send", _Script(stated={None: {"value": "7.6", "confidence": 70,
                                                                       "reason": "r"}}))
    result = _analyze([_value(V_NUMBER, score=False)])
    entry = _entry(result)
    assert (entry["scored"], entry["score"], entry["verdict"], entry["detail"]["answer"]["value"]) == (
        False, 10, "PASS", 7.6)
    assert result["assessment"]["overall_score"] is None


# ── Aggregation: pages, then documents ──────────────────────────────────────────────────────


def _pages(found: dict[int, str | None]) -> _Script:
    """Each item answers its own value (None: not on the page) — reasoned, confidence 60 + item."""
    return _Script(stated={item: {"value": value, "confidence": 60 + item,
                                  "reason": f"page {item}: {value or 'nothing'}"}
                           for item, value in found.items()})


def _recompute(level_unit: dict, members: dict, rule: str) -> dict:
    """A value level's result from its members' units alone (``aggregate.units``): the verdict
    convention — the first member (in order) that found it (any) / that did not (worst / all),
    else the first."""
    order = list(members)
    want = rule == "any"
    chosen = next((label for label in order if members[label]["found"] is want), order[0])
    kept = {k: v for k, v in members[chosen].items() if k not in ("rule", "units")}
    return {**kept, "rule": "worst" if rule == "all" else rule}


@pytest.mark.parametrize("pages, documents, found, top", [
    # any / any: document 0 found it on its SECOND page (item 1) — the first found in page order.
    ("any", "any", {0: None, 1: "A", 2: "B", 3: "C"}, ("document 0", 1, "A")),
    # any / any: none found on document 0 — document 1's first found page.
    ("any", "any", {0: None, 1: None, 2: None, 3: "D"}, ("document 1", 3, "D")),
    # any / any: none found anywhere — the first member's FAIL.
    ("any", "any", {0: None, 1: None, 2: None, 3: None}, ("document 0", 0, None)),
    # worst / worst: the first page that did NOT find it.
    ("worst", "worst", {0: "A", 1: "B", 2: None, 3: "C"}, ("document 1", 2, None)),
    # all = worst: every page found it — the first member.
    ("all", "all", {0: "A", 1: "B", 2: "C", 3: "D"}, ("document 0", 0, "A")),
    # any pages, all documents: each document's first found page; then the first document that did not.
    ("any", "all", {0: None, 1: "A", 2: None, 3: None}, ("document 1", 2, None)),
    ("worst", "any", {0: "A", 1: None, 2: "B", 3: "C"}, ("document 1", 2, "B")),
])
def test_oa_every_aggregate_rule_over_pages_and_documents(registry, monkeypatch, pages, documents, found, top):
    """The Operations Assistant's rules: the criterion's top-level value, verdict, score,
    confidence and reason all come from ONE page — the kept member (``detail.aggregate.from``, at
    each level); every page's own answer is in ``items[].detail.answer``; each level is
    recomputed from its ``aggregate.units`` alone."""
    monkeypatch.setattr(transport, "_send", _pages(found))
    entry = _entry(_analyze([_value(V_TEXT, aggregate={"pages": pages, "documents": documents})],
                            documents=2, two_page=True))
    assert entry["status"] == "ok", entry["error"]
    document, item, value = top
    # Every page's own answer, in items[] (the OA reads each).
    assert [i["detail"]["answer"]["value"] for i in entry["items"]] == [found[n] for n in range(4)]
    assert [i["detail"]["answer"]["confidence"] for i in entry["items"]] == [60 + n for n in range(4)]
    kept = entry["items"][item]
    # The top level IS that page: value, found, verdict, score, confidence, reason.
    assert entry["detail"]["answer"] == kept["detail"]["answer"]
    assert entry["detail"]["answer"]["value"] == value
    assert (entry["verdict"], entry["score"], entry["confidence"]) == (kept["verdict"], kept["score"], kept["confidence"])
    assert entry["reason"].endswith(kept["reason"]) and f"→ {document}" in entry["reason"]
    assert f"→ item {item}" in entry["reason"]
    block = entry["detail"]["aggregate"]
    assert (block["rule"], block["from"]) == (documents, document)
    # Each level recomputed from aggregate.units alone.
    level = entry["detail"]["unit"]
    assert level == _recompute(level, block["units"], documents)
    for label, member in block["units"].items():
        assert member == {**_recompute(member, member["units"], pages), "units": member["units"]}
    assert {k: v for k, v in level.items() if k != "rule"} == kept["detail"]["unit"]


def test_oa_a_single_page_value_sits_on_the_entry(registry, monkeypatch):
    """A one-page document: no aggregate; the entry's own detail.answer beside its reason, score,
    verdict and confidence — and the result's schema_version stays 3 (a new answer type is
    additive; the Operations Assistant rejects every other version)."""
    from analysis import pipeline

    monkeypatch.setattr(transport, "_send", _pages({0: "A"}))
    result = _analyze([_value(V_TEXT)])
    assert result["schema_version"] == pipeline.SCHEMA_VERSION == 3
    entry = _entry(result)
    assert "aggregate" not in entry["detail"] and entry["detail"]["answer"]["value"] == "A"
    assert (entry["reason"], entry["confidence"], entry["verdict"], entry["score"]) == ("page 0: A", 60, "PASS", 10)
    assert entry["items"][0]["detail"]["answer"] == entry["detail"]["answer"]


@pytest.mark.parametrize("pages, kept", [("any", 1), ("worst", 0), ("all", 0)])
@pytest.mark.parametrize("mode", ["reasoned", "fast"])
def test_oa_the_headline_answer_sits_on_the_entry_over_two_pages(registry, monkeypatch, pages, kept, mode):
    """The Operations Assistant reads ``per_criterion_scores[<name>].detail.answer`` — the
    criterion's OWN entry, never only items[] or another key — beside the entry's reason, score,
    verdict and confidence, all of ONE page: the kept member (``detail.aggregate.from``). Two pages
    of one document, only the SECOND finds the value: any keeps it (item 1); worst / all keep the
    first that did not (item 0). schema_version stays 3."""
    from analysis import pipeline

    if mode == "reasoned":
        script = _pages({0: None, 1: "12345678"})
        options = {}
    else:
        script = _Script(written={0: _written_reply([], end_p=0.95),
                                  1: _written_reply([("1234", 0.9), ("5678", 0.8)])})
        options = {"model": "fq", "mode": "fast"}
    monkeypatch.setattr(transport, "_send", script)
    raw = (DOCS / "invoice_two_page.pdf").read_bytes()
    from documents import loading
    doc = loading.load_document_bytes(raw, "bill.pdf", None, keep_source=True)
    result = asyncio.run(pipeline.analyze_document([doc], [_value(V_TEXT, aggregate={"pages": pages}, **options)]))
    assert result["schema_version"] == pipeline.SCHEMA_VERSION == 3
    entry = _entry(result)
    assert entry["status"] == "ok" and len(entry["items"]) == 2
    page = entry["items"][kept]
    answer = entry["detail"]["answer"]
    # The headline answer IS the kept page's — value, found, confidence, written — on the entry.
    assert answer == page["detail"]["answer"]
    assert (answer["value"], answer["found"]) == (("12345678", True) if kept == 1 else (None, False))
    assert answer["confidence"] == entry["confidence"] == page["confidence"]
    assert (entry["verdict"], entry["score"]) == (page["verdict"], page["score"])
    assert entry["reason"].endswith(page["reason"]) and f"→ item {kept}" in entry["reason"]
    assert (entry["detail"]["aggregate"]["level"], entry["detail"]["aggregate"]["from"]) == ("pages", f"item {kept}")
    # The other page's own answer is still there, in items[].
    other = entry["items"][1 - kept]["detail"]["answer"]
    assert other["found"] is (kept == 0)


# ===========================================================================
# Discovery
# ===========================================================================


def test_get_answer_types_serves_value():
    payload = llm_answers.answer_types_payload()
    spec = payload["types"]["value"]
    assert spec["accepts"] == config.ANSWER_ACCEPTS["value"]
    assert spec["rules"] == ["any", "worst", "all"]
    assert (
        spec["defaults"] == {"format": "text"}
        and spec["aggregate"] == {"llm": ruleset.VALUE_AGGREGATE})
    assert spec["judging"] == config.ANSWER_JUDGING["value"]
    assert spec["readout"]["paths"] == config.ANSWER_READOUT_SUMMARY["value"]
    assert spec["answer_schema"]["properties"]["format"]["anyOf"][0]["enum"] == list(
        taxonomy.VALUE_FORMATS)
    assert spec["allows"]["hint"] == config.ANSWER_ALLOWS_NO_HINT
    assert spec["allows"]["boxes"].startswith("yes") and spec["allows"]["debias"].startswith("no")
    assert spec["allows"]["score_false"] == config.ANSWER_ALLOWS_SCORE_FALSE
    assert spec["signal_floor"] == config.ANSWER_SIGNAL_FLOORS["value"]
    # hint belongs to the rating alone: every other type (and every label kind) says so.
    assert payload["types"]["rating"]["allows"]["hint"].startswith("quality | presence | auto")
    for name in ("hits", "label", "value"):
        assert payload["types"][name]["allows"]["hint"] == config.ANSWER_ALLOWS_NO_HINT
    for kind in payload["types"]["label"]["kinds"].values():
        assert kind["allows"]["hint"] == config.ANSWER_ALLOWS_NO_HINT
    assert payload["result"]["unit"]["value"]["value"]["kind"] == "string_or_number"
    assert list(payload["result"]["answer"]["value"]) == list(llm_answers.VALUE_DETAIL)


def test_get_criterion_types_lists_value(checked_in):
    from api.introspection import list_criterion_types

    payload = json.loads(list_criterion_types().body.decode("utf-8"))
    assert payload["answer"]["types"]["llm"] == ["rating", "hits", "label", "value"]
    assert payload["answer"]["rules"]["value"] == ["any", "worst", "all"]
    assert payload["aggregate"]["defaults"]["llm (value)"] == ruleset.VALUE_AGGREGATE
    assert payload["types"]["llm"]["defaults"]["hint"] == "auto"
    hint = payload["types"]["llm"]["options_schema"]["properties"]["hint"]
    assert hint["default"] is None


def test_get_models_shows_escalate_below_value(registry):
    from api.introspection import list_models

    payload = json.loads(list_models().body.decode("utf-8"))
    by_id = {m["id"]: m for m in payload["models"]}
    assert (
        by_id["fq"]["fast"]["escalate_below"]["value"]
        == models_settings.FAST_DEFAULT_ESCALATE_BELOW)
    assert by_id["fv"]["fast"]["escalate_below"]["value"] == 50
    assert by_id["fq"]["fast"]["calibrated"]["value"] is False


# ===========================================================================
# References: from_job copies a value answer whole (Postgres; ZT-603 phase 7a)
# ===========================================================================


@pytest.fixture(scope="module")
def client(need_postgres):
    from fastapi.testclient import TestClient

    import main

    with TestClient(main.app) as c:
        yield c


def test_from_job_copies_a_value_answer_whole(client, monkeypatch):
    import base64

    from test_fast_mode import _wait

    previous = use_registry(load_registry(env={}))
    try:
        monkeypatch.setattr(transport, "_send", _Script(stated={None: {
            "value": "12345678", "confidence": 80, "reason": "r", "score": 8, "verdict": "PASS"}}))
        doc = {"type": "base64", "data": base64.b64encode(_png()).decode("ascii"), "filename": "p.png"}
        r = client.post("/assess", json={"document": doc, "criteria": [
            {"name": "meter", "options": {"answer": V_TEXT}}, {"name": "plain"}]})
        assert r.status_code == 202, r.text
        job = _wait(client, f"/jobs/{r.json()['job_id']}", ("completed", "failed"), "phase")
        assert job["phase"] == "completed", job
        stored = {c["name"]: c for c in job["result"]["request"]["criteria"]}
        assert stored["meter"]["options"]["answer"] == {"type": "value", "format": None}
        assert stored["meter"]["options"]["hint"] is None
        meter = job["result"]["assessment"]["per_criterion_scores"]["meter"]
        assert meter["detail"]["answer"]["value"] == "12345678"
        model = transport._send
        model.calls.clear()
        r = client.post("/references", json={"from_job": job["job_id"], "description": "x",
                                             "regions": {"meter": [], "plain": []}})
        assert r.status_code == 202, r.text
        ref = _wait(client, f"/references/{r.json()['reference_id']}", ("ready", "failed"), "status")
        assert ref["status"] == "ready", ref
        entry = ref["record"]["criteria"]["meter"]
        unit = next(u for u in meter["items"] if u["item"] == 0)
        assert entry["observed"] == {"job_id": job["job_id"], "method": "llm", **unit}
        assert entry["expected"] == {
            "answer": {"type": "value", "format": "text", "value": "12345678", "found": True},
            "verdict": "PASS", "score": 10, "reason": "r", "reason_source": "model",
            "source": "pipeline"}
        assert entry["input"]["options"]["answer"] == {"type": "value", "format": None}
        assert entry["usable"] is True and model.calls == []
    finally:
        use_registry(previous)
