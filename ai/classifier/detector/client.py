"""The classifier's entry points into the open-vocabulary detector (`ai/detector`): this
container's detector settings, read at call time, on top of ``common.detector.client`` (the
HTTP client itself — the batching, the coordinates, DetectorUnavailable, DetectorStats).

The detector answers "where is X" for a free-text X. It is what lets a
`has bicycle` criterion — a `detector` criterion, or a `cv` criterion with no
OpenCV detector whose `options.fallback` is "detector" — come back with boxes
and a score that cost no tokens.

    is_configured()   — True when ``DETECTOR_URL`` is set (empty = the feature is off).
    status()          — the detector block of ``GET /document-kinds``.
    stats_block()     — a job's ``DetectorStats`` as its result's ``detector`` block.
    detect_page()     — ``common.detector.client.detect_page`` on this container's
                        detector: ``DETECTOR_URL``, ``DETECTOR_TIMEOUT_S``,
                        ``DETECTOR_MAX_LABELS_PER_CALL``, and ``DETECTOR_MIN_SCORE``
                        unless the criterion sets its own floor.

Each reads ``detector.settings.DETECTOR_URL`` at call time (a test points it at a stub
by setting that module attribute); the other three settings are read by name.

**The working image.** The page image sent is the ≤1000-px WORKING image (the one
the CV detectors and the LLM already see); ``common.detector.client`` rescales the
boxes into original page pixels. Sending the full original instead would mean a
second JPEG encode of a 12-megapixel photo per page for no extra accuracy — the
detector resizes to 1024 anyway.

**Failure is never fatal.** The detector is an optional enrichment on top of
a pipeline that already works. A connection refused, a timeout, a 503 while
the model loads, a garbled body — all of them become a
``common.detector.client.DetectorUnavailable``, which ``analysis.detector_eval``
turns into ``status: "error"`` for the ONE criterion that asked. A job never fails
because one criterion's dependency did. An empty ``DETECTOR_URL`` is one too,
worded here.

Process flow position: called from ``analysis.detector_eval`` — once per
detector-answered criterion, with that criterion's name as the one label.
"""

from __future__ import annotations

from common.detector import client as detector_service
from common.vision import PageGeometry, Region

from detector import settings as detector_settings
from detector.settings import (
    DETECTOR_MAX_LABELS_PER_CALL,
    DETECTOR_MIN_SCORE,
    DETECTOR_TIMEOUT_S,
)


def is_configured() -> bool:
    """True when ``DETECTOR_URL`` is set. Empty means the feature is off."""
    return bool(detector_settings.DETECTOR_URL)


def status() -> dict:
    """The detector block for ``GET /document-kinds``."""
    return {
        "configured": is_configured(),
        "url_host": detector_service.url_host(detector_settings.DETECTOR_URL),
        "min_score": DETECTOR_MIN_SCORE,
        "timeout_seconds": DETECTOR_TIMEOUT_S,
        "max_labels_per_call": DETECTOR_MAX_LABELS_PER_CALL,
    }


def stats_block(stats: detector_service.DetectorStats) -> dict:
    """A job's ``DetectorStats`` as its result's ``detector`` block: ``url_host`` is
    ``DETECTOR_URL``'s host."""
    return stats.as_dict(detector_settings.DETECTOR_URL)


async def detect_page(
    working_image,
    labels: list[str],
    geometry: PageGeometry,
    *,
    min_score: float = DETECTOR_MIN_SCORE,
    stats: detector_service.DetectorStats | None = None,
) -> dict[str, list[Region]]:
    """Boxes for every label on one page, in ORIGINAL page pixels —
    ``common.detector.client.detect_page`` on this container's detector.

    Args:
        working_image: The ≤1000-px BGR page image (the working image — see above).
        labels:        Criterion names to look for. Order is preserved; the
                       detector echoes each label back exactly.
        geometry:      That page's frame, for the rescale.
        min_score:     Confidence floor sent as the detector's `threshold`.
        stats:         Accumulator to record the call in, if the caller wants
                       one. Mutated in place.

    Returns:
        ``{label: [Region, ...]}`` with an entry for EVERY requested label —
        an empty list means "looked, found none", which is a different answer
        from a missing key.

    Raises:
        DetectorUnavailable (``common.detector.client``): Not configured,
            unreachable, or an unusable response. Callers catch this and carry
            on without regions.
    """
    if not detector_settings.DETECTOR_URL:
        raise detector_service.DetectorUnavailable(
            "the open-vocabulary detector is not configured on this container "
            "(DETECTOR_URL is empty)"
        )
    return await detector_service.detect_page(
        detector_settings.DETECTOR_URL,
        working_image,
        labels,
        geometry,
        min_score=min_score,
        timeout_s=DETECTOR_TIMEOUT_S,
        max_labels_per_call=DETECTOR_MAX_LABELS_PER_CALL,
        stats=stats,
    )
