"""Client for the open-vocabulary detector service (``ai/detector``).

The detector answers "where is X" for a free-text X: an image and a list of
labels to its ``POST /detect``, boxes back.

    DetectorUnavailable   — the one exception this module raises: the detector
                            could not be reached, answered an error, or sent a
                            body that cannot be read. Its message is a
                            caller-facing sentence written for a job ("… — no
                            source="detector" regions were produced for this
                            job."): this client's caller runs jobs.
    detect_page()         — one HTTP call per chunk of labels: one page image,
                            every label for that page, boxes back in ORIGINAL
                            page pixels.
    DetectorStats         — what a job's calls did, for a result's ``detector``
                            block.
    url_host()            — a detector URL's ``host[:port]``, for reporting (any
                            ``user:password@`` in it dropped).

**Batching.** One call per page image, carrying every label wanted for that
page. The detector embeds each label as its own text query, so N labels in
one call cost about the same as N calls — but one call pays the image encode,
the HTTP round trip, and the GPU lock once instead of N times. Lists longer
than ``max_labels_per_call`` are split (the detector caps a list with its own
``DETECTOR_MAX_LABELS``).

**Coordinates.** The page image sent is the caller's WORKING image (the
classifier's ≤1000-px one, which its CV detectors and its LLM already see), so
boxes come back in working pixels and are rescaled into original page pixels
here, through the same ``common.vision.rescale_region`` every other region
source uses.

The caller supplies the URL, the timeout, the chunk size and the score floor;
this module reads no setting. httpx is imported at call time (the ``detector``
extra); the image is encoded with ``common.vision.codec.encode_png`` (OpenCV at
call time). Logs through its own logger. Used by ``classifier``
(``detector.client``).
"""

from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional
from urllib.parse import urlparse

from ..net.fetch import error_detail
from ..vision import PageGeometry, Region, codec, rescale_region

if TYPE_CHECKING:  # pragma: no cover - typing only
    import httpx

logger = logging.getLogger(__name__)


class DetectorUnavailable(RuntimeError):
    """The detector could not answer.

    Carries a caller-facing sentence — the classifier puts it verbatim in a
    criterion's ``error`` — so it names the service and the reason without
    leaking a stack trace into a job result. Every sentence ends "— no
    source="detector" regions were produced for this job.": it is worded for a
    caller that runs jobs, as the classifier does.
    """


@dataclass
class DetectorStats:
    """What a job did with the detector, for the result's ``detector`` block.

    ``calls`` counts HTTP requests, not labels: a page with 20 labels and a
    cap of 16 is two calls. ``elapsed_ms`` is the detector's own reported
    inference time summed, not wall clock — the difference between the two is
    network and queueing, which is not the detector's cost to report.
    """

    model: str | None = None
    device: str | None = None
    calls: int = 0
    labels: int = 0
    detections: int = 0
    elapsed_ms: float = 0.0
    errors: list[str] = field(default_factory=list)

    def as_dict(self, url: Optional[str]) -> dict:
        """The block; its ``url_host`` is :func:`url_host` of ``url``, where the calls went."""
        return {
            "url_host": url_host(url),
            "model": self.model,
            "device": self.device,
            "calls": self.calls,
            "labels": self.labels,
            "detections": self.detections,
            "elapsed_ms": round(self.elapsed_ms, 1),
            "errors": list(self.errors),
        }


def url_host(url: Optional[str]) -> str | None:
    """A detector ``url``'s ``host[:port]`` for reporting, never its path; None without a URL,
    and ``url`` itself, less any ``user:password@``, when it has no netloc (a bare ``detector``).

    Any ``user:password@`` the URL carries is dropped — everything up to the last ``@`` of the
    netloc, as ``urllib`` splits it, or of the part before the first ``/``, ``?`` or ``#`` of a
    URL without one — so credentials never reach what reports this: every
    :class:`DetectorUnavailable` sentence, :meth:`DetectorStats.as_dict`, and the callers that
    publish those (the classifier's job results and ``GET /document-kinds``). Percent-encode a
    ``/``, ``?`` or ``#`` in a password, as RFC 3986 requires: unencoded, it ends the netloc
    early, so the text before it is reported, and httpx either refuses the URL or — when that
    text after the ``:`` is digits or empty — reads it as a port and sends the request (and logs
    its URL, the rest of the password included) to the user name as the host.
    """
    if not url:
        return None
    netloc = urlparse(url).netloc
    if netloc:
        return netloc.rpartition("@")[2]
    head = re.split(r"[/?#]", url, maxsplit=1)[0]
    return head.rpartition("@")[2] + url[len(head):]


async def detect_page(
    url: str,
    working_image,
    labels: list[str],
    geometry: PageGeometry,
    *,
    min_score: float,
    timeout_s: float,
    max_labels_per_call: int,
    stats: DetectorStats | None = None,
    transport: Optional["httpx.AsyncBaseTransport"] = None,
) -> dict[str, list[Region]]:
    """Boxes for every label on one page, in ORIGINAL page pixels.

    Steps:
      1. Encode the working page image once, however many calls it takes.
      2. Call ``POST {url}/detect`` with up to ``max_labels_per_call`` labels
         at a time, as JSON+base64 (one body shape, no multipart assembly).
      3. Turn each box into a ``Region`` with ``source="detector"`` and
         ``attrs.detector_score``, and rescale it out of working pixels.

    Args:
        url:           The detector's base URL (``http://detector:8000``, no
                       trailing slash). A ``user:password@`` in it is sent as
                       HTTP Basic auth, never in the URL httpx logs.
        working_image: The BGR page image the boxes are found on.
        labels:        What to look for. Order is preserved; the detector
                       echoes each label back exactly.
        geometry:      That page's frame, for the rescale.
        min_score:     Confidence floor, sent as the detector's ``threshold``
                       and applied again to what comes back.
        timeout_s:     One call's timeout (its connect part at most 10 s).
        max_labels_per_call: Labels per request; a longer list is split.
        stats:         Accumulator to record the calls in, if the caller wants
                       one. Mutated in place.
        transport:     An httpx transport for the client (tests); None =
                       httpx's own.

    Returns:
        ``{label: [Region, ...]}`` with an entry for EVERY requested label —
        an empty list means "looked, found none", which is a different answer
        from a missing key. No labels: ``{}``, and no call.

    Raises:
        DetectorUnavailable: The image could not be encoded, the detector
            could not be reached or answered an error status, or its response
            could not be read.
    """
    if not labels:
        return {}
    import httpx

    # Step 1 — encode once.
    png = codec.encode_png(working_image, error=DetectorUnavailable,
                           message="Could not encode the page image for the detector.")
    image_b64 = base64.b64encode(png).decode("ascii")
    timeout = httpx.Timeout(timeout_s, connect=min(10.0, timeout_s))
    # A user:password@ in the URL goes as Basic auth instead — the same Authorization header
    # httpx would build from it — so httpx's request log, which prints the URL, never shows it.
    base, auth = url, None
    parsed = httpx.URL(url)
    if parsed.username or parsed.password:
        base = str(parsed.copy_with(username=None, password=None))
        auth = httpx.BasicAuth(parsed.username, parsed.password)
    regions: dict[str, list[Region]] = {label: [] for label in labels}

    # Step 2 — one call per chunk of labels.
    chunks = [
        labels[i : i + max_labels_per_call]
        for i in range(0, len(labels), max_labels_per_call)
    ]
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
            for chunk in chunks:
                response = await client.post(
                    f"{base}/detect",
                    json={
                        "image": {"data": image_b64, "type": "base64"},
                        "labels": chunk,
                        "threshold": min_score,
                    },
                    auth=auth,
                )
                response.raise_for_status()
                body = response.json()
                _merge_page_result(body, chunk, geometry, regions, min_score, stats)
    except httpx.HTTPStatusError as exc:
        detail = error_detail(exc.response)
        raise DetectorUnavailable(
            f"The detector at {url_host(url)} answered "
            f"{exc.response.status_code}{detail} — no source=\"detector\" "
            "regions were produced for this job."
        )
    except httpx.HTTPError as exc:
        raise DetectorUnavailable(
            f"The detector at {url_host(url)} could not be reached "
            f"({type(exc).__name__}: {exc}) — no source=\"detector\" regions "
            "were produced for this job."
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise DetectorUnavailable(
            f"The detector at {url_host(url)} returned an unusable response "
            f"({type(exc).__name__}: {exc}) — no source=\"detector\" regions "
            "were produced for this job."
        )

    logger.info(
        "detect_page: page %d, %d label(s) in %d call(s) -> %s",
        geometry.page,
        len(labels),
        len(chunks),
        {label: len(found) for label, found in regions.items()},
    )
    return regions


def _merge_page_result(
    body: dict,
    chunk: list[str],
    geometry: PageGeometry,
    regions: dict[str, list[Region]],
    min_score: float,
    stats: DetectorStats | None,
) -> None:
    """Fold one ``/detect`` response into the page's region map.

    The score filter is applied again here even though it was sent as the
    detector's ``threshold``: a future family might round or clamp
    differently, and "every region in this list is at or above min_score" is
    a promise a caller scores against (the classifier's
    ``analysis.detector_eval``).
    """
    by_label = body.get("by_label") or {}
    if stats is not None:
        stats.model = body.get("model") or stats.model
        stats.device = body.get("device") or stats.device
        stats.calls += 1
        stats.labels += len(chunk)
        stats.elapsed_ms += float(body.get("elapsed_ms") or 0.0)

    for label in chunk:
        for item in by_label.get(label) or []:
            box = item.get("box") or []
            score = float(item.get("score") or 0.0)
            if len(box) != 4 or score < min_score:
                continue
            x1, y1, x2, y2 = (float(v) for v in box)
            region = Region(
                page=geometry.page,
                kind="box",
                points=[(x1, y1), (x2, y2)],
                label=label,
                score=score,
                source="detector",
                attrs={"detector_score": round(score, 4)},
            )
            # Step 3 — working pixels → original page pixels, the same
            # transform every other region source goes through.
            regions[label].append(
                rescale_region(region, geometry.working_scale, geometry)
            )
            if stats is not None:
                stats.detections += 1
