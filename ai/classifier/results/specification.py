"""Declaring a detail: KINDS, FieldSpec, ResultSpec, RebuildContext (what a rebuild combiner
receives), with_metric, and the fields every type declares (METRIC_FIELD, VALUE_FIELD, UNIT_FIELD +
combine_unit, AGGREGATE_FIELD / AGGREGATE_BLOCK).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from common.apidocs.generate import KIND_TYPES

from results import registry as results_registry
from units import detail as units_detail
from units.unit import Unit

# The JSON kinds a field may declare: the keys of common.apidocs.generate.KIND_TYPES, each a JSON
# Schema type (string_or_number: either of the two — a value answer's value, a string or a JSON
# number by its format). The `detail` schemas in classifier.schemas.json are generated from these
# declarations (common.apidocs.generate.from_result_spec), so a kind outside this set is refused
# where it is declared rather than at generation.
KINDS = frozenset(KIND_TYPES)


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
    # The level's result unit (units.combining.combine — its rule's formula) and the
    # criterion's pass block (None without a verdict) — `detail.unit`'s combiner reports it,
    # and an llm hits / label `answer` is rebuilt with it.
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
    result unit (``context.unit``, its rule's formula) reported (``units.detail.report_for``) — the
    members' own units are the aggregate block's ``units``.

    Raises:
        ValueError: No ``context`` — every aggregate path passes one.
    """
    if context is None:
        raise ValueError("detail.unit is rebuilt from its level's context (the result unit)")
    if context.criterion_type is None:
        raise ValueError("detail.unit is reported with its criterion's type (RebuildContext.criterion_type)")
    return units_detail.report_for(context.unit, context.criterion_type, context.options)


# `detail.unit` — declared once here (units.detail.UNIT_DETAIL holds its keys per answer type; the
# generated `$defs.unit_detail` is the union on `type`), listed on every type. A unit's comes
# from its Outcome.unit (units.detail.attach, in the scheduler); an aggregate's is REBUILT from the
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


def with_metric(detail: dict, method: str, value: Any) -> dict:
    """``detail`` with the type's ``metric`` / ``value`` added, first."""
    spec = results_registry.spec_for(method)
    if spec is None:
        raise KeyError(f"no result spec registered for {method!r}")
    rest = {k: v for k, v in detail.items() if k not in ("metric", "value")}
    return {"metric": spec.metric, "value": value, **rest}
