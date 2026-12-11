"""Combining: the ONE place a level applies its rule to its members' units (ZT-603 phase 3b).

Each level's rule is its type's formula (API.md § Aggregation): :func:`combine`
— any / worst / all keep the :func:`pick`\\ ed member's unit whole (a hits pick by
:func:`pick_hits`), mean averages the members' points (unrounded), sum adds them (hits), a label
mean mixes the members' distributions (phase 3). Nothing is invented on the way up: a level's
result is its formula's only.

Called by the aggregator (``analysis.aggregate``: :func:`combine`, :func:`pick`, :func:`normal_rule`),
which hands the level's result unit on (``RebuildContext.unit``) to ``results.specification`` (a
rebuilt ``detail.unit``) and ``llm.answers`` (a rebuilt ``detail.answer``; it reads :func:`normal_rule`
too); by ``analysis.llm_eval`` for a guided answer's any / all (the same formula over its
calls); and by ``units.pooling``, whose guided label mean reads a label mean's mixture (the
single-readout rule on it) untagged — a guided ``mean`` is no level (rule C). Imports the
standard library, ``units.distribution``, ``units.unit``, ``units.judging`` and
``vocabulary.ruleset`` only.
"""

from __future__ import annotations

import math
from dataclasses import replace
from fractions import Fraction
from typing import Optional, Sequence

from units.distribution import index_probs, from_probs
from units.judging import judge_label
from units.unit import Unit
from vocabulary.ruleset import ANSWER_RULES


def normal_rule(rule: str) -> str:
    """A level's rule as it is applied: ``all`` reads as ``worst`` (its alias); every other rule as
    sent."""
    return "worst" if rule == "all" else rule


def pick(units: Sequence[Unit], rule: str, *, judged: bool) -> int:
    """The index of the member an ``any`` / ``worst`` (``all``) level keeps — its outcome whole:
    rating the first max / min score; hits :func:`pick_hits`; label, judged (``judged``: the
    answer has a verdict — ``units.answering.has_verdict``, never the criterion's ``score``), the
    first member that passes (any) / fails (worst), else the first — by the members' VERDICTS,
    never a stored probability; label, unjudged (a levels without ``pass.labels``), the first
    highest / lowest level (yesno: yes over no); value (always judged), the same verdict convention —
    the first member that found it (any) / that did not (worst), else the first, in member
    (page, then document) order.

    Raises:
        ValueError: No members, a rule other than any / worst / all, an unjudged choice.
    """
    units = list(units)
    if not units:
        raise ValueError("pick: no members")
    rule = normal_rule(rule)
    if rule not in ("any", "worst"):
        raise ValueError(f"pick takes any / worst / all, not {rule!r}")
    type_ = units[0].type
    if type_ == "rating":
        return _pick(units, rule)
    if type_ == "hits":
        return pick_hits(units, rule)
    if type_ == "value":
        found = [bool(u.found) for u in units]
        return next((i for i, ok in enumerate(found) if ok == (rule == "any")), 0)
    if judged:
        passed = [bool(u.passed) for u in units]
        return next((i for i, ok in enumerate(passed) if ok == (rule == "any")), 0)
    kind = units[0].kind
    if kind == "choice":
        raise ValueError("pick: an unjudged choice has no best or worst member; it aggregates by mean")
    value = (lambda i: 1 - i) if kind == "yesno" else (lambda i: i)
    order = [value(int(u.point)) for u in units]
    # The FIRST member on a tie, both ways (max by (order, -i); min by (order, i)).
    if rule == "any":
        return max(range(len(units)), key=lambda i: (order[i], -i))
    return min(range(len(units)), key=lambda i: (order[i], i))


def pick_hits(units: Sequence[Unit], rule: str) -> int:
    """The index of the member a hits any / worst / all keeps: the first max (any) or min
    (worst / all) by ``(point, censored, best_ratio)`` — so a "9 or more" beats an exact 9 for
    the max and loses to it for the min (the kept member's own point says whether the level's
    count is a lower bound), and a text member's best ratio breaks a tie in the count (the
    monotone rubric: the pick's score is the max / min score)."""
    key = [(u.point, u.censored, u.best_ratio if u.best_ratio is not None else Fraction(-1)) for u in units]
    best = 0
    for i in range(1, len(units)):
        if (rule == "any" and key[i] > key[best]) or (rule != "any" and key[i] < key[best]):
            best = i
    return best


def _pick(units: Sequence[Unit], rule: str) -> int:
    best = 0
    for i in range(1, len(units)):
        if (rule == "any" and units[i].point > units[best].point) or (
                rule != "any" and units[i].point < units[best].point):
            best = i
    return best


def _check_rule(type_: str, rule: str) -> None:
    if rule not in ANSWER_RULES[type_]:
        raise ValueError(f"combine: {rule!r} is not a {type_} rule ({ANSWER_RULES[type_]})")


def combine(units: Sequence[Unit], rule: str, *, judged: bool,
            pass_indexes: Optional[Sequence[int]] = None) -> Unit:
    """A level's result (API.md § Aggregation — each type's pre-3b formula, nothing
    new): any / worst / all keep the :func:`pick`\\ ed member's unit WHOLE (its point, its own
    distribution, a label's P(pass), a value's value and ``found``), tagged with the rule (a value
    takes no other rule); mean averages the points (exact,
    unrounded; hits may be fractional), sum adds them (hits) — a hits mean / sum is
    censored when any member is, its best ratio the members' highest (the text match record's
    rule); a label mean MIXES the members' distributions (phase 3: a stated member votes
    one-hot) and judges the mixture — PASS iff its P(pass), rounded, is over
    ``LABEL_PASS_ABOVE``, its point the most probable label on the verdict's side (unjudged: the
    most probable). A rating / hits mean or sum carries no distribution. ``all`` is ``worst``. A
    judged label mean needs ``pass_indexes``. Every result is a level, tagged with its rule — one
    member too (a level whose other members errored or were skipped: the mean of one is its
    point); a one-member LEVEL never reaches here (``analysis.aggregate.aggregate_level`` passes
    its member's outcome through).

    Raises:
        ValueError: no members, members of mixed types, a rule the type does not take, a judged
            label mean without ``pass_indexes``, an unjudged choice under any / worst.
    """
    units = list(units)
    if not units:
        raise ValueError("combine: no members")
    type_ = units[0].type
    if any(u.type != type_ for u in units):
        raise ValueError("combine: members of mixed answer types")
    _check_rule(type_, rule)
    rule = normal_rule(rule)
    if rule in ("any", "worst"):
        return replace(units[pick(units, rule, judged=judged)], rule=rule)
    if type_ == "rating":
        point = sum((u.point for u in units), Fraction(0)) / len(units)
        return Unit(type="rating", point=point, rule="mean")
    if type_ == "hits":
        total = sum((u.point for u in units), Fraction(0))
        ratios = [u.best_ratio for u in units if u.best_ratio is not None]
        return Unit(type="hits", point=total if rule == "sum" else total / len(units),
                    censored=any(u.censored for u in units),
                    best_ratio=max(ratios) if ratios else None, rule=rule)
    # A label mean: the members' distributions mixed (phase 3).
    probs: dict[int, list[float]] = {}
    for u in units:
        for i, p in index_probs(u.dist).items():
            probs.setdefault(i, []).append(p / len(units))
    mix = {i: math.fsum(ps) for i, ps in sorted(probs.items())}
    dist = from_probs(mix)
    kind = units[0].kind
    if not judged:
        point = min(mix, key=lambda i: (-mix[i], i))
        return Unit(type="label", point=point, dist=dist, kind=kind, rule="mean")
    if pass_indexes is None:
        raise ValueError("combine: a judged label mean needs its pass_indexes")
    inside = set(pass_indexes)
    p_pass = math.fsum(p for i, p in mix.items() if i in inside)
    _, verdict = judge_label(p_pass)
    side = [i for i in mix if (i in inside) == (verdict == "PASS")] or list(mix)
    point = min(side, key=lambda i: (-mix[i], i))
    return Unit(type="label", point=point, dist=dist, kind=kind, passed=verdict == "PASS",
                p_pass=p_pass, rule="mean")
