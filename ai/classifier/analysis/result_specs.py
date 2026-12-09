"""What an aggregate's ``detail`` keeps and rebuilds, and the llm type's ``detail.reference``.

The declarations themselves are ``results.specification`` (``FieldSpec``, ``ResultSpec``, the
four fields every type has, the aggregate block) and their registry ``results.registry``
(``@result_spec``, ``spec_for``) — results/README.md says how a shape is declared. This module
holds :data:`REFERENCE_FIELD` / :data:`REFERENCE_DETAIL_KEYS` (``detail.reference``, listed in
the llm type's spec only) and the helpers the aggregator reads a declaration with:
:func:`member_value`, :func:`rebuilt_keys` and :func:`aggregated_detail`.

**Aggregation** (``analysis.aggregate``) keeps the shape and adds one block,
``detail.aggregate`` (``results.specification.AGGREGATE_BLOCK``), instead of replacing
``detail``:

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
level's result unit — ``units.combining.combine``, its rule's formula — and its pass
block, the member any / worst kept); every aggregate path passes one. A single member
passes through with no aggregate block. The block lists each counted
member's ``value`` and its unit as handed up (``units.detail.handed_up``: its
``detail.unit``, and a member that is itself a level its own members' units,
nested), so every unit of every level stays in the result (ZT-603 phase 3b).

Process flow position: imported by ``analysis.aggregate`` (:func:`aggregated_detail`,
:func:`member_value`) and ``analysis.llm_eval`` (:data:`REFERENCE_FIELD`). It imports no
evaluator, and its lookup (``results.registry.spec_for``) reads only what the evaluators
registered; ``api.criterion_specs.specs()`` imports all four.
"""

from __future__ import annotations

from typing import Any, Optional

from results import registry as results_registry
from results.specification import FieldSpec, RebuildContext, ResultSpec
from scoring.settings import SCORE_HI, SCORE_LO
from units import detail as units_detail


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


# ---------------------------------------------------------------------------
# Helpers the producers and consumers share
# ---------------------------------------------------------------------------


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
        "units": {label: units_detail.handed_up(d) for label, d in members},
    }
    spec = results_registry.spec_for(method)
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
