"""The sky detector."""

from __future__ import annotations

import cv2
import numpy as np

from opencv import _masking
from opencv.measurement import DetectorSpec, Measurement, cv_result, describes
from opencv.settings import (
    CV_SKY_BLUE_HSV_LOWER,
    CV_SKY_BLUE_HSV_UPPER,
    CV_SKY_GREY_HSV_LOWER,
    CV_SKY_GREY_HSV_UPPER,
    CV_SKY_MARGINAL_FROM,
    CV_SKY_PASS_ABOVE,
    CV_SKY_TOP_FRACTION,
)
from opencv.wording import _COVERAGE_THRESHOLDS
from scoring.settings import SCORE_HI, SCORE_LO
from service.log import logger


@describes(DetectorSpec(
    technique="Upper-region blue/grey analysis",
    metric="sky_ratio",
    measurements={
        "sky_ratio": Measurement("ratio", "Share of the analysed top band that is sky-coloured"),
        "sky_px": Measurement("px", "Sky-coloured pixels in the band (blue or grey)"),
        "blue_px": Measurement("px", "Pixels matching the clear-blue range"),
        "grey_px": Measurement("px", "Pixels matching the overcast-grey range"),
        "analysed_px": Measurement("px", "Pixels in the top band (top_fraction of the page)"),
    },
    thresholds=_COVERAGE_THRESHOLDS,
    parameters=("top_fraction", "blue_hsv_lower", "blue_hsv_upper",
                "grey_hsv_lower", "grey_hsv_upper"),
    regions="polygons of the sky mask in the top band",
))
def detect_sky(image) -> dict:
    """Detect sky in the upper portion of the image via blue/grey HSV analysis.

    Analyses the top 35% of the image for sky-like hues:
      - Clear blue sky:  H 100-130, moderate-high S, high V
      - Overcast/cloudy: any H, low S (<60), high V (>150)

    Score mapping:
        >60% sky coverage in upper region → PASS  (score 7-10)
        30-60%                            → MARGINAL (score 4-6)
        <30%                              → FAIL  (score 1-3)
    """
    logger.debug("detect_sky: image shape=%s", image.shape)

    h, w = image.shape[:2]
    sky_region = image[:int(h * CV_SKY_TOP_FRACTION), :]
    hsv = cv2.cvtColor(sky_region, cv2.COLOR_BGR2HSV)

    blue_mask = cv2.inRange(
        hsv, np.array(CV_SKY_BLUE_HSV_LOWER), np.array(CV_SKY_BLUE_HSV_UPPER)
    )
    grey_mask = cv2.inRange(
        hsv, np.array(CV_SKY_GREY_HSV_LOWER), np.array(CV_SKY_GREY_HSV_UPPER)
    )
    sky_mask = cv2.bitwise_or(blue_mask, grey_mask)

    total = sky_region.shape[0] * sky_region.shape[1]
    sky_pixels = cv2.countNonZero(sky_mask)
    ratio = sky_pixels / total

    if ratio > CV_SKY_PASS_ABOVE:
        score = min(SCORE_HI, int(7 + (ratio - CV_SKY_PASS_ABOVE) / 0.10))
        verdict, confidence = "PASS", min(90, int(70 + ratio * 20))
    elif ratio >= CV_SKY_MARGINAL_FROM:
        score = int(4 + (ratio - CV_SKY_MARGINAL_FROM) / 0.10)
        verdict, confidence = "MARGINAL", 65
    else:
        score = max(SCORE_LO, int(ratio / CV_SKY_MARGINAL_FROM * 3))
        verdict, confidence = "FAIL", 70

    result = cv_result(
        detector="detect_sky",
        score=score, verdict=verdict, confidence=confidence,
        reason=(
            f"Sky coverage (upper {CV_SKY_TOP_FRACTION:.0%}): {ratio:.1%} "
            f"({sky_pixels:,} px)"
        ),
        metric="sky_ratio",
        measurements={
            # Of the analysed band, not the whole page.
            "sky_ratio": ratio,
            "sky_px": sky_pixels,
            "blue_px": cv2.countNonZero(blue_mask),
            "grey_px": cv2.countNonZero(grey_mask),
            "analysed_px": total,
        },
        thresholds={"pass_above": CV_SKY_PASS_ABOVE, "marginal_from": CV_SKY_MARGINAL_FROM},
        parameters={
            "top_fraction": CV_SKY_TOP_FRACTION,
            "blue_hsv_lower": CV_SKY_BLUE_HSV_LOWER,
            "blue_hsv_upper": CV_SKY_BLUE_HSV_UPPER,
            "grey_hsv_lower": CV_SKY_GREY_HSV_LOWER,
            "grey_hsv_upper": CV_SKY_GREY_HSV_UPPER,
        },
        # The mask covers only the top CV_SKY_TOP_FRACTION of the page, so the contour
        # coordinates are already page-relative — no offset needed — but the
        # area floor is measured against that crop, not the whole image.
        regions=_masking._mask_regions(sky_mask, sky_region.shape),
    )
    logger.debug("detect_sky: returning score=%s verdict=%s ratio=%.3f regions=%d",
                 score, verdict, ratio, len(result["regions"]))
    return result
