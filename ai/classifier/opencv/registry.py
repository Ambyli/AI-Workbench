"""REGISTRY (name -> detector function; imports every detector in its order) and get_detector
(exact, then fuzzy).
"""

from __future__ import annotations

import difflib
from typing import Callable

# The detector modules in the order they have always loaded in (the feature detectors, then the
# whole-page checks), not sorted: @describes keeps no global registry, so the load order is not
# observable; REGISTRY's rows below are the order GET /cv-detectors serves.
from opencv import _vegetation, _sky, _faces, _water, _lettering, _blur, _exposure
from opencv.settings import CV_NAME_FUZZY_CUTOFF
from service.log import logger

REGISTRY: dict[str, Callable] = {
    # System checks — also usable as cv_feature criteria
    "sharpness":           _blur.check_blur,
    "is sharp":            _blur.check_blur,
    "is blurry":           _blur.check_blur,
    "exposure":            _exposure.check_exposure,
    "proper exposure":     _exposure.check_exposure,
    "is exposed":          _exposure.check_exposure,
    # Feature detectors
    "has trees":           _vegetation.detect_vegetation,
    "has vegetation":      _vegetation.detect_vegetation,
    "has greenery":        _vegetation.detect_vegetation,
    "has plants":          _vegetation.detect_vegetation,
    "has sky":             _sky.detect_sky,
    "has faces":           _faces.detect_faces,
    "has people":          _faces.detect_faces,
    "has person":          _faces.detect_faces,
    "has water":           _water.detect_water,
    "has pool":            _water.detect_water,
    "has swimming pool":   _water.detect_water,
    "has text":            _lettering.detect_text,
    "has text regions":    _lettering.detect_text,
    "has writing":         _lettering.detect_text,
}


def get_detector(criterion_name: str) -> Callable | None:
    """Return the detector function for a criterion name, or None if unregistered.

    Resolution order:
      1. Exact match (case-insensitive, stripped).
      2. Fuzzy match via difflib at CV_NAME_FUZZY_CUTOFF (0.8) — typos and
         small variants only. The cutoff is deliberately high: at 0.6
         "has solar panels" resolved to the vegetation detector and
         "has meter" to the water detector, so an unrelated `cv` criterion
         was scored by the wrong detector with no warning.
      3. None — caller falls back to the detector service / LLM with a warning.

    Args:
        criterion_name: The criterion name as supplied by the caller.

    Returns:
        A detector callable, or None if no match is found.
    """
    lower = criterion_name.lower().strip()

    if lower in REGISTRY:
        logger.debug("get_detector: exact match '%s'", lower)
        return REGISTRY[lower]

    close = difflib.get_close_matches(
        lower, REGISTRY.keys(), n=1, cutoff=CV_NAME_FUZZY_CUTOFF
    )
    if close:
        logger.debug("get_detector: fuzzy match '%s' -> '%s'", lower, close[0])
        return REGISTRY[close[0]]

    logger.debug("get_detector: no detector found for '%s'", criterion_name)
    return None
