"""Typed answers — ``options.answer`` yesno / choice / levels (ZT-603 phase 3).

The pure layer first (``llm/answers.py``: no model, no request), then the
``llm`` layer that carries it (the call kinds and bodies, ``call_readout``'s
number codes, the reasoned validator, the prompts), then the request
(``api/``), end to end through ``analysis.analyze_document`` with a scripted
model, aggregation through ``analysis.aggregate.aggregate_level``, and
discovery (``GET /answer-types``, ``GET /criterion-types``, the published
schema).

Pinned here:

  * **The models** — the four types, ``pass`` dumped under its alias and a
    caller's ``pass_`` refused, the dumps re-validate; ``AnswerType`` ↔
    ``config.ANSWER_TYPES``.
  * **The shape checks** — one ``config`` sentence per problem (never
    pydantic's union-branch error), each starting at ``answer…``.
  * **label_key** — THE normalisation (case, spaces, brackets, quotes, '.'
    and ':' at either end); uniqueness and ``pass`` by it.
  * **resolve** — the canonical, valid-input form: labels cleaned, ``pass`` in
    label order, yesno's default pass only when judged.
  * **readout_scheme** — letters up to label_cap, codes above it (the
    scale-up comes first, D11), digits when a label is a letter, every
    collision named.
  * **rate_typed** — P(pass) rounded first and the verdict read from it
    (0.5 and an unrounded 0.50004 FAIL), the label on the verdict side,
    calibration (Platt / temperature; never codes), the reason line.
  * **pick / combine** — judged any / worst read the stored P(pass);
    unjudged levels / yesno order; a mean mixes distributions (a stated
    answer votes one-hot) and nests.
  * **The declarations** — ``ANSWER_DETAIL`` = what every producer emits;
    ``GET /answer-types``'s payload from ``@answer_spec``.
  * **The llm layer** — kind ``answer`` / ``escalate_answer`` (never
    measured: one slot, no logprobs / n, the score budget); the reasoned
    validator (label_key matching, JSON scalars, retries); a number-code
    readout through ``call_readout`` and its cap; the typed prompts pinned by
    hash (``TYPED_GOLDEN``, ``TYPED_FAST_GOLDEN``), the shared page prefix,
    ``strip_markers`` in fast only, a rating answer byte-identical.
  * **The request** — every named 400 as its formatted fragment (no union
    tag, no doubled location), the labels maximum read at call time, what is
    accepted (score: false with no geometry, a yesno + boxes, a txt-only
    request), the payload round trip, ``resolve(judged)``, identity, the
    readout scheme at submit (D11: the scale-up first) and at run time.
  * **End to end** — fast judged yesno / unjudged choice / a levels band, a
    reasoned choice (kind ``answer``), number codes and their cap, the box
    gate (a yesno answered yes, never a score), adaptive (stands, escalates
    to ``escalate_answer/``, keeps an unjudged signal, a failed escalation,
    the per-type threshold), references (never guided; POST /references and
    ``from_job`` refuse typed criteria).
  * **Aggregation** — judged any / worst = max / min by score (a stored 0.5
    fails), a mean mixes and is never MARGINAL (vote shares for stated
    members), unjudged levels / yesno order, an unjudged choice's mean, the
    documents level nests, the escalations tally beside ``answer``.
  * **Discovery** — each typed spec's aggregate = ``default_aggregate``;
    ``GET /answer-types`` / ``GET /criterion-types``; typed results validate
    against ``classifier.schemas.json``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import typing
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

import config
from common.logprobs import code_distribution, option_distribution
from llm import answers as llm_answers
from llm import client as llm_client
from llm import models as llm_models
from llm.answers import (
    AnswerSchemeError,
    check_answer,
    check_shape,
    combine,
    label_key,
    labels_of,
    match_label,
    pick,
    rate_typed,
    readout_scheme,
    resolve,
    stated_detail,
    wants_boxes,
)
from llm.models import load_registry, parse_registry
from llm.prompts import ANSWER_SCAFFOLD, build_llm_prompt
from llm.validate import typed_validator

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _Opts(BaseModel):
    """``LLMOptions``' wiring of the two validators, alone."""

    model_config = ConfigDict(extra="forbid", strict=True)
    answer: typing.Optional[llm_answers.AnswerOptions] = None

    @field_validator("answer", mode="before")
    @classmethod
    def _shape(cls, value):
        return check_shape(value)

    @field_validator("answer", mode="after")
    @classmethod
    def _checked(cls, value):
        return check_answer(value)


def _refused(answer) -> str:
    with pytest.raises(ValidationError) as info:
        _Opts.model_validate({"answer": answer})
    errors = info.value.errors()
    assert len(errors) == 1 and errors[0]["loc"] == ("answer",), errors
    return errors[0]["msg"].removeprefix("Value error, ")


def _ok(answer):
    return _Opts.model_validate({"answer": answer}).answer


def _resolved(answer, judged=True) -> dict:
    return resolve(_ok(answer), judged)


def _fast(label_cap: int, alphabet: str = config.FAST_DEFAULT_ALPHABET):
    return SimpleNamespace(alphabet=alphabet, label_cap=label_cap)


def _choice(n: int, *, prefix: str = "label ", pass_=None, extra=()) -> dict:
    labels = [f"{prefix}{i}" for i in range(n - len(extra))] + list(extra)
    return {"type": "choice", "labels": labels, "pass": pass_ if pass_ is not None else [labels[0]]}


def _readout(probs: dict[str, float], *, coverage=1.0, unseen=0.0, logprobs=None, tokens=None):
    out = SimpleNamespace(probs=probs, coverage=coverage, unseen_bound=unseen,
                          logprobs=logprobs if logprobs is not None
                          else {k: math.log(v) for k, v in probs.items() if v > 0})
    if tokens is not None:
        out.tokens = tokens
    return out


YESNO = {"type": "yesno"}
UTILITY = {"type": "choice", "labels": ["utility bill", "permit",
                                        {"label": "other", "means": "another utility, or none shown"}],
           "pass": ["utility bill"]}
LEVELS = {"type": "levels", "levels": ["poor", "ok", "good", "great"], "pass": ["ok"]}


# ---------------------------------------------------------------------------
# The models
# ---------------------------------------------------------------------------


def test_the_answer_types_spell_out_config():
    assert typing.get_args(llm_answers.AnswerType) == config.ANSWER_TYPES
    assert tuple(llm_answers.answer_specs()) == config.ANSWER_TYPES
    assert set(config.TYPED_ANSWER_TYPES) == set(config.ANSWER_TYPES) - {config.DEFAULT_ANSWER_TYPE}
    assert config.FAST_ANSWER_TYPES == config.ANSWER_TYPES
    assert config.ANSWER_CRITERION_TYPES == ("llm",)


def test_pass_is_dumped_under_its_alias_and_pass_underscore_is_refused():
    model = _ok({"type": "choice", "labels": ["a", {"label": "b"}], "pass": ["a"]})
    dumped = _Opts(answer=model).model_dump()
    assert dumped == {"answer": {"type": "choice", "labels": ["a", {"label": "b", "means": None}],
                                 "pass": ["a"]}}
    assert "pass_" not in json.dumps(dumped)
    assert _Opts.model_validate(dumped).model_dump() == dumped          # the runner re-validates dumps
    yesno = _Opts(answer=_ok(YESNO)).model_dump()
    assert yesno == {"answer": {"type": "yesno", "yes_means": None, "no_means": None, "pass": None}}
    assert _Opts.model_validate(yesno).model_dump() == yesno
    assert "pass_ is not a choice field" in _refused({"type": "choice", "labels": ["a", "b"], "pass_": ["a"]})


def test_rating_and_null():
    assert _ok(None) is None
    assert _ok({"type": "rating"}).type == "rating"
    assert resolve(_ok({"type": "rating"})) == {"type": "rating"}
    assert not llm_answers.is_typed(None) and not llm_answers.is_typed({"type": "rating"})
    assert llm_answers.type_of(None) == config.DEFAULT_ANSWER_TYPE
    assert all(llm_answers.is_typed({"type": t}) for t in config.TYPED_ANSWER_TYPES)


# ---------------------------------------------------------------------------
# The shape checks (config wording, one sentence each)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("answer, fragment", [
    ("yesno", "answer must be null (the 1-10 rating) or an object whose type is rating, yesno, "
              "choice or levels (GET /answer-types); got 'yesno'"),
    (["yesno"], "answer must be null (the 1-10 rating) or an object whose type is rating, yesno, "
                "choice or levels (GET /answer-types); got a list of 1"),
    ({"labels": ["a", "b"]}, "got an object with no type"),
    ({"type": "maybe"}, "answer.type must be one of rating, yesno, choice, levels (GET /answer-types); "
                        "got 'maybe'"),
    ({"type": "yesno", "labels": ["a", "b"]},
     "answer.labels is not a yesno field: yesno's labels are fixed (yes, no) — describe them with "
     "yes_means / no_means"),
    ({"type": "choice", "levels": ["a", "b"]},
     "answer.levels is not a choice field: a choice lists its answers in labels"),
    ({"type": "levels", "labels": ["a", "b"]},
     "answer.labels is not a levels field: levels lists its answers in levels, lowest first"),
    ({"type": "rating", "pass": ["x"]}, "answer.pass is not a rating field; a rating answer takes type"),
    ({"type": "choice", "labels": ["a", 3]},
     'answer.labels[1] must be a string or {"label": string, "means": string or null}; got 3'),
    ({"type": "choice", "labels": ["a", {"label": "b", "means": 4}]},
     'answer.labels[1] must be a string or {"label": string, "means": string or null}; got an object'),
    ({"type": "choice", "labels": ["a", {"text": "b"}]}, "answer.labels[1] must be a string or"),
    ({"type": "choice", "labels": "a, b"}, "answer.labels must be a list of labels; got 'a, b'"),
    ({"type": "choice", "labels": ["a", "b"], "pass": "a"},
     "answer.pass must be a list of label strings, or null; got 'a'"),
    ({"type": "yesno", "yes_means": 1}, "answer.yes_means must be a string or null; got 1"),
    ({"type": "choice", "labels": ["a", "  "]},
     "answer.labels[1] is blank once spaces, brackets, quotes, '.' and ':' are trimmed; a label needs "
     "1-100 characters"),
    ({"type": "levels", "levels": ["()", "b"]}, "answer.levels[0] is blank once"),
    ({"type": "choice", "labels": ["...", "b"]}, "answer.labels[0] is blank once"),
    ({"type": "choice", "labels": ["a", "x" * 101]},
     "answer.labels[1] is 101 characters; a label may have at most 100 (say more in its means)"),
    ({"type": "choice", "labels": ["PG&E\nB = SCE", "b"]},
     "answer.labels[0] contains a control or invisible format character (U+000A); a label or a meaning is "
     "one line of plain text"),
    ({"type": "choice", "labels": ["a", {"label": "b", "means": "one\ttwo"}]},
     "answer.labels[1].means contains a control or invisible format character (U+0009)"),
    ({"type": "yesno", "no_means": "line\nbreak"}, "answer.no_means contains a control or invisible format character (U+000A)"),
    ({"type": "choice", "labels": ["a", {"label": "b\r", "means": None}]},
     "answer.labels[1].label contains a control or invisible format character (U+000D)"),
    ({"type": "yesno", "yes_means": "y" * 501}, "answer.yes_means is 501 characters; at most 500"),
    ({"type": "choice", "labels": ["a", {"label": "b", "means": "m" * 501}]},
     "answer.labels[1].means is 501 characters; at most 500"),
    ({"type": "choice", "labels": ["a"]}, "answer.labels needs at least 2 labels; got 1"),
    ({"type": "levels"}, "answer.levels needs at least 2 labels; got 0"),
    ({"type": "choice", "labels": [{"label": f"label{i:03d}", "means": "m" * 492} for i in range(25)]},
     "answer lists 12500 characters of labels and meanings; at most 12000 — every label is written "
     "into the prompt"),
    ({"type": "choice", "labels": ["(A)", "a"]},
     "answer.labels repeats a label: '(A)' and 'a' are the same ignoring case, repeated spaces, Unicode "
     "compatibility forms (a fullwidth 'Ａ' is 'A'), and spaces, brackets, quotes, '.' and ':' at either "
     "end"),
    ({"type": "choice", "labels": ["utility  bill", "Utility bill"]},
     "answer.labels repeats a label: 'utility  bill' and 'Utility bill'"),
    ({"type": "choice", "labels": ["a", "b"], "pass": ["c"]},
     "answer.pass names 'c', which is not one of the labels"),
    ({"type": "choice", "labels": ["ok", "bad", "worse"], "pass": ["ok", "OK"]},
     "answer.pass names one label twice: 'ok' and 'OK'"),
    ({"type": "choice", "labels": ["a", "b"], "pass": ["a", "b"]},
     "answer.pass names every label, so nothing could FAIL; leave at least one out"),
    ({"type": "yesno", "pass": ["yes", "no"]}, "answer.pass names every label, so nothing could FAIL"),
    ({"type": "yesno", "pass": ["maybe"]}, "answer.pass names 'maybe', which is not one of the labels"),
])
def test_every_shape_problem_is_one_config_sentence(answer, fragment):
    message = _refused(answer)
    assert fragment in message
    assert message.startswith("answer")                  # pydantic adds "options.answer: "
    for tag in config.ANSWER_TYPES:                      # never the union branch's location
        assert f"answer.{tag}." not in message and f".{tag}." not in message


def test_what_the_shape_check_lets_through():
    assert _ok({"type": "choice", "labels": ["a", {"label": "x"}], "pass": None}).pass_ is None
    assert _ok({"type": "choice", "labels": ["a", "b"], "pass": []}).pass_ == []     # judged later
    assert _ok({"type": "yesno", "yes_means": None, "no_means": None, "pass": None}).pass_ is None
    assert _ok({"type": "levels", "levels": ["a", "b", "c"], "pass": ["b"]}).levels == ["a", "b", "c"]
    # 12,000 characters exactly is allowed.
    labels = [{"label": f"l{i:02d}", "means": "m" * 477} for i in range(25)]
    assert len(_ok({"type": "choice", "labels": labels, "pass": ["l00"]}).labels) == 25


# ---------------------------------------------------------------------------
# label_key and resolve
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("a, b", [
    ("(A)", "a"), ("A.", "a"), ("'A'", "a"), ("`a`", "a"), ('"a"', "a"), ("[A]:", "a"),
    ("utility  bill", "utility bill"), ("Utility bill", "utility bill"), ("  PG&E ", "pg&e"),
    ("()", ""), ("...", ""), ("  ", ""),
    ("\u00a0(A)", "a"), ("A.\u3000", "a"), ("\u2009[PG&E]:\u00a0", "pg&e"), ("\uff21", "a"),
    ("\uff30\uff27\uff06\uff25", "pg&e"), ("\u00a0", ""),
])
def test_label_key(a, b):
    assert label_key(a) == b


def test_resolve_fills_in_and_canonicalises():
    assert _resolved(YESNO, judged=True) == {"type": "yesno", "yes_means": None, "no_means": None,
                                             "pass": ["yes"]}
    assert _resolved(YESNO, judged=False)["pass"] is None
    assert _resolved({"type": "yesno", "pass": ["NO"]})["pass"] == ["no"]
    assert _resolved({"type": "yesno", "yes_means": "  a  stamp ", "no_means": "   "}) == {
        "type": "yesno", "yes_means": "a stamp", "no_means": None, "pass": ["yes"]}
    choice = _resolved({"type": "choice", "labels": [" PG&E", {"label": "utility  bill", "means": " x  y "},
                                                     {"label": "c", "means": "  "}],
                        "pass": ["C", "pg&e"]})
    assert choice == {"type": "choice",
                      "labels": [{"label": "PG&E", "means": None}, {"label": "utility bill", "means": "x y"},
                                 {"label": "c", "means": None}],
                      "pass": ["PG&E", "c"]}                       # label order, canonical spelling
    levels = _resolved({"type": "levels", "levels": ["low", "mid", "high"], "pass": ["mid"]}, judged=False)
    assert levels["levels"][1] == {"label": "mid", "means": None} and levels["pass"] == ["mid"]
    # The resolved form is a valid input, and resolving it again is the same.
    for answer in (choice, levels, _resolved(YESNO)):
        assert resolve(answer, True) == answer
    # Two criteria differing only in pass order (or label spelling) resolve alike.
    assert _resolved({"type": "choice", "labels": ["a", "b", "c"], "pass": ["b", "a"]}) == \
        _resolved({"type": "choice", "labels": ["a", "b ", " c"], "pass": ["a", "b"]})


def test_labels_and_pass_of_a_resolved_answer():
    resolved = _resolved({**UTILITY})
    assert [x["label"] for x in labels_of(resolved)] == ["utility bill", "permit", "other"]
    assert labels_of(_resolved(YESNO)) == [{"label": "yes", "means": None}, {"label": "no", "means": None}]
    assert llm_answers.pass_of(resolved) == ["utility bill"]
    with pytest.raises(ValueError):
        labels_of({"type": "rating"})


# ---------------------------------------------------------------------------
# readout_scheme
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cap", [52, 19])
def test_letters_up_to_the_label_cap_then_codes(cap):
    at_cap = readout_scheme(_resolved(_choice(cap)), _fast(cap))
    assert at_cap.kind == "letters" and at_cap.symbols == tuple(config.FAST_DEFAULT_ALPHABET[:cap])
    assert at_cap.max_tokens == 1
    over = readout_scheme(_resolved(_choice(cap + 1)), _fast(cap))
    assert over.kind == "codes" and (over.code_lo, over.code_hi, over.width) == (10, 10 + cap, 2)
    assert over.symbols == tuple(str(c) for c in range(10, 11 + cap))
    assert over.max_tokens == 2 + config.FAST_CODES_EXTRA_TOKENS
    yes = readout_scheme(_resolved(YESNO), _fast(cap))
    assert yes.kind == "letters" and yes.symbols == ("A", "B")


def test_the_code_tiers():
    assert readout_scheme(_resolved(_choice(90)), _fast(52)).code_hi == 99
    s = readout_scheme(_resolved(_choice(91)), _fast(52))
    assert (s.kind, s.code_lo, s.code_hi, s.width, s.max_tokens) == ("codes", 100, 190, 3, 4)
    with pytest.raises(AnswerSchemeError) as info:
        readout_scheme(_resolved(_choice(901)), _fast(52))
    assert info.value.reason == "too_many"
    assert info.value.message("x", "m") == (
        "criterion 'x': its 901 labels are more than a fast readout can number (at most 900, the codes "
        "100-999) — use mode 'reasoned', or merge rare labels into 'other'")


def test_a_label_that_is_a_letter_reads_digits_or_is_refused():
    ratings = {"type": "levels", "levels": list("GFEDCBA"), "pass": ["A", "B"]}
    s = readout_scheme(_resolved(ratings), _fast(52))
    assert s.kind == "digits" and s.symbols == tuple("0123456")
    eleven = _choice(11, extra=("(b)",))
    with pytest.raises(AnswerSchemeError) as info:
        readout_scheme(_resolved(eleven), _fast(52))
    assert info.value.reason == "letter_collides"
    assert info.value.message("grade", "qwen3.8-solo") == (
        "criterion 'grade': label '(b)' is itself a readout letter on model 'qwen3.8-solo', so its fast "
        "readout reads digits 0-9, which fit 10 labels; it has 11 — rename the single-letter labels "
        "(e.g. 'grade A'), or use mode 'reasoned'")
    with pytest.raises(AnswerSchemeError) as info:
        readout_scheme(_resolved(_choice(3, extra=("A", "7"))), _fast(52))
    assert info.value.reason == "digit_collides" and info.value.fields["label"] == "7"
    assert "label '7' is itself a digit" in info.value.message("x", "m")
    # Only the readout's own letters collide: a 26-letter alphabet keeps "é".
    assert readout_scheme(_resolved(_choice(3, extra=("é",))), _fast(26, "ABCDEFGHIJKLMNOPQRSTUVWXYZ")).kind \
        == "letters"


def test_a_single_letter_label_above_the_label_cap_reads_codes():
    """D11: the scale-up comes first; codes carry no letters."""
    assert readout_scheme(_resolved(_choice(60, extra=("X",))), _fast(52)).kind == "codes"
    assert readout_scheme(_resolved(_choice(20, extra=("A",))), _fast(19)).kind == "codes"


@pytest.mark.parametrize("n, label, collides", [
    (60, "23", True),       # IS a code (10-69)
    (60, "5", True),        # the start of codes 50-59
    (60, "123", True),      # starts with code 12
    (200, "1", True),       # the start of 100-199 (codes 100-299)
    (200, "29", True),      # the start of 290-299
    (60, "0", False), (60, "05", False), (60, "10 kW", False), (60, "7", False), (60, "75", False),
])
def test_number_labels_against_the_codes(n, label, collides):
    answer = _resolved(_choice(n, extra=(label,)))
    if collides:
        with pytest.raises(AnswerSchemeError) as info:
            readout_scheme(answer, _fast(52))
        assert info.value.reason == "code_collides" and info.value.fields["label"] == label
        lo, hi = info.value.fields["lo"], info.value.fields["hi"]
        assert info.value.message("x", "m") == config.ANSWER_READOUT_CODE_COLLIDES.format(
            name="x", model="m", n=n, cap=52, lo=lo, hi=hi, label=label)
    else:
        assert readout_scheme(answer, _fast(52)).kind == "codes"


# ---------------------------------------------------------------------------
# rate_typed
# ---------------------------------------------------------------------------


def test_a_judged_readout_passes_on_the_pass_labels():
    answer = _resolved(UTILITY)
    scheme = readout_scheme(answer, _fast(52))
    rated = rate_typed(_readout({"A": 0.91, "B": 0.05, "C": 0.04}, coverage=0.98, unseen=0.004),
                       scheme, answer, judged=True)
    assert (rated["score"], rated["verdict"], rated["confidence"], rated["label"], rated["index"]) == \
        (config.SCORE_HI, "PASS", 91, "utility bill", 0)
    assert rated["signal"] == 91
    assert rated["reason"] == ("Fast readout (no reasoning): 'utility bill' 0.9100, 'permit' 0.0500, "
                               "'other' 0.0400; P(pass) 0.9100.")
    assert rated["detail"] == {
        "type": "choice", "label": "utility bill", "index": 0, "confidence": 91, "pass_probability": 0.91,
        "source": "readout", "calibrated": False,
        "probabilities": {"utility bill": 0.91, "permit": 0.05, "other": 0.04},
        "coverage": 0.98, "unseen_bound": 0.004, "readout": "letters", "tokens": 1, "stated_defaulted": None,
    }


def test_a_judged_fail_names_the_best_label_on_the_fail_side():
    answer = _resolved(LEVELS)          # poor, ok, good, great; pass ok (a middle band)
    scheme = readout_scheme(answer, _fast(52))
    rated = rate_typed(_readout({"A": 0.1, "B": 0.3, "C": 0.45, "D": 0.15}), scheme, answer, judged=True)
    assert rated["verdict"] == "FAIL" and rated["score"] == config.SCORE_LO
    assert rated["label"] == "good" and rated["index"] == 2
    assert rated["confidence"] == 70 >= 50
    assert rated["detail"]["pass_probability"] == 0.3


@pytest.mark.parametrize("p_yes, verdict, label, confidence, stored", [
    (0.5, "FAIL", "no", 50, 0.5),            # a tie is FAIL
    (0.50004, "FAIL", "no", 50, 0.5),        # rounded first: stored 0.5, so FAIL everywhere
    (0.50006, "PASS", "yes", 50, 0.5001),
    (0.2, "FAIL", "no", 80, 0.2),
])
def test_the_verdict_is_read_from_the_rounded_pass_probability(p_yes, verdict, label, confidence, stored):
    answer = _resolved(YESNO)
    rated = rate_typed(_readout({"A": p_yes, "B": 1 - p_yes}), readout_scheme(answer, _fast(52)), answer,
                       judged=True)
    assert (rated["verdict"], rated["label"], rated["confidence"]) == (verdict, label, confidence)
    assert rated["detail"]["pass_probability"] == stored
    assert llm_answers.verdict_from_score(rated["score"]) == rated["verdict"]


def test_an_unjudged_readout_reports_the_argmax_and_no_judgement():
    answer = _resolved({**UTILITY, "pass": None}, judged=False)
    rated = rate_typed(_readout({"A": 0.2, "B": 0.4, "C": 0.4}), readout_scheme(answer, _fast(52)), answer,
                       judged=False)
    assert (rated["score"], rated["verdict"]) == (None, None)
    assert rated["label"] == "permit" and rated["confidence"] == 40 == rated["signal"]   # first on a tie
    assert rated["reason"] == ("Fast readout (no reasoning): 'permit' 0.4000, 'other' 0.4000, "
                               "'utility bill' 0.2000.")
    assert rated["detail"]["pass_probability"] is None
    # A judged criterion's answer rated with judged=False (score: false) is unjudged too.
    judged_answer = _resolved(UTILITY)
    assert rate_typed(_readout({"A": 0.9, "B": 0.1}), readout_scheme(judged_answer, _fast(52)),
                      judged_answer, judged=False)["verdict"] is None


def test_calibration_platt_for_yesno_and_temperature_for_a_list():
    yes = _resolved(YESNO)
    cal = SimpleNamespace(temperature=2.0, bias=0.0)
    rated = rate_typed(_readout({"A": 0.9, "B": 0.1}), readout_scheme(yes, _fast(52)), yes, judged=True,
                       calibration=cal)
    assert rated["detail"]["calibrated"] is True
    assert rated["detail"]["probabilities"] == {"yes": 0.75, "no": 0.25}
    assert rated["confidence"] == 75
    choice = _resolved(UTILITY)
    rated = rate_typed(_readout({"A": 0.8, "B": 0.2, "C": 0.0}), readout_scheme(choice, _fast(52)), choice,
                       judged=True, calibration=cal)
    assert rated["detail"]["calibrated"] is True
    assert rated["detail"]["probabilities"] == {"utility bill": pytest.approx(2 / 3, abs=1e-4),
                                                "permit": pytest.approx(1 / 3, abs=1e-4), "other": 0.0}


def test_a_codes_readout_is_never_calibrated_and_reports_its_tokens():
    answer = _resolved(_choice(60, pass_=["label 23"]))
    scheme = readout_scheme(answer, _fast(52))
    entries = [{"token": "3", "logprob": math.log(0.99), "top_logprobs": [
                    {"token": "3", "logprob": math.log(0.99)}, {"token": "4", "logprob": math.log(0.01)}]},
               {"token": "3", "logprob": 0.0, "top_logprobs": [{"token": "3", "logprob": 0.0}]}]
    readout = code_distribution(entries, scheme.code_lo, scheme.code_hi)
    rated = rate_typed(readout, scheme, answer, judged=True, calibration=SimpleNamespace(temperature=2.0))
    assert rated["label"] == "label 23" and rated["verdict"] == "PASS"
    assert rated["detail"]["calibrated"] is False and rated["detail"]["readout"] == "codes"
    assert rated["detail"]["tokens"] == 2


def test_a_real_letters_readout():
    answer = _resolved(UTILITY)
    scheme = readout_scheme(answer, _fast(52))
    entry = {"token": "A", "logprob": math.log(0.9), "top_logprobs": [
        {"token": "A", "logprob": math.log(0.9)}, {"token": "[A", "logprob": math.log(0.04)},
        {"token": "B", "logprob": math.log(0.05)}, {"token": "x", "logprob": math.log(0.01)}]}
    rated = rate_typed(option_distribution([entry], scheme.symbols), scheme, answer, judged=True)
    assert rated["label"] == "utility bill" and rated["detail"]["coverage"] == 0.99
    assert rated["detail"]["probabilities"]["utility bill"] == round(0.94 / 0.99, 4)


# ---------------------------------------------------------------------------
# Stated answers
# ---------------------------------------------------------------------------


def test_match_label_and_the_stated_detail():
    answer = _resolved(UTILITY)
    for text in ("utility bill", "Utility  Bill", '"utility bill"', "[utility bill].", "  OTHER "):
        assert match_label(text, answer) in (0, 2)
    with pytest.raises(ValueError, match="is not one of the labels"):
        match_label("bill", answer)
    assert match_label("YES", _resolved(YESNO)) == 0
    parsed = {"score": config.SCORE_HI, "verdict": "PASS", "confidence": 80, "reason": "r",
              "stated_defaulted": False, "label": "utility bill", "index": 0}
    assert stated_detail(parsed, answer, True) == {
        "type": "choice", "label": "utility bill", "index": 0, "confidence": 80, "pass_probability": 1.0,
        "source": "stated", "calibrated": False, "probabilities": None, "coverage": None,
        "unseen_bound": None, "readout": None, "tokens": None, "stated_defaulted": False,
    }
    other = stated_detail({**parsed, "index": 2, "label": "other", "stated_defaulted": True}, answer, True)
    assert other["pass_probability"] == 0.0 and other["stated_defaulted"] is True
    assert stated_detail(parsed, answer, False)["pass_probability"] is None


def test_the_box_gate_reads_yes_only():
    assert wants_boxes({"type": "yesno", "label": "yes"})
    assert not wants_boxes({"type": "yesno", "label": "no"})
    assert not wants_boxes({"type": "choice", "label": "yes"})
    assert not wants_boxes(None)


# ---------------------------------------------------------------------------
# pick / combine
# ---------------------------------------------------------------------------


def _member(answer, probs, *, judged=True, **over):
    resolved = _resolved(answer, judged)
    scheme = readout_scheme(resolved, _fast(52))
    readout = _readout(dict(zip(scheme.symbols, probs)))
    detail = rate_typed(readout, scheme, resolved, judged=judged)["detail"]
    detail.update(over)
    return detail


def test_judged_any_and_worst_read_the_stored_pass_probability():
    members = [_member(YESNO, [0.50004, 0.49996]), _member(YESNO, [0.9, 0.1]), _member(YESNO, [0.2, 0.8])]
    assert [m["pass_probability"] for m in members] == [0.5, 0.9, 0.2]
    answer = _resolved(YESNO)
    assert pick(members, rule="any", answer=answer, judged=True) == 1
    assert pick(members, rule="worst", answer=answer, judged=True) == 0     # 0.5 counts as failing
    assert pick(members, rule="all", answer=answer, judged=True) == 0
    assert pick(members[1:2], rule="worst", answer=answer, judged=True) == 0     # none fails: the first
    assert combine(members, rule="any", answer=answer, judged=True) == members[1]
    assert combine(members, rule="worst", answer=answer, judged=True) == members[0]


def test_unjudged_order_by_type():
    levels = {"type": "levels", "levels": ["low", "mid", "high"]}
    m = [_member(levels, p, judged=False) for p in ([0.1, 0.8, 0.1], [0.1, 0.1, 0.8], [0.8, 0.1, 0.1],
                                                    [0.1, 0.1, 0.8])]
    answer = _resolved(levels, judged=False)
    assert pick(m, rule="any", answer=answer, judged=False) == 1
    assert pick(m, rule="worst", answer=answer, judged=False) == 2
    yes = [_member(YESNO, p, judged=False) for p in ([0.2, 0.8], [0.7, 0.3])]
    yes_answer = _resolved(YESNO, judged=False)
    assert pick(yes, rule="any", answer=yes_answer, judged=False) == 1
    assert pick(yes, rule="worst", answer=yes_answer, judged=False) == 0
    choice = {**UTILITY, "pass": None}
    with pytest.raises(ValueError, match="aggregates by mean"):
        pick([_member(choice, [1, 0, 0], judged=False)], rule="any",
             answer=_resolved(choice, judged=False), judged=False)


def test_a_judged_mean_is_the_mixture_and_never_marginal():
    answer = _resolved(UTILITY)
    readout = _member(UTILITY, [0.6, 0.3, 0.1])
    parsed = {"confidence": 90, "stated_defaulted": False, "index": 1}
    stated = stated_detail(parsed, answer, True)
    mean = combine([readout, stated], rule="mean", answer=answer, judged=True)
    assert mean["probabilities"] == {"utility bill": 0.3, "permit": 0.65, "other": 0.05}
    assert mean["pass_probability"] == 0.3 and mean["label"] == "permit" and mean["confidence"] == 70
    assert mean["source"] == "mixed" and mean["calibrated"] is False and mean["tokens"] is None
    assert mean["coverage"] == 1.0 and mean["readout"] is None and mean["stated_defaulted"] is False
    assert list(mean) == list(llm_answers.ANSWER_DETAIL)
    # A mean of stated members holds vote shares, its source stated.
    votes = combine([stated, stated, stated_detail({**parsed, "index": 0}, answer, True)], rule="mean",
                    answer=answer, judged=True)
    assert votes["probabilities"] == {"utility bill": 0.3333, "permit": 0.6667, "other": 0.0}
    assert votes["source"] == "stated" and votes["coverage"] is None
    # The levels nest: the documents level combines the per-document means.
    docs = combine([mean, votes], rule="mean", answer=answer, judged=True)
    assert docs["source"] == "mixed" and docs["label"] == "permit"
    with pytest.raises(ValueError):
        combine([mean], rule="sum", answer=answer, judged=True)
    with pytest.raises(ValueError):
        combine([], rule="mean", answer=answer, judged=True)


def test_an_unjudged_choice_mean():
    choice = {**UTILITY, "pass": None}
    answer = _resolved(choice, judged=False)
    mean = combine([_member(choice, [0.2, 0.7, 0.1], judged=False), _member(choice, [0.6, 0.3, 0.1], judged=False)],
                   rule="mean", answer=answer, judged=False)
    assert mean["label"] == "permit" and mean["confidence"] == 50 and mean["pass_probability"] is None
    assert mean["source"] == "readout" and mean["readout"] == "letters"


# ---------------------------------------------------------------------------
# The declarations
# ---------------------------------------------------------------------------


def test_answer_detail_is_what_every_producer_emits():
    from analysis.result_specs import KINDS

    assert all(f.kind in KINDS for f in llm_answers.ANSWER_DETAIL.values())
    keys = list(llm_answers.ANSWER_DETAIL)
    answer = _resolved(UTILITY)
    produced = [
        _member(UTILITY, [0.5, 0.3, 0.2]),
        stated_detail({"confidence": 70, "stated_defaulted": False, "index": 1}, answer, True),
        combine([_member(UTILITY, [0.5, 0.3, 0.2])], rule="mean", answer=answer, judged=True),
    ]
    for detail in produced:
        assert list(detail) == keys
    nullable = {k for k, f in llm_answers.ANSWER_DETAIL.items() if f.nullable}
    for detail in produced:
        assert {k for k, v in detail.items() if v is None} <= nullable


def test_the_answer_types_payload():
    payload = llm_answers.answer_types_payload()
    assert list(payload) == ["default", "applies_to", "caps", "judging", "readout", "result", "types"]
    assert payload["default"] == "rating" and payload["applies_to"] == config.ANSWER_APPLIES_TO
    assert payload["caps"] == {"min_labels": 2, "max_labels": config.ANSWER_MAX_LABELS, "fast_max_labels": 900,
                               "label_chars": 100, "means_chars": 500, "list_chars": 12000}
    assert payload["judging"] == config.ANSWER_JUDGING and payload["readout"] == config.ANSWER_READOUT_SUMMARY
    assert payload["result"]["key"] == "answer"
    assert list(payload["result"]["fields"]) == list(llm_answers.ANSWER_DETAIL)
    assert payload["result"]["fields"]["pass_probability"]["nullable"] is True
    assert "nullable" not in payload["result"]["fields"]["label"]
    assert list(payload["types"]) == list(config.ANSWER_TYPES)
    for name, spec in llm_answers.answer_specs().items():
        entry = payload["types"][name]
        assert entry == spec.as_dict()
        assert entry["answer_schema"] == spec.model.model_json_schema()
        assert entry["result"] == ("detail.answer" if name in config.TYPED_ANSWER_TYPES
                                   else "detail.confidence (the 1-10 shape)")
        if name in config.TYPED_ANSWER_TYPES:
            assert entry["aggregate"] == config.TYPED_ANSWER_AGGREGATE
        else:
            assert entry["aggregate"] == {"by_hint": config.RATING_AGGREGATE_POINTER}
    assert payload["types"]["yesno"]["answer_schema"]["properties"]["pass"]["anyOf"][0]["type"] == "array"
    assert payload["types"]["yesno"]["defaults"] == {"pass": ["yes"]}
    json.dumps(payload)                                   # JSON-serialisable as served


def test_max_labels_is_read_at_call_time(monkeypatch):
    monkeypatch.setattr(config, "ANSWER_MAX_LABELS", 7)
    assert llm_answers.answer_types_payload()["caps"]["max_labels"] == 7


# ===========================================================================
# The llm layer: call kinds and bodies, the reasoned validator, number codes
# through call_readout, the prompts
# ===========================================================================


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
LLM_REGISTRY = {
    "default": "lp",
    "models": {
        "lp": _model_entry("lp", confidence={"method": "logprobs"}, fast=QUICK),
        "np": _model_entry("np", confidence={"method": "sampling", "sampling": {"n": 3}}),
        "st": _model_entry("st", fast={**QUICK, "max_unseen_mass": 0.05}),
    },
}


@pytest.fixture
def registry():
    reg = parse_registry(LLM_REGISTRY, env={})
    previous = llm_models.use_registry(reg)
    yield reg
    llm_models.use_registry(previous)


@pytest.fixture
def checked_in():
    reg = load_registry()
    previous = llm_models.use_registry(reg)
    yield reg
    llm_models.use_registry(previous)


class _Script:
    """A scripted ``_send`` (the transport under ``_post``, so the model's
    limit and the call kind stay real): ``make(prompt)`` per call."""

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


# ── bodies and call kinds ─────────────────────────────────────────────────


@pytest.mark.parametrize("model_id", ["lp", "np"])
def test_an_answer_body_spends_the_score_budget_and_asks_for_no_confidence(registry, model_id):
    spec = registry.get(model_id)
    messages = [{"role": "user", "content": "x"}]
    answer = spec.body(messages, "answer")
    score = spec.body(messages, "score")
    assert answer["max_tokens"] == spec.max_tokens["score"] == score["max_tokens"]
    assert answer["response_format"] == {"type": "json_object"}
    for key in ("logprobs", "top_logprobs", "n"):
        assert key not in answer
    assert ("logprobs" in score) if model_id == "lp" else (score["n"] == 3)
    assert llm_models.BODY_BUDGET_KIND == {"answer": "score"}
    assert "answer" not in llm_models.TOKEN_KINDS        # no budget of its own in models.yaml


@pytest.mark.parametrize("model_id", ["lp", "np"])
def test_an_answer_call_holds_one_slot_and_is_never_measured(registry, monkeypatch, model_id):
    spec = registry.get(model_id)
    spec.limit.reset_peak()
    answer = _resolved(UTILITY)
    script = _Script(lambda p: _json_reply({"answer": "Permit", "confidence": 70, "reason": "a stamp"}))
    monkeypatch.setattr(llm_client, "_send", script)
    result = asyncio.run(llm_client.call_model(
        spec.body([{"role": "user", "content": "q"}], "answer"), label="answer/q",
        validator=typed_validator("q", answer, True), model=spec))
    assert len(script.calls) == 1 and spec.limit.peak == 1
    assert result == {"score": config.SCORE_LO, "verdict": "FAIL", "confidence": 70, "reason": "a stamp",
                      "stated_defaulted": False, "label": "permit", "index": 1}
    assert llm_client.call_kind("answer/q") == "answer"
    assert {"answer", "escalate_answer"} <= set(llm_client.CALL_KINDS)
    assert not {"answer", "escalate_answer"} & llm_client._SCORING_KINDS


def test_an_unknown_label_is_retried_then_unparsed(registry, monkeypatch):
    spec = registry.get("st")
    script = _Script(lambda p: _json_reply({"answer": "invoice", "confidence": 90, "reason": "r"}))
    monkeypatch.setattr(llm_client, "_send", script)
    with pytest.raises(llm_client.AnswerUnparsed):
        asyncio.run(llm_client.call_model(
            spec.body([{"role": "user", "content": "q"}], "answer"), label="escalate_answer/q",
            validator=typed_validator("q", _resolved(UTILITY), True), model=spec))
    assert len(script.calls) == config.MAX_LLM_RETRIES


# ── the reasoned validator ────────────────────────────────────────────────


@pytest.mark.parametrize("written, label", [
    ("utility bill", "utility bill"), ("Utility  Bill", "utility bill"), ('"permit"', "permit"),
    ("[other]", "other"), (" OTHER.", "other"), ("'permit':", "permit"),
])
def test_the_typed_validator_matches_by_label_key(written, label):
    parsed = typed_validator("q", _resolved(UTILITY), True)({"answer": written, "confidence": 80, "reason": "r"})
    assert parsed["label"] == label
    assert parsed["verdict"] == ("PASS" if label == "utility bill" else "FAIL")


def test_the_typed_validator_reads_json_scalars_as_label_text():
    numbers = _resolved({"type": "levels", "levels": ["1", "2", "3", "2.5"], "pass": ["3"]})
    validate = typed_validator("q", numbers, True)
    assert validate({"answer": 3, "confidence": 60})["label"] == "3"
    assert validate({"answer": 3.0, "confidence": 60})["label"] == "3"
    assert validate({"answer": 2.5, "confidence": 60})["label"] == "2.5"
    assert validate({"answer": "3", "confidence": 60})["verdict"] == "PASS"
    yes = typed_validator("q", _resolved(YESNO), True)
    assert yes({"answer": True})["label"] == "yes" and yes({"answer": False})["label"] == "no"
    assert yes({"answer": "YES"})["verdict"] == "PASS"
    choice = typed_validator("q", _resolved({"type": "choice", "labels": ["true", "false"], "pass": ["true"]}),
                             True)
    for bad in ({"answer": True}, {"answer": None}, {"answer": ["true"]}, {"answer": {"x": 1}},
                {"answer": float("nan")}, {"no": "answer"}, ["answer"], {"answer": "maybe"}):
        with pytest.raises(ValueError):
            choice(bad)


def test_the_typed_validator_confidence_and_judgement():
    validate = typed_validator("q", _resolved(UTILITY), True)
    defaulted = validate({"answer": "permit"})
    assert defaulted["confidence"] == 50 and defaulted["stated_defaulted"] is True
    assert defaulted["reason"] == ""
    clamped = validate({"answer": "permit", "confidence": 140, "reason": 7})
    assert clamped["confidence"] == 100 and clamped["reason"] == "7"
    unjudged = typed_validator("q", _resolved({**UTILITY, "pass": None}, judged=False), False)
    out = unjudged({"answer": "other", "confidence": 65})
    assert (out["score"], out["verdict"], out["label"], out["index"]) == (None, None, "other", 2)
    # A judged answer validated as unjudged (score: false) reports no judgement either.
    assert typed_validator("q", _resolved(UTILITY), False)({"answer": "permit"})["verdict"] is None


# ── call_readout with number codes ─────────────────────────────────────────


def _codes_reply(*positions: list[tuple[str, float]]) -> dict:
    """A greedy readout over several positions: each ``[(token, p)]``, the
    first one written."""
    content = [{"token": top[0][0], "logprob": math.log(top[0][1]),
                "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in top]}
               for top in positions]
    return {"choices": [{"message": {"content": "".join(e["token"] for e in content)},
                         "finish_reason": "stop", "logprobs": {"content": content}}],
            "usage": {"prompt_tokens": 900, "completion_tokens": len(content)}}


def test_a_codes_readout_is_read_digit_by_digit(registry, monkeypatch):
    spec = registry.get("lp")
    answer = _resolved(_choice(60, pass_=["label 27"]))
    scheme = readout_scheme(answer, spec.fast)
    assert (scheme.kind, scheme.code_lo, scheme.code_hi, scheme.max_tokens) == ("codes", 10, 69, 3)
    script = _Script(lambda p: _codes_reply([("3", 0.995), ("2", 0.003), ("4", 0.002)],
                                            [("7", 0.99), ("6", 0.01)]))
    monkeypatch.setattr(llm_client, "_send", script)
    prompt = spec.fast_body([{"role": "user", "content": "x"}], max_tokens=scheme.max_tokens)
    readout = asyncio.run(llm_client.call_readout(prompt, labels=scheme.symbols, label="fast/q", model=spec,
                                                  codes=(scheme.code_lo, scheme.code_hi)))
    assert len(script.calls) == 1 and script.calls[0]["max_tokens"] == 3
    assert readout.sampled == "37" and readout.best() == "37" and readout.tokens == 2
    rated = rate_typed(readout, scheme, answer, judged=True)
    assert rated["label"] == "label 27" and rated["verdict"] == "PASS"


def test_a_torn_codes_readout_is_the_codes_cap(registry, monkeypatch):
    spec = registry.get("lp")
    answer = _resolved(_choice(60))
    scheme = readout_scheme(answer, spec.fast)
    script = _Script(lambda p: _codes_reply([("2", 0.6), ("5", 0.35), ("3", 0.05)], [("3", 1.0)]))
    monkeypatch.setattr(llm_client, "_send", script)
    before = llm_client.readout_incomplete.labels(model="lp", kind="fast", reason="cap")._value.get()
    with pytest.raises(llm_client.ReadoutCapped) as info:
        asyncio.run(llm_client.call_readout({"messages": []}, labels=scheme.symbols, label="fast/q", model=spec,
                                            codes=(scheme.code_lo, scheme.code_hi)))
    summary = info.value.summary
    assert summary.startswith("probability cap reached: the number answer (60 labels, over this model's "
                              "one-token label_cap 19) was not settled — 0.4 went to number groups the model "
                              "did not write and up to 0.0 to numbers not listed (fast.max_unseen_mass 0.02)")
    assert summary.endswith("; " + config.CODES_CAP_KNOBS) and len(script.calls) == 1
    assert llm_client.readout_incomplete.labels(model="lp", kind="fast", reason="cap")._value.get() == before + 1


def test_a_codes_readout_needs_the_codes_as_labels(registry, monkeypatch):
    monkeypatch.setattr(llm_client, "_send", _Script(lambda p: pytest.fail("posted")))
    with pytest.raises(ValueError, match="codes 10-12 as strings"):
        asyncio.run(llm_client.call_readout({}, labels=("A", "B", "C"), label="fast/q",
                                            model=registry.get("lp"), codes=(10, 12)))


def test_a_letters_readout_still_reads_one_token(registry, monkeypatch):
    spec = registry.get("lp")
    answer = _resolved(UTILITY)
    scheme = readout_scheme(answer, spec.fast)
    monkeypatch.setattr(llm_client, "_send", _Script(lambda p: _codes_reply([("B", 0.97), ("A", 0.03)])))
    readout = asyncio.run(llm_client.call_readout({}, labels=scheme.symbols, label="fast/q", model=spec))
    assert readout.best() == "B" and isinstance(readout, llm_client.OptionReadout)


# ── the prompts ────────────────────────────────────────────────────────────


def _hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


P_YESNO = {"type": "yesno", "yes_means": "a utility's logo is on the page"}
P_CHOICE = {"type": "choice", "labels": ["utility bill", "permit",
                                         {"label": "other", "means": "another utility, or no issuer is shown"}],
            "pass": ["utility bill"]}
P_LEVELS = {"type": "levels", "levels": ["unreadable", "poor", "ok", "sharp"], "pass": ["ok", "sharp"]}
P_GRADES = {"type": "levels", "levels": list("GFEDCBA"), "pass": ["A", "B", "C"]}
P_MANY = {"type": "choice", "labels": [f"utility {i}" for i in range(60)], "pass": ["utility 0"]}
IMG = ("ZmFrZQ==", "What kind of document is this page?")
PDF = ("ZmFrZQ==", "Which utility issued this bill?", "auto", "PG&E Total due $5")

# sha256 of json.dumps(build_llm_prompt(..., answer=<resolved>), sort_keys=True,
# ensure_ascii=False) on the checked-in models.yaml, pinned when phase 3 added
# the typed prompts. The wording is config.py § Prompt wording, "Typed answers"
# (TYPED_* / FAST_TYPED_*) and llm/prompts.py ANSWER_SCAFFOLD; regenerate on
# purpose, and say so.
TYPED_GOLDEN = [
    ("muse-glimmer", IMG, {}, P_YESNO, "3d397928015931f39e5b84b6b7bc619c96b43ba6415702cc83c95091ba5203c9"),
    ("muse-glimmer", PDF, {"document_kind": "pdf"}, P_CHOICE,
     "c0a4072fb449856deae281c7eced4e0532c03be0a4bbb64a441ccf31fdc67ac4"),
    ("muse-glimmer", IMG, {}, P_LEVELS, "f41fb22f5c88331df3111aefd6973a4abfeb18b24ac99577de49e08a5883f6e8"),
    ("qwen3.8-solo", IMG, {}, P_YESNO, "8a8ce48e212e0e95be45ab7ed4189e15d7b0553078c7f1004be21e3983bcfffa"),
    ("qwen3.8-solo", PDF, {"document_kind": "pdf"}, P_CHOICE,
     "0e19fa2804a066c2d1320bef7751bc3babbd96bf9f09912f9bc38aa8a5c901b3"),
    ("qwen3.8-solo", IMG, {}, P_LEVELS, "8309434e4c01f565a9b11efb54b2a6f0594fbc7c5c3deab9a35f8732b9b0dd82"),
    # A text-only entry on a page with an image: SCORING_TYPED_TEXT_ONLY_SENTENCE.
    ("qwen3.5-4b", PDF, {"document_kind": "pdf"}, P_CHOICE,
     "100a77e03586c24d99d850d7959a70eeeb0cdd32da0807c4f3d270a5e0fd4f2a"),
]
# The fast typed readouts: letters, digits (a label is a letter) and number
# codes (over label_cap), and the text-only fast sentence.
TYPED_FAST_GOLDEN = [
    ("qwen3.8-solo", PDF, {"document_kind": "pdf"}, P_CHOICE, "letters",
     "8b79595a37b75daad21977eec9de37acad651cc3d8d5265d21a4ab8849a399c2"),
    ("qwen3.8-solo", IMG, {}, P_YESNO, "letters", "0c40dfcaafe3d8147ed69dbc8c928bd9c73853cfe52c65039b0dffc9c5a9b150"),
    ("qwen3.8-solo", IMG, {}, P_GRADES, "digits", "ad78dfc2baf7a7cdead607617871b8375213b93c55bd4f21780f65f3e045d5c4"),
    ("qwen3.8-solo", IMG, {}, P_MANY, "codes", "520e171d50207c4c9b6429141ed583d2d64d0f85dd1e8ca35fcfc109c8ede860"),
    ("qwen3.5-4b", PDF, {"document_kind": "pdf"}, P_LEVELS, "letters",
     "ad8f672e098050c6e9077fa6efa485bff3e9ac071f50f1700738fe4574a7a585"),
]


@pytest.mark.parametrize("model_id, args, kwargs, answer, digest", TYPED_GOLDEN)
def test_the_reasoned_typed_prompt_is_pinned(checked_in, model_id, args, kwargs, answer, digest):
    prompt = build_llm_prompt(*args, **kwargs, model=checked_in.get(model_id), answer=_resolved(answer))
    assert _hash(prompt) == digest


@pytest.mark.parametrize("model_id, args, kwargs, answer, kind, digest", TYPED_FAST_GOLDEN)
def test_the_fast_typed_prompt_is_pinned(checked_in, model_id, args, kwargs, answer, kind, digest):
    spec = checked_in.get(model_id)
    resolved = _resolved(answer)
    scheme = readout_scheme(resolved, spec.fast)
    assert scheme.kind == kind
    prompt = build_llm_prompt(*args, **kwargs, model=spec, style="fast", answer=resolved, scheme=scheme)
    assert _hash(prompt) == digest
    assert prompt["max_tokens"] == scheme.max_tokens


def _text(prompt: dict) -> str:
    return prompt["messages"][1]["content"][-1]["text"]


def test_a_rating_answer_is_the_rating_prompt_byte_for_byte(checked_in):
    for model_id in ("muse-glimmer", "qwen3.8-solo", "qwen3.5-4b"):
        spec = checked_in.get(model_id)
        for answer in (None, {"type": "rating"}):
            assert build_llm_prompt(*PDF, document_kind="pdf", model=spec, answer=answer) == \
                build_llm_prompt(*PDF, document_kind="pdf", model=spec)
        if spec.fast is not None:
            assert build_llm_prompt(*PDF, document_kind="pdf", model=spec, style="fast",
                                    answer={"type": "rating"}) == \
                build_llm_prompt(*PDF, document_kind="pdf", model=spec, style="fast")


@pytest.mark.parametrize("style", ["reasoned", "fast"])
def test_the_typed_prompt_shares_the_page_prefix(checked_in, style):
    spec = checked_in.get("qwen3.8-solo")
    answer = _resolved(P_CHOICE)
    scheme = readout_scheme(answer, spec.fast) if style == "fast" else None
    rating = build_llm_prompt(*PDF, document_kind="pdf", model=spec, style=style)
    typed = build_llm_prompt(*PDF, document_kind="pdf", model=spec, style=style, answer=answer, scheme=scheme)
    assert typed["messages"][0] == rating["messages"][0]                       # the system prompt
    assert typed["messages"][1]["content"][0] == rating["messages"][1]["content"][0]   # the image
    prefix = _text(rating).split("\n\n")[:2]                                   # context + text block
    assert _text(typed).startswith("\n\n".join(prefix))
    assert "DOCUMENT TEXT" in "\n\n".join(prefix)
    text = _text(typed)
    assert text.index("CRITERION:") < text.index(config.TYPED_HEADINGS["choice"])
    if style == "reasoned":
        assert text.endswith(json.dumps(ANSWER_SCAFFOLD, indent=2))
        assert '  - "other" — another utility, or no issuer is shown' in text
        assert list(ANSWER_SCAFFOLD) == ["answer", "confidence", "reason"]
    else:
        assert text.endswith(config.FAST_TYPED_INSTRUCTION["letters"])
        assert "  C = other — another utility, or no issuer is shown" in text


def test_strip_markers_leave_a_fast_typed_prompt_only(checked_in):
    spec = checked_in.get("qwen3.8-solo")
    answer = _resolved({"type": "choice", "labels": ["<|think_low|>PG&E", {"label": "SCE",
                                                                          "means": "a <|think_on|>stamp"}],
                        "pass": ["<|think_low|>PG&E"]})
    fast = _text(build_llm_prompt(*IMG, model=spec, style="fast", answer=answer,
                                  scheme=readout_scheme(answer, spec.fast)))
    assert "<|think" not in fast and "  A = PG&E" in fast and "  B = SCE — a stamp" in fast
    reasoned = _text(build_llm_prompt(*IMG, model=spec, answer=answer))
    assert "<|think_low|>PG&E" in reasoned and "<|think_on|>" in reasoned
    yes = _resolved({"type": "yesno", "yes_means": "<|think_high|>signed", "no_means": "blank<|think_on|>"})
    text = _text(build_llm_prompt(*IMG, model=spec, style="fast", answer=yes, scheme=readout_scheme(yes, spec.fast)))
    assert "  A = yes — signed" in text and "  B = no — blank" in text and "<|think" not in text


def test_a_codes_prompt_and_its_system_line(checked_in):
    spec = checked_in.get("qwen3.8-solo")
    answer = _resolved(P_MANY)
    prompt = build_llm_prompt(*IMG, model=spec, style="fast", answer=answer, scheme=readout_scheme(answer, spec.fast))
    assert prompt["messages"][0]["content"].endswith(config.FAST_CODES_SYSTEM_LINE)
    text = _text(prompt)
    assert "  10 = utility 0" in text and "  69 = utility 59" in text
    assert text.endswith(config.FAST_TYPED_INSTRUCTION["codes"])


def test_the_typed_prompt_refusals(checked_in):
    from llm.prompts import ReferenceExample

    spec = checked_in.get("qwen3.8-solo")
    example = ReferenceExample("x", "PASS", 9, "", "ZmFrZQ==")
    with pytest.raises(ValueError, match="never reference-guided"):
        build_llm_prompt(*IMG, model=spec, answer=_resolved(P_YESNO), references=[example])
    with pytest.raises(ValueError, match="needs its readout scheme"):
        build_llm_prompt(*IMG, model=spec, style="fast", answer=_resolved(P_YESNO))
    with pytest.raises(ValueError, match="no fast block"):
        build_llm_prompt(*IMG, model=checked_in.get("muse-glimmer"), style="fast", answer=_resolved(P_YESNO),
                         scheme=readout_scheme(_resolved(P_YESNO), spec.fast))


# ===========================================================================
# The request (api/): the field, its rules, resolve(judged), identity, the
# readout scheme at submit, the payload round trip
# ===========================================================================

from api import schemas as api_schemas  # noqa: E402 — the module whose ANSWER_MAX_LABELS a test patches
from api.criterion_options import default_aggregate, identity  # noqa: E402
from api.schemas import AssessRequest, CriterionInput, check_model_rules, validation_message  # noqa: E402

TXT_DOC = {"type": "text", "data": "Total due $5"}


def _request_error(*criteria, **request) -> str:
    """The 400 a request with ``criteria`` gets (``validation_message``)."""
    with pytest.raises(ValidationError) as info:
        AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": list(criteria), **request})
    return validation_message(info.value)


def _c(name="q", score=True, **options) -> dict:
    return {"name": name, "score": score, "options": options}


def _choice_answer(labels, pass_=None) -> dict:
    out = {"type": "choice", "labels": labels}
    if pass_ is not None:
        out["pass"] = pass_
    return out


A = "options.answer: "
_LABELS = ["utility bill", "permit"]

REQUEST_400 = [
    # The shape checks, through the whole request: pydantic's location + config's sentence.
    (_c(answer="yes"), A + config.ANSWER_SHAPE.format(got="'yes'")),
    (_c(answer={"type": "maybe"}), A + config.ANSWER_TYPE_UNKNOWN.format(got="maybe")),
    (_c(answer={"type": "yesno", "labels": ["a", "b"]}),
     A + config.ANSWER_LIST_KEY.format(key="labels", type="yesno", hint=config.ANSWER_LIST_KEY_HINTS["yesno"])),
    (_c(answer={"type": "choice", "labels": ["a", 3], "pass": ["a"]}),
     A + config.ANSWER_LABEL_SHAPE.format(key="labels", i=1, got="3")),
    (_c(answer=_choice_answer(["a", "  "], ["a"])),
     A + config.ANSWER_LABEL_BLANK.format(key="labels", i=1, max=config.ANSWER_LABEL_MAX_CHARS)),
    (_c(answer=_choice_answer(["a", "()"], ["a"])),
     A + config.ANSWER_LABEL_BLANK.format(key="labels", i=1, max=config.ANSWER_LABEL_MAX_CHARS)),
    (_c(answer=_choice_answer(["...", "a"], ["a"])),
     A + config.ANSWER_LABEL_BLANK.format(key="labels", i=0, max=config.ANSWER_LABEL_MAX_CHARS)),
    (_c(answer=_choice_answer(["a", "x" * 101], ["a"])),
     A + config.ANSWER_LABEL_TOO_LONG.format(key="labels", i=1, n=101, max=config.ANSWER_LABEL_MAX_CHARS)),
    (_c(answer=_choice_answer(["PG&E\nB = SCE", "SDG&E"], ["SDG&E"])),
     A + config.ANSWER_TEXT_CONTROL.format(where="labels[0]", code=10)),
    (_c(answer=_choice_answer([{"label": "a", "means": "one\ttwo"}, "b"], ["a"])),
     A + config.ANSWER_TEXT_CONTROL.format(where="labels[0].means", code=9)),
    (_c(answer={"type": "yesno", "no_means": "gas\nor water"}),
     A + config.ANSWER_TEXT_CONTROL.format(where="no_means", code=10)),
    (_c(answer={"type": "yesno", "yes_means": "x" * 501}),
     A + config.ANSWER_MEANS_TOO_LONG.format(where="yes_means", n=501, max=config.ANSWER_MEANS_MAX_CHARS)),
    (_c(answer=_choice_answer(["a"], ["a"])), A + config.ANSWER_TOO_FEW_LABELS.format(key="labels", min=2, n=1)),
    (_c(answer=_choice_answer([{"label": f"l{i}", "means": "m" * 500} for i in range(25)], ["l0"])),
     A + config.ANSWER_LIST_TOO_LONG.format(n=25 * 2 + 15 * 1 + 25 * 500, max=config.ANSWER_LIST_MAX_CHARS)),
    (_c(answer=_choice_answer(["(A)", "a"], ["a"])),
     A + config.ANSWER_LABELS_DUPLICATE.format(key="labels", a="(A)", b="a")),
    (_c(answer=_choice_answer(["utility  bill", "Utility bill"], ["utility bill"])),
     A + config.ANSWER_LABELS_DUPLICATE.format(key="labels", a="utility  bill", b="Utility bill")),
    (_c(answer=_choice_answer(_LABELS, ["invoice"])), A + config.ANSWER_PASS_UNKNOWN.format(name="invoice")),
    (_c(answer=_choice_answer(["ok", "bad"], ["ok", "OK"])), A + config.ANSWER_PASS_DUPLICATE.format(a="ok", b="OK")),
    (_c(answer=_choice_answer(_LABELS, _LABELS)), A + config.ANSWER_PASS_ALL),
    (_c(answer={"type": "yesno", "pass": ["yes", "no"]}), A + config.ANSWER_PASS_ALL),
    # The LLMOptions model validator ("options: …").
    (_c(hint="quality", answer={"type": "yesno"}),
     "options: " + config.ANSWER_HINT_REFUSED.format(hint="quality", type="yesno")),
    (_c(hint="presence", answer=_choice_answer(_LABELS, ["permit"])),
     "options: " + config.ANSWER_HINT_REFUSED.format(hint="presence", type="choice")),
    (_c(boxes=True, answer=_choice_answer(_LABELS, ["permit"])),
     "options: " + config.ANSWER_BOXES_REFUSED.format(type="choice")),
    (_c(boxes=True, answer={"type": "levels", "levels": ["low", "high"], "pass": ["high"]}),
     "options: " + config.ANSWER_BOXES_REFUSED.format(type="levels")),
    # CriterionInput (the raise site adds the location).
    ({"name": "q", "type": "text", "options": {"answer": {"type": "yesno"}}},
     A + config.ANSWER_REFUSED_BY_TYPE["text"]),
    ({"name": "q", "type": "detector", "options": {"answer": {"type": "yesno"}}},
     A + config.ANSWER_REFUSED_BY_TYPE["detector"]),
    ({"name": "sharpness", "type": "cv", "options": {"answer": {"type": "yesno"}}},
     A + config.ANSWER_REFUSED_BY_TYPE["cv"]),
    (_c(reference={}, answer={"type": "yesno"}),
     "options.reference: " + config.ANSWER_NOT_GUIDED.format(type="yesno", name="q")),
    (_c(answer=_choice_answer(_LABELS)), A + config.ANSWER_PASS_REQUIRED.format(name="q", type="choice")),
    (_c(answer={"type": "levels", "levels": ["low", "high"]}),
     A + config.ANSWER_PASS_REQUIRED.format(name="q", type="levels")),
    (_c(score=False, answer=_choice_answer(_LABELS, ["permit"])),
     A + config.ANSWER_PASS_WITH_SCORE_FALSE.format(name="q")),
    (_c(score=False, answer={"type": "yesno", "pass": ["no"]}),
     A + config.ANSWER_PASS_WITH_SCORE_FALSE.format(name="q")),
    # An empty pass: judged, "nothing could PASS"; under score: false, "drop pass".
    (_c(answer=_choice_answer(_LABELS, [])), A + config.ANSWER_PASS_EMPTY.format(name="q")),
    (_c(score=False, answer=_choice_answer(_LABELS, [])), A + config.ANSWER_PASS_WITH_SCORE_FALSE.format(name="q")),
    (_c(score=False, aggregate="any", answer=_choice_answer(_LABELS)),
     "options.aggregate: " + config.ANSWER_UNJUDGED_CHOICE_MEAN_ONLY.format(name="q")),
    (_c(score=False, aggregate={"documents": "worst"}, answer=_choice_answer(_LABELS)),
     "options.aggregate: " + config.ANSWER_UNJUDGED_CHOICE_MEAN_ONLY.format(name="q")),
    (_c(answer=_choice_answer(_LABELS, ["permit"]), aggregate="sum"), "aggregate 'sum' adds text hit counts"),
    # A caller's "pass_" is an unknown key, never the field's name.
    (_c(answer={"type": "choice", "labels": _LABELS, "pass_": ["permit"]}),
     A + config.ANSWER_UNKNOWN_KEY.format(key="pass_", type="choice", fields="type, labels, pass")),
]


@pytest.mark.parametrize("criterion, fragment", REQUEST_400)
def test_every_request_400_reads_as_its_config_sentence(checked_in, criterion, fragment):
    message = _request_error(criterion)
    assert fragment in message, message
    # Never pydantic's union-branch tag, never a doubled location.
    for tag in config.ANSWER_TYPES:
        assert f"options.answer.{tag}" not in message, message
    assert "options.answer: options." not in message and "answer: answer: " not in message, message


def test_too_many_labels_reads_the_patched_cap_at_call_time(checked_in, monkeypatch):
    monkeypatch.setattr(api_schemas, "ANSWER_MAX_LABELS", 5)
    labels = [f"l{i}" for i in range(6)]
    assert A + config.ANSWER_TOO_MANY_LABELS.format(name="q", n=6, max=5) in _request_error(
        _c(answer=_choice_answer(labels, ["l0"])))
    AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _c(answer=_choice_answer(labels[:5], ["l0"]))]})


def test_what_the_request_accepts(checked_in):
    ok = AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _c("hint auto", hint="auto", answer={"type": "yesno"}),
        _c("yesno boxes", boxes=True, answer={"type": "yesno", "pass": ["no"]}),
        _c("unjudged yesno boxes", score=False, boxes=True, aggregate="any", answer={"type": "yesno"}),
        _c("unjudged levels", score=False, aggregate={"pages": "any", "documents": "worst"},
           answer={"type": "levels", "levels": ["low", "mid", "high"]}),
        # score: false with no geometry: a typed answer reports its label.
        _c("unjudged choice", score=False, answer=_choice_answer(_LABELS)),
        _c("unjudged mean", score=False, aggregate="mean", answer=_choice_answer(_LABELS)),
        {"name": "depends", "depends_on": "hint auto", "options": {"answer": _choice_answer(_LABELS, ["permit"])}},
        _c("label item", answer=_choice_answer([{"label": "x"}, {"label": "y", "means": None}], ["x"])),
        _c("null fields", answer={"type": "yesno", "yes_means": None, "no_means": None, "pass": None}),
    ]})
    assert [c.reports_answer() for c in ok.criteria] == [True] * 9
    assert not any(c.guided_by_llm() for c in ok.criteria)
    # The geometry rule still refuses a rating criterion with nothing to report.
    assert "give it a typed options.answer" in _request_error(_c(score=False))


def test_a_text_only_request_takes_an_unjudged_typed_answer(checked_in):
    from api.assess import _check_documents, _Upload

    text = [_Upload(raw=b"Total due $5", filename="t.txt", declared=None)]
    req = AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _c("kind", score=False, answer=_choice_answer(_LABELS))]})
    _check_documents(req, text)                          # a label needs no page image
    blind = AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _c("where", score=False, boxes=True, hint="presence")]})
    with pytest.raises(Exception, match="need a page image to locate on"):
        _check_documents(blind, text)


ROUND_TRIP = [
    {"name": "judged yesno", "options": {"answer": {"type": "yesno"}}},
    {"name": "unjudged yesno", "score": False, "options": {"answer": {"type": "yesno", "no_means": " gas  bill "}}},
    {"name": "choice", "options": {"answer": {"type": "choice", "labels": [
        " PG&E", {"label": "SCE", "means": "  Southern  California Edison "}, {"label": "other"}],
        "pass": ["sce", "pg&e"]}}},
    {"name": "levels band", "options": {"answer": {"type": "levels", "levels": ["poor", "ok", "good", "great"],
                                                    "pass": ["ok", "good"]}}},
    {"name": "rating", "options": {"answer": {"type": "rating"}}},
    {"name": "unset", "options": {}},
]


def test_typed_criteria_round_trip_through_the_payload(checked_in):
    from jobs.payloads import SubmittedDocument, build_assess_payload

    req = AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": ROUND_TRIP})
    payload = build_assess_payload(req, [SubmittedDocument(b"x", "t.txt", None, "txt", 1)])
    dumped = json.loads(json.dumps(payload["criteria"]))
    again = [CriterionInput.model_validate(c) for c in dumped]
    assert [c.resolved_options() for c in again] == [c.resolved_options() for c in req.criteria]
    assert [c.model_dump() for c in again] == payload["criteria"]
    # The alias is the dumped key; null everywhere it was not sent.
    assert dumped[2]["options"]["answer"]["pass"] == ["sce", "pg&e"] and "pass_" not in json.dumps(dumped)
    assert [c["options"]["answer"] for c in dumped][4:] == [{"type": "rating"}, None]
    assert all("answer" in c["options"] for c in dumped)
    # options_used.answer is itself a valid input, resolving to itself (a
    # legacy job's rebuild re-validates options_used).
    for c in again:
        used = c.resolved_options()
        if "answer" not in used:
            continue
        rebuilt = CriterionInput.model_validate({"name": c.name, "score": c.score,
                                                 "options": {"answer": used["answer"]}})
        assert rebuilt.resolved_options()["answer"] == used["answer"]
        assert rebuilt.resolved_options()["aggregate"] == used["aggregate"]


def test_resolve_fills_in_the_canonical_answer_and_its_aggregate(checked_in):
    by_name = {c.name: c for c in AssessRequest.model_validate(
        {"documents": [TXT_DOC], "criteria": ROUND_TRIP}).criteria}
    judged = by_name["judged yesno"].resolved_options()
    assert judged["answer"] == {"type": "yesno", "yes_means": None, "no_means": None, "pass": ["yes"]}
    assert judged["aggregate"] == config.TYPED_ANSWER_AGGREGATE["judged"]
    unjudged = by_name["unjudged yesno"].resolved_options()
    assert unjudged["answer"] == {"type": "yesno", "yes_means": None, "no_means": "gas bill", "pass": None}
    assert unjudged["aggregate"] == config.TYPED_ANSWER_AGGREGATE["unjudged"]
    choice = by_name["choice"].resolved_options()["answer"]
    assert choice == {"type": "choice", "labels": [
        {"label": "PG&E", "means": None}, {"label": "SCE", "means": "Southern California Edison"},
        {"label": "other", "means": None}], "pass": ["PG&E", "SCE"]}                    # label order
    # The model keeps what was sent (a dump re-validates; resolve() fills in).
    assert by_name["judged yesno"].options.answer.pass_ is None
    assert by_name["rating"].resolved_options()["answer"] == {"type": "rating"}
    assert by_name["rating"].resolved_options()["aggregate"] == default_aggregate("llm", "auto")
    assert "answer" not in by_name["unset"].resolved_options()
    assert "answer" not in CriterionInput.model_validate({"name": "x"}).resolved_options()


def _identity(options: dict, score: bool = True) -> dict:
    return identity(CriterionInput.model_validate({"name": "q", "score": score, "options": options})
                    .resolved_options())


def test_identity_compares_the_canonical_answer(checked_in):
    assert _identity({"answer": {"type": "rating"}}) == _identity({})
    assert _identity({"answer": _choice_answer([" PG&E", "SCE"], ["SCE"])}) == \
        _identity({"answer": _choice_answer(["PG&E", "SCE"], ["sce"])})
    assert _identity({"answer": _choice_answer(["PG&E", "SCE"], ["SCE"])}) == \
        _identity({"answer": _choice_answer([{"label": "PG&E"}, {"label": "SCE", "means": None}], ["SCE"])})
    assert _identity({"answer": {"type": "yesno", "pass": ["yes"]}}) == _identity({"answer": {"type": "yesno"}})
    assert _identity({"answer": _choice_answer(["a", "b", "c"], ["b", "a"])}) == \
        _identity({"answer": _choice_answer(["a", "b", "c"], ["a", "b"])})
    # A different pass, or a typed answer against the rating, is another question.
    assert _identity({"answer": _choice_answer(["a", "b", "c"], ["a"])}) != \
        _identity({"answer": _choice_answer(["a", "b", "c"], ["b"])})
    assert _identity({"answer": {"type": "yesno"}}) != _identity({})
    # model / mode stay out of it, as before.
    assert _identity({"model": "qwen3.8-solo", "mode": "fast", "answer": {"type": "yesno"}}) == \
        _identity({"answer": {"type": "yesno"}})


# ── the readout scheme at submit (check_model_rules), and at run time ─────


def _fast_choice(labels, model="qwen3.8-solo", mode="fast", name="q") -> dict:
    return _c(name, model=model, mode=mode, answer=_choice_answer(labels, [labels[-1]]))


@pytest.mark.parametrize("labels, model, fragment", [
    # 11..label_cap labels with a single-letter label: the decided 400 (D11).
    ([f"l{i}" for i in range(11)] + ["A"], "qwen3.8-solo",
     config.ANSWER_READOUT_LETTER_COLLIDES.format(name="q", label="A", model="qwen3.8-solo", n=12)),
    (["A", "B", "7"], "qwen3.8-solo", config.ANSWER_READOUT_DIGIT_COLLIDES.format(name="q", label="7")),
    ([f"l{i}" for i in range(59)] + ["23"], "qwen3.8-solo",
     config.ANSWER_READOUT_CODE_COLLIDES.format(name="q", n=60, model="qwen3.8-solo", cap=52, lo=10, hi=69,
                                                label="23")),
    # "2" is the start of the codes 20-29.
    ([f"l{i}" for i in range(29)] + ["2"], "qwen3.5-4b",
     config.ANSWER_READOUT_CODE_COLLIDES.format(name="q", n=30, model="qwen3.5-4b", cap=19, lo=10, hi=39,
                                                label="2")),
])
@pytest.mark.parametrize("mode", ["fast", "adaptive"])
def test_the_readout_scheme_is_checked_at_submit(checked_in, labels, model, fragment, mode):
    assert fragment in _request_error(_fast_choice(labels, model=model, mode=mode))
    # Reasoned asks for the label TEXT: no readout, no scheme.
    AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [_fast_choice(labels, model=model,
                                                                                    mode="reasoned")]})


def test_the_scale_up_comes_first(checked_in):
    # A single-letter label above label_cap reads codes, not digits (D11).
    AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _fast_choice([f"l{i}" for i in range(59)] + ["X"]),
        _fast_choice([f"l{i}" for i in range(19)] + ["A"], model="qwen3.5-4b", name="small")]})


def test_more_labels_than_the_codes_number_is_a_fast_400(checked_in, monkeypatch):
    monkeypatch.setattr(api_schemas, "ANSWER_MAX_LABELS", 1000)
    labels = [f"l{i}" for i in range(901)]
    assert config.ANSWER_READOUT_TOO_MANY.format(name="q", n=901, max=900) in _request_error(
        _fast_choice(labels, mode="adaptive"))
    AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [_fast_choice(labels, mode="reasoned")]})


# ===========================================================================
# End to end (analysis/): the readout, the reasoned call, adaptive, the box
# gate — a scripted model under the real client
# ===========================================================================

import re  # noqa: E402

import httpx  # noqa: E402

import analysis  # noqa: E402
from analysis.result_specs import with_metric  # noqa: E402
from llm import usage as llm_usage  # noqa: E402
from test_fast_mode import _png, readout_response  # noqa: E402

E2E = {
    "default": "quick",
    "models": {
        "quick": _model_entry("quick", fast=QUICK),                                  # label_cap 19
        "wide": _model_entry("wide", fast={**QUICK, "top_logprobs": 64}),           # label_cap 52
        "picky": _model_entry("picky", fast={**QUICK, "escalate_below": {"choice": 95}}),
        "reasoner": _model_entry("reasoner"),                                        # the escalation model
    },
}
_SYMBOL = re.compile(r"^  (\S+) = (.*?)(?: — .*)?$", re.M)
_LISTED = re.compile(r'^  - (".*?")(?: — .*)?$', re.M)


@pytest.fixture
def e2e(monkeypatch):
    from llm import boxes as llm_boxes

    reg = parse_registry(E2E, env={config.ESCALATION_MODEL_ENV: "reasoner"})
    previous = llm_models.use_registry(reg)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)
    rows: list[dict] = []

    class Store:
        async def record(self, row):
            rows.append(row)

    monkeypatch.setattr(llm_usage, "usage_store", Store())
    yield rows
    llm_models.use_registry(previous)


def _user_of(prompt: dict) -> str:
    content = prompt["messages"][-1]["content"]
    return content if isinstance(content, str) else content[-1]["text"]


def _name_of(prompt: dict) -> str:
    match = re.search(r"CRITERION: (.*)", _user_of(prompt))
    return match.group(1).strip() if match else ""


class Typed:
    """A scripted ``_send`` for typed answers. A readout (logprobs, no
    response_format) gets ``tops[criterion]``: ``{label: p}`` written on the
    prompt's OWN symbols (letters, digits or codes, one position), or a list
    of positions sent as is (``_codes_reply``); a reasoned typed call (the
    typed instruction) ``answers[criterion]`` = (label, confidence, reason),
    else the first listed label; the box ask / verify their JSON; a model id
    in ``fail`` raises on its JSON calls. Records ``(model id, prompt)``."""

    def __init__(self, tops=None, answers=None, fail=()):
        self.tops = tops or {}
        self.answers = answers or {}
        self.fail = set(fail)
        self.calls: list[tuple[str, dict]] = []

    def readouts(self):
        return [(m, p) for m, p in self.calls if p.get("logprobs") is True and "response_format" not in p]

    async def __call__(self, prompt):
        spec = llm_client._target.get()
        self.calls.append((spec.id, prompt))
        name = _name_of(prompt)
        if prompt.get("logprobs") is True and "response_format" not in prompt:
            top = self.tops[name]
            if isinstance(top, list):
                return _codes_reply(*top)
            symbols = {label: symbol for symbol, label in _SYMBOL.findall(_user_of(prompt))}
            return readout_response({symbols.get(label, label): p for label, p in top.items()})
        if spec.id in self.fail:
            raise httpx.ConnectError("connection refused")
        system = prompt["messages"][0]["content"]
        if "You locate features" in system:
            body = {"bbox": [100, 200, 300, 400], "confidence": 90, "reason": "it is there"}
        elif "image crop" in system:
            body = {"score": 9, "reason": "it is there"}
        elif config.TYPED_INSTRUCTION in _user_of(prompt):
            first = json.loads(_LISTED.search(_user_of(prompt)).group(1))
            label, confidence, reason = self.answers.get(name, (first, 80, "I read it."))
            body = {"answer": label, "confidence": confidence, "reason": reason}
        else:
            body = {"score": 8, "verdict": "PASS", "confidence": 80, "reason": "rated"}
        return {"choices": [{"message": {"content": json.dumps(body)}, "finish_reason": "stop"}]}


def _run(criteria, raw=None, **kw) -> dict:
    doc = analysis.load_document_bytes(raw or _png(), "p.png", None, keep_source=True)
    result = asyncio.run(analysis.analyze_document(doc, [CriterionInput.model_validate(c) for c in criteria], **kw))
    return result["assessment"]["per_criterion_scores"]


UTILITY_LABELS = ["utility bill", "permit", {"label": "other", "means": "anything else"}]


def test_a_fast_judged_yesno(e2e, monkeypatch):
    model = Typed(tops={"q": {"yes": 0.9, "no": 0.1}})
    monkeypatch.setattr(llm_client, "_send", model)
    entry = _run([_c(model="quick", mode="fast", answer={"type": "yesno"})])["q"]
    assert (entry["status"], entry["score"], entry["verdict"], entry["confidence"]) == ("ok", 10, "PASS", 90)
    assert entry["reason"] == config.FAST_TYPED_REASON.format(top="'yes' 0.9000, 'no' 0.1000", p=0.9,
                                                              decimals=config.DETAIL_FLOAT_DECIMALS)
    detail = entry["detail"]
    assert list(detail) == ["metric", "value", "model", "image_sent", "text_sent", "answer", "mode"]
    assert detail["value"] == 10 and "hint" not in detail and "confidence" not in detail
    answer = detail["answer"]
    assert tuple(answer) == tuple(llm_answers.ANSWER_DETAIL)
    assert (answer["label"], answer["source"], answer["readout"], answer["pass_probability"]) == (
        "yes", "readout", "letters", 0.9)
    assert entry["options_used"]["answer"]["pass"] == ["yes"]
    assert [(r["kind"], r["label"]) for r in e2e] == [("fast", "fast/q")]
    _, prompt = model.calls[0]
    assert prompt["max_tokens"] == 1 and "  A = yes" in _user_of(prompt)


def test_a_fast_unjudged_choice_reports_its_label(e2e, monkeypatch):
    monkeypatch.setattr(llm_client, "_send", Typed(tops={"q": {"utility bill": 0.15, "permit": 0.8, "other": 0.05}}))
    entry = _run([_c(score=False, model="quick", mode="fast", answer=_choice_answer(UTILITY_LABELS))])["q"]
    assert (entry["score"], entry["verdict"], entry["confidence"]) == (None, None, None)
    # The labels' line is not a judgement: it stays (never FAST_REASON_UNJUDGED).
    assert entry["reason"] == config.FAST_TYPED_REASON_UNJUDGED.format(
        top="'permit' 0.8000, 'utility bill' 0.1500, 'other' 0.0500")
    answer = entry["detail"]["answer"]
    assert (answer["label"], answer["index"], answer["confidence"], answer["pass_probability"]) == (
        "permit", 1, 80, None)
    assert entry["detail"]["value"] is None


def test_fast_levels_with_a_middle_band(e2e, monkeypatch):
    levels = {"type": "levels", "levels": ["poor", "ok", "good", "great"], "pass": ["ok", "good"]}
    monkeypatch.setattr(llm_client, "_send", Typed(tops={
        "band": {"poor": 0.1, "ok": 0.35, "good": 0.3, "great": 0.25},
        "top": {"poor": 0.05, "ok": 0.1, "good": 0.25, "great": 0.6}}))
    entries = _run([_c("band", model="quick", mode="fast", answer=levels),
                    _c("top", model="quick", mode="fast", answer=levels)])
    band, top = entries["band"], entries["top"]
    assert (band["verdict"], band["detail"]["answer"]["label"], band["confidence"]) == ("PASS", "ok", 65)
    # The most probable level is above the band: FAIL, labelled on the FAIL side.
    assert (top["verdict"], top["score"], top["detail"]["answer"]["label"]) == ("FAIL", 1, "great")
    assert top["detail"]["answer"]["pass_probability"] == 0.35 and top["confidence"] == 65


def test_a_reasoned_choice_is_one_answer_call(e2e, monkeypatch):
    model = Typed(answers={"q": ("Permit", 77, "a city stamp")})
    monkeypatch.setattr(llm_client, "_send", model)
    entry = _run([_c(model="quick", answer=_choice_answer(UTILITY_LABELS, ["utility bill"]))])["q"]
    assert (entry["score"], entry["verdict"], entry["confidence"], entry["reason"]) == (1, "FAIL", 77, "a city stamp")
    answer = entry["detail"]["answer"]
    assert (answer["label"], answer["source"], answer["pass_probability"], answer["probabilities"]) == (
        "permit", "stated", 0.0, None)
    assert "mode" not in entry["detail"] and "mode" not in entry["options_used"]
    assert [(r["kind"], r["label"], r["model_id"]) for r in e2e] == [("answer", "answer/q", "quick")]
    _, prompt = model.calls[0]
    assert prompt["response_format"] == {"type": "json_object"}
    assert not {"logprobs", "top_logprobs", "n"} & set(prompt)
    assert _user_of(prompt).endswith(json.dumps(ANSWER_SCAFFOLD, indent=2))


def test_a_codes_readout_over_the_label_cap(e2e, monkeypatch):
    labels = [f"utility {i}" for i in range(25)]                   # quick: label_cap 19 → codes 10-34
    monkeypatch.setattr(llm_client, "_send", Typed(tops={"q": [[("2", 0.995), ("1", 0.003), ("3", 0.002)],
                                                               [("7", 0.99), ("6", 0.01)]]}))
    entry = _run([_c(model="quick", mode="fast", answer=_choice_answer(labels, ["utility 17"]))])["q"]
    answer = entry["detail"]["answer"]
    assert (entry["verdict"], answer["label"], answer["readout"], answer["tokens"]) == (
        "PASS", "utility 17", "codes", 2)
    assert answer["calibrated"] is False


def test_a_torn_codes_readout_fails_the_unit(e2e, monkeypatch):
    labels = [f"utility {i}" for i in range(25)]
    monkeypatch.setattr(llm_client, "_send", Typed(tops={"q": [[("2", 0.6), ("1", 0.38), ("3", 0.02)],
                                                               [("7", 1.0)]]}))
    entry = _run([_c(model="quick", mode="fast", answer=_choice_answer(labels, ["utility 17"]))])["q"]
    assert entry["status"] == "error"
    assert entry["error"].startswith("probability cap reached: the number answer (25 labels, over this "
                                     "model's one-token label_cap 19)")
    assert entry["error"].endswith(config.FAST_UNIT_ERROR_FIX)


def test_the_scheme_is_recomputed_at_run_time(e2e, monkeypatch):
    labels = [f"l{i}" for i in range(29)] + ["23"]
    criterion = CriterionInput.model_validate(_c(model="wide", mode="fast", answer=_choice_answer(labels, ["23"])))
    # Valid at submit on `wide` (label_cap 52: letters); the registry then
    # shrinks its top_logprobs to 20 (label_cap 19: codes 10-39, and "23" is one).
    changed = {**E2E, "models": {**E2E["models"], "wide": _model_entry("wide", fast=QUICK)}}
    llm_models.use_registry(parse_registry(changed, env={config.ESCALATION_MODEL_ENV: "reasoner"}))
    monkeypatch.setattr(llm_client, "_send", Typed(tops={"q": {"23": 1.0}}))
    doc = analysis.load_document_bytes(_png(), "p.png", None, keep_source=True)
    entry = asyncio.run(analysis.analyze_document(doc, [criterion]))["assessment"]["per_criterion_scores"]["q"]
    assert entry["status"] == "error"
    why = config.ANSWER_READOUT_CODE_COLLIDES.format(name="q", n=30, model="wide", cap=19, lo=10, hi=39, label="23")
    assert entry["error"] == config.READOUT_SCHEME_CHANGED.format(model="wide", why=why) + config.FAST_UNIT_ERROR_FIX


# ── the box gate: the final answer, a yesno answered yes ───────────────────


@pytest.mark.parametrize("score, pass_, said, located, verdict", [
    (True, None, "yes", True, "PASS"),
    (True, ["no"], "yes", True, "FAIL"),       # scores 1 — and still locates: it said yes
    (True, ["no"], "no", False, "PASS"),       # scores 10 — and never boxes what it said is absent
    (False, None, "yes", True, None),          # unjudged: locates on yes
    (False, None, "no", False, None),
])
def test_the_typed_box_gate_reads_the_answer(e2e, monkeypatch, score, pass_, said, located, verdict):
    answer = {"type": "yesno", **({"pass": pass_} if pass_ else {})}
    other = "no" if said == "yes" else "yes"
    monkeypatch.setattr(llm_client, "_send", Typed(tops={"q": {said: 0.9, other: 0.1}}))
    entry = _run([_c(score=score, model="quick", mode="fast", boxes=True, answer=answer)])["q"]
    assert entry["verdict"] == verdict
    assert (entry["localization"]["calls"] > 0) is located, entry["localization"]
    assert bool(entry["regions"]) is located


def test_an_escalated_yesno_gates_on_the_escalations_answer(e2e, monkeypatch):
    model = Typed(tops={"q": {"no": 0.55, "yes": 0.45}}, answers={"q": ("yes", 90, "a logo")})
    monkeypatch.setattr(llm_client, "_send", model)
    entry = _run([_c(model="quick", mode="adaptive", boxes=True, answer={"type": "yesno"})])["q"]
    assert entry["detail"]["escalation"]["escalated"] is True
    assert entry["detail"]["escalation"]["fast"]["label"] == "no"
    assert entry["detail"]["answer"]["label"] == "yes" and entry["localization"]["calls"] > 0
    # The box loop ran on the criterion's own model.
    loop = [m for m, p in model.calls if "You locate features" in p["messages"][0]["content"]]
    assert loop and set(loop) == {"quick"}


# ── adaptive ───────────────────────────────────────────────────────────────


def test_a_typed_readout_that_is_sure_stands(e2e, monkeypatch):
    model = Typed(tops={"q": {"utility bill": 0.9, "permit": 0.05, "other": 0.05}})
    monkeypatch.setattr(llm_client, "_send", model)
    entry = _run([_c(model="quick", mode="adaptive", answer=_choice_answer(UTILITY_LABELS, ["utility bill"]))])["q"]
    escalation = entry["detail"]["escalation"]
    assert (escalation["escalated"], escalation["signal"], escalation["threshold"]) == (False, 90, 80)
    assert entry["detail"]["mode"] == "fast" and entry["detail"]["answer"]["source"] == "readout"
    assert [m for m, _ in model.calls] == ["quick"]


def test_an_unsure_typed_readout_escalates_to_a_typed_call(e2e, monkeypatch):
    model = Typed(tops={"q": {"utility bill": 0.6, "permit": 0.3, "other": 0.1}},
                  answers={"q": ("utility bill", 88, "a meter number")})
    monkeypatch.setattr(llm_client, "_send", model)
    entry = _run([_c(model="quick", mode="adaptive", answer=_choice_answer(UTILITY_LABELS, ["utility bill"]))])["q"]
    detail = entry["detail"]
    assert (entry["verdict"], entry["confidence"], entry["reason"]) == ("PASS", 88, "a meter number")
    assert detail["mode"] == "reasoned" and detail["model"] == "reasoner"
    assert detail["answer"]["source"] == "stated" and "confidence" not in detail
    assert detail["escalation"]["why"] == config.ESCALATION_WHY_CONFIDENCE.format(signal=60, threshold=80)
    assert detail["escalation"]["fast"] == {"model": "quick", "score": 10, "verdict": "PASS", "confidence": 60,
                                            "label": "utility bill", "coverage": 1.0}
    assert [(r["kind"], r["label"], r["model_id"]) for r in e2e] == [
        ("fast", "fast/q", "quick"), ("escalate_answer", "escalate_answer/q", "reasoner")]
    _, prompt = model.calls[-1]
    assert not {"logprobs", "top_logprobs", "n"} & set(prompt)          # never measured
    assert config.TYPED_INSTRUCTION in _user_of(prompt)


def test_an_unjudged_typed_escalation_keeps_its_signal(e2e, monkeypatch):
    model = Typed(tops={"q": {"utility bill": 0.5, "permit": 0.4, "other": 0.1}},
                  answers={"q": ("permit", 70, "a stamp")})
    monkeypatch.setattr(llm_client, "_send", model)
    entry = _run([_c(score=False, model="quick", mode="adaptive", answer=_choice_answer(UTILITY_LABELS))])["q"]
    escalation = entry["detail"]["escalation"]
    # The label's probability is not a judgement: the signal, the readout's
    # confidence and label stay after clear_judgement; score / verdict null.
    assert escalation["signal"] == 50
    assert escalation["why"] == config.ESCALATION_WHY_CONFIDENCE.format(signal=50, threshold=80)
    assert escalation["fast"] == {"model": "quick", "score": None, "verdict": None, "confidence": 50,
                                  "label": "utility bill", "coverage": 1.0}
    assert (entry["score"], entry["confidence"], entry["detail"]["answer"]["label"]) == (None, None, "permit")
    assert entry["detail"]["answer"]["pass_probability"] is None


def test_a_failed_typed_escalation_keeps_the_readout(e2e, monkeypatch):
    monkeypatch.setattr(llm_client, "_send", Typed(tops={"q": {"yes": 0.6, "no": 0.4}}, fail={"reasoner"}))
    entry = _run([_c(model="quick", mode="adaptive", answer={"type": "yesno"})])["q"]
    assert entry["status"] == "ok" and entry["verdict"] == "PASS"
    assert entry["detail"]["escalation"]["escalated"] is False and entry["detail"]["escalation"]["error"]
    assert entry["detail"]["answer"]["source"] == "readout" and entry["detail"]["mode"] == "fast"


def test_an_unreadable_typed_readout_whose_escalation_failed_errors(e2e, monkeypatch):
    monkeypatch.setattr(llm_client, "_send", Typed(tops={"q": {"maybe": 0.9, "yes": 0.06, "no": 0.04}},
                                                   fail={"reasoner"}))
    entry = _run([_c(model="quick", mode="adaptive", answer={"type": "yesno"})])["q"]
    assert entry["status"] == "error" and entry["error"].startswith("readout incomplete")
    assert "the escalation to model 'reasoner' failed" in entry["error"]


def test_the_threshold_is_the_answer_types(e2e, monkeypatch):
    sure = {"utility bill": 0.9, "permit": 0.05, "other": 0.05}
    monkeypatch.setattr(llm_client, "_send", Typed(tops={"choice": sure, "yesno": {"yes": 0.9, "no": 0.1}},
                                                   answers={"choice": ("utility bill", 99, "x")}))
    entries = _run([_c("choice", model="picky", mode="adaptive",
                       answer=_choice_answer(UTILITY_LABELS, ["utility bill"])),
                    _c("yesno", model="picky", mode="adaptive", answer={"type": "yesno"})])
    # picky: fast.escalate_below.choice 95, the other types the default 80.
    assert entries["choice"]["detail"]["escalation"]["threshold"] == 95
    assert entries["choice"]["detail"]["escalation"]["escalated"] is True
    assert entries["yesno"]["detail"]["escalation"]["threshold"] == config.FAST_DEFAULT_ESCALATE_BELOW
    assert entries["yesno"]["detail"]["escalation"]["escalated"] is False


# ── references ─────────────────────────────────────────────────────────────


def test_a_typed_answer_in_a_request_with_references_is_unguided(e2e, monkeypatch):
    from analysis.references import JobReferences

    c = CriterionInput.model_validate(_c(answer=_choice_answer(UTILITY_LABELS, ["permit"])))
    guide = JobReferences(plan={"mode": "explicit", "criteria": {}}).guide(c, 0)
    assert guide is not None and not guide.applied
    assert guide.note == config.ANSWER_NOT_GUIDED_NOTE.format(type="choice")
    monkeypatch.setattr(llm_client, "_send", Typed())
    entry = _run([_c(answer=_choice_answer(UTILITY_LABELS, ["permit"]))],
                 references_plan={"mode": "explicit", "criteria": {}})["q"]
    reference = entry["detail"]["reference"]
    assert reference["applied"] is False and reference["note"] == guide.note


def test_post_references_refuses_explicit_typed_criteria(checked_in):
    import base64

    from api.reference_schemas import ReferenceRequest

    with pytest.raises(ValidationError) as info:
        ReferenceRequest.model_validate({
            "document": {"type": "base64", "data": base64.b64encode(_png()).decode()},
            "criteria": [{"name": "x", "options": {"answer": {"type": "yesno"}}}, {"name": "y"}],
        })
    assert config.REFERENCE_REFUSES_TYPED_ANSWER.format(names=["x"]) in str(info.value)


@pytest.fixture(scope="module")
def client(need_postgres):
    from fastapi.testclient import TestClient

    import main

    with TestClient(main.app) as c:
        yield c


def test_from_job_refuses_a_job_with_typed_criteria(client, monkeypatch):
    import base64

    from test_fast_mode import _wait

    previous = llm_models.use_registry(load_registry(env={}))
    try:
        monkeypatch.setattr(llm_client, "_send", Typed())
        doc = {"type": "base64", "data": base64.b64encode(_png()).decode("ascii"), "filename": "p.png"}
        r = client.post("/assess", json={"document": doc, "criteria": [
            {"name": "kind", "options": {"answer": _choice_answer(UTILITY_LABELS, ["utility bill"])}},
            {"name": "plain"}]})
        assert r.status_code == 202, r.text
        job = _wait(client, f"/jobs/{r.json()['job_id']}", ("completed", "failed"), "phase")
        assert job["phase"] == "completed", job
        stored = {c["name"]: c for c in job["result"]["request"]["criteria"]}
        assert stored["kind"]["options"]["answer"]["pass"] == ["utility bill"]
        assert stored["plain"]["options"]["answer"] is None
        r = client.post("/references", json={"from_job": job["job_id"], "description": "x"})
        assert r.status_code == 400, r.text
        assert r.json()["detail"] == config.FROM_JOB_TYPED_ANSWER.format(job_id=job["job_id"], names=["kind"])
    finally:
        llm_models.use_registry(previous)


# ===========================================================================
# Aggregation (analysis.aggregate._typed_level, through aggregate_level)
# ===========================================================================

from analysis.aggregate import Member, aggregate_level  # noqa: E402
from analysis.outcome import Outcome  # noqa: E402

CHOICE3 = {"type": "choice", "labels": ["utility bill", "permit", "other"], "pass": ["utility bill"]}
LEVELS3 = {"type": "levels", "levels": ["low", "mid", "high"], "pass": ["mid", "high"]}


def _criterion(answer: dict, *, score=True, aggregate=None) -> CriterionInput:
    options = {"answer": answer if score else {k: v for k, v in answer.items() if k != "pass"}}
    if aggregate:
        options["aggregate"] = aggregate
    return CriterionInput.model_validate({"name": "q", "score": score, "options": options})


def _read(c: CriterionInput, probs: list[float], **kw) -> dict:
    """A readout's detail.answer over ``c``'s labels."""
    answer = c.resolved_options()["answer"]
    scheme = readout_scheme(answer, _fast(52))
    return rate_typed(_readout(dict(zip(scheme.symbols, probs)), **kw), scheme, answer, judged=c.score)["detail"]


def _said(c: CriterionInput, index: int, confidence=80) -> dict:
    answer = c.resolved_options()["answer"]
    parsed = {"index": index, "confidence": confidence, "stated_defaulted": False}
    return stated_detail(parsed, answer, c.score)


def _unit(c: CriterionInput, answer_detail: dict, escalations=None) -> Outcome:
    score, verdict = llm_answers.judgement_of(answer_detail)
    detail = {"model": "quick", "image_sent": True,
              "text_sent": {"chars": 0, "truncated": False, "budget": 1000, "source": "none"},
              "answer": answer_detail}
    if escalations is not None:
        detail["escalations"] = escalations
    return Outcome(status="ok", method="llm", score=score, verdict=verdict,
                   confidence=answer_detail["confidence"] if c.score else None, reason="r",
                   detail=with_metric(detail, "llm", score))


def _level(c: CriterionInput, rule: str, details, *, errored=False, noun="item") -> Outcome:
    members = [Member(f"{noun} {i}", i, _unit(c, d) if isinstance(d, dict) else d) for i, d in enumerate(details)]
    if errored:
        members.append(Member(f"{noun} {len(members)}", len(members),
                              Outcome(status="error", method="llm", reason="down", error="down")))
    return aggregate_level(c, rule, members, noun)


def test_judged_any_and_worst_pick_what_a_max_and_min_by_score_would(e2e):
    c = _criterion(CHOICE3)
    fail = _read(c, [0.2, 0.7, 0.1])
    tie = _read(c, [0.50004, 0.4, 0.09996])                  # stored 0.5: FAILS everywhere
    passes = _read(c, [0.9, 0.05, 0.05])
    assert tie["pass_probability"] == 0.5 and llm_answers.judgement_of(tie)[1] == "FAIL"
    details = [fail, tie, passes]
    for rule, expected in (("any", 2), ("worst", 0), ("all", 0)):
        out = _level(c, rule, details, errored=True)
        units = [_unit(c, d) for d in details]
        by_score = (max if rule == "any" else min)(range(3), key=lambda i: units[i].score)
        assert by_score == expected
        assert out.detail["aggregate"]["from"] == f"item {expected}"
        assert out.detail["answer"] == details[expected]
        assert out.detail["answer"] == llm_answers.combine(details, rule=rule, answer=c.resolved_options()["answer"],
                                                           judged=True)
        assert out.reason.startswith(f"{rule} of 3 item(s) → item {expected} (1 item(s) errored and are excluded)")
        assert out.complete is False


def test_a_judged_mean_mixes_and_is_never_marginal(e2e):
    c = _criterion(CHOICE3, aggregate="mean")
    out = _level(c, "mean", [_read(c, [0.9, 0.05, 0.05]), _said(c, 1), _read(c, [0.2, 0.7, 0.1])])
    answer = out.detail["answer"]
    assert answer["source"] == "mixed" and answer["readout"] is None and answer["tokens"] is None
    assert answer["probabilities"] == {"utility bill": 0.3667, "permit": 0.5833, "other": 0.05}
    assert (out.score, out.verdict, out.detail["value"]) == (1, "FAIL", 1)
    assert answer["pass_probability"] == 0.3667 and out.confidence == answer["confidence"] == 63
    assert out.detail["aggregate"]["from"] is None and "text_sent" not in out.detail
    assert out.reason == config.TYPED_AGGREGATE_MEAN_REASON.format(n=3, noun="item", tail="", label="permit",
                                                                   p=0.5833,
                                                                   decimals=config.DETAIL_FLOAT_DECIMALS)
    assert out.reason.endswith(": 'permit' 0.5833.")
    # Stated members vote one-hot: the mixture is their vote shares.
    voted = _level(c, "mean", [_said(c, 0), _said(c, 0), _said(c, 2)]).detail["answer"]
    assert voted["source"] == "stated" and voted["probabilities"] == {"utility bill": 0.6667, "permit": 0.0,
                                                                     "other": 0.3333}
    assert voted["pass_probability"] == 0.6667 and voted["label"] == "utility bill"


def test_unjudged_levels_and_yesno_order_and_choice_means(e2e):
    levels = _criterion(LEVELS3, score=False, aggregate="any")
    details = [_read(levels, [0.1, 0.8, 0.1]), _read(levels, [0.05, 0.05, 0.9]), _read(levels, [0.9, 0.05, 0.05])]
    assert _level(levels, "any", details).detail["answer"]["label"] == "high"
    worst = _level(levels, "worst", details)
    assert worst.detail["answer"]["label"] == "low" and worst.score is None and worst.verdict is None
    yesno = _criterion({"type": "yesno"}, score=False, aggregate="any")
    said = [_read(yesno, [0.2, 0.8]), _read(yesno, [0.7, 0.3])]
    assert _level(yesno, "any", said).detail["answer"]["label"] == "yes"
    assert _level(yesno, "worst", said).detail["answer"]["label"] == "no"
    choice = _criterion(CHOICE3, score=False)
    out = _level(choice, "mean", [_read(choice, [0.6, 0.3, 0.1]), _read(choice, [0.1, 0.8, 0.1])])
    # Unjudged mean: the first member's whole detail (as every score: false
    # aggregate), its answer the mixture, no judgement.
    assert out.detail["aggregate"]["from"] == "item 0" and "text_sent" in out.detail
    assert out.detail["answer"]["label"] == "permit" and out.detail["answer"]["pass_probability"] is None
    assert (out.score, out.verdict, out.confidence) == (None, None, None)
    with pytest.raises(ValueError, match="aggregates by mean"):
        llm_answers.pick([out.detail["answer"]], rule="any", answer=choice.resolved_options()["answer"],
                         judged=False)


def test_the_documents_level_nests(e2e):
    c = _criterion(CHOICE3, aggregate={"pages": "mean", "documents": "mean"})
    doc0 = _level(c, "mean", [_read(c, [0.9, 0.05, 0.05]), _read(c, [0.7, 0.2, 0.1])])
    doc1 = _level(c, "mean", [_read(c, [0.1, 0.8, 0.1]), _said(c, 1)])
    out = aggregate_level(c, "mean", [Member("document 0", None, doc0), Member("document 1", None, doc1)], "document")
    answer = out.detail["answer"]
    expected = {"utility bill": (0.8 + 0.05) / 2, "permit": (0.125 + 0.9) / 2, "other": (0.075 + 0.05) / 2}
    assert answer["probabilities"] == {k: round(v, 4) for k, v in expected.items()}
    assert out.detail["aggregate"]["level"] == "documents" and out.verdict == "FAIL"
    # And any / worst at the documents level take a document's (already mixed) answer.
    worst = aggregate_level(c, "worst", [Member("document 0", None, doc0), Member("document 1", None, doc1)],
                            "document")
    assert worst.detail["answer"] == doc1.detail["answer"] and worst.detail["aggregate"]["from"] == "document 1"


def test_the_escalations_tally_is_rebuilt_beside_the_answer(e2e):
    from analysis.llm_eval import _unit_escalations

    c = _criterion(CHOICE3, aggregate="mean")
    members = [Member("item 0", 0, _unit(c, _read(c, [0.9, 0.05, 0.05]), _unit_escalations())),
               Member("item 1", 1, _unit(c, _said(c, 1), _unit_escalations(why="confidence", answered_by="r")))]
    out = aggregate_level(c, "mean", members, "item")
    assert out.detail["escalations"]["units"] == 2 and out.detail["escalations"]["escalated"] == 1
    assert out.detail["answer"]["source"] == "mixed"


def test_a_typed_answer_is_only_rebuilt_with_its_context():
    from analysis.llm_eval import combine_answers

    with pytest.raises(ValueError, match="context"):
        combine_answers([{}], None)


# ===========================================================================
# Discovery: GET /answer-types, GET /criterion-types, the result shape
# ===========================================================================


def test_each_typed_spec_serves_the_default_aggregate():
    specs = llm_answers.answer_specs()
    for type_ in config.TYPED_ANSWER_TYPES:
        for judged in (True, False):
            assert specs[type_].aggregate["judged" if judged else "unjudged"] == default_aggregate(
                "llm", answer_type=type_, judged=judged)
    assert specs["rating"].aggregate == {"by_hint": config.RATING_AGGREGATE_POINTER}


def test_get_answer_types_and_criterion_types(checked_in):
    from fastapi.testclient import TestClient

    import main

    app = TestClient(main.app)                          # no `with`: the lifespan opens the database
    payload = app.get("/answer-types").json()
    assert payload == json.loads(json.dumps(llm_answers.answer_types_payload()))
    assert list(payload["types"]) == list(config.ANSWER_TYPES)
    assert payload["result"]["fields"] == {k: f.as_dict() for k, f in llm_answers.ANSWER_DETAIL.items()}
    types = app.get("/criterion-types").json()
    assert types["answer"] == {"applies_to": config.ANSWER_APPLIES_TO, "default": "rating",
                               "types": list(config.ANSWER_TYPES), "catalog": "GET /answer-types",
                               "max_labels": config.ANSWER_MAX_LABELS, "identity": config.ANSWER_IDENTITY_NOTE}
    aggregate = types["aggregate"]
    assert aggregate["rules"]["mean"] == config.AGGREGATE_RULE_MEAN
    assert aggregate["typed_answers"] == config.TYPED_AGGREGATE_NOTE
    assert aggregate["defaults"]["llm (typed answer, judged)"] == config.TYPED_ANSWER_AGGREGATE["judged"]
    assert aggregate["defaults"]["llm (typed answer, score: false)"] == config.TYPED_ANSWER_AGGREGATE["unjudged"]
    llm = types["types"]["llm"]
    assert llm["caps"]["answer_labels"] == config.ANSWER_MAX_LABELS
    assert "answer" in llm["options_schema"]["properties"] and "answer" not in llm["defaults"]
    result = llm["result"]["fields"]
    assert result["answer"]["rebuilt"] is True and "ref" not in result["answer"]
    assert "rating" in result["confidence"]["when"] and "rating" in result["hint"]["when"]


def test_typed_results_validate_against_the_published_schema(e2e, monkeypatch):
    from common.apidocs import schemas as apidocs_schemas

    root = __import__("pathlib").Path(__file__).resolve().parents[2]
    schema_file = apidocs_schemas.load_schemas(root / "ai" / "classifier" / "classifier.schemas.json")
    monkeypatch.setattr(llm_client, "_send", Typed(
        tops={"fast": {"yes": 0.7, "no": 0.3},
              "adaptive": {"utility bill": 0.5, "permit": 0.499, "other": 0.001}},
        answers={"adaptive": ("other", 61, "none shown")}))
    doc = analysis.load_document_bytes(_png(), "p.png", None, keep_source=True)
    criteria = [CriterionInput.model_validate(c) for c in (
        _c("fast", model="quick", mode="fast", boxes=True, answer={"type": "yesno"}),
        _c("adaptive", score=False, model="quick", mode="adaptive", answer=_choice_answer(UTILITY_LABELS)),
        _c("reasoned", answer={"type": "levels", "levels": ["poor", "ok"], "pass": ["ok"]}),
    )]
    result = asyncio.run(analysis.analyze_document(doc, criteria, job_id=__import__("uuid").uuid4().hex[:12]))
    errors = apidocs_schemas.validate(
        apidocs_schemas.standalone({"$ref": "#/$defs/assess_result"}, schema_file.defs), result)
    assert errors == [], errors
    answer_schema = apidocs_schemas.standalone({"$ref": "#/$defs/answer_detail"}, schema_file.defs)
    for entry in result["assessment"]["per_criterion_scores"].values():
        assert apidocs_schemas.validate(answer_schema, entry["detail"]["answer"]) == []
        assert tuple(entry["detail"]["answer"]) == tuple(llm_answers.ANSWER_DETAIL)


# ---------------------------------------------------------------------------
# Review fixes: the label key stable under clean, invisible characters, the
# labels as the fast prompt shows them, digit labels under digits, reasons
# with DETAIL_FLOAT_DECIMALS places, JSON number spellings, ANSWER_GOT, and
# the criterion types read from ANSWER_CRITERION_TYPES
# ---------------------------------------------------------------------------

from common.logprobs import TRIM_CHARS  # noqa: E402

_ODD_SPACES = ("\u00a0", "\u3000", "\u2009")
_TRIMMED = TRIM_CHARS + config.ANSWER_LABEL_QUOTE_CHARS


@pytest.mark.parametrize("space", _ODD_SPACES)
@pytest.mark.parametrize("edge", list(_TRIMMED))
def test_label_key_is_stable_under_clean(space, edge):
    """``label_key(x) == label_key(clean(x))`` — so a raw label (uniqueness,
    pass) and its resolved form (judging, matching, the readout) key alike."""
    for text in (f"{space}{edge}A{edge}{space}", f"{edge}{space}A{space}{edge}", f"{space}{edge}A",
                 f"A{edge}{space}", f"{space}{edge}{space}A{space}{edge}{space}"):
        assert label_key(text) == label_key(llm_answers.clean(text)) == "a", repr(text)


def test_a_raw_label_and_its_resolved_form_key_alike():
    nbsp = "\u00a0"
    # Two labels that differ only by odd whitespace outside a bracket are ONE label
    # (pass could otherwise name both of them, and nothing would FAIL).
    labels = [f"{nbsp}(PG&E)", "PG&E"]
    assert config.ANSWER_LABELS_DUPLICATE.format(key="labels", a=labels[0], b=labels[1]) in _refused(
        {"type": "choice", "labels": labels, "pass": ["PG&E"]})
    # pass names a label whose ':' sits beside an odd space (no false "not one of the labels").
    resolved = _resolved({"type": "choice", "labels": [f"Tier 1:{nbsp}", "Tier 2"], "pass": ["Tier 1"]})
    assert resolved["labels"][0]["label"] == "Tier 1:" and resolved["pass"] == ["Tier 1:"]
    assert resolve(resolved, True) == resolved               # the resolved form is a valid input
    # Compatibility forms fold: a fullwidth letter is that letter.
    assert "repeats a label" in _refused({"type": "choice", "labels": ["\uff21", "a"], "pass": ["a"]})


@pytest.mark.parametrize("answer, where, code", [
    ({"type": "choice", "labels": ["PG&E", "PG&E\u200b"]}, "labels[1]", 0x200B),       # zero-width space
    ({"type": "choice", "labels": ["\u202eA", "b"]}, "labels[0]", 0x202E),             # a bidi override
    ({"type": "choice", "labels": ["a", {"label": "b", "means": "soft\u00adhyphen"}]}, "labels[1].means", 0xAD),
    ({"type": "levels", "levels": ["a", {"label": "\ufeffb", "means": None}]}, "levels[1].label", 0xFEFF),
    ({"type": "yesno", "yes_means": "signed\u200d"}, "yes_means", 0x200D),
])
def test_an_invisible_format_character_is_refused(answer, where, code):
    assert config.ANSWER_TEXT_CONTROL.format(where=where, code=code) in _refused(answer)


_MARKERS = ["<|think_on|>", "<|think_low|>"]


def _fast_markers(label_cap: int = 52):
    return SimpleNamespace(alphabet=config.FAST_DEFAULT_ALPHABET, label_cap=label_cap, strip_markers=_MARKERS)


def test_the_readout_reads_the_labels_as_the_fast_prompt_shows_them():
    # A readout letter once the markers are gone: digits, as for a bare "X".
    marked = _resolved(_choice(3, extra=("X<|think_on|>",)))
    assert readout_scheme(marked, _fast_markers()).kind == "digits"
    assert readout_scheme(marked, _fast(52)).kind == "letters"          # a block that strips nothing
    # The same as another label without them.
    same = _resolved({"type": "choice", "labels": ["PG&E<|think_on|>", "PG&E", "SCE"], "pass": ["SCE"]})
    with pytest.raises(AnswerSchemeError) as info:
        readout_scheme(same, _fast_markers())
    assert info.value.reason == "marker_same"
    assert info.value.message("q", "m") == config.ANSWER_READOUT_MARKER_SAME.format(
        name="q", model="m", a="PG&E<|think_on|>", b="PG&E")
    # Blank without them (a marker split around another cannot reassemble).
    for label in ("<|think_on|>", "<|think<|think_low|>_on|>", "(<|think_on|>)"):
        blank = _resolved({"type": "choice", "labels": [label, "PG&E"], "pass": ["PG&E"]})
        with pytest.raises(AnswerSchemeError) as info:
            readout_scheme(blank, _fast_markers())
        assert info.value.reason == "marker_blank" and info.value.fields == {"label": label}
    # Codes too: a number once the markers are gone collides.
    many = _resolved(_choice(60, extra=("23<|think_on|>",)))
    with pytest.raises(AnswerSchemeError) as info:
        readout_scheme(many, _fast_markers())
    assert info.value.reason == "code_collides" and info.value.fields["label"] == "23<|think_on|>"


def test_labels_alike_without_the_markers_are_a_400_at_submit(checked_in):
    labels = ["PG&E<|think_on|>", "PG&E", "SCE"]
    assert config.ANSWER_READOUT_MARKER_SAME.format(
        name="q", model="qwen3.8-solo", a=labels[0], b=labels[1]) in _request_error(_fast_choice(labels))
    # Reasoned shows the labels as sent: no readout, no scheme.
    AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [_fast_choice(labels, mode="reasoned")]})


@pytest.mark.parametrize("extra, collides", [
    (("X", "15"), "15"),                    # starts with the readout digit 1 (digits 0-2)
    (("X", "0"), "0"),                      # is a readout digit
    (("X", "7"), "7"),                      # a digit, readout or not
    (("X", "\uff11\uff15"), "\uff11\uff15"),  # fullwidth 15 is 15
    (("X", "75"), None),                    # 7 is not one of the readout digits 0-2
    (("X", "1 kW"), None),                  # only STARTS with a digit (Q5)
    (("X", "05"), "05"),                    # starts with the readout digit 0
])
def test_a_number_label_under_digits(extra, collides):
    answer = _resolved(_choice(3, extra=extra))
    if collides is None:
        assert readout_scheme(answer, _fast(52)).symbols == ("0", "1", "2")
        return
    with pytest.raises(AnswerSchemeError) as info:
        readout_scheme(answer, _fast(52))
    assert info.value.reason == "digit_collides" and info.value.fields == {"label": collides}
    assert info.value.message("x", "m") == config.ANSWER_READOUT_DIGIT_COLLIDES.format(name="x", label=collides)


def test_a_number_starting_with_a_readout_digit_is_a_400_at_submit(checked_in):
    assert config.ANSWER_READOUT_DIGIT_COLLIDES.format(name="q", label="15") in _request_error(
        _fast_choice(["A", "B", "15"]))


@pytest.mark.parametrize("p_yes, verdict, shown", [
    (0.5049, "PASS", "0.5049"), (0.4951, "FAIL", "0.4951"),
    (0.50004, "FAIL", "0.5000"), (0.50006, "PASS", "0.5001"),
])
def test_the_reason_prints_the_stored_pass_probability(p_yes, verdict, shown):
    """A PASS and a FAIL never print the same P(pass): it is the stored,
    rounded number, with DETAIL_FLOAT_DECIMALS places."""
    answer = _resolved(YESNO)
    rated = rate_typed(_readout({"A": p_yes, "B": 1 - p_yes}), readout_scheme(answer, _fast(52)), answer,
                       judged=True)
    assert rated["verdict"] == verdict and rated["reason"].endswith(f"; P(pass) {shown}.")
    assert f"{rated['detail']['pass_probability']:.{config.DETAIL_FLOAT_DECIMALS}f}" == shown


def test_the_typed_validator_tries_each_spelling_of_a_json_number():
    floats = typed_validator("q", _resolved({"type": "levels", "levels": ["1.0", "2.0", "3.0"],
                                             "pass": ["3.0"]}), True)
    assert floats({"answer": 3.0, "confidence": 60})["label"] == "3.0"
    assert floats({"answer": 3, "confidence": 60})["verdict"] == "PASS"
    ints = typed_validator("q", _resolved({"type": "levels", "levels": ["1", "2", "3"], "pass": ["3"]}), True)
    assert ints({"answer": 3.0})["label"] == "3" and ints({"answer": 3})["label"] == "3"
    with pytest.raises(ValueError, match="answer '4' is not one of the labels"):
        ints({"answer": 4.0})


def test_a_wrong_value_is_described_from_config():
    expected = config.ANSWER_FIELD_EXPECTED["labels"]
    long = "x" * (config.ANSWER_GOT_MAX_CHARS + 10)
    assert config.ANSWER_FIELD_TYPE.format(
        key="labels", expected=expected,
        got=repr("x" * config.ANSWER_GOT_MAX_CHARS + config.ANSWER_GOT["cut"])) in _refused(
        {"type": "choice", "labels": long})
    assert config.ANSWER_FIELD_TYPE.format(key="labels", expected=expected, got=config.ANSWER_GOT["null"]) \
        in _refused({"type": "choice", "labels": None})
    assert config.ANSWER_SHAPE.format(got=config.ANSWER_GOT["list"].format(n=2)) in _refused(["a", "b"])
    assert config.ANSWER_SHAPE.format(got=config.ANSWER_GOT["true"]) in _refused(True)


def test_the_criterion_types_that_take_an_answer_are_read_from_one_tuple(monkeypatch):
    from api import criterion_options

    assert config.ANSWER_APPLIES_TO == "llm criteria (a 400 on cv / text / detector); null = the 1-10 rating"
    assert set(config.ANSWER_REFUSED_BY_TYPE) | set(config.ANSWER_CRITERION_TYPES) == {
        "llm", "text", "cv", "detector"}
    assert default_aggregate("text", answer_type="yesno") == {"pages": "sum", "documents": "sum"}
    monkeypatch.setattr(criterion_options, "ANSWER_CRITERION_TYPES", ("llm", "text"))
    assert default_aggregate("text", answer_type="yesno") == config.TYPED_ANSWER_AGGREGATE["judged"]
    assert default_aggregate("text", answer_type="choice", judged=False) == \
        config.TYPED_ANSWER_AGGREGATE["unjudged"]
