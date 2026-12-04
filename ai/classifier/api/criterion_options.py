"""Per-type criterion options: the models, their defaults, and their caps.

A criterion's top level holds only what every type shares — ``name``,
``key`` (reference matching only), ``type``, ``weight``, ``depends_on``,
``score``. Everything that only means
something to one evaluation path lives in ``options``, validated by the model
for that path:

    llm       LLMOptions       hint, boxes (BoxOptions: mode, max_attempts,
                               refine, verify_partial, verify_min_span), ocr,
                               reference (ReferenceOptions: criterion,
                               combine, boxes), model, mode, escalate_below,
                               answer, aggregate
    text      TextOptions      pattern, match, case_sensitive, fuzzy_threshold,
                               ocr, scope, answer, aggregate
    cv        CVOptions        fallback, reference, model, aggregate
    detector  DetectorOptions  threshold, aggregate

**The box loop's settings, per criterion** (ZT-527; ZT-603 phase 4).
``options.boxes`` IS the bounding-box loop (``llm.boxes``): ``true`` (≡
``{}``, every default) or a ``BoxOptions`` object of the loop's own settings
— ``mode`` (``reasoned`` | ``fast``; unset = reasoned on every container, no
env default), ``max_attempts``, ``refine`` (the refine pass by numbered
OCR-line marks), ``verify_partial`` (the verify's "cut off" answer),
``verify_min_span`` (a taller verify crop) — while ``false`` / absent is no
loop. A before-validator turns ``true`` into ``{}`` and ``false`` into None,
so everything downstream sees a ``BoxOptions`` or None. The loop's
REFERENCE settings live in ``options.reference.boxes`` (``ReferenceBoxes``:
``ask`` / ``refine`` / ``verify`` — which of the loop's calls are shown the
criterion's reference examples — and ``text`` — whether their captions quote
the region's text), which needs ``options.boxes``
(``config.REFERENCE_BOXES_NEED_BOXES``). Each setting is optional; unset
(None) is the SERVICE DEFAULT, the env var of the
same meaning (``CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS``, ``_REFINE_MODE``,
``_VERIFY_PARTIAL``, ``_VERIFY_MIN_SPAN``, ``CLASSIFIER_REFERENCE_BOX_ASK`` /
``_REFINE`` / ``_VERIFY`` / ``_TEXT`` — the opt-in aids off by default). Set, the criterion's value wins. Both
box modes take them alike (ZT-603 phase 7b, D: ``boxes.mode: "fast"`` is shown
examples wherever the reasoned loop is). ``resolve()`` fills the defaults in, so ``options_used.boxes`` is
the full object the loop ran with (``mode`` included) or null, and
``box_loop_settings`` turns the resolved options into the keywords
``analysis.llm_eval`` hands the loop — the one place the service reads those
env vars (``llm.boxes`` keeps its own defaults only for a direct caller,
``bin/grounding_experiment.py``). On a ``cv`` criterion (its llm fallback
never locates) ``options.reference.boxes`` is ``config.BOX_OPTION_ON_CV``
(``api.schemas.CriterionInput``), and ``boxes`` on ``text`` / ``detector`` /
``cv`` is an unknown key. Hint ``quality`` with ``boxes`` is
``config.BOXES_NEED_LOCATABLE_HINT`` (a quality rubric has no location).
The marks cap (``CLASSIFIER_LLM_BBOX_MARKS_MAX``) stays service-wide. None
of them ever moves a score or a verdict: the loop runs after scoring.

``model`` picks the registry model (``models.yaml``, GET /models) that
answers the criterion — on ``llm``, and on a ``cv`` name answered by its llm
fallback. Precedence: ``options.model``, then the request's ``model``, then
the registry default. An unknown or unavailable id is a 400 naming the valid
ones. Like ``reference`` it appears in ``resolve()`` only when sent, and it
is NOT part of a criterion's identity (``identity``): the same question
asked of another model is the same criterion.

``mode`` (``llm`` only) is how the model answers: ``reasoned`` (null, the
default — what every criterion always did), ``fast`` — reasoning off and
ONE generated token, a digit read from its probabilities
(``llm.client.call_readout``) — or ``adaptive``: that readout, then, when it
is unsure (its confidence under the threshold) or could not be read, the
reasoned scoring call on the registry's ESCALATION model
(``CLASSIFIER_ESCALATION_MODEL``, ``llm.models.Registry.escalation``). Both
readout modes (``reads_out``) run on a model with a ``models.yaml`` ``fast:``
block only (``api.schemas.check_model_rules`` names the ones that have
one), and adaptive needs an available escalation model. Per criterion only:
a request-level ``mode`` and a top-level criterion ``mode`` are named 400s
(``config.MODE_NOT_REQUEST_LEVEL`` / ``MODE_IN_OPTIONS``), and so is
``options.mode`` on cv / text / detector (``MODE_REFUSED_BY_TYPE``). A fast
or adaptive criterion is guided by references like any other
(``guided_by_references``: every criterion the model answers — each guided
readout, and an adaptive criterion's escalation, is shown the examples).
``escalate_below`` (0-100) is the adaptive threshold — a named 400 on any
other mode (``config.ESCALATE_BELOW_NEEDS_ADAPTIVE``); unset, the model's
``fast.escalate_below.<answer type>[.<label kind>]`` applies. The values, the default, the
bounds and those 400s' wording are ``config.py`` § Fast mode. Like ``model``
both appear in ``resolve()`` only when sent, and neither is part of a
criterion's identity. Every check is on the VALUE (no ``model_fields_set``):
criteria are ``model_dump()``ed into payloads and validated again.

``answer`` (``llm`` and ``text`` — ``config.ANSWER_CRITERION_TYPES``; on cv /
detector a named 400, ``config.ANSWER_FIXED_RATING``) is the UNIT the criterion
answers and is judged in (ZT-603 phase 3b): ``rating`` (a 1-10 score, its
pass block ``{min, marginal_min}``), ``hits`` (a count, ``{min}``), ``label``
(``kind`` yesno / choice / levels, ``{labels}``) or ``value`` (llm only: the value
read off the page, ``format`` text / number / date; no pass block — PASS when
found) — ``llm.answers``: the models,
the shape checks the two ``answer`` field validators delegate to, the
canonical form, ``GET /answer-types``. Null is the criterion type's default:
llm ``rating``, text ``hits`` (``config.DEFAULT_ANSWER_TYPE_BY_CRITERION``). An
answer is JUDGED by its ``pass`` block (every key optional, its default when
unset) — a rating, a hits count and a yesno always, a choice / levels only
with ``pass.labels`` (without it the answer has no verdict:
``units.has_verdict``). The criterion's ``score`` plays no part here: it only
says whether the criterion counts toward the overall. ``hint`` belongs to the
rating alone: it defaults to unset (null) and ``resolve()`` fills ``auto`` for
a rating only; ANY hint on an llm hits, label or value answer is a 400
(``config.ANSWER_HINT_REFUSED``) and its ``options_used`` carries none. Only a
rating, a label yesno or a value locates (``boxes``); every answer type is
guided by references (``options.reference``), by examples that fit it
(``references.model.fit``).
``resolve()`` ALWAYS carries the canonical form (``llm.answers.resolve`` —
every default filled in, labels cleaned, ``pass.labels`` in label order),
last; it is part of a criterion's identity unless it equals the type's null
resolution (``identity``).

``reference`` (``ReferenceOptions``: ``criterion``, ``combine``, ``boxes``)
says how the request's ``references`` — stored worked examples, see
``references/`` — guide THIS criterion: which reference criterion is its
example, how several examples' answers combine (``combine`` — the answer
type's own aggregate formula; unset is ``config.REFERENCE_COMBINE_DEFAULT``, or
the type's own default where it refuses that, and a rule the type does not
take is ``config.REFERENCE_COMBINE_REFUSED``), and (``boxes``, llm only)
how they guide the box loop — the place references hook into each feature.
A reference's regions are only ever EXAMPLES the model is shown, never a
place a candidate's box is compared with. A criterion is guided ONLY when it has
the block (ZT-603 phase 4, B21): ``true`` (≡ ``{}``, the defaults) or an
object; ``false`` / absent is not guided (a before-validator, the ``boxes``
pattern). It exists only where the vision model
answers: ``llm``, and a ``cv`` name that falls back to the llm. On ``text``
/ ``detector`` it is refused by name ("references guide the vision model;
...") rather than as an unknown key, and on a ``cv`` name an OpenCV detector
or the detector service answers it is refused the same way
(``api.schemas``). It appears in ``resolve()`` — and so in ``options_used``
— exactly when it was sent, i.e. when the criterion is guided; on llm its
``boxes`` is the full resolved ``ReferenceBoxes`` while the loop is on, null
while it is off.

``aggregate`` is on every type: how a criterion's per-ITEM results (one per
page of every document) collapse into one answer — pages into a per-document
answer, then documents into the request's. A string applies to both levels;
``{"pages": <rule>, "documents": <rule>}`` sets them apart. Rules:

    any          the highest member: PASS if any member passes
    worst / all  the lowest member: every member must pass ("all" is an alias)
    mean         rating: the mean score, unrounded; hits: the mean count;
                 label: the members' answers mixed
    sum          hits only (text, and an llm hits answer): the counts added,
                 judged against ``answer.pass.min``

Each answer type takes its own rules (``config.ANSWER_RULES``; another is
``config.AGGREGATE_RULE_REFUSED``, describing the type's accepted schema —
``_Options._rules_fit_the_type``). Omitted levels default from the criterion
type and its answer type (and an llm rating's hint, whether a label has a
verdict) — ``default_aggregate`` below is the one table.

Every model is ``extra="forbid"`` and ``strict=True``: an unknown key, a
string where a number belongs, or a value past a server cap is a 400 at
submit naming the field, not a job that does something the caller did not
ask for. ``resolve()`` turns the options a caller sent into the values the
evaluator will actually use (defaults filled, caps applied); that dict is
echoed on every result as ``options_used``.

``criterion_types()`` is the payload of ``GET /criterion-types``: each
type's JSON schema straight from pydantic, its resolved defaults, and its
caps — so a caller can build a form, or check a request, against the
container that will run it — plus a ``box_loop`` block naming the
per-criterion loop settings and this container's defaults for them.

Process flow position: the bottom of the ``api`` package next to
``api.schemas``, which is the only module that imports it for validation.
Imports ``config``, ``cv`` (the detector registry, to know whether a ``cv``
name has an OpenCV detector) and ``detector.client`` (whether DETECTOR_URL is
set) — none of which import back.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from common.documents import MAX_PATTERN_CHARS

# The box loop's service defaults (LLM_BBOX_REFINE_MODE … REFERENCE_BOX_TEXT)
# are module-level names read at RESOLVE time, so a test sets the service
# default by patching them here.
from config import (
    AGGREGATE_FIELD_DESCRIPTION,
    AGGREGATE_RULE_ANY,
    AGGREGATE_RULE_MEAN,
    AGGREGATE_RULE_REFUSED,
    AGGREGATE_RULE_SUM,
    AGGREGATE_RULE_WORST,
    ANSWER_APPLIES_TO,
    ANSWER_BOXES_REFUSED,
    ANSWER_CATALOG,
    ANSWER_CRITERION_TYPES,
    ANSWER_DEBIAS_NEEDS_READOUT,
    ANSWER_FIELD_DESCRIPTION,
    ANSWER_HINT_REFUSED,
    ANSWER_FIXED_RATING,
    ANSWER_IDENTITY_NOTE,
    ANSWER_RULE_WHY,
    ANSWER_RULES,
    ANSWER_TYPES_BY_CRITERION,
    BOX_LOOP_APPLIES_TO,
    BOX_LOOP_OPTION_SUMMARIES,
    BOX_LOOP_PRECEDENCE,
    BOX_LOOP_SCORE,
    BOX_MAX_ATTEMPTS_FIELD_DESCRIPTION,
    BOX_MODE_FAST_SUMMARY,
    BOX_MODE_FIELD_DESCRIPTION,
    BOX_MODE_IDENTITY_NOTE,
    BOX_MODES,
    BOX_OPTIONS_DOC,
    BOX_REFINE_FIELD_DESCRIPTION,
    BOX_VERIFY_MIN_SPAN_FIELD_DESCRIPTION,
    BOXES_NEED_LOCATABLE_HINT,
    CRITERION_NAME_MAX_CHARS as NAME_MAX_CHARS,
    DEFAULT_ANSWER_TYPE_BY_CRITERION,
    DEFAULT_BOX_MODE,
    DEFAULT_HINT,
    DEFAULT_MODE,
    DETECTOR_MIN_SCORE,
    ESCALATE_BELOW_MAX,
    ESCALATE_BELOW_MIN,
    ESCALATE_BELOW_NEEDS_ADAPTIVE,
    ESCALATE_BELOW_RESOLUTION,
    ESCALATION_CATALOG,
    ESCALATION_MODEL_ENV,
    FAST_DEFAULT_ESCALATE_BELOW,
    HITS_AGGREGATE,
    HITS_CAP,
    LABEL_KINDS,
    LLM_BOXES_FIELD_DESCRIPTION,
    LLM_MODE_FIELD_DESCRIPTION,
    LLM_BBOX_FAST_MARKS_MAX_TOKENS,
    LLM_BBOX_MARKS_MAX,
    LLM_BBOX_MAX_ATTEMPTS,
    LLM_BBOX_REFINE_MODE,
    LLM_BBOX_VERIFY_MIN_SPAN,
    LLM_BBOX_VERIFY_PARTIAL,
    MODE_ADAPTIVE_SUMMARY,
    MODE_APPLIES_TO,
    MODE_BOX_LOOP_POINTER,
    MODE_FAST_SUMMARY,
    MODE_IDENTITY_NOTE,
    MODES,
    READOUT_MODES,
    REFERENCE_BOX_ASK,
    REFERENCE_BOX_ASK_DESCRIPTION,
    REFERENCE_BOX_REFINE,
    REFERENCE_BOX_REFINE_DESCRIPTION,
    REFERENCE_BOX_TEXT,
    REFERENCE_BOX_TEXT_DESCRIPTION,
    REFERENCE_BOX_VERIFY,
    REFERENCE_BOX_VERIFY_DESCRIPTION,
    REFERENCE_BOXES_DOC,
    REFERENCE_BOXES_FIELD_DESCRIPTION,
    REFERENCE_ANSWER_WHAT,
    REFERENCE_BOXES_NEED_BOXES,
    REFERENCE_COMBINE_DEFAULT,
    REFERENCE_COMBINE_DESCRIPTION,
    REFERENCE_COMBINE_REFUSED,
    REFERENCE_COMBINE_RULES,
    REFERENCE_COMBINE_UNJUDGED_CHOICE,
    REFERENCE_COMBINE_WHY,
    REFERENCE_FIELD_DESCRIPTION,
    REFERENCE_FITS,
    REFERENCE_GUIDED_ONLY_WITH,
    REFERENCE_UNFIT_LABELS,
    REFERENCE_UNFIT_LABELS_SHOWN,
    REFERENCE_UNFIT_NONE,
    REFERENCE_UNFIT_TYPE,
    REFERENCE_MAX_PER_CRITERION,
    REFERENCE_MAX_PER_REQUEST,
    REFERENCE_OPTIONS_DOC,
    REFERENCE_OPTIONS_INTRO,
    REFERENCE_REQUIRES_MODEL,
    SCORE_HI,
    SCORE_LO,
    TEXT_ANSWER_FIELD_DESCRIPTION,
    TEXT_RATING_AGGREGATE,
    VALUE_AGGREGATE,
    LABEL_AGGREGATE_NOTE,
    LABEL_AGGREGATE,
    UNIT_NOTE,
    VERIFY_PARTIAL_FIELD_DESCRIPTION,
)
# config.ANSWER_MAX_LABELS read at call time (caps(), the `answer` block), as
# llm.answers.answer_types_payload reads it, so the three cannot disagree.
import config
from cv import get_detector
from llm import answers as llm_answers
# A module, not names: the registry is looked up at call time (tests swap it).
from llm import models as llm_models
import units
# A module, not names: `detector_client.is_configured()` reads DETECTOR_URL at
# call time, which is what lets a test point it at a stub.
from detector import client as detector_client

OcrMode = Literal["auto", "always", "never"]
RefineMode = Literal["grid", "marks"]
# How an llm criterion's model answers (options.mode), null = config.DEFAULT_MODE.
# Written out for type checkers (a Literal cannot take a variable); a test
# pins typing.get_args(Mode) == config.MODES.
Mode = Literal["reasoned", "fast", "adaptive"]
# How the box loop's calls answer (options.boxes.mode), null = config.DEFAULT_BOX_MODE —
# written out like Mode; a test pins typing.get_args(BoxMode) == config.BOX_MODES.
BoxMode = Literal["reasoned", "fast"]
# How several guided calls combine (options.reference.combine), null = the answer type's default
# (reference_combine) — written out like Mode; a test pins typing.get_args(Combine) ==
# config.REFERENCE_COMBINES.
Combine = Literal["any", "all", "mean"]

# Server caps a caller cannot exceed — NAME_MAX_CHARS is the config env knob
# under its local name (api.schemas imports it here).

AggregateRule = Literal["any", "worst", "all", "mean", "sum"]
AGGREGATE_RULES: tuple[str, ...] = ("any", "worst", "all", "mean", "sum")
AGGREGATE_LEVELS: tuple[str, ...] = ("pages", "documents")


class AggregateSplit(BaseModel):
    """``{"pages": <rule>, "documents": <rule>}`` — either may be omitted."""

    model_config = ConfigDict(extra="forbid", strict=True)

    pages: Optional[AggregateRule] = Field(
        default=None,
        description="How one document's pages collapse into its answer.",
    )
    documents: Optional[AggregateRule] = Field(
        default=None,
        description="How the documents' answers collapse into the request's.",
    )


def default_aggregate(
    type_: str, hint: Optional[str] = None, *, answer_type: Optional[str] = None,
    judged: bool = True,
) -> dict[str, str]:
    """The default rules per level (API.md § Aggregation), from the criterion type and its ANSWER type
    (``answer_type`` None = the criterion type's default,
    ``config.DEFAULT_ANSWER_TYPE_BY_CRITERION``) — and an llm rating's hint, or whether a label
    has a verdict (``judged``: ``units.has_verdict``, never the criterion's ``score``):

        llm rating, hint presence; detector     pages any    documents all
        llm rating, hint quality / auto; cv     pages worst  documents worst
        llm hits                                pages sum    documents sum
        llm label, judged                       pages worst  documents worst
        llm label choice / levels, no pass      pages mean   documents mean
        llm value                               pages any    documents any
        text hits (its default)                 pages sum    documents sum
        text rating                        pages any    documents any

    A presence question asks "is it on SOME page" of each document, and then
    wants every document to have it; a quality question wants every page good.
    The hits, label and value rows are ``config.HITS_AGGREGATE`` / ``LABEL_AGGREGATE`` /
    ``VALUE_AGGREGATE`` and the text rating's ``TEXT_RATING_AGGREGATE`` — the homes
    ``GET /answer-types`` (``llm.answers``' specs) serves too, so the two cannot drift; a hint
    is ignored off an llm rating.
    """
    answer_type = answer_type or DEFAULT_ANSWER_TYPE_BY_CRITERION[type_]
    if answer_type == "hits":
        return dict(HITS_AGGREGATE)
    if answer_type == "value":
        return dict(VALUE_AGGREGATE)
    if answer_type == "label":
        return dict(LABEL_AGGREGATE["judged" if judged else "unjudged"])
    if type_ == "text":
        return dict(TEXT_RATING_AGGREGATE)
    if type_ == "detector" or (type_ == "llm" and hint == "presence"):
        return {"pages": "any", "documents": "all"}
    return {"pages": "worst", "documents": "worst"}


class _Options(BaseModel):
    """Shared config: no unknown keys, no silent type coercion."""

    model_config = ConfigDict(extra="forbid", strict=True)

    # The criterion type these options are for: the answer type a rule must fit is read from it
    # (``units.answer_type_of``) and its accepted schema closes the refusal.
    _CRITERION_TYPE: ClassVar[str] = ""

    aggregate: Optional[Union[AggregateRule, AggregateSplit]] = Field(
        default=None, description=AGGREGATE_FIELD_DESCRIPTION,
    )

    @field_validator("aggregate", mode="before")
    @classmethod
    def _aggregate_shape(cls, value: Any) -> Any:
        """One readable sentence instead of pydantic's union-branch errors."""
        expected = (
            f"aggregate must be one of {', '.join(AGGREGATE_RULES)}, or an object "
            "{\"pages\": rule, \"documents\": rule}"
        )
        if value is None or isinstance(value, AggregateSplit):
            return value
        if isinstance(value, str):
            if value not in AGGREGATE_RULES:
                raise ValueError(f"{expected}; got {value!r}")
            return value
        if isinstance(value, dict):
            stray = sorted(k for k in value if k not in AGGREGATE_LEVELS)
            if stray:
                raise ValueError(f"{expected}; unknown level(s) {stray}")
            for level, rule in value.items():
                if rule is not None and rule not in AGGREGATE_RULES:
                    raise ValueError(f"{expected}; got {level}: {rule!r}")
            return value
        raise ValueError(f"{expected}; got {type(value).__name__}")

    @model_validator(mode="after")
    def _rules_fit_the_type(self) -> "_Options":
        """Every rule the caller gave is one its answer type combines with
        (``config.ANSWER_RULES``: ``sum`` is hits only — scores and labels do not add);
        else ``config.AGGREGATE_RULE_REFUSED``, ending with the type's accepted schema
        (``ANSWER_FIXED_RATING`` on cv / detector, which take no answer)."""
        answer = getattr(self, "answer", None)
        type_ = units.answer_type_of(self._CRITERION_TYPE, answer)
        for rule in self._given_rules().values():
            if rule not in ANSWER_RULES[type_]:
                accepted = (ANSWER_FIXED_RATING[self._CRITERION_TYPE]
                            if self._CRITERION_TYPE not in ANSWER_TYPES_BY_CRITERION
                            else llm_answers.accepts(type_, llm_answers.kind_of(answer)))
                raise ValueError(AGGREGATE_RULE_REFUSED.format(
                    rule=rule, type=type_, why=ANSWER_RULE_WHY.get(type_, ""), accepts=accepted))
        return self

    def _given_rules(self) -> dict[str, str]:
        """The levels the caller set explicitly."""
        agg = self.aggregate
        if agg is None:
            return {}
        if isinstance(agg, str):
            return {level: agg for level in AGGREGATE_LEVELS}
        return {
            level: rule
            for level, rule in (("pages", agg.pages), ("documents", agg.documents))
            if rule is not None
        }

    def resolved_aggregate(self, defaults: dict[str, str]) -> dict[str, str]:
        """``{"pages", "documents"}`` — explicit levels over the defaults."""
        return {**defaults, **self._given_rules()}

    def resolve(self, name: str) -> dict[str, Any]:  # pragma: no cover - overridden
        raise NotImplementedError

    @classmethod
    def caps(cls) -> dict[str, Any]:
        return {}


def service_refine_mode() -> str:
    """The service default for ``options.boxes.refine`` — CLASSIFIER_LLM_BBOX_REFINE_
    MODE, read as ``llm.boxes`` reads it: ``marks``, or anything else is
    ``grid``."""
    return "marks" if LLM_BBOX_REFINE_MODE == "marks" else "grid"


def _shorthand(value: Any) -> Any:
    """The ``true`` / ``false`` shorthand of an optional settings object
    (``options.boxes``, ``options.reference``): ``true`` is ``{}`` (every
    default), ``false`` is None (off) — the identity checks, so ``1`` / ``0``
    stay pydantic's type 400. Anything else goes to pydantic as sent."""
    if value is True:
        return {}
    if value is False:
        return None
    return value


def _shorthand_schema(schema: dict[str, Any]) -> None:
    """The JSON schema of a field :func:`_shorthand` reads: pydantic writes the field's own
    type (the object, or null) and cannot see the before-validator, so the served schema
    (GET /criterion-types ``options_schema``) adds the boolean — a caller checking a request
    against it is told what ``/assess`` accepts (``boxes: true`` included)."""
    schema["anyOf"] = [{"type": "boolean"}, *schema["anyOf"]]


class BoxOptions(BaseModel):
    # options.boxes — the loop's own settings. The description (its JSON schema's) is config
    # wording, set as __doc__ below.

    model_config = ConfigDict(extra="forbid", strict=True)

    mode: Optional[BoxMode] = Field(default=None, description=BOX_MODE_FIELD_DESCRIPTION)
    max_attempts: Optional[int] = Field(
        default=None, ge=1, description=BOX_MAX_ATTEMPTS_FIELD_DESCRIPTION,
    )
    refine: Optional[RefineMode] = Field(default=None, description=BOX_REFINE_FIELD_DESCRIPTION)
    verify_partial: Optional[bool] = Field(
        default=None, description=VERIFY_PARTIAL_FIELD_DESCRIPTION,
    )
    verify_min_span: Optional[float] = Field(
        default=None, ge=0.0, le=1.0, description=BOX_VERIFY_MIN_SPAN_FIELD_DESCRIPTION,
    )

    @field_validator("max_attempts")
    @classmethod
    def _cap_attempts(cls, value: Optional[int]) -> Optional[int]:
        if value is not None and value > LLM_BBOX_MAX_ATTEMPTS:
            raise ValueError(
                f"max_attempts {value} exceeds this server's cap "
                f"(CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS={LLM_BBOX_MAX_ATTEMPTS}); "
                f"send {LLM_BBOX_MAX_ATTEMPTS} or less, or omit it for the cap"
            )
        return value

    def resolve(self) -> dict[str, Any]:
        """``{mode, max_attempts, refine, verify_partial, verify_min_span}`` — each the value
        sent, else its default: ``mode`` ``DEFAULT_BOX_MODE`` (no env default), the rest
        this container's service default (read here, at resolve time)."""
        return {
            "mode": self.mode or DEFAULT_BOX_MODE,
            "max_attempts": self.max_attempts or LLM_BBOX_MAX_ATTEMPTS,
            "refine": self.refine or service_refine_mode(),
            "verify_partial": (
                LLM_BBOX_VERIFY_PARTIAL if self.verify_partial is None else self.verify_partial
            ),
            "verify_min_span": (
                LLM_BBOX_VERIFY_MIN_SPAN if self.verify_min_span is None
                else self.verify_min_span
            ),
        }


BoxOptions.__doc__ = BOX_OPTIONS_DOC


class ReferenceBoxes(BaseModel):
    # options.reference.boxes — the box loop's reference settings.
    # The description (its JSON schema's) is config wording, set as __doc__ below.

    model_config = ConfigDict(extra="forbid", strict=True)

    ask: Optional[bool] = Field(default=None, description=REFERENCE_BOX_ASK_DESCRIPTION)
    refine: Optional[bool] = Field(default=None, description=REFERENCE_BOX_REFINE_DESCRIPTION)
    verify: Optional[bool] = Field(default=None, description=REFERENCE_BOX_VERIFY_DESCRIPTION)
    text: Optional[bool] = Field(default=None, description=REFERENCE_BOX_TEXT_DESCRIPTION)

    def resolve(self) -> dict[str, Any]:
        """``{ask, refine, verify, text}`` — each the value sent, else its knob (read at
        resolve time). The same in both box modes: a fast loop is shown examples wherever a
        reasoned one is (ZT-603 phase 7b, D)."""
        def step(sent: Optional[bool], default: bool) -> bool:
            return default if sent is None else sent

        return {
            "ask": step(self.ask, REFERENCE_BOX_ASK),
            "refine": step(self.refine, REFERENCE_BOX_REFINE),
            "verify": step(self.verify, REFERENCE_BOX_VERIFY),
            "text": step(self.text, REFERENCE_BOX_TEXT),
        }


ReferenceBoxes.__doc__ = REFERENCE_BOXES_DOC


class ReferenceOptions(BaseModel):
    # The description (its JSON schema's, GET /criterion-types
    # reference.options_schema) is config wording, set as __doc__ below.

    model_config = ConfigDict(extra="forbid", strict=True)

    criterion: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=NAME_MAX_CHARS,
        description="Which reference criterion is the example, by its NAME (matched "
                    "case-insensitively). Wins over the criterion's `key`. Omitted: the "
                    "reference criteria with the criterion's `key`, else its own name — "
                    "the matching order is criterion → key → name. Named but in no "
                    "listed reference: a 400.",
    )
    # Null (unset) here, filled by resolve() with the answer type's default (reference_combine):
    # the check that a type takes the rule is on the VALUE (criteria are dumped and re-validated,
    # so a default could not be told from a sent one).
    combine: Optional[Combine] = Field(default=None, description=REFERENCE_COMBINE_DESCRIPTION)
    boxes: Optional[ReferenceBoxes] = Field(
        default=None, description=REFERENCE_BOXES_FIELD_DESCRIPTION,
    )

    def resolve(self, name: str, answer: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """``{criterion, combine}`` — shared with cv (whose answer is the rating: ``answer``
        None); ``combine`` the value sent, else ``answer``'s default (:func:`reference_combine`).
        An llm criterion's resolve adds ``boxes`` (``LLMOptions._resolved_reference``: it needs
        the loop's state)."""
        return {
            "criterion": self.criterion or name,
            "combine": self.combine or reference_combine(answer)[1],
        }


def reference_combine(answer: Optional[dict[str, Any]]) -> tuple[tuple[str, ...], str]:
    """``(the rules, the default)`` a RESOLVED answer (``llm.answers.resolve``; None = the
    rating) combines its guided calls by: ``config.REFERENCE_COMBINE_RULES`` by answer type —
    a choice without ``pass.labels`` ``REFERENCE_COMBINE_UNJUDGED_CHOICE`` (mean only: no best or
    worst label) — and the default ``REFERENCE_COMBINE_DEFAULT``, or the type's own first rule
    where it does not take that (ZT-603 phase 7b)."""
    type_ = (answer or {}).get("type", "rating")
    rules = REFERENCE_COMBINE_RULES[type_]
    if (type_ == "label" and llm_answers.kind_of(answer) == "choice"
            and not units.has_verdict("llm", {"answer": answer})):
        rules = REFERENCE_COMBINE_UNJUDGED_CHOICE
    return rules, (REFERENCE_COMBINE_DEFAULT if REFERENCE_COMBINE_DEFAULT in rules else rules[0])


ReferenceOptions.__doc__ = f"{REFERENCE_OPTIONS_INTRO}\n\n{REFERENCE_OPTIONS_DOC}."


def _reference_field() -> Any:
    return Field(default=None, description=REFERENCE_FIELD_DESCRIPTION,
                 json_schema_extra=_shorthand_schema)


def _model_field(what: str) -> Any:
    return Field(
        default=None,
        min_length=1,
        max_length=64,
        description=(
            f"Which registry model {what} — an id from GET /models. Omitted: the "
            "request's `model`, else the registry default. Unknown or unavailable "
            "is a 400."
        ),
    )


def check_model_id(value: Optional[str]) -> Optional[str]:
    """A model id a request may select (known AND available), or ValueError —
    the one check every `model` field runs, so the messages agree."""
    if value is not None:
        llm_models.get_registry().check_selectable(value)
    return value


class LLMOptions(_Options):
    """Options for ``type: "llm"`` — the vision model scores the criterion."""

    _CRITERION_TYPE: ClassVar[str] = "llm"

    # The rating's rubric — null (unset) here, filled with config.DEFAULT_HINT for a rating by
    # resolve() only: the check that a typed answer has none is on the VALUE (criteria are
    # dumped and re-validated), so a default of "auto" could not be told from a sent one.
    hint: Optional[Literal["quality", "presence", "auto"]] = Field(
        default=None,
        description=(
            "Which rubric a RATING answer applies (the 1-10 score — options.answer unset or "
            "rating). 'quality': 1-3 FAIL, 4-6 MARGINAL, 7-10 PASS. 'presence': 10 present, "
            "5 uncertain, 1 absent, with evidence-first reasoning. 'auto': the model infers the "
            "rubric from the name. Unset = 'auto' on a rating; on a hits, label or value answer "
            "any hint is a 400 (it has no rubric). See GET /hints."
        ),
    )
    # The box loop and its own settings (module docstring): true is {}, false
    # is None (_shorthands) — a BoxOptions or None everywhere downstream; its served
    # schema lists the boolean too (_shorthand_schema).
    boxes: Optional[BoxOptions] = Field(
        default=None, description=LLM_BOXES_FIELD_DESCRIPTION, json_schema_extra=_shorthand_schema,
    )
    ocr: OcrMode = Field(
        default="auto",
        description=(
            "The text layer sent with the prompt. 'auto': OCR when the page has "
            "an image and its native text is under "
            "CLASSIFIER_OCR_MIN_NATIVE_CHARS. 'always': recognise regardless. "
            "'never': native text only."
        ),
    )

    reference: Optional[ReferenceOptions] = _reference_field()

    model: Optional[str] = _model_field("scores this criterion (and runs its box loop)")

    mode: Optional[Mode] = Field(default=None, description=LLM_MODE_FIELD_DESCRIPTION)
    escalate_below: Optional[int] = Field(
        default=None,
        ge=ESCALATE_BELOW_MIN,
        le=ESCALATE_BELOW_MAX,
        description=(
            "mode 'adaptive' only (a 400 otherwise): escalate when the readout's 0-100 "
            "confidence is under this. Omitted: the model's models.yaml "
            "fast.escalate_below.<answer type>[.<label kind>] (GET /models fast.escalate_below)."
        ),
    )
    # What the model answers: null = the 1-10 rating; a rating with a pass block,
    # a hits count or a label is llm.answers' union (GET /answer-types). Filled
    # in by resolve() only. Declared before the model validators read it.
    answer: Optional[llm_answers.AnswerOptions] = Field(
        default=None, description=ANSWER_FIELD_DESCRIPTION,
    )

    @field_validator("model")
    @classmethod
    def _known_model(cls, value: Optional[str]) -> Optional[str]:
        return check_model_id(value)

    @field_validator("boxes", "reference", mode="before")
    @classmethod
    def _shorthands(cls, value: Any) -> Any:
        """``true`` → ``{}`` (every default), ``false`` → None (off)."""
        return _shorthand(value)

    @field_validator("answer", mode="before")
    @classmethod
    def _answer_shape(cls, value: Any) -> Any:
        """One readable sentence per shape problem instead of pydantic's
        union-branch errors (``llm.answers.check_shape``); the error's
        location is ``options.answer``."""
        return llm_answers.check_shape(value, criterion_type="llm")

    @field_validator("answer", mode="after")
    @classmethod
    def _answer_labels(cls, value: Any) -> Any:
        """A rating's lines in order; unique labels, and ``pass.labels`` naming
        known ones — none twice, not all (``llm.answers.check_answer``); on the
        ``answer`` field, so the location never carries the union tag
        (``options.answer.label.choice``)."""
        return llm_answers.check_answer(value, criterion_type="llm")

    @model_validator(mode="after")
    def _answer_rules(self) -> "LLMOptions":
        """A hits, label or value answer takes no rubric — ANY ``hint``, ``auto`` included, is
        refused (``config.ANSWER_HINT_REFUSED``: hint picks a rating's 1-10 rubric) — and only a
        label yesno or a value locates (``boxes``); a rating takes both, as always — on the
        VALUE (unset is null, so a dump re-validates)."""
        if not (llm_answers.is_label(self.answer) or llm_answers.is_hits(self.answer)
                or llm_answers.is_value(self.answer)):
            return self
        kind = llm_answers.kind_of(self.answer)
        what = self.answer.type if kind is None else f"{self.answer.type} {kind}"
        if self.hint is not None:
            raise ValueError(ANSWER_HINT_REFUSED.format(hint=self.hint, type=what))
        if self.boxes is not None and kind != "yesno" and not llm_answers.is_value(self.answer):
            raise ValueError(ANSWER_BOXES_REFUSED.format(type=what))
        return self

    @model_validator(mode="after")
    def _boxes_need_a_location(self) -> "LLMOptions":
        """Hint ``quality`` asks how good the page is, which has no location: the loop
        could never run on it (``llm.boxes.wants_boxes``), so a loop sent
        with it — true or a whole configuration — is refused, never silently skipped."""
        if self.boxes is not None and self.hint == "quality":
            raise ValueError(BOXES_NEED_LOCATABLE_HINT)
        return self

    @model_validator(mode="after")
    def _reference_boxes_need_boxes(self) -> "LLMOptions":
        """``options.reference.boxes`` guides the loop: without ``options.boxes`` it would do
        nothing — the one check across the two objects."""
        if (self.reference is not None and self.reference.boxes is not None
                and self.boxes is None):
            raise ValueError(REFERENCE_BOXES_NEED_BOXES)
        return self

    @model_validator(mode="after")
    def _reference_combine_fits(self) -> "LLMOptions":
        """A SENT ``reference.combine`` must be a rule the answer type combines its guided calls
        by (:func:`reference_combine`: a value has no mean, a choice without ``pass.labels`` takes
        mean only) — on the VALUE (unset is null, so a dump re-validates)."""
        if self.reference is None or self.reference.combine is None:
            return self
        answer = llm_answers.resolve(self.answer, criterion_type="llm")
        rules, _ = reference_combine(answer)
        if self.reference.combine in rules:
            return self
        what = REFERENCE_ANSWER_WHAT[answer["type"]].format(
            kind=llm_answers.kind_of(answer), format=answer.get("format"))
        raise ValueError(REFERENCE_COMBINE_REFUSED.format(
            combine=self.reference.combine, what=what, rules=", ".join(rules),
            why=REFERENCE_COMBINE_WHY["value" if answer["type"] == "value" else "choice"]))

    @model_validator(mode="after")
    def _debias_needs_a_readout(self) -> "LLMOptions":
        """``answer.debias: true`` reads the labels in both orders from two readouts: on a
        criterion that makes none (mode reasoned or unset) it would do nothing — refused on
        the VALUE (false is the default, accepted in every mode)."""
        if llm_answers.is_debiased(self.answer) and self.mode not in READOUT_MODES:
            raise ValueError(ANSWER_DEBIAS_NEEDS_READOUT.format(
                mode=self.mode or DEFAULT_MODE,
                accepts=llm_answers.accepts("label", llm_answers.kind_of(self.answer))))
        return self

    @model_validator(mode="after")
    def _escalate_below_needs_adaptive(self) -> "LLMOptions":
        """A threshold without the mode that reads it would do nothing — on
        the VALUE (criteria are dumped into payloads with every key, null
        included, and validated again)."""
        if self.escalate_below is not None and self.mode != "adaptive":
            raise ValueError(ESCALATE_BELOW_NEEDS_ADAPTIVE)
        return self

    def _resolved_reference(self, name: str, answer: dict[str, Any]) -> Optional[dict[str, Any]]:
        """``options.reference`` as it runs, or None when it was not sent (the criterion is
        not guided): ``{criterion, combine, boxes}`` — ``combine`` the resolved ``answer``'s
        default when unset (:func:`reference_combine`), ``boxes`` the full ``ReferenceBoxes``
        resolution while the loop is on (either box mode) and None while it is off."""
        if self.reference is None:
            return None
        boxes = None
        if self.boxes is not None:
            boxes = (self.reference.boxes or ReferenceBoxes()).resolve()
        return {**self.reference.resolve(name, answer), "boxes": boxes}

    def resolve(self, name: str) -> dict[str, Any]:
        """The options as they will run. The answer's canonical form comes first: whether it
        has a verdict (``units.has_verdict`` — a choice / levels without ``pass.labels`` has
        none) picks a label's default aggregate. The criterion's ``score`` plays no part.
        ``hint`` is a rating's alone: filled (``config.DEFAULT_HINT`` when unset) and carried
        first for a rating, absent for a hits, label or value answer (which refused one).
        Every fill-in happens HERE, never in the model."""
        answer = llm_answers.resolve(self.answer, criterion_type="llm")
        rating = answer["type"] == "rating"
        hint = (self.hint or DEFAULT_HINT) if rating else None
        defaults = default_aggregate(
            "llm", hint, answer_type=answer["type"],
            judged=units.has_verdict("llm", {"answer": answer}),
        )
        resolved = {
            **({"hint": hint} if rating else {}),
            # The loop as it will run — ALWAYS the full object (mode included,
            # "reasoned" when unset), each unset setting its service default —
            # or None when it is off.
            "boxes": None if self.boxes is None else self.boxes.resolve(),
            "ocr": self.ocr,
            "aggregate": self.resolved_aggregate(defaults),
        }
        resolved = _with_model(
            _with_reference(resolved, self._resolved_reference(name, answer)), self.model,
        )
        # Like `model`: present only when sent, so a criterion without them
        # resolves (and echoes options_used) exactly as it always did.
        if self.mode is not None:
            resolved = {**resolved, "mode": self.mode}
        if self.escalate_below is not None:
            resolved = {**resolved, "escalate_below": self.escalate_below}
        # ALWAYS, last: the canonical form, every default filled in — the
        # bands that judged the criterion are part of what ran; a VALID input
        # (options_used is validated again by from_job's rebuild and by the round trip).
        return {**resolved, "answer": answer}

    @classmethod
    def caps(cls) -> dict[str, Any]:
        return {"max_attempts": LLM_BBOX_MAX_ATTEMPTS, "answer_labels": config.ANSWER_MAX_LABELS}


class TextOptions(_Options):
    """Options for ``type: "text"`` — deterministic search of the text layer."""

    _CRITERION_TYPE: ClassVar[str] = "text"

    pattern: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=MAX_PATTERN_CHARS,
        description=(
            "What to search for. Defaults to the criterion's name. Literal text "
            "for contains/exact/fuzzy; a Python regular expression for regex."
        ),
    )
    match: Literal["contains", "exact", "regex", "fuzzy"] = Field(
        default="contains",
        description=(
            "'contains': substring anywhere. 'exact': whole word / whole line. "
            "'regex': re.search. 'fuzzy': best sliding-window similarity — the "
            "mode for OCR'd text."
        ),
    )
    case_sensitive: bool = Field(default=False, description="Match case-sensitively.")
    fuzzy_threshold: float = Field(
        default=0.85,
        ge=0.0,
        le=1.0,
        description=(
            "Similarity a fuzzy window must reach to count as a hit. Below it "
            "the criterion scores 1-6 by how close it got."
        ),
    )
    ocr: OcrMode = Field(
        default="auto",
        description=(
            "The text layer searched. 'auto': OCR when the page has an image "
            "and its native text is under CLASSIFIER_OCR_MIN_NATIVE_CHARS. "
            "'always': recognise regardless. 'never': native text only."
        ),
    )

    scope: Literal["page", "document"] = Field(
        default="page",
        description=(
            "'page': one search per page (per item), aggregated. 'document': one "
            "search over each document's pages joined in page order with a single "
            "space, so a phrase broken across a page break still matches; hits map "
            "back to the page they landed on, and only the documents level of "
            "aggregate applies."
        ),
    )

    # What the search is judged in: null = hits (its matches against pass.min 1); hits with a
    # pass block, or rating (how close its best match comes, 1-10). A label is a 400.
    # Filled in by resolve() only.
    answer: Optional[llm_answers.TextAnswerOptions] = Field(
        default=None, description=TEXT_ANSWER_FIELD_DESCRIPTION,
    )

    @field_validator("answer", mode="before")
    @classmethod
    def _answer_shape(cls, value: Any) -> Any:
        """One readable sentence per shape problem (``llm.answers.check_shape`` on a text
        criterion: hits or rating; label is ``config.TEXT_ANSWER_TYPE_REFUSED``)."""
        return llm_answers.check_shape(value, criterion_type="text")

    @field_validator("answer", mode="after")
    @classmethod
    def _answer_lines(cls, value: Any) -> Any:
        """A rating's lines in order (``llm.answers.check_answer``)."""
        return llm_answers.check_answer(value, criterion_type="text")

    def resolve(self, name: str) -> dict[str, Any]:
        """The options as they will run (a text answer — hits or rating — always has a
        verdict). ``answer`` is ALWAYS there, last."""
        defaults = default_aggregate("text", answer_type=llm_answers.type_of(self.answer, "text"))
        return {
            "pattern": self.pattern or name,
            "match": self.match,
            "case_sensitive": self.case_sensitive,
            "fuzzy_threshold": self.fuzzy_threshold,
            "ocr": self.ocr,
            "scope": self.scope,
            "aggregate": self.resolved_aggregate(defaults),
            "answer": llm_answers.resolve(self.answer, criterion_type="text"),
        }

    @classmethod
    def caps(cls) -> dict[str, Any]:
        return {"pattern_max_chars": MAX_PATTERN_CHARS, "hits_max": HITS_CAP}


class CVOptions(_Options):
    """Options for ``type: "cv"`` — a registered OpenCV detector by name."""

    _CRITERION_TYPE: ClassVar[str] = "cv"

    fallback: Optional[Literal["detector", "llm"]] = Field(
        default=None,
        description=(
            "What answers when no OpenCV detector matches the name (see GET "
            "/cv-detectors). 'detector': the open-vocabulary detector service, "
            "scored from its boxes; 'llm': the vision model with the default "
            "llm options. Omitted: 'detector' when DETECTOR_URL is configured "
            "on this container, else 'llm'."
        ),
    )

    reference: Optional[ReferenceOptions] = _reference_field()

    model: Optional[str] = _model_field(
        "answers this criterion when the llm fallback does (only then — a 400 otherwise)"
    )

    @field_validator("model")
    @classmethod
    def _known_model(cls, value: Optional[str]) -> Optional[str]:
        return check_model_id(value)

    @field_validator("reference", mode="before")
    @classmethod
    def _shorthands(cls, value: Any) -> Any:
        """``true`` → ``{}`` (guided, the defaults), ``false`` → None (not guided). The
        loop's reference settings (``reference.boxes``) never reach here:
        ``api.schemas.CriterionInput`` refuses them on cv (``config.BOX_OPTION_ON_CV``)."""
        return _shorthand(value)

    def resolve(self, name: str) -> dict[str, Any]:
        default = "detector" if detector_client.is_configured() else "llm"
        resolved = {
            "fallback": self.fallback or default,
            "aggregate": self.resolved_aggregate(default_aggregate("cv")),
        }
        reference = None if self.reference is None else self.reference.resolve(name)
        return _with_model(_with_reference(resolved, reference), self.model)


class DetectorOptions(_Options):
    """Options for ``type: "detector"`` — the open-vocabulary detector."""

    _CRITERION_TYPE: ClassVar[str] = "detector"

    threshold: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Confidence floor, sent as the detector's threshold AND the line a "
            "box must clear to count as evidence. Defaults to DETECTOR_MIN_SCORE."
        ),
    )

    def resolve(self, name: str) -> dict[str, Any]:
        return {
            "threshold": DETECTOR_MIN_SCORE if self.threshold is None else self.threshold,
            "aggregate": self.resolved_aggregate(default_aggregate("detector")),
        }


def _with_reference(
    resolved: dict[str, Any], reference: Optional[dict[str, Any]]
) -> dict[str, Any]:
    """``resolved`` plus the RESOLVED ``reference`` — only when the caller sent one, i.e.
    exactly when the criterion is guided (a criterion without it is not, and its
    ``options_used`` has no ``reference``)."""
    if reference is None:
        return resolved
    return {**resolved, "reference": reference}


def _with_model(resolved: dict[str, Any], model: Optional[str]) -> dict[str, Any]:
    """``resolved`` plus ``model`` — only when the caller sent one, so a
    criterion without it resolves (and echoes) exactly as it always did. The
    model the criterion actually ran on is ``detail.model`` on its result."""
    if model is None:
        return resolved
    return {**resolved, "model": model}


# The resolved keys that say HOW a question is answered, not what it is —
# never part of a criterion's identity (``identity``).
_NOT_IDENTITY = frozenset({"model", "mode", "escalate_below"})


def identity(resolved: dict[str, Any], type_: str) -> dict[str, Any]:
    """Resolved options with ``model``, ``mode`` and ``escalate_below``
    dropped — a criterion's IDENTITY — and ``answer`` too when it equals the
    criterion type ``type_``'s null resolution (``llm.answers.resolve(None, …)``:
    the default bands = unset; a custom pass block is part of the identity).
    ``type_`` is required: llm's and text's null answers differ.

    Which model answers a question, whether it reasons first or reads one
    token, and when an adaptive readout escalates, do not change the
    question: two criteria that differ only in ``options.model`` /
    ``options.mode`` / ``options.escalate_below`` are the same criterion — so
    an explicit ``mode: "reasoned"`` equals unset, and a reference saved
    under one model guides the criterion under any other
    (``references.resolve``, ``api.references``). A non-default answer IS part of
    the question, compared in its RESOLVED canonical form
    (``llm.answers.resolve``): ``" PG&E"`` = ``"PG&E"``, a string label =
    ``{label, means: null}``, yesno's explicit default ``pass`` = unset, and
    ``pass.labels`` in label order whatever order it was sent in
    (``config.ANSWER_IDENTITY_NOTE``).

    So is the resolved box loop, ``boxes`` — every setting, ``mode`` included
    (unset = ``"reasoned"``, ``config.BOX_MODE_IDENTITY_NOTE``): a reference
    holding a criterion under one box mode does not answer it under the other —
    and ``reference`` (its ``boxes`` included) when it was sent."""
    out = {k: v for k, v in resolved.items() if k not in _NOT_IDENTITY}
    if ("answer" in out and type_ in ANSWER_TYPES_BY_CRITERION
            and out["answer"] == llm_answers.resolve(None, criterion_type=type_)):
        del out["answer"]
    return out


def box_loop_settings(resolved: dict[str, Any]) -> dict[str, Any]:
    """What the box loop runs with for one criterion, from its RESOLVED llm
    options — keyed by the keywords that take them:

        box_mode, max_attempts, refine_mode,           llm.boxes.locate_criterion
        verify_partial, verify_min_span                (options.boxes)
        guide_ask, guide_refine, guide_verify          (reference.boxes)
        reference_text                                 JobReferences.box_examples
                                                       (``with_text``; reference.boxes.text)

    The loop's own settings come from ``resolved["boxes"]``; its reference
    settings from ``resolved["reference"]["boxes"]`` when ``reference`` was sent
    (the criterion is guided), else from ``ReferenceBoxes().resolve()`` —
    the service defaults, through the same ``resolve()``, so the two can never
    disagree. ``resolve()`` already put the default under every key the caller
    left unset. A resolved dict whose
    ``boxes`` is null — the loop off — is a ``ValueError``: the caller checks
    ``opts["boxes"]`` first. The one reader of the loop's settings: called by
    ``analysis.llm_eval`` once the loop's gate has passed."""
    boxes = resolved.get("boxes")
    if boxes is None:
        raise ValueError("box_loop_settings: the loop is off (options.boxes is null)")
    reference = resolved.get("reference")
    steps = reference["boxes"] if reference is not None else ReferenceBoxes().resolve()
    return {
        "box_mode": boxes["mode"],
        "max_attempts": boxes["max_attempts"],
        "refine_mode": boxes["refine"],
        "verify_partial": bool(boxes["verify_partial"]),
        "verify_min_span": float(boxes["verify_min_span"]),
        "guide_ask": bool(steps["ask"]),
        "guide_refine": bool(steps["refine"]),
        "guide_verify": bool(steps["verify"]),
        "reference_text": bool(steps["text"]),
    }


# The message a reference on a criterion the model does not answer gets.
NOT_GUIDED = (
    "references guide the vision model; this criterion is not answered by it"
)


def answered_by_llm(type_: str, name: str, resolved: dict[str, Any]) -> bool:
    """Whether a registry model answers the criterion (so its model rules
    apply): ``llm``, or a ``cv`` name with no OpenCV detector whose fallback
    resolves to the llm."""
    if type_ == "llm":
        return True
    if type_ == "cv":
        return get_detector(name) is None and resolved.get("fallback") == "llm"
    return False


def is_fast(type_: str, resolved: dict[str, Any]) -> bool:
    """Whether an llm criterion answers by the one-token readout alone
    (``options.mode: "fast"``)."""
    return type_ == "llm" and resolved.get("mode") == "fast"


def is_adaptive(type_: str, resolved: dict[str, Any]) -> bool:
    """Whether an llm criterion answers by the readout and, when unsure, the
    escalation model's reasoned call (``options.mode: "adaptive"``)."""
    return type_ == "llm" and resolved.get("mode") == "adaptive"


def reads_out(type_: str, resolved: dict[str, Any]) -> bool:
    """Whether an llm criterion starts with the one-token readout
    (``config.READOUT_MODES``: fast, adaptive) — so its model needs a
    ``fast:`` block."""
    return type_ == "llm" and resolved.get("mode") in READOUT_MODES


def reports_answer(type_: str, resolved: dict[str, Any]) -> bool:
    """Whether a criterion's answer is reported as ``detail.answer`` — a model answered a hits
    count, a label or a value (``llm.answers.reports_answer``, ``config.ANSWER_DETAIL_TYPES``)
    rather than the 1-10 rating."""
    return type_ in ANSWER_CRITERION_TYPES and llm_answers.reports_answer(type_, resolved.get("answer"))


def guided_by_references(type_: str, name: str, resolved: dict[str, Any]) -> bool:
    """Whether references can guide the criterion: the model answers it
    (:func:`answered_by_llm`) — every mode (reasoned, fast, adaptive's readout and its
    escalation) and every answer type (ZT-603 phase 7b); a cv name an OpenCV detector or the
    detector service answers, a text or a detector criterion cannot be. Which stored examples
    fit it is ``references.model.fit`` (the same answer type and kind, a choice / levels' label
    set, a value's format)."""
    return answered_by_llm(type_, name, resolved)


def answer_of(type_: str, resolved: dict[str, Any]) -> dict[str, Any]:
    """A criterion's RESOLVED answer (``llm.answers.resolve``'s canonical form) from its resolved
    options: llm / text carry it (``options_used.answer``); a cv / detector criterion is judged in
    the fixed rating — its resolution (a cv name's llm fallback answers a rating too)."""
    answer = resolved.get("answer")
    if answer is not None:
        return answer
    return llm_answers.resolve(None, criterion_type="llm")


def stored_answer(entry_input: dict[str, Any]) -> dict[str, Any]:
    """A stored criterion's RESOLVED answer — a reference record entry's ``input`` (the criterion
    as validated): its ``options.answer`` resolved for its criterion type, the fixed rating for a
    cv / detector one. Resolved alone (``llm.answers.resolve``), never the whole criterion: a
    stored ``options.model`` the registry no longer has must not hide an example's answer.

    Raises:
        ValueError: The stored answer does not validate any more (pydantic's error).
    """
    type_ = entry_input.get("type") or "llm"
    raw = (entry_input.get("options") or {}).get("answer")
    if type_ not in ANSWER_CRITERION_TYPES:
        return llm_answers.resolve(None, criterion_type="llm")
    return llm_answers.resolve(raw, criterion_type=type_)


def answer_what(answer: dict[str, Any]) -> str:
    """What a resolved answer is, in a caller's words (``config.REFERENCE_ANSWER_WHAT``): "a
    rating", "a hits count", "a label choice", "a number value"."""
    return REFERENCE_ANSWER_WHAT[answer["type"]].format(
        kind=llm_answers.kind_of(answer), format=answer.get("format"))


def example_verdict(answer: dict[str, Any], expected_answer: dict[str, Any],
                    stored: Optional[str] = None) -> Optional[str]:
    """An example's verdict RE-JUDGED under the pass block of the criterion it guides — the
    RESOLVED ``answer`` it fits (:func:`answer_unfit`) — from its stored ``expected_answer``
    (``expected.answer``), per answer type: a rating's score under ``answer.pass``
    (``units.judge_rating``), a hits count against ``pass.min`` (``units.judge_hits_llm``) — a
    CENSORED count ("5 or more", a lower bound) PASS at or above it and None below it (the
    true count may be on either side: no verdict under that line) —, a label in
    ``pass.labels`` by ``llm.answers.label_key`` (PASS) or not (FAIL) — None when the
    criterion has no verdict (a choice / levels without ``pass.labels``) —, a value found (PASS)
    or not (FAIL). A rating score that is not a number keeps ``stored`` (the stored verdict). The
    one re-judging rule: every verdict an example SHOWS — a caption, a pairing side, the box
    loop's selection, an ``auto`` catalogue line — is this one."""
    type_ = answer["type"]
    if type_ == "rating":
        score = expected_answer.get("score")
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            return stored
        return units.judge_rating(score, units.rating_pass("llm", {"answer": answer}))
    if type_ == "hits":
        verdict = units.judge_hits_llm(expected_answer["count"], answer["pass"])[1]
        return None if verdict == "FAIL" and expected_answer.get("censored") else verdict
    if type_ == "value":
        return units.judge_value(bool(expected_answer.get("found")))[1]
    pass_labels = llm_answers.pass_of(answer)
    if not pass_labels:
        return None
    inside = {llm_answers.label_key(label) for label in pass_labels}
    return "PASS" if llm_answers.label_key(expected_answer["label"]) in inside else "FAIL"


def rejudged_expected(answer: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    """An example's ``expected`` as it is SHOWN to a criterion answering the RESOLVED ``answer``
    (one it fits): its verdict re-judged (:func:`example_verdict`) and — a hits, label or value
    answer, whose score only mirrors its verdict — its score derived again from that verdict
    (``SCORE_HI`` PASS, ``SCORE_LO`` FAIL, null without one), so the pair never contradicts
    itself; a rating keeps its stored score (its own answer). Idempotent: what the submit's plan
    (``references.resolve``) and the worker's guide (``analysis.references.rejudged``) both
    apply."""
    verdict = example_verdict(answer, expected.get("answer") or {}, expected.get("verdict"))
    out = {**expected, "verdict": verdict}
    if answer["type"] != "rating":
        out["score"] = None if verdict is None else (SCORE_HI if verdict == "PASS" else SCORE_LO)
    return out


def answer_unfit(ours: dict[str, Any], theirs: dict[str, Any]) -> Optional[str]:
    """Why an example whose stored answer is ``theirs`` does NOT fit a criterion answering
    ``ours`` (both resolved) — None when it fits (ZT-603 phase 7b, the user's rule): the same
    answer type and kind (a rating never guides a typed criterion, nor the reverse; a yesno never
    a choice), a choice / levels the same label SET by ``llm.answers.label_key`` (order, meanings
    and ``pass.labels`` may differ), a value the same ``format``. The sentences are
    ``config.REFERENCE_UNFIT_TYPE`` / ``REFERENCE_UNFIT_LABELS``."""
    same = (ours["type"] == theirs["type"]
            and llm_answers.kind_of(ours) == llm_answers.kind_of(theirs)
            and ours.get("format") == theirs.get("format"))
    if not same:
        return REFERENCE_UNFIT_TYPE.format(theirs=answer_what(theirs), ours=answer_what(ours))
    if llm_answers.kind_of(ours) in ("choice", "levels"):
        keys_ours, keys_theirs = llm_answers.label_set(ours), llm_answers.label_set(theirs)
        if keys_ours != keys_theirs:

            def own(answer: dict[str, Any], other: frozenset[str]) -> str:
                labels = [item["label"] for item in llm_answers.labels_of(answer)
                          if llm_answers.label_key(item["label"]) not in other]
                shown = ", ".join(repr(label) for label in labels[:REFERENCE_UNFIT_LABELS_SHOWN])
                more = f", … ({len(labels)})" if len(labels) > REFERENCE_UNFIT_LABELS_SHOWN else ""
                return shown + more if labels else REFERENCE_UNFIT_NONE

            return REFERENCE_UNFIT_LABELS.format(theirs=own(theirs, keys_ours),
                                                 ours=own(ours, keys_theirs))
    return None


OPTIONS_MODELS: dict[str, type[_Options]] = {
    "llm": LLMOptions,
    "text": TextOptions,
    "cv": CVOptions,
    "detector": DetectorOptions,
}


def _mode_block() -> dict[str, Any]:
    """``GET /criterion-types`` ``mode``: options.mode's values and default,
    that it is per criterion, where ``fast`` (and adaptive's readout) may run
    on THIS container, what ``adaptive`` escalates to (``escalation``: the
    registry's escalation model, ``CLASSIFIER_ESCALATION_MODEL``) and how its
    threshold resolves (``escalate_below``)."""
    registry = llm_models.get_registry()
    escalation = registry.escalation
    return {
        "applies_to": MODE_APPLIES_TO,
        "values": list(MODES),
        "default": DEFAULT_MODE,
        "request_level": False,
        # Where "fast" — and adaptive's readout — may run on THIS container:
        # the available entries with a models.yaml `fast` block (GET /models
        # supports.fast).
        "fast_models": registry.fast_ids(),
        "fast": MODE_FAST_SUMMARY,
        "adaptive": MODE_ADAPTIVE_SUMMARY,
        # Where an adaptive criterion escalates on THIS container (GET
        # /models escalation has its host and whether it is authenticated).
        "escalation": {
            "id": escalation.id,
            "available": escalation.available,
            "env": ESCALATION_MODEL_ENV,
            "catalog": ESCALATION_CATALOG,
        },
        "escalate_below": {
            "minimum": ESCALATE_BELOW_MIN,
            "maximum": ESCALATE_BELOW_MAX,
            "default": FAST_DEFAULT_ESCALATE_BELOW,
            "resolution": ESCALATE_BELOW_RESOLUTION,
        },
        "identity": MODE_IDENTITY_NOTE,
        # The box loop's own mode is options.boxes.mode (box_loop.mode).
        "box_loop": MODE_BOX_LOOP_POINTER,
    }


def criterion_types() -> dict[str, Any]:
    """The ``GET /criterion-types`` payload: schema, defaults, caps per type."""
    types: dict[str, Any] = {}
    for type_, model in OPTIONS_MODELS.items():
        types[type_] = {
            "options_schema": model.model_json_schema(),
            # Defaults as the evaluator would resolve them for a criterion
            # named "<name>" — `pattern` shows the name it defaults to.
            "defaults": model().resolve("<name>"),
            "caps": model.caps(),
        }
    return {
        "shared_fields": {
            "name": f"string, 1-{NAME_MAX_CHARS} characters, unique in the request",
            "key": f"optional string, 1-{NAME_MAX_CHARS} characters (stripped): matches "
                   "reference examples only (see `reference.match`), never shown to the "
                   "model; may repeat in a request, unique within one reference",
            "type": "llm | text | cv | detector (default llm)",
            "weight": "number > 0 (default 1)",
            "depends_on": "name of another criterion that must PASS first — one with its own "
                          "verdict (score: false is fine; a choice / levels without pass.labels "
                          "has none)",
            "score": "bool (default true); false = leave the criterion out of the overall "
                     "weighted score and verdict — its own answer, score, verdict and unit are "
                     "reported as with true",
        },
        # options.aggregate is on every type; this is what the rules mean and
        # what an omitted level resolves to. `defaults` in each type above is
        # the same table for a criterion with that type's default options.
        "aggregate": {
            "levels": {
                "pages": "one document's pages (items) → that document's answer",
                "documents": "the documents' answers → the request's answer",
            },
            "rules": {
                "any": AGGREGATE_RULE_ANY,
                "worst": AGGREGATE_RULE_WORST,
                "all": "alias of worst",
                "mean": AGGREGATE_RULE_MEAN,
                "sum": AGGREGATE_RULE_SUM,
            },
            "defaults": {
                "llm (hint presence)": default_aggregate("llm", "presence"),
                "llm (hint quality / auto)": default_aggregate("llm", "quality"),
                "llm (hits)": default_aggregate("llm", answer_type="hits"),
                "llm (label, judged)": default_aggregate("llm", answer_type="label", judged=True),
                "llm (label choice / levels, no pass.labels)": default_aggregate(
                    "llm", answer_type="label", judged=False),
                "llm (value)": default_aggregate("llm", answer_type="value"),
                "cv": default_aggregate("cv"),
                "detector": default_aggregate("detector"),
                "text": default_aggregate("text"),
                "text (rating)": default_aggregate("text", answer_type="rating"),
            },
            "excluded": "skipped and errored items are left out of an aggregate; any "
                        "errored item makes the criterion incomplete",
            "text_scope_document": "a text criterion with options.scope 'document' is "
                                   "one unit per document, so only the documents rule applies",
            # How the rules read a label answer (options.answer {type: label}).
            "label_answers": LABEL_AGGREGATE_NOTE,
        },
        "types": types,
        # options.reference: on llm criteria and cv names that fall back to
        # the llm only. The live caps and knobs of THIS container.
        "reference": {
            "options_schema": ReferenceOptions.model_json_schema(),
            # `{}` resolved for an llm criterion with the loop on (its `boxes` the
            # service defaults; null with the loop off, absent on cv).
            "defaults": {**ReferenceOptions().resolve("<name>"),
                         "boxes": ReferenceBoxes().resolve()},
            "applies_to": "llm criteria, and cv criteria answered by the llm fallback",
            # Which criteria the references guide: only those with the block.
            "guided": REFERENCE_GUIDED_ONLY_WITH,
            "requires": "a `references` list on the request",
            # The one matching order (references.resolve.match_target).
            "match": "options.reference.criterion (a reference criterion NAME), else the "
                     "criterion's `key` (the reference criteria with that key — a keyed "
                     "criterion never falls back to its name), else its own `name`; "
                     "case-insensitive, usable reference criteria only. The same order for "
                     "explicit ids, the `auto` pool and each item's `auto` pick",
            "caps": {
                "max_per_request": REFERENCE_MAX_PER_REQUEST,
                "max_per_criterion": REFERENCE_MAX_PER_CRITERION,
            },
            # Images per prompt is a property of the MODEL now: GET /models
            # max_images_per_prompt / supports.references.
            "requires_model": REFERENCE_REQUIRES_MODEL,
            # Which stored examples guide which criterion, and how each answer type combines
            # its guided calls (options.reference.combine; null = the type's default).
            "fits": REFERENCE_FITS,
            "combine": {
                "rules": {t: list(rules) for t, rules in REFERENCE_COMBINE_RULES.items()},
                "label_choice_without_pass_labels": list(REFERENCE_COMBINE_UNJUDGED_CHOICE),
                "default": REFERENCE_COMBINE_DEFAULT,
            },
        },
        # The bounding-box loop's per-criterion settings (llm criteria with
        # options.boxes, true or an object; its reference settings in
        # options.reference.boxes). Unset = this container's service default.
        "box_loop": {
            "applies_to": BOX_LOOP_APPLIES_TO,
            "options": dict(BOX_LOOP_OPTION_SUMMARIES),
            "options_schema": BoxOptions.model_json_schema(),
            "precedence": BOX_LOOP_PRECEDENCE,
            # The env-var defaults, by path; boxes.mode has none (unset is
            # box_loop.mode.default on every container).
            "service_defaults": {
                "boxes.max_attempts": LLM_BBOX_MAX_ATTEMPTS,
                "boxes.refine": service_refine_mode(),
                "boxes.verify_partial": LLM_BBOX_VERIFY_PARTIAL,
                "boxes.verify_min_span": LLM_BBOX_VERIFY_MIN_SPAN,
                "reference.boxes": ReferenceBoxes().resolve(),
            },
            # options.boxes.mode: its values, default, where "fast" may run on
            # THIS container (Registry.box_fast_ids: a models.yaml `fast` block
            # and vision), what it does, and that it is identity.
            "mode": {
                "values": list(BOX_MODES),
                "default": DEFAULT_BOX_MODE,
                "fast_models": llm_models.get_registry().box_fast_ids(),
                "fast": BOX_MODE_FAST_SUMMARY,
                "identity": BOX_MODE_IDENTITY_NOTE,
            },
            # The fast marks answer's token ceiling
            # (CLASSIFIER_LLM_BBOX_FAST_MARKS_MAX_TOKENS).
            "fast_marks_max_tokens": LLM_BBOX_FAST_MARKS_MAX_TOKENS,
            # Service-wide on purpose: a window with more text lines than this
            # (in the marks tier it reached) refines on the grid instead.
            "marks_max": LLM_BBOX_MARKS_MAX,
            "score": BOX_LOOP_SCORE,
        },
        # options.model on llm criteria (and a cv criterion's llm fallback);
        # the request-level `model` sets the default for the job.
        "model": {
            "applies_to": "llm criteria, and cv criteria answered by the llm fallback",
            "precedence": "options.model, then the request's `model`, then the registry default",
            "default": llm_models.get_registry().default_id,
            "models": llm_models.get_registry().ids(),
            "catalog": "GET /models",
            "identity": "options.model is not part of a criterion's identity: references "
                        "match across models",
        },
        # options.mode on llm criteria — per criterion only.
        "mode": _mode_block(),
        # options.answer: which answer types each criterion type takes (its
        # default first), a pointer to GET /answer-types, THIS container's caps
        # (CLASSIFIER_ANSWER_MAX_LABELS, CLASSIFIER_HITS_CAP).
        "answer": {
            "applies_to": ANSWER_APPLIES_TO,
            "defaults": dict(DEFAULT_ANSWER_TYPE_BY_CRITERION),
            "types": {t: list(types) for t, types in ANSWER_TYPES_BY_CRITERION.items()},
            "kinds": list(LABEL_KINDS),
            "rules": {t: list(rules) for t, rules in ANSWER_RULES.items()},
            "catalog": ANSWER_CATALOG,
            "max_labels": config.ANSWER_MAX_LABELS,
            "hits_max": HITS_CAP,
            "identity": ANSWER_IDENTITY_NOTE,
            # What detail.unit / aggregate.units report (GET /answer-types serves it too).
            "unit": UNIT_NOTE,
        },
        "detector_configured": detector_client.is_configured(),
    }
