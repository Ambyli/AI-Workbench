"""The blur detector."""

from __future__ import annotations

import cv2

from opencv.measurement import DetectorSpec, Measurement, cv_result, describes
from opencv.settings import BLUR_FULL_SCORE_MULTIPLE, BLUR_THRESHOLD
from scoring import clamping as scoring_clamping
from service.log import logger


@describes(DetectorSpec(
    technique="Laplacian variance",
    metric="laplacian_variance",
    measurements={
        "laplacian_variance": Measurement(
            "variance", "Variance of the Laplacian of the greyscale page — higher is sharper"
        ),
    },
    thresholds={
        "pass_at_or_above": "PASS at or above this variance",
        "full_score_at": "the variance at which the score reaches 10",
    },
))
def check_blur(image) -> dict:
    """Measure image sharpness using the Laplacian operator.

    The Laplacian highlights rapid intensity changes (edges).  A sharp image
    has high variance in its Laplacian response; a blurry image has low
    variance because edges are smoothed out.

    Scoring: variance is linearly mapped to 1-10, capped at 10.
    FAIL threshold: BLUR_THRESHOLD (100.0 by default, set in opencv.settings).
    Confidence is always 100 — this is a deterministic measurement.

    Emits no ``regions``: sharpness is a property of the whole page, and a
    full-frame box would be a non-answer dressed up as a location.

    Args:
        image: BGR numpy array (H×W×3) or grayscale (H×W).

    Returns:
        The ``opencv.measurement`` shape: metric ``laplacian_variance``; thresholds
        ``pass_at_or_above`` (BLUR_THRESHOLD) and ``full_score_at`` (three
        times it, where the score reaches 10).
    """
    logger.debug("check_blur: image shape=%s", image.shape)

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image
    variance = float(cv2.Laplacian(gray, cv2.CV_64F).var())

    result = cv_result(
        detector="check_blur",
        # Floored at 1: scores are 1-10 everywhere in this service, and a flat
        # or badly blurred page (variance under a tenth of full_score_at) used
        # to score 0 — which then entered the weighted average as a zero.
        score=scoring_clamping.clamp_score(int(
            10 * min(variance / (BLUR_THRESHOLD * BLUR_FULL_SCORE_MULTIPLE), 1.0)
        )),
        verdict="PASS" if variance >= BLUR_THRESHOLD else "FAIL",
        confidence=100,
        reason=f"Laplacian variance: {variance:.1f} (threshold: {BLUR_THRESHOLD})",
        metric="laplacian_variance",
        measurements={"laplacian_variance": variance},
        thresholds={
            "pass_at_or_above": BLUR_THRESHOLD,
            "full_score_at": BLUR_THRESHOLD * BLUR_FULL_SCORE_MULTIPLE,
        },
    )
    logger.debug("check_blur: returning score=%s verdict=%s variance=%.1f",
                 result["score"], result["verdict"], variance)
    return result
