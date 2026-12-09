"""Pooling: a GUIDED mean — one unit's reference-guided calls judged as ONE answer (ZT-603 phase
7b, the user's rule C, 2026-12-04).

A guided criterion under ``options.reference.combine`` "mean" asks the model about the SAME page
several times, each call shown other examples. Those calls are not a level's members: they POOL
into one answer of the answer type, and that answer is judged exactly as ONE answer of the type
is — so a guided mean never reports a verdict no call supports, and its point always sits
inside its verdict's band. (An aggregate level's ``mean`` — pages, documents — is
``units.combining.combine``'s formula, untouched.)

    pool_readouts   readouts (a fast / adaptive criterion's guided readouts, each calibrated as
                    an unguided one first — decision A): every bucket's probability averaged
                    across the calls (a bucket a call lacks counts 0), then the type's OWN
                    single-readout rule on that averaged distribution, as if it were one
                    readout — a rating ``readout_rating`` (the band with the most mass, a tie
                    to the lower; the likeliest score inside it, a tie to the lower), a count
                    ``readout_count`` judged against ``pass.min`` (``judge_hits_llm``), a label
                    the mixture judged as one readout is (``units.combining.combine``'s label
                    mean IS that rule: P(pass) rounded first, ``judge_label``, the likeliest
                    label on the verdict's side — the first listed on a tie). Its confidence:
                    100 × the pooled mass on the verdict's band / side (a label without a
                    verdict: its label's), rounded.
    pool_stated     reasoned calls (each states one answer and one confidence, no
                    distribution): each call's confidence is SUPPORT for its own band — a
                    rating its verdict band, a count its side of ``pass.min``, a label its
                    stated label — and 0 for every other; each band's support is averaged
                    across the calls. Judged as one answer: the band with the most support
                    wins, a tie to the LOWER band (FAIL < MARGINAL < PASS) — among the bands
                    some call answered, so never a band no call stated; a judged label's
                    side is the side whose labels hold more support (a tie to FAIL), its label
                    the most supported label on that side (a tie to the first listed); an
                    unjudged label the most supported label (a tie to the first listed — a
                    levels' lower level). The point is the MEAN of the winning band's calls'
                    scores / counts (exact; a label's is its index), the confidence the
                    winning band's support (a judged label: its side's), rounded
                    (:func:`pooled_support`), and the reason call the winning band's call
                    whose score / count is nearest that mean (a label: the first that stated
                    it), the first on a tie — its model-written reason is reported, never one
                    the service writes.

A pool's unit carries NO rule: it is one answer's unit — a readout pool's averaged
distribution (its bands read off it), a reasoned pool's stated answer (a point; a label
one-hot) — and units' own judgement of it gives the pool's verdict (``verdict_of``). The calls'
own units stay in ``detail.reference.calls[].unit``.

Read by ``llm.confidence`` (a rating's guided mean: ``mean_readouts``, ``mean_stated``) and
``llm.answers`` (a hits / label answer's: ``guided_mean``). Imports the standard library,
``common.exactness``, ``scoring`` (``banding``, ``clamping``, ``settings``),
``units.distribution``, ``units.unit``, ``units.judging`` and ``units.combining`` only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Any, Mapping, Optional, Sequence

from common import exactness

from scoring import banding
from scoring import clamping as scoring_clamping
from scoring.settings import CONFIDENCE_MIN
from units.combining import combine
from units.distribution import Bucket, Dist, bucket_order
from units.judging import (
    bands,
    judge_hits_llm,
    judge_rating,
    label_confidence,
    rating_bands,
    readout_count,
    readout_rating,
)
from units.unit import Unit, hits_unit, label_unit, rating_unit


@dataclass(frozen=True)
class Pool:
    """A guided mean's calls judged as one answer.

    Attributes:
        unit:        The pool's unit (no rule): a readout pool's point and averaged
                     distribution; a reasoned pool's point (a label one-hot).
        verdict:     PASS / MARGINAL / FAIL (a label, a count: PASS / FAIL); None for a label
                     without a verdict.
        confidence:  0-100: a readout pool's mass on the verdict's band / side (an unjudged
                     label: its label's), a reasoned pool's winning band's support — rounded.
        calls:       The calls the confidence sums: a reasoned pool's winning band's (a judged
                     label: its verdict side's; an unjudged one: its label's); every call of a
                     readout pool.
        reason_call: A reasoned pool's call whose reason is reported (the winning band's call
                     nearest its mean; a label's first call that stated it); None for readouts
                     (their reason is the service's sentence over the pool).
    """

    unit: Unit
    verdict: Optional[str]
    confidence: int
    calls: tuple[int, ...]
    reason_call: Optional[int] = None


def _members(members: Sequence[Unit]) -> tuple[list[Unit], str]:
    members = list(members)
    if not members:
        raise ValueError("pool: no calls")
    type_ = members[0].type
    if any(u.type != type_ for u in members):
        raise ValueError("pool: calls of mixed answer types")
    if type_ == "value":
        raise ValueError("pool: a value answer has no mean (any / all keep a call whole)")
    return members, type_


def _averaged(members: Sequence[Unit]) -> Dist:
    """Each bucket's probability averaged across the calls' distributions (a bucket a call does
    not hold counts 0 for it) — the pool's distribution, never renormalised (an average of
    distributions is one)."""
    k = len(members)
    parts: dict[tuple[Fraction, Optional[Fraction]], list[float]] = {}
    for u in members:
        for b in u.dist:
            parts.setdefault((b.lo, b.hi), []).append(b.p)
    return tuple(sorted((Bucket(lo, hi, math.fsum(ps) / k) for (lo, hi), ps in parts.items()),
                        key=bucket_order))


def pool_readouts(members: Sequence[Unit], block: Optional[Mapping[str, Any]], *,
                  judged: bool = True, pass_indexes: Optional[Sequence[int]] = None,
                  cap: Optional[int] = None) -> Pool:
    """Several READOUTS' units (rating, hits or label — each calibrated as an unguided readout
    first) judged as ONE readout of their averaged distribution (module docstring). ``block``
    is the criterion's pass block (a rating's rating block; a hits ``{min}``; None for a label
    without a verdict), ``pass_indexes`` a judged label's pass labels, ``cap`` a hits readout
    scheme's "C or more" count (``readout_count``).

    Raises:
        ValueError: No calls, calls of mixed types, a value (no mean), a judged label without
            its ``pass_indexes``.
    """
    members, type_ = _members(members)
    calls = tuple(range(len(members)))
    if type_ == "label":
        # units.combining.combine's label mean is the single-readout rule on the mixture
        # (llm.answers.rate_label's _judge: P(pass) rounded first, the likeliest label on the
        # verdict's side, the first listed on a tie) — the pool is that, untagged.
        unit = replace(combine(members, "mean", judged=judged, pass_indexes=pass_indexes),
                       rule=None)
        verdict = ("PASS" if unit.passed else "FAIL") if judged else None
        return Pool(unit, verdict, label_confidence(unit), calls)
    if block is None:
        raise ValueError(f"pool: a {type_} readout pool needs its pass block")
    dist = _averaged(members)
    if type_ == "rating":
        score, verdict = readout_rating(dist, block)
        unit = rating_unit(score, dist)
        return Pool(unit, verdict, scoring_clamping.percent(rating_bands(dist, block)[verdict]), calls)
    best = readout_count(dist, cap)
    unit = hits_unit(best.lo, dist, censored=best.hi is None)
    _, verdict = judge_hits_llm(best.lo, block)
    return Pool(unit, verdict, scoring_clamping.percent(bands(unit, block)[verdict]), calls)


def pooled_support(values: Sequence[Any], calls: Sequence[int], n: int) -> int:
    """A reasoned pool's band support as reported: the ``values`` (each call's 0-100 number)
    of ``calls`` summed and averaged over ALL ``n`` calls (the other calls give this band 0),
    exact, then rounded (``round``: half to even) and clamped to 0-100
    (``scoring.clamping.clamp_confidence``; an int, always read)."""
    total = sum((exactness.exact(values[i]) for i in calls), Fraction(0)) / n
    confidence, _ = scoring_clamping.clamp_confidence(round(total), unreadable=CONFIDENCE_MIN)
    return confidence


def _winner(names: Sequence[str], support: Mapping[str, Fraction]) -> str:
    """The band with the most support among those some call answered (``support``'s keys),
    ``names`` low to high — the first, i.e. the LOWER band, on a tie."""
    return max([name for name in names if name in support], key=lambda name: support[name])


def pool_stated(members: Sequence[Unit], support: Sequence[Any], block: Optional[Mapping[str, Any]],
                *, judged: bool = True, pass_indexes: Optional[Sequence[int]] = None) -> Pool:
    """Several REASONED calls' units (rating, hits or label — each a stated answer) and each
    call's confidence (``support``, 0-100: its headline) judged as ONE answer by support
    (module docstring). ``block`` / ``pass_indexes`` as :func:`pool_readouts`.

    Raises:
        ValueError: No calls, calls of mixed types, a value (no mean), a support count that is
            not the calls', a judged label without its ``pass_indexes``.
    """
    members, type_ = _members(members)
    n = len(members)
    if len(support) != n:
        raise ValueError(f"pool: {len(support)} supports for {n} calls")
    weight = [exactness.exact(s) for s in support]
    if type_ == "label":
        stated = [int(u.point) for u in members]
        per_label: dict[int, Fraction] = {}
        for i, j in enumerate(stated):
            per_label[j] = per_label.get(j, Fraction(0)) + weight[i]
        kind = members[0].kind
        if judged:
            if pass_indexes is None:
                raise ValueError("pool: a judged label pool needs its pass_indexes")
            inside = set(pass_indexes)
            side_of = ["PASS" if j in inside else "FAIL" for j in stated]
            sides: dict[str, Fraction] = {}
            for i, side in enumerate(side_of):
                sides[side] = sides.get(side, Fraction(0)) + weight[i]
            verdict = _winner(("FAIL", "PASS"), sides)
            label = min((j for j in per_label if (j in inside) == (verdict == "PASS")),
                        key=lambda j: (-per_label[j], j))
            calls = tuple(i for i in range(n) if side_of[i] == verdict)
            unit = label_unit(label, {label: 1.0}, kind=kind, passed=verdict == "PASS",
                              p_pass=1.0 if verdict == "PASS" else 0.0)
        else:
            verdict = None
            label = min(per_label, key=lambda j: (-per_label[j], j))
            calls = tuple(i for i in range(n) if stated[i] == label)
            unit = label_unit(label, {label: 1.0}, kind=kind)
        reason_call = next(i for i in range(n) if stated[i] == label)
        return Pool(unit, verdict, pooled_support(weight, calls, n), calls, reason_call)
    if block is None:
        raise ValueError(f"pool: a {type_} pool needs its pass block")
    if type_ == "rating":
        names = (
            ("FAIL", "PASS") if len(banding.rating_lines(block)) == 1
            else tuple(reversed(banding.BANDS))
        )
        band_of = [judge_rating(u.point, block) for u in members]
    else:
        names = ("FAIL", "PASS")
        band_of = [judge_hits_llm(u.point, block)[1] for u in members]
    per_band: dict[str, Fraction] = {}
    for i, band in enumerate(band_of):
        per_band[band] = per_band.get(band, Fraction(0)) + weight[i]
    verdict = _winner(names, per_band)
    calls = tuple(i for i in range(n) if band_of[i] == verdict)
    point = sum((exactness.exact(members[i].point) for i in calls), Fraction(0)) / len(calls)
    reason_call = min(calls, key=lambda i: (abs(exactness.exact(members[i].point) - point), i))
    unit = (rating_unit(point) if type_ == "rating"
            else hits_unit(point, censored=any(members[i].censored for i in calls)))
    return Pool(unit, verdict, pooled_support(weight, calls, n), calls, reason_call)
