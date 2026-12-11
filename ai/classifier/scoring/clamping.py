"""Keeping a number on a scale: clamp_confidence (THE 0-100 confidence clamp: a number rounded and
clamped to CONFIDENCE_MIN..CONFIDENCE_MAX; an unreadable one the caller's value), percent (a
probability as a 0-100 confidence, through clamp_confidence) and clamp_score (a 1-10 score clamped
to SCORE_LO..SCORE_HI).
"""

from __future__ import annotations

from typing import Any

from scoring.settings import CONFIDENCE_MAX, CONFIDENCE_MIN, SCORE_HI, SCORE_LO


def clamp_confidence(raw: Any, *, unreadable: int) -> tuple[int, bool]:
    """THE 0-100 confidence clamp: ``int(round(float(raw)))`` clamped to
    ``CONFIDENCE_MIN``..``CONFIDENCE_MAX``, and True; when ``float()`` / ``round()`` refuses with
    a TypeError or ValueError (None, text, a list, NaN), ``unreadable`` — the caller's value —
    and False. An infinite number raises OverflowError, which the caller handles (the
    stated-answer parser defaults it; the reference selection never caught it). An int a caller
    has rounded already (:func:`percent`, ``units.pooling.pooled_support``) is always read."""
    try:
        return max(CONFIDENCE_MIN, min(CONFIDENCE_MAX, int(round(float(raw))))), True
    except (TypeError, ValueError):
        return unreadable, False


def percent(p: float) -> int:
    """A probability (0-1) as a 0-100 confidence: ``100 × p`` rounded, then
    :func:`clamp_confidence`."""
    confidence, _ = clamp_confidence(int(round(100 * float(p))), unreadable=CONFIDENCE_MIN)
    return confidence


def clamp_score(score: int) -> int:
    """A 1-10 score clamped to ``SCORE_LO``..``SCORE_HI``; each caller makes its own integer first
    (truncated, rounded or scaled)."""
    return max(SCORE_LO, min(SCORE_HI, score))
