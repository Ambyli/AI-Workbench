"""Label answers — ``options.answer`` ``{type: label, kind: yesno / choice / levels}`` (ZT-603
phase 3, reshaped in 3b: the type ``label``, the ``kind``, ``pass: {labels}``), and what the
answers module serves for every type (``GET /answer-types``). The hits answer's own tests are
``test_hits_answers.py``.

The pure layer first (``llm/answers.py``: no model, no request), then the
``llm`` layer that carries it (the call kinds and bodies, ``call_readout``'s
number codes, the reasoned validator, the prompts), then the request
(``api/``), end to end through ``analysis.pipeline.analyze_document`` with a scripted
model, aggregation through ``analysis.aggregate.aggregate_level``, and
discovery (``GET /answer-types``, ``GET /criterion-types``, the published
schema).

Pinned here:

  * **The models** — the four types, ``pass`` dumped under its alias and a
    caller's ``pass_`` refused, the dumps re-validate; ``AnswerType`` ↔
    ``vocabulary.taxonomy.ANSWER_TYPES``.
  * **The shape checks** — one ``config`` sentence per problem (never
    pydantic's union-branch error), each starting at ``answer…``.
  * **label_key** — THE normalisation (case, spaces, brackets, quotes, '.'
    and ':' at either end); uniqueness and ``pass`` by it.
  * **resolve** — the canonical, valid-input form: labels cleaned, ``pass`` in
    label order, yesno's default pass always (``score`` plays no part).
  * **readout_scheme** — letters up to label_cap, codes above it (the
    scale-up comes first, D11), digits when a label is a letter, every
    collision named.
  * **rate_label** — P(pass) rounded first and the verdict read from it
    (0.5 and an unrounded 0.50004 FAIL), the label on the verdict side,
    calibration (Platt / temperature; never codes), the reason line.
  * **pick / combine** — judged any / worst pick by the members' VERDICTS
    (``units.combining.pick``) and keep the picked member's answer whole — its own
    confidence and probability (phase 3); levels / yesno order without a verdict;
    a mean mixes distributions (a stated answer votes one-hot), nests, and
    takes the mixture's P(pass) and confidence. The distribution and P(pass)
    are ``detail.unit``'s.
  * **The declarations** — ``LABEL_DETAIL`` = what every producer emits;
    ``GET /answer-types``'s payload from ``@answer_spec``.
  * **The llm layer** — kind ``answer`` / ``escalate_answer`` (never
    measured: one slot, no logprobs / n, the score budget); the reasoned
    validator (label_key matching, JSON scalars, retries); a number-code
    readout through ``call_readout`` and its cap; the typed prompts pinned by
    hash (``LABEL_GOLDEN``, ``FAST_LABEL_GOLDEN``), the shared page prefix,
    ``strip_markers`` in fast only, a rating answer byte-identical.
  * **The request** — every named 400 as its formatted fragment (no union
    tag, no doubled location), the labels maximum read at call time, what is
    accepted (score: false with no geometry, a pass block under score:
    false, a yesno + boxes, a txt-only request), the payload round trip,
    ``resolve()`` (never by score), identity, the
    readout scheme at submit (D11: the scale-up first) and at run time.
  * **End to end** — fast judged yesno / a choice without a verdict / a levels band, a
    reasoned choice (kind ``answer``), number codes and their cap, the box
    gate (a yesno answered yes, never a score), adaptive (stands, escalates
    to ``escalate_answer/``, keeps a verdict-less signal, a failed escalation,
    the per-type threshold), references (guided only with ``options.reference`` —
    ZT-603 phase 7b, ``test_reference_guidance.py`` pins how; a verdict-less choice
    combines by mean only; ZT-603 phase 7a: POST /references accepts typed criteria
    and ``from_job`` copies a typed answer whole — a reasoned choice, a fast yes / no,
    its readout's sentence never the expected reason).
  * **Aggregation** — judged any / worst = max / min by score (a stored 0.5
    fails), a mean mixes and is never MARGINAL (vote shares for stated
    members), verdict-less levels order, a verdict-less choice's mean, the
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
from common import logprobs as common_logprobs
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

import config
from common.logprobs import code_distribution, option_distribution
from inference import calling, exceptions, transport
from inference import measurement as inference_measurement
from inference import metrics as inference_metrics
from inference import naming as inference_naming
from inference import reading as inference_reading
from inference import settings as inference_settings
from inference import wording as inference_wording
from llm import answers as llm_answers
from llm.answers import (
    AnswerSchemeError,
    check_answer,
    check_shape,
    combine,
    label_key,
    labels_of,
    match_label,
    rate_label,
    readout_scheme,
    resolve,
    stated_label_detail,
    wants_boxes,
)
from llm.prompts import ANSWER_SCAFFOLD, build_llm_prompt
from llm.validate import label_validator
from models import _schema, runtime
from models import settings as models_settings
from models.registry import load_registry, parse_registry, use_registry
from prompt import wording as prompt_wording
from scoring import settings as scoring_settings
from units import answering
from units import combining as units_combining
from units import detail as units_detail
from units import judging as units_judging
from units import settings as units_settings
from units import wording as units_wording
from vocabulary import ruleset, taxonomy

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
        return check_shape(value, criterion_type="llm")

    @field_validator("answer", mode="after")
    @classmethod
    def _checked(cls, value):
        return check_answer(value, criterion_type="llm")


def _refused(answer) -> str:
    with pytest.raises(ValidationError) as info:
        _Opts.model_validate({"answer": answer})
    errors = info.value.errors()
    assert len(errors) == 1 and errors[0]["loc"] == ("answer",), errors
    return errors[0]["msg"].removeprefix("Value error, ")


def _ok(answer):
    return _Opts.model_validate({"answer": answer}).answer


def _resolved(answer) -> dict:
    return resolve(_ok(answer), criterion_type="llm")


def _fast(label_cap: int, alphabet: str = models_settings.FAST_DEFAULT_ALPHABET):
    return SimpleNamespace(alphabet=alphabet, label_cap=label_cap)


def _choice(n: int, *, prefix: str = "label ", pass_=None, extra=()) -> dict:
    labels = [f"{prefix}{i}" for i in range(n - len(extra))] + list(extra)
    return {"type": "label", "kind": "choice", "labels": labels,
            "pass": {"labels": pass_ if pass_ is not None else [labels[0]]}}


def _readout(probs: dict[str, float], *, coverage=1.0, unseen=0.0, logprobs=None, tokens=None):
    out = SimpleNamespace(probs=probs, coverage=coverage, unseen_bound=unseen,
                          logprobs=logprobs if logprobs is not None
                          else {k: math.log(v) for k, v in probs.items() if v > 0})
    if tokens is not None:
        out.tokens = tokens
    return out


YESNO = {"type": "label", "kind": "yesno"}
# detail.answer's keys every label producer emits (LABEL_DETAIL less its `when` keys: `orders` is a
# debiased readout's only — test_label_debias.py).
ALWAYS = [k for k, f in llm_answers.LABEL_DETAIL.items() if f.when is None]
UTILITY = {"type": "label", "kind": "choice", "labels": ["utility bill", "permit",
                                        {"label": "other", "means": "another utility, or none shown"}],
           "pass": {"labels": ["utility bill"]}}
LEVELS = {"type": "label", "kind": "levels", "levels": ["poor", "ok", "good", "great"], "pass": {"labels": ["ok"]}}


def _block(answer: dict):
    """A resolved label answer's pass block (``units.answering.pass_block``; None without a
    verdict)."""
    return answering.pass_block("llm", {"answer": answer})


def _labels(answer: dict) -> list:
    return [item["label"] for item in labels_of(answer)]


def _p_pass(unit, answer: dict) -> float:
    """P(pass) — what phase 3 stored as detail.answer.pass_probability, now detail.unit's
    bands.PASS, rounded as stored."""
    return round(
        units_judging.bands(unit, _block(answer))["PASS"], units_settings.DETAIL_FLOAT_DECIMALS)


def _distribution(unit, answer: dict) -> dict:
    """{label: p} — phase 3's detail.answer.probabilities, now detail.unit.distribution."""
    return units_detail.report(unit, _block(answer), labels=_labels(answer))["distribution"]


# ---------------------------------------------------------------------------
# The models
# ---------------------------------------------------------------------------


def test_the_answer_types_spell_out_config():
    assert typing.get_args(taxonomy.AnswerType) == taxonomy.ANSWER_TYPES == ("rating", "hits", "label", "value")
    assert typing.get_args(taxonomy.ValueFormat) == taxonomy.VALUE_FORMATS == ("text", "number", "date")
    assert typing.get_args(taxonomy.LabelKind) == taxonomy.LABEL_KINDS == ("yesno", "choice", "levels")
    assert tuple(llm_answers.answer_specs()) == taxonomy.ANSWER_TYPES
    assert tuple(k.kind for k in llm_answers.answer_specs()["label"].kinds) == taxonomy.LABEL_KINDS
    assert set(ruleset.ANSWER_RULES) == set(taxonomy.ANSWER_TYPES)
    assert (
        taxonomy.ANSWER_CRITERION_TYPES == ("llm", "text")
        == tuple(taxonomy.ANSWER_TYPES_BY_CRITERION))


def test_pass_is_dumped_under_its_alias_and_pass_underscore_is_refused():
    model = _ok({"type": "label", "kind": "choice", "labels": ["a", {"label": "b"}], "pass": {"labels": ["a"]}})
    dumped = _Opts(answer=model).model_dump()
    assert dumped == {"answer": {"type": "label", "kind": "choice", "labels": ["a", {"label": "b", "means": None}],
                                 "pass": {"labels": ["a"]}, "debias": None}}
    assert "pass_" not in json.dumps(dumped)
    assert _Opts.model_validate(dumped).model_dump() == dumped          # the runner re-validates dumps
    yesno = _Opts(answer=_ok(YESNO)).model_dump()
    assert yesno == {"answer": {"type": "label", "kind": "yesno", "yes_means": None, "no_means": None, "pass": None,
                                "debias": None}}
    assert _Opts.model_validate(yesno).model_dump() == yesno
    assert "pass_ is not a label choice field" in _refused(
        {"type": "label", "kind": "choice", "labels": ["a", "b"], "pass_": ["a"]})


def test_rating_and_null():
    assert _ok(None) is None
    assert _ok({"type": "rating"}).type == "rating"
    assert resolve(_ok({"type": "rating"}), criterion_type="llm") == {
        "type": "rating", "pass": {
            "min": scoring_settings.SCORE_PASS_MIN,
            "marginal_min": scoring_settings.SCORE_MARGINAL_MIN}}
    # A rating always has its verdict: the null answer resolves to the default bands too.
    assert resolve(None, criterion_type="llm") == {
        "type": "rating", "pass": {
            "min": scoring_settings.SCORE_PASS_MIN,
            "marginal_min": scoring_settings.SCORE_MARGINAL_MIN}}
    assert not answering.is_label(None) and not answering.is_label({"type": "rating"})
    assert answering.is_label({"type": "label", "kind": "yesno"}) and answering.is_hits({"type": "hits"})
    assert (answering.answer_type_of("llm", None) == "rating"
            and answering.answer_type_of("text", None) == "hits")
    assert answering.kind_of({"type": "label", "kind": "levels"}) == "levels"
    assert answering.kind_of({"type": "rating"}) is None
    assert llm_answers.reports_answer("llm", {"type": "hits"}) and llm_answers.reports_answer("llm", YESNO)
    assert not llm_answers.reports_answer("llm", {"type": "rating"}) and not llm_answers.reports_answer("llm", None)
    assert not llm_answers.reports_answer("text", {"type": "hits"})       # a text search: the match record


# ---------------------------------------------------------------------------
# The shape checks (config wording, one sentence each)
# ---------------------------------------------------------------------------


_RATING = config.ANSWER_ACCEPTS["rating"]
_HITS = config.ANSWER_ACCEPTS["hits"]
_LABEL = config.ANSWER_ACCEPTS["label"]
_KIND = config.ANSWER_ACCEPTS_KIND
_LLM = config.CRITERION_ACCEPTS["llm"]


@pytest.mark.parametrize("answer, fragment", [
    # The shape, the type, the kind, the keys: each refusal ends with the accepted schema.
    ("yesno", f"answer must be null (the 1-10 rating, default bands) or an object; {_LLM}; got 'yesno'"),
    (["yesno"], f"answer must be null (the 1-10 rating, default bands) or an object; {_LLM}; got a list of 1"),
    ({"labels": ["a", "b"]}, f"answer.type must be one of rating, hits, label or value: {_LLM} (GET "
                             "/answer-types); got an object with no type"),
    ({"type": "maybe"}, f"answer.type must be one of rating, hits, label or value: {_LLM} (GET /answer-types); "
                        "got 'maybe'"),
    ({"type": "yesno"}, "answer.type must be one of rating, hits, label or value"),        # phase 3's spelling
    ({"type": "label"}, f"a label answer names its kind: answer.kind must be yesno, choice or levels; got no "
                        f"kind; {_LABEL}"),
    ({"type": "label", "kind": "maybe"}, "answer.kind must be yesno, choice or levels; got 'maybe'"),
    ({"type": "label", "kind": "yesno", "labels": ["a", "b"]},
     "answer.labels is not a label yesno field: yesno's labels are fixed (yes, no) — describe them with "
     f"yes_means / no_means; {_KIND['yesno']}"),
    ({"type": "label", "kind": "choice", "levels": ["a", "b"]},
     f"answer.levels is not a label choice field: a choice lists its answers in labels; {_KIND['choice']}"),
    ({"type": "label", "kind": "levels", "labels": ["a", "b"]},
     "answer.labels is not a label levels field: levels lists its answers in levels, lowest first"),
    ({"type": "rating", "pass": {"labels": ["x"]}}, f"answer.pass.labels is not a rating pass key; {_RATING}"),
    ({"type": "rating", "labels": ["x"]}, f"answer.labels is not a rating field; {_RATING}"),
    ({"type": "rating", "pass": ["x"]}, f"answer.pass must be an object or null; got a list of 1; {_RATING}"),
    ({"type": "hits", "pass": {"marginal_min": 3}}, f"answer.pass.marginal_min is not a hits pass key; {_HITS}"),
    ({"type": "label", "kind": "choice", "labels": ["a", "b"], "pass": ["a"]},
     f"answer.pass must be an object or null; got a list of 1; {_KIND['choice']}"),
    ({"type": "label", "kind": "choice", "labels": ["a", 3]},
     'answer.labels[1] must be a string or {"label": string, "means": string or null}; got 3'),
    ({"type": "label", "kind": "choice", "labels": ["a", {"label": "b", "means": 4}]},
     'answer.labels[1] must be a string or {"label": string, "means": string or null}; got an object'),
    ({"type": "label", "kind": "choice", "labels": ["a", {"text": "b"}]}, "answer.labels[1] must be a string or"),
    ({"type": "label", "kind": "choice", "labels": "a, b"},
     f"answer.labels must be a list of labels; got 'a, b'; {_KIND['choice']}"),
    ({"type": "label", "kind": "choice", "labels": ["a", "b"], "pass": {"labels": "a"}},
     f"answer.pass.labels must be a list of label strings, or null; got 'a'; {_KIND['choice']}"),
    ({"type": "label", "kind": "yesno", "yes_means": 1},
     f"answer.yes_means must be a string or null; got 1; {_KIND['yesno']}"),
    ({"type": "label", "kind": "choice", "labels": ["a", "  "]},
     "answer.labels[1] is blank once spaces, brackets, quotes, '.' and ':' are trimmed; a label needs "
     "1-100 characters"),
    ({"type": "label", "kind": "levels", "levels": ["()", "b"]}, "answer.levels[0] is blank once"),
    ({"type": "label", "kind": "choice", "labels": ["...", "b"]}, "answer.labels[0] is blank once"),
    ({"type": "label", "kind": "choice", "labels": ["a", "x" * 101]},
     "answer.labels[1] is 101 characters; a label may have at most 100 (say more in its means)"),
    ({"type": "label", "kind": "choice", "labels": ["PG&E\nB = SCE", "b"]},
     "answer.labels[0] contains a control or invisible format character (U+000A); a label or a meaning is "
     "one line of plain text"),
    ({"type": "label", "kind": "choice", "labels": ["a", {"label": "b", "means": "one\ttwo"}]},
     "answer.labels[1].means contains a control or invisible format character (U+0009)"),
    ({"type": "label", "kind": "yesno", "no_means": "line\nbreak"},
     "answer.no_means contains a control or invisible format character (U+000A)"),
    ({"type": "label", "kind": "choice", "labels": ["a", {"label": "b\r", "means": None}]},
     "answer.labels[1].label contains a control or invisible format character (U+000D)"),
    ({"type": "label", "kind": "yesno", "yes_means": "y" * 501}, "answer.yes_means is 501 characters; at most 500"),
    ({"type": "label", "kind": "choice", "labels": ["a", {"label": "b", "means": "m" * 501}]},
     "answer.labels[1].means is 501 characters; at most 500"),
    ({"type": "label", "kind": "choice", "labels": ["a"]}, "answer.labels needs at least 2 labels; got 1"),
    ({"type": "label", "kind": "levels"}, "answer.levels needs at least 2 labels; got 0"),
    ({"type": "label", "kind": "choice", "labels": [{"label": f"label{i:03d}", "means": "m" * 492} for i in range(25)]},
     "answer lists 12500 characters of labels and meanings; at most 12000 — every label is written "
     "into the prompt"),
    ({"type": "label", "kind": "choice", "labels": ["(A)", "a"]},
     "answer.labels repeats a label: '(A)' and 'a' are the same ignoring case, repeated spaces, Unicode "
     "compatibility forms (a fullwidth 'Ａ' is 'A'), and spaces, brackets, quotes, '.' and ':' at either "
     "end"),
    ({"type": "label", "kind": "choice", "labels": ["utility  bill", "Utility bill"]},
     "answer.labels repeats a label: 'utility  bill' and 'Utility bill'"),
    ({"type": "label", "kind": "choice", "labels": ["a", "b"], "pass": {"labels": ["c"]}},
     "answer.pass.labels names 'c', which is not one of the labels"),
    ({"type": "label", "kind": "choice", "labels": ["ok", "bad", "worse"], "pass": {"labels": ["ok", "OK"]}},
     "answer.pass.labels names one label twice: 'ok' and 'OK'"),
    ({"type": "label", "kind": "choice", "labels": ["a", "b"], "pass": {"labels": ["a", "b"]}},
     "answer.pass.labels names every label, so nothing could FAIL; leave at least one out"),
    ({"type": "label", "kind": "yesno", "pass": {"labels": ["yes", "no"]}},
     "answer.pass.labels names every label, so nothing could FAIL"),
    ({"type": "label", "kind": "yesno", "pass": {"labels": ["maybe"]}},
     "answer.pass.labels names 'maybe', which is not one of the labels"),
])
def test_every_shape_problem_is_one_config_sentence(answer, fragment):
    message = _refused(answer)
    assert fragment in message
    # pydantic adds "options.answer: "; the kind's refusal reads "a label answer names its kind: …".
    assert message.startswith(("answer", "a label answer names its kind"))
    for tag in (
        *taxonomy.ANSWER_TYPES, *taxonomy.LABEL_KINDS):   # never the union branch's location
        assert f"answer.{tag}." not in message and f".{tag}." not in message


def test_what_the_shape_check_lets_through():
    assert _ok({"type": "label", "kind": "choice", "labels": ["a", {"label": "x"}], "pass": None}).pass_ is None
    assert _ok({"type": "label", "kind": "choice", "labels": ["a", "b"],
                "pass": {"labels": []}}).pass_.labels == []                      # judged later
    assert _ok({"type": "label", "kind": "choice", "labels": ["a", "b"], "pass": {}}).pass_.labels is None
    assert _ok({"type": "label", "kind": "yesno", "yes_means": None, "no_means": None, "pass": None}).pass_ is None
    assert _ok({"type": "label", "kind": "levels", "levels": ["a", "b", "c"], "pass": {"labels": ["b"]}}).levels == ["a", "b", "c"]
    # 12,000 characters exactly is allowed.
    labels = [{"label": f"l{i:02d}", "means": "m" * 477} for i in range(25)]
    assert len(_ok({"type": "label", "kind": "choice", "labels": labels, "pass": {"labels": ["l00"]}}).labels) == 25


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
    assert _resolved(YESNO) == {"type": "label", "kind": "yesno", "yes_means": None, "no_means": None,
                                "pass": {"labels": ["yes"]}, "debias": False}
    # A choice / levels without pass.labels has no verdict: its pass stays null.
    assert _resolved({**UTILITY, "pass": None})["pass"] is None
    assert _resolved({**UTILITY, "pass": {}})["pass"] is None
    assert _resolved({"type": "label", "kind": "yesno", "pass": {"labels": ["NO"]}})["pass"] == {"labels": ["no"]}
    assert _resolved({"type": "label", "kind": "yesno", "yes_means": "  a  stamp ", "no_means": "   "}) == {
        "type": "label", "kind": "yesno", "yes_means": "a stamp", "no_means": None, "pass": {"labels": ["yes"]},
        "debias": False}
    choice = _resolved({"type": "label", "kind": "choice", "labels": [" PG&E", {"label": "utility  bill", "means": " x  y "},
                                                     {"label": "c", "means": "  "}],
                        "pass": {"labels": ["C", "pg&e"]}})
    assert choice == {"type": "label", "kind": "choice",
                      "labels": [{"label": "PG&E", "means": None}, {"label": "utility bill", "means": "x y"},
                                 {"label": "c", "means": None}],
                      "pass": {"labels": ["PG&E", "c"]}, "debias": False}      # label order, canonical spelling
    levels = _resolved({"type": "label", "kind": "levels", "levels": ["low", "mid", "high"], "pass": {"labels": ["mid"]}})
    assert levels["levels"][1] == {"label": "mid", "means": None} and levels["pass"] == {"labels": ["mid"]}
    # The resolved form is a valid input, and resolving it again is the same.
    for answer in (choice, levels, _resolved(YESNO)):
        assert resolve(answer, criterion_type="llm") == answer
    # Two criteria differing only in pass order (or label spelling) resolve alike.
    assert _resolved({"type": "label", "kind": "choice", "labels": ["a", "b", "c"], "pass": {"labels": ["b", "a"]}}) == \
        _resolved({"type": "label", "kind": "choice", "labels": ["a", "b ", " c"], "pass": {"labels": ["a", "b"]}})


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
    assert (
        at_cap.kind == "letters"
        and at_cap.symbols == tuple(models_settings.FAST_DEFAULT_ALPHABET[:cap]))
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
    ratings = {"type": "label", "kind": "levels", "levels": list("GFEDCBA"), "pass": {"labels": ["A", "B"]}}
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
# rate_label
# ---------------------------------------------------------------------------


def test_a_judged_readout_passes_on_the_pass_labels():
    answer = _resolved(UTILITY)
    scheme = readout_scheme(answer, _fast(52))
    rated = rate_label(_readout({"A": 0.91, "B": 0.05, "C": 0.04}, coverage=0.98, unseen=0.004),
                       scheme, answer, judged=True)
    assert (rated["score"], rated["verdict"], rated["confidence"], rated["label"], rated["index"]) == \
        (scoring_settings.SCORE_HI, "PASS", 91, "utility bill", 0)
    assert rated["signal"] == 91
    assert rated["reason"] == ("Fast readout (no reasoning): 'utility bill' 0.9100, 'permit' 0.0500, "
                               "'other' 0.0400; P(pass) 0.9100.")
    # The distribution and P(pass) are the unit's (detail.unit), not detail.answer's.
    assert rated["detail"] == {
        "type": "label", "kind": "choice", "label": "utility bill", "index": 0, "confidence": 91,
        "source": "readout", "calibrated": False,
        "coverage": 0.98, "unseen_bound": 0.004, "readout": "letters", "tokens": 1, "stated_defaulted": None,
    }
    assert _p_pass(rated["unit"], answer) == 0.91
    assert _distribution(rated["unit"], answer) == {"utility bill": 0.91, "permit": 0.05, "other": 0.04}


def test_a_judged_fail_names_the_best_label_on_the_fail_side():
    answer = _resolved(LEVELS)          # poor, ok, good, great; pass ok (a middle band)
    scheme = readout_scheme(answer, _fast(52))
    rated = rate_label(_readout({"A": 0.1, "B": 0.3, "C": 0.45, "D": 0.15}), scheme, answer, judged=True)
    assert rated["verdict"] == "FAIL" and rated["score"] == scoring_settings.SCORE_LO
    assert rated["label"] == "good" and rated["index"] == 2
    assert rated["confidence"] == 70 >= 50
    assert _p_pass(rated["unit"], answer) == 0.3


@pytest.mark.parametrize("p_yes, verdict, label, confidence, stored", [
    (0.5, "FAIL", "no", 50, 0.5),            # a tie is FAIL
    (0.50004, "FAIL", "no", 50, 0.5),        # rounded first: stored 0.5, so FAIL everywhere
    (0.50006, "PASS", "yes", 50, 0.5001),
    (0.2, "FAIL", "no", 80, 0.2),
])
def test_the_verdict_is_read_from_the_rounded_pass_probability(p_yes, verdict, label, confidence, stored):
    answer = _resolved(YESNO)
    rated = rate_label(_readout({"A": p_yes, "B": 1 - p_yes}), readout_scheme(answer, _fast(52)), answer,
                       judged=True)
    assert (rated["verdict"], rated["label"], rated["confidence"]) == (verdict, label, confidence)
    assert _p_pass(rated["unit"], answer) == stored
    assert units_judging.judge_label(_p_pass(rated["unit"], answer)) == (
        rated["score"], rated["verdict"])


def test_an_unjudged_readout_reports_the_argmax_and_no_judgement():
    answer = _resolved({**UTILITY, "pass": None})
    rated = rate_label(_readout({"A": 0.2, "B": 0.4, "C": 0.4}), readout_scheme(answer, _fast(52)), answer,
                       judged=False)
    assert (rated["score"], rated["verdict"]) == (None, None)
    assert rated["label"] == "permit" and rated["confidence"] == 40 == rated["signal"]   # first on a tie
    assert rated["reason"] == ("Fast readout (no reasoning): 'permit' 0.4000, 'other' 0.4000, "
                               "'utility bill' 0.2000.")
    assert (
        "pass_probability" not in rated["detail"]
        and units_judging.bands(rated["unit"], None) is None)
    # rate_label's `judged` is the caller's predicate (CriterionInput.has_verdict): read with
    # judged=False, even an answer with a pass block reads no verdict.
    judged_answer = _resolved(UTILITY)
    assert rate_label(_readout({"A": 0.9, "B": 0.1}), readout_scheme(judged_answer, _fast(52)),
                      judged_answer, judged=False)["verdict"] is None


def test_calibration_platt_for_yesno_and_temperature_for_a_list():
    yes = _resolved(YESNO)
    cal = SimpleNamespace(temperature=2.0, bias=0.0)
    rated = rate_label(_readout({"A": 0.9, "B": 0.1}), readout_scheme(yes, _fast(52)), yes, judged=True,
                       calibration=cal)
    assert rated["detail"]["calibrated"] is True
    assert _distribution(rated["unit"], yes) == {"yes": 0.75, "no": 0.25}
    assert rated["confidence"] == 75
    choice = _resolved(UTILITY)
    rated = rate_label(_readout({"A": 0.8, "B": 0.2, "C": 0.0}), readout_scheme(choice, _fast(52)), choice,
                       judged=True, calibration=cal)
    assert rated["detail"]["calibrated"] is True
    assert _distribution(rated["unit"], choice) == {"utility bill": pytest.approx(2 / 3, abs=1e-4),
                                                    "permit": pytest.approx(1 / 3, abs=1e-4), "other": 0.0}


def test_a_codes_readout_is_never_calibrated_and_reports_its_tokens():
    answer = _resolved(_choice(60, pass_=["label 23"]))
    scheme = readout_scheme(answer, _fast(52))
    entries = [{"token": "3", "logprob": math.log(0.99), "top_logprobs": [
                    {"token": "3", "logprob": math.log(0.99)}, {"token": "4", "logprob": math.log(0.01)}]},
               {"token": "3", "logprob": 0.0, "top_logprobs": [{"token": "3", "logprob": 0.0}]}]
    readout = code_distribution(entries, scheme.code_lo, scheme.code_hi)
    rated = rate_label(readout, scheme, answer, judged=True, calibration=SimpleNamespace(temperature=2.0))
    assert rated["label"] == "label 23" and rated["verdict"] == "PASS"
    assert rated["detail"]["calibrated"] is False and rated["detail"]["readout"] == "codes"
    assert rated["detail"]["tokens"] == 2


def test_a_real_letters_readout():
    answer = _resolved(UTILITY)
    scheme = readout_scheme(answer, _fast(52))
    entry = {"token": "A", "logprob": math.log(0.9), "top_logprobs": [
        {"token": "A", "logprob": math.log(0.9)}, {"token": "[A", "logprob": math.log(0.04)},
        {"token": "B", "logprob": math.log(0.05)}, {"token": "x", "logprob": math.log(0.01)}]}
    rated = rate_label(option_distribution([entry], scheme.symbols), scheme, answer, judged=True)
    assert rated["label"] == "utility bill" and rated["detail"]["coverage"] == 0.99
    assert _distribution(rated["unit"], answer)["utility bill"] == round(0.94 / 0.99, 4)


# ---------------------------------------------------------------------------
# Stated answers
# ---------------------------------------------------------------------------


def test_match_label_and_the_stated_label_detail():
    answer = _resolved(UTILITY)
    for text in ("utility bill", "Utility  Bill", '"utility bill"', "[utility bill].", "  OTHER "):
        assert match_label(text, answer) in (0, 2)
    with pytest.raises(ValueError, match="is not one of the labels"):
        match_label("bill", answer)
    assert match_label("YES", _resolved(YESNO)) == 0
    parsed = {"score": scoring_settings.SCORE_HI, "verdict": "PASS", "confidence": 80,
              "reason": "r", "stated_defaulted": False, "label": "utility bill", "index": 0}
    assert stated_label_detail(parsed, answer, True) == {
        "type": "label", "kind": "choice", "label": "utility bill", "index": 0, "confidence": 80,
        "source": "stated", "calibrated": False, "coverage": None,
        "unseen_bound": None, "readout": None, "tokens": None, "stated_defaulted": False,
    }
    # Its one-hot distribution and P(pass) 1 / 0 are the unit's.
    assert _p_pass(llm_answers.stated_label_unit(parsed, answer, True), answer) == 1.0
    other_parsed = {**parsed, "index": 2, "label": "other", "stated_defaulted": True}
    other = stated_label_detail(other_parsed, answer, True)
    assert _p_pass(llm_answers.stated_label_unit(other_parsed, answer, True), answer) == 0.0
    assert other["stated_defaulted"] is True
    assert units_judging.bands(llm_answers.stated_label_unit(parsed, answer, False), None) is None


def test_the_box_gate_reads_yes_only():
    assert wants_boxes({"type": "label", "kind": "yesno", "label": "yes"})
    assert not wants_boxes({"type": "label", "kind": "yesno", "label": "no"})
    assert not wants_boxes({"type": "label", "kind": "choice", "label": "yes"})
    assert not wants_boxes(None)


# ---------------------------------------------------------------------------
# pick / combine
# ---------------------------------------------------------------------------


def _rated(answer, probs, *, judged=True):
    resolved = _resolved(answer)
    scheme = readout_scheme(resolved, _fast(52))
    return rate_label(_readout(dict(zip(scheme.symbols, probs))), scheme, resolved, judged=judged)


def _member(answer, probs, *, judged=True, **over):
    detail = _rated(answer, probs, judged=judged)["detail"]
    detail.update(over)
    return detail


def _combined(members: list, rule: str, answer: dict, judged: bool):
    """A level's ``(result unit, chosen)`` over rated members — what analysis.aggregate hands
    ``llm.answers.combine`` (``units.combining.combine`` / ``units.combining.pick``)."""
    block = _block(answer)
    unit = units_combining.combine([m["unit"] for m in members], rule, judged=judged,
                                   pass_indexes=answering.pass_indexes(answer, block))
    chosen = (units_combining.pick([m["unit"] for m in members], rule, judged=judged)
              if rule in ("any", "worst", "all") else None)
    return unit, chosen


def test_judged_any_and_worst_pick_by_the_members_verdicts():
    rated = [_rated(YESNO, [0.50004, 0.49996]), _rated(YESNO, [0.9, 0.1]), _rated(YESNO, [0.2, 0.8])]
    answer = _resolved(YESNO)
    assert [_p_pass(r["unit"], answer) for r in rated] == [0.5, 0.9, 0.2]
    member_units = [r["unit"] for r in rated]
    assert units_combining.pick(member_units, "any", judged=True) == 1
    assert units_combining.pick(member_units, "worst", judged=True) == 0     # 0.5 counts as failing
    assert units_combining.pick(member_units, "all", judged=True) == 0
    assert (
        units_combining.pick(member_units[1:2], "worst", judged=True) == 0)  # none fails: the first
    details = [r["detail"] for r in rated]
    unit, chosen = _combined(rated, "any", answer, True)
    any_ = combine(details, rule="any", answer=answer, judged=True, unit=unit, chosen=chosen)
    # The kept member's answer, whole — its own confidence and P(pass) (phase 3).
    assert any_ == details[1] and _p_pass(unit, answer) == 0.9
    unit, chosen = _combined(rated, "worst", answer, True)
    worst = combine(details, rule="worst", answer=answer, judged=True, unit=unit, chosen=chosen)
    assert worst == details[0] and _p_pass(unit, answer) == 0.5


def test_unjudged_order_by_type():
    levels = {"type": "label", "kind": "levels", "levels": ["low", "mid", "high"]}
    m = [_rated(levels, p, judged=False)["unit"] for p in ([0.1, 0.8, 0.1], [0.1, 0.1, 0.8], [0.8, 0.1, 0.1],
                                                          [0.1, 0.1, 0.8])]
    assert units_combining.pick(m, "any", judged=False) == 1
    assert units_combining.pick(m, "worst", judged=False) == 2
    yes = [_rated(YESNO, p, judged=False)["unit"] for p in ([0.2, 0.8], [0.7, 0.3])]
    assert units_combining.pick(yes, "any", judged=False) == 1
    assert units_combining.pick(yes, "worst", judged=False) == 0
    # The FIRST on a tie, both ways.
    twins = [_rated(YESNO, p, judged=False)["unit"] for p in ([0.9, 0.1], [0.8, 0.2])]
    assert (
        units_combining.pick(twins, "any", judged=False) == 0
        and units_combining.pick(twins, "worst", judged=False) == 0)
    choice = {**UTILITY, "pass": None}
    with pytest.raises(ValueError, match="aggregates by mean"):
        units_combining.pick(
            [_rated(choice, [1, 0, 0], judged=False)["unit"]] * 2, "any", judged=False)


def test_a_judged_mean_is_the_mixture_and_never_marginal():
    answer = _resolved(UTILITY)
    readout = _rated(UTILITY, [0.6, 0.3, 0.1])
    parsed = {"confidence": 90, "stated_defaulted": False, "index": 1}
    stated = {"detail": stated_label_detail(parsed, answer, True),
              "unit": llm_answers.stated_label_unit(parsed, answer, True)}
    unit, _ = _combined([readout, stated], "mean", answer, True)
    mean = combine([readout["detail"], stated["detail"]], rule="mean", answer=answer, judged=True, unit=unit)
    # The mixture's label and verdict (phase 3); its distribution is the unit's.
    assert _distribution(unit, answer) == {"utility bill": 0.3, "permit": 0.65, "other": 0.05}
    assert unit.passed is False and mean["label"] == "permit"
    # The mixture's P(pass), 0.3 (phase 3): FAIL, its confidence 100 × the FAIL side's 0.7.
    assert (
        units_judging.bands(unit, _block(answer)) == {"PASS": 0.3, "FAIL": 0.7}
        and mean["confidence"] == 70)
    assert mean["source"] == "mixed" and mean["calibrated"] is False and mean["tokens"] is None
    assert mean["coverage"] == 1.0 and mean["readout"] is None and mean["stated_defaulted"] is False
    assert list(mean) == ALWAYS                       # a mean level keeps no orders
    # A mean of stated members holds vote shares, its source stated.
    parsed0 = {**parsed, "index": 0}
    votes_members = [stated, stated, {"detail": stated_label_detail(parsed0, answer, True),
                                      "unit": llm_answers.stated_label_unit(parsed0, answer, True)}]
    votes_unit, _ = _combined(votes_members, "mean", answer, True)
    votes = combine([m["detail"] for m in votes_members], rule="mean", answer=answer, judged=True, unit=votes_unit)
    assert _distribution(votes_unit, answer) == {"utility bill": 0.3333, "permit": 0.6667, "other": 0.0}
    assert votes["source"] == "stated" and votes["coverage"] is None and votes["label"] == "permit"
    # The levels nest: the documents level combines the per-document means.
    docs_unit = units_combining.combine([unit, votes_unit], "mean", judged=True, pass_indexes=[0])
    docs = combine([mean, votes], rule="mean", answer=answer, judged=True, unit=docs_unit)
    assert docs["source"] == "mixed" and docs["label"] == "permit"
    with pytest.raises(ValueError):
        combine([mean], rule="sum", answer=answer, judged=True, unit=unit)
    with pytest.raises(ValueError):
        combine([], rule="mean", answer=answer, judged=True, unit=unit)
    with pytest.raises(ValueError, match="result unit"):
        combine([mean], rule="mean", answer=answer, judged=True)


def test_an_unjudged_choice_mean():
    choice = {**UTILITY, "pass": None}
    answer = _resolved(choice)
    members = [_rated(choice, [0.2, 0.7, 0.1], judged=False), _rated(choice, [0.6, 0.3, 0.1], judged=False)]
    unit, _ = _combined(members, "mean", answer, False)
    mean = combine([m["detail"] for m in members], rule="mean", answer=answer, judged=False, unit=unit)
    assert mean["label"] == "permit" and mean["confidence"] == 50 and "pass_probability" not in mean
    assert mean["source"] == "readout" and mean["readout"] == "letters"


# ---------------------------------------------------------------------------
# The declarations
# ---------------------------------------------------------------------------


def test_answer_detail_is_what_every_producer_emits():
    from results.specification import KINDS

    assert all(f.kind in KINDS for f in llm_answers.LABEL_DETAIL.values())
    keys = ALWAYS
    answer = _resolved(UTILITY)
    member = _rated(UTILITY, [0.5, 0.3, 0.2])
    unit, _ = _combined([member, member], "mean", answer, True)
    produced = [
        member["detail"],
        stated_label_detail({"confidence": 70, "stated_defaulted": False, "index": 1}, answer, True),
        combine([member["detail"], member["detail"]], rule="mean", answer=answer, judged=True, unit=unit),
    ]
    for detail in produced:
        assert list(detail) == keys
    nullable = {k for k, f in llm_answers.LABEL_DETAIL.items() if f.nullable}
    for detail in produced:
        assert {k for k, v in detail.items() if v is None} <= nullable


def test_the_answer_types_payload():
    """GET /answer-types: which types each criterion type takes, the caps, what
    detail.unit / detail.answer report, every type (a label's kinds under it)."""
    payload = llm_answers.answer_types_payload()
    assert list(payload) == ["criterion_types", "applies_to", "caps", "unit", "result", "types"]
    assert payload["criterion_types"] == {
        "llm": {"types": ["rating", "hits", "label", "value"], "default": "rating", "settable": True},
        "text": {"types": ["hits", "rating"], "default": "hits", "settable": True},
        "cv": {"types": ["rating"], "default": "rating", "settable": False},
        "detector": {"types": ["rating"], "default": "rating", "settable": False},
    }
    assert (
        payload["applies_to"] == config.ANSWER_APPLIES_TO
        and payload["unit"] == units_wording.UNIT_NOTE)
    assert payload["caps"] == {"hits_max": config.HITS_CAP, "min_labels": 2, "max_labels": config.ANSWER_MAX_LABELS,
                               "fast_max_labels": 900, "label_chars": 100, "means_chars": 500, "list_chars": 12000}
    assert list(payload["result"]["unit"]) == ["rating", "hits", "label", "value"]
    assert list(payload["result"]["unit"]["label"]) == list(units_detail.UNIT_DETAIL["label"])
    # A level's rule — and, phase 7b, a guided hits / label / value answer's any / all combine
    # (its unit tagged as a level's is, on an item too); a guided mean pools its calls into one
    # answer (rule C: untagged), and a guided rating's unit is never tagged.
    guided_when = ("an aggregate level, or a guided hits / label / value answer (detail.reference "
                   "applied) combined by options.reference.combine any / all, an item's unit "
                   "included")
    for type_ in ("hits", "label", "value"):
        assert payload["result"]["unit"][type_]["rule"]["when"] == guided_when, type_
    assert payload["result"]["unit"]["rating"]["rule"]["when"] == "an aggregate level"
    # The rating's distribution / bands keep their pre-7b wording; only hits names its guided calls.
    for key in ("distribution", "bands"):
        assert (payload["result"]["unit"]["rating"][key]["when"]
                == "a unit (an aggregate level reports its rule's result only)"), key
        assert "guided hits answer" in payload["result"]["unit"]["hits"][key]["when"], key
        assert "guided mean's pool" in payload["result"]["unit"]["hits"][key]["when"], key
    assert not any("passing" in fields for fields in payload["result"]["unit"].values())
    assert list(payload["result"]["answer"]["label"]) == list(llm_answers.LABEL_DETAIL)
    assert list(payload["result"]["answer"]["hits"]) == list(llm_answers.HITS_DETAIL)
    assert list(payload["result"]["answer"]["value"]) == list(llm_answers.VALUE_DETAIL)
    assert payload["result"]["answer"]["value"]["value"] == {
        "kind": "string_or_number", "description": llm_answers.VALUE_DETAIL["value"].description,
        "nullable": True}
    fields = payload["result"]["answer"]["label"]
    # The distribution and P(pass) are detail.unit's.
    assert "pass_probability" not in fields and "probabilities" not in fields
    assert fields["coverage"]["nullable"] is True and "nullable" not in fields["label"]
    assert list(payload["types"]) == list(taxonomy.ANSWER_TYPES)
    for name, spec in llm_answers.answer_specs().items():
        entry = payload["types"][name]
        assert entry == spec.as_dict()
        assert entry["accepts"] == config.ANSWER_ACCEPTS[name]
        assert entry["rules"] == list(ruleset.ANSWER_RULES[name])
        assert entry["judging"] == config.ANSWER_JUDGING[name]
        assert entry["readout"]["paths"] == config.ANSWER_READOUT_SUMMARY[name]
    assert payload["types"]["rating"]["aggregate"] == {"llm": {"by_hint": config.RATING_AGGREGATE_POINTER},
                                                       "text": ruleset.TEXT_RATING_AGGREGATE}
    assert payload["types"]["hits"]["aggregate"] == {
        "llm": ruleset.HITS_AGGREGATE, "text": ruleset.HITS_AGGREGATE}
    assert payload["types"]["label"]["aggregate"] == {"llm": ruleset.LABEL_AGGREGATE}
    assert payload["types"]["value"]["aggregate"] == {"llm": ruleset.VALUE_AGGREGATE}
    assert payload["types"]["value"]["defaults"] == {"format": taxonomy.VALUE_DEFAULT_FORMAT}
    assert payload["types"]["rating"]["defaults"] == {"pass": {"min": 7, "marginal_min": 4}}
    assert payload["types"]["hits"]["defaults"] == {"pass": {"min": 1}}
    kinds = payload["types"]["label"]["kinds"]
    assert list(kinds) == list(taxonomy.LABEL_KINDS)
    assert kinds["yesno"]["defaults"] == {"pass": {"labels": ["yes"]}} and kinds["choice"]["defaults"] == {}
    assert kinds["choice"]["accepts"] == config.ANSWER_ACCEPTS_KIND["choice"]
    assert kinds["yesno"]["answer_schema"]["properties"]["kind"]["const"] == "yesno"
    # score: false only leaves the overall verdict — on every type and kind it withholds nothing
    # (a choice / levels adds that its verdict needs pass.labels).
    assert config.ANSWER_ALLOWS_SCORE_FALSE == (
        "yes — leaves the overall verdict; its own answer, verdict and unit are reported")
    for name in taxonomy.ANSWER_TYPES:
        assert payload["types"][name]["allows"]["score_false"] == config.ANSWER_ALLOWS_SCORE_FALSE
        assert payload["types"][name]["judging"]["score_false"].startswith(config.ANSWER_SCORE_FALSE_JUDGING)
    assert kinds["yesno"]["allows"]["score_false"] == config.ANSWER_ALLOWS_SCORE_FALSE
    for kind in ("choice", "levels"):
        assert kinds[kind]["allows"]["score_false"] == config.ANSWER_ALLOWS_SCORE_FALSE_LIST
        assert kinds[kind]["allows"]["score_false"].startswith(config.ANSWER_ALLOWS_SCORE_FALSE)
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
    previous = use_registry(reg)
    yield reg
    use_registry(previous)


@pytest.fixture
def checked_in():
    reg = load_registry()
    previous = use_registry(reg)
    yield reg
    use_registry(previous)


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
    assert runtime.BODY_BUDGET_KIND == {"answer": "score"}
    assert "answer" not in _schema.TOKEN_KINDS        # no budget of its own in models.yaml


@pytest.mark.parametrize("model_id", ["lp", "np"])
def test_an_answer_call_holds_one_slot_and_is_never_measured(registry, monkeypatch, model_id):
    spec = registry.get(model_id)
    spec.limit.reset_peak()
    answer = _resolved(UTILITY)
    script = _Script(lambda p: _json_reply({"answer": "Permit", "confidence": 70, "reason": "a stamp"}))
    monkeypatch.setattr(transport, "_send", script)
    result = asyncio.run(calling.call_model(
        spec.body([{"role": "user", "content": "q"}], "answer"), label="answer/q",
        validator=label_validator("q", answer, True), model=spec))
    assert len(script.calls) == 1 and spec.limit.peak == 1
    assert result == {"score": scoring_settings.SCORE_LO, "verdict": "FAIL", "confidence": 70,
                      "reason": "a stamp", "stated_defaulted": False, "label": "permit", "index": 1}
    assert inference_naming.call_kind("answer/q") == "answer"
    assert {"answer", "escalate_answer"} <= set(inference_naming.CALL_KINDS)
    assert not {"answer", "escalate_answer"} & inference_measurement._SCORING_KINDS


def test_an_unknown_label_is_retried_then_unparsed(registry, monkeypatch):
    spec = registry.get("st")
    script = _Script(lambda p: _json_reply({"answer": "invoice", "confidence": 90, "reason": "r"}))
    monkeypatch.setattr(transport, "_send", script)
    with pytest.raises(exceptions.AnswerUnparsed):
        asyncio.run(calling.call_model(
            spec.body([{"role": "user", "content": "q"}], "answer"), label="escalate_answer/q",
            validator=label_validator("q", _resolved(UTILITY), True), model=spec))
    assert len(script.calls) == inference_settings.MAX_LLM_RETRIES


# ── the reasoned validator ────────────────────────────────────────────────


@pytest.mark.parametrize("written, label", [
    ("utility bill", "utility bill"), ("Utility  Bill", "utility bill"), ('"permit"', "permit"),
    ("[other]", "other"), (" OTHER.", "other"), ("'permit':", "permit"),
])
def test_the_label_validator_matches_by_label_key(written, label):
    parsed = label_validator("q", _resolved(UTILITY), True)({"answer": written, "confidence": 80, "reason": "r"})
    assert parsed["label"] == label
    assert parsed["verdict"] == ("PASS" if label == "utility bill" else "FAIL")


def test_the_label_validator_reads_json_scalars_as_label_text():
    numbers = _resolved({"type": "label", "kind": "levels", "levels": ["1", "2", "3", "2.5"], "pass": {"labels": ["3"]}})
    validate = label_validator("q", numbers, True)
    assert validate({"answer": 3, "confidence": 60})["label"] == "3"
    assert validate({"answer": 3.0, "confidence": 60})["label"] == "3"
    assert validate({"answer": 2.5, "confidence": 60})["label"] == "2.5"
    assert validate({"answer": "3", "confidence": 60})["verdict"] == "PASS"
    yes = label_validator("q", _resolved(YESNO), True)
    assert yes({"answer": True})["label"] == "yes" and yes({"answer": False})["label"] == "no"
    assert yes({"answer": "YES"})["verdict"] == "PASS"
    choice = label_validator("q", _resolved({"type": "label", "kind": "choice", "labels": ["true", "false"], "pass": {"labels": ["true"]}}),
                             True)
    for bad in ({"answer": True}, {"answer": None}, {"answer": ["true"]}, {"answer": {"x": 1}},
                {"answer": float("nan")}, {"no": "answer"}, ["answer"], {"answer": "maybe"}):
        with pytest.raises(ValueError):
            choice(bad)


def test_the_label_validator_confidence_and_judgement():
    validate = label_validator("q", _resolved(UTILITY), True)
    defaulted = validate({"answer": "permit"})
    assert defaulted["confidence"] == 50 and defaulted["stated_defaulted"] is True
    assert defaulted["reason"] == ""
    clamped = validate({"answer": "permit", "confidence": 140, "reason": 7})
    assert clamped["confidence"] == 100 and clamped["reason"] == "7"
    unjudged = label_validator("q", _resolved({**UTILITY, "pass": None}), False)
    out = unjudged({"answer": "other", "confidence": 65})
    assert (out["score"], out["verdict"], out["label"], out["index"]) == (None, None, "other", 2)
    # `judged` is the caller's predicate (CriterionInput.has_verdict): False reads no verdict.
    assert label_validator("q", _resolved(UTILITY), False)({"answer": "permit"})["verdict"] is None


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
    monkeypatch.setattr(transport, "_send", script)
    prompt = spec.fast_body([{"role": "user", "content": "x"}], max_tokens=scheme.max_tokens)
    readout = asyncio.run(inference_reading.call_readout(prompt, labels=scheme.symbols,
                                                         label="fast/q", model=spec,
                                                         codes=(scheme.code_lo, scheme.code_hi)))
    assert len(script.calls) == 1 and script.calls[0]["max_tokens"] == 3
    assert readout.sampled == "37" and readout.best() == "37" and readout.tokens == 2
    rated = rate_label(readout, scheme, answer, judged=True)
    assert rated["label"] == "label 27" and rated["verdict"] == "PASS"


def test_a_torn_codes_readout_is_the_codes_cap(registry, monkeypatch):
    spec = registry.get("lp")
    answer = _resolved(_choice(60))
    scheme = readout_scheme(answer, spec.fast)
    script = _Script(lambda p: _codes_reply([("2", 0.6), ("5", 0.35), ("3", 0.05)], [("3", 1.0)]))
    monkeypatch.setattr(transport, "_send", script)
    before = inference_metrics.readout_incomplete.labels(
        model="lp", kind="fast", reason="cap")._value.get()
    with pytest.raises(exceptions.ReadoutCapped) as info:
        asyncio.run(inference_reading.call_readout({"messages": []}, labels=scheme.symbols,
                                                   label="fast/q", model=spec,
                                                   codes=(scheme.code_lo, scheme.code_hi)))
    summary = info.value.summary
    assert summary.startswith("probability cap reached: the number answer (60 labels, over this model's "
                              "one-token label_cap 19) was not settled — 0.4 went to number groups the model "
                              "did not write and up to 0.0 to numbers not listed (fast.max_unseen_mass 0.02)")
    assert summary.endswith("; " + inference_wording.CODES_CAP_KNOBS) and len(script.calls) == 1
    assert (
        inference_metrics.readout_incomplete.labels(
            model="lp", kind="fast", reason="cap")._value.get()
        == before + 1)


def test_a_codes_readout_needs_the_codes_as_labels(registry, monkeypatch):
    monkeypatch.setattr(transport, "_send", _Script(lambda p: pytest.fail("posted")))
    with pytest.raises(ValueError, match="codes 10-12 as strings"):
        asyncio.run(inference_reading.call_readout({}, labels=("A", "B", "C"), label="fast/q",
                                                   model=registry.get("lp"), codes=(10, 12)))


def test_a_letters_readout_still_reads_one_token(registry, monkeypatch):
    spec = registry.get("lp")
    answer = _resolved(UTILITY)
    scheme = readout_scheme(answer, spec.fast)
    monkeypatch.setattr(transport, "_send", _Script(lambda p: _codes_reply([("B", 0.97), ("A", 0.03)])))
    readout = asyncio.run(
        inference_reading.call_readout({}, labels=scheme.symbols, label="fast/q", model=spec))
    assert readout.best() == "B" and isinstance(readout, common_logprobs.OptionReadout)


# ── the prompts ────────────────────────────────────────────────────────────


def _hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


P_YESNO = {"type": "label", "kind": "yesno", "yes_means": "a utility's logo is on the page"}
P_CHOICE = {"type": "label", "kind": "choice", "labels": ["utility bill", "permit",
                                         {"label": "other", "means": "another utility, or no issuer is shown"}],
            "pass": {"labels": ["utility bill"]}}
P_LEVELS = {"type": "label", "kind": "levels", "levels": ["unreadable", "poor", "ok", "sharp"], "pass": {"labels": ["ok", "sharp"]}}
P_GRADES = {"type": "label", "kind": "levels", "levels": list("GFEDCBA"), "pass": {"labels": ["A", "B", "C"]}}
P_MANY = {"type": "label", "kind": "choice", "labels": [f"utility {i}" for i in range(60)], "pass": {"labels": ["utility 0"]}}
IMG = ("ZmFrZQ==", "What kind of document is this page?")
PDF = ("ZmFrZQ==", "Which utility issued this bill?", "auto", "PG&E Total due $5")

# sha256 of json.dumps(build_llm_prompt(..., answer=<resolved>), sort_keys=True,
# ensure_ascii=False) on the checked-in models.yaml, pinned when phase 3 added
# the typed prompts. The wording is config.py § Prompt wording, "Typed answers"
# (LABEL_* / FAST_LABEL_*) and llm/prompts.py ANSWER_SCAFFOLD; regenerate on
# purpose, and say so.
LABEL_GOLDEN = [
    ("muse-glimmer", IMG, {}, P_YESNO, "3d397928015931f39e5b84b6b7bc619c96b43ba6415702cc83c95091ba5203c9"),
    ("muse-glimmer", PDF, {"document_kind": "pdf"}, P_CHOICE,
     "c0a4072fb449856deae281c7eced4e0532c03be0a4bbb64a441ccf31fdc67ac4"),
    ("muse-glimmer", IMG, {}, P_LEVELS, "f41fb22f5c88331df3111aefd6973a4abfeb18b24ac99577de49e08a5883f6e8"),
    ("qwen3.8-solo", IMG, {}, P_YESNO, "8a8ce48e212e0e95be45ab7ed4189e15d7b0553078c7f1004be21e3983bcfffa"),
    ("qwen3.8-solo", PDF, {"document_kind": "pdf"}, P_CHOICE,
     "0e19fa2804a066c2d1320bef7751bc3babbd96bf9f09912f9bc38aa8a5c901b3"),
    ("qwen3.8-solo", IMG, {}, P_LEVELS, "8309434e4c01f565a9b11efb54b2a6f0594fbc7c5c3deab9a35f8732b9b0dd82"),
    # A text-only entry on a page with an image: SCORING_ANSWER_TEXT_ONLY_SENTENCE.
    ("qwen3.5-4b", PDF, {"document_kind": "pdf"}, P_CHOICE,
     "100a77e03586c24d99d850d7959a70eeeb0cdd32da0807c4f3d270a5e0fd4f2a"),
]
# The fast typed readouts: letters, digits (a label is a letter) and number
# codes (over label_cap), and the text-only fast sentence.
FAST_LABEL_GOLDEN = [
    ("qwen3.8-solo", PDF, {"document_kind": "pdf"}, P_CHOICE, "letters",
     "8b79595a37b75daad21977eec9de37acad651cc3d8d5265d21a4ab8849a399c2"),
    ("qwen3.8-solo", IMG, {}, P_YESNO, "letters", "0c40dfcaafe3d8147ed69dbc8c928bd9c73853cfe52c65039b0dffc9c5a9b150"),
    ("qwen3.8-solo", IMG, {}, P_GRADES, "digits", "ad78dfc2baf7a7cdead607617871b8375213b93c55bd4f21780f65f3e045d5c4"),
    ("qwen3.8-solo", IMG, {}, P_MANY, "codes", "520e171d50207c4c9b6429141ed583d2d64d0f85dd1e8ca35fcfc109c8ede860"),
    ("qwen3.5-4b", PDF, {"document_kind": "pdf"}, P_LEVELS, "letters",
     "ad8f672e098050c6e9077fa6efa485bff3e9ac071f50f1700738fe4574a7a585"),
    # ZT-603 phase 5: a debiased answer's second readout — the same builder, the list reversed
    # (`A = no`, `B = yes`; `A = other`, … `C = utility bill`), every other byte as above.
    ("qwen3.8-solo", IMG, {"reverse": True}, P_YESNO, "letters",
     "1356a7e312579c3974ddb8f9190131a0988c6d5f82ec1be4e516e0789ab5a20d"),
    ("qwen3.8-solo", PDF, {"document_kind": "pdf", "reverse": True}, P_CHOICE, "letters",
     "96fb5dcb2cb531d8ad00b38d1d47354d9595d1ffe3f4748f7c7664a320a90923"),
]


@pytest.mark.parametrize("model_id, args, kwargs, answer, digest", LABEL_GOLDEN)
def test_the_reasoned_typed_prompt_is_pinned(checked_in, model_id, args, kwargs, answer, digest):
    prompt = build_llm_prompt(*args, **kwargs, model=checked_in.get(model_id), answer=_resolved(answer))
    assert _hash(prompt) == digest


@pytest.mark.parametrize("model_id, args, kwargs, answer, kind, digest", FAST_LABEL_GOLDEN)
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
    assert text.index("CRITERION:") < text.index(config.LABEL_HEADINGS["choice"])
    if style == "reasoned":
        assert text.endswith(json.dumps(ANSWER_SCAFFOLD, indent=2))
        assert '  - "other" — another utility, or no issuer is shown' in text
        assert list(ANSWER_SCAFFOLD) == ["answer", "confidence", "reason"]
    else:
        assert text.endswith(config.FAST_LABEL_INSTRUCTION["letters"])
        assert "  C = other — another utility, or no issuer is shown" in text


def test_strip_markers_leave_a_fast_typed_prompt_only(checked_in):
    spec = checked_in.get("qwen3.8-solo")
    answer = _resolved({"type": "label", "kind": "choice", "labels": ["<|think_low|>PG&E", {"label": "SCE",
                                                                          "means": "a <|think_on|>stamp"}],
                        "pass": {"labels": ["<|think_low|>PG&E"]}})
    fast = _text(build_llm_prompt(*IMG, model=spec, style="fast", answer=answer,
                                  scheme=readout_scheme(answer, spec.fast)))
    assert "<|think" not in fast and "  A = PG&E" in fast and "  B = SCE — a stamp" in fast
    reasoned = _text(build_llm_prompt(*IMG, model=spec, answer=answer))
    assert "<|think_low|>PG&E" in reasoned and "<|think_on|>" in reasoned
    yes = _resolved({"type": "label", "kind": "yesno", "yes_means": "<|think_high|>signed", "no_means": "blank<|think_on|>"})
    text = _text(build_llm_prompt(*IMG, model=spec, style="fast", answer=yes, scheme=readout_scheme(yes, spec.fast)))
    assert "  A = yes — signed" in text and "  B = no — blank" in text and "<|think" not in text


def test_a_codes_prompt_and_its_system_line(checked_in):
    spec = checked_in.get("qwen3.8-solo")
    answer = _resolved(P_MANY)
    prompt = build_llm_prompt(*IMG, model=spec, style="fast", answer=answer, scheme=readout_scheme(answer, spec.fast))
    assert prompt["messages"][0]["content"].endswith(prompt_wording.FAST_CODES_SYSTEM_LINE)
    text = _text(prompt)
    assert "  10 = utility 0" in text and "  69 = utility 59" in text
    assert text.endswith(config.FAST_LABEL_INSTRUCTION["codes"])


def test_the_typed_prompt_refusals(checked_in):
    from prompt.exemplar import ReferenceExample

    spec = checked_in.get("qwen3.8-solo")
    # A typed answer takes references (ZT-603 phase 7b): the examples open the prompt
    # (test_reference_guidance.py pins the bytes).
    example = ReferenceExample("x", "PASS", None, "", "ZmFrZQ==",
                               answer={"type": "label", "kind": "yesno", "label": "yes"})
    guided = build_llm_prompt(*IMG, model=spec, answer=_resolved(P_YESNO), references=[example])
    assert guided["messages"][1]["content"][0]["text"].startswith(
        "REFERENCE EXAMPLE — in this reference 'x' was 'yes' (PASS);")
    with pytest.raises(ValueError, match="needs its readout scheme"):
        build_llm_prompt(*IMG, model=spec, style="fast", answer=_resolved(P_YESNO))
    with pytest.raises(ValueError, match="no fast block"):
        build_llm_prompt(*IMG, model=checked_in.get("muse-glimmer"), style="fast", answer=_resolved(P_YESNO),
                         scheme=readout_scheme(_resolved(P_YESNO), spec.fast))


# ===========================================================================
# The request (api/): the field, its rules, resolve(), identity, the
# readout scheme at submit, the payload round trip
# ===========================================================================

from api import schemas as api_schemas  # noqa: E402 — the module whose ANSWER_MAX_LABELS a test patches
from api.criterion_options import default_aggregate, identity  # noqa: E402
from api.schemas import AssessRequest, CriterionInput, check_model_rules  # noqa: E402
from common import validation  # noqa: E402

TXT_DOC = {"type": "text", "data": "Total due $5"}


def _request_error(*criteria, **request) -> str:
    """The 400 a request with ``criteria`` gets (``validation_message``)."""
    with pytest.raises(ValidationError) as info:
        AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": list(criteria), **request})
    return validation.validation_message(info.value)


def _c(name="q", score=True, **options) -> dict:
    return {"name": name, "score": score, "options": options}


def _choice_answer(labels, pass_=None) -> dict:
    out = {"type": "label", "kind": "choice", "labels": labels}
    if pass_ is not None:
        out["pass"] = {"labels": pass_}
    return out


A = "options.answer: "
_LABELS = ["utility bill", "permit"]

_ACC = config.ANSWER_ACCEPTS
_ACC_KIND = config.ANSWER_ACCEPTS_KIND
_YESNO = {"type": "label", "kind": "yesno"}
_LEVELS_LH = {"type": "label", "kind": "levels", "levels": ["low", "high"]}

REQUEST_400 = [
    # The shape checks, through the whole request: pydantic's location + config's sentence.
    (_c(answer="yes"), A + config.ANSWER_SHAPE.format(null_means=config.ANSWER_NULL_MEANS["llm"],
                                                      accepts=config.CRITERION_ACCEPTS["llm"], got="'yes'")),
    (_c(answer={"type": "maybe"}), A + config.ANSWER_TYPE_UNKNOWN.format(
        types="rating, hits, label or value", criterion_accepts=config.CRITERION_ACCEPTS["llm"], got="'maybe'")),
    (_c(answer={"type": "label", "kind": "yesno", "labels": ["a", "b"]}),
     A + config.ANSWER_LIST_KEY.format(key="labels", what="label yesno", hint=config.ANSWER_LIST_KEY_HINTS["yesno"],
                                       accepts=_ACC_KIND["yesno"])),
    (_c(answer={"type": "label", "kind": "choice", "labels": ["a", 3], "pass": {"labels": ["a"]}}),
     A + config.ANSWER_LABEL_SHAPE.format(key="labels", i=1, got="3", accepts=_ACC_KIND["choice"])),
    (_c(answer=_choice_answer(["a", "  "], ["a"])),
     A + config.ANSWER_LABEL_BLANK.format(key="labels", i=1, max=config.ANSWER_LABEL_MAX_CHARS, accepts=_ACC_KIND["choice"])),
    (_c(answer=_choice_answer(["a", "()"], ["a"])),
     A + config.ANSWER_LABEL_BLANK.format(key="labels", i=1, max=config.ANSWER_LABEL_MAX_CHARS, accepts=_ACC_KIND["choice"])),
    (_c(answer=_choice_answer(["...", "a"], ["a"])),
     A + config.ANSWER_LABEL_BLANK.format(key="labels", i=0, max=config.ANSWER_LABEL_MAX_CHARS, accepts=_ACC_KIND["choice"])),
    (_c(answer=_choice_answer(["a", "x" * 101], ["a"])),
     A + config.ANSWER_LABEL_TOO_LONG.format(key="labels", i=1, n=101, max=config.ANSWER_LABEL_MAX_CHARS, accepts=_ACC_KIND["choice"])),
    (_c(answer=_choice_answer(["PG&E\nB = SCE", "SDG&E"], ["SDG&E"])),
     A + config.ANSWER_TEXT_CONTROL.format(where="labels[0]", code=10, accepts=_ACC_KIND["choice"])),
    (_c(answer=_choice_answer([{"label": "a", "means": "one\ttwo"}, "b"], ["a"])),
     A + config.ANSWER_TEXT_CONTROL.format(where="labels[0].means", code=9, accepts=_ACC_KIND["choice"])),
    (_c(answer={**_YESNO, "no_means": "gas\nor water"}),
     A + config.ANSWER_TEXT_CONTROL.format(where="no_means", code=10, accepts=_ACC_KIND["yesno"])),
    (_c(answer={**_YESNO, "yes_means": "x" * 501}),
     A + config.ANSWER_MEANS_TOO_LONG.format(where="yes_means", n=501, max=config.ANSWER_MEANS_MAX_CHARS, accepts=_ACC_KIND["yesno"])),
    (_c(answer=_choice_answer(["a"], ["a"])), A + config.ANSWER_TOO_FEW_LABELS.format(key="labels", min=2, n=1, accepts=_ACC_KIND["choice"])),
    (_c(answer=_choice_answer([{"label": f"l{i}", "means": "m" * 500} for i in range(25)], ["l0"])),
     A + config.ANSWER_LIST_TOO_LONG.format(n=25 * 2 + 15 * 1 + 25 * 500, max=config.ANSWER_LIST_MAX_CHARS, accepts=_ACC_KIND["choice"])),
    (_c(answer=_choice_answer(["(A)", "a"], ["a"])),
     A + config.ANSWER_LABELS_DUPLICATE.format(key="labels", a="(A)", b="a", accepts=_ACC_KIND["choice"])),
    (_c(answer=_choice_answer(["utility  bill", "Utility bill"], ["utility bill"])),
     A + config.ANSWER_LABELS_DUPLICATE.format(key="labels", a="utility  bill", b="Utility bill", accepts=_ACC_KIND["choice"])),
    (_c(answer=_choice_answer(_LABELS, ["invoice"])), A + config.ANSWER_PASS_UNKNOWN.format(name="invoice", accepts=_ACC_KIND["choice"])),
    (_c(answer=_choice_answer(["ok", "bad"], ["ok", "OK"])), A + config.ANSWER_PASS_DUPLICATE.format(a="ok", b="OK", accepts=_ACC_KIND["choice"])),
    (_c(answer=_choice_answer(_LABELS, _LABELS)), A + config.ANSWER_PASS_ALL.format(accepts=_ACC_KIND["choice"])),
    (_c(answer={**_YESNO, "pass": {"labels": ["yes", "no"]}}), A + config.ANSWER_PASS_ALL.format(accepts=_ACC_KIND["yesno"])),
    # A rating's pass block: its lines in range, in order (naming a default line).
    (_c(answer={"type": "rating", "pass": {"min": 11}}),
     A + config.RATING_PASS_OUT_OF_RANGE.format(key="min", got="11", accepts=_ACC["rating"])),
    (_c(answer={"type": "rating", "pass": {"marginal_min": True}}),
     A + config.ANSWER_FIELD_TYPE.format(key="pass.marginal_min", expected=config.ANSWER_FIELD_EXPECTED["pass_rating"],
                                         got="true", accepts=_ACC["rating"])),
    (_c(answer={"type": "rating", "pass": {"min": 5, "marginal_min": 6}}),
     A + config.RATING_PASS_ORDER.format(marginal_min="6", marginal_default="", min="5", min_default="",
                                         accepts=_ACC["rating"])),
    (_c(answer={"type": "rating", "pass": {"marginal_min": 8}}),
     A + config.RATING_PASS_ORDER.format(marginal_min="8", marginal_default="", min="7",
                                         min_default=config.RATING_PASS_DEFAULT_MARK, accepts=_ACC["rating"])),
    (_c(answer={"type": "rating", "pass": {"min": 3}}),
     A + config.RATING_PASS_ORDER.format(marginal_min="4", marginal_default=config.RATING_PASS_DEFAULT_MARK,
                                         min="3", min_default="", accepts=_ACC["rating"])),
    # A hits count (pass.min, up_to): a whole number 1..HITS_CAP.
    (_c(answer={"type": "hits", "pass": {"min": 0}}),
     A + config.HITS_OUT_OF_RANGE.format(key="pass.min", got=0, max=config.HITS_CAP, env=config.HITS_CAP_ENV,
                                         accepts=_ACC["hits"])),
    (_c(score=False, answer={"type": "hits", "up_to": config.HITS_CAP + 1}),
     A + config.HITS_OUT_OF_RANGE.format(key="up_to", got=config.HITS_CAP + 1, max=config.HITS_CAP,
                                         env=config.HITS_CAP_ENV, accepts=_ACC["hits"])),
    (_c(answer={"type": "hits", "pass": {"min": 2.0}}),
     A + config.ANSWER_FIELD_TYPE.format(key="pass.min", expected=config.ANSWER_FIELD_EXPECTED["pass_hits"],
                                         got="2.0", accepts=_ACC["hits"])),
    # The LLMOptions model validator ("options: …").
    (_c(hint="quality", answer=_YESNO),
     "options: " + config.ANSWER_HINT_REFUSED.format(hint="quality", type="label yesno")),
    (_c(hint="presence", answer=_choice_answer(_LABELS, ["permit"])),
     "options: " + config.ANSWER_HINT_REFUSED.format(hint="presence", type="label choice")),
    (_c(hint="quality", answer={"type": "hits"}),
     "options: " + config.ANSWER_HINT_REFUSED.format(hint="quality", type="hits")),
    # hint belongs to the rating alone: auto too is refused on a typed answer (ZT-603).
    (_c(hint="auto", answer=_YESNO),
     "options: " + config.ANSWER_HINT_REFUSED.format(hint="auto", type="label yesno")),
    (_c(hint="auto", answer={"type": "hits"}),
     "options: " + config.ANSWER_HINT_REFUSED.format(hint="auto", type="hits")),
    (_c(boxes=True, answer=_choice_answer(_LABELS, ["permit"])),
     "options: " + config.ANSWER_BOXES_REFUSED.format(type="label choice")),
    (_c(boxes=True, answer={**_LEVELS_LH, "pass": {"labels": ["high"]}}),
     "options: " + config.ANSWER_BOXES_REFUSED.format(type="label levels")),
    (_c(boxes=True, answer={"type": "hits"}), "options: " + config.ANSWER_BOXES_REFUSED.format(type="hits")),
    # A label on text: the text field validator, text's accepted types.
    ({"name": "q", "type": "text", "options": {"answer": _YESNO}},
     A + config.TEXT_ANSWER_TYPE_REFUSED.format(
         type="label", why=config.TEXT_ANSWER_TYPE_WHY["label"],
         criterion_accepts=config.CRITERION_ACCEPTS["text"], accepts_hits=_ACC["hits"],
         accepts_rating=_ACC["rating"])),
    # CriterionInput (the raise site adds the location): cv / detector state their fixed rating.
    ({"name": "q", "type": "detector", "options": {"answer": _YESNO}},
     "options.answer: " + config.ANSWER_FIXED_RATING["detector"]),
    ({"name": "sharpness", "type": "cv", "options": {"answer": _YESNO}},
     "options.answer: " + config.ANSWER_FIXED_RATING["cv"]),
    # ZT-603 phase 7b: a choice without pass.labels combines its guided calls by mean only.
    (_c(score=False, reference={"combine": "any"}, answer=_choice_answer(_LABELS)),
     "options: " + config.REFERENCE_COMBINE_REFUSED.format(
         combine="any", what="a label choice", rules="mean", why=config.REFERENCE_COMBINE_WHY["choice"])),
    (_c(score=False, reference={"combine": "all"}, answer=_choice_answer(_LABELS)),
     "options: " + config.REFERENCE_COMBINE_REFUSED.format(
         combine="all", what="a label choice", rules="mean", why=config.REFERENCE_COMBINE_WHY["choice"])),
    (_c(answer=_choice_answer(_LABELS)),
     A + config.ANSWER_PASS_REQUIRED.format(name="q", kind="choice", accepts=_ACC_KIND["choice"])),
    (_c(answer={**_choice_answer(_LABELS), "pass": None}),
     A + config.ANSWER_PASS_REQUIRED.format(name="q", kind="choice", accepts=_ACC_KIND["choice"])),
    (_c(answer={**_choice_answer(_LABELS), "pass": {}}),
     A + config.ANSWER_PASS_REQUIRED.format(name="q", kind="choice", accepts=_ACC_KIND["choice"])),
    (_c(answer=_LEVELS_LH), A + config.ANSWER_PASS_REQUIRED.format(name="q", kind="levels",
                                                                   accepts=_ACC_KIND["levels"])),
    # up_to (any llm hits answer): never under pass.min, never with a mean level.
    (_c(answer={"type": "hits", "pass": {"min": 5}, "up_to": 3}),
     A + config.HITS_UP_TO_BELOW_PASS.format(name="q", up_to=3, min=5, accepts=_ACC["hits"])),
    (_c(score=False, answer={"type": "hits", "pass": {"min": 5}, "up_to": 4}),
     A + config.HITS_UP_TO_BELOW_PASS.format(name="q", up_to=4, min=5, accepts=_ACC["hits"])),
    (_c(aggregate="mean", answer={"type": "hits", "up_to": 9}),
     "options.aggregate: " + config.HITS_UP_TO_MEAN.format(name="q", accepts=_ACC["hits"])),
    (_c(score=False, aggregate={"documents": "mean"}, answer={"type": "hits", "up_to": 9}),
     "options.aggregate: " + config.HITS_UP_TO_MEAN.format(name="q", accepts=_ACC["hits"])),
    # An empty pass: "nothing could PASS", whatever score says.
    (_c(answer=_choice_answer(_LABELS, [])),
     A + config.ANSWER_PASS_EMPTY.format(name="q", accepts=_ACC_KIND["choice"])),
    (_c(score=False, answer=_choice_answer(_LABELS, [])),
     A + config.ANSWER_PASS_EMPTY.format(name="q", accepts=_ACC_KIND["choice"])),
    (_c(score=False, aggregate="any", answer=_choice_answer(_LABELS)),
     "options.aggregate: " + config.ANSWER_UNJUDGED_CHOICE_MEAN_ONLY.format(name="q", accepts=_ACC_KIND["choice"])),
    (_c(score=False, aggregate={"documents": "worst"}, answer=_choice_answer(_LABELS)),
     "options.aggregate: " + config.ANSWER_UNJUDGED_CHOICE_MEAN_ONLY.format(name="q", accepts=_ACC_KIND["choice"])),
    (_c(answer=_choice_answer(_LABELS, ["permit"]), aggregate="sum"),
     "options: " + config.AGGREGATE_RULE_REFUSED.format(rule="sum", type="label", why="labels do not add",
                                                        accepts=_ACC_KIND["choice"])),
    # A caller's "pass_" is an unknown key, never the field's name.
    (_c(answer={"type": "label", "kind": "choice", "labels": _LABELS, "pass_": {"labels": ["permit"]}}),
     A + config.ANSWER_UNKNOWN_KEY.format(key="pass_", what="label choice", accepts=_ACC_KIND["choice"])),
]


@pytest.mark.parametrize("criterion, fragment", REQUEST_400)
def test_every_request_400_reads_as_its_config_sentence(checked_in, criterion, fragment):
    message = _request_error(criterion)
    assert fragment in message, message
    # Never pydantic's union-branch tag, never a doubled location.
    for tag in (*taxonomy.ANSWER_TYPES, *taxonomy.LABEL_KINDS):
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
        _c("no hint", answer={"type": "label", "kind": "yesno"}),
        _c("yesno boxes", boxes=True, answer={"type": "label", "kind": "yesno", "pass": {"labels": ["no"]}}),
        _c("unjudged yesno boxes", score=False, boxes=True, aggregate="any", answer={"type": "label", "kind": "yesno"}),
        _c("unjudged levels", score=False, aggregate={"pages": "any", "documents": "worst"},
           answer={"type": "label", "kind": "levels", "levels": ["low", "mid", "high"]}),
        # score: false with no geometry: a typed answer reports its label.
        _c("unjudged choice", score=False, answer=_choice_answer(_LABELS)),
        _c("unjudged mean", score=False, aggregate="mean", answer=_choice_answer(_LABELS)),
        {"name": "depends", "depends_on": "no hint", "options": {"answer": _choice_answer(_LABELS, ["permit"])}},
        _c("label item", answer=_choice_answer([{"label": "x"}, {"label": "y", "means": None}], ["x"])),
        _c("null fields", answer={"type": "label", "kind": "yesno", "yes_means": None, "no_means": None, "pass": None}),
        # score: false only leaves the overall: a pass block is accepted under it, on every type.
        _c("choice pass, score false", score=False, answer=_choice_answer(_LABELS, ["permit"])),
        _c("yesno pass, score false", score=False, answer={**_YESNO, "pass": {"labels": ["no"]}}),
        _c("hits pass, score false", score=False, answer={"type": "hits", "pass": {"min": 2}}),
        # up_to on a judged count: at or above pass.min, by any / worst / sum.
        _c("hits up_to", answer={"type": "hits", "up_to": 20}),
        _c("hits up_to at min", aggregate="worst", answer={"type": "hits", "pass": {"min": 4}, "up_to": 4}),
    ]})
    assert [c.reports_answer() for c in ok.criteria] == [True] * 14
    # ZT-603 phase 7b: every criterion the model answers can be guided, every answer type.
    assert all(c.guided_by_llm() for c in ok.criteria)
    # hint belongs to the rating alone: a typed answer's echo shows it null (unset) and its
    # options_used carries none.
    for c in ok.criteria:
        assert c.model_dump()["options"]["hint"] is None and "hint" not in c.resolved_options()
    by_name = {c.name: c for c in ok.criteria}
    # Whether a criterion has its own verdict is its answer's, never its score.
    assert by_name["unjudged yesno boxes"].has_verdict() and by_name["unjudged levels"].has_verdict() is False
    assert by_name["unjudged choice"].has_verdict() is False
    assert by_name["choice pass, score false"].has_verdict() and by_name["hits pass, score false"].has_verdict()
    assert by_name["choice pass, score false"].resolved_options()["answer"]["pass"] == {"labels": ["permit"]}
    # A rating under score: false with nothing to locate is accepted too (it is judged and
    # reported; only the overall leaves it out) — the "would return nothing" refusal is gone.
    rating = AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _c(score=False), _c("pass block", score=False, answer={"type": "rating", "pass": {}})]})
    assert all(c.has_verdict() for c in rating.criteria)


def test_a_verdictless_choice_needs_score_false(checked_in):
    """A choice / levels without pass.labels has no verdict, so it cannot count toward the
    overall: with score true it is the reworded ANSWER_PASS_REQUIRED; with score false it runs
    and reports its label without a verdict."""
    message = _request_error(_c(answer=_choice_answer(_LABELS)))
    assert A + config.ANSWER_PASS_REQUIRED.format(name="q", kind="choice", accepts=_ACC_KIND["choice"]) in message
    assert "has no verdict, so it cannot count toward the overall verdict" in message
    assert "classify without judging" not in message
    ok = AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _c(score=False, answer=_choice_answer(_LABELS))]})
    assert ok.criteria[0].has_verdict() is False


def test_depends_on_a_score_false_gate_and_never_a_verdictless_one(checked_in):
    """depends_on may name a score: false criterion (it has its own verdict); one with no verdict
    (a choice / levels without pass.labels) is the reworded 400."""
    ok = AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _c("gate", score=False, answer={"type": "label", "kind": "yesno"}),
        {"name": "rated", "depends_on": "gate", "options": {}},
        _c("hits gate", score=False, answer={"type": "hits", "pass": {"min": 2}}),
        {"name": "after hits", "depends_on": "hits gate", "options": {}},
        _c("rating gate", score=False),
        {"name": "after rating", "depends_on": "rating gate", "options": {}},
    ]})
    assert [c.depends_on for c in ok.criteria][1::2] == ["gate", "hits gate", "rating gate"]
    message = _request_error(
        _c("kind", score=False, answer=_choice_answer(_LABELS)),
        {"name": "rated", "depends_on": "kind", "options": {}})
    assert config.DEPENDS_ON_NO_VERDICT.format(name="rated", target="kind") in message
    assert "score: false" not in config.DEPENDS_ON_NO_VERDICT


def test_a_text_only_request_takes_an_unjudged_typed_answer(checked_in):
    from api.assess import _check_documents
    from documents.receipt import Upload

    text = [Upload(raw=b"Total due $5", filename="t.txt", declared=None)]
    req = AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _c("kind", score=False, answer=_choice_answer(_LABELS))]})
    _check_documents(req, text)                          # a label needs no page image
    # score: false no longer asks for a page image: a criterion that would locate is evaluated
    # as with score: true (its box loop skips a page with no image), never refused.
    located = AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": [
        _c("where", score=False, boxes=True, hint="presence")]})
    _check_documents(located, text)


ROUND_TRIP = [
    {"name": "judged yesno", "options": {"answer": {"type": "label", "kind": "yesno"}}},
    {"name": "score false yesno", "score": False, "options": {"answer": {"type": "label", "kind": "yesno", "no_means": " gas  bill "}}},
    {"name": "unjudged choice", "score": False, "options": {"answer": {"type": "label", "kind": "choice",
                                                                         "labels": ["a", "b"]}}},
    {"name": "choice", "options": {"answer": {"type": "label", "kind": "choice", "labels": [
        " PG&E", {"label": "SCE", "means": "  Southern  California Edison "}, {"label": "other"}],
        "pass": {"labels": ["sce", "pg&e"]}}}},
    {"name": "levels band", "options": {"answer": {"type": "label", "kind": "levels", "levels": ["poor", "ok", "good", "great"],
                                                    "pass": {"labels": ["ok", "good"]}}}},
    {"name": "rating", "options": {"answer": {"type": "rating"}}},
    {"name": "unset", "options": {}},
]


def test_typed_criteria_round_trip_through_the_payload(checked_in):
    from documents.receipt import SubmittedDocument
    from jobs.payloads import build_assess_payload

    req = AssessRequest.model_validate({"documents": [TXT_DOC], "criteria": ROUND_TRIP})
    payload = build_assess_payload(req, [SubmittedDocument(b"x", "t.txt", None, "txt", 1)])
    dumped = json.loads(json.dumps(payload["criteria"]))
    again = [CriterionInput.model_validate(c) for c in dumped]
    assert [c.resolved_options() for c in again] == [c.resolved_options() for c in req.criteria]
    assert [c.model_dump() for c in again] == payload["criteria"]
    # The alias is the dumped key; null everywhere it was not sent.
    assert dumped[3]["options"]["answer"]["pass"] == {"labels": ["sce", "pg&e"]} and "pass_" not in json.dumps(dumped)
    assert [c["options"]["answer"] for c in dumped][5:] == [{"type": "rating", "pass": None}, None]
    assert all("answer" in c["options"] for c in dumped)
    # options_used.answer is itself a valid input, resolving to itself (resolve() is the
    # canonical valid-input form).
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
    assert judged["answer"] == {"type": "label", "kind": "yesno", "yes_means": None, "no_means": None, "pass": {"labels": ["yes"]},
                                "debias": False}
    assert judged["aggregate"] == ruleset.LABEL_AGGREGATE["judged"]
    # score: false resolves exactly as score: true: a yesno keeps its default pass and the
    # judged aggregate; only a choice / levels without pass.labels has no verdict.
    score_false = by_name["score false yesno"].resolved_options()
    assert score_false["answer"] == {"type": "label", "kind": "yesno", "yes_means": None, "no_means": "gas bill",
                                     "pass": {"labels": ["yes"]}, "debias": False}
    assert score_false["aggregate"] == ruleset.LABEL_AGGREGATE["judged"]
    unjudged = by_name["unjudged choice"].resolved_options()
    assert (
        unjudged["answer"]["pass"] is None
        and unjudged["aggregate"] == ruleset.LABEL_AGGREGATE["unjudged"])
    choice = by_name["choice"].resolved_options()["answer"]
    assert choice == {"type": "label", "kind": "choice", "labels": [
        {"label": "PG&E", "means": None}, {"label": "SCE", "means": "Southern California Edison"},
        {"label": "other", "means": None}], "pass": {"labels": ["PG&E", "SCE"]}, "debias": False}   # label order
    # The model keeps what was sent (a dump re-validates; resolve() fills in).
    assert by_name["judged yesno"].options.answer.pass_ is None
    assert by_name["rating"].resolved_options()["answer"] == {
        "type": "rating", "pass": {
            "min": scoring_settings.SCORE_PASS_MIN,
            "marginal_min": scoring_settings.SCORE_MARGINAL_MIN}}
    assert by_name["rating"].resolved_options()["aggregate"] == default_aggregate("llm", "auto")
    # Always carried (ZT-603 phase 3b): unset is the default bands.
    default = {
        "type": "rating",
        "pass": {
            "min": scoring_settings.SCORE_PASS_MIN,
            "marginal_min": scoring_settings.SCORE_MARGINAL_MIN}}
    assert by_name["unset"].resolved_options()["answer"] == default
    assert CriterionInput.model_validate({"name": "x"}).resolved_options()["answer"] == default


def _identity(options: dict, score: bool = True) -> dict:
    c = CriterionInput.model_validate({"name": "q", "score": score, "options": options})
    return identity(c.resolved_options(), c.type)


def test_identity_compares_the_canonical_answer(checked_in):
    assert _identity({"answer": {"type": "rating"}}) == _identity({})
    assert _identity({"answer": _choice_answer([" PG&E", "SCE"], ["SCE"])}) == \
        _identity({"answer": _choice_answer(["PG&E", "SCE"], ["sce"])})
    assert _identity({"answer": _choice_answer(["PG&E", "SCE"], ["SCE"])}) == \
        _identity({"answer": _choice_answer([{"label": "PG&E"}, {"label": "SCE", "means": None}], ["SCE"])})
    assert _identity({"answer": {"type": "label", "kind": "yesno", "pass": {"labels": ["yes"]}}}) == _identity({"answer": {"type": "label", "kind": "yesno"}})
    assert _identity({"answer": _choice_answer(["a", "b", "c"], ["b", "a"])}) == \
        _identity({"answer": _choice_answer(["a", "b", "c"], ["a", "b"])})
    # A different pass, or a typed answer against the rating, is another question.
    assert _identity({"answer": _choice_answer(["a", "b", "c"], ["a"])}) != \
        _identity({"answer": _choice_answer(["a", "b", "c"], ["b"])})
    assert _identity({"answer": {"type": "label", "kind": "yesno"}}) != _identity({})
    # model / mode stay out of it, as before.
    assert _identity({"model": "qwen3.8-solo", "mode": "fast", "answer": {"type": "label", "kind": "yesno"}}) == \
        _identity({"answer": {"type": "label", "kind": "yesno"}})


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

from test_fast_mode import _png, readout_response  # noqa: E402
from analysis import pipeline as analysis_pipeline  # noqa: E402
from documents import loading  # noqa: E402
from results.specification import with_metric  # noqa: E402
from usage import ledger  # noqa: E402

E2E = {
    "default": "quick",
    "models": {
        "quick": _model_entry("quick", fast=QUICK),                                  # label_cap 19
        "wide": _model_entry("wide", fast={**QUICK, "top_logprobs": 64}),           # label_cap 52
        "picky": _model_entry("picky", fast={**QUICK, "escalate_below": {"label": {"choice": 95}}}),
        "reasoner": _model_entry("reasoner"),                                        # the escalation model
    },
}
_SYMBOL = re.compile(r"^  (\S+) = (.*?)(?: — .*)?$", re.M)
_LISTED = re.compile(r'^  - (".*?")(?: — .*)?$', re.M)


@pytest.fixture
def e2e(monkeypatch):
    from llm import boxes as llm_boxes

    reg = parse_registry(E2E, env={models_settings.ESCALATION_MODEL_ENV: "reasoner"})
    previous = use_registry(reg)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_REFINE", False)
    monkeypatch.setattr(llm_boxes, "LLM_BBOX_GRIDLINES", False)
    rows: list[dict] = []

    class Store:
        async def record(self, row):
            rows.append(row)

    monkeypatch.setattr(ledger, "usage_store", Store())
    yield rows
    use_registry(previous)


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
        spec = transport._target.get()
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
        elif config.LABEL_INSTRUCTION in _user_of(prompt):
            first = json.loads(_LISTED.search(_user_of(prompt)).group(1))
            label, confidence, reason = self.answers.get(name, (first, 80, "I read it."))
            body = {"answer": label, "confidence": confidence, "reason": reason}
        else:
            body = {"score": 8, "verdict": "PASS", "confidence": 80, "reason": "rated"}
        return {"choices": [{"message": {"content": json.dumps(body)}, "finish_reason": "stop"}]}


def _run(criteria, raw=None, **kw) -> dict:
    doc = loading.load_document_bytes(raw or _png(), "p.png", None, keep_source=True)
    result = asyncio.run(analysis_pipeline.analyze_document(
        doc, [CriterionInput.model_validate(c) for c in criteria], **kw))
    return result["assessment"]["per_criterion_scores"]


UTILITY_LABELS = ["utility bill", "permit", {"label": "other", "means": "anything else"}]


def test_a_fast_judged_yesno(e2e, monkeypatch):
    model = Typed(tops={"q": {"yes": 0.9, "no": 0.1}})
    monkeypatch.setattr(transport, "_send", model)
    entry = _run([_c(model="quick", mode="fast", answer={"type": "label", "kind": "yesno"})])["q"]
    assert (entry["status"], entry["score"], entry["verdict"], entry["confidence"]) == ("ok", 10, "PASS", 90)
    assert entry["reason"] == config.FAST_LABEL_REASON.format(
        top="'yes' 0.9000, 'no' 0.1000", p=0.9, decimals=units_settings.DETAIL_FLOAT_DECIMALS)
    detail = entry["detail"]
    assert list(detail) == ["metric", "value", "model", "image_sent", "text_sent", "answer", "mode", "unit"]
    assert detail["value"] == 10 and "hint" not in detail and "confidence" not in detail
    answer = detail["answer"]
    assert tuple(answer) == tuple(ALWAYS)
    assert (answer["label"], answer["source"], answer["readout"]) == ("yes", "readout", "letters")
    # P(pass) and the distribution are detail.unit's.
    assert detail["unit"] == {"type": "label", "kind": "yesno", "point": "yes",
                              "distribution": {"yes": 0.9, "no": 0.1}, "bands": {"PASS": 0.9, "FAIL": 0.1}}
    assert entry["options_used"]["answer"]["pass"] == {"labels": ["yes"]}
    assert [(r["kind"], r["label"]) for r in e2e] == [("fast", "fast/q")]
    _, prompt = model.calls[0]
    assert prompt["max_tokens"] == 1 and "  A = yes" in _user_of(prompt)


def test_a_fast_unjudged_choice_reports_its_label(e2e, monkeypatch):
    monkeypatch.setattr(transport, "_send", Typed(tops={"q": {"utility bill": 0.15, "permit": 0.8, "other": 0.05}}))
    entry = _run([_c(score=False, model="quick", mode="fast", answer=_choice_answer(UTILITY_LABELS))])["q"]
    # No pass.labels: no verdict (score and verdict null); its confidence is the label's own
    # probability — nothing is withheld.
    assert (entry["score"], entry["verdict"], entry["confidence"]) == (None, None, 80)
    # The labels' line, without a P(pass).
    assert entry["reason"] == config.FAST_LABEL_REASON_UNJUDGED.format(
        top="'permit' 0.8000, 'utility bill' 0.1500, 'other' 0.0500")
    answer = entry["detail"]["answer"]
    assert (answer["label"], answer["index"], answer["confidence"]) == ("permit", 1, 80)
    assert entry["detail"]["unit"]["bands"] is None and entry["detail"]["unit"]["point"] == "permit"
    assert entry["detail"]["value"] is None


@pytest.mark.parametrize("answer, probs, verdict, score, confidence", [
    ({"type": "label", "kind": "yesno"}, {"yes": 0.9, "no": 0.1}, "PASS", 10, 90),
    ({"type": "label", "kind": "yesno", "pass": {"labels": ["no"]}}, {"yes": 0.9, "no": 0.1}, "FAIL", 1, 90),
    ({"type": "label", "kind": "choice", "labels": UTILITY_LABELS, "pass": {"labels": ["permit"]}},
     {"utility bill": 0.15, "permit": 0.8, "other": 0.05}, "PASS", 10, 80),
])
def test_a_score_false_label_keeps_its_verdict_and_leaves_the_overall(e2e, monkeypatch, answer, probs,
                                                                      verdict, score, confidence):
    """score: false only leaves the overall: a yesno, and a choice with pass.labels, keep their
    score, verdict, confidence, value and bands — and the overall is the other criterion's."""
    doc = loading.load_document_bytes(_png(), "p.png", None, keep_source=True)
    criteria = [CriterionInput.model_validate(c) for c in (
        _c(score=False, model="quick", mode="fast", answer=answer),
        {"name": "counted", "options": {"model": "quick", "mode": "fast", "answer": {"type": "label", "kind": "yesno"}}},
    )]
    monkeypatch.setattr(transport, "_send", Typed(tops={"q": probs, "counted": {"yes": 0.2, "no": 0.8}}))
    result = asyncio.run(analysis_pipeline.analyze_document(doc, criteria))
    assessment = result["assessment"]
    entry = assessment["per_criterion_scores"]["q"]
    assert entry["scored"] is False
    assert (entry["score"], entry["verdict"], entry["confidence"]) == (score, verdict, confidence)
    assert entry["detail"]["value"] == score
    assert entry["detail"]["unit"]["bands"] is not None
    assert entry["reason"].startswith("Fast readout (no reasoning): ") and "P(pass)" in entry["reason"]
    # The overall is the counted criterion's alone (a FAIL, 1).
    breakdown = assessment["weighted_score_breakdown"]
    assert breakdown["excluded"] == {"q": "score: false"} and list(breakdown["per_criterion"]) == ["counted"]
    assert (assessment["overall_score"], assessment["overall_verdict"]) == (1, "FAIL")


def test_fast_levels_with_a_middle_band(e2e, monkeypatch):
    levels = {"type": "label", "kind": "levels", "levels": ["poor", "ok", "good", "great"], "pass": {"labels": ["ok", "good"]}}
    monkeypatch.setattr(transport, "_send", Typed(tops={
        "band": {"poor": 0.1, "ok": 0.35, "good": 0.3, "great": 0.25},
        "top": {"poor": 0.05, "ok": 0.1, "good": 0.25, "great": 0.6}}))
    entries = _run([_c("band", model="quick", mode="fast", answer=levels),
                    _c("top", model="quick", mode="fast", answer=levels)])
    band, top = entries["band"], entries["top"]
    assert (band["verdict"], band["detail"]["answer"]["label"], band["confidence"]) == ("PASS", "ok", 65)
    # The most probable level is above the band: FAIL, labelled on the FAIL side.
    assert (top["verdict"], top["score"], top["detail"]["answer"]["label"]) == ("FAIL", 1, "great")
    assert top["detail"]["unit"]["bands"]["PASS"] == 0.35 and top["confidence"] == 65


def test_a_reasoned_choice_is_one_answer_call(e2e, monkeypatch):
    model = Typed(answers={"q": ("Permit", 77, "a city stamp")})
    monkeypatch.setattr(transport, "_send", model)
    entry = _run([_c(model="quick", answer=_choice_answer(UTILITY_LABELS, ["utility bill"]))])["q"]
    assert (entry["score"], entry["verdict"], entry["confidence"], entry["reason"]) == (1, "FAIL", 77, "a city stamp")
    answer = entry["detail"]["answer"]
    assert (answer["label"], answer["source"]) == ("permit", "stated")
    # A stated answer's unit is one-hot (in detail.unit): P(pass) 0.
    unit = entry["detail"]["unit"]
    assert unit["bands"]["PASS"] == 0.0 and unit["distribution"] == {"utility bill": 0.0, "permit": 1.0, "other": 0.0}
    assert "mode" not in entry["detail"] and "mode" not in entry["options_used"]
    assert [(r["kind"], r["label"], r["model_id"]) for r in e2e] == [("answer", "answer/q", "quick")]
    _, prompt = model.calls[0]
    assert prompt["response_format"] == {"type": "json_object"}
    assert not {"logprobs", "top_logprobs", "n"} & set(prompt)
    assert _user_of(prompt).endswith(json.dumps(ANSWER_SCAFFOLD, indent=2))


def test_a_codes_readout_over_the_label_cap(e2e, monkeypatch):
    labels = [f"utility {i}" for i in range(25)]                   # quick: label_cap 19 → codes 10-34
    monkeypatch.setattr(transport, "_send", Typed(tops={"q": [[("2", 0.995), ("1", 0.003), ("3", 0.002)],
                                                              [("7", 0.99), ("6", 0.01)]]}))
    entry = _run([_c(model="quick", mode="fast", answer=_choice_answer(labels, ["utility 17"]))])["q"]
    answer = entry["detail"]["answer"]
    assert (entry["verdict"], answer["label"], answer["readout"], answer["tokens"]) == (
        "PASS", "utility 17", "codes", 2)
    assert answer["calibrated"] is False


def test_a_torn_codes_readout_fails_the_unit(e2e, monkeypatch):
    labels = [f"utility {i}" for i in range(25)]
    monkeypatch.setattr(transport, "_send", Typed(tops={"q": [[("2", 0.6), ("1", 0.38), ("3", 0.02)],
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
    use_registry(parse_registry(changed, env={models_settings.ESCALATION_MODEL_ENV: "reasoner"}))
    monkeypatch.setattr(transport, "_send", Typed(tops={"q": {"23": 1.0}}))
    doc = loading.load_document_bytes(_png(), "p.png", None, keep_source=True)
    entry = asyncio.run(analysis_pipeline.analyze_document(
        doc, [criterion]))["assessment"]["per_criterion_scores"]["q"]
    assert entry["status"] == "error"
    why = config.ANSWER_READOUT_CODE_COLLIDES.format(name="q", n=30, model="wide", cap=19, lo=10, hi=39, label="23")
    assert entry["error"] == config.READOUT_SCHEME_CHANGED.format(model="wide", why=why) + config.FAST_UNIT_ERROR_FIX


# ── the box gate: the final answer, a yesno answered yes ───────────────────


@pytest.mark.parametrize("score, pass_, said, located, verdict", [
    (True, None, "yes", True, "PASS"),
    (True, ["no"], "yes", True, "FAIL"),       # scores 1 — and still locates: it said yes
    (True, ["no"], "no", False, "PASS"),       # scores 10 — and never boxes what it said is absent
    (False, None, "yes", True, "PASS"),        # score: false: judged as with true, locates on yes
    (False, None, "no", False, "FAIL"),
])
def test_the_typed_box_gate_reads_the_answer(e2e, monkeypatch, score, pass_, said, located, verdict):
    answer = {"type": "label", "kind": "yesno", **({"pass": {"labels": pass_}} if pass_ else {})}
    other = "no" if said == "yes" else "yes"
    monkeypatch.setattr(transport, "_send", Typed(tops={"q": {said: 0.9, other: 0.1}}))
    entry = _run([_c(score=score, model="quick", mode="fast", boxes=True, answer=answer)])["q"]
    assert entry["verdict"] == verdict
    assert (entry["localization"]["calls"] > 0) is located, entry["localization"]
    assert bool(entry["regions"]) is located


def test_an_escalated_yesno_gates_on_the_escalations_answer(e2e, monkeypatch):
    model = Typed(tops={"q": {"no": 0.55, "yes": 0.45}}, answers={"q": ("yes", 90, "a logo")})
    monkeypatch.setattr(transport, "_send", model)
    entry = _run([_c(model="quick", mode="adaptive", boxes=True, answer={"type": "label", "kind": "yesno"})])["q"]
    assert entry["detail"]["escalation"]["escalated"] is True
    assert entry["detail"]["escalation"]["fast"]["label"] == "no"
    assert entry["detail"]["answer"]["label"] == "yes" and entry["localization"]["calls"] > 0
    # The box loop ran on the criterion's own model.
    loop = [m for m, p in model.calls if "You locate features" in p["messages"][0]["content"]]
    assert loop and set(loop) == {"quick"}


# ── adaptive ───────────────────────────────────────────────────────────────


def test_a_label_readout_that_is_sure_stands(e2e, monkeypatch):
    model = Typed(tops={"q": {"utility bill": 0.9, "permit": 0.05, "other": 0.05}})
    monkeypatch.setattr(transport, "_send", model)
    entry = _run([_c(model="quick", mode="adaptive", answer=_choice_answer(UTILITY_LABELS, ["utility bill"]))])["q"]
    escalation = entry["detail"]["escalation"]
    assert (escalation["escalated"], escalation["signal"], escalation["threshold"]) == (False, 90, 80)
    assert entry["detail"]["mode"] == "fast" and entry["detail"]["answer"]["source"] == "readout"
    assert [m for m, _ in model.calls] == ["quick"]


def test_an_unsure_label_readout_escalates_to_a_label_call(e2e, monkeypatch):
    model = Typed(tops={"q": {"utility bill": 0.6, "permit": 0.3, "other": 0.1}},
                  answers={"q": ("utility bill", 88, "a meter number")})
    monkeypatch.setattr(transport, "_send", model)
    entry = _run([_c(model="quick", mode="adaptive", answer=_choice_answer(UTILITY_LABELS, ["utility bill"]))])["q"]
    detail = entry["detail"]
    assert (entry["verdict"], entry["confidence"], entry["reason"]) == ("PASS", 88, "a meter number")
    assert detail["mode"] == "reasoned" and detail["model"] == "reasoner"
    assert detail["answer"]["source"] == "stated" and "confidence" not in detail
    assert detail["escalation"]["why"] == config.ESCALATION_WHY_CONFIDENCE.format(signal=60, threshold=80)
    assert detail["escalation"]["fast"] == {"model": "quick", "score": 10, "verdict": "PASS", "confidence": 60,
                                            "label": "utility bill", "count": None, "coverage": 1.0}
    assert [(r["kind"], r["label"], r["model_id"]) for r in e2e] == [
        ("fast", "fast/q", "quick"), ("escalate_answer", "escalate_answer/q", "reasoner")]
    _, prompt = model.calls[-1]
    assert not {"logprobs", "top_logprobs", "n"} & set(prompt)          # never measured
    assert config.LABEL_INSTRUCTION in _user_of(prompt)


def test_an_unjudged_typed_escalation_keeps_its_signal(e2e, monkeypatch):
    model = Typed(tops={"q": {"utility bill": 0.5, "permit": 0.4, "other": 0.1}},
                  answers={"q": ("permit", 70, "a stamp")})
    monkeypatch.setattr(transport, "_send", model)
    entry = _run([_c(score=False, model="quick", mode="adaptive", answer=_choice_answer(UTILITY_LABELS))])["q"]
    escalation = entry["detail"]["escalation"]
    # A choice without pass.labels has no verdict: score / verdict null; the signal, the
    # readout's confidence and label are its label's probability.
    assert escalation["signal"] == 50
    assert escalation["why"] == config.ESCALATION_WHY_CONFIDENCE.format(signal=50, threshold=80)
    assert escalation["fast"] == {"model": "quick", "score": None, "verdict": None, "confidence": 50,
                                  "label": "utility bill", "count": None, "coverage": 1.0}
    # The escalation's stated confidence stands (nothing is withheld); no verdict to read.
    assert (entry["score"], entry["confidence"], entry["detail"]["answer"]["label"]) == (None, 70, "permit")
    assert entry["detail"]["unit"]["bands"] is None


def test_a_failed_typed_escalation_keeps_the_readout(e2e, monkeypatch):
    monkeypatch.setattr(transport, "_send", Typed(tops={"q": {"yes": 0.6, "no": 0.4}}, fail={"reasoner"}))
    entry = _run([_c(model="quick", mode="adaptive", answer={"type": "label", "kind": "yesno"})])["q"]
    assert entry["status"] == "ok" and entry["verdict"] == "PASS"
    assert entry["detail"]["escalation"]["escalated"] is False and entry["detail"]["escalation"]["error"]
    assert entry["detail"]["answer"]["source"] == "readout" and entry["detail"]["mode"] == "fast"


def test_an_unreadable_label_readout_whose_escalation_failed_errors(e2e, monkeypatch):
    monkeypatch.setattr(transport, "_send", Typed(tops={"q": {"maybe": 0.9, "yes": 0.06, "no": 0.04}},
                                                  fail={"reasoner"}))
    entry = _run([_c(model="quick", mode="adaptive", answer={"type": "label", "kind": "yesno"})])["q"]
    assert entry["status"] == "error" and entry["error"].startswith("readout incomplete")
    assert "the escalation to model 'reasoner' failed" in entry["error"]


def test_the_threshold_is_the_answer_types(e2e, monkeypatch):
    sure = {"utility bill": 0.9, "permit": 0.05, "other": 0.05}
    monkeypatch.setattr(transport, "_send", Typed(tops={"choice": sure, "yesno": {"yes": 0.9, "no": 0.1}},
                                                  answers={"choice": ("utility bill", 99, "x")}))
    entries = _run([_c("choice", model="picky", mode="adaptive",
                       answer=_choice_answer(UTILITY_LABELS, ["utility bill"])),
                    _c("yesno", model="picky", mode="adaptive", answer={"type": "label", "kind": "yesno"})])
    # picky: fast.escalate_below.choice 95, the other types the default 80.
    assert entries["choice"]["detail"]["escalation"]["threshold"] == 95
    assert entries["choice"]["detail"]["escalation"]["escalated"] is True
    assert (
        entries["yesno"]["detail"]["escalation"]["threshold"]
        == models_settings.FAST_DEFAULT_ESCALATE_BELOW)
    assert entries["yesno"]["detail"]["escalation"]["escalated"] is False


# ── references ─────────────────────────────────────────────────────────────


def test_a_typed_answer_is_guided_only_with_options_reference(e2e, monkeypatch):
    from analysis.references import JobReferences

    c = CriterionInput.model_validate(_c(answer=_choice_answer(UTILITY_LABELS, ["permit"])))
    refs = JobReferences(plan={"mode": "explicit", "criteria": {}})
    assert c.guided_by_llm() and not c.uses_references() and refs.guide(c, 0) is None
    guided = CriterionInput.model_validate(
        _c(reference={}, answer=_choice_answer(UTILITY_LABELS, ["permit"])))
    guide = refs.guide(guided, 0)
    assert guide is not None and not guide.applied and guide.note == config.REFERENCE_NOT_IN_PLAN_NOTE
    assert guided.resolved_options()["reference"]["combine"] == "any"
    unjudged = CriterionInput.model_validate(
        _c(score=False, reference={}, answer=_choice_answer(UTILITY_LABELS)))
    # A verdict-less choice's combine defaults to its type's own: mean.
    assert unjudged.resolved_options()["reference"]["combine"] == "mean"
    monkeypatch.setattr(transport, "_send", Typed())
    entry = _run([_c(answer=_choice_answer(UTILITY_LABELS, ["permit"]))],
                 references_plan={"mode": "explicit", "criteria": {}})["q"]
    assert "reference" not in entry["detail"]


def test_post_references_accepts_explicit_typed_criteria(checked_in):
    """ZT-603 phase 7a: a reference stores every answer type (its creation job runs each as
    sent); ``options.reference`` on one is still refused there — a reference's criteria are
    never guided."""
    import base64

    from api.reference_schemas import ReferenceRequest

    doc = {"type": "base64", "data": base64.b64encode(_png()).decode()}
    request = ReferenceRequest.model_validate({"document": doc, "criteria": [
        {"name": "x", "options": {"answer": {"type": "label", "kind": "yesno"}}},
        {"name": "c", "options": {"answer": _choice_answer(UTILITY_LABELS, ["permit"])}},
        {"name": "y"}]})
    assert [c.answer_type() for c in request.criteria] == ["label", "label", "rating"]


@pytest.fixture(scope="module")
def client(need_postgres):
    from fastapi.testclient import TestClient

    import main

    with TestClient(main.app) as c:
        yield c


def test_from_job_copies_a_typed_answer_whole(client, monkeypatch):
    """ZT-603 phase 7a: ``from_job`` inherits typed criteria as the job ran them and copies each
    unit's whole result as ``observed`` — a reasoned choice (its reason the model's) and a fast
    yes / no (its readout's sentence left in observed) — with the answer key in each type's
    fields; with every answer and region there, no model call."""
    import base64

    from test_fast_mode import _wait

    previous = use_registry(load_registry(env={}))
    try:
        model = Typed(tops={"fastq": {"yes": 0.9, "no": 0.1}})
        monkeypatch.setattr(transport, "_send", model)
        doc = {"type": "base64", "data": base64.b64encode(_png()).decode("ascii"), "filename": "p.png"}
        r = client.post("/assess", json={"document": doc, "criteria": [
            {"name": "kind", "options": {"answer": _choice_answer(UTILITY_LABELS, ["utility bill"])}},
            {"name": "fastq", "options": {"model": "qwen3.8-solo", "mode": "fast",
                                          "answer": {"type": "label", "kind": "yesno"}}},
            {"name": "plain"}]})
        assert r.status_code == 202, r.text
        job = _wait(client, f"/jobs/{r.json()['job_id']}", ("completed", "failed"), "phase")
        assert job["phase"] == "completed", job
        per = job["result"]["assessment"]["per_criterion_scores"]
        stored = {c["name"]: c for c in job["result"]["request"]["criteria"]}
        assert stored["kind"]["options"]["answer"]["pass"] == {"labels": ["utility bill"]}

        model.calls.clear()
        r = client.post("/references", json={"from_job": job["job_id"], "description": "x",
                                             "regions": {"kind": [], "fastq": [], "plain": []}})
        assert r.status_code == 202, r.text
        ref = _wait(client, f"/references/{r.json()['reference_id']}", ("ready", "failed"), "status")
        assert ref["status"] == "ready", ref
        entries = ref["record"]["criteria"]
        for name in ("kind", "fastq", "plain"):
            unit = next(u for u in per[name]["items"] if u["item"] == 0)
            assert entries[name]["observed"] == {"job_id": job["job_id"], "method": "llm", **unit}
            assert entries[name]["usable"] is True
        assert entries["fastq"]["input"]["options"]["mode"] == "fast"
        assert entries["kind"]["expected"] == {
            "answer": {"type": "label", "kind": "choice", "label": "utility bill"},
            "verdict": "PASS", "score": 10, "reason": "I read it.", "reason_source": "model",
            "source": "pipeline"}
        assert entries["fastq"]["expected"] == {
            "answer": {"type": "label", "kind": "yesno", "label": "yes"}, "verdict": "PASS",
            "score": 10, "reason": None, "reason_source": None, "source": "pipeline"}
        assert entries["fastq"]["observed"]["detail"]["mode"] == "fast"
        assert entries["plain"]["expected"]["answer"] == {"type": "rating", "score": 8}
        assert model.calls == []
    finally:
        use_registry(previous)


# ===========================================================================
# Aggregation (analysis.aggregate._answer_level, through aggregate_level)
# ===========================================================================

from analysis.aggregate import Member, aggregate_level  # noqa: E402
from results.evaluation import Outcome  # noqa: E402

CHOICE3 = {"type": "label", "kind": "choice", "labels": ["utility bill", "permit", "other"], "pass": {"labels": ["utility bill"]}}
LEVELS3 = {"type": "label", "kind": "levels", "levels": ["low", "mid", "high"], "pass": {"labels": ["mid", "high"]}}


def _criterion(answer: dict, *, score=True, aggregate=None) -> CriterionInput:
    options = {"answer": answer if score else {k: v for k, v in answer.items() if k != "pass"}}
    if aggregate:
        options["aggregate"] = aggregate
    return CriterionInput.model_validate({"name": "q", "score": score, "options": options})


def _read(c: CriterionInput, probs: list[float], **kw) -> dict:
    """A readout over ``c``'s labels, rated: ``{score, verdict, confidence, detail, unit, …}``."""
    answer = c.resolved_options()["answer"]
    scheme = readout_scheme(answer, _fast(52))
    return rate_label(_readout(dict(zip(scheme.symbols, probs)), **kw), scheme, answer, judged=c.has_verdict())


def _said(c: CriterionInput, index: int, confidence=80) -> dict:
    """A stated answer, in :func:`_read`'s shape."""
    answer = c.resolved_options()["answer"]
    parsed = {"index": index, "confidence": confidence, "stated_defaulted": False}
    unit = llm_answers.stated_label_unit(parsed, answer, c.has_verdict())
    score, verdict = (
        units_judging.judge_label(1.0 if unit.passed else 0.0) if c.has_verdict() else (None, None))
    return {"score": score, "verdict": verdict, "confidence": confidence,
            "detail": stated_label_detail(parsed, answer, c.has_verdict()), "unit": unit}


def _unit(c: CriterionInput, member: dict, escalations=None) -> Outcome:
    """A unit's Outcome as the scheduler hands it on: the evaluator's (the unit it was judged
    from), ``detail.unit`` attached (``scheduler._attach`` — the one writer)."""
    from analysis.scheduler import _attach

    detail = {"model": "quick", "image_sent": True,
              "text_sent": {"chars": 0, "truncated": False, "budget": 1000, "source": "none"},
              "answer": member["detail"]}
    if escalations is not None:
        detail["escalations"] = escalations
    return _attach(c, Outcome(status="ok", method="llm", score=member["score"], verdict=member["verdict"],
                              confidence=member["detail"]["confidence"], reason="r",
                              detail=with_metric(detail, "llm", member["score"]), unit=member["unit"]))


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
    answer = c.resolved_options()["answer"]
    assert _p_pass(tie["unit"], answer) == 0.5 and tie["verdict"] == "FAIL"
    members = [fail, tie, passes]
    details = [m["detail"] for m in members]
    for rule, expected in (("any", 2), ("worst", 0), ("all", 0)):
        out = _level(c, rule, members, errored=True)
        outcomes = [_unit(c, m) for m in members]
        by_score = (max if rule == "any" else min)(range(3), key=lambda i: outcomes[i].score)
        assert by_score == expected
        assert out.detail["aggregate"]["from"] == f"item {expected}"
        # The kept member's answer, whole — its own confidence and probability (phase 3).
        assert out.detail["answer"] == details[expected]
        assert out.confidence == outcomes[expected].confidence
        # The level's unit is the kept member's own, tagged with the rule; each counted member's
        # own unit is handed up in the block, unchanged.
        assert out.detail["unit"] == {**outcomes[expected].detail["unit"],
                                      "rule": "worst" if rule == "all" else rule}
        assert out.detail["aggregate"]["units"] == {f"item {i}": outcomes[i].detail["unit"] for i in range(3)}
        assert out.detail["answer"] == llm_answers.combine(details, rule=rule, answer=answer, judged=True,
                                                           unit=out.unit, chosen=expected)
        assert out.reason.startswith(f"{rule} of 3 item(s) → item {expected} (1 item(s) errored and are excluded)")
        assert out.complete is False


def test_a_judged_mean_mixes_and_is_never_marginal(e2e):
    c = _criterion(CHOICE3, aggregate="mean")
    out = _level(c, "mean", [_read(c, [0.9, 0.05, 0.05]), _said(c, 1), _read(c, [0.2, 0.7, 0.1])])
    answer = out.detail["answer"]
    assert answer["source"] == "mixed" and answer["readout"] is None and answer["tokens"] is None
    # The mixture (phase 3's label and verdict), detail.unit's distribution.
    assert out.detail["unit"]["distribution"] == {"utility bill": 0.3667, "permit": 0.5833, "other": 0.05}
    assert (out.score, out.verdict, out.detail["value"]) == (1, "FAIL", 1)
    # The mixture's P(pass), 0.3667 (phase 3): FAIL, its confidence the FAIL side's 0.6333.
    assert out.detail["unit"]["bands"] == {"PASS": 0.3667, "FAIL": 0.6333}
    assert out.confidence == answer["confidence"] == 63
    assert "passing" not in out.detail["unit"] and out.detail["unit"]["rule"] == "mean"
    assert out.detail["aggregate"]["from"] is None and "text_sent" not in out.detail
    assert out.reason == config.LABEL_AGGREGATE_MEAN_REASON.format(
        n=3, noun="item", tail="", label="permit", p=0.5833,
        decimals=units_settings.DETAIL_FLOAT_DECIMALS)
    assert out.reason.endswith(": 'permit' 0.5833.")
    # Stated members vote one-hot: the mixture is their vote shares.
    voted = _level(c, "mean", [_said(c, 0), _said(c, 0), _said(c, 2)])
    assert voted.detail["answer"]["source"] == "stated"
    assert voted.detail["unit"]["distribution"] == {"utility bill": 0.6667, "permit": 0.0, "other": 0.3333}
    assert voted.detail["answer"]["label"] == "utility bill" and voted.verdict == "PASS"
    # The vote share on the pass label, 2/3, is the mixture's P(pass).
    assert voted.detail["unit"]["bands"] == {"PASS": 0.6667, "FAIL": 0.3333} and voted.confidence == 67


def test_verdictless_levels_order_a_score_false_yesno_judges_and_choice_means(e2e):
    # A levels without pass.labels (score: false, which it needs) has no verdict: any / worst by
    # its order.
    levels = _criterion(LEVELS3, score=False, aggregate="any")
    assert levels.has_verdict() is False
    details = [_read(levels, [0.1, 0.8, 0.1]), _read(levels, [0.05, 0.05, 0.9]), _read(levels, [0.9, 0.05, 0.05])]
    assert _level(levels, "any", details).detail["answer"]["label"] == "high"
    worst = _level(levels, "worst", details)
    assert worst.detail["answer"]["label"] == "low" and worst.score is None and worst.verdict is None
    # A yesno always has its verdict — under score: false too: any / worst by the verdicts.
    yesno = _criterion({"type": "label", "kind": "yesno"}, score=False, aggregate="any")
    assert yesno.has_verdict()
    said = [_read(yesno, [0.2, 0.8]), _read(yesno, [0.7, 0.3])]
    best = _level(yesno, "any", said)
    assert best.detail["answer"]["label"] == "yes" and (best.score, best.verdict) == (10, "PASS")
    low = _level(yesno, "worst", said)
    assert low.detail["answer"]["label"] == "no" and (low.score, low.verdict) == (1, "FAIL")
    choice = _criterion(CHOICE3, score=False)
    out = _level(choice, "mean", [_read(choice, [0.6, 0.3, 0.1]), _read(choice, [0.1, 0.8, 0.1])])
    # A verdict-less mean: the first member's whole detail, its answer the mixture, no verdict;
    # its confidence the mixture's P(its label), 0.55 (nothing is withheld).
    assert out.detail["aggregate"]["from"] == "item 0" and "text_sent" in out.detail
    assert out.detail["answer"]["label"] == "permit" and "pass_probability" not in out.detail["answer"]
    assert out.detail["unit"]["bands"] is None
    assert (out.score, out.verdict, out.confidence) == (None, None, 55)
    with pytest.raises(ValueError, match="aggregates by mean"):
        units_combining.pick([_read(choice, [0.6, 0.3, 0.1])["unit"]] * 2, "any", judged=False)


def test_the_documents_level_nests(e2e):
    c = _criterion(CHOICE3, aggregate={"pages": "mean", "documents": "mean"})
    doc0 = _level(c, "mean", [_read(c, [0.9, 0.05, 0.05]), _read(c, [0.7, 0.2, 0.1])])
    doc1 = _level(c, "mean", [_read(c, [0.1, 0.8, 0.1]), _said(c, 1)])
    out = aggregate_level(c, "mean", [Member("document 0", None, doc0), Member("document 1", None, doc1)], "document")
    expected = {"utility bill": (0.8 + 0.05) / 2, "permit": (0.125 + 0.9) / 2, "other": (0.075 + 0.05) / 2}
    assert out.detail["unit"]["distribution"] == {k: round(v, 4) for k, v in expected.items()}
    assert out.detail["answer"]["label"] == "permit"
    assert out.detail["aggregate"]["level"] == "documents" and out.verdict == "FAIL"
    assert set(out.detail["aggregate"]["units"]) == {"document 0", "document 1"}
    # And any / worst at the documents level keep a document's (already mixed) answer, with the
    # level's confidence.
    worst = aggregate_level(c, "worst", [Member("document 0", None, doc0), Member("document 1", None, doc1)],
                            "document")
    without = lambda a: {k: v for k, v in a.items() if k != "confidence"}  # noqa: E731
    assert without(worst.detail["answer"]) == without(doc1.detail["answer"])
    assert worst.detail["aggregate"]["from"] == "document 1"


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


def test_each_spec_serves_the_default_aggregate():
    """Each type's aggregate, keyed by the criterion types that take it, is
    default_aggregate (an llm rating's by its hint)."""
    specs = llm_answers.answer_specs()
    for type_, spec in specs.items():
        assert set(spec.aggregate) == {
            t for t, types in taxonomy.ANSWER_TYPES_BY_CRITERION.items() if type_ in types}
    for judged in (True, False):
        assert specs["label"].aggregate["llm"]["judged" if judged else "unjudged"] == default_aggregate(
            "llm", answer_type="label", judged=judged)
    for ct in ("llm", "text"):
        assert specs["hits"].aggregate[ct] == default_aggregate(ct, answer_type="hits")
    assert specs["rating"].aggregate["text"] == default_aggregate("text", answer_type="rating")
    assert specs["rating"].aggregate["llm"] == {"by_hint": config.RATING_AGGREGATE_POINTER}
    assert default_aggregate("llm", "presence", answer_type="rating") == {"pages": "any", "documents": "all"}


def test_get_answer_types_and_criterion_types(checked_in):
    from fastapi.testclient import TestClient

    import main

    app = TestClient(main.app)                          # no `with`: the lifespan opens the database
    payload = app.get("/answer-types").json()
    assert payload == json.loads(json.dumps(llm_answers.answer_types_payload()))
    assert list(payload["types"]) == list(taxonomy.ANSWER_TYPES)
    assert payload["result"]["answer"]["label"] == {k: f.as_dict() for k, f in llm_answers.LABEL_DETAIL.items()}
    types = app.get("/criterion-types").json()
    assert types["answer"] == {
        "applies_to": config.ANSWER_APPLIES_TO,
        "defaults": taxonomy.DEFAULT_ANSWER_TYPE_BY_CRITERION,
        "types": {t: list(v) for t, v in taxonomy.ANSWER_TYPES_BY_CRITERION.items()},
        "kinds": list(taxonomy.LABEL_KINDS),
        "rules": {t: list(v) for t, v in ruleset.ANSWER_RULES.items()},
        "catalog": "GET /answer-types", "max_labels": config.ANSWER_MAX_LABELS, "hits_max": config.HITS_CAP,
        "identity": config.ANSWER_IDENTITY_NOTE, "unit": units_wording.UNIT_NOTE}
    aggregate = types["aggregate"]
    assert aggregate["rules"]["mean"] == config.AGGREGATE_RULE_MEAN
    assert aggregate["label_answers"] == config.LABEL_AGGREGATE_NOTE
    assert aggregate["defaults"]["llm (label, judged)"] == ruleset.LABEL_AGGREGATE["judged"]
    assert (
        aggregate["defaults"]["llm (label choice / levels, no pass.labels)"]
        == ruleset.LABEL_AGGREGATE["unjudged"])
    assert "llm (label, score: false)" not in aggregate["defaults"]
    # The score / depends_on descriptions say what score means now (only the overall).
    assert types["shared_fields"]["score"].startswith("bool (default true); false = leave the criterion out")
    assert aggregate["defaults"]["llm (hits)"] == ruleset.HITS_AGGREGATE
    llm = types["types"]["llm"]
    assert llm["caps"]["answer_labels"] == config.ANSWER_MAX_LABELS
    # options.answer is always resolved: the defaults carry the rating's.
    assert "answer" in llm["options_schema"]["properties"] and llm["defaults"]["answer"]["type"] == "rating"
    result = llm["result"]["fields"]
    assert result["answer"]["rebuilt"] is True and "ref" not in result["answer"]
    assert "rating" in result["confidence"]["when"] and "rating" in result["hint"]["when"]


def test_typed_results_validate_against_the_published_schema(e2e, monkeypatch):
    from common.apidocs import schemas as apidocs_schemas

    root = __import__("pathlib").Path(__file__).resolve().parents[2]
    schema_file = apidocs_schemas.load_schemas(root / "ai" / "classifier" / "classifier.schemas.json")
    monkeypatch.setattr(transport, "_send", Typed(
        tops={"fast": {"yes": 0.7, "no": 0.3},
              "adaptive": {"utility bill": 0.5, "permit": 0.499, "other": 0.001}},
        answers={"adaptive": ("other", 61, "none shown")}))
    doc = loading.load_document_bytes(_png(), "p.png", None, keep_source=True)
    criteria = [CriterionInput.model_validate(c) for c in (
        _c("fast", model="quick", mode="fast", boxes=True, answer={"type": "label", "kind": "yesno"}),
        _c("adaptive", score=False, model="quick", mode="adaptive", answer=_choice_answer(UTILITY_LABELS)),
        _c("reasoned", answer={"type": "label", "kind": "levels", "levels": ["poor", "ok"], "pass": {"labels": ["ok"]}}),
    )]
    result = asyncio.run(analysis_pipeline.analyze_document(
        doc, criteria, job_id=__import__("uuid").uuid4().hex[:12]))
    errors = apidocs_schemas.validate(
        apidocs_schemas.standalone({"$ref": "#/$defs/assess_result"}, schema_file.defs), result)
    assert errors == [], errors
    answer_schema = apidocs_schemas.standalone({"$ref": "#/$defs/answer_detail"}, schema_file.defs)
    for entry in result["assessment"]["per_criterion_scores"].values():
        assert apidocs_schemas.validate(answer_schema, entry["detail"]["answer"]) == []
        assert tuple(entry["detail"]["answer"]) == tuple(ALWAYS)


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
    assert config.ANSWER_LABELS_DUPLICATE.format(key="labels", a=labels[0], b=labels[1],
                                             accepts=config.ANSWER_ACCEPTS_KIND["choice"]) in _refused(
        {"type": "label", "kind": "choice", "labels": labels, "pass": {"labels": ["PG&E"]}})
    # pass names a label whose ':' sits beside an odd space (no false "not one of the labels").
    resolved = _resolved({"type": "label", "kind": "choice", "labels": [f"Tier 1:{nbsp}", "Tier 2"], "pass": {"labels": ["Tier 1"]}})
    assert resolved["labels"][0]["label"] == "Tier 1:" and resolved["pass"] == {"labels": ["Tier 1:"]}
    assert resolve(resolved, criterion_type="llm") == resolved               # the resolved form is a valid input
    # Compatibility forms fold: a fullwidth letter is that letter.
    assert "repeats a label" in _refused({"type": "label", "kind": "choice", "labels": ["\uff21", "a"], "pass": {"labels": ["a"]}})


@pytest.mark.parametrize("answer, where, code", [
    ({"type": "label", "kind": "choice", "labels": ["PG&E", "PG&E\u200b"]}, "labels[1]", 0x200B),       # zero-width space
    ({"type": "label", "kind": "choice", "labels": ["\u202eA", "b"]}, "labels[0]", 0x202E),             # a bidi override
    ({"type": "label", "kind": "choice", "labels": ["a", {"label": "b", "means": "soft\u00adhyphen"}]}, "labels[1].means", 0xAD),
    ({"type": "label", "kind": "levels", "levels": ["a", {"label": "\ufeffb", "means": None}]}, "levels[1].label", 0xFEFF),
    ({"type": "label", "kind": "yesno", "yes_means": "signed\u200d"}, "yes_means", 0x200D),
])
def test_an_invisible_format_character_is_refused(answer, where, code):
    assert config.ANSWER_TEXT_CONTROL.format(where=where, code=code,
                                             accepts=config.ANSWER_ACCEPTS_KIND[answer["kind"]]) in _refused(answer)


_MARKERS = ["<|think_on|>", "<|think_low|>"]


def _fast_markers(label_cap: int = 52):
    return SimpleNamespace(
        alphabet=models_settings.FAST_DEFAULT_ALPHABET, label_cap=label_cap, strip_markers=_MARKERS)


def test_the_readout_reads_the_labels_as_the_fast_prompt_shows_them():
    # A readout letter once the markers are gone: digits, as for a bare "X".
    marked = _resolved(_choice(3, extra=("X<|think_on|>",)))
    assert readout_scheme(marked, _fast_markers()).kind == "digits"
    assert readout_scheme(marked, _fast(52)).kind == "letters"          # a block that strips nothing
    # The same as another label without them.
    same = _resolved({"type": "label", "kind": "choice", "labels": ["PG&E<|think_on|>", "PG&E", "SCE"], "pass": {"labels": ["SCE"]}})
    with pytest.raises(AnswerSchemeError) as info:
        readout_scheme(same, _fast_markers())
    assert info.value.reason == "marker_same"
    assert info.value.message("q", "m") == config.ANSWER_READOUT_MARKER_SAME.format(
        name="q", model="m", a="PG&E<|think_on|>", b="PG&E")
    # Blank without them (a marker split around another cannot reassemble).
    for label in ("<|think_on|>", "<|think<|think_low|>_on|>", "(<|think_on|>)"):
        blank = _resolved({"type": "label", "kind": "choice", "labels": [label, "PG&E"], "pass": {"labels": ["PG&E"]}})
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
    rated = rate_label(_readout({"A": p_yes, "B": 1 - p_yes}), readout_scheme(answer, _fast(52)), answer,
                       judged=True)
    assert rated["verdict"] == verdict and rated["reason"].endswith(f"; P(pass) {shown}.")
    # The number the verdict reads is detail.unit's bands.PASS, as stored.
    stored = (
        units_detail.report(rated["unit"], _block(answer), labels=_labels(answer))["bands"]["PASS"])
    assert f"{stored:.{units_settings.DETAIL_FLOAT_DECIMALS}f}" == shown


def test_the_label_validator_tries_each_spelling_of_a_json_number():
    floats = label_validator("q", _resolved({"type": "label", "kind": "levels", "levels": ["1.0", "2.0", "3.0"],
                                             "pass": {"labels": ["3.0"]}}), True)
    assert floats({"answer": 3.0, "confidence": 60})["label"] == "3.0"
    assert floats({"answer": 3, "confidence": 60})["verdict"] == "PASS"
    ints = label_validator("q", _resolved({"type": "label", "kind": "levels", "levels": ["1", "2", "3"], "pass": {"labels": ["3"]}}), True)
    assert ints({"answer": 3.0})["label"] == "3" and ints({"answer": 3})["label"] == "3"
    with pytest.raises(ValueError, match="answer '4' is not one of the labels"):
        ints({"answer": 4.0})


def test_a_wrong_value_is_described_from_config():
    expected = config.ANSWER_FIELD_EXPECTED["labels"]
    choice = config.ANSWER_ACCEPTS_KIND["choice"]
    long = "x" * (config.ANSWER_GOT_MAX_CHARS + 10)
    assert config.ANSWER_FIELD_TYPE.format(
        key="labels", expected=expected,
        got=repr("x" * config.ANSWER_GOT_MAX_CHARS + config.ANSWER_GOT["cut"]), accepts=choice) in _refused(
        {"type": "label", "kind": "choice", "labels": long})
    assert config.ANSWER_FIELD_TYPE.format(key="labels", expected=expected, got=config.ANSWER_GOT["null"],
                                           accepts=choice) in _refused({"type": "label", "kind": "choice", "labels": None})
    shape = {"null_means": config.ANSWER_NULL_MEANS["llm"], "accepts": config.CRITERION_ACCEPTS["llm"]}
    assert config.ANSWER_SHAPE.format(got=config.ANSWER_GOT["list"].format(n=2), **shape) in _refused(["a", "b"])
    assert config.ANSWER_SHAPE.format(got=config.ANSWER_GOT["true"], **shape) in _refused(True)


def test_the_answer_types_per_criterion_type_are_one_table():
    """vocabulary.taxonomy.ANSWER_TYPES_BY_CRITERION is the ONE table: its first entry each
    criterion type's default, cv / detector in the fixed rating; default_aggregate reads the
    answer type, never the criterion type alone."""
    assert config.ANSWER_APPLIES_TO == (
        "llm / text criteria; cv / detector are judged in a fixed rating (a 400); null = the "
        "criterion type's default (llm rating, text hits)")
    assert {t: types[0] for t, types in taxonomy.ANSWER_TYPES_BY_CRITERION.items()} == {
        t: taxonomy.DEFAULT_ANSWER_TYPE_BY_CRITERION[t] for t in taxonomy.ANSWER_TYPES_BY_CRITERION}
    assert (
        taxonomy.DEFAULT_ANSWER_TYPE_BY_CRITERION["cv"]
        == taxonomy.DEFAULT_ANSWER_TYPE_BY_CRITERION["detector"] == taxonomy.FIXED_ANSWER_TYPE)
    assert (
        default_aggregate("text") == default_aggregate("text", answer_type="hits")
        == ruleset.HITS_AGGREGATE)
    assert default_aggregate("text", answer_type="rating") == ruleset.TEXT_RATING_AGGREGATE
    assert default_aggregate("llm", answer_type="hits", judged=False) == ruleset.HITS_AGGREGATE
    assert (
        default_aggregate("llm", answer_type="label", judged=False)
        == ruleset.LABEL_AGGREGATE["unjudged"])
    assert default_aggregate("cv") == {"pages": "worst", "documents": "worst"}
    assert default_aggregate("detector") == {"pages": "any", "documents": "all"}
