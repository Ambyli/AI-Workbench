"""A score's verdict under a rating pass block, and the default bands' integer spans.

:data:`BANDS` — the three verdicts, PASS / MARGINAL / FAIL.
:func:`verdict_from_score` — the PASS / MARGINAL / FAIL verdict of a 1-10
score under a rating pass block, which every caller passes (its criterion's,
or ``scoring.settings.DEFAULT_RATING_PASS`` for a site with none of its own); read by
``units.judging.judge_rating``, ``llm.validate``, ``analysis.detector_eval`` and
``bin/confidence_calibration.py``. :func:`score_band` — the integer scores
each verdict spans under the default bands; read by ``opencv.measurement``.
:func:`rating_lines` — a rating pass block's lines, low to high, as exact values.
:func:`verdict_score` — the score a verdict-only answer (hits, label, value) reports: 10 / 1.

Imports the standard library, ``scoring.settings``, ``service.log`` and ``common.exactness``
only.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any, Mapping, Optional

from common import exactness

from scoring.settings import DEFAULT_RATING_PASS, SCORE_HI, SCORE_LO
from service.log import logger

BANDS: tuple[str, ...] = ("PASS", "MARGINAL", "FAIL")


def verdict_from_score(score: Any, rating_pass: Mapping[str, Any]) -> str:
    """The PASS / MARGINAL / FAIL verdict of a 1-10 score under a rating pass block
    ``{"min", "marginal_min"}`` — REQUIRED (ZT-603 phase 3b): PASS from ``min``, MARGINAL
    from ``marginal_min``, FAIL below; ``min == marginal_min`` has no MARGINAL band. The
    comparison is exact, on the unrounded score, with the lines as the decimals sent (``exact``).
    A site with no criterion of its own passes ``scoring.settings.DEFAULT_RATING_PASS`` (7 / 4)."""
    value = exactness.exact(score)
    pass_min = exactness.exact(rating_pass["min"])
    marginal_min = exactness.exact(rating_pass["marginal_min"])
    verdict = "PASS" if value >= pass_min else ("MARGINAL" if value >= marginal_min else "FAIL")
    logger.debug("verdict_from_score: score=%s lines=%s/%s -> %s", score, pass_min, marginal_min, verdict)
    return verdict


def score_band(verdict: str) -> tuple[int, int]:
    """``(lo, hi)``: the INTEGER scores (``SCORE_LO``..``SCORE_HI``) whose verdict under
    the default bands (``scoring.settings.DEFAULT_RATING_PASS``) is ``verdict`` — PASS 7-10,
    MARGINAL 4-6, FAIL 1-3. A cv detector's score is clamped into its verdict's band
    (``opencv.measurement.cv_result``; cv scores are integers).

    Raises:
        ValueError: ``verdict`` is not PASS / MARGINAL / FAIL.
    """
    pass_min = DEFAULT_RATING_PASS["min"]
    marginal_min = DEFAULT_RATING_PASS["marginal_min"]
    bands = {
        "PASS": (pass_min, SCORE_HI),
        "MARGINAL": (marginal_min, pass_min - 1),
        "FAIL": (SCORE_LO, marginal_min - 1),
    }
    if verdict not in bands:
        raise ValueError(f"score_band: {verdict!r} is not PASS, MARGINAL or FAIL")
    return bands[verdict]


def rating_lines(rating_pass_block: Mapping[str, Any]) -> list[Fraction]:
    """A rating pass block's lines, low to high, as exact values (one when they are equal)."""
    marginal_min, pass_min = (exactness.exact(rating_pass_block["marginal_min"]),
                              exactness.exact(rating_pass_block["min"]))
    return [pass_min] if marginal_min == pass_min else [marginal_min, pass_min]


def verdict_score(verdict: Optional[str]) -> Optional[int]:
    """The score a verdict-only answer reports (an llm hits / label / value answer, a judged
    label, a found value): ``SCORE_HI`` for PASS, ``SCORE_LO`` otherwise; None without a
    verdict."""
    return None if verdict is None else (SCORE_HI if verdict == "PASS" else SCORE_LO)
