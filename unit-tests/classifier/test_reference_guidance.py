"""References guide every answer type and every mode (ZT-603 phase 7b, § 11's guidance half).

No model server and no Postgres: prompts are built directly, plans are built by hand (their
composites written to the session's reference store) and the model is scripted at
``inference.transport._send`` (the model's limit, the label → kind mapping and the usage rows
stay real).
What is pinned:

  * **The fit rule** (§ 1, ``references.model.fit`` / ``api.criterion_options.answer_unfit``) —
    the same answer type and kind; a choice / levels the same label SET (order, meanings and
    ``pass.labels`` free); a value the same format; a rating never fits a typed criterion, nor
    the reverse; a stored answer that no longer validates never fits.
  * **options.reference.combine** — the ``Combine`` literal is ``config.REFERENCE_COMBINES``;
    each type's rules and default (a verdict-less choice: mean only, its default mean; a value:
    any / all, mean a 400; hits: never sum); a verdict-less LEVELS keeps any / all (its levels
    are ordered, as an aggregate level's).
  * **The captions** (``prompt.exemplar.ReferenceExample.caption``,
    ``prompt.wording.REFERENCE_CAPTIONS``) per type and
    mode — a rating's unchanged, a FAST rating's score − 1 (8 → 7, 7.5 → 6.5), a count (and "or
    more"), a label with / without its verdict, a value or "not on the page", a readout's null
    reason never quoted, the fast markers stripped.
  * **The prompts** — the guided REASONED rating prompts byte-identical to 7ddc4eb
    (``GUIDED_RATING_PINS``, captured there), every other guided prompt pinned
    (``GUIDED_GOLDEN``: a fast rating, hits / yesno / choice / value reasoned and fast, a
    debiased yes / no's reversed order) and laid out as § 5 says — the examples first, the
    guard and the CANDIDATE heading, then that type's prompt UNCHANGED (its text part equals
    the unguided one's), ``REFERENCE_SYSTEM_SENTENCE`` after the system prompt; the fast box
    prompts with examples (``FAST_BOX_GUIDED_GOLDEN``) — the ask / grid refine the reasoned
    guided messages with reasoning off.
  * **Pairing** (``plan_calls``) — a rating / hits / value by its re-judged side, a label by two
    DIFFERENT labels (one label's examples in separate calls); ``rejudged`` per type under the
    REQUEST criterion's pass block.
  * **Combine = the level formula under any / all** — a typed answer's guided calls
    (``llm_eval._combine_typed``) equal ``analysis.aggregate.aggregate_level`` over the same units
    (unit, ``detail.answer``, score, verdict, confidence); a ``mean`` POOLS the calls into one
    answer judged as one (the user's rule C — ``test_guided_pool.py`` pins it, every type and
    form, with the worked examples; a verdict-less choice's reasoned pool here).
  * **End to end** (``analyze_document`` with a hand plan): a fast rating (one contrastive
    readout, the calibration mark; under ``mean`` too), reasoned hits under ``mean`` (pooled by
    support: rows, the untagged unit,
    the ``references.json`` records ``_record`` writes — kind, a typed ``answer``), a reasoned
    yes / no under ``all`` (a yes paired with a no), a debiased fast yes / no (both orders shown
    the same examples) and a plain one (calibrated, marked), a verdict-less fast choice (one
    label's examples in separate calls, mixed, calibrated), a judged choice and a judged levels
    in every mode, a fast value under ``all``, a hits number path's continuation carrying the
    prefix, adaptive (a rating and a hits readout that stand; a rating, a yes / no, a hits count
    and a value that escalate to guided reasoned calls on the escalation model —
    ``escalation_calls``, ``kind: "escalation"`` records —, planned for ITS image limit), the
    REQUEST criterion's pass block flipping every shown verdict (captions, pairing,
    ``detail.reference.examples``, records), a refused readout beside a good one, guided
    escalation calls that partly or all fail, every readout refused then escalated (its note), a
    model that lost its image room since submit, a fast criterion whose every guided readout is
    refused (the unit errors), the mismatch note.
  * **The box loop** — a yes / no shows its "yes" examples only, a value its found ones (each
    as a PASS-side example), a rating as before; a guided fast loop end to end, under pass
    ["yes"] and under pass ["no"] (the criterion's answer reaches the selection); the note when
    the examples with regions are all on the side the loop is not shown.
  * **auto** — the per-item pick skips an example that does not fit, naming it; the catalogue
    line re-judged under the request criterion (submit, ``references.resolve``).
  * **resolve** — an explicit ``options.reference.criterion`` naming an example of another label
    set or value format is the 400.
  * **Introspection** — ``GET /answer-types`` ``allows.references`` yes for every type and kind.
  * **The review-round-2 decisions** — every guided readout failing: any refusal escalates
    (adaptive) / is the unit's error (fast) whatever the call order, transport errors alone
    error the unit (F6), the FIRST refusal in plan order reported / escalated on when several
    were refused (T3); a readout ``mean`` POOLED and judged as one readout (rule C, replacing F7:
    a "9" and a "2" at 0.95 pool to a FAIL 2 at 50, which adaptive escalates; a count's pooled
    likeliest count and P(verdict side); a label's sentence over its pool); a typed box caption says what
    it shows, no verdict (F8); a censored count below pass.min is unjudged, alone in its call,
    captioned and catalogued without a verdict (F20); a label caption spells the label as the
    request does (F23); the ``auto`` pick re-judged, unit and end to end (R1-F12); the
    catalogue entry's score following its re-judged verdict; a guided hits mean stored as a
    decimal count the record schema admits (F5 — its winning side's mean count, rule C); a cv
    fallback's stored reason without the service's note.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import typing

import httpx
import numpy as np
import pytest

import config
from analysis import llm_eval
from analysis import pipeline as analysis_pipeline
from analysis.aggregate import Member, aggregate_level
from analysis.references import JobReferences, box_selection, plan_calls, rejudged
from api import criterion_options
from api.schemas import AssessRequest, CriterionInput
from confidence import wording as confidence_wording
from documents import loading
from inference import transport
from llm import answers as llm_answers
from llm import confidence as llm_confidence
from llm.prompts import (
    BoxExample,
    build_bbox_prompt,
    build_llm_prompt,
    build_marks_prompt,
    build_verify_prompt,
)
from models.registry import load_registry, use_registry
from prompt import wording as prompt_wording
from prompt.exemplar import ReferenceExample
from references.model import Reference, composite_name, fit
from references.render import catalogue_text
from references.resolve import ReferenceResolutionError, resolve_references
from references.store import reference_files
from results.evaluation import Outcome
from scoring import headline as scoring_headline
from test_fast_mode import readout_response
from test_hits_answers import _stream
from test_value_answers import _written_reply
from units import detail as units_detail
from units import settings as units_settings
from usage import ledger

SOLO = "qwen3.8-solo"
MUSE = "muse-glimmer"
CAND = "Q0FORA=="
END = "<|im_end|>"


@pytest.fixture
def checked_in():
    """The checked-in models.yaml as the process registry (qwen3.8-solo: fast, prefill, three
    images, a rating and a yes / no calibration; the escalation model muse-glimmer)."""
    reg = load_registry()
    previous = use_registry(reg)
    yield reg
    use_registry(previous)


@pytest.fixture
def solo(checked_in):
    return checked_in.get(SOLO)


def _hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _resolved(answer: dict) -> dict:
    return llm_answers.resolve(answer, criterion_type="llm")


def _c(name="q", score=True, **options) -> CriterionInput:
    return CriterionInput.model_validate({"name": name, "type": "llm", "score": score,
                                         "options": options})


# ── Answers and stored entries ─────────────────────────────────────────────

RATING = {"type": "rating"}
HITS = {"type": "hits", "pass": {"min": 2}}
YESNO = {"type": "label", "kind": "yesno"}
CHOICE = {"type": "label", "kind": "choice", "labels": ["utility bill", "permit", "other"],
          "pass": {"labels": ["utility bill"]}}
UNJUDGED = {"type": "label", "kind": "choice", "labels": ["utility bill", "permit", "other"]}
LEVELS = {"type": "label", "kind": "levels", "levels": ["low", "mid", "high"]}
JUDGED_LEVELS = {**LEVELS, "pass": {"labels": ["mid", "high"]}}
VALUE = {"type": "value"}
NUMBER = {"type": "value", "format": "number"}


def _stored(input_answer, expected_answer, *, verdict="PASS", score=10, reason=None, key=None):
    """A usable record entry: the stored criterion (answering ``input_answer``) and its expected
    answer."""
    options = {} if input_answer is None else {"answer": input_answer}
    return {"usable": True, "guides": True,
            "input": {"name": "x", "type": "llm", "key": key, "options": options},
            "expected": {"answer": expected_answer, "verdict": verdict, "score": score,
                         "reason": reason, "reason_source": "model" if reason else None,
                         "source": "pipeline"},
            "region_source": "whole_page", "regions": [], "composite": "c.x.jpg"}


# ===========================================================================
# The fit rule (§ 1)
# ===========================================================================


def test_an_example_fits_only_its_own_answer_type_and_kind():
    rating = _stored(None, {"type": "rating", "score": 8})
    count = _stored({"type": "hits"}, {"type": "hits", "count": 3, "censored": False})
    yes = _stored(YESNO, {"type": "label", "kind": "yesno", "label": "yes"})
    found = _stored(VALUE, {"type": "value", "format": "text", "value": "x", "found": True})
    for entry, answer in ((rating, RATING), (count, HITS), (yes, YESNO), (found, VALUE)):
        assert fit(entry, _resolved(answer)) is None
    # A rating never fits a typed criterion, nor the reverse.
    assert fit(rating, _resolved(YESNO)) == config.REFERENCE_UNFIT_TYPE.format(
        theirs="a rating", ours="a label yesno")
    assert fit(yes, _resolved(RATING)) == config.REFERENCE_UNFIT_TYPE.format(
        theirs="a label yesno", ours="a rating")
    assert fit(count, _resolved(RATING)) is not None and fit(rating, _resolved(HITS)) is not None
    # A yesno is not a choice; a choice is not a levels.
    assert fit(yes, _resolved(CHOICE)) == config.REFERENCE_UNFIT_TYPE.format(
        theirs="a label yesno", ours="a label choice")
    choice = _stored(CHOICE, {"type": "label", "kind": "choice", "label": "permit"})
    levels = _stored(LEVELS, {"type": "label", "kind": "levels", "label": "mid"})
    assert fit(choice, _resolved({**LEVELS, "levels": CHOICE["labels"]})) is not None
    assert fit(levels, _resolved(LEVELS)) is None
    # A value of another format does not fit.
    assert fit(found, _resolved(NUMBER)) == config.REFERENCE_UNFIT_TYPE.format(
        theirs="a text value", ours="a number value")


def test_a_choice_fits_by_its_label_set_whatever_the_order_meanings_and_pass():
    choice = _stored(CHOICE, {"type": "label", "kind": "choice", "label": "permit"})
    same = {"type": "label", "kind": "choice",
            "labels": [{"label": "  Permit ", "means": "a building permit"}, "OTHER",
                       "Utility Bill"],
            "pass": {"labels": ["permit"]}}
    assert fit(choice, _resolved(same)) is None                       # label_key: case, spaces
    assert fit(choice, _resolved(UNJUDGED)) is None                   # no pass.labels at all
    other = {"type": "label", "kind": "choice", "labels": ["utility bill", "lease", "other", "deed"]}
    assert fit(choice, _resolved(other)) == config.REFERENCE_UNFIT_LABELS.format(
        theirs="'permit'", ours="'lease', 'deed'")
    subset = {"type": "label", "kind": "choice", "labels": ["utility bill", "permit"]}
    assert fit(choice, _resolved(subset)) == config.REFERENCE_UNFIT_LABELS.format(
        theirs="'other'", ours=config.REFERENCE_UNFIT_NONE)


def test_a_stored_answer_that_no_longer_validates_never_fits():
    broken = _stored({"type": "tally"}, {"type": "tally", "count": 1})
    why = fit(broken, _resolved(CHOICE))
    assert why is not None and why.startswith("its stored answer no longer validates (")


# ===========================================================================
# options.reference.combine
# ===========================================================================


def test_the_combine_literal_is_the_config_tuple():
    assert typing.get_args(criterion_options.Combine) == config.REFERENCE_COMBINES


@pytest.mark.parametrize("answer, score, rules, default", [
    (None, True, ("any", "all", "mean"), "any"),
    (HITS, True, ("any", "all", "mean"), "any"),
    (YESNO, True, ("any", "all", "mean"), "any"),
    (CHOICE, True, ("any", "all", "mean"), "any"),
    (UNJUDGED, False, ("mean",), "mean"),
    (LEVELS, False, ("any", "all", "mean"), "any"),
    (VALUE, True, ("any", "all"), "any"),
])
def test_each_answer_type_combines_by_its_own_rules(answer, score, rules, default):
    options = {"reference": {}} if answer is None else {"reference": {}, "answer": answer}
    c = _c(score=score, **options)
    assert criterion_options.reference_combine(c.resolved_answer()) == (rules, default)
    assert c.resolved_options()["reference"]["combine"] == default
    for rule in config.REFERENCE_COMBINES:
        sent = {**options, "reference": {"combine": rule}}
        if rule in rules:
            assert _c(score=score, **sent).resolved_options()["reference"]["combine"] == rule
        else:
            with pytest.raises(Exception) as info:
                _c(score=score, **sent)
            assert "is not a rule" in str(info.value)


def test_hits_never_sums_its_guided_calls():
    with pytest.raises(Exception) as info:
        _c(answer=HITS, reference={"combine": "sum"})
    assert "options.reference.combine" in str(info.value)


@pytest.mark.parametrize("mode", [None, "fast", "adaptive"])
def test_a_hits_up_to_never_combines_its_guided_calls_by_mean(checked_in, mode):
    """The aggregate's own rule (HITS_UP_TO_MEAN): a readout's "up_to or more" bucket is a lower
    bound, so a mean of guided calls beside an up_to is refused — in every mode, as a level's is."""
    options = {"model": SOLO, "answer": {"type": "hits", "pass": {"min": 3}, "up_to": 3}}
    if mode is not None:
        options["mode"] = mode
    with pytest.raises(Exception) as info:
        _c(**options, reference={"combine": "mean"})
    assert "options.reference.combine: " + config.HITS_UP_TO_REFERENCE_MEAN.format(
        name="q", accepts=llm_answers.accepts("hits", None)) in str(info.value)
    for rule in ("any", "all"):
        assert _c(**options, reference={"combine": rule}).uses_references()
    # Without up_to a guided hits mean is accepted; unset combine resolves to any.
    assert _c(**{**options, "answer": HITS}, reference={"combine": "mean"}).uses_references()
    assert _c(**options, reference={}).resolved_options()["reference"]["combine"] == "any"


def test_combine_null_round_trips_through_the_payload():
    c = _c(answer=UNJUDGED, score=False, reference={})
    dump = c.model_dump()
    assert dump["options"]["reference"]["combine"] is None
    assert CriterionInput.model_validate(dump).resolved_options() == c.resolved_options()


# ===========================================================================
# The captions (prompt.wording.REFERENCE_CAPTIONS)
# ===========================================================================


def _ex(answer, verdict="PASS", score=None, reason="", whole=False, criterion="the thing",
        image="UEFTUw=="):
    return ReferenceExample(criterion=criterion, verdict=verdict, score=score, reason=reason,
                            image_b64=image, whole_page=whole, answer=answer)


def test_a_rating_caption_is_todays_and_a_fast_one_prints_the_score_minus_one():
    passed = _ex({"type": "rating", "score": 8}, score=8, reason="two storeys")
    assert passed.caption() == (
        "REFERENCE EXAMPLE — in this reference 'the thing' was PASS (8): two storeys; the "
        "coloured box outlines it.")
    assert passed.caption(fast=True) == (
        "REFERENCE EXAMPLE — in this reference 'the thing' was PASS (7): two storeys; the "
        "coloured box outlines it.")
    # A rating without its answer dict (the 7a call shape) captions the same.
    assert ReferenceExample("the thing", "PASS", 8, "two storeys", "UEFTUw==").caption() == (
        passed.caption())
    decimal = _ex({"type": "rating", "score": 7.5}, verdict="PASS", score=7.5)
    assert "was PASS (7.5);" in decimal.caption() and "was PASS (6.5);" in decimal.caption(fast=True)
    failed = _ex({"type": "rating", "score": 2}, verdict="FAIL", score=2, whole=True)
    assert failed.caption(fast=True) == (
        "REFERENCE EXAMPLE — in this reference 'the thing' was FAIL (1) — an example of what does "
        "NOT satisfy the criterion; the whole image is the example.")
    marginal = _ex({"type": "rating", "score": 5}, verdict="MARGINAL", score=5)
    assert "was MARGINAL (4) — a borderline case;" in marginal.caption(fast=True)


@pytest.mark.parametrize("fast", [False, True])
def test_a_typed_caption_speaks_its_answer_the_same_in_both_modes(fast):
    def caption(answer, verdict="PASS", reason=""):
        return _ex(answer, verdict=verdict, reason=reason).caption(fast=fast)

    assert caption({"type": "hits", "count": 3, "censored": False}) == (
        "REFERENCE EXAMPLE — in this reference 'the thing' counted 3 (PASS); the coloured box "
        "outlines it.")
    assert caption({"type": "hits", "count": 9, "censored": True}, "FAIL", "too few") == (
        "REFERENCE EXAMPLE — in this reference 'the thing' counted 9 or more (FAIL): too few; "
        "the coloured box outlines it.")
    assert caption({"type": "label", "kind": "yesno", "label": "yes"}) == (
        "REFERENCE EXAMPLE — in this reference 'the thing' was 'yes' (PASS); the coloured box "
        "outlines it.")
    assert caption({"type": "label", "kind": "choice", "label": "Utility bill"}, None) == (
        "REFERENCE EXAMPLE — in this reference 'the thing' was 'Utility bill'; the coloured box "
        "outlines it.")
    assert caption({"type": "value", "format": "text", "value": "0042-1777-3", "found": True}) == (
        "REFERENCE EXAMPLE — in this reference 'the thing' was '0042-1777-3'; the coloured box "
        "outlines it.")
    assert caption({"type": "value", "format": "number", "value": 1200.5, "found": True}).count(
        "'1200.5'") == 1
    assert caption({"type": "value", "format": "text", "value": None, "found": False}, "FAIL") == (
        "REFERENCE EXAMPLE — in this reference 'the thing' was not on the page; the coloured box "
        "outlines it.")


def test_a_fast_caption_strips_the_markers(solo):
    marked = _ex({"type": "label", "kind": "yesno", "label": "yes"},
                 criterion="a meter <|think_on|>", reason="seen <|think_high|>")
    prompt = build_llm_prompt(CAND, "q", None, "", model=solo, style="fast",
                              answer=_resolved(YESNO),
                              scheme=llm_answers.readout_scheme(_resolved(YESNO), solo.fast),
                              references=[marked])
    caption = prompt["messages"][1]["content"][0]["text"]
    assert "<|think" not in caption and "'a meter '" in caption
    # The reasoned prompt strips nothing (its caption is the example's own).
    reasoned = build_llm_prompt(CAND, "q", None, "", model=solo, answer=_resolved(YESNO),
                                references=[marked])
    assert reasoned["messages"][1]["content"][0]["text"] == marked.caption()


# ===========================================================================
# The prompts
# ===========================================================================


def _rating_ex(verdict, score, reason, image, whole=False):
    return ReferenceExample(criterion="has a house", verdict=verdict, score=score, reason=reason,
                            image_b64=image, whole_page=whole)


# The guided REASONED rating prompt, captured on 7ddc4eb (phase 7a, before any 7b edit): the same
# bytes on every vision entry (sorted-keys hash of the whole body).
_RATING_CASES = {
    "pass+fail pdf": (("Q0FORA==", "has a house", "presence", "Total due $5"),
                      {"document_kind": "pdf"},
                      [("PASS", 10, "two storeys", "UEFTUw=="), ("FAIL", 2, "a barn", "RkFJTA==")]),
    "marginal whole decimal": (("Q0FORA==", "has a house", "auto", ""), {},
                               [("MARGINAL", 5.5, "", "TUFSRw==", True)]),
    "txt candidate": ((None, "mentions a warranty", "auto", "Warranty"), {"document_kind": "txt"},
                      [("PASS", 9, "", "UEFTUw==")]),
}
GUIDED_RATING_PINS = [
    ("muse-glimmer", "pass+fail pdf", "9872d15d4465bd8598f785495071505914264dcd51709fb938b40b1d009362c8"),
    ("muse-glimmer", "marginal whole decimal", "f19265b98d3a13a5f92467c309aa865346f607d03dc0e328a090d57d026388ab"),
    ("muse-glimmer", "txt candidate", "74465d7f3438eef77f407d17919d1d1521d772ba6f9e639d19f8c16482d6d5f9"),
    ("qwen3.8-solo", "pass+fail pdf", "e0aabff53b261cbfec57d399ab7b2a4fdf82baf5dcada6fcbdaf8bd9215478c4"),
    ("qwen3.8-solo", "marginal whole decimal", "941e55c566776e5dec927afc5b4102f53f6e8199409d1798fea2a61e97ac9711"),
    ("qwen3.8-solo", "txt candidate", "ba79f5451a9407e6eea5e3b3197bc6c7d38ad5bbb08010f056ee3779cde5b4eb"),
    ("qwen2.5-vl", "pass+fail pdf", "cbe30f646ea75603db3aba030ddbd32c732c15f19f850f7fbad837210d0ee9bf"),
    ("qwen2.5-vl", "marginal whole decimal", "8dd42402a97fa8b66933789e7f6d17d1c496212ef3ea5885f0b99514169bff6b"),
    ("qwen2.5-vl", "txt candidate", "89abea3f1da2f14ba2661a741ff8872b7240bec22aacf8ba0b4a7c33eb4d6a2d"),
]


@pytest.mark.parametrize("model_id, case, digest", GUIDED_RATING_PINS)
def test_a_guided_reasoned_rating_prompt_is_byte_identical_to_7a(checked_in, model_id, case, digest):
    args, kwargs, examples = _RATING_CASES[case]
    refs = [_rating_ex(*e) for e in examples]
    assert _hash(build_llm_prompt(*args, **kwargs, model=checked_in.get(model_id),
                                  references=refs)) == digest


def _typed_examples(kind: str) -> list[ReferenceExample]:
    """Two examples per answer type, as a three-image call would pair them."""
    table = {
        "rating": [_ex({"type": "rating", "score": 8}, "PASS", 8, "two storeys", image="UEFTUw=="),
                   _ex({"type": "rating", "score": 2}, "FAIL", 2, "", image="RkFJTA==")],
        "hits": [_ex({"type": "hits", "count": 3, "censored": False}, "PASS", 10, "three panels",
                     image="UEFTUw=="),
                 _ex({"type": "hits", "count": 0, "censored": False}, "FAIL", 1, "",
                     image="RkFJTA==", whole=True)],
        "yesno": [_ex({"type": "label", "kind": "yesno", "label": "yes"}, "PASS", 10, "a meter",
                      image="UEFTUw=="),
                  _ex({"type": "label", "kind": "yesno", "label": "no"}, "FAIL", 1, "",
                      image="RkFJTA==")],
        "choice": [_ex({"type": "label", "kind": "choice", "label": "utility bill"}, "PASS", 10,
                       "PG&E statement", image="UEFTUw=="),
                   _ex({"type": "label", "kind": "choice", "label": "permit"}, "FAIL", 1, "",
                       image="RkFJTA==")],
        "levels": [_ex({"type": "label", "kind": "levels", "label": "high"}, "PASS", 10,
                       "crisp print", image="UEFTUw=="),
                   _ex({"type": "label", "kind": "levels", "label": "low"}, "FAIL", 1, "",
                       image="RkFJTA==")],
        "unjudged": [_ex({"type": "label", "kind": "choice", "label": "permit"}, None, None, "",
                         image="UEFTUw=="),
                     _ex({"type": "label", "kind": "choice", "label": "other"}, None, None, "",
                         image="RkFJTA==")],
        "value": [_ex({"type": "value", "format": "text", "value": "0042-1777-3", "found": True},
                      "PASS", 10, "", image="UEFTUw=="),
                  _ex({"type": "value", "format": "text", "value": None, "found": False}, "FAIL",
                      1, "", image="RkFJTA==")],
    }
    return table[kind]


_PAGE = (CAND, "the thing", None, "Total due $5")


def _guided_call(solo, kind: str, style: str, *, reverse=False) -> tuple[dict, dict]:
    """``(guided prompt, the same prompt unguided)`` for one GUIDED_GOLDEN row."""
    answers = {"rating": None, "hits": HITS, "yesno": YESNO, "choice": CHOICE,
               "levels": JUDGED_LEVELS, "unjudged": UNJUDGED, "value": VALUE}
    answer = None if answers[kind] is None else _resolved(answers[kind])
    args = (CAND, "the thing", "presence" if answer is None else None, "Total due $5")
    kwargs = {"document_kind": "pdf", "model": solo, "style": style}
    if answer is not None:
        kwargs["answer"] = answer
        if style == "fast" and answer["type"] == "label":
            kwargs["scheme"] = llm_answers.readout_scheme(answer, solo.fast)
        if style == "fast" and answer["type"] == "hits":
            kwargs["scheme"] = llm_answers.hits_scheme(answer, solo.fast)
    if reverse:
        kwargs["reverse"] = True
    return (build_llm_prompt(*args, **kwargs, references=_typed_examples(kind)),
            build_llm_prompt(*args, **kwargs))


# (answer kind, style, reverse, sha256 of the sorted-keys body) on qwen3.8-solo — captured when
# 7b was built. Change the REFERENCE_CAPTIONS / REFERENCE_* wording only on purpose.
GUIDED_GOLDEN = [
    ("rating", "fast", False, "49c2aacb3a6fb5ab4e87aacb21c6e0531afc28ed5b933f98c407941db03b4a52"),
    ("hits", "reasoned", False, "9a7a47cf03b5d5b4072b2fd94e53dd4fd953b0b886d498a8b0632cf893727da9"),
    ("hits", "fast", False, "9201d6c30e0b2c1faaad1ab79adf6778d5b86f51c4e0879bc63fcdf8903e8927"),
    ("yesno", "reasoned", False, "4391440492f2d74100b98f92365003c0f4fcd053d549263ac29e8fc94ccba30a"),
    ("yesno", "fast", False, "e9d2178070e5213b50d2b483a9764b228bc230de005f4cc026b0f54f001a3a69"),
    ("yesno", "fast", True, "f03d5fd354a30f0dbea10d808857b6f643d6d830d076da166db4837477930b22"),
    ("choice", "reasoned", False, "42ba8856b3835f4a471b81c3f89aa581d6d91703afa9e65fabfe66cd75b4c7a7"),
    ("choice", "fast", False, "d0fcc835694af193a04649bdcdc7ad0eba17be50764bf2a531a9c36933a99547"),
    # A judged levels (pass.labels mid / high) — pinned in the fix-up of the 7b review.
    ("levels", "reasoned", False, "c346b31dc1ca3c922ac9e880678d0d2a5aabd1055e59c950c950f802ce095e4d"),
    ("levels", "fast", False, "a981a3da1523fe86c9d528fae2b1e3d56edfb61797c59f4a6315cfd03105bdb5"),
    ("unjudged", "fast", False, "8b5a3821d59b1fd22aa2aa393ee875a8aece77d0c83abea1820d31a6705eba67"),
    ("value", "reasoned", False, "0df983b0e46e7535604c56c8de5f59cae74b948735ff891008e7ffedab7a7278"),
    ("value", "fast", False, "b37801d4978165dec73056844b029930f6033f97f4f87f47e6a5135f8e4bec1f"),
]


@pytest.mark.parametrize("kind, style, reverse, digest", GUIDED_GOLDEN)
def test_every_guided_prompt_is_pinned(solo, kind, style, reverse, digest):
    guided, _ = _guided_call(solo, kind, style, reverse=reverse)
    assert _hash(guided) == digest


@pytest.mark.parametrize("kind, style, reverse", [row[:3] for row in GUIDED_GOLDEN])
def test_a_guided_prompt_is_the_examples_then_the_types_prompt_unchanged(solo, kind, style, reverse):
    """§ 5: the examples FIRST (caption, then image), REFERENCE_GUARD + the CANDIDATE heading,
    then that type's prompt unchanged (the candidate image and its text part are the unguided
    one's); REFERENCE_SYSTEM_SENTENCE after the system prompt; the body otherwise the same."""
    guided, plain = _guided_call(solo, kind, style, reverse=reverse)
    content, before = guided["messages"][1]["content"], plain["messages"][1]["content"]
    examples = _typed_examples(kind)
    assert [p["type"] for p in content[:4]] == ["text", "image_url", "text", "image_url"]
    for i, example in enumerate(examples):
        assert content[2 * i]["text"] == example.caption(
            fast=style == "fast", markers=solo.fast.strip_markers if style == "fast" else None)
        assert content[2 * i + 1]["image_url"]["url"].endswith(example.image_b64)
    assert content[4] == {
        "type": "text",
        "text": f"{prompt_wording.REFERENCE_GUARD}\n\n{prompt_wording.CANDIDATE_HEADING}:"}
    assert content[5:] == before
    assert guided["messages"][0]["content"] == (
        f"{plain['messages'][0]['content']} {prompt_wording.REFERENCE_SYSTEM_SENTENCE}")
    assert {k: v for k, v in guided.items() if k != "messages"} == {
        k: v for k, v in plain.items() if k != "messages"}


def test_a_fast_rating_caption_prints_its_score_minus_one_in_the_prompt(solo):
    guided, _ = _guided_call(solo, "rating", "fast")
    assert guided["messages"][1]["content"][0]["text"].startswith(
        "REFERENCE EXAMPLE — in this reference 'the thing' was PASS (7): two storeys;")
    assert "was FAIL (1)" in guided["messages"][1]["content"][2]["text"]


# The fast box prompts WITH examples (D), on qwen3.8-solo — captured when 7b was built.
_COMPOSITE = BoxExample(criterion="the amount due", verdict="PASS", image_b64="UEFTUw==")
_CROP = BoxExample(criterion="the amount due", verdict="PASS", image_b64="Q1JPUA==", crop=True)
FAST_BOX_GUIDED_GOLDEN = [
    ("bbox", {"gridlines": True, "grid_step": 100}, _COMPOSITE,
     "25241edc4b3adad4c45da5785a9b4a38f190a44835b265778e9e0229340cc880"),
    ("bbox", {"gridlines": True, "grid_step": 100, "zoomed": True}, _CROP,
     "f4f624064706cefae61ee8863b350c72fd1a5aba2f8cb87837e8fae088b58adb"),
    ("marks", {"marks": 12}, _CROP,
     "30d0fc00e4dd2477f303cbb31f395f4ccc95f0ff9960e8f1a8316da2720d3832"),
    ("verify", {}, _CROP, "aff4fe73bc1c52706ed580116b7b73318535429e37b6fcef785c01d5d851ddd0"),
    ("verify", {"question": "partial"}, _CROP,
     "612342072ead7016a7e26a4992e20a36a9ce792f53f15e1fd9857e07ba9f9736"),
]
_BOX_BUILDERS = {"bbox": build_bbox_prompt, "marks": build_marks_prompt, "verify": build_verify_prompt}


@pytest.mark.parametrize("builder, kwargs, example, digest", FAST_BOX_GUIDED_GOLDEN)
def test_the_guided_fast_box_prompts_are_pinned(solo, builder, kwargs, example, digest):
    prompt = _BOX_BUILDERS[builder](CAND, "the amount due", **kwargs, model=solo, style="fast",
                                    references=[example])
    assert _hash(prompt) == digest


def test_the_guided_fast_ask_is_the_guided_reasoned_ask_with_reasoning_off(solo):
    for kwargs, example in (({"gridlines": True, "grid_step": 100}, _COMPOSITE),
                            ({"gridlines": True, "zoomed": True}, _CROP)):
        reasoned = build_bbox_prompt(CAND, "the amount due", **kwargs, model=solo,
                                     references=[example])
        fast = build_bbox_prompt(CAND, "the amount due", **kwargs, model=solo, style="fast",
                                 references=[example])
        assert fast["messages"] == reasoned["messages"]
        assert fast["chat_template_kwargs"] == dict(solo.fast.chat_template_kwargs)


def test_the_guided_fast_marks_and_verify_layouts(solo):
    marks = build_marks_prompt(CAND, "the amount due", marks=4, model=solo, style="fast",
                               references=[_CROP])
    content = marks["messages"][1]["content"]
    assert content[0]["text"] == _CROP.caption()
    assert content[2]["text"] == (
        f"{config.FAST_MARKS_REFERENCE_GUARD}\n\n{config.BOX_CANDIDATE_HEADING}:")
    assert "0 is still the answer" in config.FAST_MARKS_REFERENCE_GUARD
    assert content[-1]["text"].startswith(
        "Find this feature in the zoomed CANDIDATE image: the amount due")
    assert marks["messages"][0]["content"] == (
        f"{config.MARKS_SYSTEM_ROLE} {config.BOX_SYSTEM_SENTENCE}")
    visible = build_verify_prompt(CAND, "the amount due", model=solo, style="fast",
                                  references=[_CROP])
    partial = build_verify_prompt(CAND, "the amount due", model=solo, style="fast",
                                  question="partial", references=[_CROP])
    for prompt in (visible, partial):
        assert prompt["messages"][0]["content"] == (
            f"{config.VERIFY_SYSTEM_ROLE} {prompt_wording.FAST_SYSTEM_LINE} "
            f"{config.VERIFY_SYSTEM_SENTENCE}")
        parts = prompt["messages"][1]["content"]
        assert [p["type"] for p in parts] == ["text", "image_url", "text", "image_url", "text"]
        assert parts[2]["text"] == f"{config.VERIFY_CANDIDATE_HEADING}:"
    # The two readouts share everything up to the question: the cached prefix.
    assert visible["messages"][1]["content"][:4] == partial["messages"][1]["content"][:4]
    text = visible["messages"][1]["content"][-1]["text"]
    assert text.startswith(config.VERIFY_GUIDED_QUESTION.format(name="the amount due")
                           + config.VERIFY_REFERENCE_NOTE.format(name="the amount due"))
    assert "Score 0-9:" in text and text.endswith(config.FAST_VERIFY_ANSWER)
    assert config.FAST_VERIFY_PARTIAL_QUESTION_GUIDED.format(name="the amount due") in (
        partial["messages"][1]["content"][-1]["text"])


# ===========================================================================
# Pairing and re-judging
# ===========================================================================


def _plan_example(answer, verdict, i):
    return {"expected": {"answer": answer, "verdict": verdict}, "polarity":
            {"PASS": "pass", "FAIL": "fail", "MARGINAL": "marginal", None: "unjudged"}[verdict],
            "id": i}


def test_labels_pair_by_two_different_labels():
    def label(text):
        return {"type": "label", "kind": "choice", "label": text}

    a, b, c = label("A"), label("b "), label("C")
    examples = [_plan_example(a, None, 0), _plan_example(label(" a"), None, 1),
                _plan_example(b, None, 2)]
    # One label's examples (compared by label_key) go in separate calls.
    assert plan_calls(examples, 3, by_label=True) == [[0, 2], [1]]
    three = [_plan_example(x, None, i) for i, x in enumerate((a, b, c))]
    assert plan_calls(three, 3, by_label=True) == [[0, 1], [2]]
    same = [_plan_example(a, "PASS", i) for i in range(3)]
    assert plan_calls(same, 3, by_label=True) == [[0], [1], [2]]
    # A yes / no pairs yes with no, in list order, whatever pass.labels says.
    yes, no = {"type": "label", "kind": "yesno", "label": "yes"}, {
        "type": "label", "kind": "yesno", "label": "no"}
    assert plan_calls([_plan_example(no, "PASS", 0), _plan_example(yes, "FAIL", 1)], 3,
                      by_label=True) == [[0, 1]]
    # Two images: one example per call; the cap holds.
    assert plan_calls(three, 2, by_label=True) == [[0], [1], [2]]
    assert plan_calls(three, 2, max_calls=2, by_label=True) == [[0], [1]]


def test_rejudged_reads_each_answer_under_the_requests_pass_block():
    def ex(answer, verdict="PASS"):
        return {"expected": {"answer": answer, "verdict": verdict, "score": answer.get("score")},
                "polarity": "pass"}

    # A rating: its stored score under the request's bands.
    strict = _resolved({"type": "rating", "pass": {"min": 9, "marginal_min": 6}})
    assert rejudged(ex({"type": "rating", "score": 8}), strict)["expected"]["verdict"] == "MARGINAL"
    # A count against the request's pass.min (a lower bound read as its count).
    more = _resolved({"type": "hits", "pass": {"min": 5}})
    got = rejudged(ex({"type": "hits", "count": 3, "censored": False}), more)
    assert (got["expected"]["verdict"], got["polarity"]) == ("FAIL", "fail")
    # A label against the request's pass.labels; without them, no verdict.
    no_passes = _resolved({**YESNO, "pass": {"labels": ["no"]}})
    got = rejudged(ex({"type": "label", "kind": "yesno", "label": "yes"}), no_passes)
    assert (got["expected"]["verdict"], got["polarity"]) == ("FAIL", "fail")
    got = rejudged(ex({"type": "label", "kind": "choice", "label": "permit"}), _resolved(UNJUDGED))
    assert (got["expected"]["verdict"], got["polarity"]) == (None, "unjudged")
    # A value: found or not.
    got = rejudged(ex({"type": "value", "format": "text", "value": None, "found": False}, "PASS"),
                   _resolved(VALUE))
    assert (got["expected"]["verdict"], got["polarity"]) == ("FAIL", "fail")


def test_a_typed_examples_score_follows_its_rejudged_verdict():
    """A hits, label or value answer's score only mirrors its verdict (10 / 1, null without
    one), so it is derived again with it — never a stored 10 beside a re-judged FAIL; a rating
    keeps its stored score. Re-judging twice changes nothing (the submit re-judges, so does the
    worker)."""
    def ex(answer, verdict, score):
        return {"expected": {"answer": answer, "verdict": verdict, "score": score},
                "polarity": "pass"}

    cases = [
        (ex({"type": "hits", "count": 3, "censored": False}, "PASS", 10),
         _resolved({"type": "hits", "pass": {"min": 5}}), ("FAIL", 1)),
        (ex({"type": "label", "kind": "yesno", "label": "yes"}, "PASS", 10),
         _resolved({**YESNO, "pass": {"labels": ["no"]}}), ("FAIL", 1)),
        (ex({"type": "label", "kind": "yesno", "label": "no"}, "FAIL", 1),
         _resolved({**YESNO, "pass": {"labels": ["no"]}}), ("PASS", 10)),
        (ex({"type": "label", "kind": "choice", "label": "permit"}, "PASS", 10),
         _resolved(UNJUDGED), (None, None)),
        (ex({"type": "label", "kind": "choice", "label": "permit"}, None, None),
         _resolved({**UNJUDGED, "pass": {"labels": ["permit"]}}), ("PASS", 10)),
        (ex({"type": "value", "format": "text", "value": "x", "found": True}, "PASS", 10),
         _resolved(VALUE), ("PASS", 10)),
        (ex({"type": "rating", "score": 8}, "PASS", 8),
         _resolved({"type": "rating", "pass": {"min": 9, "marginal_min": 6}}), ("MARGINAL", 8)),
    ]
    for example, answer, (verdict, score) in cases:
        got = rejudged(example, answer)
        assert (got["expected"]["verdict"], got["expected"]["score"]) == (verdict, score), example
        assert rejudged(got, answer) == got


def test_a_censored_count_below_the_requests_pass_min_has_no_verdict():
    """F20: a censored count ("5 or more", a lower bound) below the REQUEST criterion's pass.min
    has no verdict under that line — the true count may be on either side: re-judged verdict
    null, score null, polarity ``unjudged`` (paired on neither side: a call of its own), its
    caption "counted 5 or more" with no verdict. At or above pass.min it stays PASS; an exact
    count below it is FAIL as before."""
    five_plus = {"expected": {"answer": {"type": "hits", "count": 5, "censored": True},
                              "verdict": "PASS", "score": 10}, "polarity": "pass"}
    for pass_min, want in ((6, (None, None, "unjudged")), (5, ("PASS", 10, "pass")),
                           (3, ("PASS", 10, "pass"))):
        got = rejudged(five_plus, _resolved({"type": "hits", "pass": {"min": pass_min}}))
        assert (got["expected"]["verdict"], got["expected"]["score"], got["polarity"]) == want
    exact = {"expected": {"answer": {"type": "hits", "count": 5, "censored": False},
                          "verdict": "PASS", "score": 10}, "polarity": "pass"}
    got = rejudged(exact, _resolved({"type": "hits", "pass": {"min": 6}}))
    assert (got["expected"]["verdict"], got["polarity"]) == ("FAIL", "fail")
    # Paired on neither side: each unjudged example rides alone, after the pairs.
    hits = {"type": "hits", "count": 1, "censored": False}
    examples = [_plan_example(hits, "PASS", 0), _plan_example(hits, None, 1),
                _plan_example(hits, "FAIL", 2), _plan_example(hits, None, 3)]
    assert plan_calls(examples, 3, max_calls=4) == [[0, 2], [1], [3]]
    assert plan_calls(examples, 2, max_calls=4) == [[0], [1], [2], [3]]
    # The caption: the count, no verdict word.
    caption = _ex({"type": "hits", "count": 5, "censored": True}, verdict=None).caption()
    assert caption == ("REFERENCE EXAMPLE — in this reference 'the thing' counted 5 or more; the "
                       "coloured box outlines it.")


# ===========================================================================
# Submit time (references.resolve): the catalogue, the explicit plan, its 400s
# ===========================================================================


class _Store:
    """The reference store, stubbed: ``get`` by id, ``list`` for the auto pool."""

    def __init__(self, *refs: Reference):
        self.refs = {r.id: r for r in refs}

    async def get(self, ref_id):
        return self.refs.get(ref_id)

    async def list(self, **_):
        return list(self.refs.values()), len(self.refs)


def _ready(rid: str, **entries) -> Reference:
    return Reference(id=rid, status="ready", source_kind="document", created_at="",
                     updated_at="", title="t", record={"page": {}, "criteria": entries})


def _request(criteria, references) -> AssessRequest:
    return AssessRequest.model_validate({"documents": [{"type": "text", "data": "x"}],
                                         "references": references, "criteria": criteria})


def test_the_auto_catalogue_line_and_the_explicit_plan_are_rejudged_at_submit(checked_in):
    """A stored count 3, recorded PASS under its own pass.min 1: guiding a request criterion with
    pass.min 5, its ``auto`` catalogue line says FAIL (``references.resolve._expected_for``) and
    its catalogue entry's score follows that re-judged verdict, and an explicit plan carries it
    as FAIL — polarity, verdict and score — what the worker's guide shows; under the stored
    criterion's own pass block both say PASS, as stored."""
    count = _stored({"type": "hits"}, {"type": "hits", "count": 3, "censored": False},
                    verdict="PASS", score=10)
    store = _Store(_ready("r00000000000a", **{"solar panels": count}))
    for pass_min, verdict, polarity, score in ((5, "FAIL", "fail", 1), (1, "PASS", "pass", 10)):
        criteria = [{"name": "solar panels", "options": {
            "answer": {"type": "hits", "pass": {"min": pass_min}}, "reference": {}}}]
        plan = asyncio.run(resolve_references(_request(criteria, {"auto": True}), store)).plan
        assert f"'solar panels' counted 3 ({verdict})" in catalogue_text(plan["catalogue"])
        # The catalogue ENTRY (references.json's `catalogue`) pairs the re-judged verdict with
        # the score that follows it — never a stored 10 beside a re-judged FAIL.
        (listed,) = plan["catalogue"][0]["criteria"]
        assert (listed["verdict"], listed["score"]) == (verdict, score)
        request = _request(criteria, ["r00000000000a"])
        plan = asyncio.run(resolve_references(request, store)).plan
        (example,) = plan["criteria"]["solar panels"]["examples"]
        assert (example["polarity"], example["expected"]["verdict"],
                example["expected"]["score"]) == (polarity, verdict, score)
        (shown,) = JobReferences(plan=plan).guide(request.criteria[0]).examples
        assert (shown["polarity"], shown["expected"]) == (example["polarity"],
                                                          example["expected"])


def test_the_auto_catalogue_entry_of_a_label_or_a_censored_count_follows_its_rejudged_verdict(
        checked_in):
    """The catalogue entry takes the verdict AND the score from the example re-judged under the
    request criterion it matches and fits (``rejudged_expected``): a stored "yes" (PASS, 10)
    under pass ["no"] is FAIL, 1; a stored choice label (PASS, 10) guiding a choice without
    pass.labels has neither; a censored "5 or more" (PASS, 10) under pass.min 6 has neither, and
    its line says the count with no verdict (F20)."""
    yes = _stored(YESNO, {"type": "label", "kind": "yesno", "label": "yes"})
    permit = _stored(CHOICE, {"type": "label", "kind": "choice", "label": "permit"})
    five = _stored({"type": "hits"}, {"type": "hits", "count": 5, "censored": True})
    store = _Store(_ready("r00000000000a", **{"has a meter": yes, "doc type": permit,
                                              "solar panels": five}))
    criteria = [
        {"name": "has a meter", "options": {"answer": {**YESNO, "pass": {"labels": ["no"]}},
                                            "reference": {}}},
        {"name": "doc type", "score": False, "options": {"answer": UNJUDGED, "reference": {}}},
        {"name": "solar panels", "options": {"answer": {"type": "hits", "pass": {"min": 6}},
                                             "reference": {}}},
    ]
    plan = asyncio.run(resolve_references(_request(criteria, {"auto": True}), store)).plan
    listed = {c["name"]: (c["verdict"], c["score"]) for c in plan["catalogue"][0]["criteria"]}
    assert listed == {"has a meter": ("FAIL", 1), "doc type": (None, None),
                      "solar panels": (None, None)}
    text = catalogue_text(plan["catalogue"])
    assert "'has a meter' was 'yes' (FAIL)" in text and "'doc type' was 'permit';" in text
    assert text.endswith("'solar panels' counted 5 or more")
    # Without a matching request criterion the stored answer is shown as stored.
    assert asyncio.run(resolve_references(_request(criteria[:1], {"auto": True}), store)).plan[
        "catalogue"][0]["criteria"][1] == {"name": "doc type", "answer": permit["expected"]["answer"],
                                           "verdict": "PASS", "score": 10}


def test_an_explicit_criterion_of_another_label_set_or_value_format_is_a_400(checked_in):
    """options.reference.criterion naming a usable example that does not fit is the 400 for every
    reason fit gives — another label set, another value format — not only another type."""
    choice = _stored(CHOICE, {"type": "label", "kind": "choice", "label": "permit"})
    text = _stored(VALUE, {"type": "value", "format": "text", "value": "x", "found": True})
    store = _Store(_ready("r00000000000a", **{"doc type": choice, "account": text}))
    lease = {"type": "label", "kind": "choice", "labels": ["utility bill", "lease", "other"],
             "pass": {"labels": ["lease"]}}
    for answer, name, why in (
        (lease, "doc type", config.REFERENCE_UNFIT_LABELS.format(theirs="'permit'",
                                                                 ours="'lease'")),
        (NUMBER, "account", config.REFERENCE_UNFIT_TYPE.format(theirs="a text value",
                                                               ours="a number value")),
    ):
        request = _request([{"name": "q", "options": {"answer": answer,
                                                      "reference": {"criterion": name}}}],
                           ["r00000000000a"])
        with pytest.raises(ReferenceResolutionError) as info:
            asyncio.run(resolve_references(request, store))
        assert info.value.status == 400
        assert info.value.detail == config.REFERENCE_CRITERION_UNFIT.format(
            name="q", value=name, reference_id="r00000000000a", criterion=name, why=why)


# ===========================================================================
# Combine = the level formula
# ===========================================================================


def _stated(answer: dict, raw: dict, judged: bool) -> dict:
    """A reasoned call's combined-ready result, as ``llm_eval._guided_answer``'s ``one`` makes it
    from the model's JSON ``raw`` (its validator, then ``_stated``)."""
    parsed = llm_eval._answer_validator("q", answer, judged)(raw)
    detail, unit = llm_eval._stated(parsed, answer, judged)
    return {**scoring_headline.headline_of(parsed), "detail": detail, "unit": unit}


def _level(c: CriterionInput, rule: str, members: list[dict]) -> Outcome:
    opts = c.resolved_options()
    outcomes = [Outcome(method="llm", score=m["score"], verdict=m["verdict"],
                        confidence=m["confidence"], reason=m["reason"],
                        detail={"answer": m["detail"],
                                "unit": units_detail.report_for(m["unit"], "llm", opts)},
                        unit=m["unit"]) for m in members]
    return aggregate_level(c, rule, [Member(f"item {i}", i, o) for i, o in enumerate(outcomes)],
                           "item")


@pytest.mark.parametrize("rule", ["any", "all"])
def test_hits_and_labels_combine_exactly_as_an_aggregate_level(rule):
    """any / all keep a call whole, exactly as an aggregate level picks a member (a ``mean`` is no
    level: it pools — rule C, ``test_guided_pool.py``)."""
    hits = _c(answer=HITS)
    answer = hits.resolved_answer()
    members = [_stated(answer, {"count": n, "confidence": conf, "reason": f"{n} seen"}, True)
               for n, conf in ((3, 80), (0, 60), (5, 90))]
    combined, _ = llm_eval._combine_typed(list(enumerate(members)), rule, answer, True)
    level = _level(hits, rule, members)
    assert combined["unit"] == level.unit
    assert combined["detail"] == level.detail["answer"]
    assert (combined["score"], combined["verdict"], combined["confidence"]) == (
        level.score, level.verdict, level.confidence)

    choice = _c(answer=CHOICE)
    answer = choice.resolved_answer()
    labels = [item["label"] for item in llm_answers.labels_of(answer)]
    members = [_stated(answer, {"answer": labels[i], "confidence": conf, "reason": labels[i]},
                       True)
               for i, conf in ((1, 70), (0, 90), (0, 60))]
    combined, _ = llm_eval._combine_typed(list(enumerate(members)), rule, answer, True)
    level = _level(choice, rule, members)
    assert combined["unit"] == level.unit
    assert combined["detail"] == level.detail["answer"]
    assert (combined["score"], combined["verdict"], combined["confidence"]) == (
        level.score, level.verdict, level.confidence)


@pytest.mark.parametrize("rule", ["any", "all"])
def test_a_value_combines_by_its_first_found_or_not_found_call(rule):
    value = _c(answer=VALUE)
    answer = value.resolved_answer()
    members = [_stated(answer, {"value": v, "confidence": 80, "reason": "r"}, True)
               for v in (None, "0042", "0043")]
    combined, call = llm_eval._combine_typed(list(enumerate(members)), rule, answer, True)
    level = _level(value, rule, members)
    assert combined["unit"] == level.unit and combined["detail"] == level.detail["answer"]
    assert call == (1 if rule == "any" else 0)
    assert combined["detail"]["value"] == ("0042" if rule == "any" else None)


def test_a_verdictless_choice_mean_pools_its_reasoned_calls_by_support():
    """Rule C for a verdict-less choice's reasoned calls: each call's confidence is support for its
    own label, averaged over the calls — 'permit' 140 / 3 against 'other' 70 / 3 — so the answer is
    'permit' at round(46.67) = 47, its unit one-hot and untagged (one answer's), its reason the
    first 'permit' call's; the aggregate level's mixture (a confidence of 67) is NOT what a guided
    mean reports."""
    unjudged = _c(score=False, answer=UNJUDGED)
    answer = unjudged.resolved_answer()
    labels = [item["label"] for item in llm_answers.labels_of(answer)]
    members = [_stated(answer, {"answer": labels[i], "confidence": 70, "reason": f"{labels[i]} {k}"},
                       False)
               for k, i in enumerate((1, 2, 1))]
    combined, call = llm_eval._combine_typed(list(enumerate(members)), "mean", answer, False)
    assert call is None
    assert (combined["score"], combined["verdict"], combined["confidence"]) == (None, None, 47)
    assert combined["detail"]["label"] == "permit" and combined["detail"]["confidence"] == 47
    assert combined["reason"] == "permit 0" and combined["signal"] == 47
    assert combined["unit"].rule is None and combined["unit"].point == 1
    assert units_detail.report_for(combined["unit"], "llm", {"answer": answer})["distribution"] == {
        "utility bill": 0.0, "permit": 1.0, "other": 0.0}
    assert _level(unjudged, "mean", members).confidence == 67       # the level's mixture: not this


@pytest.mark.parametrize("rule", ["any", "all"])
def test_a_verdictless_levels_keeps_its_order_exactly_as_an_aggregate_level(rule):
    """Levels are ordered: without pass.labels a levels answer still takes any (the highest
    level) / all (the lowest) — the aggregate level's own formula over the same units (its mean
    pools, rule C)."""
    levels = _c(score=False, answer=LEVELS)
    answer = levels.resolved_answer()
    labels = [item["label"] for item in llm_answers.labels_of(answer)]
    members = [_stated(answer, {"answer": labels[i], "confidence": conf, "reason": labels[i]},
                       False)
               for i, conf in ((1, 70), (2, 90), (0, 60))]
    combined, call = llm_eval._combine_typed(list(enumerate(members)), rule, answer, False)
    level = _level(levels, rule, members)
    assert combined["unit"] == level.unit
    assert combined["detail"] == level.detail["answer"]
    assert (combined["score"], combined["verdict"], combined["confidence"]) == (
        level.score, level.verdict, level.confidence)
    assert (combined["score"], combined["verdict"]) == (None, None)
    assert combined["detail"]["label"] == {"any": "high", "all": "low"}[rule]
    assert call == {"any": 1, "all": 2}[rule]


# ===========================================================================
# End to end (analyze_document with a hand plan, the model scripted)
# ===========================================================================


def _png(value: int = 170, width: int = 400, height: int = 300) -> bytes:
    import cv2

    return cv2.imencode(".png", np.full((height, width, 3), value, dtype=np.uint8))[1].tobytes()


def _composite(rid: str, name: str, value: int) -> str:
    """Writes the example's composite; its base64 (what a prompt carries)."""
    raw = _png(value)
    reference_files.write(rid, composite_name(name), raw)
    return base64.b64encode(raw).decode("ascii")


def _example(rid: str, name: str, answer: dict, verdict, *, score=None, reason=None,
             value: int = 90, regions=None, hint=None) -> tuple[dict, str]:
    """A plan example as ``references.resolve._example`` writes it, and its composite's b64."""
    b64 = _composite(rid, name, value)
    return ({
        "reference_id": rid, "title": None, "criterion": name,
        "expected": {"answer": answer, "verdict": verdict, "score": score, "reason": reason,
                     "reason_source": "model" if reason else None, "source": "pipeline"},
        "polarity": {"PASS": "pass", "FAIL": "fail", "MARGINAL": "marginal",
                     None: "unjudged"}[verdict],
        "region_source": "pipeline" if regions else "whole_page", "regions": regions or [],
        "composite": composite_name(name), "geometry": None, "hint": hint,
    }, b64)


def _plan(c: CriterionInput, examples: list[dict], skipped=()) -> dict:
    return {
        "mode": "explicit", "requested": [], "pool": None, "pool_truncated": False,
        "resolved": sorted({e["reference_id"] for e in examples}), "inherited": False,
        "criteria": {c.name: {"matched": c.name, "matched_by": "name", "examples": examples,
                              "skipped": list(skipped), "options": c.reference_options()}},
    }


class _Rows:
    def __init__(self):
        self.rows: list[dict] = []

    async def record(self, row):
        self.rows.append(row)


def _user_images(prompt: dict) -> list[str]:
    return [p["image_url"]["url"].rsplit(",", 1)[-1] for p in prompt["messages"][1]["content"]
            if p.get("type") == "image_url"]


def _symbols(prompt: dict) -> dict[str, str]:
    """A fast label readout's listed symbols: ``{label: symbol}``."""
    text = prompt["messages"][1]["content"][-1]["text"]
    return {label: symbol for symbol, label in re.findall(r"^  (\S+) = (.*?)(?: — .*)?$", text, re.M)}


class _Model:
    """A scripted ``_send``: ``answer(prompt, spec_id) -> body`` per request, recording
    ``(model id, prompt)``."""

    def __init__(self, answer):
        self.answer = answer
        self.calls: list[tuple[str, dict]] = []

    async def __call__(self, prompt):
        spec = transport._target.get()
        self.calls.append((spec.id, prompt))
        await asyncio.sleep(0.001)
        got = self.answer(prompt, spec.id)
        if isinstance(got, BaseException):
            raise got
        return got


def _json(body: dict) -> dict:
    return {"choices": [{"message": {"content": json.dumps(body)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 10}}


@pytest.fixture
def e2e(checked_in, monkeypatch):
    rows = _Rows()
    monkeypatch.setattr(ledger, "usage_store", rows)
    return rows


def _run(criteria, plan, raw=None) -> dict:
    doc = loading.load_document_bytes(raw or _png(), "p.png", None, keep_source=True)
    return asyncio.run(analysis_pipeline.analyze_document(doc, criteria, references_plan=plan))


def _entry(result, name="q") -> dict:
    return result["assessment"]["per_criterion_scores"][name]


def test_a_guided_fast_rating_reads_out_once_per_pair_and_is_marked(e2e, monkeypatch):
    c = _c("has a house", model=SOLO, mode="fast", hint="presence", reference={})
    good, good_b64 = _example("r00000000000a", "has a house", {"type": "rating", "score": 8},
                              "PASS", score=8, reason="two storeys", value=80)
    bad, bad_b64 = _example("r00000000000b", "has a house", {"type": "rating", "score": 2},
                            "FAIL", score=2, value=60)
    model = _Model(lambda prompt, _: readout_response({"9": 0.9, "8": 0.05, "1": 0.05}))
    monkeypatch.setattr(transport, "_send", model)
    result = _run([c], _plan(c, [bad, good]))
    entry = _entry(result, "has a house")
    assert entry["status"] == "ok" and entry["verdict"] == "PASS"
    (prompt,) = [p for _, p in model.calls]
    # One contrastive readout: the PASS-side example first, then the FAIL, then the candidate.
    assert _user_images(prompt)[:2] == [good_b64, bad_b64] and len(_user_images(prompt)) == 3
    assert prompt["messages"][1]["content"][0]["text"].startswith(
        "REFERENCE EXAMPLE — in this reference 'has a house' was PASS (7): two storeys;")
    assert [(r["kind"], r["label"]) for r in e2e.rows] == [("fast", "fast/has a house/ref0")]
    reference = entry["detail"]["reference"]
    assert tuple(reference) == ("applied", "mode", "combine", "examples", "calls", "note",
                                "calibration")
    assert reference["applied"] is True and reference["combine"] == "any"
    # A: qwen3.8-solo's fast.calibration.rating (fitted on unguided readouts) rated it.
    assert entry["detail"]["confidence"]["headline"] == "calibrated"
    assert reference["calibration"] == confidence_wording.REFERENCE_CALIBRATION_UNGUIDED
    (row,) = reference["calls"]
    assert set(row) == {"call", "images", "score", "verdict", "confidence", "verdict_probability",
                        "reason", "chosen", "error"}
    assert (row["images"], row["chosen"], row["error"]) == (3, True, None)
    assert [e["expected"]["answer"] for e in reference["examples"]] == [
        {"type": "rating", "score": 2}, {"type": "rating", "score": 8}]
    assert result["references"]["calls"] == 1


@pytest.fixture
def recorded(monkeypatch):
    """Every call record a unit hands ``references.json`` (``JobReferences.record_calls`` — what
    ``llm_eval._record`` writes), in order."""
    calls: list[dict] = []
    original = JobReferences.record_calls

    def record(self, name, item, rows):
        calls.extend(rows)
        original(self, name, item, rows)

    monkeypatch.setattr(JobReferences, "record_calls", record)
    return calls


def test_guided_reasoned_hits_combine_by_mean_with_typed_rows(e2e, recorded, monkeypatch):
    c = _c("solar panels", model=SOLO, answer=HITS, reference={"combine": "mean"})
    ex = [_example("r00000000000a", "solar panels", {"type": "hits", "count": 3, "censored": False},
                   "PASS", score=10, value=80),
          _example("r00000000000b", "solar panels", {"type": "hits", "count": 0, "censored": False},
                   "FAIL", score=1, value=60),
          _example("r00000000000c", "solar panels", {"type": "hits", "count": 5, "censored": False},
                   "PASS", score=10, value=40)]
    counts = {ex[0][1]: (4, 80), ex[2][1]: (1, 60)}

    def answer(prompt, _):
        count, confidence = counts[_user_images(prompt)[0]]
        return _json({"count": count, "confidence": confidence, "reason": f"{count} panels"})

    model = _Model(answer)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "solar panels")
    assert entry["status"] == "ok", entry["error"]
    # [PASS, FAIL] then [PASS]: two calls. Rule C: a 4 at 80 supports PASS (40), a 1 at 60 FAIL
    # (30) — PASS wins with its call's count, 4, at round(40), its reason that call's.
    assert sorted(len(_user_images(p)) for _, p in model.calls) == [2, 3]
    assert entry["detail"]["answer"]["count"] == 4 and entry["verdict"] == "PASS"
    assert entry["confidence"] == 40 and entry["detail"]["answer"]["confidence"] == 40
    assert entry["reason"] == "4 panels"
    # One answer's unit: no rule, the pooled count as a point, its bands.
    assert "rule" not in entry["detail"]["unit"]
    assert entry["detail"]["unit"]["distribution"] == [{"lo": 4, "hi": 4, "p": 1.0}]
    reference = entry["detail"]["reference"]
    assert reference["combine"] == "mean" and reference["calibration"] is None
    for row in reference["calls"]:
        assert set(row) == {"call", "images", "score", "verdict", "confidence", "reason",
                            "answer", "unit", "chosen", "error"}
        assert row["answer"]["type"] == "hits" and row["unit"]["type"] == "hits"
        assert row["chosen"] is True
    assert sorted(row["answer"]["count"] for row in reference["calls"]) == [1, 4]
    assert sorted(r["label"] for r in e2e.rows) == ["answer/solar panels/ref0",
                                                    "answer/solar panels/ref1"]
    # references.json: one `scoring` record per call, its examples and the call's typed answer.
    assert [r["kind"] for r in recorded] == ["scoring", "scoring"]
    by_call = {r["call"]: r for r in recorded}
    assert [e["reference_id"] for e in by_call[0]["examples"]] == ["r00000000000a", "r00000000000b"]
    assert [e["polarity"] for e in by_call[0]["examples"]] == ["pass", "fail"]
    assert [e["reference_id"] for e in by_call[1]["examples"]] == ["r00000000000c"]
    assert sorted(r["answer"]["count"] for r in recorded) == [1, 4]
    assert all(r["error"] is None and r["score"] == row["score"]
               for r, row in zip(sorted(recorded, key=lambda r: r["call"]), reference["calls"]))


def test_a_guided_debiased_yesno_shows_both_orders_the_same_examples(e2e, monkeypatch):
    c = _c(model=SOLO, mode="fast", answer={**YESNO, "debias": True}, reference={})
    yes, yes_b64 = _example("r00000000000a", "q", {"type": "label", "kind": "yesno", "label": "yes"},
                            "PASS", value=80)
    no, no_b64 = _example("r00000000000b", "q", {"type": "label", "kind": "yesno", "label": "no"},
                          "FAIL", value=60)

    def answer(prompt, _):
        symbols = _symbols(prompt)
        return readout_response({symbols["yes"]: 0.8, symbols["no"]: 0.2})

    model = _Model(answer)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [yes, no])))
    assert entry["status"] == "ok" and entry["detail"]["answer"]["label"] == "yes"
    given, reversed_ = [p for _, p in model.calls]
    assert _user_images(given)[:2] == _user_images(reversed_)[:2] == [yes_b64, no_b64]
    assert given["messages"][1]["content"][:5] == reversed_["messages"][1]["content"][:5]
    assert [r["label"] for r in e2e.rows] == ["fast/q/ref0", "fast_reversed/q/ref0"]
    # A debiased answer is never calibrated: no calibration mark.
    assert entry["detail"]["answer"]["calibrated"] is False
    assert entry["detail"]["reference"]["calibration"] is None


def test_a_guided_verdictless_choice_mixes_its_calls(e2e, monkeypatch):
    c = _c(model=SOLO, mode="fast", score=False, answer=UNJUDGED, reference={})
    ex = [_example("r00000000000a", "q", {"type": "label", "kind": "choice", "label": "permit"},
                   None, value=80),
          _example("r00000000000b", "q", {"type": "label", "kind": "choice", "label": "permit"},
                   None, value=60),
          _example("r00000000000c", "q", {"type": "label", "kind": "choice", "label": "other"},
                   None, value=40)]
    tops = {ex[0][1]: {"permit": 0.6, "other": 0.4}, ex[1][1]: {"permit": 0.2, "other": 0.8}}

    def answer(prompt, _):
        symbols = _symbols(prompt)
        return readout_response({symbols[k]: p for k, p in tops[_user_images(prompt)[0]].items()})

    model = _Model(answer)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])))
    assert entry["status"] == "ok", entry["error"]
    # The two "permit" examples in separate calls: [permit, other], [permit].
    assert sorted(len(_user_images(p)) for _, p in model.calls) == [2, 3]
    assert entry["detail"]["reference"]["combine"] == "mean"
    assert (entry["score"], entry["verdict"]) == (None, None)
    assert "rule" not in entry["detail"]["unit"]                # the pool is one answer's unit
    # The pool of the two calls' (calibrated) distributions: "other" wins.
    rows = entry["detail"]["reference"]["calls"]
    mixed = sum(row["unit"]["distribution"]["other"] for row in rows) / len(rows)
    assert entry["detail"]["unit"]["distribution"]["other"] == pytest.approx(mixed, abs=1e-3)
    assert entry["detail"]["answer"]["label"] == "other" and mixed > 0.5
    # A: qwen3.8-solo's fast.calibration.label.choice (fitted on unguided readouts) rated both
    # readouts before they mixed — calibrated, and marked so.
    assert entry["detail"]["answer"]["calibrated"] is True
    assert (
        entry["detail"]["reference"]["calibration"]
        == confidence_wording.REFERENCE_CALIBRATION_UNGUIDED)


def test_a_guided_fast_value_under_all_keeps_the_first_not_found(e2e, monkeypatch):
    c = _c(model=SOLO, mode="fast", answer=VALUE, reference={"combine": "all"})
    ex = [_example("r00000000000a", "q", {"type": "value", "format": "text", "value": "0042",
                                          "found": True}, "PASS", value=80),
          _example("r00000000000b", "q", {"type": "value", "format": "text", "value": None,
                                          "found": False}, "FAIL", value=60),
          _example("r00000000000c", "q", {"type": "value", "format": "text", "value": "0099",
                                          "found": True}, "PASS", value=40)]
    written = {ex[0][1]: _written_reply([("12345", 0.9)]), ex[2][1]: _written_reply([], end_p=0.7)}
    model = _Model(lambda prompt, _: written[_user_images(prompt)[0]])
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])))
    assert entry["status"] == "ok", entry["error"]
    assert sorted(len(_user_images(p)) for _, p in model.calls) == [2, 3]   # found + not found
    assert entry["verdict"] == "FAIL" and entry["detail"]["answer"]["found"] is False
    assert entry["detail"]["unit"]["rule"] == "worst"
    rows = entry["detail"]["reference"]["calls"]
    assert [row["chosen"] for row in rows] == [row["answer"]["found"] is False for row in rows]


def test_a_guided_reasoned_yesno_pairs_a_yes_with_a_no_and_keeps_the_worst(e2e, monkeypatch):
    """A reasoned label: two DIFFERENT labels per three-image call (yes + no, then the second
    yes alone), each call's stated answer a unit, combined by `all` — the first failing call."""
    c = _c(model=SOLO, answer=YESNO, reference={"combine": "all"})
    ex = [_example("r00000000000a", "q", {"type": "label", "kind": "yesno", "label": "yes"},
                   "PASS", value=80),
          _example("r00000000000b", "q", {"type": "label", "kind": "yesno", "label": "yes"},
                   "PASS", value=60),
          _example("r00000000000c", "q", {"type": "label", "kind": "yesno", "label": "no"},
                   "FAIL", value=40)]
    said = {ex[0][1]: ("yes", 90), ex[1][1]: ("no", 70)}

    def answer(prompt, _):
        label, confidence = said[_user_images(prompt)[0]]
        return _json({"answer": label, "confidence": confidence, "reason": f"said {label}"})

    model = _Model(answer)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])))
    assert entry["status"] == "ok", entry["error"]
    calls = {tuple(_user_images(p)[:-1]) for _, p in model.calls}
    assert calls == {(ex[0][1], ex[2][1]), (ex[1][1],)}           # yes + no, then yes alone
    assert entry["verdict"] == "FAIL" and entry["detail"]["answer"]["label"] == "no"
    assert entry["confidence"] == 70 and entry["reason"] == "said no"
    rows = entry["detail"]["reference"]["calls"]
    assert [row["chosen"] for row in rows] == [row["answer"]["label"] == "no" for row in rows]
    assert entry["detail"]["reference"]["calibration"] is None        # a stated answer
    assert {r["label"] for r in e2e.rows} == {"answer/q/ref0", "answer/q/ref1"}


def test_a_guided_adaptive_value_escalates_to_guided_reasoned_calls(e2e, monkeypatch):
    """C for a typed answer: the value's guided written readouts (one per group) combine, their
    confidence is the signal, and the escalation's `escalate_answer/<name>/ref<k>` calls on the
    escalation model carry the same examples (`escalation_calls`, typed rows)."""
    c = _c(model=SOLO, mode="adaptive", answer=VALUE, reference={})
    found, found_b64 = _example("r00000000000a", "q", {"type": "value", "format": "text",
                                                       "value": "0042", "found": True},
                                "PASS", value=80)
    missing, missing_b64 = _example("r00000000000b", "q", {"type": "value", "format": "text",
                                                           "value": None, "found": False},
                                    "FAIL", value=60)

    def answer(prompt, model_id):
        if model_id == SOLO:
            return _written_reply([("12", 0.5), ("345", 0.6)])      # unsure: it escalates
        return _json({"value": "12345", "confidence": 90, "reason": "the account line"})

    model = _Model(answer)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [found, missing])))
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["mode"] == "reasoned" and entry["detail"]["model"] == MUSE
    assert entry["detail"]["answer"]["value"] == "12345"
    readout, escalation = [p for _, p in model.calls]
    assert _user_images(readout)[:2] == _user_images(escalation)[:2] == [found_b64, missing_b64]
    assert [r["label"] for r in e2e.rows] == ["fast/q/ref0", "escalate_answer/q/ref0"]
    reference = entry["detail"]["reference"]
    (row,) = reference["escalation_calls"]
    assert row["examples"] == [0, 1] and row["answer"]["value"] == "12345"
    assert row["unit"]["type"] == "value"
    assert reference["calibration"] is None                          # a stated value


def test_a_hits_number_paths_continuation_carries_the_examples(e2e, monkeypatch):
    c = _c(model=SOLO, mode="fast", answer={"type": "hits"}, reference={})
    ex, _ = _example("r00000000000a", "q", {"type": "hits", "count": 3, "censored": False},
                     "PASS", value=80)

    def answer(prompt, _):
        last = prompt["messages"][-1]
        if last["role"] == "assistant":                           # the continuation of "4"
            return _stream([(END, 0.9), ("0", 0.1)])
        return _stream([("1", 0.6), ("4", 0.4)], [(END, 1.0)])

    model = _Model(answer)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [ex])))
    assert entry["status"] == "ok", entry["error"]
    first, *continuations = [p for _, p in model.calls]
    assert continuations
    for cont in continuations:
        assert cont["messages"][:-1] == first["messages"]       # the same prefix, examples in
    assert [r["label"] for r in e2e.rows][:2] == ["fast/q/ref0", "resolve/q/ref0#1"]


def test_a_guided_adaptive_readout_that_stands(e2e, monkeypatch):
    c = _c(model=SOLO, mode="adaptive", answer=HITS, reference={})
    ex, _ = _example("r00000000000a", "q", {"type": "hits", "count": 3, "censored": False},
                     "PASS", value=80)
    model = _Model(lambda prompt, _: _stream([("3", 0.99), ("2", 0.01)], [(END, 1.0)]))
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [ex])))
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["mode"] == "fast" and entry["detail"]["escalation"]["escalated"] is False
    reference = entry["detail"]["reference"]
    assert reference["applied"] is True and "escalation_calls" not in reference
    assert entry["detail"]["escalation"]["signal"] == entry["confidence"]


def test_a_guided_adaptive_rating_escalates_to_a_guided_reasoned_call(e2e, monkeypatch):
    c = _c("has a house", model=SOLO, mode="adaptive", hint="presence", reference={})
    good, good_b64 = _example("r00000000000a", "has a house", {"type": "rating", "score": 9},
                              "PASS", score=9, reason="a house", value=80)
    bad, bad_b64 = _example("r00000000000b", "has a house", {"type": "rating", "score": 1},
                            "FAIL", score=1, value=60)

    def answer(prompt, model_id):
        if model_id == SOLO:
            return readout_response({"9": 0.4, "5": 0.3, "1": 0.3})  # unsure: it escalates
        return _json({"score": 8, "verdict": "PASS", "confidence": 90, "reason": "a house"})

    model = _Model(answer)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [good, bad])), "has a house")
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["model"] == MUSE and entry["detail"]["mode"] == "reasoned"
    escalation = [p for m, p in model.calls if m == MUSE]
    assert len(escalation) == 1 and _user_images(escalation[0])[:2] == [good_b64, bad_b64]
    # The escalation is today's REASONED prompt with the examples (the rating caption).
    assert escalation[0]["messages"][1]["content"][0]["text"].startswith(
        "REFERENCE EXAMPLE — in this reference 'has a house' was PASS (9): a house;")
    assert [r["label"] for r in e2e.rows] == ["fast/has a house/ref0", "escalate/has a house/ref0"]
    reference = entry["detail"]["reference"]
    (row,) = reference["escalation_calls"]
    assert row["examples"] == [0, 1] and row["score"] == 8
    # A: muse-glimmer's headline is calibrated (fitted on unguided answers).
    assert reference["calibration"] == confidence_wording.REFERENCE_CALIBRATION_UNGUIDED
    assert result_calls(entry) == 2


def result_calls(entry) -> int:
    reference = entry["detail"]["reference"]
    return len(reference["calls"]) + len(reference.get("escalation_calls") or [])


def test_a_fast_criterion_whose_every_guided_readout_is_refused_errors(e2e, monkeypatch):
    c = _c(model=SOLO, mode="fast", hint="presence", reference={})
    ex, _ = _example("r00000000000a", "q", {"type": "rating", "score": 9}, "PASS", score=9)
    model = _Model(lambda prompt, _: readout_response({"I": 0.6, "The": 0.4}))
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [ex])))
    assert entry["status"] == "error"
    assert entry["error"].startswith("readout incomplete") and entry["error"].endswith(
        config.FAST_UNIT_ERROR_FIX)


def test_the_examples_that_do_not_fit_are_named_in_the_note(e2e, monkeypatch):
    c = _c(model=SOLO, mode="fast", answer=YESNO, reference={})
    yes, _ = _example("r00000000000a", "q", {"type": "label", "kind": "yesno", "label": "yes"},
                      "PASS", value=80)
    skipped = [{"reference_id": "r00000000000z", "criterion": "q",
                "why": config.REFERENCE_UNFIT_TYPE.format(theirs="a rating", ours="a label yesno")}]

    def answer(prompt, _):
        symbols = _symbols(prompt)
        return readout_response({symbols["yes"]: 0.9, symbols["no"]: 0.1})

    monkeypatch.setattr(transport, "_send", _Model(answer))
    entry = _entry(_run([c], _plan(c, [yes], skipped)))
    assert entry["detail"]["reference"]["note"] == config.REFERENCE_UNFIT_NOTE.format(
        n=1, items=config.REFERENCE_UNFIT_ITEM.format(**skipped[0]))
    # No example at all, every match skipped: that note alone — never "no listed reference has
    # a usable criterion named 'q'", which the note then contradicts by naming one.
    entry = _entry(_run([c], _plan(c, [], skipped)))
    reference = entry["detail"]["reference"]
    assert reference["applied"] is False and reference["calibration"] is None
    assert reference["note"] == config.REFERENCE_UNFIT_NOTE.format(
        n=1, items=config.REFERENCE_UNFIT_ITEM.format(**skipped[0]))
    # Nothing matched at all: the no-example note.
    entry = _entry(_run([c], _plan(c, [])))
    assert entry["detail"]["reference"]["note"] == config.REFERENCE_NO_EXAMPLE_NOTE.format(
        rule=config.REFERENCE_MATCHED_BY_NAME.format(value="q"))


def _texts(prompt: dict) -> list[str]:
    return [p["text"] for p in prompt["messages"][1]["content"] if p.get("type") == "text"]


def test_the_request_pass_block_flips_what_every_guided_call_shows(e2e, recorded, monkeypatch):
    """Decision 4 through the pipeline: a plan example carries its STORED verdict (recorded under
    its reference criterion's own pass block) and the guide re-judges it under the REQUEST
    criterion's — the caption, the pairing side, ``detail.reference.examples`` and the
    ``references.json`` records all read the re-judged one (a typed score with it)."""
    # Hits under pass.min 5: a stored count 3 recorded PASS is FAIL; 6 stays PASS.
    c = _c("solar panels", model=SOLO, answer={"type": "hits", "pass": {"min": 5}}, reference={})
    three, three_b64 = _example("r00000000000a", "solar panels",
                                {"type": "hits", "count": 3, "censored": False}, "PASS", score=10,
                                value=80)
    six, six_b64 = _example("r00000000000b", "solar panels",
                            {"type": "hits", "count": 6, "censored": False}, "PASS", score=10,
                            value=60)
    model = _Model(lambda prompt, _: _json({"count": 6, "confidence": 80, "reason": "six"}))
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [three, six])), "solar panels")
    assert entry["status"] == "ok", entry["error"]
    (prompt,) = [p for _, p in model.calls]
    # One contrastive call: the PASS side (6) first, then the re-judged FAIL (3).
    assert _user_images(prompt)[:2] == [six_b64, three_b64]
    assert "counted 6 (PASS)" in _texts(prompt)[0] and "counted 3 (FAIL)" in _texts(prompt)[1]
    assert [(e["polarity"], e["expected"]["verdict"], e["expected"]["score"])
            for e in entry["detail"]["reference"]["examples"]] == [("fail", "FAIL", 1),
                                                                   ("pass", "PASS", 10)]
    assert [[e["polarity"] for e in r["examples"]] for r in recorded] == [["pass", "fail"]]

    # A yes / no under pass ["no"]: the stored yes (PASS) is FAIL, the stored no (FAIL) PASS.
    recorded.clear()
    c = _c(model=SOLO, answer={**YESNO, "pass": {"labels": ["no"]}}, reference={})
    yes, yes_b64 = _example("r00000000000c", "q", {"type": "label", "kind": "yesno", "label": "yes"},
                            "PASS", score=10, value=80)
    no, no_b64 = _example("r00000000000d", "q", {"type": "label", "kind": "yesno", "label": "no"},
                          "FAIL", score=1, value=60)
    model = _Model(lambda prompt, _: _json({"answer": "no", "confidence": 80, "reason": "none"}))
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [yes, no])))
    assert entry["status"] == "ok" and entry["verdict"] == "PASS"
    (prompt,) = [p for _, p in model.calls]
    assert _user_images(prompt)[:2] == [yes_b64, no_b64]           # two different labels
    assert "was 'yes' (FAIL)" in _texts(prompt)[0] and "was 'no' (PASS)" in _texts(prompt)[1]
    assert [(e["polarity"], e["expected"]["verdict"], e["expected"]["score"])
            for e in entry["detail"]["reference"]["examples"]] == [("fail", "FAIL", 1),
                                                                   ("pass", "PASS", 10)]
    assert [[e["polarity"] for e in r["examples"]] for r in recorded] == [["fail", "pass"]]

    # A rating under min 9: a stored 8 (PASS) is MARGINAL — on the PASS side, captioned so.
    c = _c("has a house", model=SOLO, hint="presence",
           answer={"type": "rating", "pass": {"min": 9, "marginal_min": 6}}, reference={})
    good, good_b64 = _example("r00000000000e", "has a house", {"type": "rating", "score": 8},
                              "PASS", score=8, value=80)
    bad, bad_b64 = _example("r00000000000f", "has a house", {"type": "rating", "score": 2},
                            "FAIL", score=2, value=60)
    model = _Model(lambda prompt, _: _json({"score": 9, "verdict": "PASS", "confidence": 90,
                                            "reason": "a house"}))
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [bad, good])), "has a house")
    assert entry["status"] == "ok", entry["error"]
    (prompt,) = [p for _, p in model.calls]
    assert _user_images(prompt)[:2] == [good_b64, bad_b64]
    assert "was MARGINAL (8) — a borderline case" in _texts(prompt)[0]
    assert [(e["polarity"], e["expected"]["verdict"], e["expected"]["score"])
            for e in entry["detail"]["reference"]["examples"]] == [("fail", "FAIL", 2),
                                                                   ("marginal", "MARGINAL", 8)]


def test_a_refused_guided_readout_beside_a_good_one_is_left_out_and_noted(e2e, recorded,
                                                                         monkeypatch):
    """A fast yes / no's two readout groups ([yes, no], [yes]): the second readout is refused —
    the survivor alone is the answer, its row and record carry no error, the refused one's
    carry it, and the note counts it (the unit does not fail)."""
    c = _c(model=SOLO, mode="fast", answer=YESNO, reference={})
    ex = [_example("r00000000000a", "q", {"type": "label", "kind": "yesno", "label": "yes"},
                   "PASS", value=80),
          _example("r00000000000b", "q", {"type": "label", "kind": "yesno", "label": "no"},
                   "FAIL", value=60),
          _example("r00000000000c", "q", {"type": "label", "kind": "yesno", "label": "yes"},
                   "PASS", value=40)]

    def answer(prompt, _):
        if _user_images(prompt)[0] == ex[2][1]:
            return readout_response({"I": 0.6, "The": 0.4})                     # refused
        symbols = _symbols(prompt)
        return readout_response({symbols["yes"]: 0.9, symbols["no"]: 0.1})

    monkeypatch.setattr(transport, "_send", _Model(answer))
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])))
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["answer"]["label"] == "yes" and entry["verdict"] == "PASS"
    reference = entry["detail"]["reference"]
    rows = sorted(reference["calls"], key=lambda r: r["call"])
    assert [row["error"] is not None for row in rows] == [False, True]
    assert (rows[1]["answer"], rows[1]["unit"], rows[1]["chosen"]) == (None, None, False)
    assert rows[0]["chosen"] is True and rows[1]["error"].startswith("readout incomplete")
    assert reference["note"] == config.REFERENCE_CALLS_FAILED_NOTE.format(failed=1, calls=2)
    records = sorted(recorded, key=lambda r: r["call"])
    assert [(r["kind"], r["error"] is not None) for r in records] == [("scoring", False),
                                                                     ("scoring", True)]
    assert records[0]["answer"]["label"] == "yes" and records[1]["answer"] is None


def _house_examples(*scores: tuple[int, str]) -> list[tuple[dict, str]]:
    """Rating examples of 'has a house', one reference each: ``(score, verdict)``."""
    return [_example(f"r00000000000{'abcdef'[i]}", "has a house", {"type": "rating", "score": s},
                     verdict, score=s, value=90 - 15 * i)
            for i, (s, verdict) in enumerate(scores)]


def test_guided_escalation_calls_that_partly_or_all_fail(e2e, recorded, monkeypatch):
    """An adaptive rating's guided escalation ([PASS, FAIL], [PASS] on muse-glimmer): one call
    failing leaves the other's answer, its row and record carrying the error, the note counting
    it; every call failing keeps the complete readout (``escalated: false``) — the rows and the
    note still say what failed."""
    c = _c("has a house", model=SOLO, mode="adaptive", hint="presence", reference={})
    ex = _house_examples((9, "PASS"), (1, "FAIL"), (8, "PASS"))
    failing: set[str] = {ex[2][1]}

    def answer(prompt, model_id):
        if model_id == SOLO:
            return readout_response({"9": 0.4, "5": 0.3, "1": 0.3})         # unsure: escalates
        if _user_images(prompt)[0] in failing:
            return httpx.ConnectError("down")
        return _json({"score": 8, "verdict": "PASS", "confidence": 90, "reason": "a house"})

    monkeypatch.setattr(transport, "_send", _Model(answer))
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["mode"] == "reasoned" and entry["score"] == 8
    reference = entry["detail"]["reference"]
    rows = sorted(reference["escalation_calls"], key=lambda r: r["call"])
    assert [row["examples"] for row in rows] == [[0, 1], [2]]
    assert [row["error"] is not None for row in rows] == [False, True] and "down" in rows[1]["error"]
    assert reference["note"] == config.REFERENCE_ESCALATION_CALLS_FAILED_NOTE.format(
        failed=1, calls=2)
    assert [r["kind"] for r in recorded] == ["scoring"] * 2 + ["escalation"] * 2
    assert sorted(r["error"] is not None for r in recorded if r["kind"] == "escalation") == [
        False, True]

    # Every escalation call fails: the complete readout stands, the failure said three ways.
    recorded.clear()
    failing.update({ex[0][1]})
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["mode"] == "fast" and entry["detail"]["model"] == SOLO
    escalation = entry["detail"]["escalation"]
    assert escalation["escalated"] is False and "down" in escalation["error"]
    reference = entry["detail"]["reference"]
    assert all(row["error"] for row in reference["escalation_calls"])
    assert reference["note"] == config.REFERENCE_ESCALATION_CALLS_FAILED_NOTE.format(
        failed=2, calls=2)
    assert [r["kind"] for r in recorded] == ["scoring"] * 2 + ["escalation"] * 2


def test_an_adaptive_unit_that_escalated_says_its_readouts_failed(e2e, monkeypatch):
    """Every guided readout refused: the unit escalates and its note says the READOUTS failed
    and it escalated — never that the answer "combines the rest" (nothing survived; the answer
    is the escalation's). One refused, the other unsure: the same note. One refused, the other
    sure: the readout stands, combining the rest."""
    c = _c("has a house", model=SOLO, mode="adaptive", hint="presence", escalate_below=50,
           reference={})
    ex = _house_examples((9, "PASS"), (1, "FAIL"), (8, "PASS"))
    refused = {"I": 0.6, "The": 0.4}
    readouts: dict[str, dict] = {}

    def answer(prompt, model_id):
        if model_id == SOLO:
            return readout_response(readouts[_user_images(prompt)[0]])
        return _json({"score": 8, "verdict": "PASS", "confidence": 90, "reason": "a house"})

    monkeypatch.setattr(transport, "_send", _Model(answer))
    for first, second, mode, note in [
        (refused, refused, "reasoned", config.REFERENCE_READOUTS_FAILED_ESCALATED_NOTE.format(
            failed=2, calls=2)),
        (refused, {"9": 0.4, "5": 0.3, "1": 0.3}, "reasoned",
         config.REFERENCE_READOUTS_FAILED_ESCALATED_NOTE.format(failed=1, calls=2)),
        (refused, {"9": 0.97, "8": 0.03}, "fast",
         config.REFERENCE_CALLS_FAILED_NOTE.format(failed=1, calls=2)),
    ]:
        readouts.update({ex[0][1]: first, ex[2][1]: second})
        entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
        assert entry["status"] == "ok", entry["error"]
        assert entry["detail"]["mode"] == mode
        assert entry["detail"]["reference"]["note"] == note


def test_a_model_that_lost_its_image_room_since_submit(e2e, checked_in, monkeypatch):
    """The registry changed after submit (an entry's max_images_per_prompt now under 2): no
    guided call can be planned. Fast: the unit errors, naming the model (never "exceptions must
    derive from BaseException"); adaptive whose ESCALATION model lost it: the complete readout
    stands with the reason in ``escalation.error``."""
    ex = _house_examples((9, "PASS"), (1, "FAIL"))
    model = _Model(lambda prompt, model_id: readout_response({"9": 0.4, "5": 0.3, "1": 0.3}))
    monkeypatch.setattr(transport, "_send", model)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(checked_in.get(SOLO), "max_images_per_prompt", 1)
        c = _c("has a house", model=SOLO, mode="fast", hint="presence", reference={})
        entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
    assert entry["status"] == "error" and model.calls == []
    assert entry["error"] == config.REFERENCE_NO_ROOM_AT_RUN.format(model=SOLO, images=1)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(checked_in.get(MUSE), "max_images_per_prompt", 1)
        c = _c("has a house", model=SOLO, mode="adaptive", hint="presence", reference={})
        entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["mode"] == "fast" and {m for m, _ in model.calls} == {SOLO}
    assert entry["detail"]["escalation"]["escalated"] is False
    assert entry["detail"]["escalation"]["error"] == config.REFERENCE_NO_ROOM_AT_RUN.format(
        model=MUSE, images=1)


def test_a_guided_fast_rating_mean_of_calibrated_readouts_is_marked(e2e, monkeypatch):
    """A: a fast rating under ``mean`` whose every readout went through qwen3.8-solo's
    fast.calibration.rating (fitted on unguided readouts) — headline ``calibrated``, the mark
    ``unguided`` (``llm.confidence.mean_readouts``' calibrated branch)."""
    c = _c("has a house", model=SOLO, mode="fast", hint="presence", reference={"combine": "mean"})
    ex = _house_examples((9, "PASS"), (1, "FAIL"), (8, "PASS"))
    tops = {ex[0][1]: {"9": 0.9, "8": 0.1}, ex[2][1]: {"7": 0.8, "8": 0.2}}
    monkeypatch.setattr(transport, "_send", _Model(
        lambda prompt, _: readout_response(tops[_user_images(prompt)[0]])))
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
    assert entry["status"] == "ok", entry["error"]
    reference = entry["detail"]["reference"]
    assert reference["combine"] == "mean" and len(reference["calls"]) == 2
    assert entry["detail"]["confidence"]["headline"] == "calibrated"
    assert entry["detail"]["confidence"]["calibrated"] == entry["confidence"]
    assert reference["calibration"] == confidence_wording.REFERENCE_CALIBRATION_UNGUIDED


def test_a_guided_fast_yesno_readout_is_calibrated_and_marked(e2e, monkeypatch):
    """A for a label: a plain (not debiased) fast yes / no readout goes through qwen3.8-solo's
    fast.calibration.label.yesno — ``detail.answer.calibrated`` true, the mark ``unguided``."""
    c = _c(model=SOLO, mode="fast", answer=YESNO, reference={})
    yes, _ = _example("r00000000000a", "q", {"type": "label", "kind": "yesno", "label": "yes"},
                      "PASS", value=80)

    def answer(prompt, _):
        symbols = _symbols(prompt)
        return readout_response({symbols["yes"]: 0.9, symbols["no"]: 0.1})

    monkeypatch.setattr(transport, "_send", _Model(answer))
    entry = _entry(_run([c], _plan(c, [yes])))
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["answer"]["calibrated"] is True
    assert (
        entry["detail"]["reference"]["calibration"]
        == confidence_wording.REFERENCE_CALIBRATION_UNGUIDED)


@pytest.mark.parametrize("kind", ["choice", "levels"])
@pytest.mark.parametrize("mode", ["reasoned", "fast", "adaptive"])
def test_a_guided_judged_choice_or_levels_in_every_mode(e2e, monkeypatch, kind, mode):
    """A judged choice / levels (pass.labels): its PASS and FAIL examples — two different labels
    — in one contrastive call, the label answered, the unit tagged with the combine."""
    answer = CHOICE if kind == "choice" else JUDGED_LEVELS
    passing, failing = ("utility bill", "permit") if kind == "choice" else ("high", "low")
    options = {"model": SOLO, "answer": answer, "reference": {}}
    if mode != "reasoned":
        options["mode"] = mode
    c = _c(**options)
    good, good_b64 = _example("r00000000000a", "q", {"type": "label", "kind": kind,
                                                     "label": passing}, "PASS", score=10, value=80)
    bad, bad_b64 = _example("r00000000000b", "q", {"type": "label", "kind": kind,
                                                   "label": failing}, "FAIL", score=1, value=60)

    def reply(prompt, _):
        symbols = _symbols(prompt)
        if symbols:                                                       # a readout
            return readout_response({symbols[passing]: 0.97, symbols[failing]: 0.03})
        return _json({"answer": passing, "confidence": 90, "reason": "it is"})

    model = _Model(reply)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [good, bad])))
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["answer"]["label"] == passing and entry["verdict"] == "PASS"
    (prompt,) = [p for _, p in model.calls]
    assert _user_images(prompt)[:2] == [good_b64, bad_b64] and len(_user_images(prompt)) == 3
    assert f"was '{passing}' (PASS)" in _texts(prompt)[0]
    assert f"was '{failing}' (FAIL)" in _texts(prompt)[1]
    label = {"reasoned": "answer/q/ref0"}.get(mode, "fast/q/ref0")
    assert [r["label"] for r in e2e.rows] == [label]
    reference = entry["detail"]["reference"]
    assert reference["applied"] is True and entry["detail"]["unit"]["rule"] == "any"
    if mode == "adaptive":
        assert entry["detail"]["mode"] == "fast"
        assert entry["detail"]["escalation"]["escalated"] is False


def test_a_guided_adaptive_yesno_escalates_to_a_guided_reasoned_call(e2e, recorded, monkeypatch):
    c = _c(model=SOLO, mode="adaptive", answer=YESNO, reference={})
    yes, yes_b64 = _example("r00000000000a", "q", {"type": "label", "kind": "yesno", "label": "yes"},
                            "PASS", value=80)
    no, no_b64 = _example("r00000000000b", "q", {"type": "label", "kind": "yesno", "label": "no"},
                          "FAIL", value=60)

    def answer(prompt, model_id):
        if model_id == SOLO:
            symbols = _symbols(prompt)
            return readout_response({symbols["yes"]: 0.55, symbols["no"]: 0.45})   # unsure
        return _json({"answer": "yes", "confidence": 85, "reason": "a meter"})

    model = _Model(answer)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [yes, no])))
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["mode"] == "reasoned" and entry["detail"]["model"] == MUSE
    assert entry["detail"]["answer"]["label"] == "yes" and entry["verdict"] == "PASS"
    readout, escalation = [p for _, p in model.calls]
    assert _user_images(readout)[:2] == _user_images(escalation)[:2] == [yes_b64, no_b64]
    assert [r["label"] for r in e2e.rows] == ["fast/q/ref0", "escalate_answer/q/ref0"]
    (row,) = entry["detail"]["reference"]["escalation_calls"]
    assert row["examples"] == [0, 1] and row["answer"]["label"] == "yes"
    assert row["unit"]["type"] == "label"
    assert [r["kind"] for r in recorded] == ["scoring", "escalation"]
    assert recorded[1]["answer"]["label"] == "yes"


def test_a_guided_adaptive_hits_count_escalates(e2e, monkeypatch):
    c = _c(model=SOLO, mode="adaptive", answer=HITS, reference={})
    three, three_b64 = _example("r00000000000a", "q", {"type": "hits", "count": 3,
                                                       "censored": False}, "PASS", value=80)
    none, none_b64 = _example("r00000000000b", "q", {"type": "hits", "count": 0,
                                                     "censored": False}, "FAIL", value=60)

    def answer(prompt, model_id):
        if model_id == MUSE:
            return _json({"count": 3, "confidence": 85, "reason": "three panels"})
        if prompt["messages"][-1]["role"] == "assistant":             # a continuation readout
            return _stream([(END, 1.0)])
        return _stream([("3", 0.5), ("1", 0.5)], [(END, 1.0)])        # P(count >= 2) 0.5

    model = _Model(answer)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [three, none])))
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["mode"] == "reasoned" and entry["detail"]["model"] == MUSE
    assert entry["detail"]["answer"]["count"] == 3 and entry["verdict"] == "PASS"
    escalation = [p for m, p in model.calls if m == MUSE]
    assert len(escalation) == 1 and _user_images(escalation[0])[:2] == [three_b64, none_b64]
    (row,) = entry["detail"]["reference"]["escalation_calls"]
    assert row["examples"] == [0, 1] and row["answer"]["count"] == 3


def test_a_guided_adaptive_rating_readout_that_stands(e2e, monkeypatch):
    c = _c("has a house", model=SOLO, mode="adaptive", hint="presence", escalate_below=50,
           reference={})
    ex = _house_examples((9, "PASS"), (1, "FAIL"))
    model = _Model(lambda prompt, _: readout_response({"9": 0.97, "8": 0.03}))
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["mode"] == "fast" and entry["detail"]["model"] == SOLO
    assert entry["detail"]["escalation"]["escalated"] is False
    assert {m for m, _ in model.calls} == {SOLO} and len(model.calls) == 1
    reference = entry["detail"]["reference"]
    assert reference["applied"] is True and "escalation_calls" not in reference
    assert reference["calibration"] == confidence_wording.REFERENCE_CALIBRATION_UNGUIDED


def test_a_guided_escalation_is_planned_for_the_escalation_models_image_limit(e2e, checked_in,
                                                                               monkeypatch):
    """C: the escalation's calls are planned for ITS max_images_per_prompt — muse-glimmer at 2
    takes one example per call, while the readout on qwen3.8-solo (3) paired them."""
    monkeypatch.setattr(checked_in.get(MUSE), "max_images_per_prompt", 2)
    c = _c("has a house", model=SOLO, mode="adaptive", hint="presence", reference={})
    ex = _house_examples((9, "PASS"), (1, "FAIL"))

    def answer(prompt, model_id):
        if model_id == SOLO:
            return readout_response({"9": 0.4, "5": 0.3, "1": 0.3})         # unsure: escalates
        return _json({"score": 8, "verdict": "PASS", "confidence": 90, "reason": "a house"})

    model = _Model(answer)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
    assert entry["status"] == "ok", entry["error"]
    readouts = [p for m, p in model.calls if m == SOLO]
    escalations = [p for m, p in model.calls if m == MUSE]
    assert [len(_user_images(p)) for p in readouts] == [3]
    assert sorted(len(_user_images(p)) for p in escalations) == [2, 2]
    reference = entry["detail"]["reference"]
    assert sorted(row["examples"] for row in reference["escalation_calls"]) == [[0], [1]]
    assert [row["images"] for row in reference["calls"]] == [3]


def test_a_guided_adaptive_unit_escalates_on_any_refusal_whatever_the_call_order(e2e,
                                                                                monkeypatch):
    """F6: every guided readout failed. When ANY of them was refused (ReadoutIncomplete /
    ReadoutCapped) the unit escalates — adaptive's trigger — whatever the call order (a transport
    error first, then a refusal, included); only when EVERY failure is a transport error does the
    unit error, as an unguided adaptive readout's does."""
    c = _c("has a house", model=SOLO, mode="adaptive", hint="presence", reference={})
    ex = _house_examples((9, "PASS"), (1, "FAIL"), (8, "PASS"))       # calls [0, 1] and [2]
    refused = {"I": 0.6, "The": 0.4}
    down = httpx.ConnectError("the readout server is down")
    readouts: dict[str, object] = {}

    def answer(prompt, model_id):
        if model_id == SOLO:
            got = readouts[_user_images(prompt)[0]]
            return got if isinstance(got, BaseException) else readout_response(got)
        return _json({"score": 8, "verdict": "PASS", "confidence": 90, "reason": "a house"})

    monkeypatch.setattr(transport, "_send", _Model(answer))
    for first, second in ((down, refused), (refused, down)):
        readouts.update({ex[0][1]: first, ex[2][1]: second})
        entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
        assert entry["status"] == "ok", entry["error"]
        assert entry["detail"]["mode"] == "reasoned" and entry["detail"]["model"] == MUSE
        escalation = entry["detail"]["escalation"]
        assert escalation["escalated"] is True and escalation["signal"] is None
        assert escalation["why"].startswith("readout incomplete")
        assert entry["detail"]["reference"]["note"] == (
            config.REFERENCE_READOUTS_FAILED_ESCALATED_NOTE.format(failed=2, calls=2))
    readouts.update({ex[0][1]: down, ex[2][1]: down})
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
    assert entry["status"] == "error" and "the readout server is down" in entry["error"]


def test_a_fast_unit_whose_guided_readouts_all_fail_names_the_refusal_in_either_order(
        e2e, monkeypatch):
    """F6 in fast mode: the unit's error is the first REFUSAL's (with FAST_UNIT_ERROR_FIX) when
    any readout was refused, the same whatever the call order."""
    c = _c("has a house", model=SOLO, mode="fast", hint="presence", reference={})
    ex = _house_examples((9, "PASS"), (1, "FAIL"), (8, "PASS"))
    refused = {"I": 0.6, "The": 0.4}
    down = httpx.ConnectError("the readout server is down")
    readouts: dict[str, object] = {}

    def answer(prompt, _):
        got = readouts[_user_images(prompt)[0]]
        return got if isinstance(got, BaseException) else readout_response(got)

    monkeypatch.setattr(transport, "_send", _Model(answer))
    errors = set()
    for first, second in ((down, refused), (refused, down)):
        readouts.update({ex[0][1]: first, ex[2][1]: second})
        entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
        assert entry["status"] == "error"
        assert entry["error"].startswith("readout incomplete")
        assert entry["error"].endswith(config.FAST_UNIT_ERROR_FIX)
        errors.add(entry["error"])
    assert len(errors) == 1


@pytest.mark.parametrize("mode", ["fast", "adaptive"])
def test_the_first_refusal_in_plan_order_is_the_one_reported(e2e, monkeypatch, mode):
    """T3 (F6's "the FIRST refusal"): three guided readouts — a transport error, then two refusals
    with different messages (the model wrote 'I' / 'The') — all fail. The unit reports (fast) or
    escalates on (adaptive) the FIRST refusal in PLAN order — call 1's —, never the last nor the
    transport error; swapping the two refusals between calls 1 and 2 swaps the message."""
    options = {"escalate_below": 80} if mode == "adaptive" else {}
    c = _c("has a house", model=SOLO, mode=mode, hint="presence", reference={}, **options)
    ex = _house_examples((9, "PASS"), (8, "PASS"), (7, "PASS"))
    plan = plan_calls([e for e, _ in ex], 3)
    assert plan == [[0], [1], [2]]                      # three PASS-side examples: a call each
    down = httpx.ConnectError("the readout server is down")
    wrote_i, wrote_the = {"I": 0.6, "The": 0.4}, {"The": 0.7, "I": 0.3}
    readouts: dict[str, object] = {}

    def answer(prompt, model_id):
        if model_id == SOLO:
            got = readouts[_user_images(prompt)[0]]
            return got if isinstance(got, BaseException) else readout_response(got)
        return _json({"score": 8, "verdict": "PASS", "confidence": 90, "reason": "a house"})

    monkeypatch.setattr(transport, "_send", _Model(answer))
    for second, third, said in ((wrote_i, wrote_the, "'I'"), (wrote_the, wrote_i, "'The'")):
        readouts.update({ex[plan[0][0]][1]: down, ex[plan[1][0]][1]: second,
                         ex[plan[2][0]][1]: third})
        entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
        other = "'The'" if said == "'I'" else "'I'"
        if mode == "fast":
            assert entry["status"] == "error"
            assert entry["error"].startswith("readout incomplete")
            assert f"the model wrote {said}" in entry["error"]
            assert f"the model wrote {other}" not in entry["error"]
            assert "the readout server is down" not in entry["error"]
            assert entry["error"].endswith(config.FAST_UNIT_ERROR_FIX)
        else:
            assert entry["status"] == "ok", entry["error"]
            escalation = entry["detail"]["escalation"]
            assert escalation["escalated"] is True and escalation["signal"] is None
            assert escalation["why"].startswith("readout incomplete")
            assert f"the model wrote {said}" in escalation["why"]
            assert f"the model wrote {other}" not in escalation["why"]
            rows = entry["detail"]["reference"]["calls"]
            assert [row["error"] is not None for row in rows] == [True, True, True]
            assert "the readout server is down" in rows[0]["error"]
            assert f"the model wrote {said}" in rows[1]["error"]


def test_a_guided_adaptive_rating_mean_of_disagreeing_readouts_escalates(e2e, monkeypatch):
    """Rule C end to end (the user's worked example): a guided ADAPTIVE rating under ``mean`` whose
    two readouts are sure and disagree ("9" and "2", each 0.95, the rest in their own band) pools
    to PASS 0.5 / FAIL 0.5 — a tie, so FAIL, score 2 (the likeliest FAIL score), confidence 50 —
    which escalates under escalate_below 80 (the readouts' own confidences would have let it
    stand)."""
    c = _c("has a house", model=SOLO, mode="adaptive", hint="presence", escalate_below=80,
           reference={"combine": "mean"})
    ex = _house_examples((9, "PASS"), (1, "FAIL"), (8, "PASS"))
    tops = {ex[0][1]: {"8": 0.95, "9": 0.05}, ex[2][1]: {"1": 0.95, "0": 0.05}}

    def answer(prompt, model_id):
        if model_id == SOLO:
            return readout_response(tops[_user_images(prompt)[0]])
        return _json({"score": 8, "verdict": "PASS", "confidence": 90, "reason": "a house"})

    monkeypatch.setattr(transport, "_send", _Model(answer))
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
    assert entry["status"] == "ok", entry["error"]
    escalation = entry["detail"]["escalation"]
    assert escalation["threshold"] == 80
    assert escalation["escalated"] is True and escalation["signal"] == 50
    assert escalation["why"] == config.ESCALATION_WHY_CONFIDENCE.format(signal=50, threshold=80)
    assert (escalation["fast"]["score"], escalation["fast"]["verdict"],
            escalation["fast"]["confidence"]) == (2, "FAIL", 50)
    assert entry["detail"]["mode"] == "reasoned" and entry["score"] == 8

    # The same readouts in mode fast: the answer is that FAIL, its reason the pool's.
    c = _c("has a house", model=SOLO, mode="fast", hint="presence", reference={"combine": "mean"})
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
    assert entry["status"] == "ok", entry["error"]
    assert (entry["score"], entry["verdict"], entry["confidence"]) == (2, "FAIL", 50)
    assert entry["reason"] == config.FAST_REASON.format(PASS=0.5, MARGINAL=0.0, FAIL=0.5)
    assert entry["detail"]["confidence"]["verdict_probability"] == 0.5
    assert entry["detail"]["unit"]["point"] == 2 and "rule" not in entry["detail"]["unit"]
    rows = entry["detail"]["reference"]["calls"]
    assert sorted(row["confidence"] for row in rows) == [100, 100]
    assert entry["reason"] not in [row["reason"] for row in rows]


def _counts(pairs):
    """A hits number-path readout of ``[(count, p), …]`` (the continuations end at once)."""
    def answer(prompt, model_id):
        if prompt["messages"][-1]["role"] == "assistant":             # a continuation readout
            return _stream([(END, 1.0)])
        return _stream(pairs, [(END, 1.0)])
    return answer


def test_a_guided_hits_mean_of_readouts_pools_them_as_one_readout(e2e, monkeypatch):
    """Rule C for a hits count: two guided readouts ("5" and "0", each 0.95) pool to 0 0.475, 5
    0.475, 1 0.025, 4 0.025 and are read as ONE readout (``rate_hits``' rule): the likeliest count,
    a tie to the lower — 0, FAIL against pass.min 2 (never the 2.5 no readout said) —, its
    confidence the pool's P(count < 2), 0.5 (not each readout's 100), on ``detail.answer`` too,
    and the reason the readout sentence over the pool. Under adaptive that confidence (50 < 80)
    escalates."""
    ex = [_example("r00000000000a", "q", {"type": "hits", "count": 3, "censored": False},
                   "PASS", value=80),
          _example("r00000000000b", "q", {"type": "hits", "count": 0, "censored": False},
                   "FAIL", value=60),
          _example("r00000000000c", "q", {"type": "hits", "count": 5, "censored": False},
                   "PASS", value=40)]
    readouts = {ex[0][1]: _counts([("5", 0.95), ("4", 0.05)]),
                ex[2][1]: _counts([("0", 0.95), ("1", 0.05)])}

    def answer(prompt, model_id):
        if model_id == MUSE:
            return _json({"count": 3, "confidence": 85, "reason": "three panels"})
        return readouts[_user_images(prompt)[0]](prompt, model_id)

    monkeypatch.setattr(transport, "_send", _Model(answer))
    c = _c(model=SOLO, mode="fast", answer=HITS, reference={"combine": "mean"})
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])))
    assert entry["status"] == "ok", entry["error"]
    assert (entry["detail"]["answer"]["count"], entry["verdict"]) == (0, "FAIL")
    assert entry["confidence"] == 50 and entry["detail"]["answer"]["confidence"] == 50
    unit = entry["detail"]["unit"]
    assert "rule" not in unit and unit["point"] == 0
    assert unit["bands"] == {"PASS": 0.5, "FAIL": 0.5, "unsettled": 0.0}
    rows = entry["detail"]["reference"]["calls"]
    assert sorted(row["confidence"] for row in rows) == [100, 100]
    item = config.FAST_HITS_REASON_ITEM
    top = config.FAST_LABEL_REASON_SEP.join(
        item.format(count=n, mark="", p=p, decimals=units_settings.DETAIL_FLOAT_DECIMALS)
        for n, p in (("0", 0.475), ("5", 0.475), ("1", 0.025)))
    assert entry["reason"] == config.FAST_HITS_REASON.format(
        top=top, min=2, p=0.5, decimals=units_settings.DETAIL_FLOAT_DECIMALS)

    c = _c(model=SOLO, mode="adaptive", answer=HITS, reference={"combine": "mean"})
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])))
    assert entry["status"] == "ok", entry["error"]
    escalation = entry["detail"]["escalation"]
    assert escalation["escalated"] is True and escalation["signal"] == 50
    assert escalation["fast"]["count"] == 0 and escalation["fast"]["confidence"] == 50
    assert entry["detail"]["model"] == MUSE and entry["detail"]["answer"]["count"] == 3


def test_a_guided_label_mean_of_readouts_reasons_over_the_pool(e2e, monkeypatch):
    """Rule C for a label (as for a rating and a count): a guided readout mean pools the readouts'
    distributions and reads them as ONE readout — its confidence the pool's, its reason the
    readout sentence over the pool — never one readout's."""
    c = _c(model=SOLO, mode="fast", score=False, answer=UNJUDGED, reference={})
    ex = [_example("r00000000000a", "q", {"type": "label", "kind": "choice", "label": "permit"},
                   None, value=80),
          _example("r00000000000b", "q", {"type": "label", "kind": "choice", "label": "other"},
                   None, value=60),
          _example("r00000000000c", "q", {"type": "label", "kind": "choice", "label": "permit"},
                   None, value=40)]
    tops = {ex[0][1]: {"permit": 0.6, "other": 0.4}, ex[2][1]: {"permit": 0.2, "other": 0.8}}

    def answer(prompt, _):
        symbols = _symbols(prompt)
        return readout_response({symbols[k]: p for k, p in tops[_user_images(prompt)[0]].items()})

    monkeypatch.setattr(transport, "_send", _Model(answer))
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])))
    assert entry["status"] == "ok", entry["error"]
    mixed = entry["detail"]["unit"]["distribution"]
    labels = sorted(mixed, key=lambda label: -mixed[label])
    top = config.FAST_LABEL_REASON_SEP.join(
        config.FAST_LABEL_REASON_LABEL.format(label=label, p=mixed[label],
                                              decimals=units_settings.DETAIL_FLOAT_DECIMALS)
        for label in labels[:config.FAST_LABEL_REASON_TOP_N])
    assert entry["reason"] == config.FAST_LABEL_REASON_UNJUDGED.format(top=top)
    assert entry["reason"] not in [row["reason"] for row in entry["detail"]["reference"]["calls"]]
    assert entry["confidence"] == round(100 * mixed[entry["detail"]["answer"]["label"]])


def test_a_censored_example_below_pass_min_is_shown_unjudged_in_a_call_of_its_own(
        e2e, recorded, monkeypatch):
    """F20 through the pipeline: a stored "5 or more" (recorded PASS) guiding a request with
    pass.min 6 has no verdict — its caption "counted 5 or more" with none, a call of its own
    (never paired as a PASS), and detail.reference.examples polarity ``unjudged``, verdict and
    score null."""
    c = _c("solar panels", model=SOLO, answer={"type": "hits", "pass": {"min": 6}},
           reference={})
    five, five_b64 = _example("r00000000000a", "solar panels",
                              {"type": "hits", "count": 5, "censored": True}, "PASS", score=10,
                              value=80)
    none, none_b64 = _example("r00000000000b", "solar panels",
                              {"type": "hits", "count": 0, "censored": False}, "FAIL", score=1,
                              value=60)
    model = _Model(lambda prompt, _: _json({"count": 7, "confidence": 80, "reason": "seven"}))
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [five, none])), "solar panels")
    assert entry["status"] == "ok", entry["error"]
    shown = sorted((_user_images(p)[:-1], _texts(p)[0]) for _, p in model.calls)
    assert shown == sorted([
        ([none_b64], "REFERENCE EXAMPLE — in this reference 'solar panels' counted 0 (FAIL); "
                     "the whole image is the example."),
        ([five_b64], "REFERENCE EXAMPLE — in this reference 'solar panels' counted 5 or more; "
                     "the whole image is the example.")])
    assert [(e["polarity"], e["expected"]["verdict"], e["expected"]["score"])
            for e in entry["detail"]["reference"]["examples"]] == [("unjudged", None, None),
                                                                   ("fail", "FAIL", 1)]
    assert sorted(e["polarity"] for r in recorded for e in r["examples"]) == ["fail", "unjudged"]


def test_a_label_caption_spells_the_label_as_the_request_criterion_does(e2e, monkeypatch):
    """F23: an example of the same label set (by label_key) is captioned with the REQUEST
    criterion's spelling of its label — never the reference's — in every mode; what the result
    reports (detail.reference.examples[].expected.answer) stays the stored answer."""
    spelled = {"type": "label", "kind": "choice", "labels": ["Utility Bill", "Permit", "Other"],
               "pass": {"labels": ["Utility Bill"]}}
    for mode in ("reasoned", "fast"):
        options = {"model": SOLO, "answer": spelled, "reference": {}}
        if mode == "fast":
            options["mode"] = "fast"
        c = _c(**options)
        good, _ = _example("r00000000000a", "q", {"type": "label", "kind": "choice",
                                                  "label": "utility  bill"}, "PASS", value=80)
        bad, _ = _example("r00000000000b", "q", {"type": "label", "kind": "choice",
                                                 "label": "permit"}, "FAIL", value=60)

        def reply(prompt, _):
            symbols = _symbols(prompt)
            if symbols:
                return readout_response({symbols["Utility Bill"]: 0.97, symbols["Permit"]: 0.03})
            return _json({"answer": "Utility Bill", "confidence": 90, "reason": "it is"})

        model = _Model(reply)
        monkeypatch.setattr(transport, "_send", model)
        entry = _entry(_run([c], _plan(c, [good, bad])))
        assert entry["status"] == "ok", entry["error"]
        (prompt,) = [p for _, p in model.calls]
        assert "was 'Utility Bill' (PASS)" in _texts(prompt)[0], mode
        assert "was 'Permit' (FAIL)" in _texts(prompt)[1], mode
        assert [e["expected"]["answer"]["label"]
                for e in entry["detail"]["reference"]["examples"]] == ["utility  bill", "permit"]


def test_an_auto_pick_is_rejudged_under_the_request_criterion_end_to_end(e2e, recorded,
                                                                         monkeypatch):
    """R1-F12 through the pipeline: an ``auto`` plan's examples are shared across the request's
    criteria and keep their STORED verdicts (a count 3 and a count 6, both recorded PASS under
    pass.min 1); the per-item pick (``JobReferences._auto_guide``) re-judges each under the
    REQUEST criterion's pass.min 5 — the caption, the pairing (6 PASS beside 3 FAIL),
    detail.reference.examples and the references.json records all say so."""
    criteria = [{"name": "solar panels", "options": {
        "model": SOLO, "answer": {"type": "hits", "pass": {"min": 5}}, "reference": {}}}]
    refs, images = [], {}
    for rid, count, value in (("r00000000000a", 3, 80), ("r00000000000b", 6, 60)):
        images[count] = _composite(rid, "solar panels", value)
        entry = {**_stored({"type": "hits"}, {"type": "hits", "count": count, "censored": False}),
                 "composite": composite_name("solar panels")}
        refs.append(_ready(rid, **{"solar panels": entry}))
    resolved = asyncio.run(resolve_references(_request(criteria, {"auto": True}), _Store(*refs)))
    plan, (c,) = resolved.plan, resolved.request.criteria
    # The shared examples keep their stored verdicts; only the pick re-judges.
    assert {e["solar panels"]["expected"]["verdict"] for e in plan["examples"].values()} == {"PASS"}

    def answer(prompt, _):
        if any("- id: r00000000000a" in text for text in _texts(prompt)):   # the selection
            return _json({"matches": [{"id": "r00000000000a", "confidence": 90, "reason": "x"},
                                      {"id": "r00000000000b", "confidence": 85, "reason": "y"}]})
        return _json({"count": 6, "confidence": 80, "reason": "six"})

    model = _Model(answer)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], plan), "solar panels")
    assert entry["status"] == "ok", entry["error"]
    (prompt,) = [p for _, p in model.calls if not any("- id:" in t for t in _texts(p))]
    assert _user_images(prompt)[:2] == [images[6], images[3]]
    assert "counted 6 (PASS)" in _texts(prompt)[0] and "counted 3 (FAIL)" in _texts(prompt)[1]
    assert [(e["polarity"], e["expected"]["verdict"], e["expected"]["score"])
            for e in entry["detail"]["reference"]["examples"]] == [("fail", "FAIL", 1),
                                                                   ("pass", "PASS", 10)]
    assert [[e["polarity"] for e in r["examples"]] for r in recorded] == [["pass", "fail"]]


# ===========================================================================
# The box loop (§ 6)
# ===========================================================================

_REGION = [{"kind": "rect", "points": [[10, 10], [60, 40]], "page": 0, "label": "q",
            "score": None, "source": "llm", "attrs": {}}]


def _framed(answer, verdict, hint=None, rid="r1"):
    return {"reference_id": rid, "criterion": "q", "expected": {"answer": answer, "verdict": verdict},
            "polarity": {"PASS": "pass", "FAIL": "fail", "MARGINAL": "marginal",
                         None: "unjudged"}[verdict],
            "region_source": "pipeline", "regions": _REGION, "hint": hint}


def test_the_box_loop_is_shown_a_yes_or_a_found_value_only():
    yes = _framed({"type": "label", "kind": "yesno", "label": "yes"}, "FAIL", rid="yes")
    no = _framed({"type": "label", "kind": "yesno", "label": "no"}, "PASS", rid="no")
    # Under pass ["no"] the yes example is FAIL — the loop still locates the yes, as PASS-side.
    chosen, note = box_selection([no, yes], 3, _resolved({**YESNO, "pass": {"labels": ["no"]}}))
    assert [e["reference_id"] for e in chosen] == ["yes"] and note is None
    assert chosen[0]["polarity"] == "pass"
    # Only a "no" (or a not-found value) has regions: the loop is shown none, and the note says
    # it is the side, not that no example has a region.
    chosen, note = box_selection([no], 3, _resolved(YESNO))
    assert chosen == [] and note == config.REFERENCE_BOX_WRONG_SIDE_NOTE
    whole = {**no, "region_source": "whole_page", "regions": []}
    assert box_selection([whole], 3, _resolved(YESNO)) == ([], config.REFERENCE_BOX_NO_REGION_NOTE)
    found = _framed({"type": "value", "format": "text", "value": "x", "found": True}, "PASS",
                    rid="found")
    missing = _framed({"type": "value", "format": "text", "value": None, "found": False}, "FAIL",
                      rid="missing")
    chosen, _ = box_selection([missing, found], 3, _resolved(VALUE))
    assert [e["reference_id"] for e in chosen] == ["found"]
    assert box_selection([missing], 3, _resolved(VALUE)) == (
        [], config.REFERENCE_BOX_WRONG_SIDE_NOTE)
    # A rating as before: PASS then FAIL (presence hint).
    rating = [_framed({"type": "rating", "score": 2}, "FAIL", hint="presence", rid="f"),
              _framed({"type": "rating", "score": 9}, "PASS", rid="p")]
    chosen, _ = box_selection(rating, 3, _resolved(RATING))
    assert [e["reference_id"] for e in chosen] == ["p", "f"]


def test_a_typed_box_caption_says_what_the_example_shows_never_a_verdict():
    """F8: the box loop's caption of a TYPED example (a yes / no's "yes", a found value) says
    what the example shows — the label in the request criterion's spelling, the value as
    printed — with no verdict word (config.BOX_ANSWER_CAPTIONS), so it never contradicts the
    scoring caption's re-judged verdict; a rating's captions are as before, by verdict."""
    from analysis.references import box_answer

    yes = BoxExample(criterion="has a meter", verdict="PASS", image_b64="UEFTUw==", answer="yes")
    assert yes.caption() == (
        "REFERENCE EXAMPLE — 'has a meter' was 'yes' here; the coloured box outlines it.")
    crop = BoxExample(criterion="has a meter", verdict="PASS", image_b64="Q1JPUA==", crop=True,
                      answer="yes")
    assert crop.caption() == (
        "REFERENCE EXAMPLE (from another document) — a crop showing 'has a meter' ('yes' there).")
    value = BoxExample(criterion="the account number", verdict="PASS", image_b64="UEFTUw==",
                       answer="0042-1777-3", text="Acct 0042-1777-3")
    assert value.caption() == (
        "REFERENCE EXAMPLE — 'the account number' was '0042-1777-3' here; the coloured box "
        "outlines it." + config.BOX_CAPTION_TEXT[False].format(text="Acct 0042-1777-3"))
    for example in (yes, crop, value):
        assert not any(word in example.caption() for word in ("PASS", "FAIL", "MARGINAL"))
    # A rating example keeps its captions, by verdict (their pins: REASONED_BOX_PINS).
    assert BoxExample("q", "PASS", "UEFTUw==").caption() == (
        "REFERENCE EXAMPLE — 'q' was PASS here; the coloured box outlines it.")
    assert BoxExample("q", "FAIL", "UEFTUw==", crop=True).caption() == config.BOX_CAPTIONS[
        ("FAIL", True)].format(criterion="q")
    # What box_examples puts on a chosen example: the yes in the request's spelling, a value as
    # printed, nothing for a rating.
    framed = {"expected": {"answer": {"type": "label", "kind": "yesno", "label": " YES "}}}
    assert box_answer(framed, _resolved(YESNO)) == "yes"
    number = {"expected": {"answer": {"type": "value", "format": "number", "value": 1200.5,
                                      "found": True}}}
    assert box_answer(number, _resolved(NUMBER)) == "1200.5"
    assert box_answer({"expected": {"answer": {"type": "rating", "score": 9}}}, None) is None


def test_a_guided_fast_box_loop_shows_the_yes_example(e2e, monkeypatch):
    from llm import boxes as llm_boxes

    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)
    c = _c(model=SOLO, mode="fast", answer=YESNO, boxes={"mode": "fast"},
           reference={"boxes": {"ask": True, "verify": True}})
    page = _png(90)
    rid = "r00000000000a"
    reference_files.write(rid, "page.jpg", page)
    yes, yes_b64 = _example(rid, "q", {"type": "label", "kind": "yesno", "label": "yes"}, "PASS",
                            value=80, regions=[{"kind": "rect", "points": [[10, 10], [120, 90]],
                                                "page": 0, "label": "q", "score": None,
                                                "source": "manual", "attrs": {}}])

    def answer(prompt, _):
        system = prompt["messages"][0]["content"]
        if "You locate features" in system:
            return _json({"bbox": [100, 200, 300, 400], "confidence": 90, "reason": "it"})
        if "Score 0-9" in prompt["messages"][1]["content"][-1]["text"]:
            return readout_response({"9": 0.95, "8": 0.05})
        symbols = _symbols(prompt)
        return readout_response({symbols["yes"]: 0.9, symbols["no"]: 0.1})

    model = _Model(answer)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [yes])))
    assert entry["status"] == "ok", entry["error"]
    (located,) = entry["localization"]["references"]
    assert located["applied"] is True and located["ask"] and located["verify"]
    assert located["examples"][0]["polarity"] == "pass"
    ask = next(p for _, p in model.calls if "You locate features" in p["messages"][0]["content"])
    # F8: a typed example's box caption says what it shows, with no verdict word.
    assert _user_images(ask)[0] == yes_b64 and ask["messages"][1]["content"][0]["text"] == (
        "REFERENCE EXAMPLE — 'q' was 'yes' here; the coloured box outlines it.")
    verify = next(p for _, p in model.calls
                  if "Score 0-9" in p["messages"][1]["content"][-1]["text"])
    assert verify["messages"][1]["content"][0]["text"] == (
        "REFERENCE EXAMPLE (from another document) — a crop showing 'q' ('yes' there).")


def test_a_guided_box_loop_under_pass_no_is_shown_the_yes_example(e2e, monkeypatch):
    """Decision 6 through the pipeline: the box loop locates a yes whatever pass.labels says, so
    under pass ["no"] — where the stored "no" re-judges PASS and the "yes" FAIL — the criterion's
    answer must reach the selection (``box_examples`` → ``box_selection(…, guide.answer)``): the
    yes example alone is shown, as the PASS-side outline; the "no" (regions and all) never."""
    from llm import boxes as llm_boxes

    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)
    c = _c(model=SOLO, mode="fast", answer={**YESNO, "pass": {"labels": ["no"]}},
           boxes={"mode": "fast"}, reference={"boxes": {"ask": True, "verify": True}})
    regions = [{"kind": "rect", "points": [[10, 10], [120, 90]], "page": 0, "label": "q",
                "score": None, "source": "manual", "attrs": {}}]
    examples = []
    for rid, label, verdict, value in (("r00000000000a", "no", "FAIL", 60),
                                       ("r00000000000b", "yes", "PASS", 80)):
        reference_files.write(rid, "page.jpg", _png(value))
        examples.append(_example(rid, "q", {"type": "label", "kind": "yesno", "label": label},
                                 verdict, value=value, regions=regions))
    (no, no_b64), (yes, yes_b64) = examples

    def answer(prompt, _):
        system = prompt["messages"][0]["content"]
        if "You locate features" in system:
            return _json({"bbox": [100, 200, 300, 400], "confidence": 90, "reason": "it"})
        if "Score 0-9" in prompt["messages"][1]["content"][-1]["text"]:
            return readout_response({"9": 0.95, "8": 0.05})
        symbols = _symbols(prompt)
        return readout_response({symbols["yes"]: 0.9, symbols["no"]: 0.1})

    model = _Model(answer)
    monkeypatch.setattr(transport, "_send", model)
    entry = _entry(_run([c], _plan(c, [no, yes])))
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["answer"]["label"] == "yes" and entry["verdict"] == "FAIL"
    (located,) = entry["localization"]["references"]
    assert located["applied"] is True and located["note"] is None
    assert [(e["reference_id"], e["polarity"]) for e in located["examples"]] == [
        ("r00000000000b", "pass")]
    asks = [p for _, p in model.calls if "You locate features" in p["messages"][0]["content"]]
    assert asks and all(no_b64 not in _user_images(p) for p in asks)
    assert _user_images(asks[0])[0] == yes_b64
    # F8: never "was PASS here" beside a scoring caption that re-judged the yes FAIL — the box
    # caption says what the example shows, with no verdict word.
    assert asks[0]["messages"][1]["content"][0]["text"] == (
        "REFERENCE EXAMPLE — 'q' was 'yes' here; the coloured box outlines it.")
    for _, p in model.calls:
        for text in _texts(p):
            if text.startswith("REFERENCE EXAMPLE") and "'yes'" in text and "(FAIL)" not in text:
                assert not any(word in text for word in ("PASS", "FAIL", "MARGINAL")), text


# ===========================================================================
# auto: the per-item pick skips what does not fit
# ===========================================================================


def test_the_auto_pick_skips_an_example_that_does_not_fit(checked_in):
    c = _c(answer=YESNO, reference={})
    fits = {"reference_id": "r00000000000a", "criterion": "q",
            "expected": {"answer": {"type": "label", "kind": "yesno", "label": "yes"},
                         "verdict": "PASS"}, "polarity": "pass"}
    rating = {"reference_id": "r00000000000b", "criterion": "q",
              "expected": {"answer": {"type": "rating", "score": 9}, "verdict": "PASS",
                           "score": 9}, "polarity": "pass"}
    why = config.REFERENCE_UNFIT_TYPE.format(theirs="a rating", ours="a label yesno")
    refs = JobReferences(plan={
        "mode": "auto", "pool": ["r00000000000a", "r00000000000b"],
        "criteria": {"q": {"matched": "q", "matched_by": "name", "options": c.reference_options(),
                           "skipped": [{"reference_id": "r00000000000b", "criterion": "q",
                                        "why": why}]}},
        "examples": {"r00000000000a": {"q": fits}, "r00000000000b": {"q": rating}},
        "examples_by_key": {},
    })
    refs._selections[0] = {"item": 0, "status": "ok", "matches": [
        {"id": "r00000000000b", "confidence": 95, "reason": "x"},
        {"id": "r00000000000a", "confidence": 90, "reason": "y"}], "dropped": [], "error": None,
        "reason": None, "raw": None}
    guide = refs.guide(c, 0)
    assert [e["reference_id"] for e in guide.examples] == ["r00000000000a"]
    skipped_note = config.REFERENCE_UNFIT_NOTE.format(
        n=1, items=config.REFERENCE_UNFIT_ITEM.format(reference_id="r00000000000b",
                                                      criterion="q", why=why))
    assert guide.note == skipped_note
    assert refs.summary()["criteria"]["q"]["skipped"][0]["reference_id"] == "r00000000000b"
    # Every kept match unfit: the skipped note alone (the selection DID match a usable one).
    refs._selections[1] = {**refs._selections[0], "item": 1, "matches": [
        {"id": "r00000000000b", "confidence": 95, "reason": "x"}]}
    guide = refs.guide(c, 1)
    assert guide.examples == [] and guide.note == skipped_note
    # No kept match at all: the auto no-example note, its rule worded as the explicit one's.
    refs._selections[2] = {**refs._selections[0], "item": 2, "matches": [
        {"id": "r00000000000a", "confidence": 10, "reason": "x"}]}
    assert refs.guide(c, 2).note == config.REFERENCE_AUTO_NO_EXAMPLE_NOTE.format(
        rule=config.REFERENCE_MATCHED_BY_NAME.format(value="q"),
        min=config.REFERENCE_AUTO_MIN_CONFIDENCE)
    assert refs.guide(c, 3).note == config.REFERENCE_AUTO_NO_SELECTION_NOTE


def test_the_auto_pick_is_rejudged_under_the_request_criterion(checked_in):
    """R1-F12: an ``auto`` plan's per-reference examples are shared by every request criterion
    and keep their STORED verdicts; ``JobReferences._auto_guide`` — the one place decision 4
    holds for an auto pick — re-judges each example it picks under the REQUEST criterion's pass
    block: a count 3 recorded PASS (pass.min 1) is FAIL under pass.min 5, a "yes" recorded PASS
    is FAIL under pass ["no"] — polarity, verdict and score (1) — and the shared plan example
    is left as stored."""
    hits = _c("solar panels", answer={"type": "hits", "pass": {"min": 5}}, reference={})
    meter = _c("has a meter", answer={**YESNO, "pass": {"labels": ["no"]}}, reference={})
    three = {"reference_id": "r00000000000a", "criterion": "solar panels",
             "expected": {"answer": {"type": "hits", "count": 3, "censored": False},
                          "verdict": "PASS", "score": 10}, "polarity": "pass"}
    yes = {"reference_id": "r00000000000a", "criterion": "has a meter",
           "expected": {"answer": {"type": "label", "kind": "yesno", "label": "yes"},
                        "verdict": "PASS", "score": 10}, "polarity": "pass"}
    refs = JobReferences(plan={
        "mode": "auto", "pool": ["r00000000000a"],
        "criteria": {c.name: {"matched": c.name, "matched_by": "name",
                              "options": c.reference_options(), "skipped": []}
                     for c in (hits, meter)},
        "examples": {"r00000000000a": {"solar panels": three, "has a meter": yes}},
        "examples_by_key": {},
    })
    refs._selections[0] = {"item": 0, "status": "ok", "matches": [
        {"id": "r00000000000a", "confidence": 90, "reason": "x"}], "dropped": [], "error": None,
        "reason": None, "raw": None}
    for c in (hits, meter):
        (shown,) = refs.guide(c, 0).examples
        assert (shown["polarity"], shown["expected"]["verdict"], shown["expected"]["score"]) == (
            "fail", "FAIL", 1), c.name
        assert shown["selection"] == {"confidence": 90, "reason": "x"}
    assert (three["polarity"], three["expected"]["verdict"]) == ("pass", "PASS")
    assert (yes["polarity"], yes["expected"]["verdict"]) == ("pass", "PASS")


# ===========================================================================
# What a reference stores from a guided job (from_job / the creation run)
# ===========================================================================


def _record_invalid(name: str, instance) -> list[str]:
    """Every way ``instance`` fails ``$defs.<name>`` of classifier.schemas.json (the record's
    schemas are hand-written and closed)."""
    import pathlib

    from common.apidocs import schemas

    root = pathlib.Path(__file__).resolve().parents[2]
    defs = schemas.load_schemas(root / "ai" / "classifier" / "classifier.schemas.json").defs
    return schemas.validate(schemas.standalone({"$ref": f"#/$defs/{name}"}, defs), instance)


def test_a_guided_hits_mean_is_stored_as_its_decimal_count(e2e, monkeypatch):
    """F5: a guided hits ``combine: mean`` answers its winning side's mean count (rule C: a 4 and a
    3, both PASS, pool to 3.5); ``from_job`` (and a creation run) stores it as the expected answer
    as observed, which the record's closed schema admits — a stored count is a number, a decimal
    included. PATCH ``answers`` still takes whole counts only (``api.reference_schemas``'
    StrictInt)."""
    from references.finalize import observed_expected, observed_on

    c = _c("solar panels", model=SOLO, answer=HITS, reference={"combine": "mean"})
    ex = [_example("r00000000000a", "solar panels", {"type": "hits", "count": 3,
                                                     "censored": False}, "PASS", value=80),
          _example("r00000000000b", "solar panels", {"type": "hits", "count": 0,
                                                     "censored": False}, "FAIL", value=60),
          _example("r00000000000c", "solar panels", {"type": "hits", "count": 5,
                                                     "censored": False}, "PASS", value=40)]
    counts = {ex[0][1]: 4, ex[2][1]: 3}
    monkeypatch.setattr(transport, "_send", _Model(lambda prompt, _: _json({
        "count": counts[_user_images(prompt)[0]], "confidence": 80, "reason": "panels"})))
    result = _run([c], _plan(c, [e for e, _ in ex]))
    entry = _entry(result, "solar panels")
    assert entry["status"] == "ok", entry["error"]
    stored = CriterionInput.model_validate({"name": "solar panels", "options": {"answer": HITS}})
    expected = observed_expected(stored, observed_on(entry, 0, "j1"))
    assert entry["detail"]["answer"]["count"] == 3.5 and entry["verdict"] == "PASS"
    assert expected["answer"] == {"type": "hits", "count": 3.5, "censored": False}
    assert _record_invalid("reference_expected", expected) == []
    assert _record_invalid("reference_expected_answer", {"type": "hits", "count": 3.5,
                                                         "censored": False}) == []
    from api.reference_schemas import ReferencePatch

    with pytest.raises(Exception):
        ReferencePatch.model_validate({"answers": {"solar panels": {"count": 2.5}}})


def test_a_cv_criterions_llm_fallback_keeps_the_models_words_only():
    """A cv criterion answered by its llm fallback opens its reason with the service's note
    (config.CV_FALLBACK_NOTE); the reference keeps only the model's words after it as
    expected.reason — a caption never quotes the service — and none when the model wrote
    nothing."""
    from references.finalize import observed_expected

    c = CriterionInput.model_validate({"name": "has a fence", "type": "cv",
                                       "options": {"fallback": "llm"}})
    note = config.CV_FALLBACK_NOTE.format(name="has a fence", fallback="llm")
    assert note == "No OpenCV detector matches 'has a fence'; answered by the llm fallback."
    obs = {"status": "ok", "method": "llm", "score": 9, "verdict": "PASS", "detail": {},
           "reason": f"{note} a fence runs along the back yard"}
    expected = observed_expected(c, obs)
    assert (expected["reason"], expected["reason_source"]) == (
        "a fence runs along the back yard", "model")
    caption = _ex({"type": "rating", "score": 9}, score=9, reason=expected["reason"]).caption()
    assert "No OpenCV" not in caption and ": a fence runs along the back yard;" in caption
    expected = observed_expected(c, {**obs, "reason": note})
    assert (expected["reason"], expected["reason_source"]) == (None, None)
    # An llm criterion's reason is the model's, whatever it says.
    llm = _c("has a fence")
    assert observed_expected(llm, {**obs, "reason": f"{note} x"})["reason"] == f"{note} x"


# ===========================================================================
# Introspection
# ===========================================================================


def test_answer_types_say_every_type_is_guided():
    payload = llm_answers.answer_types_payload()
    for type_, spec in payload["types"].items():
        assert spec["allows"]["references"] == config.ANSWER_ALLOWS_REFERENCES[type_]
        assert spec["allows"]["references"].startswith("yes")
        for kind, kind_spec in (spec.get("kinds") or {}).items():
            assert kind_spec["allows"]["references"] == config.ANSWER_ALLOWS_REFERENCES[kind]


def test_criterion_types_serve_the_fit_rule_and_the_combine_rules(checked_in):
    reference = criterion_options.criterion_types()["reference"]
    assert reference["fits"] == config.REFERENCE_FITS
    assert reference["combine"] == {
        "rules": {t: list(r) for t, r in config.REFERENCE_COMBINE_RULES.items()},
        "label_choice_without_pass_labels": ["mean"], "default": "any"}
    assert reference["defaults"]["combine"] == "any"
    assert reference["requires_model"] == config.REFERENCE_REQUIRES_MODEL
    # The mode block says fast and adaptive ARE guided (decisions 1 and C) — never "never guided".
    mode = criterion_options.criterion_types()["mode"]
    for summary in (mode["fast"], mode["adaptive"]):
        assert "never guided" not in summary.casefold()
        assert "options.reference" in summary and "reference examples" in summary
    assert "escalation's reasoned call are shown the same reference examples" in mode["adaptive"]


def test_every_mode_and_answer_type_can_be_guided(checked_in):
    for options in ({}, {"model": SOLO, "mode": "fast"}, {"model": SOLO, "mode": "adaptive"},
                    {"answer": HITS}, {"answer": YESNO}, {"answer": CHOICE}, {"answer": VALUE},
                    {"model": SOLO, "mode": "fast", "answer": VALUE}):
        c = _c(**options)
        assert c.guided_by_llm() and not c.uses_references()
        assert _c(**options, reference={}).uses_references()
    request = AssessRequest.model_validate({
        "documents": [{"type": "text", "data": "x"}], "references": ["r000000000000"],
        "criteria": [{"name": "q", "options": {"model": SOLO, "mode": "fast", "answer": CHOICE,
                                               "reference": {}}}]})
    assert request.criteria[0].uses_references()
