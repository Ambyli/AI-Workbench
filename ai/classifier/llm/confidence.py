"""How sure the model was — measured, not asked.

An ``llm`` criterion's top-level ``confidence`` has always been a number the
model types into its JSON after it has written the score. On the box's stored
jobs (2026-10) 68% of them say 95-100: the number is not tied to how often the
answer is right. This module turns what the model's SAMPLING actually did
into signals, and — once a calibration is fitted — into a 0-100 number that
means "right about this often".

Where the measurement comes from is per-model configuration
(``models.yaml`` ``confidence.method``, parsed by ``models.confidence``; no code here
branches on a model's name):

    logprobs   the score token's distribution, read by ``inference.measurement`` from the
               response's token log-probabilities through
               ``common.logprobs.int_field_distribution`` (both whole-number
               and split-digit tokenizers, reasoning prefixes skipped)
    sampling   the empirical distribution of n answers to the same prompt
               (``common.logprobs.from_samples``); the REPORTED answer is
               still the first sample's, so sampling never moves a score
    stated     nothing measured: the model's own number (the default)

Every result carries the block :func:`confidence.assessment.assess` builds as
``detail.confidence``::

    method             what the entry is configured to measure (``readout``
                       for a fast criterion)
    source             what actually produced the signals: logprobs |
                       sampling | stated (the fallback — the response had no
                       logprobs, coverage was under ``min_coverage``, …;
                       ``note`` says why) | readout (a fast criterion: the
                       one-token readout IS the answer, :func:`rate_readout`)
    headline           which number is the top-level ``confidence``:
                       stated | calibrated (a fast criterion: readout |
                       calibrated)
    stated             the model's own 0-100 number (clamped); null for a
                       readout, where the model states nothing
    stated_defaulted   true when the model omitted or garbled it (it is 50)
    calibrated         the calibration curve at its signal, 0-100, or null
                       (no calibration, or its signal is unavailable here)
    verdict_probability  probability mass on the reported verdict's band
                       (PASS 7-10, MARGINAL 4-6, FAIL 1-3) — a LOWER bound:
                       ``unresolved`` mass that could fall in two bands
                       counts in neither
    band               that mass per band
    distribution       {"1": p, …, "10": p} — the resolved probabilities
    expected_score     the distribution's mean (unresolved split evenly)
    entropy_bits       its entropy (0 = certain, 3.32 = uniform)
    certainty          1 - entropy_bits / log2(10)
    coverage           the numeric share of the probability at the score
                       position, before renormalising (1.0 for samples)
    unresolved         [{values, mass}] — a non-sampled ``1`` under a
                       split-digit tokenizer is 1 or 10
    samples            sampling only: {asked, answered, agreement,
                       stated_mean}; else null
    note               why the source or the headline fell back, else null
    unseen_bound       a fast readout's block only: an estimate of the
                       probability the digits missing from the top-k
                       alternatives hold (one spelling each under the
                       smallest listed one; not a guarantee —
                       ``common.logprobs.OptionReadout.unseen_bound``)

**A fast readout** (``options.mode: "fast"``) is its own measurement: the
digit 0-9 the model would write, read from one token's probabilities
(``inference.reading.call_readout``), becomes the score distribution (score = digit
+ 1) and :func:`rate_readout` decides from it — the band with the most mass
is the verdict, its mass the headline confidence (after the entry's
``fast.calibration.rating`` temperature, when one is fitted: headline
``calibrated``).

**Shadow first.** ``headline`` stays ``stated`` — the top-level number does
not change — until an entry is given ``headline: calibrated`` AND a
``calibration`` (``bin/confidence_calibration.py`` fits one: isotonic
regression, :func:`confidence.assessment.fit_isotonic`, of "the fast verdict was right" on one
signal). Then the top-level ``confidence`` is ``round(apply(points, x))`` for
that signal's value x, and the stated number stays in this block.

Combining reference-guided calls: ``any`` / ``all`` keep the chosen call's
block; ``mean`` POOLS the calls and judges the pool as ONE answer (the user's
rule C, ``units.pooling.pool_readouts`` / ``units.pooling.pool_stated``): fast readouts
(:func:`mean_readouts`) average their score distributions and read the
verdict, score, confidence and reason off that average as one readout's are;
reasoned calls (:func:`mean_stated`) give their headline confidence as support
to their own verdict band — the band with the most support wins, its calls'
mean score, its support the confidence — and their measured distributions'
:func:`confidence.assessment.mixture` is the block's.

The calibration helpers (``confidence.assessment.fit_isotonic`` / ``apply``) are pure
python (pool-adjacent-violators and a
monotone piecewise-linear interpolation), shared by the harness and the
runtime so a fitted curve is applied exactly as it was fitted.

Process flow position: called by ``analysis.llm_eval`` with the scoring
answer ``inference.calling.call_model`` returned (its private ``_score_dist`` /
``_samples`` / ``_confidence_note`` keys, ``inference.measurement``'s); imports
``confidence.assessment`` (the block, the headline rule and the signals: this module keeps a
readout's rating, ``rating_unit`` and the guided means), ``models.confidence`` (the config)
and ``common.logprobs``.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

from common.logprobs import Distribution, OptionReadout, softmax_temperature

from confidence import assessment as confidence_assessment
# The score scale (SCORE_LO..SCORE_HI; the verdict bands are the criterion's
# rating pass block — units.judging.rating_bands, the one P(band)) and the fast readout's
# scale (FAST_DIGITS, score = digit + FAST_SCORE_OFFSET) are scoring.settings'; the reason
# it reports (it writes none: decision 2, 2026-11-12) is config.py's — § Prompt wording
# and § Fast mode.
from config import (
    FAST_REASON,
    FAST_REASON_TWO_BANDS,
)
from inference.measurement import (
    DIST_KEY,
    EXACT_SCORE_KEY,
    POOLED_CALIBRATED_KEY,
)
from models.confidence import ConfidenceConfig
from scoring import clamping as scoring_clamping
from scoring.banding import BANDS, rating_lines
from scoring.settings import FAST_DIGITS, FAST_SCORE_OFFSET, SCORE_HI, SCORE_LO
from units import distribution as units_distribution
from units import judging as units_judging
from units import pooling, rounding
from units import unit as units_unit
from units.unit import Unit


# ---------------------------------------------------------------------------
# The block and the headline for one scoring answer
# ---------------------------------------------------------------------------


def rating_unit(answer: dict[str, Any], conf: ConfidenceConfig) -> Unit:
    """A reasoned rating answer's unit (ZT-603 phase 3b): its score, and the distribution
    :func:`confidence.assessment.assess` reports when one was measured (logprobs / sampling;
    ``unresolved`` groups as
    intervals, :func:`units.distribution.as_dist`) — a point otherwise. A guided ``combine: mean``
    answer's point is its EXACT mean (``EXACT_SCORE_KEY`` — its winning band's calls' scores,
    :func:`mean_stated`) and its distribution the :func:`confidence.assessment.mixture` of its
    calls' measured ones that :func:`confidence.assessment.combined_answer` put on it."""
    dist, _ = confidence_assessment._measured(answer, conf)
    measured = dist is not None and (any(p > 0.0 for p in dist.probs.values())
                                     or any(u.values and u.mass > 0.0 for u in dist.unresolved))
    point = answer.get(EXACT_SCORE_KEY, answer["score"])
    return units_unit.rating_unit(point, units_distribution.as_dist(dist) if measured else None)


# ---------------------------------------------------------------------------
# The fast readout (options.mode "fast"): a rating from one token
# ---------------------------------------------------------------------------


def rate_readout(readout: OptionReadout, rating_pass: Mapping[str, Any],
                 calibration: Optional[Any] = None) -> dict[str, Any]:
    """A 1-10 rating from a digit readout (``scoring.settings.FAST_DIGITS``; score =
    digit + ``scoring.settings.FAST_SCORE_OFFSET``, i.e. digit + 1).

    ``calibration`` is the entry's ``fast.calibration["rating"]`` (a
    ``models._fast.FastCalibration``) or None. When given, the digits' raw
    logprobs are temperature-scaled (``common.logprobs.softmax_temperature``)
    before anything is decided; a digit the readout never saw stays 0.

      * ``verdict`` — the band (FAIL 1-3, MARGINAL 4-6, PASS 7-10) with the
        most probability; a tie goes to the lower band;
      * ``score`` — the most probable score inside that band (a tie to the
        lower score);
      * ``confidence`` — ``round(100 × that band's probability)``;
      * ``reason`` — ``config.FAST_REASON``: the three bands' probabilities (a
        readout writes no reason of its own);
      * ``block`` — ``detail.confidence`` in its usual shape (``signals``
        over the score distribution) with ``method`` / ``source``
        ``readout``, ``stated`` null, ``headline`` ``readout`` (or
        ``calibrated``, with ``calibrated`` = the headline), the readout's
        raw ``coverage``, plus ``unseen_bound``
        (``confidence.assessment.READOUT_BLOCK_KEYS``);
      * ``unit`` — the score and the score distribution (``units.unit.Unit``);
      * ``DIST_KEY`` — the score distribution itself (private; a guided
        criterion's ``combine: mean`` pools its readouts' units — :func:`mean_readouts`).

    The verdict and the score are ``units.judging.readout_rating``'s — one readout's rule, which a
    guided mean's pool reads too.
    """
    if calibration is not None:
        scaled = softmax_temperature(readout.logprobs, float(calibration.temperature))
        probs = {d: scaled.get(d, 0.0) for d in FAST_DIGITS}
    else:
        probs = {d: float(readout.probs.get(d, 0.0)) for d in FAST_DIGITS}
    by_score = {int(d) + FAST_SCORE_OFFSET: p for d, p in probs.items()}
    # One readout's rule, in units (a guided mean's pool of readouts reads it too).
    score_dist = units_distribution.from_probs(by_score)
    bands = units_judging.rating_bands(score_dist, rating_pass)
    score, verdict = units_judging.readout_rating(score_dist, rating_pass)
    # The probabilities sum to 1 (the readout and softmax_temperature both
    # renormalise); the clamp keeps the declared 0-100 whatever arrives.
    confidence = scoring_clamping.percent(bands[verdict])
    dist = Distribution(
        probs={v: by_score[v] for v in sorted(by_score)},
        unresolved=(),
        coverage=float(readout.coverage),
        sampled=score,
        lo=SCORE_LO,
        hi=SCORE_HI,
    )
    block = confidence_assessment.signals(
        dist, verdict, None, False, rating_pass=rating_pass, method="readout", source="readout",
    )
    calibrated = calibration is not None
    block["headline"] = "calibrated" if calibrated else "readout"
    block["calibrated"] = confidence if calibrated else None
    block["unseen_bound"] = rounding.rounded(readout.unseen_bound)
    return {
        "score": score,
        "verdict": verdict,
        "confidence": confidence,
        "reason": _readout_reason(bands),
        "block": block,
        # The unit (ZT-603 phase 3b): the score and the readout's score distribution (after
        # calibration).
        "unit": units_unit.rating_unit(score, score_dist),
        DIST_KEY: dist,
    }


def _readout_reason(bands: Mapping[str, float]) -> str:
    """A rating readout's ``reason`` — the service's sentence over a score distribution's band
    masses (``config.FAST_REASON``, ``FAST_REASON_TWO_BANDS`` when the block has no MARGINAL
    band): a readout writes none of its own."""
    return (FAST_REASON if "MARGINAL" in bands else FAST_REASON_TWO_BANDS).format(
        **{b: bands[b] for b in BANDS if b in bands})


def mean_readouts(rated: Sequence[dict[str, Any]], rating_pass: Mapping[str, Any]) -> dict[str, Any]:
    """Several rated readouts (:func:`rate_readout` — a guided fast / adaptive rating's calls,
    each calibrated as an unguided readout first, decision A) under ``combine: mean``, POOLED
    and judged as ONE readout (ZT-603 phase 7b, the user's rule C —
    ``units.pooling.pool_readouts``): each score's probability averaged across the readouts,
    then :func:`rate_readout`'s own rule on that averaged distribution — the verdict the band
    with the most probability (a tie to the LOWER band), the score the most probable score
    inside it (a tie to the lower), the confidence ``round(100 ×`` that band's probability``)``
    and the reason ``config.FAST_REASON`` over the pooled bands; the unit the score and the
    pooled distribution. So two sure readouts that disagree ("9" and "2", each 0.95) pool to
    PASS 0.5 / FAIL 0.5 — a tie, FAIL, score 2, confidence 50, which adaptive escalates — and
    never to a verdict no readout supports. The block is :func:`confidence.assessment.signals`
    over the pooled
    distribution (its coverage the readouts' mean) — ``headline`` ``calibrated`` (and
    ``calibrated`` the confidence) when every readout was calibrated (the entry's
    ``fast.calibration.rating``, fitted on unguided readouts), ``unseen_bound`` the highest.
    Returns :func:`rate_readout`'s keys."""
    pool = pooling.pool_readouts([r["unit"] for r in rated], rating_pass)
    score = int(pool.unit.point)
    probs = {int(b.lo): b.p for b in pool.unit.dist}
    dist = Distribution(
        probs={v: probs.get(v, 0.0) for v in range(SCORE_LO, SCORE_HI + 1)},
        unresolved=(),
        coverage=sum(float(r[DIST_KEY].coverage) for r in rated) / len(rated),
        sampled=score,
        lo=SCORE_LO,
        hi=SCORE_HI,
    )
    block = confidence_assessment.signals(dist, pool.verdict, None, False, rating_pass=rating_pass,
                                          method="readout", source="readout")
    calibrated = all(r["block"]["headline"] == "calibrated" for r in rated)
    block["headline"] = "calibrated" if calibrated else "readout"
    block["calibrated"] = pool.confidence if calibrated else None
    block["unseen_bound"] = max(r["block"]["unseen_bound"] for r in rated)
    return {
        "score": score,
        "verdict": pool.verdict,
        "confidence": pool.confidence,
        "reason": _readout_reason(units_judging.rating_bands(pool.unit.dist, rating_pass)),
        "block": block,
        "unit": pool.unit,
        DIST_KEY: dist,
    }


def mean_stated(answers: Sequence[dict[str, Any]], conf: ConfidenceConfig,
                rating_pass: Mapping[str, Any]) -> dict[str, Any]:
    """Several REASONED rating answers (a guided rating's calls on one model — the criterion's,
    or adaptive's escalation model, ``conf`` its ``confidence`` block) under ``combine: mean``,
    POOLED and judged as ONE answer (ZT-603 phase 7b, the user's rule C —
    ``units.pooling.pool_stated``): each call's HEADLINE confidence
    (:func:`confidence.assessment.assess` — calibrated
    when every call's headline is; else every call's stated number, the one scale they all have,
    never the two mixed: under ``headline: calibrated`` on a signal one call lacks the pool's
    ``calibrated`` is then None, its headline the pooled stated number, its note
    ``confidence.wording.CONFIDENCE_POOLED_STATED_NOTE``) is support for its own verdict band and
    0 for the
    others, each band's support averaged across the calls; the band with the most support wins (a
    tie to the LOWER band, FAIL < MARGINAL < PASS), its score the EXACT mean of that band's
    calls' scores (stored on its side of each line, ``units.rounding.as_number``;
    ``EXACT_SCORE_KEY`` the unit's point), its reason the model's own from the band's call
    nearest that mean (the first on a tie). The answer's stated ``confidence`` is the winning
    band's support in the calls' STATED numbers and ``POOLED_CALIBRATED_KEY`` the same in their
    calibrated ones (None unless every call has one), both on that band, so
    :func:`confidence.assessment.assess`
    reports the pooled headline — never the curve applied twice. "PASS 9 at 95" + "FAIL 2 at 95":
    support 47.5 each, a tie, FAIL 2 at 48; "PASS 9 at 95" + "PASS 8 at 90": PASS 8.5 at 92. The
    calls' measured distributions are mixed into ``DIST_KEY``
    (:func:`confidence.assessment.combined_answer` — the
    block's shadow signals)."""
    blocks = [confidence_assessment.assess(a, conf, rating_pass)[0] for a in answers]
    scale = "calibrated" if all(b["headline"] == "calibrated" for b in blocks) else "stated"
    pool = pooling.pool_stated([rating_unit(a, conf) for a in answers],
                               [b[scale] for b in blocks], rating_pass)
    n = len(answers)
    pooled = {
        "score": rounding.as_number(pool.unit.point, rating_lines(rating_pass)),
        "verdict": pool.verdict,
        "confidence": pooling.pooled_support([b["stated"] for b in blocks], pool.calls, n),
        "reason": answers[pool.reason_call]["reason"],
        EXACT_SCORE_KEY: pool.unit.point,
        POOLED_CALIBRATED_KEY: (
            pooling.pooled_support([b["calibrated"] for b in blocks], pool.calls, n)
            if all(b["calibrated"] is not None for b in blocks) else None),
    }
    return confidence_assessment.combined_answer(pooled, answers)
