"""inline_regions — the capped inline copy of a criterion's regions in the result."""

from __future__ import annotations

from common.vision import Region

from artifacts.settings import INLINE_REGIONS_MAX


def inline_regions(regions: list[Region]) -> tuple[list[dict], bool]:
    """``(the first INLINE_REGIONS_MAX regions as dicts, truncated?)``.

    The complete list is always in ``regions.json``; this is the copy that
    makes a single poll self-contained for the common case, rather than a
    5 MB result blob that makes ``GET /jobs`` slow.
    """
    return (
        [r.as_dict() for r in regions[:INLINE_REGIONS_MAX]],
        len(regions) > INLINE_REGIONS_MAX,
    )
