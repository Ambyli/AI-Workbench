# `scoring`

The 1-10 score scale and the 0-100 confidence scale: verdict bands and rating pass lines, verdict_from_score (a score against a pass block — units.judging.judge_rating reads a rating unit through it) and verdict_score (a verdict-only answer's 10 / 1), the clamps (scoring.clamping: THE 0-100 confidence clamp, a probability as a confidence, a 1-10 score), the {score, verdict, confidence, reason} headline.

## Modules

| Module | What it holds |
|---|---|
| `banding.py` | A score read against a pass block: BANDS (PASS / MARGINAL / FAIL), verdict_from_score (the block is a REQUIRED argument), score_band, rating_lines, verdict_score (a verdict-only answer's 10 / 1). A rating UNIT's verdict is units.judging.judge_rating, which calls verdict_from_score. |
| `clamping.py` | Keeping a number on a scale: clamp_confidence (THE 0-100 confidence clamp: a number rounded and clamped to CONFIDENCE_MIN..CONFIDENCE_MAX; an unreadable one the caller's value), percent (a probability as a 0-100 confidence, through clamp_confidence) and clamp_score (a 1-10 score clamped to SCORE_LO..SCORE_HI). |
| `headline.py` | A scoring answer's headline: SCORE_KEY and the {score, verdict, confidence, reason} projection every path reports (headline_of). |
| `settings.py` | SCORE_LO / SCORE_HI, the default bands (SCORE_PASS_MIN, SCORE_MARGINAL_MIN, DEFAULT_RATING_PASS), CONFIDENCE_MIN / CONFIDENCE_MAX, and the score as the one-token readout writes it (FAST_DIGITS, FAST_SCORE_OFFSET: 1-10 read as the digits 0-9). |

## Environment variables

None.

## Rules

- Every rating verdict is read against its resolved pass block: verdict_from_score takes the block as a REQUIRED argument; cv, detector and the overall pass DEFAULT_RATING_PASS; a rating UNIT's verdict is units.judging.judge_rating (which calls it)
