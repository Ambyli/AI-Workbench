"""The weighted overall score, and whether it is complete."""

from __future__ import annotations

from typing import TYPE_CHECKING

from common import exactness

from results.evaluation import Outcome
from scoring import banding
from scoring.settings import DEFAULT_RATING_PASS
from service.log import logger
from units import answering, rounding
from units import judging as units_judging
from weighting.wording import WEIGHTED_SCORE_FORMULA

if TYPE_CHECKING:
    from api.schemas import CriterionInput


def _criterion_score(c: CriterionInput, o: Outcome):
    """A counted criterion's exact score — its unit's point for a rating (the unrounded mean,
    the clamped cv score), else its stored score (a hits / label 10 / 1, a text near miss)."""
    unit = o.unit
    if unit is not None and unit.type == "rating":
        return exactness.exact(unit.point)
    return exactness.exact(o.score)


def compute_weighted_score(
    criteria: list[CriterionInput],
    outcomes: dict[str, Outcome],
    *,
    not_applicable: dict[str, str] | None = None,
) -> dict:
    """The ``assessment`` block's scoring fields.

    Args:
        criteria:       The request's criteria.
        outcomes:       ``{name: Outcome}`` for every criterion not in
                        ``not_applicable``.
        not_applicable: ``{name: why}`` for criteria that have no outcome at
                        this level (a document-scope criterion, per item).
                        Excluded with that reason; never incomplete.

    Returns:
        ``{"overall_score", "overall_verdict", "complete",
        "weighted_score_breakdown"}``. The breakdown is None when nothing
        counted at all (every criterion ``score: false``, skipped, or failed).
    """
    not_applicable = dict(not_applicable or {})
    present = [c for c in criteria if c.name not in not_applicable]
    counted = [
        (c, outcomes[c.name])
        for c in present
        if c.score
        and outcomes[c.name].status == "ok"
        and isinstance(outcomes[c.name].score, (int, float))
    ]
    counted_names = {c.name for c, _ in counted}
    errored = [
        c.name for c in present
        if c.score and (outcomes[c.name].status == "error" or not outcomes[c.name].complete)
    ]
    complete = not errored

    breakdown = None
    mean = None
    lines = banding.rating_lines(DEFAULT_RATING_PASS)
    if counted:
        rows = {}
        for c, o in counted:
            # A rating is normalised from ITS pass block (the identity at the default one); a
            # hits / label score (10 / 1, a text near miss 1-6) is on the default scale already.
            score = _criterion_score(c, o)
            normalised = (
                units_judging.normalised_score(
                    score, answering.rating_pass(c.type, c.resolved_options()),
                )
                if c.answer_type() == "rating" else score
            )
            weight = exactness.exact(c.weight)
            rows[c.name] = (c, o, score, normalised, weight)
        total_weight = sum((w for *_, w in rows.values()), exactness.exact(0))
        weighted_sum = sum((n * w for *_, n, w in rows.values()), exactness.exact(0))
        mean = weighted_sum / total_weight
        final = rounding.as_number(mean, lines)
        breakdown = {
            "formula": WEIGHTED_SCORE_FORMULA,
            "total_weight": rounding.as_number(total_weight),
            "weighted_sum": rounding.as_number(weighted_sum),
            "final_score": final,
            "partial": not complete,
            "excluded": {
                c.name: (
                    not_applicable[c.name] if c.name in not_applicable
                    else "score: false" if not c.score
                    else outcomes[c.name].status
                )
                for c in criteria
                if c.name not in counted_names
            },
            "per_criterion": {
                name: {
                    "score": o.score,
                    "normalised": rounding.as_number(normalised, lines),
                    "weight": c.weight,
                    "contribution": rounding.as_number(normalised * weight),
                }
                for name, (c, o, score, normalised, weight) in rows.items()
            },
        }

    overall = rounding.as_number(mean, lines) if complete and mean is not None else None
    verdict = units_judging.judge_rating(mean, DEFAULT_RATING_PASS) if overall is not None else None
    logger.info(
        "compute_weighted_score: overall=%s complete=%s counted=%d errored=%s",
        overall, complete, len(counted), errored,
    )
    return {
        "overall_score": overall,
        "overall_verdict": verdict,
        "complete": complete,
        "weighted_score_breakdown": breakdown,
    }
