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
``ResultSpec``, the three fields every type has (``METRIC_FIELD``,
``VALUE_FIELD``, ``AGGREGATE_FIELD``), the aggregate block — the registry, and
the helpers that read it. It defines no type's shape itself.

Two keys are common to every type, so a consumer can read the headline number
without knowing which type ran:

    metric   the name of the headline number
    value    that number

``metric_from`` says where it lives: a detail key (``text``: ``count``,
``detector``: ``best_score``), a ``cv`` measurement, or the ``llm`` score —
which is why a ``score: false`` llm criterion has ``value: null``
(``clear_judgement``).

**Aggregation** (``analysis.aggregate``) keeps the shape and adds one block,
``detail.aggregate`` (``AGGREGATE_BLOCK``), instead of replacing ``detail``:

    any / worst  the chosen member's detail, whole
    mean         only the type's STABLE keys (the ones that mean the same on
                 every member — the pattern searched, the thresholds used) plus
                 ``value`` = the mean of the members' values; per-member keys
                 (measurements, snippets, what text was sent) are in ``items[]``
    sum          (text) the full match record, counts added

Under EVERY rule a REBUILT key (a field declared with ``rebuild=``, today the
llm ``escalations`` tally and a typed ``answer``) is then rebuilt from all the
counted members' values by its declared combiner — never one member's value
— and is kept under ``mean`` too. The combiner is handed a
``RebuildContext`` (the normalised rule, the level, the criterion's resolved
options and whether it is judged) when the aggregator has one: a typed
answer's combination depends on all four. A single member passes through
with no aggregate block.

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


# The JSON kinds a field may declare. Each is a JSON Schema type: the
# `detail` schemas in classifier.schemas.json are generated from these
# declarations (common.apidocs.generate.from_result_spec), so a kind outside
# this set is refused where it is declared rather than at generation.
KINDS = frozenset({"number", "integer", "string", "boolean", "array", "object"})


@dataclass(frozen=True)
class RebuildContext:
    """What a rebuilt key's combiner may need beside the values: how the
    level combined its members, and the criterion they belong to."""

    rule: str          # normalised: any | worst | mean | sum ("all" → "worst")
    level: str         # pages | documents
    options: dict      # the criterion's resolved options
    judged: bool       # the criterion's `score`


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
        missing = {"metric", "value", "aggregate"} - set(self.fields)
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


# The three fields every type declares (ResultSpec refuses one without them).
METRIC_FIELD = FieldSpec("Name of the headline number", "string", stable=True)
VALUE_FIELD = FieldSpec(
    "The headline number (the mean of the members' values under `mean`)", "number"
)
AGGREGATE_FIELD = FieldSpec(
    "How several members were combined — see `aggregate_detail`", "object",
    when="the criterion ran on more than one item or document",
)

# `detail.reference` — what the request's references did for one llm-answered
# unit. Declared once here and listed in the llm type's spec only: a cv
# criterion answered by the llm fallback returns the llm shape anyway, and no
# other type is guided. NOT stable (each member has its own examples and
# calls), so under `mean` it is kept only in `items[]`.
REFERENCE_FIELD = FieldSpec(
    "What the request's references did for this unit: `{applied, mode, combine, "
    "examples: [{reference_id, criterion, expected, polarity, region, call}], "
    "calls: [{call, images, score, verdict, confidence, verdict_probability, reason, "
    "chosen, error}], "
    "position: null | {status, iou, center_offset, min_iou, max_offset, "
    "reference_id, capped_from}, note}`",
    "object",
    when="the request listed `references` (applied: false when no example matched)",
)

# The keys `detail.reference` always carries, for the tests and for callers.
REFERENCE_DETAIL_KEYS: tuple[str, ...] = (
    "applied", "mode", "combine", "examples", "calls", "position", "note",
)

AGGREGATE_BLOCK: dict[str, str] = {
    "rule": "any | worst | all | mean | sum — the rule that combined the members",
    "level": "pages (one document's items) | documents (the request's documents)",
    "from": "the member whose detail this is: the chosen one (any / worst / all — a typed "
            "answer's picked member, under `score: false` too), or the first under "
            "`score: false` (every other rule); null under a scored mean or sum",
    "values": "each member's value, by member label (`item n` / `document n`)",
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


def clear_judgement(detail: Any, method: Optional[str]) -> Any:
    """For ``score: false``: drop ``value`` when the metric IS the judgement
    (llm) — and the llm's measured ``confidence`` block with it (its stated
    number, verdict probability and score distribution are the judgement
    too), and, under ``options.mode: "adaptive"``, ``escalation.signal`` and
    the readout's ``escalation.fast`` score / verdict / confidence (the
    judgement that escalated; the rest of the block — whether, why, to which
    model — stays).

    A TYPED answer (``detail.answer``, a dict) reports its label, not a
    judgement: its ``value`` is nulled as above, ``escalation.fast``'s
    score / verdict too (already null), but ``escalation.signal`` and
    ``escalation.fast.confidence`` / ``label`` stay — unjudged they are the
    label's probability — and ``detail.answer`` is kept whole (its
    ``pass_probability`` is already null)."""
    spec = spec_for(method)
    if isinstance(detail, dict) and spec is not None and spec.metric_from == "score":
        typed = isinstance(detail.get("answer"), dict)
        cleared = {**detail, "value": None}
        if "confidence" in cleared:
            cleared["confidence"] = None
        escalation = cleared.get("escalation")
        if isinstance(escalation, dict):
            escalation = {**escalation} if typed else {**escalation, "signal": None}
            if isinstance(escalation.get("fast"), dict):
                cleared_fast = {"score": None, "verdict": None}
                if not typed:
                    cleared_fast["confidence"] = None
                escalation["fast"] = {**escalation["fast"], **cleared_fast}
            cleared["escalation"] = escalation
        return cleared
    return detail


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
                 key's combiner (a typed ``answer`` needs it).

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
