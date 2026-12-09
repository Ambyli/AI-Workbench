"""The weighted overall score, and whether it is complete.

Dependencies are resolved by the scheduler BEFORE evaluation (a dependant of
a criterion that did not pass is never run), so what arrives here is final;
this module only collapses it into one number a caller can audit.

    compute_weighted_score() — sum(normalised x weight) / total_weight over
                               the criteria that COUNT, plus the breakdown,
                               the verdict, and ``complete``.

**Unrounded and band-normalised** (ZT-603 phase 3b). Each counted
criterion contributes ``units.judging.normalised_score`` of its exact score under ITS
rating pass block — the piecewise-linear map of its own bands onto the
default ones, the identity at the default block (every cv / detector
criterion, every rating without a pass block; a hits or label score of 10 /
1 and a text near miss of 1-6 pass through unchanged) — times its weight
(the decimal as sent, ``Fraction(str(weight))``), in exact arithmetic.
``overall_score`` is that weighted mean, UNROUNDED and unclamped (a mean of
1-10 values stays in 1-10), stored on the side of each default line the
exact mean is on (``units.rounding.as_number``); ``overall_verdict`` is read from the
exact mean under the DEFAULT bands (``scoring.settings.DEFAULT_RATING_PASS`` — there is
no request-level pass block). So a contribution always sits in its own
verdict's default band: a criterion MARGINAL under its own ``min: 9`` at 8
adds a MARGINAL-band number, never a PASS-band 8.

It runs twice over a result, with the same rules: once per ITEM, over that
item's own per-criterion outcomes (each item's ``overall_score`` /
``overall_verdict`` / ``complete``), and once over the AGGREGATED outcomes
(``analysis.aggregate``) — the assessment's overall score and verdict. A
document-scope ``text`` criterion has no per-item outcome, so the per-item
pass lists it under ``excluded`` as not applicable.

What counts: a criterion with ``score: true`` and ``status: "ok"``. ``score``
means only "counts toward the overall" — read here, by the pipeline's
``scored`` echo and by the submit check that a verdict-less answer cannot count
(``CriterionInput._check_answer``), nowhere else; whether a criterion has its
own verdict is its answer's (``CriterionInput.has_verdict``). Excluded:

  * ``score: false``   — the caller left it out of the overall; it is still
    evaluated, judged and reported in full;
  * ``status: "skipped"`` — not applicable, or its dependency did not pass;
    excluding it (rather than scoring it 1) is what keeps "not applicable"
    from dragging the document down for the wrong reason;
  * ``status: "error"`` — it has no score to count. Unlike the other two it
    makes the assessment INCOMPLETE: ``complete: false``, ``overall_score``
    and ``overall_verdict`` null, and the partial weighted score of what did
    succeed still shown in ``weighted_score_breakdown`` — a caller must never
    read a verdict that silently ignored a criterion it asked for.
  * an aggregate with ``complete: False`` — some of its items errored. It
    still COUNTS (its score is the aggregate of the items that answered), but
    it makes the assessment incomplete exactly as an error does.

Process flow position: called by ``analysis.pipeline.analyze_document`` after
``analysis.scheduler.run_units`` (per item) and ``analysis.aggregate``
(overall).
"""

from __future__ import annotations

from common import exactness

from api.schemas import CriterionInput
from config import WEIGHTED_SCORE_FORMULA
from results.evaluation import Outcome
from scoring import banding
from scoring.settings import DEFAULT_RATING_PASS
from service.log import logger
from units import answering, rounding
from units import judging as units_judging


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
