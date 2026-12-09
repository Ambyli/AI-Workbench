"""Judging: the ONE place a verdict is read off a unit (ZT-603 phase 3b).

Per answer type: :func:`judge_rating` (a score under the criterion's rating pass block —
``scoring.banding.verdict_from_score``), :func:`judge_hits_llm` (an llm count against ``pass.min``),
:func:`judge_hits_text` (the text rubric, its 4-6 near miss MARGINAL) and :func:`rate_closeness`
(a text rating), :func:`judge_label` (PASS iff the ROUNDED P(pass) is over
``units.settings.LABEL_PASS_ABOVE``, never MARGINAL), :func:`judge_value` (PASS iff the value
was found, never MARGINAL); per unit: :func:`verdict_of` (its point's verdict), :func:`bands` /
:func:`rating_bands` (P(each verdict), read from the unit's own distribution),
:func:`label_confidence`; per READOUT distribution: :func:`readout_rating` (a rating readout's
score and verdict) and :func:`readout_count` (a hits readout's count bucket) — one readout's
rule, which a guided mean's pool reads too (``units.pooling``); and :func:`normalised_score` (a
rating mapped onto the default bands).

Read by the evaluators (``analysis.text_eval``, ``references``), the aggregator, the weighting,
``api.reference_schemas``, ``references.render``, ``llm.answers`` / ``llm.validate`` /
``llm.confidence`` — and by ``units.combining`` (:func:`judge_label`, a label mean's verdict),
``units.pooling`` (a guided mean's pool judged as one answer) and ``units.detail``
(:func:`bands`). Imports the standard library, ``common.exactness``, ``scoring``
(``banding``, ``clamping``, ``settings``), ``vocabulary.taxonomy``, ``units.answering``,
``units.distribution``, ``units.settings`` and ``units.unit`` only.
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Any, Mapping, Optional, Sequence

from common import exactness

from scoring import banding
from scoring import clamping as scoring_clamping
from scoring.settings import (
    DEFAULT_RATING_PASS,
    SCORE_HI,
    SCORE_LO,
    SCORE_MARGINAL_MIN,
    SCORE_PASS_MIN,
)
from units import answering
from units.distribution import Bucket, Dist, _index_probs, likeliest
from units.settings import DETAIL_FLOAT_DECIMALS, FUZZY_CREDIT_FLOOR, LABEL_PASS_ABOVE
from units.unit import Unit
from vocabulary.taxonomy import HITS_DEFAULT_PASS_MIN


def judge_rating(score: Any, rating_pass_block: Mapping[str, Any]) -> str:
    """A rating's verdict: ``scoring.banding.verdict_from_score`` under the criterion's rating
    pass block (exact, unrounded)."""
    return banding.verdict_from_score(score, rating_pass_block)


def judge_hits_llm(count: Any, hits_pass: Mapping[str, Any]) -> tuple[int, str]:
    """An llm hits answer's ``(score, verdict)``: PASS (``SCORE_HI``) iff ``count >= min``,
    else FAIL (``SCORE_LO``)."""
    return ((SCORE_HI, "PASS") if exactness.exact(count) >= exactness.exact(hits_pass["min"])
            else (SCORE_LO, "FAIL"))


def _near_miss(best_ratio: float, threshold: float) -> int:
    """The fuzzy near-miss score, 1 to just under the PASS line — the text rubric's own
    formula (``analysis.text_eval``), float arithmetic as it has always run."""
    near_miss_top = SCORE_PASS_MIN - 1
    span = max(1e-6, threshold - FUZZY_CREDIT_FLOOR)
    closeness = min(1.0, (best_ratio - FUZZY_CREDIT_FLOOR) / span)
    return max(SCORE_LO, min(near_miss_top, int(round(SCORE_LO + (near_miss_top - SCORE_LO) * closeness))))


def _hits_min(opts: Mapping[str, Any]) -> Any:
    block = answering._field(opts.get("answer"), "pass") or {}
    return block.get("min") if block.get("min") is not None else HITS_DEFAULT_PASS_MIN


def judge_hits_text(count: Any, best_ratio: Any, opts: Mapping[str, Any]) -> tuple[int, str]:
    """The text hits rubric's ``(score, verdict)`` for any count against ``pass.min``
    (today's scores): ``SCORE_HI`` at or over it; a fuzzy shortfall or miss with a best ratio
    at or over ``FUZZY_CREDIT_FLOOR`` the near-miss score (1-6); else ``SCORE_LO``. The verdict
    is read under the DEFAULT bands — the rubric's scores are the scale's, so a near miss of 4-6
    is MARGINAL."""
    if exactness.exact(count) >= exactness.exact(_hits_min(opts)):
        score = SCORE_HI
    elif opts.get("match") == "fuzzy" and float(best_ratio or 0) >= FUZZY_CREDIT_FLOOR:
        score = _near_miss(float(best_ratio), float(opts["fuzzy_threshold"]))
    else:
        score = SCORE_LO
    return score, judge_rating(score, DEFAULT_RATING_PASS)


def rate_closeness(best_ratio: Any, opts: Mapping[str, Any]) -> Any:
    """A text RATING: how close the best match comes, unrounded. contains / exact / regex:
    ``SCORE_HI`` on a full match, else ``SCORE_LO``. fuzzy: at or over the threshold ``t``,
    ``7 + 3·(r − t)/(1 − t)`` (``SCORE_PASS_MIN`` at the threshold, ``SCORE_HI`` at 1.0 — the
    scale, whatever the pass block says); a near miss, today's 1-6; below
    ``FUZZY_CREDIT_FLOOR``, ``SCORE_LO``. ``r`` and ``t`` as the decimals shown / sent."""
    r = exactness.exact(best_ratio or 0)
    if opts.get("match") != "fuzzy":
        return SCORE_HI if r >= 1 else SCORE_LO
    t = exactness.exact(opts["fuzzy_threshold"])
    if r >= t:
        return SCORE_HI if t >= 1 else SCORE_PASS_MIN + (SCORE_HI - SCORE_PASS_MIN) * (r - t) / (1 - t)
    if float(r) >= FUZZY_CREDIT_FLOOR:
        return _near_miss(float(r), float(t))
    return SCORE_LO


def judge_label(p_pass: float) -> tuple[int, str]:
    """A judged label's ``(score, verdict)``: PASS (``SCORE_HI``) iff P(pass), ROUNDED to
    ``DETAIL_FLOAT_DECIMALS`` first, is over ``LABEL_PASS_ABOVE``; else FAIL (``SCORE_LO``) —
    never MARGINAL (phase 3)."""
    return (SCORE_HI, "PASS") if round(float(p_pass), DETAIL_FLOAT_DECIMALS) > LABEL_PASS_ABOVE else (SCORE_LO, "FAIL")


def judge_value(found: bool) -> tuple[int, str]:
    """A value answer's ``(score, verdict)``: PASS (``SCORE_HI``) iff the value was found on the
    page, else FAIL (``SCORE_LO``) — never MARGINAL. The ONE place a value's verdict is read."""
    return (SCORE_HI, "PASS") if found else (SCORE_LO, "FAIL")


def normalised_score(score: Any, rating_pass_block: Mapping[str, Any]) -> Fraction:
    """A rating mapped piecewise-linearly from its own bands onto the default ones:
    PASS ``[min, 10] → [7, 10]``, MARGINAL ``[marginal_min, min) → [4, 7)`` (skipped when the
    lines are equal), FAIL ``[1, marginal_min) → [1, 4)`` (none when ``marginal_min`` is 1);
    the identity at the default block; monotone."""
    s = exactness.exact(score)
    m, mm = (exactness.exact(rating_pass_block["min"]),
             exactness.exact(rating_pass_block["marginal_min"]))
    if s >= m:
        if m >= SCORE_HI:
            return Fraction(SCORE_HI)
        return SCORE_PASS_MIN + (SCORE_HI - SCORE_PASS_MIN) * (s - m) / (SCORE_HI - m)
    if s >= mm:
        return SCORE_MARGINAL_MIN + (SCORE_PASS_MIN - SCORE_MARGINAL_MIN) * (s - mm) / (m - mm)
    return SCORE_LO + (SCORE_MARGINAL_MIN - SCORE_LO) * (s - SCORE_LO) / (mm - SCORE_LO)


def _band_masses(dist: Dist, cuts: Sequence[Fraction], names: Sequence[str]) -> dict[str, float]:
    """The mass wholly inside each band between ``cuts`` (``names`` low to high, one more than
    the cuts) and ``unsettled`` — the mass of buckets that straddle a cut (an interval, or an
    open "lo or more", reaching across a line), never guessed."""
    def band(x: Fraction) -> int:
        return sum(1 for c in cuts if x >= c)

    masses: dict[str, list[float]] = {name: [] for name in names}
    unsettled: list[float] = []
    for b in dist:
        lo = band(b.lo)
        hi = len(cuts) if b.hi is None else band(b.hi)
        (masses[names[lo]] if lo == hi else unsettled).append(b.p)
    out = {name: math.fsum(ps) for name, ps in masses.items()}
    out["unsettled"] = math.fsum(unsettled)
    return out


def rating_bands(dist: Dist, rating_pass_block: Mapping[str, Any]) -> dict[str, float]:
    """A rating distribution's band masses under a rating pass block — PASS, MARGINAL (absent
    when the lines are equal), FAIL, unsettled (a bucket that straddles a line). THE one P(band)
    of a unit's own distribution: ``llm.confidence.band_mass`` / ``rate_readout`` and
    :func:`bands` read it."""
    cuts = banding.rating_lines(rating_pass_block)
    names = ["FAIL", "PASS"] if len(cuts) == 1 else ["FAIL", "MARGINAL", "PASS"]
    got = _band_masses(dist, cuts, names)
    return {k: got[k] for k in ("PASS", "MARGINAL", "FAIL", "unsettled") if k in got}


def readout_rating(dist: Dist, rating_pass_block: Mapping[str, Any]) -> tuple[int, str]:
    """A rating READOUT's ``(score, verdict)``, read off its score distribution — one readout's
    rule (``llm.confidence.rate_readout``; a guided mean's pool of readouts,
    ``units.pooling.pool_readouts``, reads it as one): the verdict is the band
    (:func:`rating_bands`, under the criterion's rating pass block) holding the most
    probability, a tie to the LOWER band; the score is the most probable whole score
    (``SCORE_LO``..``SCORE_HI``) inside that band, a tie to the lower score. Its confidence
    is that band's mass."""
    masses = rating_bands(dist, rating_pass_block)
    verdict = max([b for b in ("FAIL", "MARGINAL", "PASS") if b in masses], key=lambda b: masses[b])
    probs = {int(b.lo): b.p for b in dist if b.hi == b.lo and b.lo.denominator == 1}
    inside = [v for v in range(SCORE_LO, SCORE_HI + 1)
              if judge_rating(v, rating_pass_block) == verdict]
    return max(inside, key=lambda v: probs.get(v, 0.0)), verdict


def readout_count(dist: Dist, cap: Optional[int]) -> Bucket:
    """A hits READOUT's point, read off its count distribution — one readout's rule
    (``llm.answers.rate_hits``; a guided mean's pool of readouts,
    ``units.pooling.pool_readouts``): the likeliest VALUE or "``cap`` or more" bucket (the
    readout scheme's cap — a hits answer's ``up_to``, the one-digit path's 9; None: none), the
    lowest on a tie — never an unresolved branch, an open bucket below the cap whose ``lo``
    would read "4 or more" for a branch that may be 4 or 40-something —, else the likeliest
    bucket. The point is censored iff it is the open bucket; its verdict ``judge_hits_llm``,
    its confidence the mass on that side (:func:`bands`)."""

    def answerable(b: Bucket) -> bool:
        return b.hi == b.lo or (b.hi is None and cap is not None and b.lo == cap)

    return likeliest(dist, among=answerable) or likeliest(dist)


def bands(unit: Optional[Unit], block: Optional[Mapping[str, Any]], *,
          options: Optional[Mapping[str, Any]] = None) -> Optional[dict]:
    """A unit's P(each verdict) under the criterion's pass block, read from ITS OWN
    distribution (phases 1-3's per-unit numbers, and their direct analogue for hits): rating
    PASS / MARGINAL / FAIL / unsettled (no MARGINAL when the lines are equal); llm hits PASS /
    FAIL / unsettled — P(count >= pass.min); text hits (``options`` — the resolved text options)
    PASS / MARGINAL / FAIL one-hot on the rubric verdict; label PASS / FAIL — its P(pass) (a
    label level's: the picked member's own, or the mixture's). None when unjudged (no block), no
    unit, a rating / hits LEVEL (a pick, a mean or a sum carries no distribution of its own), or
    a value (found or not: it has no distribution)."""
    if unit is None or block is None or unit.type == "value":
        return None
    if unit.type == "label":
        if unit.p_pass is None:
            raise ValueError("bands: a judged label unit carries its P(pass)")
        p = round(float(unit.p_pass), DETAIL_FLOAT_DECIMALS)
        return {"PASS": p, "FAIL": round(max(0.0, 1.0 - p), DETAIL_FLOAT_DECIMALS)}
    if unit.rule is not None:
        return None
    if unit.type == "rating":
        return rating_bands(unit.dist, block)
    if unit.best_ratio is not None:
        if options is None:
            raise ValueError("bands: a text hits unit needs its options")
        _, verdict = judge_hits_text(unit.point, unit.best_ratio, options)
        return {v: (1.0 if v == verdict else 0.0) for v in ("PASS", "MARGINAL", "FAIL")}
    got = _band_masses(unit.dist, [exactness.exact(block["min"])], ["FAIL", "PASS"])
    return {k: got[k] for k in ("PASS", "FAIL", "unsettled")}


def verdict_of(unit: Unit, block: Optional[Mapping[str, Any]], *,
               options: Optional[Mapping[str, Any]] = None) -> Optional[str]:
    """The verdict a unit's POINT reads under the criterion's pass block (the per-type
    rule): rating :func:`judge_rating`; llm hits :func:`judge_hits_llm`; text hits (a unit
    carrying ``best_ratio``) :func:`judge_hits_text`; label the point rule's ``passed``; value
    :func:`judge_value` on its ``found``. None when unjudged (no block)."""
    if block is None:
        return None
    if unit.type == "rating":
        return judge_rating(unit.point, block)
    if unit.type == "value":
        return judge_value(bool(unit.found))[1]
    if unit.type == "hits":
        if unit.best_ratio is not None:
            if options is None:
                raise ValueError("verdict_of: a text hits unit needs its options")
            return judge_hits_text(unit.point, unit.best_ratio, options)[1]
        return judge_hits_llm(unit.point, block)[1]
    return "PASS" if unit.passed else "FAIL"


def label_confidence(unit: Unit) -> int:
    """A label answer's confidence read from its distribution (phase 3's rule, ``llm.answers``'
    ``_judge``): judged, 100 × the probability on the verdict's side — P(pass), rounded first,
    or its complement; unjudged, 100 × P(its label). A label ``mean`` level's confidence (the
    mixture's); a unit's and an any / worst level's are the member's own."""
    if unit.p_pass is not None:
        p = round(float(unit.p_pass), DETAIL_FLOAT_DECIMALS)
        return scoring_clamping._pct(p if unit.passed else 1.0 - p)
    return scoring_clamping._pct(_index_probs(unit.dist).get(int(unit.point), 0.0))
