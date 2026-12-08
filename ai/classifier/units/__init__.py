"""Units: what every criterion is judged on, and what each level hands up (ZT-603 phase 3b).

A criterion answers in one of four answer types — ``rating`` (a 1-10 score), ``hits`` (a
count), ``label`` (one label of a list; ``kind`` yesno / choice / levels) or ``value`` (the value
read off the page, in its ``format``; PASS when found) — and every unit it produces is a
:class:`Unit`: the POINT its verdict is read from and the unit's OWN distribution of that
quantity (a readout's, a measured one, one-hot for a stated label, else one point; a value has
none — its point is the value and ``found`` its verdict), exact and in memory (``Outcome.unit``;
the result reports it as ``detail.unit``).

This package is the ONE place a verdict is read off a unit (``judging``: :func:`judge_rating`,
:func:`judge_hits_llm`, :func:`judge_hits_text`, :func:`judge_label`, :func:`judge_value`; a
readout's :func:`readout_rating` / :func:`readout_count`), the one place a level applies its rule
to its members' units (``combining``: :func:`combine`), the one place a guided ``mean`` pools a
unit's reference-guided calls into ONE answer judged as one is (``pooling``:
:func:`pool_readouts`, :func:`pool_stated` — the user's rule C, never a level's formula) and the
one place a unit is reported (``detail``: :func:`report`, :func:`handed_up`). A level's rule is its type's
formula: any / worst / all PICK a member (:func:`pick`), mean averages the members'
points (unrounded), sum adds them (hits), a label mean mixes the members' probabilities (phase
3). Nothing is invented on the way up: a level reports its formula's result only — a rating /
hits level its point, a label level the distribution its formula reads (the picked member's own,
or the mixture) — and hands EVERY member's unit up unchanged (``detail.aggregate.units``, nested
by :func:`handed_up`), so a stored result keeps what a corrected formula would need.

    distribution.py   a unit's distribution — Bucket, Dist, from_buckets, from_probs,
                      point_dist, likeliest
    unit.py           the unit — Unit, and its builders rating_unit, hits_unit, label_unit,
                      value_unit
    answer_types.py   answer types and pass blocks — answer_type_of, kind_of, pass_block, has_verdict,
                      rating_pass, rating_lines, hits_need, labels_of, pass_indexes, reporting
    judging.py        a verdict read off a unit — judge_rating, judge_hits_llm,
                      judge_hits_text, rate_closeness, judge_label, judge_value, rating_bands,
                      bands, verdict_of, label_confidence, readout_rating, readout_count,
                      normalised_score
    combining.py      a level's rule — combine, pick, pick_hits
    pooling.py        a guided mean judged as one answer — Pool, pool_readouts, pool_stated,
                      pooled_support
    rounding.py       numbers as stored and printed — as_number, score_text, count_text,
                      value_text
    detail.py         detail.unit — report, report_for, handed_up, attach, UNIT_DETAIL
                      (a UnitField per key)

Numbers are exact (``fractions.Fraction``) end to end: a mean is never rounded before it is
judged; a caller-sent float (a pass line, a fuzzy threshold, a weight) and a ``best_ratio`` enter
as the decimal they were written as (``common.exactness.exact``); a number is rounded only to be
stored or printed, and then on the same side of each of its criterion's lines (:func:`as_number`).

Imports the standard library, ``config``, ``utils`` and ``common.exactness`` only, so ``llm/``,
``api/`` and ``analysis/`` all import it. Inside, a submodule imports only those listed above it,
so the package has no cycle.

Every public name is re-exported here, so a caller writes ``units.combine`` / ``from units
import Unit`` and never has to know which submodule a name lives in: ``__all__`` is every
submodule name without a leading underscore, whether or not a caller outside uses it yet; a
``_`` name (``_index_probs``, ``_order``, ``_field``, ``_lines``, ``_outward``, ``_pct``) is
shared inside the package only. Re-exporting binds each name twice (its submodule, this package), and a submodule calling
another's function holds its own binding, so a test that REPLACES a function patches it where
the code under test looks it up: ``units.pick`` for a caller that writes ``units.pick(...)``,
``units.combining.pick`` for :func:`combine`'s call — patching the package attribute never
reaches a call made inside the package.
"""

from units.answer_types import (
    answer_type_of,
    has_verdict,
    hits_need,
    kind_of,
    labels_of,
    pass_block,
    pass_indexes,
    rating_lines,
    rating_pass,
    reporting,
)
from units.combining import combine, pick, pick_hits
from units.detail import UNIT_DETAIL, UnitField, attach, handed_up, report, report_for
from units.distribution import Bucket, Dist, from_buckets, from_probs, likeliest, point_dist
from units.judging import (
    bands,
    judge_hits_llm,
    judge_hits_text,
    judge_label,
    judge_rating,
    judge_value,
    label_confidence,
    normalised_score,
    rate_closeness,
    rating_bands,
    readout_count,
    readout_rating,
    verdict_of,
)
from units.pooling import Pool, pool_readouts, pool_stated, pooled_support
from units.rounding import as_number, count_text, score_text, value_text
from units.unit import Unit, hits_unit, label_unit, rating_unit, value_unit

__all__ = [
    # distribution
    "Bucket",
    "Dist",
    "from_buckets",
    "from_probs",
    "likeliest",
    "point_dist",
    # unit
    "Unit",
    "hits_unit",
    "label_unit",
    "rating_unit",
    "value_unit",
    # answer_types
    "answer_type_of",
    "has_verdict",
    "hits_need",
    "kind_of",
    "labels_of",
    "pass_block",
    "pass_indexes",
    "rating_lines",
    "rating_pass",
    "reporting",
    # judging
    "bands",
    "judge_hits_llm",
    "judge_hits_text",
    "judge_label",
    "judge_rating",
    "judge_value",
    "label_confidence",
    "normalised_score",
    "rate_closeness",
    "rating_bands",
    "readout_count",
    "readout_rating",
    "verdict_of",
    # combining
    "combine",
    "pick",
    "pick_hits",
    # pooling
    "Pool",
    "pool_readouts",
    "pool_stated",
    "pooled_support",
    # rounding
    "as_number",
    "count_text",
    "score_text",
    "value_text",
    # detail
    "UNIT_DETAIL",
    "UnitField",
    "attach",
    "handed_up",
    "report",
    "report_for",
]
