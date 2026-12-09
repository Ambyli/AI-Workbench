"""A unit's distribution: its buckets (ZT-603 phase 3b).

:class:`Bucket` and ``Dist`` — a unit's own distribution of the quantity its verdict is read
from, every bucket kept, values exact — and the builders every producer makes one with:
:func:`from_buckets` (``(lo, hi, p)`` rows: a readout's, a measured one), :func:`from_probs`
(points) and :func:`point_dist` (one point); :func:`likeliest` reads the most probable bucket.
``index_probs`` reads a label distribution back as ``{index: p}``.

Read by the rest of ``units`` (``units.unit`` builds every unit's distribution here;
``units.judging``, ``units.combining`` and ``units.detail`` read label distributions with
:func:`index_probs` (as do the aggregator's label mean and ``llm.answers.guided_mean``),
``units.combining`` builds a label mean's mixture with :func:`from_probs`, and
``units.pooling`` averages a guided mean's calls' buckets, sorted by
``bucket_order``), ``llm.confidence`` (a measured score distribution as buckets) and
``llm.answers`` (a hits or label readout's). Imports the standard library and ``common``
(``exactness``, ``logprobs``) only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Callable, Mapping, Optional, Sequence

from common import exactness
from common.logprobs import Distribution


@dataclass(frozen=True)
class Bucket:
    """One bucket of a unit's distribution: the value ``lo`` (``hi == lo``), "``lo`` or more"
    (``hi`` None — a readout's "C or more", an unresolved digit branch), or an interval holding
    its mass somewhere inside (``lo < hi`` — a measured score group whose values straddle).
    Values exact; ``p`` the probability."""

    lo: Fraction
    hi: Optional[Fraction]
    p: float


# A unit's distribution: its buckets, sorted by (lo, hi) — a point before an interval at the
# same lo, an open bucket last — merged by (lo, hi), masses summing to 1.
Dist = tuple[Bucket, ...]


def bucket_order(b: Bucket) -> tuple:
    return (b.lo, b.hi is None, b.hi if b.hi is not None else b.lo)


def from_buckets(rows: Sequence[tuple[Any, Any, float]]) -> Dist:
    """A distribution from ``(lo, hi, p)`` rows (values exact; ``hi`` None "lo or more"):
    zero-mass rows dropped, equal ``(lo, hi)`` merged, masses renormalised.

    Raises:
        ValueError: No mass, a negative mass, or ``hi`` below ``lo``.
    """
    merged: dict[tuple[Fraction, Optional[Fraction]], float] = {}
    for lo, hi, p in rows:
        p = float(p)
        if p < 0:
            raise ValueError(f"a negative mass {p!r}")
        if p == 0:
            continue
        lo_ = exactness.exact(lo)
        hi_ = None if hi is None else exactness.exact(hi)
        if hi_ is not None and hi_ < lo_:
            raise ValueError(f"a bucket whose hi {hi!r} is below its lo {lo!r}")
        merged[(lo_, hi_)] = merged.get((lo_, hi_), 0.0) + p
    total = math.fsum(merged.values())
    if total <= 0:
        raise ValueError("a distribution with no mass")
    return tuple(sorted((Bucket(lo, hi, p / total) for (lo, hi), p in merged.items()), key=bucket_order))


def from_probs(probs: Mapping[Any, float]) -> Dist:
    """A distribution of points from ``{value: p}``."""
    return from_buckets([(v, v, p) for v, p in probs.items()])


def point_dist(value: Any) -> Dist:
    """One point: all the mass on ``value``."""
    v = exactness.exact(value)
    return (Bucket(v, v, 1.0),)


def likeliest(dist: Dist, *, among: Optional[Callable[[Bucket], bool]] = None) -> Optional[Bucket]:
    """The bucket with the most mass among ``among`` (default: every bucket), the lowest on a
    tie; None when none qualifies. A hits readout reads its point this way (``llm.answers.rate_hits``)."""
    pool = [b for b in dist if among is None or among(b)]
    if not pool:
        return None
    return min(pool, key=lambda b: (-b.p, bucket_order(b)))


def index_probs(dist: Dist) -> dict[int, float]:
    """A label distribution as ``{index: p}``."""
    probs: dict[int, float] = {}
    for b in dist:
        probs[int(b.lo)] = probs.get(int(b.lo), 0.0) + b.p
    return probs


def as_dist(dist: Distribution) -> Dist:
    """A measured score distribution as a unit's buckets (``Dist``): each value a point,
    each unresolved group the interval of its values (the mass is somewhere inside)."""
    rows = [(v, v, p) for v, p in dist.probs.items() if p > 0.0]
    rows += [(min(u.values), max(u.values), u.mass) for u in dist.unresolved if u.values and u.mass > 0.0]
    return from_buckets(rows)
