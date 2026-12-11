"""The water detector."""

from __future__ import annotations

import cv2
import numpy as np

from opencv.measurement import DetectorSpec, Measurement, cv_result, describes
from opencv.settings import (
    CV_REGION_MAX_PER_DETECTOR,
    CV_REGION_MIN_AREA_FRAC,
    CV_REGION_POLY_EPSILON_FRAC,
    CV_WATER_HSV_LOWER,
    CV_WATER_HSV_UPPER,
    CV_WATER_MARGINAL_FROM,
    CV_WATER_MAX_TEXTURE_VARIANCE,
    CV_WATER_MIN_CONTOUR_AREA_PX,
    CV_WATER_PASS_ABOVE,
)
from opencv.wording import _COVERAGE_THRESHOLDS
from scoring.settings import SCORE_HI, SCORE_LO
from service.log import logger


@describes(DetectorSpec(
    technique="Blue/teal hue + flat-texture",
    metric="water_ratio",
    measurements={
        "water_ratio": Measurement("ratio", "Share of the page in blue blobs that passed the flat-texture test"),
        "water_px": Measurement("px", "Area of those qualifying blobs"),
        "total_px": Measurement("px", "Pixels in the page"),
        "blue_blobs_count": Measurement("count", "Blue/teal blobs found, of any size"),
        "candidates_count": Measurement("count", "Blobs large enough to test (min_contour_area_px)"),
        "flat_count": Measurement("count", "Candidates flat enough to be water"),
        "rejected_textured_count": Measurement(
            "count", "Candidates rejected as too textured — a blue car, a shirt"
        ),
    },
    thresholds=_COVERAGE_THRESHOLDS,
    parameters=("hsv_lower", "hsv_upper", "min_contour_area_px", "max_texture_variance"),
    regions="polygons of the qualifying (flat) blobs",
))
def detect_water(image) -> dict:
    """Detect water or pools via blue/teal color masking + flat-texture validation.

    A blue region qualifies as water only if its Laplacian variance is below
    200 (flat, non-textured surface), rejecting blue cars, clothing, or signs.

    Score mapping:
        >15% qualifying blue+flat coverage → PASS  (score 7-10)
        5-15%                              → MARGINAL (score 4-6)
        <5%                                → FAIL  (score 1-3)
    """
    logger.debug("detect_water: image shape=%s", image.shape)

    hsv  = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

    blue_mask = cv2.inRange(
        hsv, np.array(CV_WATER_HSV_LOWER), np.array(CV_WATER_HSV_UPPER)
    )
    contours, _ = cv2.findContours(blue_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    total_pixels = image.shape[0] * image.shape[1]
    min_region_area = total_pixels * CV_REGION_MIN_AREA_FRAC

    qualifying_pixels = 0
    qualifying: list[tuple[float, dict]] = []
    # How many blue blobs were big enough to test, and how many the
    # flat-texture test threw out (a blue car, a shirt) — the part of the
    # decision a bare coverage figure hides.
    candidates = flat = 0
    for contour in contours:
        area = cv2.contourArea(contour)
        if area < CV_WATER_MIN_CONTOUR_AREA_PX:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        roi = gray[y:y + h, x:x + w]
        if roi.size == 0:
            continue
        candidates += 1
        if cv2.Laplacian(roi, cv2.CV_64F).var() < CV_WATER_MAX_TEXTURE_VARIANCE:
            flat += 1
            qualifying_pixels += area
            # Only the contours that passed the flat-texture test are
            # regions — a blue car is excluded from the score, so it must be
            # excluded from the overlay too.
            if area >= min_region_area:
                epsilon = CV_REGION_POLY_EPSILON_FRAC * cv2.arcLength(contour, True)
                simplified = cv2.approxPolyDP(contour, epsilon, True)
                points = [[float(p[0][0]), float(p[0][1])] for p in simplified]
                if len(points) >= 3:
                    qualifying.append(
                        (
                            float(area),
                            {
                                "kind": "polygon",
                                "points": points,
                                "score": round(area / (total_pixels or 1), 5),
                                "attrs": {"area_px": int(area), "flat": True},
                            },
                        )
                    )

    qualifying.sort(key=lambda item: -item[0])
    regions = [region for _, region in qualifying[:CV_REGION_MAX_PER_DETECTOR]]
    ratio = qualifying_pixels / total_pixels

    if ratio > CV_WATER_PASS_ABOVE:
        score = min(SCORE_HI, int(7 + (ratio - CV_WATER_PASS_ABOVE) / 0.05))
        verdict, confidence = "PASS", min(85, int(65 + ratio * 100))
    elif ratio >= CV_WATER_MARGINAL_FROM:
        score = int(4 + (ratio - CV_WATER_MARGINAL_FROM) / 0.033)
        verdict, confidence = "MARGINAL", 60
    else:
        score = max(SCORE_LO, int(ratio / CV_WATER_MARGINAL_FROM * 3))
        verdict, confidence = "FAIL", 70

    result = cv_result(
        detector="detect_water",
        score=score, verdict=verdict, confidence=confidence,
        reason=f"Qualifying water coverage: {ratio:.1%} ({int(qualifying_pixels):,} px)",
        metric="water_ratio",
        measurements={
            "water_ratio": ratio,
            "water_px": int(qualifying_pixels),
            "total_px": total_pixels,
            "blue_blobs_count": len(contours),
            "candidates_count": candidates,
            "flat_count": flat,
            "rejected_textured_count": candidates - flat,
        },
        thresholds={"pass_above": CV_WATER_PASS_ABOVE,
                    "marginal_from": CV_WATER_MARGINAL_FROM},
        parameters={
            "hsv_lower": CV_WATER_HSV_LOWER,
            "hsv_upper": CV_WATER_HSV_UPPER,
            "min_contour_area_px": CV_WATER_MIN_CONTOUR_AREA_PX,
            "max_texture_variance": CV_WATER_MAX_TEXTURE_VARIANCE,
        },
        regions=regions,
    )
    logger.debug("detect_water: returning score=%s verdict=%s ratio=%.3f regions=%d",
                 score, verdict, ratio, len(regions))
    return result
