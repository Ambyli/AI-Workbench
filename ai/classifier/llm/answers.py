"""Answers — an ``llm`` or ``text`` criterion's ``options.answer`` (ZT-603 phase 3, reshaped in 3b).

``options.answer`` names the UNIT a criterion is judged on: a discriminated union on
``type``, a label further on ``kind``; null is the criterion type's default (``llm`` the 1-10
rating, ``text`` its hits — ``config.DEFAULT_ANSWER_TYPE_BY_CRITERION``):

    rating  a 1-10 score; ``pass`` ``{min, marginal_min}`` — PASS from min, MARGINAL from
            marginal_min (7 / 4 when unset; decimals allowed; equal lines = no MARGINAL band);
            ``options.hint`` picks an llm rating's rubric.
    hits    a count; ``pass`` ``{min}`` (1 when unset). ``up_to`` (llm only) is the range a
            readout must resolve: counts below it exact, ``up_to`` or more one bucket (at or
            above ``pass.min``, never under a mean level); unset, every count is read in full.
    label   one label of a list; ``kind``:
              yesno   yes or no — ``yes_means`` / ``no_means``; ``pass.labels`` ``["yes"]`` (the
                      default) or ``["no"]``;
              choice  one of ``labels`` (each a string or ``{label, means}``); ``pass.labels``
                      the labels that PASS;
                      (yesno and choice take ``debias`` — mode fast / adaptive only: the
                      readout in both orders, the two raw readouts averaged);
              levels  one of ``levels``, LOWEST FIRST; ``pass.labels`` any subset (a middle
                      band works).
    value   (llm only) the value the criterion names, read off the page, in its ``format``:
            ``text`` (exactly as written, trimmed at both ends), ``number`` (a JSON number in
            plain notation) or ``date`` (ISO ``YYYY-MM-DD``); no ``pass`` — PASS when found,
            FAIL when not (score 10 / 1, never MARGINAL).

How an answer passes lives ONLY in its ``pass`` block; every key is optional with its
default, so ``"pass": {}`` is the type's defaults (a choice / levels has a verdict only with
``pass.labels``). A label is JUDGED by its pass labels — PASS iff the probability on them,
rounded, is over 0.5; score 10 / 1, never MARGINAL — and a hits count by ``pass.min``. Whether
an answer HAS a verdict is a property of the answer (``units.has_verdict``: a rating, a hits
count and a yesno always; a choice / levels only with ``pass.labels``), never of the criterion's
``score`` — which only says whether it counts toward the overall. ``units`` judges and combines
every unit. ``options.hint`` belongs to the rating alone: it picks the rating's 1-10 rubric, and
any hint on another answer type is refused (``LLMOptions``; ``resolve`` never fills it).

Everything here is pure (no I/O, no model call) and imports only ``config``, pydantic,
``common.logprobs``, ``units`` and ``utils`` — never ``llm.client`` /
``llm.validate`` and never ``api`` / ``analysis`` (they import this):

    The models        ``RatingAnswer`` (``RatingPass``), ``HitsAnswer`` (``HitsPass``),
                      ``YesNoAnswer`` / ``ChoiceAnswer`` / ``LevelsAnswer`` (``LabelPass``),
                      ``ValueAnswer``:
                      ``AnswerOptions`` (llm) and ``TextAnswerOptions`` (text, hits / rating)
                      — the ``pass`` field is ``pass_`` aliased and dumped as ``"pass"``
                      (``serialize_by_alias``, pydantic >= 2.11).
    check_shape()     the ``answer`` field's before-validator, per criterion type: one readable
                      400 per problem (ending with the type's accepted schema,
                      ``config.ANSWER_ACCEPTS``) instead of pydantic's union-branch errors.
    check_answer()    the after-validator: a rating's resolved lines in order; labels unique
                      and ``pass.labels`` against them (all by ``label_key``).
    label_key()       THE one normalisation of a label.
    resolve()         the canonical, VALID-INPUT form ``options_used`` carries, every default
                      filled in — the fill-ins happen here, never in the model.
    readout_scheme()  how a fast readout names a label answer's labels on a model (letters,
                      digits or number codes) — shared by the submit check and the run.
    hits_scheme()     how a fast readout reads a hits answer's count on a model (one digit, or
                      the number written out with prefilled continuations — ``fast.prefill``)
                      — shared by the submit check and the run.
    rate_label() / stated_label_detail() / match_label()   a label answer's ``detail.answer``
                      (``rate_label(reversed_readout=)``: a DEBIASED yesno / choice —
                      ``options.answer.debias`` — read in both orders, the answer the mean of
                      the two RAW readouts, never calibrated; ``orders`` keeps each).
    label_probs() / debiased_distribution() / judge_distribution()   one readout's
                      label-order distribution, a debiased answer's (the raw mean), and the
                      judgement read off one (shared with ``bin/confidence_calibration.py``).
    rate_hits() / stated_hits_detail()                      a hits answer's ``detail.answer``.
    parse_value() / read_stated_value() / read_written_value() / rate_written_value() /
    stated_value_detail()   a value answer: its format's parse (the one place a value is
                      normalised), a reasoned answer's value, a fast WRITTEN answer read
                      (``llm.client.call_written``) and rated, ``detail.answer``.
    pick() / combine() an aggregate's ``detail.answer``.
    LABEL_DETAIL / HITS_DETAIL / VALUE_DETAIL   ``detail.answer``'s declared keys, per type.
    @answer_spec      each type's declaration (``AnswerSpec``; a label's kinds ``KindSpec``),
                      served by ``GET /answer-types`` (``answer_types_payload``).

The wording (every 400, the readouts' reasons, the payload's judging / readout text) is
``config.py`` § Fast mode "Answers" and § "Answers and units"; the caps are § Criterion input
caps; the spec prose stays in each declaration (the result-shape exception of
``ai/classifier/CLAUDE.md`` rule 9), every number in it read from ``config``.
"""

from __future__ import annotations

import datetime
import json
import math
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Annotated, Any, Callable, Literal, Mapping, Optional, Sequence, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

import config
from common.logprobs import TRIM_CHARS, platt, softmax_temperature
from config import (
    ANSWER_ACCEPTS,
    ANSWER_ACCEPTS_KIND,
    ANSWER_ALLOWS_NO_HINT,
    ANSWER_ALLOWS_REFERENCES,
    ANSWER_ALLOWS_SCORE_FALSE,
    ANSWER_ALLOWS_SCORE_FALSE_LIST,
    ANSWER_APPLIES_TO,
    ANSWER_CODE_TIERS,
    ANSWER_CODES_MAX_LABELS,
    ANSWER_DEBIAS_KIND,
    ANSWER_DEBIAS_WHY,
    ANSWER_FIELD_EXPECTED,
    ANSWER_FIELD_TYPE,
    ANSWER_GOT,
    ANSWER_GOT_MAX_CHARS,
    ANSWER_JUDGING,
    ANSWER_KIND_UNKNOWN,
    ANSWER_LABEL_BLANK,
    ANSWER_LABEL_MAX_CHARS,
    ANSWER_LABEL_QUOTE_CHARS,
    ANSWER_LABEL_SHAPE,
    ANSWER_LABEL_TOO_LONG,
    ANSWER_LABELS_DUPLICATE,
    ANSWER_LIST_KEY,
    ANSWER_LIST_KEY_HINTS,
    ANSWER_LIST_MAX_CHARS,
    ANSWER_LIST_TOO_LONG,
    ANSWER_MAX_LABELS_ENV,
    ANSWER_MEANS_MAX_CHARS,
    ANSWER_MEANS_TOO_LONG,
    ANSWER_MIN_LABELS,
    ANSWER_NULL_MEANS,
    ANSWER_PASS_ALL,
    ANSWER_PASS_DUPLICATE,
    ANSWER_PASS_KEY,
    ANSWER_PASS_SHAPE,
    ANSWER_PASS_UNKNOWN,
    ANSWER_READOUT_CODE_COLLIDES,
    ANSWER_READOUT_DIGIT_COLLIDES,
    ANSWER_READOUT_LETTER_COLLIDES,
    ANSWER_READOUT_MARKER_BLANK,
    ANSWER_READOUT_MARKER_SAME,
    ANSWER_READOUT_SUMMARY,
    ANSWER_READOUT_TOO_MANY,
    ANSWER_RULES,
    ANSWER_SHAPE,
    ANSWER_SIGNAL_FLOORS,
    ANSWER_TEXT_CONTROL,
    ANSWER_TOO_FEW_LABELS,
    ANSWER_TYPE_UNKNOWN,
    ANSWER_TYPES_BY_CRITERION,
    ANSWER_DETAIL_TYPES,
    ANSWER_UNKNOWN_KEY,
    CONFIDENCE_MAX,
    CONFIDENCE_MIN,
    CRITERION_ACCEPTS,
    DEBIAS_KINDS,
    DEBIAS_ORDERS,
    DEFAULT_ANSWER_TYPE_BY_CRITERION,
    DETAIL_FLOAT_DECIMALS,
    FAST_CODES_EXTRA_TOKENS,
    FAST_DIGITS,
    FAST_HITS_REASON,
    FAST_HITS_REASON_ITEM,
    FAST_LABEL_REASON,
    FAST_LABEL_REASON_LABEL,
    FAST_LABEL_REASON_SEP,
    FAST_LABEL_REASON_TOP_N,
    FAST_LABEL_REASON_UNJUDGED,
    FAST_SCORE_OFFSET,
    FAST_VALUE_REASON,
    FAST_VALUE_REASON_NONE,
    FIXED_ANSWER_TYPE,
    HITS_AGGREGATE,
    HITS_CAP,
    HITS_CAP_ENV,
    HITS_CENSORED_MARK,
    HITS_DEFAULT_PASS_MIN,
    HITS_DIGIT_MAX_TOKENS,
    HITS_DIGIT_TOP,
    HITS_NEED_WORDING,
    HITS_NEEDS_PREFILL,
    HITS_NUMBER_MAX_TOKENS,
    HITS_OUT_OF_RANGE,
    HITS_UP_TO_TEXT,
    LABEL_AGGREGATE,
    LABEL_KINDS,
    LABEL_PASS_ABOVE,
    RATING_AGGREGATE_POINTER,
    RATING_PASS_DEFAULT_MARK,
    RATING_PASS_ORDER,
    RATING_PASS_OUT_OF_RANGE,
    SCORE_HI,
    SCORE_LO,
    SCORE_MARGINAL_MIN,
    SCORE_PASS_MIN,
    STATED_CONFIDENCE_DEFAULT,
    TEXT_ANSWER_TYPE_REFUSED,
    TEXT_ANSWER_TYPE_WHY,
    TEXT_RATING_AGGREGATE,
    UNIT_NOTE,
    VALUE_AGGREGATE,
    VALUE_DATE_PATTERN,
    VALUE_DEFAULT_FORMAT,
    VALUE_FAST_MAX_TOKENS,
    VALUE_FORMATS,
    VALUE_NUMBER_PATTERN,
    VALUE_PASS_REFUSED,
    VALUE_READOUT_CEILING,
    VALUE_READOUT_HIDDEN,
    VALUE_READOUT_NO_PROBABILITIES,
    VALUE_READOUT_UNPARSED,
    VALUE_THOUSANDS_SEPARATOR,
    VALUE_UNPARSED,
    YESNO_DEFAULT_PASS,
    YESNO_LABELS,
)
import units
from utils import exact, strip_markers

# ---------------------------------------------------------------------------------------------
# The request models
# ---------------------------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Answer(BaseModel):
    # serialize_by_alias: model_dump() writes "pass", not "pass_" (pydantic >=
    # 2.11, the floor in ai/classifier/pyproject.toml). validate_by_name stays
    # off, so a caller's "pass_" is an unknown key.
    model_config = ConfigDict(extra="forbid", strict=True, serialize_by_alias=True)


class AnswerLabel(_Strict):
    """One label of a choice / levels answer, with what it means."""

    label: str = Field(description="The label — one line, shown to the model as written.")
    means: Optional[str] = Field(default=None, description="What it means (one line); null = nothing to add.")


# Every pass key is optional with its default (so `"pass": {}` is the type's
# defaults, and a later key — a probability requirement — can be sent alone);
# the models stay closed, so a new key is a schema addition.
class RatingPass(_Strict):
    """A rating's pass block: the PASS line and the MARGINAL line, 1-10."""

    # Union[int, float], not float: pydantic turns an int sent for a float field into 7.0, and
    # the echo should read as sent; strict refuses a bool for both.
    min: Optional[Union[int, float]] = Field(
        default=None, description=f"The PASS line, {SCORE_LO}-{SCORE_HI}; unset = {SCORE_PASS_MIN}.")
    marginal_min: Optional[Union[int, float]] = Field(
        default=None, description=f"The MARGINAL line, {SCORE_LO}-{SCORE_HI}, <= min (equal = no MARGINAL "
                                  f"band); unset = {SCORE_MARGINAL_MIN}.")


class HitsPass(_Strict):
    """A hits count's pass block: PASS at ``min`` or more."""

    min: Optional[int] = Field(
        default=None, description=f"1-{HITS_CAP} ({HITS_CAP_ENV}); unset = {HITS_DEFAULT_PASS_MIN}.")


class LabelPass(_Strict):
    """A label's pass block: the labels that PASS."""

    labels: Optional[list[str]] = Field(
        default=None, description="The labels that PASS, matched ignoring case, spaces, quotes and "
                                  "brackets; unset = yesno [\"yes\"] (a choice / levels without it has "
                                  "no verdict).")


class RatingAnswer(_Answer):
    """A 1-10 score (an llm criterion's null, a text criterion's closeness)."""

    type: Literal["rating"]
    pass_: Optional[RatingPass] = Field(
        default=None, alias="pass",
        description="{min, marginal_min} — every key optional.")


class HitsAnswer(_Answer):
    """A count (a text criterion's null)."""

    type: Literal["hits"]
    pass_: Optional[HitsPass] = Field(
        default=None, alias="pass", description="{min} — optional.")
    up_to: Optional[int] = Field(
        default=None,
        description=f"llm only, 1-{HITS_CAP}: counts below it are resolved exactly, up_to or more is "
                    "one bucket (at least pass.min, and never with a mean level); unset = every "
                    "count read in full.")


# options.answer.debias on the kinds that take it (config.DEBIAS_KINDS) — filled in (false) by
# resolve() only, never here, so a dump re-validates.
_DEBIAS_DESCRIPTION = (
    "mode fast / adaptive only (true on a reasoned criterion is a 400): read the labels in both "
    "orders — as listed and reversed, two readouts (the second shares the cached prefix) — and "
    "answer from the mean of the two raw readouts, which cancels a lean toward a list position; "
    "no calibration is applied (the kind's fast.calibration.label was fitted on the listed "
    "order alone); detail.answer.orders keeps each readout. Unset = false."
)


class YesNoAnswer(_Answer):
    """Yes or no."""

    type: Literal["label"]
    kind: Literal["yesno"]
    yes_means: Optional[str] = Field(default=None, description="What a yes means (one line).")
    no_means: Optional[str] = Field(default=None, description="What a no means (one line).")
    pass_: Optional[LabelPass] = Field(
        default=None, alias="pass",
        description='{labels: ["yes"] or ["no"]} — the answer that PASSES; ["yes"] when unset.')
    debias: Optional[bool] = Field(default=None, description=_DEBIAS_DESCRIPTION)


class ChoiceAnswer(_Answer):
    """One of a list of labels."""

    type: Literal["label"]
    kind: Literal["choice"]
    labels: list[Union[str, AnswerLabel]] = Field(
        description="The answers, in the order the model sees them: a string or {label, means}.")
    pass_: Optional[LabelPass] = Field(
        default=None, alias="pass",
        description="{labels} — the labels that PASS (not all of them); unset = no verdict, which "
                    "needs score: false.")
    debias: Optional[bool] = Field(default=None, description=_DEBIAS_DESCRIPTION)


class LevelsAnswer(_Answer):
    """One of a list of levels, lowest first."""

    type: Literal["label"]
    kind: Literal["levels"]
    levels: list[Union[str, AnswerLabel]] = Field(
        description="The levels, LOWEST FIRST: a string or {label, means}.")
    pass_: Optional[LabelPass] = Field(
        default=None, alias="pass",
        description="{labels} — the levels that PASS, any subset (a middle band works); unset = no "
                    "verdict, which needs score: false.")


# A value answer's formats — written out for type checkers like AnswerType below; a test pins
# typing.get_args(ValueFormat) == config.VALUE_FORMATS.
ValueFormat = Literal["text", "number", "date"]


class ValueAnswer(_Answer):
    """The value the criterion names, read off the page (an llm criterion only)."""

    type: Literal["value"]
    format: Optional[ValueFormat] = Field(
        default=None,
        description=(
            "text (the value exactly as written, trimmed at both ends), number (a JSON number in "
            "plain notation — digits, an optional sign, thousands separators and a decimal point; "
            "no unit, credit marker or range) or date (a full date, ISO YYYY-MM-DD); unset = "
            f"{VALUE_DEFAULT_FORMAT}. No pass block: PASS when found, FAIL when not."
        ),
    )


LabelAnswer = Annotated[Union[YesNoAnswer, ChoiceAnswer, LevelsAnswer], Field(discriminator="kind")]
AnswerOptions = Annotated[Union[RatingAnswer, HitsAnswer, LabelAnswer, ValueAnswer],
                          Field(discriminator="type")]
TextAnswerOptions = Annotated[Union[HitsAnswer, RatingAnswer], Field(discriminator="type")]
# Written out for type checkers (a Literal cannot take a variable); a test pins
# typing.get_args(AnswerType) == config.ANSWER_TYPES and LabelKind == config.LABEL_KINDS.
AnswerType = Literal["rating", "hits", "label", "value"]
LabelKind = Literal["yesno", "choice", "levels"]

# Each criterion type's union (the one resolve() validates a dict against).
_ADAPTERS: dict[str, TypeAdapter] = {
    "llm": TypeAdapter(AnswerOptions),
    "text": TypeAdapter(TextAnswerOptions),
}
# (type, kind) -> its model.
_MODELS: dict[tuple[str, Optional[str]], type] = {
    ("rating", None): RatingAnswer,
    ("hits", None): HitsAnswer,
    ("label", "yesno"): YesNoAnswer,
    ("label", "choice"): ChoiceAnswer,
    ("label", "levels"): LevelsAnswer,
    ("value", None): ValueAnswer,
}
# A choice's / levels' list key, by kind (yesno's labels are fixed).
_LIST_KEYS: dict[str, str] = {"choice": "labels", "levels": "levels"}
# The debias field (the kinds in config.DEBIAS_KINDS have it; anywhere else it is
# config.ANSWER_DEBIAS_KIND).
_DEBIAS_KEY = "debias"
# A value answer's format field.
_FORMAT_KEY = "format"
# Each type's pass keys (a value takes no pass block — config.VALUE_PASS_REFUSED).
_PASS_KEYS: dict[str, tuple[str, ...]] = {
    "rating": tuple(RatingPass.model_fields),
    "hits": tuple(HitsPass.model_fields),
    "label": tuple(LabelPass.model_fields),
}

# ---------------------------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------------------------

_TRIM = TRIM_CHARS + ANSWER_LABEL_QUOTE_CHARS
_ASCII_DIGITS = re.compile(r"[0-9]+")


def label_key(text: str) -> str:
    """THE normalisation of a label: :func:`clean` first (every whitespace
    run, Unicode's included, one space), then Unicode compatibility forms
    folded (NFKC: a fullwidth ``"Ａ"`` is ``"A"``), then whitespace,
    brackets, quotes, ``.`` and ``:`` trimmed at both ends
    (``common.logprobs.TRIM_CHARS`` + ``config.ANSWER_LABEL_QUOTE_CHARS``),
    case-folded. ``"(A)"``, ``"A."`` and ``"a"`` are all ``"a"``;
    ``"utility  bill"`` and ``"Utility bill"`` are ``"utility bill"``;
    ``"()"`` and ``"..."`` are ``""`` (blank).

    Cleaning FIRST makes it stable under :func:`clean` — ``label_key(x) ==
    label_key(clean(x))`` — so the raw labels (uniqueness, ``pass.labels``) and the
    resolved ones (judging, matching, the readout) always key alike: a
    non-breaking space outside a bracket (``"\\u00a0(A)"``) cannot survive
    the trim and leave the bracket in."""
    folded = unicodedata.normalize("NFKC", clean(text))
    return " ".join(clean(folded).strip(_TRIM).split()).casefold()


def clean(text: str) -> str:
    """What the prompt shows (and ``resolve`` keeps): stripped, every inner
    whitespace run one space."""
    return " ".join(str(text).split())


def _clean_or_none(text: Optional[str]) -> Optional[str]:
    if text is None:
        return None
    out = clean(text)
    return out or None


def _field(answer: Any, key: str) -> Any:
    if answer is None:
        return None
    if isinstance(answer, Mapping):
        return answer.get(key)
    return getattr(answer, key, None)


def type_of(answer: Any, criterion_type: str) -> str:
    """An answer's type (a model, a resolved dict, or None → the criterion type's default:
    ``units.answer_type_of``)."""
    return units.answer_type_of(criterion_type, answer)


def kind_of(answer: Any) -> Optional[str]:
    """A label answer's kind (yesno / choice / levels); None off a label."""
    return units.kind_of(answer)


def is_label(answer: Any) -> bool:
    """Whether ``answer`` (a model, a resolved dict or None) is a label answer."""
    return _field(answer, "type") == "label"


def is_hits(answer: Any) -> bool:
    """Whether ``answer`` (a model, a resolved dict or None) is a hits answer."""
    return _field(answer, "type") == "hits"


def is_value(answer: Any) -> bool:
    """Whether ``answer`` (a model, a resolved dict or None) is a value answer."""
    return _field(answer, "type") == "value"


def is_debiased(answer: Any) -> bool:
    """Whether ``answer`` (a model, a resolved dict or None) is a label yesno / choice with
    ``debias`` true — read in both orders (:func:`rate_label`'s ``reversed_readout``)."""
    return is_label(answer) and kind_of(answer) in DEBIAS_KINDS and _field(answer, _DEBIAS_KEY) is True


def reports_answer(criterion_type: str, answer: Any) -> bool:
    """Whether a criterion's answer is reported as ``detail.answer`` — a MODEL answered it (an
    llm hits, label or value answer, ``config.ANSWER_DETAIL_TYPES``)."""
    return _field(answer, "type") in ANSWER_DETAIL_TYPES.get(criterion_type, ())


def labels_of(resolved: Mapping[str, Any]) -> list[dict[str, Optional[str]]]:
    """A RESOLVED label answer's labels as ``[{"label", "means"}]``, in
    order (yesno: yes, then no, with ``yes_means`` / ``no_means``)."""
    kind = kind_of(resolved)
    if kind == "yesno":
        return [{"label": YESNO_LABELS[0], "means": resolved.get("yes_means")},
                {"label": YESNO_LABELS[1], "means": resolved.get("no_means")}]
    key = _LIST_KEYS.get(kind or "")
    if key is None:
        raise ValueError(f"a {_field(resolved, 'type')!r} answer has no labels")
    return [{"label": item["label"], "means": item.get("means")} for item in resolved[key]]


def pass_of(resolved: Mapping[str, Any]) -> Optional[list[str]]:
    """A resolved label answer's pass labels (canonical label texts), or None."""
    block = resolved.get("pass") if isinstance(resolved, Mapping) else None
    labels = block.get("labels") if isinstance(block, Mapping) else None
    return list(labels) if labels is not None else None


def _sent_pass_labels(model: Any) -> Optional[list[str]]:
    """A label model's sent ``pass.labels`` (None when ``pass`` or its labels are unset)."""
    block = getattr(model, "pass_", None)
    return None if block is None else block.labels


def _what(type_: str, kind: Optional[str]) -> str:
    """How a 400 names the type: ``rating``, ``hits``, ``label yesno`` …"""
    return type_ if kind is None else f"label {kind}"


def accepts(type_: str, kind: Optional[str] = None) -> str:
    """The accepted-schema sentence a refusal of ``type_`` ends with (``config.ANSWER_ACCEPTS``;
    a label kind's own, ``config.ANSWER_ACCEPTS_KIND``, when the kind is known)."""
    if type_ == "label" and kind in LABEL_KINDS:
        return ANSWER_ACCEPTS_KIND[kind]
    return ANSWER_ACCEPTS[type_]


# ---------------------------------------------------------------------------------------------
# The validators the options models delegate to (api/criterion_options.py)
# ---------------------------------------------------------------------------------------------


def _describe(value: Any) -> str:
    """A short, JSON-flavoured description of a value for a 400
    (``config.ANSWER_GOT``)."""
    if value is None:
        return ANSWER_GOT["null"]
    if isinstance(value, bool):
        return ANSWER_GOT["true"] if value else ANSWER_GOT["false"]
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        cut = len(value) > ANSWER_GOT_MAX_CHARS
        return repr(value[:ANSWER_GOT_MAX_CHARS] + ANSWER_GOT["cut"] if cut else value)
    if isinstance(value, Mapping):
        return ANSWER_GOT["object"].format(keys=sorted(str(k) for k in value))
    if isinstance(value, (list, tuple)):
        return ANSWER_GOT["list"].format(n=len(value))
    return type(value).__name__


def _or_list(items: Sequence[str]) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " or " + items[-1]


# The Unicode categories a label or a meaning may not contain: Cc (control —
# a newline would fake a line of the readout list) and Cf (invisible format
# characters — a zero-width space or a bidi override makes labels that
# display alike pass as different).
_REFUSED_CATEGORIES = ("Cc", "Cf")


def _control(text: str) -> Optional[str]:
    """The first control or format character (Unicode category Cc / Cf) in
    ``text``."""
    return next((ch for ch in text if unicodedata.category(ch) in _REFUSED_CATEGORIES), None)


def _fields_of(model: type[BaseModel]) -> tuple[str, ...]:
    """A model's keys as a caller writes them (aliases)."""
    return tuple(f.alias or name for name, f in model.model_fields.items())


def _check_means(text: Any, where: str, accepted: str) -> int:
    """A meaning's checks (control characters, length); its cleaned length."""
    if text is None:
        return 0
    bad = _control(text)
    if bad is not None:
        raise ValueError(ANSWER_TEXT_CONTROL.format(where=where, code=ord(bad), accepts=accepted))
    n = len(clean(text))
    if n > ANSWER_MEANS_MAX_CHARS:
        raise ValueError(ANSWER_MEANS_TOO_LONG.format(where=where, n=n, max=ANSWER_MEANS_MAX_CHARS,
                                                      accepts=accepted))
    return n


def _check_count(value: Any, key: str, expected: str, accepted: str) -> None:
    """A hits count (``pass.min`` / ``up_to``): null, or a whole number 1..``HITS_CAP``."""
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(ANSWER_FIELD_TYPE.format(key=key, expected=ANSWER_FIELD_EXPECTED[expected],
                                                  got=_describe(value), accepts=accepted))
    if not 1 <= value <= HITS_CAP:
        raise ValueError(HITS_OUT_OF_RANGE.format(key=key, got=value, max=HITS_CAP, env=HITS_CAP_ENV,
                                                  accepts=accepted))


def check_shape(value: Any, *, criterion_type: str) -> Any:
    """The ``answer`` field's before-validator on a ``criterion_type`` (llm / text) criterion:
    one readable sentence per problem (``config`` wording, each starting at ``answer…`` —
    pydantic's location supplies ``options.answer: ``; every refusal of a type, a kind, a key,
    a pass block or ``up_to`` ends with the type's accepted schema). Null, a model instance and
    anything this lets through go on to pydantic unchanged. In order: an object;
    a known ``type`` the criterion type takes (a label or a value on text: ``config.TEXT_ANSWER_TYPE_REFUSED``);
    a label's known ``kind``; only the type / kind's keys (``debias`` off a label yesno / choice
    is ``config.ANSWER_DEBIAS_KIND``, ``pass`` on a value ``config.VALUE_PASS_REFUSED``);
    ``debias`` a bool or null; a value's ``format`` one of ``config.VALUE_FORMATS`` or null;
    ``up_to`` on text; ``pass`` an object of the type's keys, each of its type and range; a hits
    ``up_to``; a label's items (phase 3's checks). Whether ``debias: true`` has a
    readout to debias (the criterion's mode) is the options model's check
    (``config.ANSWER_DEBIAS_NEEDS_READOUT``).

    Raises:
        ValueError: The shape is wrong.
    """
    if value is None or isinstance(value, _Answer):
        return value
    types = ANSWER_TYPES_BY_CRITERION[criterion_type]
    if not isinstance(value, Mapping):
        raise ValueError(ANSWER_SHAPE.format(null_means=ANSWER_NULL_MEANS[criterion_type],
                                             accepts=CRITERION_ACCEPTS[criterion_type],
                                             got=_describe(value)))
    type_ = value.get("type")
    if criterion_type == "text" and isinstance(type_, str) and type_ in TEXT_ANSWER_TYPE_WHY:
        raise ValueError(TEXT_ANSWER_TYPE_REFUSED.format(
            type=type_, why=TEXT_ANSWER_TYPE_WHY[type_],
            criterion_accepts=CRITERION_ACCEPTS["text"], accepts_hits=ANSWER_ACCEPTS["hits"],
            accepts_rating=ANSWER_ACCEPTS["rating"]))
    if not isinstance(type_, str) or type_ not in types:
        raise ValueError(ANSWER_TYPE_UNKNOWN.format(
            types=_or_list(types), criterion_accepts=CRITERION_ACCEPTS[criterion_type],
            got=ANSWER_GOT["no_type"] if "type" not in value else _describe(type_)))
    kind = None
    if type_ == "label":
        kind = value.get("kind")
        if not isinstance(kind, str) or kind not in LABEL_KINDS:
            raise ValueError(ANSWER_KIND_UNKNOWN.format(
                got=ANSWER_GOT["no_kind"] if "kind" not in value else _describe(kind),
                accepts=ANSWER_ACCEPTS["label"]))
    what, accepted = _what(type_, kind), accepts(type_, kind)
    fields = _fields_of(_MODELS[(type_, kind)])
    for key in value:
        if key in fields:
            continue
        if key in _LIST_KEYS.values() and kind in ANSWER_LIST_KEY_HINTS:
            raise ValueError(ANSWER_LIST_KEY.format(key=key, what=what, hint=ANSWER_LIST_KEY_HINTS[kind],
                                                    accepts=accepted))
        if key == _DEBIAS_KEY:
            raise ValueError(ANSWER_DEBIAS_KIND.format(what=what, why=ANSWER_DEBIAS_WHY[what],
                                                       accepts=accepted))
        if key == "pass" and type_ == "value":
            raise ValueError(VALUE_PASS_REFUSED.format(accepts=accepted))
        raise ValueError(ANSWER_UNKNOWN_KEY.format(key=key, what=what, accepts=accepted))
    debias = value.get(_DEBIAS_KEY)
    if debias is not None and not isinstance(debias, bool):
        raise ValueError(ANSWER_FIELD_TYPE.format(key=_DEBIAS_KEY, expected=ANSWER_FIELD_EXPECTED[_DEBIAS_KEY],
                                                  got=_describe(debias), accepts=accepted))
    if type_ == "value":
        fmt = value.get(_FORMAT_KEY)
        if fmt is not None and (not isinstance(fmt, str) or fmt not in VALUE_FORMATS):
            raise ValueError(ANSWER_FIELD_TYPE.format(key=_FORMAT_KEY, expected=ANSWER_FIELD_EXPECTED[_FORMAT_KEY],
                                                      got=_describe(fmt), accepts=accepted))
        return value
    if type_ == "hits" and criterion_type == "text" and value.get("up_to") is not None:
        raise ValueError(HITS_UP_TO_TEXT.format(accepts=accepted))
    block = value.get("pass")
    if block is not None:
        if not isinstance(block, Mapping):
            raise ValueError(ANSWER_PASS_SHAPE.format(got=_describe(block), accepts=accepted))
        for key in block:
            if key not in _PASS_KEYS[type_]:
                raise ValueError(ANSWER_PASS_KEY.format(key=key, type=what, accepts=accepted))
        if type_ == "rating":
            for key in _PASS_KEYS["rating"]:
                line = block.get(key)
                if line is None:
                    continue
                if isinstance(line, bool) or not isinstance(line, (int, float)) or not math.isfinite(line):
                    raise ValueError(ANSWER_FIELD_TYPE.format(
                        key=f"pass.{key}", expected=ANSWER_FIELD_EXPECTED["pass_rating"],
                        got=_describe(line), accepts=accepted))
                if not SCORE_LO <= line <= SCORE_HI:
                    raise ValueError(RATING_PASS_OUT_OF_RANGE.format(key=key, got=_describe(line),
                                                                     accepts=accepted))
        elif type_ == "hits":
            _check_count(block.get("min"), "pass.min", "pass_hits", accepted)
        else:
            labels = block.get("labels")
            if labels is not None and (not isinstance(labels, list)
                                       or not all(isinstance(p, str) for p in labels)):
                raise ValueError(ANSWER_FIELD_TYPE.format(
                    key="pass.labels", expected=ANSWER_FIELD_EXPECTED["pass_labels"],
                    got=_describe(labels), accepts=accepted))
    if type_ == "hits":
        _check_count(value.get("up_to"), "up_to", "up_to", accepted)
    if type_ != "label":
        return value
    total = 0
    if kind == "yesno":
        for key in ("yes_means", "no_means"):
            text = value.get(key)
            if text is not None and not isinstance(text, str):
                raise ValueError(ANSWER_FIELD_TYPE.format(key=key, expected=ANSWER_FIELD_EXPECTED[key],
                                                          got=_describe(text), accepts=accepted))
            total += _check_means(text, key, accepted)
    key = _LIST_KEYS.get(kind)
    if key is not None:
        items = value.get(key, [])
        if not isinstance(items, list):
            raise ValueError(ANSWER_FIELD_TYPE.format(key=key, expected=ANSWER_FIELD_EXPECTED[key],
                                                      got=_describe(items), accepts=accepted))
        for i, item in enumerate(items):
            if isinstance(item, str):
                label, means, where = item, None, f"{key}[{i}]"
            elif isinstance(item, AnswerLabel):
                label, means, where = item.label, item.means, f"{key}[{i}].label"
            elif (isinstance(item, Mapping) and "label" in item and set(item) <= {"label", "means"}
                  and isinstance(item["label"], str)
                  and (item.get("means") is None or isinstance(item.get("means"), str))):
                label, means, where = item["label"], item.get("means"), f"{key}[{i}].label"
            else:
                raise ValueError(ANSWER_LABEL_SHAPE.format(key=key, i=i, got=_describe(item),
                                                           accepts=accepted))
            bad = _control(label)
            if bad is not None:
                raise ValueError(ANSWER_TEXT_CONTROL.format(where=where, code=ord(bad), accepts=accepted))
            if not label_key(label):
                raise ValueError(ANSWER_LABEL_BLANK.format(key=key, i=i, max=ANSWER_LABEL_MAX_CHARS,
                                                           accepts=accepted))
            n = len(clean(label))
            if n > ANSWER_LABEL_MAX_CHARS:
                raise ValueError(ANSWER_LABEL_TOO_LONG.format(key=key, i=i, n=n, max=ANSWER_LABEL_MAX_CHARS,
                                                              accepts=accepted))
            total += n + _check_means(means, f"{key}[{i}].means", accepted)
        if len(items) < ANSWER_MIN_LABELS:
            raise ValueError(ANSWER_TOO_FEW_LABELS.format(key=key, min=ANSWER_MIN_LABELS, n=len(items),
                                                          accepts=accepted))
    if total > ANSWER_LIST_MAX_CHARS:
        raise ValueError(ANSWER_LIST_TOO_LONG.format(n=total, max=ANSWER_LIST_MAX_CHARS, accepts=accepted))
    return value


def _model_labels(model: BaseModel) -> list[str]:
    """A validated label model's label texts, as sent."""
    if model.kind == "yesno":
        return list(YESNO_LABELS)
    items = getattr(model, _LIST_KEYS[model.kind])
    return [item if isinstance(item, str) else item.label for item in items]


def check_answer(model: Any, *, criterion_type: str) -> Any:
    """The ``answer`` field's after-validator, on the validated model:

      * a rating: its RESOLVED lines (an unset one is its default) in order — ``marginal_min
        <= min`` (``config.RATING_PASS_ORDER``, naming which line was a default);
      * a label: labels unique and ``pass.labels`` naming known labels, none twice and not all
        of them — every comparison by :func:`label_key`. An EMPTY ``pass.labels`` is not
        checked here (``CriterionInput`` names the criterion in its refusal).

    Raises:
        ValueError: ``config.RATING_PASS_ORDER`` / ``ANSWER_LABELS_DUPLICATE`` /
            ``ANSWER_PASS_*``.
    """
    if model is None:
        return model
    if isinstance(model, RatingAnswer):
        sent = model.pass_
        if sent is not None:
            line = SCORE_PASS_MIN if sent.min is None else sent.min
            marginal = SCORE_MARGINAL_MIN if sent.marginal_min is None else sent.marginal_min
            if exact(marginal) > exact(line):
                raise ValueError(RATING_PASS_ORDER.format(
                    marginal_min=_describe(marginal),
                    marginal_default=RATING_PASS_DEFAULT_MARK if sent.marginal_min is None else "",
                    min=_describe(line), min_default=RATING_PASS_DEFAULT_MARK if sent.min is None else "",
                    accepts=ANSWER_ACCEPTS["rating"]))
        return model
    if not is_label(model):
        return model
    accepted = accepts("label", model.kind)
    seen: dict[str, str] = {}
    for text in _model_labels(model):
        k = label_key(text)
        if k in seen:
            raise ValueError(ANSWER_LABELS_DUPLICATE.format(key=_LIST_KEYS.get(model.kind, "labels"),
                                                            a=seen[k], b=text, accepts=accepted))
        seen[k] = text
    sent_labels = _sent_pass_labels(model)
    if sent_labels is not None:
        named: dict[str, str] = {}
        for name in sent_labels:
            k = label_key(name)
            if k not in seen:
                raise ValueError(ANSWER_PASS_UNKNOWN.format(name=name, accepts=accepted))
            if k in named:
                raise ValueError(ANSWER_PASS_DUPLICATE.format(a=named[k], b=name, accepts=accepted))
            named[k] = name
        if sent_labels and len(named) == len(seen):
            raise ValueError(ANSWER_PASS_ALL.format(accepts=accepted))
    return model


# ---------------------------------------------------------------------------------------------
# The declarations: @answer_spec (GET /answer-types)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class KindSpec:
    """One label kind, as ``GET /answer-types`` serves it (``types.label.kinds``)."""

    kind: str
    description: str
    model: type                        # its pydantic request model
    pass_rule: str
    defaults: dict                     # its resolved pass block when unset (or {}: no verdict)
    readout: dict                      # {"fast": ..., "reasoned": ...}
    allows: dict                       # {"hint", "boxes", "references", "score_false"}

    def as_dict(self) -> dict[str, Any]:
        return {
            "description": self.description,
            "answer_schema": self.model.model_json_schema(),
            "accepts": accepts("label", self.kind),
            "pass_rule": self.pass_rule,
            "defaults": dict(self.defaults),
            "readout": dict(self.readout),
            "allows": dict(self.allows),
        }


@dataclass(frozen=True)
class AnswerSpec:
    """One answer type, as ``GET /answer-types`` serves it."""

    type: str
    description: str
    schema: Any                        # its pydantic model (or a label's union) -> answer_schema
    pass_rule: str
    defaults: dict                     # the resolved pass block when unset (or {})
    # keyed by criterion type: the default aggregate (api.default_aggregate reads the same
    # config constants — llm/ never imports api/); an llm rating's is by its hint.
    aggregate: dict
    readout: dict
    allows: dict
    signal_floor: str
    result: str                        # where the answer is in a unit's detail
    kinds: tuple[KindSpec, ...] = ()   # a label's kinds

    def as_dict(self) -> dict[str, Any]:
        out = {
            "description": self.description,
            "answer_schema": TypeAdapter(self.schema).json_schema(),
            "accepts": ANSWER_ACCEPTS[self.type],
            "pass_rule": self.pass_rule,
            "defaults": dict(self.defaults),
            "rules": list(ANSWER_RULES[self.type]),
            "aggregate": {k: (dict(v) if isinstance(v, dict) else v) for k, v in self.aggregate.items()},
            "judging": dict(ANSWER_JUDGING[self.type]),
            # How each mode reads the answer, and the fast paths' rules (config.ANSWER_READOUT_SUMMARY).
            "readout": {**self.readout, "paths": dict(ANSWER_READOUT_SUMMARY[self.type])},
            "allows": dict(self.allows),
            "signal_floor": self.signal_floor,
            "result": self.result,
        }
        if self.kinds:
            out["kinds"] = {k.kind: k.as_dict() for k in self.kinds}
        return out


# type -> its declaration / its resolver (registration order = ANSWER_TYPES).
_ANSWER_SPECS: dict[str, AnswerSpec] = {}
_RESOLVERS: dict[str, Callable[[Any], dict]] = {}


def answer_spec(spec: AnswerSpec) -> Callable:
    """Declare an answer type on its resolver: registered under
    ``spec.type`` (``answer_specs()``), attached as ``fn.answer_spec``."""

    def decorate(fn: Callable) -> Callable:
        if spec.type in _ANSWER_SPECS:
            raise ValueError(f"answer type {spec.type!r} is declared twice")
        _ANSWER_SPECS[spec.type] = spec
        _RESOLVERS[spec.type] = fn
        fn.answer_spec = spec
        return fn

    return decorate


def answer_specs() -> dict[str, AnswerSpec]:
    """Every declared answer type, in declaration order."""
    return dict(_ANSWER_SPECS)


_DIGITS_SPAN = f"{FAST_DIGITS[0]}-{FAST_DIGITS[-1]}"
_LIST_READOUT = (
    "letters in list order (the model's fast.alphabet) up to its label_cap; digits "
    f"{_DIGITS_SPAN} when a label is itself a readout letter (at most {len(FAST_DIGITS)} labels); "
    "number codes above label_cap (" + ", ".join(
        f"{lo}-{lo + cap - 1}" for cap, lo in ANSWER_CODE_TIERS) + ")"
)
# The judged label verdict's rule, in the declarations below (config.LABEL_PASS_ABOVE).
_PASS_IFF = f"PASS iff P(pass) > {LABEL_PASS_ABOVE}"
_REASONED_LABEL = (
    f'the scaffold {{"answer": <label text>, "confidence": {CONFIDENCE_MIN}-{CONFIDENCE_MAX}, '
    '"reason"} (call kind answer, no measured confidence); the label is matched ignoring '
    "case, spaces, quotes and brackets"
)
_REASONED_HITS = (
    f'the scaffold {{"count": <whole number>, "confidence": {CONFIDENCE_MIN}-{CONFIDENCE_MAX}, '
    '"reason"} (call kind answer, no measured confidence); a count that is not a whole number is '
    "a retry, never made up"
)
_REASONED_VALUE = (
    f'the scaffold {{"value": <string, or null when it is not on the page>, "confidence": '
    f'{CONFIDENCE_MIN}-{CONFIDENCE_MAX}, "reason"}} (call kind answer, no measured confidence); '
    "a value that does not parse as its format is a retry, never stored as text"
)
# choice's / levels' description: the labels maximum, by its env var.
_MAX_LABELS_NOTE = f"at most {ANSWER_MAX_LABELS_ENV} — caps.max_labels"
# A kind's `allows.debias` when it takes options.answer.debias (config.DEBIAS_KINDS).
_DEBIAS_ALLOWED = (
    "yes, mode fast / adaptive only (true on a reasoned criterion is a 400): two readouts — the "
    "labels as listed, then reversed (label fast_reversed/<name>, call kind fast; the second "
    "shares the cached prefix, about 1.1-1.2x one readout) — averaged RAW: the kind's "
    "fast.calibration.label leaf is not applied (it was fitted on the listed order alone); "
    "either refused or capped is the readout's failure (fast: the unit errors; adaptive: it "
    "escalates); detail.answer.orders keeps both"
)


@answer_spec(AnswerSpec(
    type="rating",
    description=(
        f"A {SCORE_LO}-{SCORE_HI} score: an llm criterion's default (options.hint picks the rubric), a "
        "text criterion's closeness to its pattern (fuzzy: the threshold scores "
        f"{SCORE_PASS_MIN}, a perfect match {SCORE_HI}), and the fixed answer of cv / detector "
        "criteria (default bands)"
    ),
    schema=RatingAnswer,
    pass_rule=(
        f"pass {{min, marginal_min}}: PASS from min, MARGINAL from marginal_min, FAIL under it "
        f"({SCORE_PASS_MIN} / {SCORE_MARGINAL_MIN} when unset; equal = no MARGINAL band; "
        "decimals allowed); judged unrounded"
    ),
    defaults={"pass": {"min": SCORE_PASS_MIN, "marginal_min": SCORE_MARGINAL_MIN}},
    aggregate={"llm": {"by_hint": RATING_AGGREGATE_POINTER}, "text": TEXT_RATING_AGGREGATE},
    readout={
        "fast": f"a digit {_DIGITS_SPAN} (score = digit + {FAST_SCORE_OFFSET}); its band "
                "probabilities under the criterion's pass block",
        "reasoned": 'the scoring call\'s {"score", "verdict", "confidence", "reason"}',
    },
    allows={
        "hint": "quality | presence | auto (llm; unset = auto) — the one answer that takes one",
        "boxes": "yes (llm) — the loop runs when the score reaches the criterion's pass.min",
        "references": ANSWER_ALLOWS_REFERENCES["rating"],
        "score_false": ANSWER_ALLOWS_SCORE_FALSE,
        "debias": "no — a 1-10 score has no list to reverse (a 400)",
    },
    signal_floor=ANSWER_SIGNAL_FLOORS["rating"],
    result="detail.confidence (llm) and detail.unit",
))
def _resolve_rating(answer: RatingAnswer) -> dict:
    sent = answer.pass_
    return {"type": "rating", "pass": {
        "min": SCORE_PASS_MIN if sent is None or sent.min is None else sent.min,
        "marginal_min": (SCORE_MARGINAL_MIN if sent is None or sent.marginal_min is None
                         else sent.marginal_min),
    }}


@answer_spec(AnswerSpec(
    type="hits",
    description=(
        "A count: a text criterion's default (its matches) and, on an llm criterion, how many of "
        "something the page shows"
    ),
    schema=HitsAnswer,
    pass_rule=(
        f"pass {{min}}: PASS at min or more ({HITS_DEFAULT_PASS_MIN} when unset; 1-{HITS_CAP}); "
        f"llm: PASS {SCORE_HI} / FAIL {SCORE_LO}; text: its rubric (a fuzzy near miss 1-6)"
    ),
    defaults={"pass": {"min": HITS_DEFAULT_PASS_MIN}},
    aggregate={"llm": HITS_AGGREGATE, "text": HITS_AGGREGATE},
    readout={
        "fast": "one digit 0-" + str(HITS_DIGIT_TOP) + " (\"" + str(HITS_DIGIT_TOP) + "\" = "
                + str(HITS_DIGIT_TOP) + " or more) when the model has no fast.prefill and the "
                "answer's up_to is at most " + str(HITS_DIGIT_TOP) + "; else the number written "
                "out — every count, or every count under up_to — the digit branches it did not "
                "write resolved by prefilled continuations (fast.prefill)",
        "reasoned": _REASONED_HITS,
    },
    allows={
        "hint": ANSWER_ALLOWS_NO_HINT,
        "boxes": "no — a count names no single feature",
        "references": ANSWER_ALLOWS_REFERENCES["hits"],
        "score_false": ANSWER_ALLOWS_SCORE_FALSE,
        "debias": "no — a count has no list to reverse (a 400)",
    },
    signal_floor=ANSWER_SIGNAL_FLOORS["hits"],
    result="detail.answer (llm; text: the match record) and detail.unit",
))
def _resolve_hits(answer: HitsAnswer) -> dict:
    sent = answer.pass_
    return {"type": "hits",
            "pass": {"min": HITS_DEFAULT_PASS_MIN if sent is None or sent.min is None else sent.min},
            "up_to": answer.up_to}


_LABEL_KINDS_SPECS: tuple[KindSpec, ...] = (
    KindSpec(
        kind="yesno",
        description=(
            f"yes or no; yes_means / no_means (one line each, at most {ANSWER_MEANS_MAX_CHARS} "
            "characters) say what each means"
        ),
        model=YesNoAnswer,
        pass_rule=(
            f"pass.labels {json.dumps(list(YESNO_LABELS[:1]))} or {json.dumps(list(YESNO_LABELS[1:]))} — "
            f"{json.dumps(list(YESNO_DEFAULT_PASS))} when unset; {_PASS_IFF}"
        ),
        defaults={"pass": {"labels": list(YESNO_DEFAULT_PASS)}},
        readout={
            "fast": f"two letters: the model's fast.alphabet's first is {YESNO_LABELS[0]}, its second "
                    f"{YESNO_LABELS[1]}",
            "reasoned": _REASONED_LABEL,
        },
        allows={
            "hint": ANSWER_ALLOWS_NO_HINT,
            "boxes": f"yes — located where the answer is {YESNO_LABELS[0]}, whatever pass says",
            "references": ANSWER_ALLOWS_REFERENCES["yesno"],
            "score_false": ANSWER_ALLOWS_SCORE_FALSE,
            "debias": _DEBIAS_ALLOWED,
        },
    ),
    KindSpec(
        kind="choice",
        description=(
            f"one of {ANSWER_MIN_LABELS} or more labels (each a string or {{label, means}}; "
            f"{_MAX_LABELS_NOTE})"
        ),
        model=ChoiceAnswer,
        pass_rule=f"pass.labels names the labels that PASS (never all of them); {_PASS_IFF}; "
                  "without it, no verdict",
        defaults={},
        readout={"fast": _LIST_READOUT, "reasoned": _REASONED_LABEL},
        allows={
            "hint": ANSWER_ALLOWS_NO_HINT,
            "boxes": "no — a choice names no single feature",
            "references": ANSWER_ALLOWS_REFERENCES["choice"],
            "score_false": ANSWER_ALLOWS_SCORE_FALSE_LIST,
            "debias": _DEBIAS_ALLOWED,
        },
    ),
    KindSpec(
        kind="levels",
        description=(
            f"one of {ANSWER_MIN_LABELS} or more levels, LOWEST FIRST (each a string or {{label, "
            f"means}}; {_MAX_LABELS_NOTE})"
        ),
        model=LevelsAnswer,
        pass_rule=(
            "pass.labels names the levels that PASS — any subset, so a middle band works (never all "
            f"of them); {_PASS_IFF}; without it, no verdict"
        ),
        defaults={},
        readout={"fast": _LIST_READOUT, "reasoned": _REASONED_LABEL},
        allows={
            "hint": ANSWER_ALLOWS_NO_HINT,
            "boxes": "no — a level names no single feature",
            "references": ANSWER_ALLOWS_REFERENCES["levels"],
            "score_false": ANSWER_ALLOWS_SCORE_FALSE_LIST,
            "debias": "no — levels are listed lowest first, and reversing them would change what the "
                      "order means (a 400)",
        },
    ),
)


@answer_spec(AnswerSpec(
    type="label",
    description="One label of a list, by kind: yesno, choice or levels (an llm criterion)",
    schema=LabelAnswer,
    pass_rule=f"pass {{labels}}: the labels that PASS; {_PASS_IFF} (score {SCORE_HI}, else FAIL and "
              f"{SCORE_LO}; never MARGINAL)",
    defaults={},
    aggregate={"llm": LABEL_AGGREGATE},
    readout={"fast": _LIST_READOUT, "reasoned": _REASONED_LABEL},
    allows={
        "hint": ANSWER_ALLOWS_NO_HINT,
        "boxes": f"yesno only — located where the answer is {YESNO_LABELS[0]}",
        "references": ANSWER_ALLOWS_REFERENCES["label"],
        "score_false": ANSWER_ALLOWS_SCORE_FALSE,
        "debias": "yesno and choice, mode fast / adaptive only — see kinds.<kind>.allows.debias",
    },
    signal_floor=ANSWER_SIGNAL_FLOORS["label"],
    result="detail.answer and detail.unit",
    kinds=_LABEL_KINDS_SPECS,
))
def _resolve_label(answer: Any) -> dict:
    kind = answer.kind
    sent = _sent_pass_labels(answer)
    if kind == "yesno":
        if sent is not None:
            keys = {label_key(p) for p in sent}
            labels = [label for label in YESNO_LABELS if label_key(label) in keys]
        else:
            labels = list(YESNO_DEFAULT_PASS)
        return {
            "type": "label",
            "kind": "yesno",
            "yes_means": _clean_or_none(answer.yes_means),
            "no_means": _clean_or_none(answer.no_means),
            "pass": {"labels": labels},
            _DEBIAS_KEY: bool(answer.debias),
        }
    key = _LIST_KEYS[kind]
    items = []
    for item in getattr(answer, key):
        text, means = (item, None) if isinstance(item, str) else (item.label, item.means)
        items.append({"label": clean(text), "means": _clean_or_none(means)})
    block = None
    if sent is not None:
        keys = {label_key(p) for p in sent}
        block = {"labels": [item["label"] for item in items if label_key(item["label"]) in keys]}
    out = {"type": "label", "kind": kind, key: items, "pass": block}
    if kind in DEBIAS_KINDS:
        out[_DEBIAS_KEY] = bool(answer.debias)
    return out


@answer_spec(AnswerSpec(
    type="value",
    description=(
        "The value the criterion names, read off the page (an llm criterion; its name is the "
        "question, instructions included): text exactly as written, a number, or a full date — "
        "PASS when found"
    ),
    schema=ValueAnswer,
    pass_rule=(
        f"no pass block: PASS (score {SCORE_HI}) when the value was found, FAIL (score {SCORE_LO}) "
        "when it is not on the page; never MARGINAL"
    ),
    defaults={"format": VALUE_DEFAULT_FORMAT},
    aggregate={"llm": VALUE_AGGREGATE},
    readout={
        "fast": f"the value written out, greedy, posted once (at most {VALUE_FAST_MAX_TOKENS} tokens), "
                "or an empty answer (the end token alone) when it is not on the page; its "
                "confidence the probability of the whole written answer (uncalibrated)",
        "reasoned": _REASONED_VALUE,
    },
    allows={
        "hint": ANSWER_ALLOWS_NO_HINT,
        "boxes": "yes — the loop runs where the value was found (the final answer's found)",
        "references": ANSWER_ALLOWS_REFERENCES["value"],
        "score_false": ANSWER_ALLOWS_SCORE_FALSE,
        "debias": "no — a value has no list to reverse (a 400)",
    },
    signal_floor=ANSWER_SIGNAL_FLOORS["value"],
    result="detail.answer and detail.unit",
))
def _resolve_value(answer: ValueAnswer) -> dict:
    return {"type": "value", "format": answer.format or VALUE_DEFAULT_FORMAT}


def resolve(answer: Any, *, criterion_type: str) -> dict:
    """The canonical form of a ``criterion_type`` criterion's answer (a model, a dict that
    validates as one, or None = the criterion type's default) — a VALID input, which
    ``options_used`` carries and ``identity()`` compares, every default filled in. It never
    depends on the criterion's ``score`` (which only says whether it counts toward the overall):

      * rating → ``{type, pass: {min, marginal_min}}`` (an unset line its default, a sent one as
        sent — an int stays an int);
      * hits → ``{type, pass: {min}, up_to}`` (``pass.min`` 1 when unset);
      * label → ``{type, kind, yes_means, no_means | labels | levels, pass}``: every label and
        meaning :func:`clean` (a blank meaning None); ``pass`` ``{labels}`` the canonical label
        texts IN LABEL ORDER — yesno's default ``["yes"]`` when unset; a choice / levels' as
        sent, else null: it then has NO verdict (``units.has_verdict``); a yesno or a choice
        (``config.DEBIAS_KINDS``) adds ``debias`` (false when unset) — a debiased answer is
        another measurement, so it is part of the identity;
      * value → ``{type, format}`` (``format`` ``config.VALUE_DEFAULT_FORMAT`` when unset).

    ``"pass": {}`` (or a block missing a key) resolves as unset.
    """
    if answer is None:
        answer = {"type": DEFAULT_ANSWER_TYPE_BY_CRITERION[criterion_type]}
    if isinstance(answer, Mapping):
        answer = _ADAPTERS[criterion_type].validate_python(dict(answer))
    return _RESOLVERS[answer.type](answer)


def _field_dict(f: Any) -> dict[str, Any]:
    out = {"kind": f.kind, "description": f.description}
    if getattr(f, "nullable", False):
        out["nullable"] = True
    if getattr(f, "when", None):
        out["when"] = f.when
    return out


def answer_types_payload() -> dict[str, Any]:
    """``GET /answer-types``: which types each criterion type takes, where
    options.answer applies, the caps, what ``detail.unit`` / ``detail.answer`` report, and every
    declared type (a label's kinds under it). ``max_labels`` is read at call time
    (``config.ANSWER_MAX_LABELS``)."""
    return {
        "criterion_types": {
            ct: {"types": list(ANSWER_TYPES_BY_CRITERION.get(ct, (FIXED_ANSWER_TYPE,))),
                 "default": DEFAULT_ANSWER_TYPE_BY_CRITERION[ct],
                 "settable": ct in ANSWER_TYPES_BY_CRITERION}
            for ct in DEFAULT_ANSWER_TYPE_BY_CRITERION
        },
        "applies_to": ANSWER_APPLIES_TO,
        "caps": {
            "hits_max": HITS_CAP,
            "min_labels": ANSWER_MIN_LABELS,
            "max_labels": config.ANSWER_MAX_LABELS,
            "fast_max_labels": ANSWER_CODES_MAX_LABELS,
            "label_chars": ANSWER_LABEL_MAX_CHARS,
            "means_chars": ANSWER_MEANS_MAX_CHARS,
            "list_chars": ANSWER_LIST_MAX_CHARS,
        },
        "unit": UNIT_NOTE,
        "result": {
            "unit": {t: {k: _field_dict(f) for k, f in fields.items()} for t, fields in units.UNIT_DETAIL.items()},
            "answer": {"hits": {k: f.as_dict() for k, f in HITS_DETAIL.items()},
                       "label": {k: f.as_dict() for k, f in LABEL_DETAIL.items()},
                       "value": {k: f.as_dict() for k, f in VALUE_DETAIL.items()}},
        },
        "types": {t: spec.as_dict() for t, spec in _ANSWER_SPECS.items()},
    }


# ---------------------------------------------------------------------------------------------
# A label answer's fast readout scheme (shared by the submit check and the run)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ReadoutScheme:
    """How a fast readout names one label answer's labels on one model."""

    kind: str                          # "letters" | "digits" | "codes"
    symbols: tuple[str, ...]           # one per label, in label order
    code_lo: Optional[int] = None
    code_hi: Optional[int] = None
    width: Optional[int] = None
    max_tokens: int = 1                # 1, or width + config.FAST_CODES_EXTRA_TOKENS


# AnswerSchemeError.reason -> its 400 (config wording).
_SCHEME_WORDING: dict[str, str] = {
    "marker_blank": ANSWER_READOUT_MARKER_BLANK,
    "marker_same": ANSWER_READOUT_MARKER_SAME,
    "too_many": ANSWER_READOUT_TOO_MANY,
    "code_collides": ANSWER_READOUT_CODE_COLLIDES,
    "letter_collides": ANSWER_READOUT_LETTER_COLLIDES,
    "digit_collides": ANSWER_READOUT_DIGIT_COLLIDES,
}


class AnswerSchemeError(ValueError):
    """A fast readout cannot name this criterion's labels on this model.
    ``reason`` is one of ``marker_blank`` / ``marker_same`` / ``too_many``
    / ``code_collides`` / ``letter_collides`` / ``digit_collides``;
    ``fields`` fill its wording."""

    def __init__(self, reason: str, **fields: Any) -> None:
        if reason not in _SCHEME_WORDING:
            raise ValueError(f"unknown scheme refusal {reason!r}")
        self.reason = reason
        self.fields = fields
        super().__init__(f"{reason}: {fields}")

    def message(self, name: str, model: str) -> str:
        """The caller-facing sentence (``config.ANSWER_READOUT_*``)."""
        return _SCHEME_WORDING[self.reason].format(name=name, model=model, **self.fields)


def _code_collides(key: str, lo: int, hi: int, width: int) -> bool:
    """Whether an all-digit label key is a number a codes readout over
    ``lo..hi`` could take for a code: equal to one, the start of some, or
    one followed by more digits. Codes never start with 0."""
    if key.startswith("0"):
        return False
    if len(key) <= width:
        span = 10 ** (width - len(key))
        first, last = int(key) * span, (int(key) + 1) * span - 1
        return first <= hi and last >= lo
    return lo <= int(key[:width]) <= hi


def readout_scheme(resolved: Mapping[str, Any], fast: Any) -> ReadoutScheme:
    """How a fast readout names ``resolved``'s labels on a model whose
    ``fast:`` block is ``fast`` (its ``alphabet``, ``label_cap`` and
    ``strip_markers``). Every rule reads the labels AS THE FAST PROMPT SHOWS
    THEM — ``fast.strip_markers`` removed (``utils.strip_markers``, as
    ``llm.prompts`` does) — by :func:`label_key`:

    0. a label blank without the markers is ``marker_blank``, two the same
       without them ``marker_same``.

    Then the first match wins:

    1. more labels than ``fast.label_cap`` → number CODES, from the first
       ``ANSWER_CODE_TIERS`` tier that fits (none: ``too_many``); a label
       that is a number the readout could take for a code is
       ``code_collides``. A single-letter label is fine here (codes carry no
       letters).
    2. a label whose key is one character of the alphabet (case-folded) →
       DIGITS ``0-9`` — over ten labels ``letter_collides``; a single-digit
       label, or an all-digit one starting with one of the readout's digits
       (``"15"`` beside the digit ``1``: the misread codes refuse too),
       ``digit_collides``.
    3. otherwise LETTERS, ``fast.alphabet[:n]``.

    Raises:
        AnswerSchemeError: As above (a 400 at submit, a unit error at run).
    """
    labels = [item["label"] for item in labels_of(resolved)]
    markers = getattr(fast, "strip_markers", None) or ()
    keys = [label_key(strip_markers(text, markers)) for text in labels]
    if markers:
        shown: dict[str, str] = {}
        for text, key in zip(labels, keys):
            if not key:
                raise AnswerSchemeError("marker_blank", label=text)
            if key in shown:
                raise AnswerSchemeError("marker_same", a=shown[key], b=text)
            shown[key] = text
    n = len(labels)
    cap = int(fast.label_cap)
    if n > cap:
        tier = next(((top, lo) for top, lo in ANSWER_CODE_TIERS if n <= top), None)
        if tier is None:
            raise AnswerSchemeError("too_many", n=n, max=ANSWER_CODES_MAX_LABELS)
        lo = tier[1]
        width = len(str(lo))
        hi = lo + n - 1
        for text, key in zip(labels, keys):
            if _ASCII_DIGITS.fullmatch(key) and _code_collides(key, lo, hi, width):
                raise AnswerSchemeError("code_collides", n=n, cap=cap, lo=lo, hi=hi, label=text)
        return ReadoutScheme(
            kind="codes", symbols=tuple(str(lo + i) for i in range(n)), code_lo=lo, code_hi=hi,
            width=width, max_tokens=width + FAST_CODES_EXTRA_TOKENS,
        )
    letters = {c.casefold() for c in fast.alphabet}
    collides = next((t for t, k in zip(labels, keys) if len(k) == 1 and k in letters), None)
    if collides is not None:
        if n > len(FAST_DIGITS):
            raise AnswerSchemeError("letter_collides", label=collides, n=n)
        symbols = tuple(FAST_DIGITS[:n])
        digit = next((t for t, k in zip(labels, keys)
                      if k in FAST_DIGITS or (_ASCII_DIGITS.fullmatch(k) and k[0] in symbols)), None)
        if digit is not None:
            raise AnswerSchemeError("digit_collides", label=digit)
        return ReadoutScheme(kind="digits", symbols=symbols)
    return ReadoutScheme(kind="letters", symbols=tuple(fast.alphabet[:n]))


# ---------------------------------------------------------------------------------------------
# A hits answer's fast readout scheme (shared by the submit check and the run)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class HitsScheme:
    """How a fast readout reads one hits answer's count on one model.

    ``kind``: ``digit`` (one digit, ``cap`` = ``config.HITS_DIGIT_TOP``: "9 or more") or
    ``number`` (the number written out, its open digit branches resolved by prefilled
    continuations; ``cap`` = the need ``C``, None = the ceiling ``10 ** HITS_READOUT_MAX_DIGITS``).
    ``need`` is ``units.hits_need`` (the answer's ``up_to``, or None: every count exactly)."""

    kind: str
    cap: Optional[int]
    max_tokens: int
    need: Optional[int]


class HitsSchemeError(ValueError):
    """A fast hits readout needs the number written out (more than one digit) and the model has
    no ``fast.prefill``. ``need`` / ``reason`` (a ``config.HITS_NEED_WORDING`` key) word it."""

    def __init__(self, need: Optional[int], reason: str) -> None:
        if reason not in HITS_NEED_WORDING:
            raise ValueError(f"unknown hits need {reason!r}")
        self.need = need
        self.reason = reason
        super().__init__(f"{reason}: {need}")

    def message(self, name: str, model: str, ids: Sequence[str]) -> str:
        """The caller-facing sentence (``config.HITS_NEEDS_PREFILL``)."""
        return HITS_NEEDS_PREFILL.format(
            name=name, need=HITS_NEED_WORDING[self.reason].format(n=self.need),
            ids=list(ids) or "none", model=model, accepts=ANSWER_ACCEPTS["hits"])


def hits_scheme(resolved: Mapping[str, Any], fast: Any) -> HitsScheme:
    """The one choice of a hits readout's path (the submit check and the run call
    it alike): ``C = units.hits_need`` (the answer's ``up_to``, else None — every count read in
    full; the verdict is read from that count), then

      * the model has ``fast.prefill`` → ALWAYS the number path: ``cap = C`` (its "C or more"
        bucket exact; None = the ceiling), ``max_tokens = config.HITS_NUMBER_MAX_TOKENS``;
      * no ``fast.prefill``, ``C`` set and ``C <= config.HITS_DIGIT_TOP`` → the one-digit path:
        ``cap = HITS_DIGIT_TOP`` (the "9 or more" bucket is at or above ``C``, so exact for
        everything needed), ``max_tokens`` 1 + 2 × ``FAST_CODES_EXTRA_TOKENS`` (the number path's
        allowance: a lead token, then room after the digit for the run-past check).

    Raises:
        HitsSchemeError: Otherwise — the number path on a model without ``fast.prefill``
            (``config.HITS_NEEDS_PREFILL`` at submit; ``READOUT_SCHEME_CHANGED`` at run).
    """
    need = units.hits_need(resolved)
    if getattr(fast, "prefill", None) is not None:
        return HitsScheme(kind="number", cap=need, max_tokens=HITS_NUMBER_MAX_TOKENS, need=need)
    if need is not None and need <= HITS_DIGIT_TOP:
        return HitsScheme(kind="digit", cap=HITS_DIGIT_TOP, max_tokens=HITS_DIGIT_MAX_TOKENS,
                          need=need)
    raise HitsSchemeError(need, "every" if need is None else "up_to")


# ---------------------------------------------------------------------------------------------
# detail.answer — declared, then produced
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AnswerField:
    """One ``detail.answer`` key (``analysis.llm_eval`` wraps each as a
    ``FieldSpec``; ``kind`` is one of ``result_specs.KINDS``). ``when`` — the key is present
    only then (None: always)."""

    kind: str
    description: str
    nullable: bool = False
    when: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "description": self.description,
                **({"nullable": True} if self.nullable else {}),
                **({"when": self.when} if self.when else {})}


# A label's distribution and P(pass) live in detail.unit (its `distribution`, `bands.PASS`), not
# here — one home for them on every answer type.
LABEL_DETAIL: dict[str, AnswerField] = {
    "type": AnswerField("string", "label."),
    "kind": AnswerField("string", "The label answer's kind: yesno, choice or levels."),
    "label": AnswerField("string", "The answer: its label's text as resolved (options_used). A "
                                   "reference-guided mean of reasoned calls: the most supported "
                                   "label on the verdict's side (without a verdict: the most "
                                   "supported), the first listed on a tie."),
    "index": AnswerField("integer", "The label's position in the labels (yesno: 0 = yes; levels: 0 = "
                                    "the lowest)."),
    "confidence": AnswerField(
        "integer", f"{CONFIDENCE_MIN}-{CONFIDENCE_MAX}. A readout: 100 × the probability on the "
                   "verdict's side — without a verdict (a choice / levels without pass.labels) 100 × "
                   "the label's probability; a stated answer: the stated number. At an aggregate "
                   "level: any / worst / all the kept member's own; mean the mixture's, the same "
                   "way. A reference-guided mean (detail.reference) pools its calls as ONE answer: "
                   "readouts the averaged distribution's, the same way; reasoned calls the "
                   "support of the verdict's side (each call's stated confidence counted for its "
                   "own label's side, averaged over the calls; without a verdict: for its label)."),
    "source": AnswerField(
        "string", "readout | stated; an aggregate under mean: the members' common source, else "
                  "mixed."),
    "calibrated": AnswerField(
        "boolean", "The kind's fast.calibration.label was applied (never on a number-code readout, "
                   "nor on a debiased answer — the mean of its two raw readouts); under mean: "
                   "every member's was."),
    "coverage": AnswerField(
        "number", "The readout's coverage (the probability on the labels / on valid codes; a "
                  "debiased answer: the lower of its two readouts'); null for a stated answer; "
                  "under mean the lowest.", nullable=True),
    "unseen_bound": AnswerField(
        "number", "The readout's estimate of what it could not place (codes: unresolved + "
                  "unlisted; a debiased answer: the higher of its two readouts'); null for a "
                  "stated answer; under mean the highest.", nullable=True),
    "readout": AnswerField(
        "string", "letters | digits | codes — how the readout named the labels; null for a stated "
                  "answer (or members that differ).", nullable=True),
    "tokens": AnswerField(
        "integer", "The generated positions read (1 for letters / digits; a code's digits, plus any "
                   "lead; a debiased answer: both readouts' added); null for a stated answer and "
                   "under mean.", nullable=True),
    "stated_defaulted": AnswerField(
        "boolean", f"A stated answer's confidence was missing and made up "
                   f"({STATED_CONFIDENCE_DEFAULT}); null for a readout.",
        nullable=True),
    "orders": AnswerField(
        "array", "A debiased readout's two readouts, in call order — [{order: "
                 + " | ".join(DEBIAS_ORDERS) + ", distribution: {label: p} in label order (the "
                 "readout's RAW probabilities, mapped back from its positions), coverage, "
                 "unseen_bound}] — each readout's own data, unchanged; the answer's distribution "
                 "(detail.unit) is the mean of the two, never calibrated, so it is recomputable "
                 "from these alone. Kept by any / worst / all (the member whole), not by a mean "
                 "level (each member's is in items[]).",
        when="options.answer.debias is true and a readout answered"),
}
HITS_DETAIL: dict[str, AnswerField] = {
    "type": AnswerField("string", "hits."),
    "count": AnswerField(
        "number", "The count the verdict was judged from (a readout's likeliest; a stated one as "
                  "stated); under mean the average (may be fractional), under sum the total. A "
                  "reference-guided mean (detail.reference) pools its calls as ONE answer: "
                  "readouts the likeliest count of their averaged distribution; reasoned calls "
                  "the mean count of the calls on the winning side of pass.min (may be "
                  "fractional)."),
    "censored": AnswerField(
        "boolean", "The count is a lower bound ('9 or more'): the readout's 'C or more' bucket (up_to, "
                   "or the one-digit path's 9), at or above pass.min; under mean / sum, when any "
                   "member's is."),
    "confidence": AnswerField(
        "integer", f"{CONFIDENCE_MIN}-{CONFIDENCE_MAX}. A readout: 100 × the probability on the "
                   "verdict's side (may be under 50); a stated answer: the stated number. At an "
                   "aggregate level: any / worst / all the kept member's own; mean / sum the members' "
                   "lowest (a text hits sum's rule). A reference-guided mean (detail.reference) "
                   "pools its calls as ONE answer: readouts 100 × the averaged distribution's "
                   "probability on the verdict's side; reasoned calls the winning side's support "
                   "(each call's stated confidence counted for its own side of pass.min, averaged "
                   "over the calls)."),
    "source": AnswerField("string", "readout | stated; an aggregate: the members' common source, else "
                                    "mixed."),
    "calibrated": AnswerField(
        "boolean", "fast.calibration.hits was applied (the one-digit path only); under mean / sum: "
                   "every member's was."),
    "coverage": AnswerField(
        "number", "The probability on numbers over every readout read: the first readout's, less what "
                  "its continuations read as no number (the ',' of 1,200) — under fast.min_coverage "
                  "the readout is incomplete; null for a stated answer; under mean / sum the lowest.",
        nullable=True),
    "unseen_bound": AnswerField(
        "number", "What the readout could not place: unresolved branches and counts past its digits, "
                  "unlisted digits, and a one-digit answer's run past its digit; null for a stated "
                  "answer; under mean / sum the highest.", nullable=True),
    "unresolved_mass": AnswerField(
        "number", "The probability left on digit branches no continuation resolved; null for a "
                  "stated answer; under mean / sum the highest.", nullable=True),
    "readout": AnswerField(
        "string", "digit | number — the readout's path; null for a stated answer (or members that "
                  "differ).", nullable=True),
    "calls": AnswerField(
        "integer", "Readouts read: the first + each continuation that answered (a failed one, left "
                   "open, is not counted); null for a stated answer; under mean / sum the members' "
                   "added.", nullable=True),
    "tokens": AnswerField(
        "integer", "The generated positions read over every readout; null for a stated answer and "
                   "under mean / sum.", nullable=True),
    "stated_defaulted": AnswerField(
        "boolean", f"A stated answer's confidence was missing and made up "
                   f"({STATED_CONFIDENCE_DEFAULT}); null for a readout.", nullable=True),
}
# A value answer's detail.answer (rate_written_value, stated_value_detail; an aggregate keeps a
# member's whole — any / worst / all, the only rules a value takes). Its unit (detail.unit) is
# the format, the value and found — no distribution: the readout's own data is `written_tokens`.
VALUE_DETAIL: dict[str, AnswerField] = {
    "type": AnswerField("string", "value."),
    "format": AnswerField("string", "text | number | date — options.answer.format as resolved."),
    "value": AnswerField(
        "string_or_number",
        "The value read: text — the string exactly as the model wrote it, only trimmed at both "
        "ends (symbols, composition and line breaks kept); number — a JSON number in plain "
        "notation, never an exponent (an int when whole, else a decimal equal to what was "
        "written); date — YYYY-MM-DD. Null when it is not on the page. At an aggregate level, "
        "the kept member's.", nullable=True),
    "written": AnswerField(
        "string",
        "The answer exactly as the model wrote it, untrimmed: a readout's whole written text "
        "('' for the empty answer that is not found), a stated answer's `value` (a JSON number "
        "as its plain decimal text). For a number it keeps what the JSON number cannot ('7.60'). "
        "Null when a stated answer wrote null.", nullable=True),
    "found": AnswerField(
        "boolean", f"The value is on the page — the verdict: PASS (score {SCORE_HI}) when found, "
                   f"FAIL (score {SCORE_LO}) when not."),
    "confidence": AnswerField(
        "integer", f"{CONFIDENCE_MIN}-{CONFIDENCE_MAX}. A readout: 100 × the probability of the "
                   "whole written answer — the product of its written tokens' probabilities "
                   "(`written_tokens`; the empty answer's too: its end token's), uncalibrated (no "
                   "fast.calibration.value leaf yet); a stated answer: the stated number. At an "
                   "aggregate level, the kept member's own."),
    "source": AnswerField("string", "readout | stated."),
    "written_tokens": AnswerField(
        "array", "A readout's written tokens in order — [{token, p}], each token's text and "
                 "probability (rounded), the end token included where the server lists it "
                 "(common.logprobs.written_tokens): the data `confidence` is the product of. Null "
                 "for a stated answer.", nullable=True),
    "stated_defaulted": AnswerField(
        "boolean", f"A stated answer's confidence was missing and made up "
                   f"({STATED_CONFIDENCE_DEFAULT}); null for a readout.", nullable=True),
}


def _r(x: float) -> float:
    return round(float(x), DETAIL_FLOAT_DECIMALS)


def _pct(p: float) -> int:
    return max(CONFIDENCE_MIN, min(CONFIDENCE_MAX, int(round(100 * float(p)))))


def _argmax(p: Sequence[float], among: Sequence[int]) -> int:
    """The index of the largest ``p`` among ``among``; the first on a tie."""
    return max(among, key=lambda i: (p[i], -i))


def _judge(p: Sequence[float], labels: Sequence[str], pass_labels: Optional[Sequence[str]]) -> dict:
    """A label answer's judgement over a distribution ``p`` (label order): judged when
    ``pass_labels`` is a non-empty list. P(pass) is ROUNDED FIRST and every
    decision reads the rounded number (what ``pass_probability`` stores)."""
    every = range(len(labels))
    if pass_labels:
        keys = {label_key(x) for x in pass_labels}
        inside = [i for i in every if label_key(labels[i]) in keys]
        p_pass = _r(sum(p[i] for i in inside))
        score, verdict = units.judge_label(p_pass)
        side = inside if score == SCORE_HI else [i for i in every if i not in set(inside)]
        index = _argmax(p, side or list(every))
        confidence = _pct(p_pass if score == SCORE_HI else 1.0 - p_pass)
        return {"index": index, "confidence": confidence, "pass_probability": p_pass,
                "score": score, "verdict": verdict}
    index = _argmax(p, list(every))
    return {"index": index, "confidence": _pct(p[index]), "pass_probability": None,
            "score": None, "verdict": None}


def judge_distribution(p: Sequence[float], answer: Mapping[str, Any], *, judged: bool) -> dict:
    """The judgement :func:`rate_label` reads off a label-order distribution ``p`` of the
    RESOLVED ``answer`` — ``{index, confidence, pass_probability, score, verdict}`` (judged:
    P(pass) rounded first, the label the likeliest on the verdict's side; unjudged: the
    argmax) — for a caller that rates recorded readouts the way production does
    (``bin/confidence_calibration.py --answer``)."""
    labels = [item["label"] for item in labels_of(answer)]
    return _judge(list(p), labels, pass_of(answer) if judged else None)


def _label_unit(p: Sequence[float], index: int, labels: Sequence[str],
                pass_labels: Optional[Sequence[str]], kind: str) -> "units.Unit":
    """A label answer's unit (ZT-603 phase 3b): the picked label's ``index`` (``_judge``'s
    side-argmax judged, the argmax unjudged), the distribution ``p`` over the labels and —
    judged — the point rule's pass indicator and the exact P(pass) (the sum ``_judge``
    rounds)."""
    if not pass_labels:
        return units.label_unit(index, list(p), kind=kind)
    keys = {label_key(x) for x in pass_labels}
    p_pass = sum(p[i] for i in range(len(labels)) if label_key(labels[i]) in keys)
    _, verdict = units.judge_label(p_pass)
    return units.label_unit(index, list(p), kind=kind, passed=verdict == "PASS", p_pass=p_pass)


def _label_detail(kind: str, labels: Sequence[str], judged: dict, **rest: Any) -> dict:
    """A label ``detail.answer`` in ``LABEL_DETAIL``'s key order — every key, a ``when`` key
    (``orders``) only when given."""
    out = {
        "type": "label",
        "kind": kind,
        "label": labels[judged["index"]],
        "index": judged["index"],
        "confidence": judged["confidence"],
        **rest,
    }
    return {key: out[key] for key, f in LABEL_DETAIL.items() if f.when is None or key in out}


def _top(p: Sequence[float], labels: Sequence[str]) -> str:
    order = sorted(range(len(labels)), key=lambda i: (-p[i], i))[:FAST_LABEL_REASON_TOP_N]
    return FAST_LABEL_REASON_SEP.join(
        FAST_LABEL_REASON_LABEL.format(label=labels[i], p=p[i], decimals=DETAIL_FLOAT_DECIMALS)
        for i in order)


def _label_reason(p: Sequence[float], labels: Sequence[str], p_pass: Optional[float]) -> str:
    """A label readout's ``reason`` over a label-order distribution ``p`` — the service's
    sentence (``config.FAST_LABEL_REASON``: the top labels, then P(pass) — rounded — when it is
    judged; ``FAST_LABEL_REASON_UNJUDGED`` without a verdict)."""
    if p_pass is not None:
        return FAST_LABEL_REASON.format(top=_top(p, labels), p=p_pass,
                                        decimals=DETAIL_FLOAT_DECIMALS)
    return FAST_LABEL_REASON_UNJUDGED.format(top=_top(p, labels))


def label_probs(readout: Any, scheme: ReadoutScheme, kind: str, calibration: Any = None, *,
                reverse: bool = False) -> tuple[list[float], bool]:
    """One readout's distribution over a label answer's labels, IN LABEL ORDER, and whether
    ``calibration`` was applied: ``(p, calibrated)``.

    The scheme names its symbols by POSITION (``scheme.symbols[i]`` is the i-th label as the
    prompt listed them), so a ``reverse`` readout — the labels listed last first
    (``build_llm_prompt(reverse=True)``) — reads its position ``i`` as label ``n - 1 - i``.
    ``calibration`` (the entry's ``fast.calibration.label.<kind>``, or None) is applied to the
    readout itself, before anything else reads it — never on number codes (a code's joint
    probability over 2-3 positions is not what a letter calibration was fitted on): ``yesno``
    by Platt on P(yes) (``common.logprobs.platt``; P(no) = 1 - P(yes)), ``choice`` / ``levels``
    by a temperature over the seen symbols (``softmax_temperature``). The given order is
    what :func:`rate_label` has always read, number for number. A debiased answer reads both
    orders with NO calibration (:func:`debiased_distribution`): the leaf was fitted on the
    given order alone, so on a reversed readout it would correct the lean a second time."""
    by_position = [float(readout.probs.get(sym, 0.0)) for sym in scheme.symbols]
    calibrated = False
    if calibration is not None and scheme.kind != "codes":
        t = float(calibration.temperature)
        if kind == "yesno":
            yes_at = len(by_position) - 1 if reverse else 0
            p_yes = platt(by_position[yes_at], t, float(getattr(calibration, "bias", 0.0) or 0.0))
            return [p_yes, 1.0 - p_yes], True
        symbols = set(scheme.symbols)
        seen = {sym: lp for sym, lp in readout.logprobs.items() if sym in symbols}
        scaled = softmax_temperature(seen, t)
        by_position = [float(scaled.get(sym, 0.0)) for sym in scheme.symbols]
        calibrated = True
    return (by_position[::-1] if reverse else by_position), calibrated


def debiased_distribution(given: Sequence[float], reversed_: Sequence[float]) -> list[float]:
    """A debiased answer's distribution (``options.answer.debias``): the MEAN of its two
    readouts' RAW label-order distributions (:func:`label_probs` with no calibration, the
    reversed one mapped back) — a lean toward a list position moves the two the opposite way,
    so it cancels in the mean. Never calibrated, on either readout or on the mean: the kind's
    ``fast.calibration.label`` leaf was fitted on given-order readouts and describes neither
    the reversed readout (it would correct the lean a second time) nor the mean (measured on
    qwen3.8-solo yes / no: calibrating each readout first did worse — API.md § Debias).
    Shared by :func:`rate_label` and ``bin/confidence_calibration.py``'s order stability."""
    if len(given) != len(reversed_):
        raise ValueError(f"the two readouts name {len(given)} and {len(reversed_)} labels")
    return [(a + b) / 2.0 for a, b in zip(given, reversed_)]


def _readout_tokens(readout: Any, scheme: ReadoutScheme) -> int:
    """The generated positions a readout read (a code's own count; else the scheme's)."""
    tokens = getattr(readout, "tokens", None)
    return int(tokens) if tokens is not None else scheme.max_tokens


def _order_entry(order: str, raw: Sequence[float], readout: Any,
                 labels: Sequence[str]) -> dict[str, Any]:
    """One ``detail.answer.orders`` entry: the readout's own data, unchanged — its RAW
    distribution in label order (``label_probs`` with no calibration), its coverage and unseen
    bound. The answer's distribution is the mean of the two (:func:`debiased_distribution`),
    so it is recomputable from these alone."""
    return {
        "order": order,
        "distribution": {label: _r(raw[i]) for i, label in enumerate(labels)},
        "coverage": _r(readout.coverage),
        "unseen_bound": _r(readout.unseen_bound),
    }


def rate_label(readout: Any, scheme: ReadoutScheme, answer: Mapping[str, Any], *, judged: bool,
               calibration: Any = None, reversed_readout: Any = None) -> dict[str, Any]:
    """A label answer from a believed readout (``llm.client.call_readout``'s
    ``OptionReadout`` for letters / digits, ``CodeReadout`` for codes).

    ``answer`` is the RESOLVED answer; ``calibration`` the entry's
    ``fast.calibration.label.<kind>`` or None — applied by :func:`label_probs` to the one
    readout of an undebiased answer (yesno by Platt, choice / levels by temperature over the
    seen symbols; never on codes). ``judged`` is whether the answer has a verdict
    (``units.has_verdict`` — a choice / levels without ``pass.labels`` has none), never the
    criterion's ``score``.

    ``reversed_readout`` — a DEBIASED answer (``options.answer.debias``): the same prompt with
    the labels listed in reverse (the same ``scheme``: its symbols name positions). Each
    readout is mapped back to the labels RAW, and the answer's distribution is their MEAN
    (:func:`debiased_distribution`) — what everything below reads (the judgement, the reason,
    the unit, the adaptive signal). No calibration is applied to a debiased answer, so
    ``calibration`` is not read and ``detail.answer.calibrated`` is false: the leaf was fitted
    on given-order readouts and describes neither the reversed readout nor the mean.
    ``detail.answer`` keeps each readout's own data in ``orders`` (its raw distribution,
    coverage and unseen bound), ``coverage`` the lower of the two, ``unseen_bound`` the higher,
    ``tokens`` both added.

    Returns ``{score, verdict, confidence, reason, label, index, signal,
    detail, unit}`` — ``signal`` (the adaptive threshold's input) is
    ``confidence``; ``detail`` is ``detail.answer``; ``unit`` the label unit (its distribution
    and P(pass) are ``detail.unit``'s). Unjudged: score and verdict None.
    """
    kind = kind_of(answer)
    labels = [item["label"] for item in labels_of(answer)]
    if len(scheme.symbols) != len(labels):
        raise ValueError(f"the scheme names {len(scheme.symbols)} symbols for {len(labels)} labels")
    coverage, unseen_bound = readout.coverage, readout.unseen_bound
    tokens = _readout_tokens(readout, scheme)
    extra: dict[str, Any] = {}
    if reversed_readout is None:
        p, calibrated = label_probs(readout, scheme, kind, calibration)
    else:
        # Debiased: both readouts RAW (`orders`), the answer their mean — never calibrated.
        given_order, reversed_order = DEBIAS_ORDERS
        raw_given, _ = label_probs(readout, scheme, kind)
        raw_reversed, _ = label_probs(reversed_readout, scheme, kind, reverse=True)
        extra["orders"] = [
            _order_entry(given_order, raw_given, readout, labels),
            _order_entry(reversed_order, raw_reversed, reversed_readout, labels),
        ]
        p, calibrated = debiased_distribution(raw_given, raw_reversed), False
        coverage = min(readout.coverage, reversed_readout.coverage)
        unseen_bound = max(readout.unseen_bound, reversed_readout.unseen_bound)
        tokens += _readout_tokens(reversed_readout, scheme)
    pass_labels = pass_of(answer) if judged else None
    judgement = _judge(p, labels, pass_labels)
    reason = _label_reason(p, labels, judgement["pass_probability"])
    detail = _label_detail(
        kind, labels, judgement,
        source="readout",
        calibrated=calibrated,
        coverage=_r(coverage),
        unseen_bound=_r(unseen_bound),
        readout=scheme.kind,
        tokens=tokens,
        stated_defaulted=None,
        **extra,
    )
    return {
        "score": judgement["score"],
        "verdict": judgement["verdict"],
        "confidence": judgement["confidence"],
        "reason": reason,
        "label": labels[judgement["index"]],
        "index": judgement["index"],
        "signal": judgement["confidence"],
        "detail": detail,
        "unit": _label_unit(p, judgement["index"], labels, pass_labels, kind),
    }


def match_label(text: Any, answer: Mapping[str, Any]) -> int:
    """The index of the label ``text`` names (by :func:`label_key`
    equality — no fuzzy matching).

    Raises:
        ValueError: No label matches (a reasoned call's retry).
    """
    key = label_key(text)
    labels = labels_of(answer)
    for i, item in enumerate(labels):
        if label_key(item["label"]) == key:
            return i
    shown = ", ".join(repr(item["label"]) for item in labels[:5])
    more = f" (and {len(labels) - 5} more)" if len(labels) > 5 else ""
    raise ValueError(f"answer {str(text)[:60]!r} is not one of the labels: {shown}{more}")


def spelled_as(label: str, answer: Mapping[str, Any]) -> str:
    """``label`` in the RESOLVED ``answer``'s own spelling: the entry of its labels whose
    :func:`label_key` equals ``label``'s — so a reference example's label is captioned as the
    REQUEST criterion spells it (an example fits only a criterion with the same label set) —,
    else ``label`` as given."""
    key = label_key(label)
    return next((item["label"] for item in labels_of(answer) if label_key(item["label"]) == key),
                label)


def stated_label_detail(parsed: Mapping[str, Any], answer: Mapping[str, Any], judged: bool) -> dict:
    """``detail.answer`` for a STATED label answer (a reasoned call, or an adaptive
    escalation): ``parsed`` is ``llm.validate.label_validator``'s ``{score, verdict, confidence,
    reason, stated_defaulted, label, index}``; no coverage, bound, readout or tokens (its
    one-hot distribution is ``detail.unit``'s)."""
    labels = [item["label"] for item in labels_of(answer)]
    judged_ = {"index": int(parsed["index"]), "confidence": int(parsed["confidence"])}
    return _label_detail(
        kind_of(answer), labels, judged_,
        source="stated", calibrated=False, coverage=None, unseen_bound=None,
        readout=None, tokens=None, stated_defaulted=bool(parsed.get("stated_defaulted", False)),
    )


def stated_label_unit(parsed: Mapping[str, Any], answer: Mapping[str, Any], judged: bool) -> "units.Unit":
    """A STATED label answer's unit: one-hot on the label it named; judged, P(pass) 1 / 0."""
    labels = [item["label"] for item in labels_of(answer)]
    index = int(parsed["index"])
    p = [1.0 if i == index else 0.0 for i in range(len(labels))]
    return _label_unit(p, index, labels, pass_of(answer) if judged else None, kind_of(answer))


def wants_boxes(detail: Any) -> bool:
    """An answer's box gate: a label yesno answered yes — judged or not, whatever
    ``pass`` says — or a value that was found (choice / levels and hits never locate)."""
    if not isinstance(detail, Mapping):
        return False
    if detail.get("type") == "value":
        return detail.get("found") is True
    return (detail.get("type") == "label" and detail.get("kind") == "yesno"
            and detail.get("label") == YESNO_LABELS[0])


# ── hits ──────────────────────────────────────────────────────────────────────────────────────


def _hits_detail(**values: Any) -> dict:
    """A hits ``detail.answer`` in ``HITS_DETAIL``'s key order."""
    out = {"type": "hits", **values}
    return {key: out[key] for key in HITS_DETAIL}


def _bucket_text(lo: Fraction, hi: Optional[Fraction]) -> tuple[str, str]:
    """A count bucket as the reason prints it: ``(count, mark)`` — "9", "" / "9", "+"."""
    return units.count_text(lo), ("" if hi == lo else HITS_CENSORED_MARK)


def _hits_reason(dist: "units.Dist", block: Mapping[str, Any], bands: Mapping[str, float]) -> str:
    """A hits readout's ``reason`` over a count distribution — the service's sentence
    (``config.FAST_HITS_REASON``: the likeliest buckets, then P(count >= pass.min) — ``bands``,
    ``units.bands`` of that distribution)."""
    top = sorted(dist, key=lambda b: (-b.p, b.lo))[:FAST_LABEL_REASON_TOP_N]
    shown = FAST_LABEL_REASON_SEP.join(
        FAST_HITS_REASON_ITEM.format(count=_bucket_text(b.lo, b.hi)[0], mark=_bucket_text(b.lo, b.hi)[1],
                                     p=b.p, decimals=DETAIL_FLOAT_DECIMALS)
        for b in top)
    return FAST_HITS_REASON.format(top=shown, min=block["min"], p=bands["PASS"],
                                   decimals=DETAIL_FLOAT_DECIMALS)


def rate_hits(readout: Any, scheme: HitsScheme, resolved: Mapping[str, Any], *,
              calibration: Any = None) -> dict[str, Any]:
    """A hits answer from a believed readout (``common.logprobs.NumberReadout``, every stream
    read — ``llm.client.call_hits_readout``).

      1. The distribution: ``readout.buckets()`` (values as points, the "C or more" bucket and
         every unresolved branch as an open bucket — exact containment), after the entry's
         ``fast.calibration.hits`` temperature on the one-digit path only (over its ten digits).
      2. The point: the likeliest VALUE or "C or more" bucket — never an unresolved branch,
         whose ``lo`` would read "4 or more" for a branch that may be 4 or 40-something (its
         mass is under the cap) — ``units.readout_count``, the rule a guided mean's pool of
         readouts reads too. ``censored`` iff the point is the "C or more" bucket.
      3. The verdict (a hits answer always has one): ``units.judge_hits_llm`` against
         ``pass.min``; ``confidence`` = 100 × the certain mass on the verdict's side of the unit's
         own distribution (``units.bands`` — P(count >= pass.min), possibly under 50).
      4. The reason: ``config.FAST_HITS_REASON`` (the top buckets, then P(count >= min)).

    Returns ``{score, verdict, confidence, reason, count, signal, unit, detail}`` (``signal`` =
    ``confidence``; ``detail`` = ``detail.answer``).

    Raises:
        ValueError: The readout holds no mass (a believed readout always does).
    """
    rows = [(lo, hi, p) for lo, hi, p in readout.buckets() if p > 0.0]
    if not rows:
        raise ValueError("a hits readout with no mass")
    calibrated = False
    if calibration is not None and scheme.kind == "digit":
        logs = {str(lo): math.log(p) for lo, hi, p in rows}
        scaled = softmax_temperature(logs, float(calibration.temperature))
        rows = [(int(d), int(d) if int(d) < scheme.cap else None, float(p)) for d, p in scaled.items()
                if p > 0.0]
        calibrated = True
    dist = units.from_buckets(rows)
    # One readout's point rule, in units (a guided mean's pool of readouts reads it too).
    best = units.readout_count(dist, scheme.cap)
    point = best.lo
    censored = best.hi is None
    unit = units.hits_unit(point, dist, censored=censored)
    block = units.pass_block("llm", {"answer": resolved})
    score, verdict = units.judge_hits_llm(point, block)
    bands = units.bands(unit, block)
    confidence = _pct(bands[verdict])
    reason = _hits_reason(dist, block, bands)
    count = units.as_number(point)
    detail = _hits_detail(
        count=count, censored=censored, confidence=confidence, source="readout",
        calibrated=calibrated, coverage=_r(readout.coverage), unseen_bound=_r(readout.unseen_bound),
        unresolved_mass=_r(readout.unresolved_mass), readout=scheme.kind, calls=int(readout.steps),
        tokens=int(readout.tokens), stated_defaulted=None,
    )
    return {"score": score, "verdict": verdict, "confidence": confidence, "reason": reason,
            "count": count, "signal": confidence, "unit": unit, "detail": detail}


def stated_hits_detail(parsed: Mapping[str, Any]) -> dict:
    """``detail.answer`` for a STATED hits answer (a reasoned call, or an adaptive escalation):
    ``parsed`` is ``llm.validate.hits_validator``'s ``{score, verdict, confidence, reason,
    stated_defaulted, count}`` — exact (a stated count is never censored); no coverage, bound,
    readout, calls or tokens."""
    return _hits_detail(
        count=int(parsed["count"]), censored=False, confidence=int(parsed["confidence"]),
        source="stated", calibrated=False, coverage=None, unseen_bound=None, unresolved_mass=None,
        readout=None, calls=None, tokens=None,
        stated_defaulted=bool(parsed.get("stated_defaulted", False)),
    )


def stated_hits_unit(parsed: Mapping[str, Any]) -> "units.Unit":
    """A STATED hits answer's unit: the count, a point (exact; no cap)."""
    return units.hits_unit(int(parsed["count"]))


# ── value ─────────────────────────────────────────────────────────────────────────────────────


_NUMBER = re.compile(VALUE_NUMBER_PATTERN)
_DATE = re.compile(VALUE_DATE_PATTERN)


class ValueUnparsed(ValueError):
    """A value does not parse as its format. ``reason`` is a ``config.VALUE_UNPARSED`` key, its
    sentence the message — a ``ValueError``, so a reasoned call retries it (``call_model``)."""

    def __init__(self, reason: str) -> None:
        if reason not in VALUE_UNPARSED:
            raise ValueError(f"unknown value refusal {reason!r}")
        self.reason = reason
        super().__init__(VALUE_UNPARSED[reason])


class ValueUnreadable(Exception):
    """A fast value answer that cannot be read (:func:`read_written_value`) — NOT a ``ValueError``:
    a written readout is posted once and never retried. ``summary`` is its sentence
    (``config.VALUE_READOUT_*``); ``analysis.llm_eval`` raises it as the readout's refusal
    (``llm.client.ReadoutIncomplete``: fast fails the unit, adaptive escalates)."""

    def __init__(self, summary: str) -> None:
        self.summary = summary
        super().__init__(summary)


def _json_number(d: Decimal) -> Any:
    """A number's JSON value: an int when whole, else the float whose shortest form (its JSON
    text) has no exponent and equals ``d`` exactly.

    Raises:
        ValueUnparsed: ``number_plain`` — no such float (a decimal under 0.0001, or more digits
            than a double keeps).
    """
    if d == d.to_integral_value():
        return int(d)
    f = float(d)
    text = repr(f)
    if "e" in text or "E" in text or not math.isfinite(f) or Decimal(text) != d:
        raise ValueUnparsed("number_plain")
    return f


def _number_text(value: Any) -> str:
    """A JSON number (the model wrote one) as plain decimal text: an int's digits, a float's
    shortest form without an exponent (``units.value_text``)."""
    return units.value_text(value)


def label_set(resolved: Mapping[str, Any]) -> frozenset[str]:
    """A resolved label answer's labels as a set of :func:`label_key` keys — what a reference
    example's fit compares (``api.criterion_options.answer_unfit``: a choice / levels fits a
    criterion with the same label SET; order, meanings and ``pass.labels`` may differ)."""
    return frozenset(label_key(item["label"]) for item in labels_of(resolved))


def parse_value(text: str, format: str) -> Any:
    """The ONE normalisation of a value: ``text`` (trimmed, non-empty) as ``format`` stores it —

      * text: ``text`` itself (the service never rewrites it);
      * number: ``config.VALUE_NUMBER_PATTERN`` (an optional sign, digits with well-formed
        thousands separators, a decimal point — no unit, currency sign, credit marker or range),
        the separators dropped, then its JSON number (:func:`_json_number`: an int when whole,
        else a plain-notation float equal to what was written);
      * date: ``config.VALUE_DATE_PATTERN`` and a valid calendar date — the ISO string.

    Raises:
        ValueUnparsed: It does not parse (``number`` / ``number_plain`` / ``date``).
    """
    if format == "text":
        return text
    if format == "number":
        if not _NUMBER.fullmatch(text):
            raise ValueUnparsed("number")
        try:
            d = Decimal(text.replace(VALUE_THOUSANDS_SEPARATOR, ""))
        except InvalidOperation:
            raise ValueUnparsed("number") from None
        return _json_number(d)
    if format == "date":
        if not _DATE.fullmatch(text):
            raise ValueUnparsed("date")
        try:
            return datetime.date.fromisoformat(text).isoformat()
        except ValueError:
            raise ValueUnparsed("date") from None
    raise ValueError(f"unknown value format {format!r}")


def read_stated_value(raw: Any, format: str) -> tuple[Optional[str], Any, bool]:
    """A reasoned value answer's ``value`` (``llm.validate.value_validator``) →
    ``(written, value, found)``: null → not found (``written`` null); a string → as written,
    its trimmed text parsed (:func:`parse_value`; blank = not found); a JSON number (not a bool)
    → its plain decimal text, parsed the same way (a number may come as one).

    Raises:
        ValueUnparsed: Anything else (``type``), or a value that does not parse as ``format``
            — the call's retry; a value is never stored as text in its place.
    """
    if raw is None:
        return None, None, False
    if isinstance(raw, bool):
        raise ValueUnparsed("type")
    if isinstance(raw, str):
        written = raw
    elif isinstance(raw, int) or (isinstance(raw, float) and math.isfinite(raw)):
        written = _number_text(raw)
    else:
        raise ValueUnparsed("type")
    text = written.strip()
    if not text:
        return written, None, False
    return written, parse_value(text, format), True


def _value_detail(**values: Any) -> dict:
    """A value ``detail.answer`` in ``VALUE_DETAIL``'s key order."""
    out = {"type": "value", **values}
    return {key: out[key] for key in VALUE_DETAIL}


def read_written_value(written: Any, resolved: Mapping[str, Any]) -> dict[str, Any]:
    """A fast value answer as the model WROTE it (``llm.client.call_written``'s ``Written``: the
    text, the finish reason and each token's probability) → ``{written, text, value, found, p,
    tokens}``: ``text`` trimmed, ``p`` the probability of the whole written answer (the product
    of its listed tokens', the end token included where listed). The first rule that applies
    wins:

      1. ``finish_reason`` ``length`` — the answer reached ``VALUE_FAST_MAX_TOKENS``: never read;
      2. an EMPTY answer (no text, or whitespace only — the model ended its answer at once):
         not found when the server lists its token probabilities (the end token's, and any
         whitespace's before it) — ``written`` the empty answer as written (``""``; a server's
         null content reads as ``""``), ``p`` the listed tokens' product; with none listed its
         probability cannot be read; a listed token BEFORE the last (the end token) that writes
         text means the answer was filed outside the content — never read as not found;
      3. no token probabilities (``tokens`` None or empty): its probability cannot be read;
      4. else the trimmed text parsed as the answer's format (:func:`parse_value`) — whatever
         it says ("not found" written out is text, read as the value).

    Raises:
        ValueUnreadable: 1, 2 or 3 unread, or 4 that does not parse (``config.VALUE_READOUT_*``;
            its shape only — never its text).
    """
    fmt = resolved.get("format") or VALUE_DEFAULT_FORMAT
    if written.finish_reason == "length":
        raise ValueUnreadable(VALUE_READOUT_CEILING.format(n=VALUE_FAST_MAX_TOKENS))
    raw = written.text
    tokens = [(str(token), float(p)) for token, p in (written.tokens or ())]
    if raw is None or not raw.strip():
        if not tokens:
            raise ValueUnreadable(VALUE_READOUT_NO_PROBABILITIES)
        if any(token.strip() for token, _ in tokens[:-1]):
            raise ValueUnreadable(VALUE_READOUT_HIDDEN)
        p = math.prod(q for _, q in tokens)
        return {"written": raw or "", "text": "", "value": None, "found": False, "p": p,
                "tokens": tokens}
    if not tokens:
        raise ValueUnreadable(VALUE_READOUT_NO_PROBABILITIES)
    p = math.prod(q for _, q in tokens)
    text = raw.strip()
    try:
        value = parse_value(text, fmt)
    except ValueUnparsed as exc:
        raise ValueUnreadable(VALUE_READOUT_UNPARSED.format(chars=len(text), format=fmt, why=exc)) from exc
    return {"written": raw, "text": text, "value": value, "found": True, "p": p, "tokens": tokens}


def rate_written_value(read: Mapping[str, Any], resolved: Mapping[str, Any]) -> dict[str, Any]:
    """A fast value answer from :func:`read_written_value`'s reading: the verdict
    (``units.judge_value``: PASS when found), ``confidence`` 100 × the probability of the whole
    written answer — raw, no calibration (``fast.calibration`` has no value leaf yet) — the
    service's reason (``config.FAST_VALUE_REASON``: what was written, as a JSON string, and its
    probability; ``_NONE``: not on the page — the empty answer — and its probability),
    ``detail.answer`` (its written tokens kept) and the unit.

    Returns ``{score, verdict, confidence, reason, value, found, signal, detail, unit}``
    (``signal`` = ``confidence``, the adaptive threshold's input)."""
    fmt = resolved.get("format") or VALUE_DEFAULT_FORMAT
    found = bool(read["found"])
    score, verdict = units.judge_value(found)
    confidence = _pct(read["p"])
    if found:
        reason = FAST_VALUE_REASON.format(written=json.dumps(read["text"], ensure_ascii=False),
                                          p=read["p"], decimals=DETAIL_FLOAT_DECIMALS)
    else:
        reason = FAST_VALUE_REASON_NONE.format(p=read["p"], decimals=DETAIL_FLOAT_DECIMALS)
    detail = _value_detail(
        format=fmt, value=read["value"], written=read["written"], found=found,
        confidence=confidence, source="readout",
        written_tokens=[{"token": t, "p": _r(q)} for t, q in read["tokens"]],
        stated_defaulted=None,
    )
    return {"score": score, "verdict": verdict, "confidence": confidence, "reason": reason,
            "value": read["value"], "found": found, "signal": confidence, "detail": detail,
            "unit": units.value_unit(read["value"], found=found, format=fmt)}


def stated_value_detail(parsed: Mapping[str, Any], resolved: Mapping[str, Any]) -> dict:
    """``detail.answer`` for a STATED value answer (a reasoned call, or an adaptive escalation):
    ``parsed`` is ``llm.validate.value_validator``'s ``{score, verdict, confidence, reason,
    stated_defaulted, value, found, written}``; no written tokens."""
    return _value_detail(
        format=resolved.get("format") or VALUE_DEFAULT_FORMAT, value=parsed["value"],
        written=parsed["written"], found=bool(parsed["found"]), confidence=int(parsed["confidence"]),
        source="stated", written_tokens=None,
        stated_defaulted=bool(parsed.get("stated_defaulted", False)),
    )


def stated_value_unit(parsed: Mapping[str, Any], resolved: Mapping[str, Any]) -> "units.Unit":
    """A STATED value answer's unit: the value and whether it was found."""
    return units.value_unit(parsed["value"], found=bool(parsed["found"]),
                            format=resolved.get("format") or VALUE_DEFAULT_FORMAT)


# ---------------------------------------------------------------------------------------------
# Aggregation (analysis/aggregate.py _answer_level; the `answer` rebuild)
# ---------------------------------------------------------------------------------------------


def _rule(rule: str) -> str:
    return "worst" if rule == "all" else rule


def _common(values: Sequence[Any]) -> Any:
    first = values[0]
    return first if all(v == first for v in values) else None


def _combine_hits(details: Sequence[Mapping[str, Any]], *, rule: str, answer: Mapping[str, Any],
                  unit: Any, chosen: Optional[int]) -> dict:
    """A hits aggregate's ``detail.answer`` — text hits' formulas: any / worst the kept
    member's (``chosen``, ``units.pick``), whole; mean / sum ``count`` the level's point (stored
    on its side of ``pass.min``), ``censored`` when any member's is, ``confidence`` the members'
    lowest (a text hits sum's rule), ``source`` common else mixed, ``calibrated`` all,
    ``coverage`` the min, ``unseen_bound`` / ``unresolved_mass`` the max, ``readout`` common
    else null, ``calls`` the sum, ``tokens`` null, ``stated_defaulted`` any."""
    if rule in ("any", "worst"):
        if chosen is None:
            raise ValueError("a hits any / worst aggregate keeps the member its rule chose")
        return dict(details[chosen])
    block = units.pass_block("llm", {"answer": answer})
    point = units.as_number(unit.point, [block["min"]])
    confidences = [d.get("confidence") for d in details if d.get("confidence") is not None]
    coverage = [d.get("coverage") for d in details if d.get("coverage") is not None]
    bounds = [d.get("unseen_bound") for d in details if d.get("unseen_bound") is not None]
    unresolved = [d.get("unresolved_mass") for d in details if d.get("unresolved_mass") is not None]
    calls = [d.get("calls") for d in details if d.get("calls") is not None]
    defaulted = [d.get("stated_defaulted") for d in details if d.get("stated_defaulted") is not None]
    return _hits_detail(
        count=point, censored=bool(unit.censored),
        confidence=min(confidences) if confidences else None,
        source=_common([d.get("source") for d in details]) or "mixed",
        calibrated=all(bool(d.get("calibrated")) for d in details),
        coverage=min(coverage) if coverage else None,
        unseen_bound=max(bounds) if bounds else None,
        unresolved_mass=max(unresolved) if unresolved else None,
        readout=_common([d.get("readout") for d in details]),
        calls=sum(calls) if calls else None,
        tokens=None,
        stated_defaulted=any(defaulted) if defaulted else None,
    )


def guided_mean(members: Sequence[Mapping[str, Any]], answer: Mapping[str, Any], *,
                judged: bool, readouts: bool, cap: Optional[int] = None) -> dict[str, Any]:
    """A hits or label answer's reference-guided calls under ``combine: mean``, POOLED and
    judged as ONE answer of the type (ZT-603 phase 7b, the user's rule C — ``units.pool_readouts``
    / ``units.pool_stated``; a value takes no mean). ``members`` are the calls' rated answers
    (``{score, verdict, confidence, reason, detail, unit}``), ``answer`` the RESOLVED answer,
    ``judged`` whether it has a verdict, ``readouts`` whether the calls are readouts (fast /
    adaptive — each calibrated as an unguided readout first) or reasoned (stated), ``cap`` a
    hits readout scheme's "C or more" count.

      * readouts: their distributions averaged, then the type's own single-readout rule on it
        (:func:`rate_hits`' point and verdict — the likeliest count, against ``pass.min``, its
        confidence 100 × the averaged mass on that side; :func:`rate_label`'s judgement —
        P(pass) rounded first, the likeliest label on the verdict's side); the reason the
        readout sentence over the pool (``config.FAST_HITS_REASON`` /
        ``FAST_LABEL_REASON`` / ``FAST_LABEL_REASON_UNJUDGED``), never one readout's;
      * reasoned calls: each call's stated confidence is support for its own side (a count:
        its side of ``pass.min``; a label: its label) — the most supported side wins (a tie to
        FAIL), a count the mean of that side's calls' counts, a label the side's most supported
        label (the first listed on a tie; without a verdict the most supported label), the
        confidence the winning side's (label's) support, the reason the model's own from the
        side's call nearest that count (a label: the first that stated it).

    ``detail.answer`` is :func:`combine`'s ``mean`` over the calls' (coverage the lowest,
    unseen bound the highest, ``calls`` added, ``tokens`` null, ``calibrated`` all) at the
    pool's count / label, with the pool's confidence. Returns ``{score, verdict, confidence,
    reason, detail, unit}`` — the unit the pool's (no rule: one answer's unit), score 10 / 1
    (None without a verdict)."""
    unit_list = [m["unit"] for m in members]
    block = units.pass_block("llm", {"answer": answer})
    indexes = units.pass_indexes(answer, block)
    if readouts:
        pool = units.pool_readouts(unit_list, block, judged=judged, pass_indexes=indexes, cap=cap)
        if is_hits(answer):
            reason = _hits_reason(pool.unit.dist, block, units.bands(pool.unit, block))
        else:
            labels = [item["label"] for item in labels_of(answer)]
            p = [0.0] * len(labels)
            for b in pool.unit.dist:
                p[int(b.lo)] += b.p
            reason = _label_reason(p, labels, _r(pool.unit.p_pass) if judged else None)
    else:
        pool = units.pool_stated(unit_list, [m["confidence"] for m in members], block,
                                 judged=judged, pass_indexes=indexes)
        reason = members[pool.reason_call]["reason"]
    detail = combine([m["detail"] for m in members], rule="mean", answer=answer, judged=judged,
                     unit=pool.unit)
    return {
        "score": None if pool.verdict is None else (SCORE_HI if pool.verdict == "PASS" else SCORE_LO),
        "verdict": pool.verdict,
        "confidence": pool.confidence,
        "reason": reason,
        "detail": {**detail, "confidence": pool.confidence},
        "unit": pool.unit,
    }


def combine(details: Sequence[Mapping[str, Any]], *, rule: str, answer: Mapping[str, Any],
            judged: bool, unit: Any = None, chosen: Optional[int] = None) -> dict:
    """The aggregate's ``detail.answer`` from its members' and the level's result ``unit``
    (``units.combine``, the context ``analysis.aggregate`` passes; ``chosen`` the member any /
    worst kept, ``units.pick``; ``judged`` whether the answer has a verdict — a label's; a hits
    count always has one) — each type's formula, nothing new:

      * a hits answer: :func:`_combine_hits`;
      * a value answer (any / worst / all, its only rules): the chosen member's, whole — the
        first that found it (any) / that did not (worst), ``units.pick``;
      * a label answer, any / worst / all: the chosen member's, whole — its own confidence
        (phase 3);
      * a label answer, mean: ``label`` / ``index`` the mixture's (judged, the most probable on
        the verdict's side), ``confidence`` the mixture's (``units.label_confidence`` — phase
        3's rule); ``source`` the common one else ``mixed``; ``calibrated`` only if every
        member's was; ``coverage`` the lowest, ``unseen_bound`` the highest (non-null);
        ``readout`` the common one; ``tokens`` null; ``stated_defaulted`` any true. Its own
        output goes back in, so the levels nest.

    Raises:
        ValueError: No members, a rule the answer type does not take, no level ``unit``, or an
            any / worst level without the member it kept.
    """
    if not details:
        raise ValueError("an aggregate needs at least one member")
    rule = _rule(rule)
    if unit is None:
        raise ValueError(f"an answer aggregates with its level's result unit, not {unit!r}")
    if is_hits(answer):
        if rule not in ANSWER_RULES["hits"]:
            raise ValueError(f"a hits answer aggregates by {ANSWER_RULES['hits']}, not {rule!r}")
        return _combine_hits(details, rule=rule, answer=answer, unit=unit, chosen=chosen)
    if is_value(answer) and rule not in ("any", "worst"):
        raise ValueError(f"a value answer aggregates by {ANSWER_RULES['value']}, not {rule!r}")
    if rule in ("any", "worst"):
        if chosen is None:
            raise ValueError("a label or value any / worst aggregate keeps the member its rule chose")
        return dict(details[chosen])
    if rule != "mean":
        raise ValueError(f"a label answer aggregates by any, worst / all or mean, not {rule!r}")
    labels = [item["label"] for item in labels_of(answer)]
    judgement = {"index": int(unit.point), "confidence": units.label_confidence(unit)}
    coverage = [d.get("coverage") for d in details if d.get("coverage") is not None]
    bounds = [d.get("unseen_bound") for d in details if d.get("unseen_bound") is not None]
    defaulted = [d.get("stated_defaulted") for d in details if d.get("stated_defaulted") is not None]
    sources = [d.get("source") for d in details]
    return _label_detail(
        kind_of(answer), labels, judgement,
        source=_common(sources) or "mixed",
        calibrated=all(bool(d.get("calibrated")) for d in details),
        coverage=min(coverage) if coverage else None,
        unseen_bound=max(bounds) if bounds else None,
        readout=_common([d.get("readout") for d in details]),
        tokens=None,
        stated_defaulted=any(defaulted) if defaulted else None,
    )
