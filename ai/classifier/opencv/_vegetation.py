"""The vegetation detector."""

from __future__ import annotations

import cv2
import numpy as np

from opencv import _masking
from opencv.measurement import DetectorSpec, Measurement, cv_result, describes
from opencv.settings import (
    CV_VEGETATION_HSV_LOWER,
    CV_VEGETATION_HSV_UPPER,
    CV_VEGETATION_MARGINAL_FROM,
    CV_VEGETATION_MORPH_KERNEL,
    CV_VEGETATION_PASS_ABOVE,
)
from opencv.wording import _COVERAGE_THRESHOLDS
from scoring.settings import SCORE_HI, SCORE_LO
from service.log import logger


# This detector's measurement parameters (the green hue range
# CV_VEGETATION_HSV_LOWER / _UPPER, the mask's CV_VEGETATION_MORPH_KERNEL) and
# its VERDICT CUT POINTS (CV_VEGETATION_PASS_ABOVE /
# CV_VEGETATION_MARGINAL_FROM) live in opencv.settings — the cut points
# because every result reports them as detail.thresholds, and the scoring
# branch and the report must read the same constant. The curve SHAPE between
# the cut points (the slopes, the confidence formulas) is the detector's
# definition, never reported, and stays next to the docstring that explains
# it (opencv.settings' lead comment states the rule for every detector).


@describes(DetectorSpec(
    technique="HSV green masking",
    metric="green_ratio",
    measurements={
        "green_ratio": Measurement("ratio", "Share of the page's pixels inside the green mask"),
        "green_px": Measurement("px", "Pixels inside the green mask"),
        "total_px": Measurement("px", "Pixels in the page"),
    },
    thresholds=_COVERAGE_THRESHOLDS,
    parameters=("hsv_lower", "hsv_upper", "morph_kernel_px"),
    regions="polygons of the green mask",
))
def detect_vegetation(image) -> dict:
    """Detect green vegetation (trees, grass, shrubs) via HSV color masking.

    Converts to HSV and masks the typical green hue range (H 35-85).
    The coverage ratio of green pixels drives the score.

    Reliable for outdoor daylight images; may under-detect in poor lighting
    or over-detect artificial green objects (painted surfaces, signs).

    Score mapping:
        >15% green coverage → PASS  (score 7-10, scaled by coverage)
         5-15%              → MARGINAL (score 4-6)
        <5%                → FAIL  (score 1-3)
    """
    logger.debug("detect_vegetation: image shape=%s", image.shape)

    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    lower_green = np.array(CV_VEGETATION_HSV_LOWER)
    upper_green = np.array(CV_VEGETATION_HSV_UPPER)
    mask = cv2.inRange(hsv, lower_green, upper_green)

    kernel = np.ones((CV_VEGETATION_MORPH_KERNEL, CV_VEGETATION_MORPH_KERNEL), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    total_pixels = image.shape[0] * image.shape[1]
    green_pixels = cv2.countNonZero(mask)
    ratio = green_pixels / total_pixels

    if ratio > CV_VEGETATION_PASS_ABOVE:
        score = min(SCORE_HI, int(7 + (ratio - CV_VEGETATION_PASS_ABOVE) / 0.05))
        verdict, confidence = "PASS", min(95, int(60 + ratio * 150))
    elif ratio >= CV_VEGETATION_MARGINAL_FROM:
        score = int(4 + (ratio - CV_VEGETATION_MARGINAL_FROM) / 0.01)
        verdict, confidence = "MARGINAL", 65
    else:
        score = max(SCORE_LO, int(ratio / CV_VEGETATION_MARGINAL_FROM * 3))
        verdict, confidence = "FAIL", 75

    result = cv_result(
        detector="detect_vegetation",
        score=score, verdict=verdict, confidence=confidence,
        reason=f"Green coverage: {ratio:.1%} of image ({green_pixels:,} px)",
        metric="green_ratio",
        measurements={
            "green_ratio": ratio,
            "green_px": green_pixels,
            "total_px": total_pixels,
        },
        thresholds={"pass_above": CV_VEGETATION_PASS_ABOVE,
                    "marginal_from": CV_VEGETATION_MARGINAL_FROM},
        parameters={
            "hsv_lower": CV_VEGETATION_HSV_LOWER,
            "hsv_upper": CV_VEGETATION_HSV_UPPER,
            "morph_kernel_px": CV_VEGETATION_MORPH_KERNEL,
        },
        # The same mask the ratio was measured from, as polygons.
        regions=_masking._mask_regions(mask, image.shape),
    )
    logger.debug("detect_vegetation: returning score=%s verdict=%s ratio=%.3f regions=%d",
                 score, verdict, ratio, len(result["regions"]))
    return result
