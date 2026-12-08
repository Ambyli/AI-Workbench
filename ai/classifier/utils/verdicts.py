"""A score's verdict under a rating pass block, and the default bands' integer spans.

:func:`verdict_from_score` — the PASS / MARGINAL / FAIL verdict of a 1-10
score under a rating pass block, which every caller passes (its criterion's,
or ``config.DEFAULT_RATING_PASS`` for a site with none of its own); read by
``units.judge_rating``, ``llm.validate``, ``analysis.detector_eval`` and
``bin/confidence_calibration.py``. :func:`score_band` — the integer scores
each verdict spans under the default bands; read by ``cv.result``.

Imports the standard library, ``config``, ``logger`` and ``common.exactness``
only.
"""

from typing import Any, Mapping

from common import exactness

from config import DEFAULT_RATING_PASS, SCORE_HI, SCORE_LO
from logger import logger


def verdict_from_score(score: Any, rating_pass: Mapping[str, Any]) -> str:
    """The PASS / MARGINAL / FAIL verdict of a 1-10 score under a rating pass block
    ``{"min", "marginal_min"}`` — REQUIRED (ZT-603 phase 3b): PASS from ``min``, MARGINAL
    from ``marginal_min``, FAIL below; ``min == marginal_min`` has no MARGINAL band. The
    comparison is exact, on the unrounded score, with the lines as the decimals sent (``exact``).
    A site with no criterion of its own passes ``config.DEFAULT_RATING_PASS`` (7 / 4)."""
    value = exactness.exact(score)
    pass_min = exactness.exact(rating_pass["min"])
    marginal_min = exactness.exact(rating_pass["marginal_min"])
    verdict = "PASS" if value >= pass_min else ("MARGINAL" if value >= marginal_min else "FAIL")
    logger.debug("verdict_from_score: score=%s lines=%s/%s -> %s", score, pass_min, marginal_min, verdict)
    return verdict


def score_band(verdict: str) -> tuple[int, int]:
    """``(lo, hi)``: the INTEGER scores (``SCORE_LO``..``SCORE_HI``) whose verdict under
    the default bands (``config.DEFAULT_RATING_PASS``) is ``verdict`` — PASS 7-10,
    MARGINAL 4-6, FAIL 1-3. A cv detector's score is clamped into its verdict's band
    (``cv.result.cv_result``; cv scores are integers).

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
