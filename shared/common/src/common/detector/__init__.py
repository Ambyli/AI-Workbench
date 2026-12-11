"""common.detector — the client of the open-vocabulary detector service (``ai/detector``).

    client    ``detect_page`` (one page image and every label wanted on it — chunked — to
              ``POST /detect``; boxes back as ``common.vision`` Regions in ORIGINAL page
              pixels), ``DetectorStats`` (what a job's calls did), ``DetectorUnavailable``
              (every failure, one sentence worded for a job's result) and ``url_host`` (a
              detector URL's ``host[:port]``, for reporting — credentials in the URL dropped)

The URL, the timeout, the chunk size and the score floor are the caller's: nothing is read from
the environment. httpx is imported at call time and the page image is encoded with
``common.vision.codec`` (OpenCV at call time) — the ``detector`` extra, or the consumer's own
httpx / OpenCV. A caller imports the module it means (``from common.detector import client``);
the names are also exported here. Used by ``classifier`` (its ``detector.client`` reads its
``DETECTOR_*`` settings and calls this).
"""

from .client import DetectorStats, DetectorUnavailable, detect_page, url_host

__all__ = ["DetectorStats", "DetectorUnavailable", "detect_page", "url_host"]
