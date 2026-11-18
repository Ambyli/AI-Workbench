"""The unit: :class:`Unit` and the three builders every evaluator makes one with (ZT-603 phase 3b).

A :class:`Unit` is one unit (or a level's result), exact and in memory — ``Outcome.unit``, never
serialized (``units.detail`` writes ``detail.unit`` from it). :func:`rating_unit` (a score),
:func:`hits_unit` (a count) and :func:`label_unit` (a label's index) build one, a point when
nothing was measured.

Read by the evaluators (``analysis.cv_eval``, ``detector_eval``, ``text_eval``, ``references``;
``llm_eval``'s units are built in ``llm.confidence`` / ``llm.answers``), the aggregator,
``analysis.outcome`` / ``result_specs``, ``llm.answers`` and ``llm.confidence`` — and by the rest
of ``units``. Imports the standard library, ``config``,
``utils`` and ``units.distribution`` only.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Mapping, Optional

from config import LABEL_KINDS
from units.distribution import Dist, from_probs, point_dist
from utils import exact


@dataclass(frozen=True)
class Unit:
    """One unit (or a level's result), exact and in memory.

    Attributes:
        type:       rating | hits | label.
        point:      What the verdict is judged from — rating: the score; hits: the count; label:
                    the label's index (judged: the most probable label on the verdict's side, so
                    point ∈ pass labels ⇔ PASS; unjudged: the most probable label).
        dist:       The unit's own distribution — rating: over scores; hits: over counts; label:
                    over label indexes. At a level, the formula's: a label's the picked member's
                    (any / worst) or the mixture (mean); a rating / hits level has none (empty).
        passed:     label, judged: the point rule's pass indicator.
        p_pass:     label, judged: the exact P(pass) its verdict reads (rounded first) — a unit's
                    own, the picked member's (any / worst), the mixture's (mean).
        censored:   hits: the point is a lower bound ("9 or more").
        best_ratio: text hits: the rubric's second input.
        kind:       label: yesno / choice / levels.
        rule:       None for a unit; the level's rule (any / worst / mean / sum) for a level.
    """

    type: str
    point: Any
    dist: Dist = ()
    passed: Optional[bool] = None
    p_pass: Optional[float] = None
    censored: bool = False
    best_ratio: Optional[Fraction] = None
    kind: Optional[str] = None
    rule: Optional[str] = None


def rating_unit(score: Any, dist: Optional[Dist] = None) -> Unit:
    """A rating unit: ``score`` (exact) and its measured distribution (a fast readout's, a
    logprobs / sampling one), or a point when nothing was measured."""
    value = exact(score)
    return Unit(type="rating", point=value, dist=dist if dist is not None else point_dist(value))


def hits_unit(count: Any, dist: Optional[Dist] = None, *, censored: bool = False,
              best_ratio: Any = None) -> Unit:
    """A hits unit: the count (exact; a lower bound when ``censored``), its distribution or a
    point, and — text — the best ratio the rubric reads."""
    value = exact(count)
    return Unit(type="hits", point=value, dist=dist if dist is not None else point_dist(value),
                censored=bool(censored), best_ratio=None if best_ratio is None else exact(best_ratio))


def label_unit(index: int, probs: Any, *, kind: str, passed: Optional[bool] = None,
               p_pass: Optional[float] = None) -> Unit:
    """A label unit: the label's ``index``, its distribution over label indexes (``probs``: a
    sequence in label order or ``{index: p}``; a stated answer is one-hot) and — judged — the
    point rule's ``passed`` and the exact P(pass) it was read from."""
    if kind not in LABEL_KINDS:
        raise ValueError(f"label_unit: unknown kind {kind!r}")
    items = dict(enumerate(probs)) if not isinstance(probs, Mapping) else dict(probs)
    if not any(float(p) > 0 for p in items.values()):
        items = {index: 1.0}
    return Unit(type="label", point=int(index), dist=from_probs(items), kind=kind, passed=passed,
                p_pass=None if p_pass is None else float(p_pass))
