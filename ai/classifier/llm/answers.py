"""Typed answers — an ``llm`` criterion's ``options.answer`` (ZT-603 phase 3).

``options.answer`` is a discriminated union on ``type``; null is
``{"type": "rating"}``, the 1-10 rating every criterion always answered:

    rating  the 1-10 rating (``options.hint`` picks the rubric).
    yesno   yes or no; ``yes_means`` / ``no_means`` say what each means;
            ``pass`` ``["yes"]`` (the default when judged) or ``["no"]``.
    choice  one of ``labels`` (each a string or ``{label, means}``); ``pass``
            the labels that PASS.
    levels  one of ``levels``, LOWEST FIRST; ``pass`` any subset (a middle
            band works).

A typed answer is JUDGED by its ``pass`` list — PASS iff the probability on
the pass labels, rounded, is over 0.5; score 10 / 1, never MARGINAL — or
reported UNJUDGED under ``score: false`` (the label, no verdict).

Everything here is pure (no I/O, no model call) and imports only ``config``,
pydantic, ``common.logprobs`` and ``utils`` — never ``llm.client`` /
``llm.validate`` and never ``api`` / ``analysis`` (they import this):

    The models        ``RatingAnswer`` / ``YesNoAnswer`` / ``ChoiceAnswer`` /
                      ``LevelsAnswer`` (``AnswerOptions``, the union; the
                      ``pass`` field is ``pass_`` aliased and dumped as
                      ``"pass"`` — ``serialize_by_alias``, pydantic >= 2.11).
    check_shape()     ``LLMOptions``' ``answer`` before-validator: one
                      readable 400 per problem instead of pydantic's
                      union-branch errors (shape, type, keys, label items,
                      control characters, lengths, counts).
    check_answer()    the after-validator: unique labels, ``pass`` against
                      them (all by ``label_key``).
    label_key()       THE one normalisation: label uniqueness, ``pass``
                      matching, the blank check, the readout collisions and
                      the typed validator all compare these.
    resolve()         the canonical, VALID-INPUT form ``options_used``
                      carries (labels cleaned, ``pass`` in label order,
                      yesno's default ``pass`` filled in when judged) — the
                      fill-ins happen here, never in the model.
    readout_scheme()  how a fast readout names the labels on a model —
                      letters, digits (a label IS a letter) or number codes
                      (above the model's label_cap) — shared by the submit
                      check and the run (``AnswerSchemeError``).
    rate_typed()      a readout's answer, judged or not (``detail.answer``).
    stated_detail()   a reasoned (stated) answer's ``detail.answer``.
    match_label()     a written answer's label (the reasoned validator).
    pick() / combine() a typed aggregate: any / worst pick a member, mean
                      mixes the members' distributions.
    judgement_of()    the score / verdict a stored ``detail.answer`` reads
                      as (its rounded ``pass_probability``).
    wants_boxes()     the box gate of a typed answer (yesno answered yes).
    ANSWER_DETAIL     ``detail.answer``'s declared keys.
    @answer_spec      each type's declaration (``AnswerSpec``), served by
                      ``GET /answer-types`` (``answer_types_payload``).

The wording (every 400, the readout's reason, the payload's judging /
readout text) is ``config.py`` § Fast mode "Typed answers"; the caps are
§ Criterion input caps; the spec prose stays in each declaration (the
result-shape exception of ``ai/classifier/CLAUDE.md`` rule 9), every number
in it read from ``config``.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Annotated, Any, Callable, Literal, Mapping, Optional, Sequence, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

import config
from common.logprobs import TRIM_CHARS, platt, softmax_temperature
from config import (
    ANSWER_CODE_TIERS,
    ANSWER_CODES_MAX_LABELS,
    ANSWER_FIELD_EXPECTED,
    ANSWER_FIELD_TYPE,
    ANSWER_GOT,
    ANSWER_GOT_MAX_CHARS,
    ANSWER_JUDGING,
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
    ANSWER_PASS_ALL,
    ANSWER_PASS_DUPLICATE,
    ANSWER_PASS_UNKNOWN,
    ANSWER_READOUT_CODE_COLLIDES,
    ANSWER_READOUT_DIGIT_COLLIDES,
    ANSWER_READOUT_LETTER_COLLIDES,
    ANSWER_READOUT_MARKER_BLANK,
    ANSWER_READOUT_MARKER_SAME,
    ANSWER_READOUT_SUMMARY,
    ANSWER_READOUT_TOO_MANY,
    ANSWER_APPLIES_TO,
    ANSWER_SHAPE,
    ANSWER_SIGNAL_FLOOR_TYPED,
    ANSWER_SIGNAL_FLOORS,
    ANSWER_TEXT_CONTROL,
    ANSWER_TOO_FEW_LABELS,
    ANSWER_TYPE_UNKNOWN,
    ANSWER_UNKNOWN_KEY,
    CONFIDENCE_MAX,
    CONFIDENCE_MIN,
    DEFAULT_ANSWER_TYPE,
    DETAIL_FLOAT_DECIMALS,
    FAST_CODES_EXTRA_TOKENS,
    FAST_DIGITS,
    FAST_SCORE_OFFSET,
    FAST_TYPED_REASON,
    FAST_TYPED_REASON_LABEL,
    FAST_TYPED_REASON_SEP,
    FAST_TYPED_REASON_TOP_N,
    FAST_TYPED_REASON_UNJUDGED,
    RATING_AGGREGATE_POINTER,
    SCORE_HI,
    SCORE_LO,
    SCORE_MARGINAL_MIN,
    SCORE_PASS_MIN,
    STATED_CONFIDENCE_DEFAULT,
    TYPED_ANSWER_AGGREGATE,
    TYPED_ANSWER_TYPES,
    TYPED_PASS_ABOVE,
    YESNO_DEFAULT_PASS,
    YESNO_LABELS,
)
from utils import strip_markers, verdict_from_score

# ---------------------------------------------------------------------------
# The request models
# ---------------------------------------------------------------------------


class _Answer(BaseModel):
    # serialize_by_alias: model_dump() writes "pass", not "pass_" (pydantic >=
    # 2.11, the floor in ai/classifier/pyproject.toml). validate_by_name stays
    # off, so a caller's "pass_" is an unknown key.
    model_config = ConfigDict(extra="forbid", strict=True, serialize_by_alias=True)


class AnswerLabel(BaseModel):
    """One label of a choice / levels answer, with what it means."""

    model_config = ConfigDict(extra="forbid", strict=True)

    label: str = Field(description="The label — one line, shown to the model as written.")
    means: Optional[str] = Field(default=None, description="What it means (one line); null = nothing to add.")


class RatingAnswer(_Answer):
    """The 1-10 rating — the same as ``options.answer`` null."""

    type: Literal["rating"]


class YesNoAnswer(_Answer):
    """Yes or no."""

    type: Literal["yesno"]
    yes_means: Optional[str] = Field(default=None, description="What a yes means (one line).")
    no_means: Optional[str] = Field(default=None, description="What a no means (one line).")
    pass_: Optional[list[str]] = Field(
        default=None, alias="pass",
        description='["yes"] or ["no"] — the answer that PASSES; ["yes"] when judged and unset.',
    )


class ChoiceAnswer(_Answer):
    """One of a list of labels."""

    type: Literal["choice"]
    labels: list[Union[str, AnswerLabel]] = Field(
        description="The answers, in the order the model sees them: a string or {label, means}.")
    pass_: Optional[list[str]] = Field(
        default=None, alias="pass",
        description="The labels that PASS (not all of them); unset needs score: false.")


class LevelsAnswer(_Answer):
    """One of a list of levels, lowest first."""

    type: Literal["levels"]
    levels: list[Union[str, AnswerLabel]] = Field(
        description="The levels, LOWEST FIRST: a string or {label, means}.")
    pass_: Optional[list[str]] = Field(
        default=None, alias="pass",
        description="The levels that PASS — any subset (a middle band works); unset needs score: false.")


AnswerOptions = Annotated[
    Union[RatingAnswer, YesNoAnswer, ChoiceAnswer, LevelsAnswer], Field(discriminator="type")
]
# Written out for type checkers (a Literal cannot take a variable); a test pins
# typing.get_args(AnswerType) == config.ANSWER_TYPES.
AnswerType = Literal["rating", "yesno", "choice", "levels"]

_ADAPTER: TypeAdapter = TypeAdapter(AnswerOptions)

# A choice's / levels' list key, by type (yesno's labels are fixed).
_LIST_KEYS: dict[str, str] = {"choice": "labels", "levels": "levels"}

# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------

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
    label_key(clean(x))`` — so the raw labels (uniqueness, ``pass``) and the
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


def type_of(answer: Any) -> str:
    """An answer's type: None (unset) is ``config.DEFAULT_ANSWER_TYPE``."""
    if answer is None:
        return DEFAULT_ANSWER_TYPE
    if isinstance(answer, Mapping):
        return str(answer.get("type") or DEFAULT_ANSWER_TYPE)
    return str(getattr(answer, "type", DEFAULT_ANSWER_TYPE))


def is_typed(answer: Any) -> bool:
    """Whether ``answer`` (a model, a resolved dict or None) is yesno /
    choice / levels — not the rating."""
    return type_of(answer) in TYPED_ANSWER_TYPES


def labels_of(resolved: Mapping[str, Any]) -> list[dict[str, Optional[str]]]:
    """A RESOLVED typed answer's labels as ``[{"label", "means"}]``, in
    order (yesno: yes, then no, with ``yes_means`` / ``no_means``)."""
    type_ = type_of(resolved)
    if type_ == "yesno":
        return [{"label": YESNO_LABELS[0], "means": resolved.get("yes_means")},
                {"label": YESNO_LABELS[1], "means": resolved.get("no_means")}]
    key = _LIST_KEYS.get(type_)
    if key is None:
        raise ValueError(f"a {type_!r} answer has no labels")
    return [{"label": item["label"], "means": item.get("means")} for item in resolved[key]]


def pass_of(resolved: Mapping[str, Any]) -> Optional[list[str]]:
    """A resolved answer's ``pass`` (canonical label texts), or None."""
    value = resolved.get("pass") if isinstance(resolved, Mapping) else None
    return list(value) if value is not None else None


# ---------------------------------------------------------------------------
# The validators LLMOptions delegates to (api/criterion_options.py)
# ---------------------------------------------------------------------------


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


def _check_means(text: Any, where: str) -> int:
    """A meaning's checks (control characters, length); its cleaned length."""
    if text is None:
        return 0
    bad = _control(text)
    if bad is not None:
        raise ValueError(ANSWER_TEXT_CONTROL.format(where=where, code=ord(bad)))
    n = len(clean(text))
    if n > ANSWER_MEANS_MAX_CHARS:
        raise ValueError(ANSWER_MEANS_TOO_LONG.format(where=where, n=n, max=ANSWER_MEANS_MAX_CHARS))
    return n


def check_shape(value: Any) -> Any:
    """``LLMOptions``' ``answer`` before-validator: one readable sentence per
    problem (``config`` wording, each starting at ``answer…`` — pydantic's
    location supplies ``options.answer: ``). Null, a model instance and
    anything this lets through go on to pydantic unchanged.

    Raises:
        ValueError: The shape is wrong (``config.ANSWER_SHAPE`` and its
            neighbours).
    """
    if value is None or isinstance(value, _Answer):
        return value
    if not isinstance(value, Mapping):
        raise ValueError(ANSWER_SHAPE.format(got=_describe(value)))
    if "type" not in value:
        raise ValueError(ANSWER_SHAPE.format(got=ANSWER_GOT["no_type"]))
    type_ = value["type"]
    spec = _ANSWER_SPECS.get(type_) if isinstance(type_, str) else None
    if spec is None:
        raise ValueError(ANSWER_TYPE_UNKNOWN.format(got=type_))
    fields = _fields_of(spec.model)
    for key in value:
        if key in fields:
            continue
        if key in _LIST_KEYS.values() and type_ in ANSWER_LIST_KEY_HINTS:
            raise ValueError(ANSWER_LIST_KEY.format(key=key, type=type_, hint=ANSWER_LIST_KEY_HINTS[type_]))
        raise ValueError(ANSWER_UNKNOWN_KEY.format(key=key, type=type_, fields=", ".join(fields)))
    passed = value.get("pass")
    if passed is not None and (not isinstance(passed, list) or not all(isinstance(p, str) for p in passed)):
        raise ValueError(ANSWER_FIELD_TYPE.format(key="pass", expected=ANSWER_FIELD_EXPECTED["pass"],
                                                  got=_describe(passed)))
    total = 0
    if type_ == "yesno":
        for key in ("yes_means", "no_means"):
            text = value.get(key)
            if text is not None and not isinstance(text, str):
                raise ValueError(ANSWER_FIELD_TYPE.format(key=key, expected=ANSWER_FIELD_EXPECTED[key],
                                                          got=_describe(text)))
            total += _check_means(text, key)
    key = _LIST_KEYS.get(type_)
    if key is not None:
        items = value.get(key, [])
        if not isinstance(items, list):
            raise ValueError(ANSWER_FIELD_TYPE.format(key=key, expected=ANSWER_FIELD_EXPECTED[key],
                                                      got=_describe(items)))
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
                raise ValueError(ANSWER_LABEL_SHAPE.format(key=key, i=i, got=_describe(item)))
            bad = _control(label)
            if bad is not None:
                raise ValueError(ANSWER_TEXT_CONTROL.format(where=where, code=ord(bad)))
            if not label_key(label):
                raise ValueError(ANSWER_LABEL_BLANK.format(key=key, i=i, max=ANSWER_LABEL_MAX_CHARS))
            n = len(clean(label))
            if n > ANSWER_LABEL_MAX_CHARS:
                raise ValueError(ANSWER_LABEL_TOO_LONG.format(key=key, i=i, n=n, max=ANSWER_LABEL_MAX_CHARS))
            total += n + _check_means(means, f"{key}[{i}].means")
        if len(items) < ANSWER_MIN_LABELS:
            raise ValueError(ANSWER_TOO_FEW_LABELS.format(key=key, min=ANSWER_MIN_LABELS, n=len(items)))
    if total > ANSWER_LIST_MAX_CHARS:
        raise ValueError(ANSWER_LIST_TOO_LONG.format(n=total, max=ANSWER_LIST_MAX_CHARS))
    return value


def _model_labels(model: BaseModel) -> list[str]:
    """A validated typed model's label texts, as sent."""
    if model.type == "yesno":
        return list(YESNO_LABELS)
    items = getattr(model, _LIST_KEYS[model.type])
    return [item if isinstance(item, str) else item.label for item in items]


def check_answer(model: Any) -> Any:
    """``LLMOptions``' ``answer`` after-validator, on the validated model:
    labels unique and ``pass`` naming known labels, none twice and not all
    of them — every comparison by :func:`label_key`. An EMPTY ``pass`` is
    not checked here (``CriterionInput`` knows ``score``).

    Raises:
        ValueError: ``config.ANSWER_LABELS_DUPLICATE`` / ``ANSWER_PASS_*``.
    """
    if model is None or not is_typed(model):
        return model
    seen: dict[str, str] = {}
    for text in _model_labels(model):
        k = label_key(text)
        if k in seen:
            raise ValueError(ANSWER_LABELS_DUPLICATE.format(key=_LIST_KEYS.get(model.type, "labels"),
                                                            a=seen[k], b=text))
        seen[k] = text
    sent = model.pass_
    if sent is not None:
        named: dict[str, str] = {}
        for name in sent:
            k = label_key(name)
            if k not in seen:
                raise ValueError(ANSWER_PASS_UNKNOWN.format(name=name))
            if k in named:
                raise ValueError(ANSWER_PASS_DUPLICATE.format(a=named[k], b=name))
            named[k] = name
        if sent and len(named) == len(seen):
            raise ValueError(ANSWER_PASS_ALL)
    return model


# ---------------------------------------------------------------------------
# The declarations: @answer_spec (GET /answer-types)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AnswerSpec:
    """One answer type, as ``GET /answer-types`` serves it."""

    type: str
    description: str
    model: type                        # its pydantic request model
    judged_when: str
    pass_rule: str
    defaults: dict                     # what resolve() fills in (judged)
    readout: dict                      # {"fast": ..., "reasoned": ...}
    allows: dict                       # {"hint", "boxes", "references", "score_false"}
    # typed: config.TYPED_ANSWER_AGGREGATE (the one home api.default_aggregate
    # reads too — llm/ never imports api/); rating: {"by_hint": pointer}.
    aggregate: dict
    signal_floor: str
    result: str                        # where the answer is in a unit's detail

    def as_dict(self) -> dict[str, Any]:
        return {
            "description": self.description,
            "answer_schema": self.model.model_json_schema(),
            "judged_when": self.judged_when,
            "defaults": dict(self.defaults),
            "pass_rule": self.pass_rule,
            "readout": dict(self.readout),
            "allows": dict(self.allows),
            "aggregate": {k: (dict(v) if isinstance(v, dict) else v) for k, v in self.aggregate.items()},
            "signal_floor": self.signal_floor,
            "result": self.result,
        }


# type -> its declaration / its resolver (registration order = ANSWER_TYPES).
_ANSWER_SPECS: dict[str, AnswerSpec] = {}
_RESOLVERS: dict[str, Callable[[Any, bool], dict]] = {}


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


_TYPED_FLOOR = ANSWER_SIGNAL_FLOOR_TYPED.format(
    judged=ANSWER_SIGNAL_FLOORS["judged"], unjudged=ANSWER_SIGNAL_FLOORS["unjudged"])
_DIGITS_SPAN = f"{FAST_DIGITS[0]}-{FAST_DIGITS[-1]}"
_LIST_READOUT = (
    "letters in list order (the model's fast.alphabet) up to its label_cap; digits "
    f"{_DIGITS_SPAN} when a label is itself a readout letter (at most {len(FAST_DIGITS)} labels); "
    "number codes above label_cap (" + ", ".join(
        f"{lo}-{lo + cap - 1}" for cap, lo in ANSWER_CODE_TIERS) + ")"
)
# The judged verdict's rule, in the declarations below (config.TYPED_PASS_ABOVE).
_PASS_IFF = f"PASS iff P(pass) > {TYPED_PASS_ABOVE}"
_REASONED_TYPED = (
    f'the scaffold {{"answer": <label text>, "confidence": {CONFIDENCE_MIN}-{CONFIDENCE_MAX}, '
    '"reason"} (call kind answer, no measured confidence); the label is matched ignoring '
    "case, spaces, quotes and brackets"
)
# A typed type's `allows.references` (a reference records the 1-10 rating).
_NO_REFERENCES = f"no — a reference records reasoned {SCORE_LO}-{SCORE_HI} answers"
# choice's / levels' description: the labels maximum, by its env var.
_MAX_LABELS_NOTE = f"at most {ANSWER_MAX_LABELS_ENV} — caps.max_labels"


@answer_spec(AnswerSpec(
    type="rating",
    description=(
        f"The {SCORE_LO}-{SCORE_HI} rating (options.answer null is the same): options.hint picks "
        f"the rubric; PASS {SCORE_PASS_MIN}-{SCORE_HI}, MARGINAL {SCORE_MARGINAL_MIN}-"
        f"{SCORE_PASS_MIN - 1}, FAIL {SCORE_LO}-{SCORE_MARGINAL_MIN - 1}"
    ),
    model=RatingAnswer,
    judged_when="always (by its score's band); score: false withholds the judgement",
    pass_rule=f"score {SCORE_PASS_MIN} or more is PASS, {SCORE_MARGINAL_MIN} or more MARGINAL, else FAIL",
    defaults={},
    readout={
        "fast": f"a digit {_DIGITS_SPAN} (score = digit + {FAST_SCORE_OFFSET})",
        "reasoned": 'the scoring call\'s {"score", "verdict", "confidence", "reason"}',
    },
    allows={
        "hint": "quality | presence | auto",
        "boxes": "yes — the loop runs when the score reaches the presence line",
        "references": "yes (reasoned)",
        "score_false": "yes — geometry only (needs boxes)",
    },
    aggregate={"by_hint": RATING_AGGREGATE_POINTER},
    signal_floor=ANSWER_SIGNAL_FLOORS["rating"],
    result=f"detail.confidence (the {SCORE_LO}-{SCORE_HI} shape)",
))
def _resolve_rating(answer: Any, judged: bool) -> dict:
    return {"type": "rating"}


@answer_spec(AnswerSpec(
    type="yesno",
    description=(
        f"yes or no; yes_means / no_means (one line each, at most {ANSWER_MEANS_MAX_CHARS} "
        "characters) say what each means"
    ),
    model=YesNoAnswer,
    judged_when="unless score: false",
    pass_rule=(
        f"pass {json.dumps(list(YESNO_LABELS[:1]))} or {json.dumps(list(YESNO_LABELS[1:]))} — "
        f"{json.dumps(list(YESNO_DEFAULT_PASS))} when "
        f"judged and unset; {_PASS_IFF}"
    ),
    defaults={"pass": list(YESNO_DEFAULT_PASS)},
    readout={
        "fast": f"two letters: the model's fast.alphabet's first is {YESNO_LABELS[0]}, its second "
                f"{YESNO_LABELS[1]}",
        "reasoned": _REASONED_TYPED,
    },
    allows={
        "hint": "auto only (accepted and ignored)",
        "boxes": f"yes — located where the answer is {YESNO_LABELS[0]}, judged or not",
        "references": _NO_REFERENCES,
        "score_false": f"yes — reports {YESNO_LABELS[0]} / {YESNO_LABELS[1]} without judging",
    },
    aggregate=TYPED_ANSWER_AGGREGATE,
    signal_floor=_TYPED_FLOOR,
    result="detail.answer",
))
def _resolve_yesno(answer: YesNoAnswer, judged: bool) -> dict:
    sent = answer.pass_
    if sent is not None:
        keys = {label_key(p) for p in sent}
        pass_: Optional[list[str]] = [label for label in YESNO_LABELS if label_key(label) in keys]
    elif judged:
        pass_ = list(YESNO_DEFAULT_PASS)
    else:
        pass_ = None
    return {
        "type": "yesno",
        "yes_means": _clean_or_none(answer.yes_means),
        "no_means": _clean_or_none(answer.no_means),
        "pass": pass_,
    }


def _resolve_list(answer: Any, type_: str) -> dict:
    key = _LIST_KEYS[type_]
    labels = []
    for item in getattr(answer, key):
        text, means = (item, None) if isinstance(item, str) else (item.label, item.means)
        labels.append({"label": clean(text), "means": _clean_or_none(means)})
    pass_ = None
    if answer.pass_ is not None:
        keys = {label_key(p) for p in answer.pass_}
        pass_ = [item["label"] for item in labels if label_key(item["label"]) in keys]
    return {"type": type_, key: labels, "pass": pass_}


@answer_spec(AnswerSpec(
    type="choice",
    description=(
        f"one of {ANSWER_MIN_LABELS} or more labels (each a string or {{label, means}}; "
        f"{_MAX_LABELS_NOTE})"
    ),
    model=ChoiceAnswer,
    judged_when="pass sent (else score: false is required)",
    pass_rule=f"pass names the labels that PASS (never all of them); {_PASS_IFF}",
    defaults={},
    readout={"fast": _LIST_READOUT, "reasoned": _REASONED_TYPED},
    allows={
        "hint": "auto only (accepted and ignored)",
        "boxes": "no — a choice names no single feature",
        "references": _NO_REFERENCES,
        "score_false": "yes — reports the label without judging; aggregates by mean only",
    },
    aggregate=TYPED_ANSWER_AGGREGATE,
    signal_floor=_TYPED_FLOOR,
    result="detail.answer",
))
def _resolve_choice(answer: ChoiceAnswer, judged: bool) -> dict:
    return _resolve_list(answer, "choice")


@answer_spec(AnswerSpec(
    type="levels",
    description=(
        f"one of {ANSWER_MIN_LABELS} or more levels, LOWEST FIRST (each a string or {{label, "
        f"means}}; {_MAX_LABELS_NOTE})"
    ),
    model=LevelsAnswer,
    judged_when="pass sent (else score: false is required)",
    pass_rule=(
        "pass names the levels that PASS — any subset, so a middle band works (never all of "
        f"them); {_PASS_IFF}"
    ),
    defaults={},
    readout={"fast": _LIST_READOUT, "reasoned": _REASONED_TYPED},
    allows={
        "hint": "auto only (accepted and ignored)",
        "boxes": "no — a level names no single feature",
        "references": _NO_REFERENCES,
        "score_false": "yes — reports the level without judging; any / worst take the highest / "
                       "lowest",
    },
    aggregate=TYPED_ANSWER_AGGREGATE,
    signal_floor=_TYPED_FLOOR,
    result="detail.answer",
))
def _resolve_levels(answer: LevelsAnswer, judged: bool) -> dict:
    return _resolve_list(answer, "levels")


def resolve(answer: Any, judged: bool = True) -> dict:
    """The canonical form of a sent ``answer`` (a model, or a dict that
    validates as one) — a VALID input, which ``options_used`` carries and
    ``identity()`` compares:

      * rating → ``{"type": "rating"}``;
      * yesno → ``{type, yes_means, no_means, pass}``: ``pass`` the sent
        one canonicalised to yes / no, else ``YESNO_DEFAULT_PASS`` when
        ``judged``, else None;
      * choice / levels → ``{type, labels|levels: [{label, means}], pass}``.

    Every label and meaning :func:`clean` (a blank meaning None); ``pass``
    the canonical label texts IN LABEL ORDER, whatever order it was sent in.
    """
    if isinstance(answer, Mapping):
        answer = _ADAPTER.validate_python(dict(answer))
    type_ = type_of(answer)
    if type_ not in _RESOLVERS:
        raise ValueError(f"unknown answer type {type_!r}")
    return _RESOLVERS[type_](answer, judged)


def answer_types_payload() -> dict[str, Any]:
    """``GET /answer-types``: the caps, the judging and readout rules, the
    ``detail.answer`` fields and every declared type. ``max_labels`` is read
    at call time (``config.ANSWER_MAX_LABELS``)."""
    return {
        "default": DEFAULT_ANSWER_TYPE,
        "applies_to": ANSWER_APPLIES_TO,
        "caps": {
            "min_labels": ANSWER_MIN_LABELS,
            "max_labels": config.ANSWER_MAX_LABELS,
            "fast_max_labels": ANSWER_CODES_MAX_LABELS,
            "label_chars": ANSWER_LABEL_MAX_CHARS,
            "means_chars": ANSWER_MEANS_MAX_CHARS,
            "list_chars": ANSWER_LIST_MAX_CHARS,
        },
        "judging": dict(ANSWER_JUDGING),
        "readout": dict(ANSWER_READOUT_SUMMARY),
        "result": {"key": "answer", "fields": {k: f.as_dict() for k, f in ANSWER_DETAIL.items()}},
        "types": {t: spec.as_dict() for t, spec in _ANSWER_SPECS.items()},
    }


# ---------------------------------------------------------------------------
# The fast readout's scheme (shared by the submit check and the run)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReadoutScheme:
    """How a fast readout names one criterion's labels on one model."""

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


# ---------------------------------------------------------------------------
# detail.answer — declared, then produced
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AnswerField:
    """One ``detail.answer`` key (``analysis.llm_eval`` wraps each as a
    ``FieldSpec``; ``kind`` is one of ``result_specs.KINDS``)."""

    kind: str
    description: str
    nullable: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "description": self.description,
                **({"nullable": True} if self.nullable else {})}


ANSWER_DETAIL: dict[str, AnswerField] = {
    "type": AnswerField("string", "The answer type: yesno, choice or levels."),
    "label": AnswerField("string", "The answer: its label's text as resolved (options_used)."),
    "index": AnswerField("integer", "The label's position in the labels (yesno: 0 = yes; levels: 0 = "
                                    "the lowest)."),
    "confidence": AnswerField(
        "integer", f"{CONFIDENCE_MIN}-{CONFIDENCE_MAX}. A readout, judged: 100 × the probability on "
                   "the verdict's side; score: false: 100 × the label's probability; a stated answer: "
                   "the stated number; under mean: the mixture's, the same way."),
    "pass_probability": AnswerField(
        "number", "P(pass), rounded — the number the verdict is read from (PASS iff > "
                  f"{TYPED_PASS_ABOVE}); a stated answer 1.0 / 0.0; null when unjudged (score: "
                  "false).", nullable=True),
    "source": AnswerField(
        "string", "readout | stated; an aggregate under mean: the members' common source, else "
                  "mixed."),
    "calibrated": AnswerField(
        "boolean", "The type's fast.calibration was applied (never on a number-code readout); under "
                   "mean: every member's was."),
    "probabilities": AnswerField(
        "object", "{label: p} for every label, in order; null for one stated answer; under mean "
                  "the members' mixture, a stated member voting one-hot (so a mean of stated "
                  "members holds vote shares).", nullable=True),
    "coverage": AnswerField(
        "number", "The readout's coverage (the probability on the labels / on valid codes); null "
                  "for a stated answer; under mean the lowest.", nullable=True),
    "unseen_bound": AnswerField(
        "number", "The readout's estimate of what it could not place (codes: unresolved + "
                  "unlisted); null for a stated answer; under mean the highest.", nullable=True),
    "readout": AnswerField(
        "string", "letters | digits | codes — how the readout named the labels; null for a stated "
                  "answer (or members that differ).", nullable=True),
    "tokens": AnswerField(
        "integer", "The generated positions read (1 for letters / digits; a code's digits, plus any "
                   "lead); null for a stated answer and under mean.", nullable=True),
    "stated_defaulted": AnswerField(
        "boolean", f"A stated answer's confidence was missing and made up "
                   f"({STATED_CONFIDENCE_DEFAULT}); null for a readout.",
        nullable=True),
}


def _r(x: float) -> float:
    return round(float(x), DETAIL_FLOAT_DECIMALS)


def _pct(p: float) -> int:
    return max(CONFIDENCE_MIN, min(CONFIDENCE_MAX, int(round(100 * float(p)))))


def _argmax(p: Sequence[float], among: Sequence[int]) -> int:
    """The index of the largest ``p`` among ``among``; the first on a tie."""
    return max(among, key=lambda i: (p[i], -i))


def _judge(p: Sequence[float], labels: Sequence[str], pass_labels: Optional[Sequence[str]]) -> dict:
    """§ 6.3 steps 3-4 over a distribution ``p`` (label order): judged when
    ``pass_labels`` is a non-empty list. P(pass) is ROUNDED FIRST and every
    decision reads the rounded number (what ``pass_probability`` stores)."""
    every = range(len(labels))
    if pass_labels:
        keys = {label_key(x) for x in pass_labels}
        inside = [i for i in every if label_key(labels[i]) in keys]
        p_pass = _r(sum(p[i] for i in inside))
        score = SCORE_HI if p_pass > TYPED_PASS_ABOVE else SCORE_LO
        verdict = verdict_from_score(score)
        side = inside if score == SCORE_HI else [i for i in every if i not in set(inside)]
        index = _argmax(p, side or list(every))
        confidence = _pct(p_pass if score == SCORE_HI else 1.0 - p_pass)
        return {"index": index, "confidence": confidence, "pass_probability": p_pass,
                "score": score, "verdict": verdict}
    index = _argmax(p, list(every))
    return {"index": index, "confidence": _pct(p[index]), "pass_probability": None,
            "score": None, "verdict": None}


def _detail(type_: str, labels: Sequence[str], judged: dict, **rest: Any) -> dict:
    """``detail.answer`` in ``ANSWER_DETAIL``'s key order."""
    out = {
        "type": type_,
        "label": labels[judged["index"]],
        "index": judged["index"],
        "confidence": judged["confidence"],
        "pass_probability": judged["pass_probability"],
        **rest,
    }
    return {key: out[key] for key in ANSWER_DETAIL}


def _top(p: Sequence[float], labels: Sequence[str]) -> str:
    order = sorted(range(len(labels)), key=lambda i: (-p[i], i))[:FAST_TYPED_REASON_TOP_N]
    return FAST_TYPED_REASON_SEP.join(
        FAST_TYPED_REASON_LABEL.format(label=labels[i], p=p[i], decimals=DETAIL_FLOAT_DECIMALS)
        for i in order)


def rate_typed(readout: Any, scheme: ReadoutScheme, answer: Mapping[str, Any], *, judged: bool,
               calibration: Any = None) -> dict[str, Any]:
    """A typed answer from a believed readout (``llm.client.call_readout``'s
    ``OptionReadout`` for letters / digits, ``CodeReadout`` for codes).

    ``answer`` is the RESOLVED answer; ``calibration`` the entry's
    ``fast.calibration.<type>`` or None — applied only on letters / digits
    (a code's joint probability over 2-3 positions is not what a letter
    calibration was fitted on): yesno by Platt, choice / levels by
    temperature over the seen symbols. ``judged`` is the criterion's
    ``score`` (a judged answer also needs its ``pass``).

    Returns ``{score, verdict, confidence, reason, label, index, signal,
    detail}`` — ``signal`` (the adaptive threshold's input) is
    ``confidence``; ``detail`` is ``detail.answer``. Unjudged: score,
    verdict and ``pass_probability`` None.
    """
    type_ = type_of(answer)
    labels = [item["label"] for item in labels_of(answer)]
    if len(scheme.symbols) != len(labels):
        raise ValueError(f"the scheme names {len(scheme.symbols)} symbols for {len(labels)} labels")
    p = [float(readout.probs.get(sym, 0.0)) for sym in scheme.symbols]
    calibrated = False
    if calibration is not None and scheme.kind != "codes":
        t = float(calibration.temperature)
        if type_ == "yesno":
            p_yes = platt(p[0], t, float(getattr(calibration, "bias", 0.0) or 0.0))
            p = [p_yes, 1.0 - p_yes]
        else:
            symbols = set(scheme.symbols)
            seen = {sym: lp for sym, lp in readout.logprobs.items() if sym in symbols}
            scaled = softmax_temperature(seen, t)
            p = [float(scaled.get(sym, 0.0)) for sym in scheme.symbols]
        calibrated = True
    pass_labels = pass_of(answer) if judged else None
    judgement = _judge(p, labels, pass_labels)
    if judgement["pass_probability"] is not None:
        reason = FAST_TYPED_REASON.format(top=_top(p, labels), p=judgement["pass_probability"],
                                          decimals=DETAIL_FLOAT_DECIMALS)
    else:
        reason = FAST_TYPED_REASON_UNJUDGED.format(top=_top(p, labels))
    tokens = getattr(readout, "tokens", None)
    detail = _detail(
        type_, labels, judgement,
        source="readout",
        calibrated=calibrated,
        probabilities={label: _r(p[i]) for i, label in enumerate(labels)},
        coverage=_r(readout.coverage),
        unseen_bound=_r(readout.unseen_bound),
        readout=scheme.kind,
        tokens=int(tokens) if tokens is not None else scheme.max_tokens,
        stated_defaulted=None,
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


def stated_detail(parsed: Mapping[str, Any], answer: Mapping[str, Any], judged: bool) -> dict:
    """``detail.answer`` for a STATED answer (a reasoned typed call, or an
    adaptive escalation): ``parsed`` is ``llm.validate.typed_validator``'s
    ``{score, verdict, confidence, reason, stated_defaulted, label,
    index}``. ``pass_probability`` 1.0 / 0.0 when judged, else null; no
    probabilities, coverage, bound, readout or tokens."""
    labels = [item["label"] for item in labels_of(answer)]
    index = int(parsed["index"])
    passes = pass_of(answer) if judged else None
    p_pass = None
    if passes:
        p_pass = 1.0 if label_key(labels[index]) in {label_key(x) for x in passes} else 0.0
    judged_ = {"index": index, "confidence": int(parsed["confidence"]), "pass_probability": p_pass}
    return _detail(
        type_of(answer), labels, judged_,
        source="stated", calibrated=False, probabilities=None, coverage=None, unseen_bound=None,
        readout=None, tokens=None, stated_defaulted=bool(parsed.get("stated_defaulted", False)),
    )


def judgement_of(detail: Mapping[str, Any]) -> tuple[Optional[int], Optional[str]]:
    """The ``(score, verdict)`` a STORED ``detail.answer`` reads as — the
    rule :func:`rate_typed` and :func:`combine` judge by, read back from the
    rounded ``pass_probability``: PASS (``SCORE_HI``) iff it is over
    ``config.TYPED_PASS_ABOVE`` (0.5), else FAIL (``SCORE_LO``); ``(None,
    None)`` when unjudged (null)."""
    p_pass = detail.get("pass_probability")
    if p_pass is None:
        return None, None
    score = SCORE_HI if float(p_pass) > TYPED_PASS_ABOVE else SCORE_LO
    return score, verdict_from_score(score)


def wants_boxes(detail: Any) -> bool:
    """A typed answer's box gate: a yesno answered yes — judged or not,
    whatever ``pass`` says (choice / levels never locate)."""
    return (isinstance(detail, Mapping) and detail.get("type") == "yesno"
            and detail.get("label") == YESNO_LABELS[0])


# ---------------------------------------------------------------------------
# Aggregation (analysis/aggregate.py _typed_level; the `answer` rebuild)
# ---------------------------------------------------------------------------


def _rule(rule: str) -> str:
    return "worst" if rule == "all" else rule


def pick(details: Sequence[Mapping[str, Any]], *, rule: str, answer: Mapping[str, Any],
         judged: bool) -> int:
    """The member an ``any`` / ``worst`` (``all``) typed aggregate takes:

      * judged: the first whose STORED ``pass_probability`` is > 0.5 (any)
        / <= 0.5 (worst), else the first — the stored number decided each
        member's verdict, so this is today's max / min by score;
      * unjudged levels: the first highest / lowest ``index``;
      * unjudged yesno: the first yes (any) / no (worst), else the first.

    Raises:
        ValueError: No members, a rule other than any / worst / all, or an
            unjudged choice (refused at submit: it has no best label).
    """
    if not details:
        raise ValueError("an aggregate needs at least one member")
    rule = _rule(rule)
    if rule not in ("any", "worst"):
        raise ValueError(f"pick takes any / worst / all, not {rule!r}")
    if judged:
        passes = [(d.get("pass_probability") or 0.0) > TYPED_PASS_ABOVE for d in details]
        return next((i for i, ok in enumerate(passes) if ok == (rule == "any")), 0)
    type_ = type_of(answer)
    if type_ == "levels":
        indexes = [int(d.get("index") or 0) for d in details]
        target = max(indexes) if rule == "any" else min(indexes)
        return indexes.index(target)
    if type_ == "yesno":
        wanted = YESNO_LABELS[0] if rule == "any" else YESNO_LABELS[1]
        return next((i for i, d in enumerate(details) if d.get("label") == wanted), 0)
    raise ValueError(f"an unjudged {type_} has no best or worst member; it aggregates by mean")


def _common(values: Sequence[Any]) -> Any:
    first = values[0]
    return first if all(v == first for v in values) else None


def combine(details: Sequence[Mapping[str, Any]], *, rule: str, answer: Mapping[str, Any],
            judged: bool) -> dict:
    """The aggregate's ``detail.answer`` from its members':

      * any / worst / all: the :func:`pick`ed member's, verbatim;
      * mean: the members' distributions mixed (a member with no
        ``probabilities`` — a stated answer — votes one-hot), then label,
        index, confidence and ``pass_probability`` recomputed over the
        mixture (P(pass) rounded first); ``probabilities`` the mixture;
        ``source`` the common one else ``mixed``; ``calibrated`` only if
        every member's was; ``coverage`` the lowest, ``unseen_bound`` the
        highest (non-null); ``readout`` the common one; ``tokens`` null;
        ``stated_defaulted`` any true. Its own output goes back in, so the
        levels nest.

    Raises:
        ValueError: No members, or a rule other than any / worst / all /
            mean (``sum`` is refused for every llm criterion).
    """
    if not details:
        raise ValueError("an aggregate needs at least one member")
    rule = _rule(rule)
    if rule in ("any", "worst"):
        return dict(details[pick(details, rule=rule, answer=answer, judged=judged)])
    if rule != "mean":
        raise ValueError(f"a typed answer aggregates by any, worst / all or mean, not {rule!r}")
    labels = [item["label"] for item in labels_of(answer)]
    mix = [0.0] * len(labels)
    for d in details:
        probs = d.get("probabilities")
        if isinstance(probs, Mapping):
            for i, label in enumerate(labels):
                mix[i] += float(probs.get(label) or 0.0)
        else:
            index = d.get("index")
            if not isinstance(index, int) or not 0 <= index < len(labels):
                index = match_label(d.get("label"), answer)
            mix[index] += 1.0
    mix = [x / len(details) for x in mix]
    judgement = _judge(mix, labels, pass_of(answer) if judged else None)
    coverage = [d.get("coverage") for d in details if d.get("coverage") is not None]
    bounds = [d.get("unseen_bound") for d in details if d.get("unseen_bound") is not None]
    defaulted = [d.get("stated_defaulted") for d in details if d.get("stated_defaulted") is not None]
    sources = [d.get("source") for d in details]
    return _detail(
        type_of(answer), labels, judgement,
        source=_common(sources) or "mixed",
        calibrated=all(bool(d.get("calibrated")) for d in details),
        probabilities={label: _r(mix[i]) for i, label in enumerate(labels)},
        coverage=min(coverage) if coverage else None,
        unseen_bound=max(bounds) if bounds else None,
        readout=_common([d.get("readout") for d in details]),
        tokens=None,
        stated_defaulted=any(defaulted) if defaulted else None,
    )
