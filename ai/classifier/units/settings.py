"""DETAIL_FLOAT_DECIMALS (stored-number precision), LABEL_PASS_ABOVE (a label's P(pass) line),
FUZZY_CREDIT_FLOOR (the text rubric's near-miss floor).
"""

from __future__ import annotations

# Decimal places every float in a structured result is rounded to — the cv
# measurements (opencv/measurement.py) and aggregated values (analysis/result_specs.py,
# analysis/aggregate.py). Enough to compare two pages; not so many that a
# job result is noise.
DETAIL_FLOAT_DECIMALS: int = 4

# A judged label answer PASSES iff its P(pass) — rounded with
# DETAIL_FLOAT_DECIMALS first, the stored `detail.unit.bands.PASS` —
# is OVER this (a tie FAILS; never MARGINAL). llm/answers.py and units/ (judging,
# combining) judge, pick and read a stored answer back by it, and the wording that
# states the line (config.ANSWER_JUDGING, config.LABEL_AGGREGATE_NOTE, the AnswerSpecs,
# detail.answer's declaration, detail.unit's in units/detail.py UNIT_DETAIL,
# LLM_RESULT's note) is composed from it.
LABEL_PASS_ABOVE: float = 0.5

# Similarity below which a fuzzy text criterion earns no partial credit at
# all. difflib scores two unrelated phrases around 0.3-0.5, so a "near miss"
# only means something above this line. Between the floor and the criterion's
# fuzzy_threshold the score scales from SCORE_LO to SCORE_PASS_MIN - 1 (1-6:
# a near miss never PASSes); at or above the threshold it is SCORE_HI
# (scoring.settings; units/judging.py rate_closeness / judge_hits_text, and the
# near-miss reason in units/rubric.py hits_reason).
FUZZY_CREDIT_FLOOR: float = 0.5
