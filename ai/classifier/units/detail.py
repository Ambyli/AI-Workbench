"""``detail.unit``: the ONE place a unit is reported (ZT-603 phase 3b).

:data:`UNIT_DETAIL` declares ``detail.unit`` per answer type (a :class:`UnitField` per key — the
generated ``$defs.unit_detail``; ``GET /answer-types`` serves it as ``result.unit``);
:func:`report` writes it — a unit's point, its own distribution and bands, a level's rule and its
result only; :func:`report_for` reports a criterion's unit or level from its resolved options,
through :func:`reporting` (the pass block, a label's labels and pass indexes, the text
options);
:func:`handed_up` is a member's unit as its level hands it up (``detail.aggregate.units``, nested),
so a stored result keeps what a corrected formula would need; :func:`attach` is the one writer of
a unit's ``detail.unit``.

Read by the scheduler (:func:`attach`, :func:`reporting`), the aggregator (:func:`reporting`),
``results.specification`` and ``analysis.llm_eval`` (:func:`report_for`),
``analysis.result_specs`` (:func:`handed_up`) and ``llm.answers`` (:data:`UNIT_DETAIL`, served
by ``GET /answer-types``). Imports the standard library, ``common.exactness``,
``scoring.banding``, ``vocabulary.taxonomy`` and the rest of ``units`` only.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Any, Mapping, Optional, Sequence

from common import exactness

from scoring import banding
from units import answering
from units.distribution import Dist, _index_probs
from units.judging import bands
from units.rounding import _outward, as_number
from units.settings import DETAIL_FLOAT_DECIMALS, FUZZY_CREDIT_FLOOR, LABEL_PASS_ABOVE
from units.unit import Unit
from vocabulary.taxonomy import ANSWER_TYPES_BY_CRITERION


@dataclass(frozen=True)
class UnitField:
    """One key of ``detail.unit``: its JSON kind, what it holds, whether it may be null, and —
    ``when`` — the condition under which it is present (None: always; the generated schema
    requires exactly the keys without one)."""

    kind: str
    description: str
    nullable: bool = False
    when: Optional[str] = None


_A_UNIT = "a unit (an aggregate level reports its rule's result only)"
# A guided hits answer combined by any / all keeps a call tagged with the rule, so it too reports
# the rule's result only; a guided mean POOLS its calls into one answer (rule C) — a unit.
_A_HITS_UNIT = ("a unit — a guided mean's pool included (an aggregate level, and a guided hits "
                "answer combined by any / all, reports its rule's result only)")
_A_LEVEL = "an aggregate level"
# A guided hits, label or value answer combined by options.reference.combine any / all keeps the
# picked call — the type's own aggregate formula — so it carries the rule as a level's unit does,
# on an item too. A guided MEAN pools its calls into one answer judged as one is (the user's rule
# C, units.pooling.pool_readouts / pool_stated): a unit, untagged — as a guided rating's unit
# always is.
_A_LEVEL_OR_GUIDED = ("an aggregate level, or a guided hits / label / value answer (detail.reference "
                      "applied) combined by options.reference.combine any / all, an item's unit "
                      "included")
_HANDED_UP = "a level handed up to the next one (an entry of detail.aggregate.units)"
_A_TEXT = "a text criterion's unit or level"
_BUCKETS = ("the bucket list [{lo, hi, p}], lo ascending — lo == hi a point, hi null 'lo or more', else "
            "an interval holding the mass somewhere inside — the unit's own, every bucket kept")
_BANDS = ("P(each verdict) under the criterion's pass block, read from the unit's own distribution; "
          "'unsettled' is the mass of buckets that straddle a line, never guessed.")
_RULE = ("The level's rule (any, worst — all is its alias —, mean, sum): any / worst kept a member, "
         "whose unit is in detail.aggregate.units; mean averaged the members' points, sum added them.")
_GUIDED_RULE = (" A guided answer's rule is options.reference.combine's any / worst (all reads "
                "as worst): its calls' own units are in detail.reference.calls[].unit (an "
                "adaptive escalation's in detail.reference.escalation_calls[].unit). A guided "
                "mean pools its calls into ONE answer judged as one is (units.pooling.pool_readouts / "
                "pool_stated): its unit carries no rule.")
_UNITS = ("This level's members' units, by member label, each as its level handed it up (nested the "
          "same way) — every member's own data, for a formula to be computed again.")

# detail.unit, declared per answer type (its ``type`` picks the shape — the generated
# ``$defs.unit_detail`` is a union on it); keys in the order :func:`report` /
# :func:`handed_up` write them. GET /answer-types serves it as ``result.unit``.
UNIT_DETAIL: dict[str, dict[str, UnitField]] = {
    "rating": {
        "type": UnitField("string", "rating."),
        "point": UnitField("number", "The score the verdict was judged from, unrounded (stored on its "
                           "verdict's side of each line of the criterion's pass block): a unit's own, the "
                           "kept member's, or a mean's."),
        "distribution": UnitField("array", "P(score): " + _BUCKETS + "; one point when nothing was "
                                  "measured (a stated answer, a cv / detector score).", when=_A_UNIT),
        "bands": UnitField("object", _BANDS + " PASS, MARGINAL (absent when the block has no "
                           "MARGINAL band), FAIL, unsettled.", when=_A_UNIT),
        "rule": UnitField("string", _RULE, when=_A_LEVEL),
        "units": UnitField("object", _UNITS, when=_HANDED_UP),
    },
    "hits": {
        "type": UnitField("string", "hits."),
        "point": UnitField("number", "The count the verdict was judged from: a unit's own, the kept "
                           "member's, a mean's (may be fractional, stored on its side of pass.min) or a "
                           "sum's."),
        "censored": UnitField("boolean", "The point is a lower bound ('9 or more'); a mean's / sum's when "
                              "any member's is."),
        "best_ratio": UnitField("number", "text: the best match's similarity ratio (0-1; a literal or "
                                "regex match 1 or 0), the rubric's second input beside the count — a "
                                "level's the kept member's (any / worst) or the members' highest (mean / "
                                "sum); stored on its side of fuzzy_threshold and of the near-miss floor.",
                                when=_A_TEXT),
        "distribution": UnitField("array", "P(count): " + _BUCKETS + "; one point for a text search or "
                                  "a stated count.", when=_A_HITS_UNIT),
        "bands": UnitField("object", _BANDS + " llm: PASS, FAIL, unsettled — P(count >= pass.min); "
                           "text: PASS, MARGINAL, FAIL, one-hot on the rubric's verdict.",
                           when=_A_HITS_UNIT),
        "rule": UnitField("string", _RULE + _GUIDED_RULE, when=_A_LEVEL_OR_GUIDED),
        "units": UnitField("object", _UNITS, when=_HANDED_UP),
    },
    "label": {
        "type": UnitField("string", "label."),
        "kind": UnitField("string", "yesno, choice or levels."),
        "point": UnitField("string", "The label the verdict was judged from (the most probable label "
                           "on the verdict's side; without a verdict — a choice / levels without "
                           "pass.labels — the most probable)."),
        "distribution": UnitField("object", "P(label), {label: p} in label order: the unit's own (one-hot "
                                  "for a stated answer); at a level, what its rule read — the kept "
                                  "member's own (any / worst), the members' mixture (mean)."),
        "bands": UnitField("object", _BANDS + f" PASS, FAIL — P(pass), which PASSes over {LABEL_PASS_ABOVE} "
                           "(rounded first): a unit's own, the kept member's (any / worst), the "
                           "mixture's (mean). Null for a choice / levels without pass.labels (no "
                           "verdict).", nullable=True),
        "rule": UnitField("string", _RULE + " A label mean mixed the members' distributions."
                          + _GUIDED_RULE, when=_A_LEVEL_OR_GUIDED),
        "units": UnitField("object", _UNITS, when=_HANDED_UP),
    },
    # A value's unit is its own answer, nothing measured: no distribution and no bands (found is
    # the verdict); a level keeps a member whole (any / worst / all — no mean, no sum).
    "value": {
        "type": UnitField("string", "value."),
        "format": UnitField("string", "text, number or date (options.answer.format)."),
        "value": UnitField("string_or_number", "The value read, as detail.answer.value stores it "
                           "(text: a string; number: a JSON number in plain notation; date: "
                           "YYYY-MM-DD); null when it is not on the page: a unit's own, or the kept "
                           "member's.", nullable=True),
        "found": UnitField("boolean", "Whether the value was on the page — the verdict (PASS when "
                           "found, FAIL when not): a unit's own, or the kept member's (any: the "
                           "first member that found it; worst / all: the first that did not)."),
        "rule": UnitField("string", "The level's rule (any, worst — all is its alias): it kept a "
                          "member, whose unit is in detail.aggregate.units." + _GUIDED_RULE,
                          when=_A_LEVEL_OR_GUIDED),
        "units": UnitField("object", _UNITS, when=_HANDED_UP),
    },
}


def _report_buckets(dist: Dist, lines: Sequence[Fraction]) -> list[dict]:
    out = []
    for b in dist:
        if b.hi == b.lo:
            lo = hi = as_number(b.lo, lines)
        else:
            lo, hi = _outward(b.lo, False), (None if b.hi is None else _outward(b.hi, True))
        out.append({"lo": lo, "hi": hi, "p": round(b.p, DETAIL_FLOAT_DECIMALS)})
    return out


def _ratio_lines(options: Optional[Mapping[str, Any]]) -> list:
    """The lines a text hits unit's best ratio is stored on the side of: the near-miss floor and
    a fuzzy search's threshold (where the rubric's branch changes)."""
    if not options or options.get("match") != "fuzzy":
        return []
    return [FUZZY_CREDIT_FLOOR, options["fuzzy_threshold"]]


def report(unit: Unit, block: Optional[Mapping[str, Any]], *, labels: Optional[Sequence[str]] = None,
           options: Optional[Mapping[str, Any]] = None) -> dict:
    """``detail.unit`` (:data:`UNIT_DETAIL`): ``{type, kind?, point, censored?, best_ratio?,
    distribution?, bands?, rule?}`` — a unit: its point, its own distribution (every bucket,
    numbers rounded on their verdict's side of each line) and :func:`bands`; a level: its rule's
    point and the rule (a label level also the distribution and P(pass) its rule read — the kept
    member's own, or the mixture's). A text hits unit or level also its ``best_ratio``, the
    rubric's second input, so its verdict can be read again from the report alone. A value unit
    or level: its format, the value and whether it was found (its verdict's one input)."""
    lines = _lines(unit.type, block)
    out: dict[str, Any] = {"type": unit.type}
    if unit.type == "value":
        out["format"] = unit.format
        out["value"] = unit.point
        out["found"] = bool(unit.found)
    elif unit.type == "label":
        out["kind"] = unit.kind
        out["point"] = labels[unit.point] if labels is not None else unit.point
        probs = _index_probs(unit.dist)
        keys = range(len(labels)) if labels is not None else sorted(probs)
        out["distribution"] = {(labels[i] if labels is not None else str(i)): round(probs.get(i, 0.0),
                                                                                   DETAIL_FLOAT_DECIMALS)
                               for i in keys}
        out["bands"] = bands(unit, block, options=options)
    else:
        out["point"] = as_number(unit.point, lines)
        if unit.type == "hits":
            out["censored"] = bool(unit.censored)
            if unit.best_ratio is not None:
                out["best_ratio"] = as_number(unit.best_ratio, _ratio_lines(options))
        if unit.rule is None:
            out["distribution"] = _report_buckets(unit.dist, lines)
            got = bands(unit, block, options=options)
            out["bands"] = None if got is None else {k: round(float(v), DETAIL_FLOAT_DECIMALS)
                                                     for k, v in got.items()}
    if unit.rule is not None:
        out["rule"] = unit.rule
    return out


def report_for(unit: Optional[Unit], criterion_type: str,
               resolved_options: Optional[Mapping]) -> Optional[dict]:
    """``detail.unit`` for a criterion's unit or level (:func:`report` with what
    :func:`reporting` reads off its resolved options), or None for no unit."""
    if unit is None:
        return None
    how = reporting(criterion_type, resolved_options)
    return report(unit, how["block"], labels=how["labels"], options=how["options"])


def handed_up(detail: Any) -> Optional[dict]:
    """A member's unit as its level hands it up (an entry of ``detail.aggregate.units``): the
    member's ``detail.unit`` unchanged and — a member that is itself a level (a document
    aggregated over its pages) — its own members' units under ``units``, nested the same way,
    so every unit of every level reaches the result. None for a member with no unit."""
    if not isinstance(detail, Mapping) or detail.get("unit") is None:
        return None
    unit = dict(detail["unit"])
    block = detail.get("aggregate")
    if "rule" in unit and isinstance(block, Mapping) and isinstance(block.get("units"), Mapping):
        unit["units"] = dict(block["units"])
    return unit


def attach(outcome: Any, block: Optional[Mapping[str, Any]], *, labels: Optional[Sequence[str]] = None,
           options: Optional[Mapping[str, Any]] = None) -> Any:
    """The ONE writer of a unit's ``detail.unit`` (the scheduler, on every ``ok`` unit — which
    always carries its unit, the scheduler's guard): ``report(outcome.unit, …)``, or null when
    the outcome has no unit. Returns the outcome with the key set (``dataclasses.replace``)."""
    detail = dict(outcome.detail) if isinstance(outcome.detail, Mapping) else {}
    unit = getattr(outcome, "unit", None)
    detail["unit"] = None if unit is None else report(unit, block, labels=labels, options=options)
    return replace(outcome, detail=detail)


def reporting(criterion_type: str, resolved_options: Optional[Mapping]) -> dict:
    """What reporting and combining a criterion's units needs, from its RESOLVED options:
    ``{"block", "labels", "options", "pass_indexes"}`` — the pass block
    (``units.answering.pass_block``; None without a verdict), a label answer's labels (None
    otherwise), the text options a text hits verdict reads (``units.judging.judge_hits_text``;
    None off text) and a label's pass indexes."""
    resolved_options = resolved_options or {}
    answer = resolved_options.get("answer") if criterion_type in ANSWER_TYPES_BY_CRITERION else None
    block = answering.pass_block(criterion_type, resolved_options)
    return {
        "block": block,
        "labels": answering.labels_of(answer),
        "options": dict(resolved_options) if criterion_type == "text" else None,
        "pass_indexes": answering.pass_indexes(answer, block),
    }


def _lines(unit_type: str, block: Optional[Mapping]) -> list[Fraction]:
    if block is None:
        return []
    if unit_type == "rating":
        return banding.rating_lines(block)
    if unit_type == "hits":
        return [exactness.exact(block["min"])]
    return []
