"""What a criterion's ``detail`` contains — the declarations and their registry.

**The standard.** A result shape is declared NEXT TO THE CODE THAT PRODUCES IT
and registers itself under the key its consumers look it up by:

    cv detectors   ``@describes(DetectorSpec(...))`` on each detector function
                   (``cv.result``); the detector REGISTRY is the lookup;
                   served by ``GET /cv-detectors``
    criterion      ``@result_spec(ResultSpec(...))`` on each evaluator's
    types          ``evaluate`` (``analysis.llm_eval`` / ``text_eval`` /
                   ``detector_eval`` / ``cv_eval``); registered HERE by type
                   name, the key the aggregator, the scheduler and
                   ``GET /criterion-types`` start from (a result's ``method``)

Every declaration has a test that runs the real producer and compares:
``unit-tests/classifier/test_result_specs.py`` for the types,
``test_cv_measurements.py`` for the detectors.

This module holds what the declarations share — ``FieldSpec``,
``ResultSpec``, the four fields every type has (``METRIC_FIELD``,
``VALUE_FIELD``, ``AGGREGATE_FIELD``, ``UNIT_FIELD`` — ``detail.unit``, the unit
the verdict was judged from: ZT-603 phase 3b), the aggregate block — the
registry, and the helpers that read it. It defines no type's shape itself.

Two keys are common to every type, so a consumer can read the headline number
without knowing which type ran:

    metric   the name of the headline number
    value    that number

``metric_from`` says where it lives: a detail key (``text``: ``count``,
``detector``: ``best_score``), a ``cv`` measurement, or the ``llm`` score (a
choice / levels without ``pass.labels`` has no score, so its ``value`` is
null).

**Aggregation** (``analysis.aggregate``) keeps the shape and adds one block,
``detail.aggregate`` (``AGGREGATE_BLOCK``), instead of replacing ``detail``:

    any / worst  the chosen member's detail, whole
    mean         only the type's STABLE keys (the ones that mean the same on
                 every member — the pattern searched, the thresholds used) plus
                 ``value`` = the mean of the members' values; per-member keys
                 (measurements, snippets, what text was sent) are in ``items[]``
    mean / sum   (text hits) the full match record, counts combined

Under EVERY rule a REBUILT key (a field declared with ``rebuild=``: every
type's ``unit``, the llm ``escalations`` tally and an llm hits / label
``answer``) is then rebuilt from all the counted members' values by its
declared combiner — never one member's value — and is kept under ``mean``
too. The combiner is handed a ``RebuildContext`` (the normalised rule, the
level, the criterion's resolved options, whether its answer has a verdict, the
level's result unit — ``units.combine``, its rule's formula — and its pass
block, the member any / worst kept); every aggregate path passes one. A single member
passes through with no aggregate block. The block lists each counted
member's ``value`` and its unit as handed up (``units.handed_up``: its
``detail.unit``, and a member that is itself a level its own members' units,
nested), so every unit of every level stays in the result (ZT-603 phase 3b).

Process flow position: imported by the evaluators (to declare), by
``analysis.aggregate`` and ``analysis.scheduler`` (to look up), and by
``api.introspection`` for ``GET /criterion-types``. It imports no evaluator at
module level — they import it — so the lookups load them on first use
(``specs()``).
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any, Callable, Optional

from config import SCORE_HI, SCORE_LO
import units
from units import Unit


# The JSON kinds a field may declare. Each is a JSON Schema type (string_or_number: either of
# the two — a value answer's value, a string or a JSON number by its format): the `detail`
# schemas in classifier.schemas.json are generated from these declarations
# (common.apidocs.generate.from_result_spec, its KIND_TYPES), so a kind outside this set is
# refused where it is declared rather than at generation.
KINDS = frozenset({"number", "integer", "string", "boolean", "array", "object", "string_or_number"})


@dataclass(frozen=True)
class RebuildContext:
    """What a rebuilt key's combiner may need beside the values: how the
    level combined its members, and the criterion they belong to."""

    rule: str          # normalised: any | worst | mean | sum ("all" → "worst")
    level: str         # pages | documents
    options: dict      # the criterion's resolved options
    # Whether the criterion's answer has a verdict (CriterionInput.has_verdict — never its
    # `score`): false only for a choice / levels without pass.labels.
    judged: bool
    # The level's result unit (units.combine — its rule's formula) and the criterion's pass
    # block (None without a verdict) — `detail.unit`'s combiner reports it, and an llm hits /
    # label `answer` is rebuilt with it.
    unit: Optional[Unit] = None
    pass_block: Optional[dict] = None
    # any / worst: the index (among the counted members) of the member the level kept.
    chosen: Optional[int] = None
    # The criterion's type (llm / text / cv / detector): how its unit is reported.
    criterion_type: Optional[str] = None


@dataclass(frozen=True)
class FieldSpec:
    """One ``detail`` key."""

    description: str
    kind: str                       # JSON kind, one of KINDS
    # Same MEANING on every member → kept under `mean`, with the FIRST member's
    # value (values may differ: `image_sent` across mixed documents, an
    # adaptive criterion's `model` / `mode` — each unit's is in items[]).
    stable: bool = False
    when: Optional[str] = None      # present only in this case; None = always present
    nullable: bool = False          # the value may be null (the description says when)
    # A key every aggregate REBUILDS from all its counted members' values, under
    # every rule (any / worst / all / mean / sum): `rebuild(values, context)`
    # is the aggregate's value, so it is never one member's
    # (`aggregated_detail`), and it is kept under `mean`. Served as
    # `rebuilt: true`. `context` is the level's RebuildContext, or None where
    # the caller has none (a combiner that needs it refuses None). A unit's
    # value is its own; it must be one the combiner can take back in, so the
    # levels nest (the documents level combines the per-document values).
    rebuild: Optional[Callable[[list[Any], Optional[RebuildContext]], Any]] = None
    # A `$defs` name the generated schema references for this key's value
    # (common.apidocs.generate.field_schema) instead of an open object — a
    # nested shape declared on its own. Not served by as_dict().
    ref: Optional[str] = None

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown kind {self.kind!r}; expected one of {sorted(KINDS)}")
        if self.stable and self.rebuild is not None:
            raise ValueError("a field is stable (the first member's value) or rebuilt "
                             "(from every member), not both")


@dataclass(frozen=True)
class ResultSpec:
    type: str
    metric: str
    metric_from: str                # "detail" | "measurements" | "score"
    fields: dict[str, FieldSpec]
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        missing = {"metric", "value", "aggregate", "unit"} - set(self.fields)
        if missing:
            raise ValueError(f"{self.type}: every type declares {sorted(missing)}")
        if self.metric_from == "detail" and self.metric not in self.fields:
            raise ValueError(f"{self.type}: metric {self.metric!r} is not a declared field")

    def required(self) -> set[str]:
        return {k for k, f in self.fields.items() if f.when is None}

    def stable(self) -> set[str]:
        return {k for k, f in self.fields.items() if f.stable}

    def rebuilt(self) -> set[str]:
        return {k for k, f in self.fields.items() if f.rebuild is not None}

    def as_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "metric_from": self.metric_from,
            "fields": {
                key: {
                    "kind": f.kind,
                    "description": f.description,
                    **({"when": f.when} if f.when else {}),
                    **({"stable": True} if f.stable else {}),
                    **({"rebuilt": True} if f.rebuild is not None else {}),
                    **({"nullable": True} if f.nullable else {}),
                }
                for key, f in self.fields.items()
            },
            "notes": list(self.notes),
        }


# The four fields every type declares (ResultSpec refuses one without them).
METRIC_FIELD = FieldSpec("Name of the headline number", "string", stable=True)
VALUE_FIELD = FieldSpec(
    "The headline number: under a `mean` of a rating, the mean of the members' values; "
    "under a hits `mean` / `sum`, the combined count; under any / worst / all, the chosen "
    "member's", "number"
)
AGGREGATE_FIELD = FieldSpec(
    "How several members were combined — see `aggregate_detail`", "object",
    when="the criterion ran on more than one item or document",
)


def combine_unit(values: list[Any], context: Optional[RebuildContext]) -> Optional[dict]:
    """``detail.unit`` of an aggregate — the ``rebuild`` of :data:`UNIT_FIELD`: the level's
    result unit (``context.unit``, its rule's formula) reported (``units.report_for``) — the
    members' own units are the aggregate block's ``units``.

    Raises:
        ValueError: No ``context`` — every aggregate path passes one.
    """
    if context is None:
        raise ValueError("detail.unit is rebuilt from its level's context (the result unit)")
    if context.criterion_type is None:
        raise ValueError("detail.unit is reported with its criterion's type (RebuildContext.criterion_type)")
    return units.report_for(context.unit, context.criterion_type, context.options)


# `detail.unit` — declared once here (units.UNIT_DETAIL holds its keys per answer type; the
# generated `$defs.unit_detail` is the union on `type`), listed on every type. A unit's comes
# from its Outcome.unit (units.attach, in the scheduler); an aggregate's is REBUILT from the
# level's result unit (combine_unit).
UNIT_FIELD = FieldSpec(
    "The unit the verdict was judged from — `{type, kind?, point, censored?, distribution?, "
    "bands?, rule?}` (`$defs.unit_detail`; GET /answer-types `result.unit`). A unit: its point, its "
    "own distribution and P(each verdict) under the criterion's pass block (a guided `mean`'s "
    "pool of its calls is one answer's unit). An aggregate level: "
    "its rule and that rule's result — a rating / hits point (a label level also the distribution "
    "and P(pass) its rule read: the kept member's own, or the mixture); every member's unit is in "
    "`aggregate.units`. `score: false` changes none of it.",
    "object", rebuild=combine_unit, ref="unit_detail",
)

# `detail.reference` — what the request's references did for one llm-answered
# unit (every answer type, every mode — ZT-603 phase 7b). Declared once here and
# listed in the llm type's spec only: a cv criterion answered by the llm fallback
# returns the llm shape anyway, and no other type is guided. NOT stable (each
# member has its own examples and calls), so under `mean` it is kept only in
# `items[]`.
REFERENCE_FIELD = FieldSpec(
    "What the request's references did for this unit: `{applied, mode, combine, "
    "examples: [{reference_id, criterion, expected: {answer, score, verdict}, polarity, "
    "region, call}], calls, note, calibration}` plus `escalation_calls` when an adaptive "
    "criterion's escalation ran guided. Each example's expected answer is in its type's own "
    "fields (`answer`), its verdict re-judged under this criterion's pass block (`polarity` "
    "pass | marginal | fail | unjudged — a label without a verdict, or a censored count "
    "below pass.min, which rides in a call of its own; a hits, label or value example's "
    "`score` follows that "
    f"verdict — {SCORE_HI} PASS, {SCORE_LO} FAIL, null without one —, a rating's is its stored "
    "score). `calls` — "
    "one row per example group's call (a reasoned call, or a fast criterion's readout — a "
    "debiased label's two orders and a hits number path's continuations are one row; every "
    "model call is in GET /jobs/{id}/usage): a rating's `{call, images, score, verdict, confidence, "
    "verdict_probability, reason, chosen, error}`; a hits, label or value answer's `{call, "
    "images, score, verdict, confidence, reason, answer, unit, chosen, error}` (`answer` / "
    "`unit` the call's own detail.answer / detail.unit); `escalation_calls` the same rows on the "
    "escalation model plus `examples` (indexes into `examples`). `combine` the rule the calls "
    "combined by (any / all the answer type's own aggregate formula, the chosen call kept whole; "
    "a `mean` POOLS the calls into one answer judged as one is — readouts their averaged "
    "distribution read as one readout, reasoned calls each one's confidence as support for its "
    "own verdict band, the most supported band winning with its calls' mean score / count); "
    "`note` "
    "why nothing applied, the "
    "examples skipped because they do not fit, failed calls; `calibration` 'unguided' when the "
    "answer's confidence came through a calibration fitted on unguided answers (a readout's "
    "fast.calibration leaf, a reasoned answer's confidence.calibration headline), else null",
    "object",
    when="the criterion has options.reference in a request listing `references` (applied: "
         "false when no example matched)",
)

# The keys `detail.reference` always carries, for the tests and for callers (an adaptive
# criterion whose escalation ran guided adds `escalation_calls`).
REFERENCE_DETAIL_KEYS: tuple[str, ...] = (
    "applied", "mode", "combine", "examples", "calls", "note", "calibration",
)

AGGREGATE_BLOCK: dict[str, str] = {
    "rule": "any | worst | all | mean | sum — the rule that combined the members",
    "level": "pages (one document's items) | documents (the request's documents)",
    "from": "the member whose detail this is: the chosen one (any / worst / all), or the first "
            "under a mean of a label without a verdict (a choice / levels without pass.labels); "
            "null under a mean of a rating or of a label with a verdict, an llm hits mean / sum, "
            "and a text hits mean / sum",
    "values": "each member's value, by member label (`item n` / `document n`)",
    "units": "each counted member's unit, by member label, as it was handed up: its detail.unit "
             "unchanged and — a member that is itself a level (a document over its pages) — its own "
             "members' under `units`, nested — every unit of every level, for a formula to be "
             "computed again",
}


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------

_REGISTRY: dict[str, ResultSpec] = {}

# The modules that declare a type. Imported on first lookup, so a caller that
# reaches for a spec before anything imported the evaluators still gets all
# four — and a new type's module only has to be listed here once.
_DECLARING_MODULES = (
    "analysis.llm_eval",
    "analysis.text_eval",
    "analysis.detector_eval",
    "analysis.cv_eval",
)
_loaded = False


def register(spec: ResultSpec) -> ResultSpec:
    """Register ``spec`` under its type. The same object twice is fine; a
    DIFFERENT spec for a type already registered is a bug."""
    existing = _REGISTRY.get(spec.type)
    if existing is not None and existing is not spec:
        raise ValueError(f"a result spec for {spec.type!r} is already registered")
    _REGISTRY[spec.type] = spec
    return spec


def result_spec(spec: ResultSpec) -> Callable[[Callable], Callable]:
    """Declare the ``detail`` shape an evaluator produces, beside it.

    Registers ``spec`` under ``spec.type`` and attaches it as ``fn.result_spec``;
    returns the function unchanged.
    """
    register(spec)

    def attach(fn: Callable) -> Callable:
        fn.result_spec = spec  # type: ignore[attr-defined]
        return fn

    return attach


def specs() -> dict[str, ResultSpec]:
    """Every registered type's spec, loading the declaring modules once."""
    global _loaded
    if not _loaded:
        for module in _DECLARING_MODULES:
            importlib.import_module(module)
        _loaded = True
    return dict(_REGISTRY)


def spec_for(method: Optional[str]) -> Optional[ResultSpec]:
    """The result spec for the path that answered (``Outcome.method``)."""
    if not method:
        return None
    return _REGISTRY.get(method) or specs().get(method)


# ---------------------------------------------------------------------------
# Helpers the producers and consumers share
# ---------------------------------------------------------------------------


def with_metric(detail: dict, method: str, value: Any) -> dict:
    """``detail`` with the type's ``metric`` / ``value`` added, first."""
    spec = spec_for(method)
    if spec is None:
        raise KeyError(f"no result spec registered for {method!r}")
    rest = {k: v for k, v in detail.items() if k not in ("metric", "value")}
    return {"metric": spec.metric, "value": value, **rest}


def member_value(detail: Any) -> Any:
    return detail.get("value") if isinstance(detail, dict) else None


def rebuilt_keys(
    spec: Optional[ResultSpec], members: list[tuple[str, Any]],
    context: Optional[RebuildContext] = None,
) -> dict:
    """Each rebuilt key (``FieldSpec.rebuild``) that some counted member
    carries, rebuilt from ALL their values (``rebuild(values, context)``);
    ``{}`` for a type without one, and for a key no member carries (its
    ``when`` did not hold)."""
    if spec is None:
        return {}
    out: dict[str, Any] = {}
    for key, f in spec.fields.items():
        if f.rebuild is None:
            continue
        values = [d[key] for _, d in members if isinstance(d, dict) and key in d]
        if values:
            out[key] = f.rebuild(values, context)
    return out


def aggregated_detail(
    *,
    method: Optional[str],
    rule: str,
    level: str,
    members: list[tuple[str, Any]],
    chosen: Optional[tuple[str, Any]] = None,
    base: Optional[dict] = None,
    value: Any = None,
    context: Optional[RebuildContext] = None,
) -> Optional[dict]:
    """The ``detail`` of an aggregate.

    Args:
        method:  The members' method (they share one; the first is used).
        rule:    The rule as sent (``all`` stays ``all``).
        level:   "pages" | "documents".
        members: ``[(label, detail), ...]`` of the members that were counted.
        chosen:  ``(label, detail)`` for any / worst — that detail is kept whole,
                 its rebuilt keys excepted.
        base:    A complete detail to use instead (sum builds its own record).
        value:   The aggregated value, for mean and sum.
        context: The level's :class:`RebuildContext`, handed to each rebuilt
                 key's combiner (``unit`` and a hits / label ``answer`` need it).

    Whatever the rule, the type's rebuilt keys (:func:`rebuilt_keys`) are
    rebuilt from every member and replace the chosen / base / first
    member's — in place, so the key order is the member's.
    """
    values = {label: member_value(d) for label, d in members}
    block = {
        "rule": rule,
        "level": level,
        "from": chosen[0] if chosen else None,
        "values": values,
        "units": {label: units.handed_up(d) for label, d in members},
    }
    spec = spec_for(method)
    rebuilt = rebuilt_keys(spec, members, context)
    if chosen is not None:
        source = chosen[1]
        if not isinstance(source, dict):
            return {"aggregate": block}
        return {**source, **rebuilt, "aggregate": block}
    if base is not None:
        return {**base, **rebuilt, "aggregate": block}

    # mean: only what means the same on every member, plus the mean value
    # and the rebuilt keys.
    first = next((d for _, d in members if isinstance(d, dict)), None)
    if first is None or spec is None:
        return {"value": value, "aggregate": block}
    kept = {k: v for k, v in first.items() if k in spec.stable()}
    return {**kept, "metric": first.get("metric", spec.metric), "value": value, **rebuilt,
            "aggregate": block}
