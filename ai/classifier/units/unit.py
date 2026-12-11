"""The unit: :class:`Unit` and the four builders every evaluator makes one with (ZT-603 phase 3b).

A :class:`Unit` is one unit (or a level's result), exact and in memory — ``Outcome.unit``, never
serialized (``units.detail`` writes ``detail.unit`` from it). :func:`rating_unit` (a score),
:func:`hits_unit` (a count), :func:`label_unit` (a label's index) and :func:`value_unit` (a value
read off the page, and whether it was found) build one, a point when nothing was measured.

Read by the evaluators (``analysis.cv_eval``, ``detector_eval``, ``text_eval``, ``references``;
``llm_eval``'s units are built in ``llm.confidence`` / ``llm.answers``), the aggregator,
``results.evaluation`` / ``specification``, ``llm.answers`` and ``llm.confidence`` — and by the
rest of ``units``. Imports the standard library, ``common.exactness``, ``vocabulary.taxonomy`` and
``units.distribution`` only.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Mapping, Optional

from common import exactness

from units.distribution import Dist, from_probs, point_dist
from vocabulary.taxonomy import LABEL_KINDS, VALUE_FORMATS


@dataclass(frozen=True)
class Unit:
    """One unit (or a level's result), exact and in memory.

    Attributes:
        type:       rating | hits | label | value.
        point:      What the verdict is judged from — rating: the score; hits: the count; label:
                    the label's index (judged: the most probable label on the verdict's side, so
                    point ∈ pass labels ⇔ PASS; unjudged: the most probable label); value: the
                    value read, as stored (a string, a JSON number, an ISO date; None when not
                    found) — its verdict is ``found``.
        dist:       The unit's own distribution — rating: over scores; hits: over counts; label:
                    over label indexes. At a level, the formula's: a label's the picked member's
                    (any / worst) or the mixture (mean); a rating / hits level has none (empty),
                    nor has a value (unit or level).
        passed:     label, judged: the point rule's pass indicator.
        p_pass:     label, judged: the exact P(pass) its verdict reads (rounded first) — a unit's
                    own, the picked member's (any / worst), the mixture's (mean).
        censored:   hits: the point is a lower bound ("9 or more").
        best_ratio: text hits: the rubric's second input.
        kind:       label: yesno / choice / levels.
        rule:       None for a unit; the level's rule (any / worst / mean / sum) for a level.
        found:      value: whether the value was on the page (PASS ⇔ found).
        format:     value: text / number / date (``options.answer.format``).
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
    found: Optional[bool] = None
    format: Optional[str] = None


def rating_unit(score: Any, dist: Optional[Dist] = None) -> Unit:
    """A rating unit: ``score`` (exact) and its measured distribution (a fast readout's, a
    logprobs / sampling one), or a point when nothing was measured."""
    value = exactness.exact(score)
    return Unit(type="rating", point=value, dist=dist if dist is not None else point_dist(value))


def hits_unit(count: Any, dist: Optional[Dist] = None, *, censored: bool = False,
              best_ratio: Any = None) -> Unit:
    """A hits unit: the count (exact; a lower bound when ``censored``), its distribution or a
    point, and — text — the best ratio the rubric reads."""
    value = exactness.exact(count)
    return Unit(type="hits", point=value, dist=dist if dist is not None else point_dist(value),
                censored=bool(censored),
                best_ratio=None if best_ratio is None else exactness.exact(best_ratio))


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


def value_unit(value: Any, *, found: bool, format: str) -> Unit:
    """A value unit: the value read, as stored (a ``format`` text string, a JSON number — an int
    or a float in plain notation —, an ISO date string), None when it was not found, and whether
    it was found — the one input its verdict reads (``units.judging.judge_value``). No
    distribution: the unit's own data is the answer (``detail.answer`` keeps how it was
    read)."""
    if format not in VALUE_FORMATS:
        raise ValueError(f"value_unit: unknown format {format!r}")
    if bool(found) == (value is None):
        raise ValueError(f"value_unit: found is {found!r} with the value {value!r}")
    return Unit(type="value", point=value, found=bool(found), format=format)
