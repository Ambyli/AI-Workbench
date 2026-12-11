"""detail.confidence for one scoring answer: the signals and band mass of a measured distribution
(signals, band_mass, BLOCK_KEYS), assess / _measured (the headline rule: stated until a fitted
calibration says otherwise), combined_answer, signal_value (a calibration signal's 0-1 value). Also
here: the isotonic fit / apply (fit_isotonic, apply) and mixture (a guided mean's mixed
distribution). A readout's rating (rate_readout, mean_readouts), rating_unit and mean_stated stay in
llm.confidence.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Mapping, Optional, Sequence

from common.logprobs import Distribution, Unresolved

from confidence.wording import CONFIDENCE_POOLED_STATED_NOTE
from inference.measurement import DIST_KEY, NOTE_KEY, POOLED_CALIBRATED_KEY, SAMPLES_KEY
from models.confidence import ConfidenceConfig
from scoring.banding import BANDS
from scoring.settings import SCORE_HI, SCORE_LO
from units import distribution as units_distribution
from units import judging as units_judging
from units import rounding
from units.settings import DETAIL_FLOAT_DECIMALS

# The detail.confidence keys, in order (declared in analysis.llm_eval's
# LLM_RESULT; checked by unit-tests/classifier/test_result_specs.py).
BLOCK_KEYS: tuple[str, ...] = (
    "method", "source", "headline", "stated", "stated_defaulted", "calibrated",
    "verdict_probability", "band", "distribution", "expected_score", "entropy_bits",
    "certainty", "coverage", "unresolved", "samples", "note",
)
SAMPLES_KEYS: tuple[str, ...] = ("asked", "answered", "agreement", "stated_mean")

# A fast readout's block: the same keys, plus the probability the labels
# missing from the top-k could hold (``llm.confidence.rate_readout``). Only a fast result
# carries it, so a reasoned result's block is exactly BLOCK_KEYS.
READOUT_BLOCK_KEYS: tuple[str, ...] = BLOCK_KEYS + ("unseen_bound",)


def band_mass(dist: Distribution, rating_pass: Mapping[str, Any]) -> dict[str, float]:
    """The probability of each verdict band under the criterion's rating pass block
    (``units.judging.rating_bands`` — the one P(band)): PASS, MARGINAL (0.0 when the block has no
    MARGINAL band), FAIL.

    A LOWER bound per band: unresolved mass whose possible values straddle a line
    ({1, 10}: FAIL or PASS) counts in neither — it is ``unsettled``.
    """
    got = units_judging.rating_bands(units_distribution.as_dist(dist), rating_pass)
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
        "agreement": rounding.rounded(agreement),
        "stated_mean": rounding.rounded(sum(stated) / len(stated)) if stated else None,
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
    (or :func:`llm.confidence.rate_readout`) fills those. With no ``dist`` every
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
        verdict_probability=rounding.rounded(bands.get(verdict, 0.0)),
        band={b: rounding.rounded(p) for b, p in bands.items()},
        distribution={
            str(v): rounding.rounded(dist.probs.get(v, 0.0)) for v in range(SCORE_LO, SCORE_HI + 1)
        },
        expected_score=rounding.rounded(dist.expected()),
        entropy_bits=rounding.rounded(dist.entropy_bits()),
        certainty=rounding.rounded(dist.certainty()),
        coverage=rounding.rounded(dist.coverage),
        unresolved=[
            {"values": list(u.values), "mass": rounding.rounded(u.mass)} for u in dist.unresolved
        ],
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


def _measured(answer: dict[str, Any], conf: ConfidenceConfig) -> tuple[Optional[Distribution], Optional[str]]:
    """``(the distribution the answer was measured to have, the note)`` — the ONE rule
    :func:`assess` reports and :func:`llm.confidence.rating_unit` carries: the answer's measured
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


def assess(answer: dict[str, Any], conf: ConfidenceConfig,
           rating_pass: Mapping[str, Any]) -> tuple[dict[str, Any], int]:
    """``(detail.confidence, the top-level confidence)`` for one answer.

    ``answer`` is a clamped scoring answer (``llm.validate.clamp_answer``:
    score, verdict, confidence, stated_defaulted) with the private keys
    ``inference.calling.call_model`` attached when it measured something. An answer
    without them (a test that replaces ``call_model``) reports source
    ``stated``. Never raises for a missing signal: the fallback is reported,
    and the block's ``note`` says why. A guided mean's POOLED answer
    (:func:`llm.confidence.mean_stated`) carries its calibrated number already
    (``POOLED_CALIBRATED_KEY``, the calls' calibrated headlines pooled — None
    when not every call had one): it is ``calibrated`` as it is, never the
    curve applied to the pooled stated number; under ``headline: calibrated``
    a None there means the pool is on the calls' stated numbers, and the note
    says so (``confidence.wording.CONFIDENCE_POOLED_STATED_NOTE``).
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
    """A ``combine: mean`` answer (:func:`llm.confidence.mean_stated`) with the members'
    measurements merged in: the mixture of their distributions (when any has one) — the shadow
    signals of the block, never what judged it — and ``stated_defaulted`` when any member's
    was."""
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
