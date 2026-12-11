"""The faces detector."""

from __future__ import annotations

import cv2

from opencv import _masking
from opencv.measurement import DetectorSpec, Measurement, cv_result, describes
from opencv.settings import (
    CV_FACE_MIN_NEIGHBORS_HIGH,
    CV_FACE_MIN_NEIGHBORS_LOW,
    CV_FACE_MIN_SIZE,
    CV_FACE_PASS_MIN_COUNT,
    CV_FACE_SCALE_FACTOR,
    CV_REGION_MAX_PER_DETECTOR,
)
from scoring.settings import SCORE_LO
from service.log import logger


@describes(DetectorSpec(
    technique="OpenCV Haar cascade",
    metric="faces_count",
    measurements={
        "faces_count": Measurement(
            "count", "Faces the score is based on: the strict pass's, else the loose pass's"
        ),
        "faces_high_count": Measurement(
            "count", "Faces found by the strict pass (min_neighbors_high); null when unavailable"
        ),
        "faces_low_count": Measurement(
            "count", "Faces found by the loose pass (min_neighbors_low); null when it did not run"
        ),
    },
    thresholds={"pass_at_or_above": "PASS at or above this many strict-pass faces"},
    parameters=("scale_factor", "min_neighbors_high", "min_neighbors_low", "min_size_px"),
    states={
        "high_confidence": "the strict pass found at least one face (PASS)",
        "low_confidence": "only the loose pass found a face (MARGINAL)",
        "none": "neither pass found a face (FAIL)",
        "unavailable": "the Haar cascade file is missing (FAIL, confidence 0)",
    },
    regions="one box per detected face",
))
def detect_faces(image) -> dict:
    """Detect frontal human faces using OpenCV's Haar cascade classifier.

    Uses the built-in haarcascade_frontalface_default.xml which ships with
    cv2.  No external model download is required.

    Score mapping:
        ≥1 face (minNeighbors=5, high confidence) → PASS     (score 10)
        1 face  (minNeighbors=3, lower confidence) → MARGINAL (score 5)
        0 faces                                    → FAIL     (score 1)
    """
    logger.debug("detect_faces: image shape=%s", image.shape)

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    face_cascade = cv2.CascadeClassifier(cascade_path)

    parameters = {
        "scale_factor": CV_FACE_SCALE_FACTOR,
        "min_neighbors_high": CV_FACE_MIN_NEIGHBORS_HIGH,
        "min_neighbors_low": CV_FACE_MIN_NEIGHBORS_LOW,
        "min_size_px": list(CV_FACE_MIN_SIZE),
    }
    if face_cascade.empty():
        logger.error("detect_faces: Haar cascade file not found at %s", cascade_path)
        return cv_result(
            detector="detect_faces",
            score=SCORE_LO, verdict="FAIL", confidence=0,
            reason="Haar cascade file not found — face detection unavailable",
            metric="faces_count",
            measurements={"faces_count": 0, "faces_high_count": None, "faces_low_count": None},
            parameters=parameters,
            state="unavailable",
            regions=[],
        )

    faces_high = face_cascade.detectMultiScale(
        gray,
        scaleFactor=CV_FACE_SCALE_FACTOR,
        minNeighbors=CV_FACE_MIN_NEIGHBORS_HIGH,
        minSize=CV_FACE_MIN_SIZE,
    )
    n_high = len(faces_high) if not isinstance(faces_high, tuple) else 0

    # The boxes that produced the score become the regions. The second,
    # looser pass only runs when the strict one found nothing, so the regions
    # always describe the detections the reported score is based on.
    boxes = faces_high if n_high >= CV_FACE_PASS_MIN_COUNT else ()
    # None, not 0, when the loose pass never ran: "not looked" and "looked and
    # found none" are different facts.
    n_low = None
    if n_high >= CV_FACE_PASS_MIN_COUNT:
        score, verdict, confidence = 10, "PASS", 85
        state, reason = "high_confidence", f"{n_high} face(s) detected (high confidence)"
    else:
        faces_low = face_cascade.detectMultiScale(
            gray,
            scaleFactor=CV_FACE_SCALE_FACTOR,
            minNeighbors=CV_FACE_MIN_NEIGHBORS_LOW,
            minSize=CV_FACE_MIN_SIZE,
        )
        n_low = len(faces_low) if not isinstance(faces_low, tuple) else 0
        if n_low >= CV_FACE_PASS_MIN_COUNT:
            score, verdict, confidence = 5, "MARGINAL", 55
            state = "low_confidence"
            reason = f"{n_low} possible face(s) detected (lower confidence)"
            boxes = faces_low
        else:
            score, verdict, confidence = 1, "FAIL", 80
            state, reason = "none", "No faces detected"

    regions = [
        _masking._box_region(x, y, w, h,
                             confidence="high" if n_high >= CV_FACE_PASS_MIN_COUNT else "low")
        for x, y, w, h in list(boxes)[:CV_REGION_MAX_PER_DETECTOR]
    ]
    result = cv_result(
        detector="detect_faces",
        score=score, verdict=verdict, confidence=confidence,
        reason=reason,
        metric="faces_count",
        measurements={
            # The faces the score is based on: the strict pass's, else the loose one's.
            "faces_count": n_high if n_high >= CV_FACE_PASS_MIN_COUNT else (n_low or 0),
            "faces_high_count": n_high,
            "faces_low_count": n_low,
        },
        thresholds={"pass_at_or_above": CV_FACE_PASS_MIN_COUNT},
        parameters=parameters,
        state=state,
        regions=regions,
    )
    logger.debug("detect_faces: returning score=%s verdict=%s regions=%d",
                 score, verdict, len(regions))
    return result
