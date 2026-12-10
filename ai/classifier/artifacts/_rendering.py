"""What a layer shows, and the one layer renderer.

    visible_regions() — the subset a layer shows when the caller filtered
                        nothing: every region EXCEPT the LLM enforcement
                        loop's rejected attempts, which stay reachable at
                        ``?attempt=n``.
    render_layer()    — one layer's bytes, for the lazy renderer.

The bounded copy a criterion result carries is ``artifacts.inlining``.

Process flow position: both are read by ``artifacts.serving`` when it renders a
layer.
"""

from __future__ import annotations

from typing import Optional

from common.vision import PageGeometry, Region, render_png_layer, render_preview, render_svg

from artifacts import naming as artifacts_naming
from artifacts import store as artifacts_store
from artifacts.settings import PREVIEW_JPEG_QUALITY


def render_layer(
    job_id: str, fmt: str, geometry: PageGeometry, regions: list[Region]
) -> Optional[bytes]:
    """One layer's bytes; None for a preview when the base image is gone.

    Every layer — combined, per criterion, per attempt — is produced by this
    one function over some subset of regions.json, so a filtered view and
    the unfiltered file can never disagree. ``geometry.page`` is the item.
    """
    if fmt == "svg":
        return render_svg(geometry, regions).encode("utf-8")
    if fmt == "png":
        return render_png_layer(geometry, regions)
    base = artifacts_store.store.open(job_id, artifacts_naming.base_image_name(geometry.page))
    if base is None:
        return None
    return render_preview(base, geometry, regions, quality=PREVIEW_JPEG_QUALITY)


def visible_regions(regions) -> list[Region]:
    """The subset a layer shows when the caller filtered nothing.

    Every LLM enforcement-loop attempt is stored — that is the point of the
    loop — but a combined overlay showing three boxes for one criterion,
    two of which the loop itself rejected, is not a picture of anything. So
    the combined layers, and the ``?criterion=`` renders that carry no
    explicit ``attempt``, both show the ACCEPTED box only.

    Non-LLM regions are never filtered: they have no notion of an attempt.
    """
    return [
        r for r in regions
        if r.source != "llm" or r.attrs.get("accepted") is not False
    ]
