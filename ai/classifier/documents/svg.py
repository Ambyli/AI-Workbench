"""SVG <image> inlining at submit (opt-in): resolve_svg_images, one image fetch, the warning URL
cut, and the submit-side pass over the request's documents (_inline_svg_images).
"""

from __future__ import annotations

import asyncio
import base64
from typing import Optional

from common import net
from common.documents import IMAGE_CONTENT_TYPES, find_external_refs, image_format, replace_refs
from common.net import BlockedURLError, FetchError

# A module, not names: SVG_FETCH_IMAGES, SVG_FETCH_MAX_IMAGES and SVG_WARNING_URL_MAX_CHARS
# are read at call time, so a test (or a future live-reload) can change them without
# re-importing this module.
from documents import settings as documents_settings
from documents.receipt import SubmittedDocument
from documents.settings import (
    BLOCKED_NETWORKS,
    FETCH_USER_AGENT,
    SVG_FETCH_MAX_BYTES,
    SVG_FETCH_TIMEOUT_S,
)
from service.log import logger


def _short(url: str) -> str:
    if len(url) <= documents_settings.SVG_WARNING_URL_MAX_CHARS:
        return url
    return url[:documents_settings.SVG_WARNING_URL_MAX_CHARS] + "…"


async def _fetch_svg_image(url: str) -> tuple[Optional[str], Optional[str]]:
    """One external image → ``(data_uri, None)``, or ``(None, reason)``.

    Never raises: every way a fetch can go wrong is a reason string, because
    one unreachable logo must not fail the request it is decoration on.
    """
    if not url.lower().startswith(("http://", "https://")):
        # A relative path or file:// would be resolved against nothing we
        # are willing to read; validate_url would refuse it anyway, but this
        # says so in words a caller recognises.
        return None, "not an http(s) URL"
    try:
        body = await net.fetch_url(
            url,
            timeout=SVG_FETCH_TIMEOUT_S,
            deadline=SVG_FETCH_TIMEOUT_S,
            max_bytes=SVG_FETCH_MAX_BYTES,
            blocked_networks=BLOCKED_NETWORKS,
            headers={"User-Agent": FETCH_USER_AGENT},
        )
    except BlockedURLError as exc:
        return None, f"blocked: {str(exc).rstrip('.')}"
    except FetchError as exc:
        return None, exc.reason
    except Exception as exc:  # belt and braces — see the docstring
        logger.warning("resolve_svg_images: unexpected error fetching %s: %r", url[:120], exc)
        return None, "fetch failed"
    # PNG / JPEG by the bytes, nothing else: not a nested SVG (which would
    # need its own pass), not an HTML error page served with a 200, and not a
    # HEIC/HEIF/AVIF photo either — MuPDF draws only JPEG and PNG data: images.
    fmt = image_format(body)
    if fmt not in ("jpeg", "png"):
        return None, "not a PNG or JPEG image"
    mime = IMAGE_CONTENT_TYPES[fmt]
    return f"data:{mime};base64,{base64.b64encode(body).decode('ascii')}", None


async def resolve_svg_images(raw: bytes) -> tuple[bytes, list[str]]:
    """Fetch an SVG's external ``<image>`` links and inline them — at submit.

    MuPDF never fetches, so without this an ``<image href="https://…">`` is a
    blank region. With CLASSIFIER_SVG_FETCH_IMAGES on, the endpoints call
    this BEFORE queueing (``jobs.payloads`` keeps the worker off the
    network), and every external ``<image>`` reference ends up one of two
    things:

      * fetched — its href rewritten to a ``data:`` URI, which MuPDF draws;
      * not — its href rewritten to ``""`` (drawn as nothing, exactly as
        before) and a warning naming the reason:
        ``external image not fetched (<reason>): <url>``.

    Either way the loader no longer sees it as external, so its own
    "not rendered" warning fires only for what this does not handle
    (``<use>``, ``<feImage>``) — no reference is reported twice.

    Limits (``documents.settings`` SVG_FETCH_*): at most
    CLASSIFIER_SVG_FETCH_MAX_IMAGES DISTINCT URLs — the same logo referenced
    five times is one fetch — the rest are blanked with an "over the limit"
    warning; each fetch bounded by CLASSIFIER_SVG_FETCH_MAX_BYTES and
    CLASSIFIER_SVG_FETCH_TIMEOUT_S, SSRF-checked, no redirects; all of them
    concurrently, so the added submit latency is about one timeout.

    Args:
        raw: The SVG bytes as submitted.

    Returns:
        ``(rewritten_bytes, warnings)`` — ``raw`` itself and ``[]`` when the
        file has no external ``<image>``.
    """
    refs = [r for r in find_external_refs(raw) if r.tag == "image"]
    if not refs:
        return raw, []

    distinct: list[str] = []
    for ref in refs:
        if ref.url not in distinct:
            distinct.append(ref.url)
    to_fetch = distinct[:documents_settings.SVG_FETCH_MAX_IMAGES]
    outcomes = await asyncio.gather(*(_fetch_svg_image(url) for url in to_fetch))
    by_url: dict[str, tuple[Optional[str], Optional[str]]] = dict(zip(to_fetch, outcomes))
    over_limit = f"over the {documents_settings.SVG_FETCH_MAX_IMAGES}-image limit"

    replacements: dict = {}
    warnings: list[str] = []
    warned: set[str] = set()
    for ref in refs:
        data_uri, reason = by_url.get(ref.url, (None, over_limit))
        replacements[ref] = data_uri or ""
        if data_uri is None and ref.url not in warned:
            warned.add(ref.url)
            warnings.append(f"external image not fetched ({reason}): {_short(ref.url)}")
    fetched = sum(1 for d, _ in by_url.values() if d is not None)
    logger.info(
        "resolve_svg_images: %d <image> reference(s), %d distinct URL(s), %d fetched, "
        "%d not",
        len(refs), len(distinct), fetched, len(distinct) - fetched,
    )
    return replace_refs(raw, replacements), warnings


async def _inline_svg_images(submitted: list[SubmittedDocument]) -> None:
    """POST /assess's step 3b (``api.assess``): each SVG's external images fetched and inlined,
    in place.

    A no-op unless CLASSIFIER_SVG_FETCH_IMAGES is on. Every SVG — and every
    image inside each — is fetched concurrently, so the added submit latency
    is about one CLASSIFIER_SVG_FETCH_TIMEOUT_S however many SVGs the request
    carries (one after another, 20 SVGs could hold the submit for 20 of
    them). In flight at once: at most CLASSIFIER_MAX_ITEMS ×
    CLASSIFIER_SVG_FETCH_MAX_IMAGES, both caps the submit already enforced.
    """
    if not documents_settings.SVG_FETCH_IMAGES:
        return
    svgs = [d for d in submitted if d.kind == "svg"]
    outcomes = await asyncio.gather(*(resolve_svg_images(d.raw) for d in svgs))
    for d, (raw, warnings) in zip(svgs, outcomes):
        d.raw = raw
        d.warnings.extend(warnings)
