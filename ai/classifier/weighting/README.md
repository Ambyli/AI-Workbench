# `weighting`

The overall verdict: score / weight -> the weighted score. `score` means ONLY 'counts toward the overall': read here, by the pipeline's scored echo and by the submit check that a verdict-less answer cannot count (ANSWER_PASS_REQUIRED), nowhere else.

## Modules

| Module | What it holds |
|---|---|
| `overall.py` | compute_weighted_score (per item and over aggregates) and a counted criterion's exact score. |
| `wording.py` | WEIGHTED_SCORE_FORMULA (the breakdown's formula). |

The package has no `settings.py`: it has no tunables of its own.

## Environment variables

None.

## Rules

- `score` means ONLY 'counts toward the overall' (read here, the pipeline's scored echo and ANSWER_PASS_REQUIRED, nowhere else)

## From analysis/weighting.py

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
