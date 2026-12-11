"""Whole-page quality measurement: exposure (sharpness is ``opencv._blur``).

A deterministic check, a property of the entire page rather than of anything
in it:

    check_exposure() — mean pixel intensity -> exposure score.

It emits no ``regions``: a full-frame box would be a non-answer dressed up
as a location. Confidence is always 100 — a measurement, not an opinion. The
thresholds (EXPOSURE_LOW / _HIGH) are ``opencv.settings``'.

Process flow position: registered in ``opencv.registry.REGISTRY`` and run by
``analysis.cv_eval.evaluate``.
"""

from __future__ import annotations

import cv2
import numpy as np

from opencv.measurement import DetectorSpec, Measurement, cv_result, describes
from opencv.settings import EXPOSURE_HIGH, EXPOSURE_LOW
from service.log import logger


@describes(DetectorSpec(
    technique="Mean pixel intensity",
    metric="mean_intensity",
    measurements={
        "mean_intensity": Measurement(
            "intensity", "Mean greyscale value of the page, 0 (black) to 255 (white)"
        ),
    },
    thresholds={
        "normal_min": "below this mean the page is underexposed (FAIL)",
        "normal_max": "above this mean the page is overexposed (FAIL)",
    },
    states={
        "underexposed": "mean below normal_min",
        "normal": "mean within normal_min..normal_max (PASS)",
        "overexposed": "mean above normal_max",
    },
))
def check_exposure(image) -> dict:
    """Check overall image exposure via mean pixel intensity.

    A correctly exposed image has mean intensity between EXPOSURE_LOW (30)
    and EXPOSURE_HIGH (220).  Images outside this range receive a fixed
    FAIL score of 2.  Within the normal range, mean intensity is linearly
    mapped to 1-10, which ``cv_result`` clamps into the PASS band (7-10).
    Confidence is always 100 — this is a deterministic measurement.

    Emits no ``regions`` — like check_blur, the measurement is whole-page.

    Args:
        image: BGR numpy array (H×W×3) or grayscale (H×W).

    Returns:
        The ``opencv.measurement`` shape: metric ``mean_intensity`` (0-255), thresholds
        ``normal_min`` / ``normal_max``, and ``state`` one of
        ``underexposed`` / ``normal`` / ``overexposed``.
    """
    logger.debug("check_exposure: image shape=%s", image.shape)

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image
    mean = float(np.mean(gray))

    if mean < EXPOSURE_LOW:
        state, score, verdict = "underexposed", 2, "FAIL"
        reason = f"Underexposed (mean: {mean:.1f}, min: {EXPOSURE_LOW})"
    elif mean > EXPOSURE_HIGH:
        state, score, verdict = "overexposed", 2, "FAIL"
        reason = f"Overexposed (mean: {mean:.1f}, max: {EXPOSURE_HIGH})"
    else:
        state, verdict = "normal", "PASS"
        score = int(1 + 9 * (mean - EXPOSURE_LOW) / (EXPOSURE_HIGH - EXPOSURE_LOW))
        reason = f"Normal exposure (mean: {mean:.1f})"

    result = cv_result(
        detector="check_exposure",
        score=score,
        verdict=verdict,
        confidence=100,
        reason=reason,
        metric="mean_intensity",
        measurements={"mean_intensity": mean},
        thresholds={"normal_min": EXPOSURE_LOW, "normal_max": EXPOSURE_HIGH},
        state=state,
    )

    logger.debug("check_exposure: returning score=%s verdict=%s mean=%.1f",
                 result["score"], result["verdict"], mean)
    return result
