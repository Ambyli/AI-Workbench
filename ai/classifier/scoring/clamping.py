"""Keeping a number on a scale: _pct (a probability as a 0-100 confidence clamped to
CONFIDENCE_MIN..CONFIDENCE_MAX).
"""

from __future__ import annotations

from scoring.settings import CONFIDENCE_MAX, CONFIDENCE_MIN


def _pct(p: float) -> int:
    return max(CONFIDENCE_MIN, min(CONFIDENCE_MAX, int(round(100 * float(p)))))
