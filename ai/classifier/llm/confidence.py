"""How sure the model was — measured, not asked.

An ``llm`` criterion's top-level ``confidence`` has always been a number the
model types into its JSON after it has written the score. On the box's stored
jobs (2026-10) 68% of them say 95-100: the number is not tied to how often the
answer is right. This module turns what the model's SAMPLING actually did
into signals, and — once a calibration is fitted — into a 0-100 number that
means "right about this often".

Where the measurement comes from is per-model configuration
(``models.yaml`` ``confidence.method``, parsed by ``llm.models``; no code here
branches on a model's name):

    logprobs   the score token's distribution, read by ``llm.client`` from the
               response's token log-probabilities through
               ``common.logprobs.int_field_distribution`` (both whole-number
               and split-digit tokenizers, reasoning prefixes skipped)
    sampling   the empirical distribution of n answers to the same prompt
               (``common.logprobs.from_samples``); the REPORTED answer is
               still the first sample's, so sampling never moves a score
    stated     nothing measured: the model's own number (the default)

Every result carries the block :func:`assess` builds as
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
(``llm.client.call_readout``), becomes the score distribution (score = digit
+ 1) and :func:`rate_readout` decides from it — the band with the most mass
is the verdict, its mass the headline confidence (after the entry's
``fast.calibration.rating`` temperature, when one is fitted: headline
``calibrated``).

**Shadow first.** ``headline`` stays ``stated`` — the top-level number does
not change — until an entry is given ``headline: calibrated`` AND a
``calibration`` (``bin/confidence_calibration.py`` fits one: isotonic
regression, :func:`fit_isotonic`, of "the fast verdict was right" on one
signal). Then the top-level ``confidence`` is ``round(apply(points, x))`` for
that signal's value x, and the stated number stays in this block.

Combining reference-guided calls: ``any`` / ``all`` keep the chosen call's
block; ``mean`` POOLS the calls and judges the pool as ONE answer (the user's
rule C, ``units.pool_readouts`` / ``units.pool_stated``): fast readouts
(:func:`mean_readouts`) average their score distributions and read the
verdict, score, confidence and reason off that average as one readout's are;
reasoned calls (:func:`mean_stated`) give their headline confidence as support
to their own verdict band — the band with the most support wins, its calls'
mean score, its support the confidence — and their measured distributions'
:func:`mixture` is the block's.

The calibration helpers are pure python (pool-adjacent-violators and a
monotone piecewise-linear interpolation), shared by the harness and the
runtime so a fitted curve is applied exactly as it was fitted.

Process flow position: called by ``analysis.llm_eval`` with the scoring
answer ``llm.client.call_model`` returned (its private ``_score_dist`` /
``_samples`` / ``_confidence_note`` keys); imports ``llm.models`` (the
config) and ``common.logprobs`` only.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Mapping, Optional, Sequence

from common.logprobs import Distribution, OptionReadout, Unresolved, softmax_temperature

# The score scale (SCORE_LO..SCORE_HI; the verdict bands are the criterion's
# rating pass block — units.rating_bands, the one P(band)), the fast readout's
# scale (FAST_DIGITS, score = digit + FAST_SCORE_OFFSET) and the reason it
# reports (it writes none: decision 2, 2026-11-12) are config.py's — § The
# score scale and the verdict bands, § Prompt wording and § Fast mode.
from config import (
    CONFIDENCE_POOLED_STATED_NOTE,
    DETAIL_FLOAT_DECIMALS,
    FAST_DIGITS,
    FAST_REASON,
    FAST_REASON_TWO_BANDS,
    FAST_SCORE_OFFSET,
    SCORE_HI,
    SCORE_LO,
)
from llm.models import ConfidenceConfig
import units

# The scoring field, as the prompt asks for it (llm.prompts) and
# llm.validate.clamp_answer clamps it to config's SCORE_LO..SCORE_HI.
SCORE_KEY = "score"
BANDS: tuple[str, ...] = ("PASS", "MARGINAL", "FAIL")

# The private keys llm.client puts on a scoring answer for this module. They
# never reach a result: analysis.llm_eval builds the Outcome from named keys.
DIST_KEY = "_score_dist"
SAMPLES_KEY = "_samples"
NOTE_KEY = "_confidence_note"
# A guided `combine: mean` answer (mean_stated, rule C): the EXACT mean of its winning band's
# scores its stored `score` was rounded from (ZT-603 phase 3b) — the unit's point. Its measured
# distribution is DIST_KEY, the mixture of the calls' (combined_answer).
EXACT_SCORE_KEY = "_score_exact"
# The same answer's calibrated headline, POOLED (mean_stated: the winning band's support in
# the calls' calibrated numbers, or None when not every call had one) — assess reports it as
# `calibrated` instead of applying the curve again to the pooled stated number.
POOLED_CALIBRATED_KEY = "_calibrated_pooled"
PRIVATE_KEYS: tuple[str, ...] = (DIST_KEY, SAMPLES_KEY, NOTE_KEY, EXACT_SCORE_KEY,
                                 POOLED_CALIBRATED_KEY)

# The detail.confidence keys, in order (declared in analysis.llm_eval's
# LLM_RESULT; checked by unit-tests/classifier/test_result_specs.py).
BLOCK_KEYS: tuple[str, ...] = (
    "method", "source", "headline", "stated", "stated_defaulted", "calibrated",
    "verdict_probability", "band", "distribution", "expected_score", "entropy_bits",
    "certainty", "coverage", "unresolved", "samples", "note",
)
SAMPLES_KEYS: tuple[str, ...] = ("asked", "answered", "agreement", "stated_mean")

# A fast readout's block: the same keys, plus the probability the labels
# missing from the top-k could hold (``rate_readout``). Only a fast result
# carries it, so a reasoned result's block is exactly BLOCK_KEYS.
READOUT_BLOCK_KEYS: tuple[str, ...] = BLOCK_KEYS + ("unseen_bound",)


def _r(value: Optional[float]) -> Optional[float]:
    return None if value is None else round(float(value), DETAIL_FLOAT_DECIMALS)


# ---------------------------------------------------------------------------
# Distribution → signals
# ---------------------------------------------------------------------------


def as_dist(dist: Distribution) -> units.Dist:
    """A measured score distribution as a unit's buckets (``units.Dist``): each value a point,
    each unresolved group the interval of its values (the mass is somewhere inside)."""
    rows = [(v, v, p) for v, p in dist.probs.items() if p > 0.0]
    rows += [(min(u.values), max(u.values), u.mass) for u in dist.unresolved if u.values and u.mass > 0.0]
    return units.from_buckets(rows)


def band_mass(dist: Distribution, rating_pass: Mapping[str, Any]) -> dict[str, float]:
    """The probability of each verdict band under the criterion's rating pass block
    (``units.rating_bands`` — the one P(band)): PASS, MARGINAL (0.0 when the block has no
    MARGINAL band), FAIL.

    A LOWER bound per band: unresolved mass whose possible values straddle a line
    ({1, 10}: FAIL or PASS) counts in neither — it is ``unsettled``.
    """
    got = units.rating_bands(as_dist(dist), rating_pass)
    return {band: got.get(band, 0.0) for band in BANDS}


def mixture(dists: Sequence[Distribution]) -> Distribution:
    """The average of several distributions (the guided calls under
    ``combine: mean``). ``coverage`` is the mean coverage; ``sampled`` is the
    mixture's most probable value (unresolved split evenly)."""
    if not dists:
        raise ValueError("mixture needs at least one distribution")
    k = len(dists)
    lo, hi = dists[0].lo, dists[0].hi
    probs: dict[int, float] = {}
    for d in dists:
        for v, p in d.probs.items():
            probs[v] = probs.get(v, 0.0) + p / k
    unresolved: dict[tuple[int, ...], float] = {}
    for d in dists:
        for u in d.unresolved:
            unresolved[u.values] = unresolved.get(u.values, 0.0) + u.mass / k
    mixed = Distribution(
        probs={v: probs[v] for v in sorted(probs)},
        unresolved=tuple(Unresolved(vals, m) for vals, m in unresolved.items()),
        coverage=sum(d.coverage for d in dists) / k,
        sampled=dists[0].sampled,
        lo=lo,
        hi=hi,
    )
    split = mixed.even_split()
    best = max(split, key=lambda v: (split[v], -v))
    return Distribution(mixed.probs, mixed.unresolved, mixed.coverage, best, lo, hi)


def _samples_block(samples: Optional[dict]) -> Optional[dict]:
    """``{asked, answered, agreement, stated_mean}`` from the client's raw
    ``_samples`` (``asked``, ``verdicts``, ``stated``)."""
    if not samples:
        return None
    verdicts = list(samples.get("verdicts") or [])
    stated = [s for s in samples.get("stated") or [] if isinstance(s, (int, float))]
    answered = len(verdicts)
    agreement = (Counter(verdicts).most_common(1)[0][1] / answered) if answered else None
    return {
        "asked": int(samples.get("asked") or answered),
        "answered": answered,
        "agreement": _r(agreement),
        "stated_mean": _r(sum(stated) / len(stated)) if stated else None,
    }


def signals(
    dist: Optional[Distribution],
    verdict: str,
    stated: Optional[int],
    stated_defaulted: bool,
    *,
    rating_pass: Mapping[str, Any],
    method: str = "stated",
    source: str = "stated",
    samples: Optional[dict] = None,
    note: Optional[str] = None,
) -> dict[str, Any]:
    """The ``detail.confidence`` block for one answer, before the headline is
    resolved (``calibrated`` null, ``headline`` "stated") — :func:`assess`
    (or :func:`rate_readout`) fills those. With no ``dist`` every
    distribution key is null. ``stated`` None — a readout, where the model
    states nothing — stays null."""
    block: dict[str, Any] = {key: None for key in BLOCK_KEYS}
    block.update(
        method=method,
        source=source,
        headline="stated",
        stated=None if stated is None else int(stated),
        stated_defaulted=bool(stated_defaulted),
        samples=_samples_block(samples),
        note=note,
    )
    if dist is None:
        return block
    bands = band_mass(dist, rating_pass)
    block.update(
        verdict_probability=_r(bands.get(verdict, 0.0)),
        band={b: _r(p) for b, p in bands.items()},
        distribution={str(v): _r(dist.probs.get(v, 0.0)) for v in range(SCORE_LO, SCORE_HI + 1)},
        expected_score=_r(dist.expected()),
        entropy_bits=_r(dist.entropy_bits()),
        certainty=_r(dist.certainty()),
        coverage=_r(dist.coverage),
        unresolved=[{"values": list(u.values), "mass": _r(u.mass)} for u in dist.unresolved],
    )
    return block


def signal_value(block: dict[str, Any], signal: str) -> Optional[float]:
    """The 0-1 value of calibration ``signal`` in a block, or None."""
    if signal == "stated":
        return block["stated"] / 100.0 if block.get("stated") is not None else None
    if signal == "agreement":
        samples = block.get("samples") or {}
        return samples.get("agreement")
    value = block.get(signal)
    return float(value) if isinstance(value, (int, float)) else None


# ---------------------------------------------------------------------------
# The block and the headline for one scoring answer
# ---------------------------------------------------------------------------


def _measured(answer: dict[str, Any], conf: ConfidenceConfig) -> tuple[Optional[Distribution], Optional[str]]:
    """``(the distribution the answer was measured to have, the note)`` — the ONE rule
    :func:`assess` reports and :func:`rating_unit` carries: the answer's measured
    distribution (``DIST_KEY``) unless the entry measures nothing (``stated``) or a logprobs
    readout's coverage is under its ``min_coverage`` (then None, and the note says why)."""
    method = conf.method
    dist: Optional[Distribution] = answer.get(DIST_KEY)
    note: Optional[str] = answer.get(NOTE_KEY)
    if method != "stated" and dist is None and note is None:
        note = f"{method}: the scoring call measured nothing; the fallback ({conf.fallback}) is reported"
    if (
        method == "logprobs" and dist is not None
        and dist.coverage < conf.logprobs.min_coverage
    ):
        note = (
            f"logprobs: numeric coverage {dist.coverage:.3f} is under min_coverage "
            f"{conf.logprobs.min_coverage}; the fallback ({conf.fallback}) is reported"
        )
        dist = None
    if method == "stated":
        dist = None
    return dist, note


def rating_unit(answer: dict[str, Any], conf: ConfidenceConfig) -> units.Unit:
    """A reasoned rating answer's unit (ZT-603 phase 3b): its score, and the distribution
    :func:`assess` reports when one was measured (logprobs / sampling; ``unresolved`` groups as
    intervals, :func:`as_dist`) — a point otherwise. A guided ``combine: mean`` answer's point
    is its EXACT mean (``EXACT_SCORE_KEY`` — its winning band's calls' scores, :func:`mean_stated`)
    and its distribution the :func:`mixture` of its calls' measured ones that
    :func:`combined_answer` put on it."""
    dist, _ = _measured(answer, conf)
    measured = dist is not None and (any(p > 0.0 for p in dist.probs.values())
                                     or any(u.values and u.mass > 0.0 for u in dist.unresolved))
    point = answer.get(EXACT_SCORE_KEY, answer["score"])
    return units.rating_unit(point, as_dist(dist) if measured else None)


def assess(answer: dict[str, Any], conf: ConfidenceConfig,
           rating_pass: Mapping[str, Any]) -> tuple[dict[str, Any], int]:
    """``(detail.confidence, the top-level confidence)`` for one answer.

    ``answer`` is a clamped scoring answer (``llm.validate.clamp_answer``:
    score, verdict, confidence, stated_defaulted) with the private keys
    ``llm.client.call_model`` attached when it measured something. An answer
    without them (a test that replaces ``call_model``) reports source
    ``stated``. Never raises for a missing signal: the fallback is reported,
    and the block's ``note`` says why. A guided mean's POOLED answer
    (:func:`mean_stated`) carries its calibrated number already
    (``POOLED_CALIBRATED_KEY``, the calls' calibrated headlines pooled — None
    when not every call had one): it is ``calibrated`` as it is, never the
    curve applied to the pooled stated number; under ``headline: calibrated``
    a None there means the pool is on the calls' stated numbers, and the note
    says so (``config.CONFIDENCE_POOLED_STATED_NOTE``).
    """
    method = conf.method
    dist, note = _measured(answer, conf)
    source = method if dist is not None else conf.fallback
    block = signals(
        dist,
        answer["verdict"],
        answer["confidence"],
        bool(answer.get("stated_defaulted", False)),
        rating_pass=rating_pass,
        method=method,
        source=source,
        samples=answer.get(SAMPLES_KEY) if method == "sampling" else None,
        note=note,
    )
    stated = block["stated"]
    cal = conf.calibration
    if POOLED_CALIBRATED_KEY in answer:
        block["calibrated"] = answer[POOLED_CALIBRATED_KEY]
    elif cal is not None:
        x = signal_value(block, cal.signal)
        if x is not None:
            block["calibrated"] = int(round(apply(cal.points, x)))
    if conf.headline == "calibrated":
        if block["calibrated"] is not None:
            block["headline"] = "calibrated"
        else:
            extra = (
                CONFIDENCE_POOLED_STATED_NOTE.format(signal=cal.signal)
                if POOLED_CALIBRATED_KEY in answer else
                f"headline calibrated on {cal.signal!r}, which this answer does not have "
                f"(source {source}); the stated number is the headline"
            )
            block["note"] = f"{block['note']}; {extra}" if block["note"] else extra
    headline = block["calibrated"] if block["headline"] == "calibrated" else stated
    return block, int(headline)


def combined_answer(answer: dict[str, Any], members: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """A ``combine: mean`` answer (:func:`mean_stated`) with the members' measurements merged
    in: the mixture of their distributions (when any has one) — the shadow signals of the
    block, never what judged it — and ``stated_defaulted`` when any member's was."""
    members = list(members)
    dists = [m[DIST_KEY] for m in members if m.get(DIST_KEY) is not None]
    out = dict(answer)
    out["stated_defaulted"] = any(m.get("stated_defaulted") for m in members)
    if dists:
        out[DIST_KEY] = mixture(dists)
        if len(dists) < len(members):
            out[NOTE_KEY] = (
                f"the mixture of {len(dists)} of {len(members)} calls' distributions "
                "(the others measured nothing)"
            )
    else:
        notes = [m.get(NOTE_KEY) for m in members if m.get(NOTE_KEY)]
        if notes:
            out[NOTE_KEY] = notes[0]
    return out


# ---------------------------------------------------------------------------
# The fast readout (options.mode "fast"): a rating from one token
# ---------------------------------------------------------------------------


def rate_readout(readout: OptionReadout, rating_pass: Mapping[str, Any],
                 calibration: Optional[Any] = None) -> dict[str, Any]:
    """A 1-10 rating from a digit readout (``config.FAST_DIGITS``; score =
    digit + ``config.FAST_SCORE_OFFSET``, i.e. digit + 1).

    ``calibration`` is the entry's ``fast.calibration["rating"]`` (a
    ``llm.models.FastCalibration``) or None. When given, the digits' raw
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
        raw ``coverage``, plus ``unseen_bound`` (``READOUT_BLOCK_KEYS``);
      * ``unit`` — the score and the score distribution (``units.Unit``);
      * ``DIST_KEY`` — the score distribution itself (private; a guided
        criterion's ``combine: mean`` pools its readouts' units — :func:`mean_readouts`).

    The verdict and the score are ``units.readout_rating``'s — one readout's rule, which a
    guided mean's pool reads too.
    """
    if calibration is not None:
        scaled = softmax_temperature(readout.logprobs, float(calibration.temperature))
        probs = {d: scaled.get(d, 0.0) for d in FAST_DIGITS}
    else:
        probs = {d: float(readout.probs.get(d, 0.0)) for d in FAST_DIGITS}
    by_score = {int(d) + FAST_SCORE_OFFSET: p for d, p in probs.items()}
    # One readout's rule, in units (a guided mean's pool of readouts reads it too).
    score_dist = units.from_probs(by_score)
    bands = units.rating_bands(score_dist, rating_pass)
    score, verdict = units.readout_rating(score_dist, rating_pass)
    # The probabilities sum to 1 (the readout and softmax_temperature both
    # renormalise); the clamp keeps the declared 0-100 whatever arrives.
    confidence = max(0, min(100, int(round(100 * bands[verdict]))))
    dist = Distribution(
        probs={v: by_score[v] for v in sorted(by_score)},
        unresolved=(),
        coverage=float(readout.coverage),
        sampled=score,
        lo=SCORE_LO,
        hi=SCORE_HI,
    )
    block = signals(dist, verdict, None, False, rating_pass=rating_pass, method="readout", source="readout")
    calibrated = calibration is not None
    block["headline"] = "calibrated" if calibrated else "readout"
    block["calibrated"] = confidence if calibrated else None
    block["unseen_bound"] = _r(readout.unseen_bound)
    return {
        "score": score,
        "verdict": verdict,
        "confidence": confidence,
        "reason": _readout_reason(bands),
        "block": block,
        # The unit (ZT-603 phase 3b): the score and the readout's score distribution (after
        # calibration).
        "unit": units.rating_unit(score, score_dist),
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
    and judged as ONE readout (ZT-603 phase 7b, the user's rule C — ``units.pool_readouts``):
    each score's probability averaged across the readouts, then :func:`rate_readout`'s own rule
    on that averaged distribution — the verdict the band with the most probability (a tie to
    the LOWER band), the score the most probable score inside it (a tie to the lower), the
    confidence ``round(100 ×`` that band's probability``)`` and the reason
    ``config.FAST_REASON`` over the pooled bands; the unit the score and the pooled
    distribution. So two sure readouts that disagree ("9" and "2", each 0.95) pool to PASS 0.5 /
    FAIL 0.5 — a tie, FAIL, score 2, confidence 50, which adaptive escalates — and never to a
    verdict no readout supports. The block is :func:`signals` over the pooled distribution (its
    coverage the readouts' mean) — ``headline`` ``calibrated`` (and ``calibrated`` the
    confidence) when every readout was calibrated (the entry's ``fast.calibration.rating``,
    fitted on unguided readouts), ``unseen_bound`` the highest. Returns :func:`rate_readout`'s
    keys."""
    pool = units.pool_readouts([r["unit"] for r in rated], rating_pass)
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
    block = signals(dist, pool.verdict, None, False, rating_pass=rating_pass, method="readout",
                    source="readout")
    calibrated = all(r["block"]["headline"] == "calibrated" for r in rated)
    block["headline"] = "calibrated" if calibrated else "readout"
    block["calibrated"] = pool.confidence if calibrated else None
    block["unseen_bound"] = max(r["block"]["unseen_bound"] for r in rated)
    return {
        "score": score,
        "verdict": pool.verdict,
        "confidence": pool.confidence,
        "reason": _readout_reason(units.rating_bands(pool.unit.dist, rating_pass)),
        "block": block,
        "unit": pool.unit,
        DIST_KEY: dist,
    }


def mean_stated(answers: Sequence[dict[str, Any]], conf: ConfidenceConfig,
                rating_pass: Mapping[str, Any]) -> dict[str, Any]:
    """Several REASONED rating answers (a guided rating's calls on one model — the criterion's,
    or adaptive's escalation model, ``conf`` its ``confidence`` block) under ``combine: mean``,
    POOLED and judged as ONE answer (ZT-603 phase 7b, the user's rule C —
    ``units.pool_stated``): each call's HEADLINE confidence (:func:`assess` — calibrated when
    every call's headline is; else every call's stated number, the one scale they all have, never
    the two mixed: under ``headline: calibrated`` on a signal one call lacks the pool's
    ``calibrated`` is then None, its headline the pooled stated number, its note
    ``config.CONFIDENCE_POOLED_STATED_NOTE``) is
    support for its own verdict band and 0 for the others, each band's support averaged across
    the calls; the band with the most support wins (a tie to the LOWER band, FAIL < MARGINAL <
    PASS), its score the EXACT mean of that band's calls' scores (stored on its side of each
    line, ``units.as_number``; ``EXACT_SCORE_KEY`` the unit's point), its reason the model's own
    from the band's call nearest that mean (the first on a tie). The answer's stated
    ``confidence`` is the winning band's support in the calls' STATED numbers and
    ``POOLED_CALIBRATED_KEY`` the same in their calibrated ones (None unless every call has
    one), both on that band, so :func:`assess` reports the pooled headline — never the curve
    applied twice. "PASS 9 at 95" + "FAIL 2 at 95": support 47.5 each, a tie, FAIL 2 at 48;
    "PASS 9 at 95" + "PASS 8 at 90": PASS 8.5 at 92. The calls' measured distributions are
    mixed into ``DIST_KEY`` (:func:`combined_answer` — the block's shadow signals)."""
    blocks = [assess(a, conf, rating_pass)[0] for a in answers]
    scale = "calibrated" if all(b["headline"] == "calibrated" for b in blocks) else "stated"
    pool = units.pool_stated([rating_unit(a, conf) for a in answers],
                             [b[scale] for b in blocks], rating_pass)
    n = len(answers)
    pooled = {
        "score": units.as_number(pool.unit.point, units.rating_lines(rating_pass)),
        "verdict": pool.verdict,
        "confidence": units.pooled_support([b["stated"] for b in blocks], pool.calls, n),
        "reason": answers[pool.reason_call]["reason"],
        EXACT_SCORE_KEY: pool.unit.point,
        POOLED_CALIBRATED_KEY: (
            units.pooled_support([b["calibrated"] for b in blocks], pool.calls, n)
            if all(b["calibrated"] is not None for b in blocks) else None),
    }
    return combined_answer(pooled, answers)


# ---------------------------------------------------------------------------
# Calibration: fit (the harness) and apply (the runtime)
# ---------------------------------------------------------------------------


def fit_isotonic(xs: Sequence[float], ys: Sequence[float]) -> list[list[float]]:
    """The isotonic (non-decreasing) least-squares fit of ``ys`` on ``xs``,
    as ``[[x, y], ...]`` points — one per pooled block, x the block's mean x,
    y its mean y. Pool-adjacent-violators; equal xs are pooled first.
    Rounded to ``DETAIL_FLOAT_DECIMALS``.

    Raises:
        ValueError: Empty or mismatched inputs.
    """
    if len(xs) != len(ys) or not xs:
        raise ValueError("fit_isotonic needs equally many xs and ys, at least one")
    grouped: dict[float, list[float]] = {}
    for x, y in zip(xs, ys):
        grouped.setdefault(float(x), []).append(float(y))
    blocks: list[list[float]] = []  # [Σx·w, Σy, w]
    for x in sorted(grouped):
        ys_at = grouped[x]
        blocks.append([x * len(ys_at), sum(ys_at), float(len(ys_at))])
        while len(blocks) >= 2 and blocks[-2][1] / blocks[-2][2] > blocks[-1][1] / blocks[-1][2]:
            last = blocks.pop()
            for i in range(3):
                blocks[-1][i] += last[i]
    points = [
        [round(sx / w, DETAIL_FLOAT_DECIMALS), round(sy / w, DETAIL_FLOAT_DECIMALS)]
        for sx, sy, w in blocks
    ]
    # Rounding must not break monotonicity.
    for i in range(1, len(points)):
        points[i][0] = max(points[i][0], points[i - 1][0])
        points[i][1] = max(points[i][1], points[i - 1][1])
    return points


def apply(points: Sequence[Sequence[float]], x: float) -> float:
    """The calibrated value at ``x``: monotone piecewise-linear between the
    points, flat beyond the first and the last."""
    if not points:
        raise ValueError("apply needs at least one calibration point")
    x = float(x)
    if x <= points[0][0]:
        return float(points[0][1])
    if x >= points[-1][0]:
        return float(points[-1][1])
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 <= x <= x1:
            if x1 == x0:
                return float(y1)
            return float(y0 + (y1 - y0) * (x - x0) / (x1 - x0))
    return float(points[-1][1])  # unreachable for sorted points
