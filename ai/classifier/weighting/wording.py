"""WEIGHTED_SCORE_FORMULA (the breakdown's formula)."""

from __future__ import annotations

# The overall score's breakdown (weighting.overall, weighted_score_breakdown.formula): each
# criterion's score normalised onto the default bands, weighted — the same numbers as
# sum(score * weight) at every default block.
WEIGHTED_SCORE_FORMULA: str = "sum(normalised * weight) / total_weight"
