"""The unit contract's caller-facing sentences (UNIT_NOTE), the censored-count mark, the text
rubric's reason sentences (TEXT_REASON_*).
"""

from __future__ import annotations

# What detail.unit / aggregate.units report (GET /answer-types and GET /criterion-types `unit`).
UNIT_NOTE: str = (
    "detail.unit is the unit the verdict was judged from: its point (rating: the unrounded score; "
    "hits: the count, censored when it is a lower bound such as 9+; label: the label), its own "
    "distribution (a bucket list — lo == hi a point, hi null 'lo or more', else an interval holding "
    "the mass somewhere inside — or, for a label, the probability of each label) and its bands (the "
    "probability of each verdict under the criterion's pass block; a bucket that straddles a line is "
    "'unsettled', never guessed). An aggregate level applies its rule — any / worst / all keep a "
    "member, mean averages the members' points, sum adds them, a label mean mixes the members' "
    "distributions — judges the result once, and reports the rule and its result (a label level "
    "also the distribution and P(pass) its rule read). aggregate.units hands every member's unit "
    "up unchanged, nested level by level, so a result keeps every unit. score: false changes none "
    "of it (it only leaves the overall verdict); a choice / levels without pass.labels has no "
    "verdict, so its bands are null. A value's unit is its format, the value read (null when not "
    "found) and whether it was found — no distribution and no bands; a level keeps a member whole "
    "(any: the first that found it; worst / all: the first that did not)."
)

# The mark a lower-bound (censored) count carries in a reason, 9+: a hits level's {mark}
# (analysis/aggregate.py) and a hits readout's count (llm/answers.py).
HITS_CENSORED_MARK: str = "+"

# Run-time wording: the text match record's reasons (units/rubric.py hits_reason, for
# analysis/text_eval.py and the text hits level in analysis/aggregate.py — the found and near-miss
# sentences are today's, moved byte-identically; the shortfall's; the absent tail). The levels'
# and the hits readouts' reasons are config.py's (§ Answers and units).
TEXT_REASON_FOUND: str = "Found {count}x via {match} match{ratio}."
TEXT_REASON_RATIO: str = " (best ratio {best:.2f})"
TEXT_REASON_UNDER_MIN: str = "Found {count}x via {match} match{ratio}, under min {min}."
TEXT_REASON_NEAR_MISS: str = "Best fuzzy match scored {best:.2f}, below the {threshold:.2f} threshold."
TEXT_REASON_ABSENT: str = (
    "'{pattern}' not found in {searched} characters of document text ({match} match, min {min})."
)
# A text RATING answer's sentence when nothing matched (no hits line to name).
TEXT_REASON_ABSENT_NO_MIN: str = (
    "'{pattern}' not found in {searched} characters of document text ({match} match)."
)
