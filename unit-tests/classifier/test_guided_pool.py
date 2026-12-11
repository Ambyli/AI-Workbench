"""Rule C — a GUIDED ``mean`` pools its calls and judges the pool as ONE answer (ZT-603 phase 7b,
the user's decision 2026-12-04, replacing the review's F7 mean-score verdict and the reasoned
averaged confidence).

``options.reference.combine: "mean"`` over one unit's guided calls is no aggregate level: the
calls are several looks at the SAME page, so they POOL into one answer of the type, judged exactly
as one answer is (``units.pooling.pool_readouts`` / ``units.pooling.pool_stated``) — it never
reports a verdict no call supports, and its point always sits inside its verdict's band. Pinned
here, without a model server or Postgres (the end-to-end cases script
``inference.transport._send`` as ``test_reference_guidance.py`` does):

  * **Readouts** (fast, adaptive's readout): each score / count bucket / label's probability
    averaged across the calls, then the type's OWN single-readout rule on that average — a rating
    ``rate_readout``'s (the band with the most mass, a tie to the LOWER band; the likeliest score
    inside it, a tie to the lower; confidence 100 × that band's mass; ``FAST_REASON`` over the
    pool), a count ``rate_hits``' (its likeliest count, ``judge_hits_llm`` against ``pass.min``,
    the pool's mass on that side — an asymmetric FAIL side included, T1), a label ``rate_label``'s
    (P(pass) rounded first, the likeliest label on the verdict's side — a JUDGED label, T2); a pool
    of one readout, or of copies of it, IS that readout; ``calibrated`` only when every readout
    was. The user's worked examples: a "9" and a "2" at 0.95 → FAIL 2 at 50 (which adaptive
    escalates under 80); two PASS readouts at 0.95 / 0.85 → PASS at 90.
  * **Reasoned calls** (each states one answer and one confidence): the call's HEADLINE confidence
    is support for its own band (a rating: its verdict band; a count: its side of ``pass.min``; a
    label: its label), averaged per band over the calls; the most supported band wins (a tie to
    the lower; among the bands a call answered), its score / count the MEAN of its calls', its
    confidence the band's support (``round``, half to even), its reason the model's own from the
    band's call nearest that mean (the first on a tie; 7, 9, 10 → the 9's, wherever the nearest
    call stands in the band). The worked examples: "PASS 9 conf 95" +
    "FAIL 2 conf 95" → FAIL 2 at 48; "PASS 9 conf 95" + "PASS 8 conf 90" → PASS 8.5 at 92; "PASS 9
    conf 95" + "MARGINAL 6 conf 60" → PASS 9 at 48 — and the hits and label analogues (a count AT
    pass.min on the PASS side). Each call's band is read under the CRITERION's pass block (a lower
    PASS line, two bands); the mean is exact on the unit and stored as
    ``units.rounding.as_number`` stores it (7, 7, 8 → 7.3333). A calibrated headline
    (muse-glimmer's) pools the calls' CALIBRATED numbers — never the curve applied to the pooled
    one —, on ONE scale (a headline one call lacks: every call's stated number, ``calibrated``
    null and the note saying so); an adaptive escalation's guided reasoned calls pool the same
    way.
  * **The unit agrees with the answer** (``units.judging.verdict_of``) and carries no rule; an
    aggregate level's ``mean`` (``units.combining.combine``) is untouched; a value has no mean.
"""

from __future__ import annotations

import math
from fractions import Fraction
from types import SimpleNamespace

import pytest

import config
from confidence import assessment as confidence_assessment
from confidence import wording as confidence_wording
from inference import measurement as inference_measurement
from inference import transport
from llm import answers as llm_answers
from llm import confidence as llm_confidence
from llm.answers import HitsScheme
from models._fast import FastCalibration
from models.confidence import ConfidenceConfig
from scoring import settings as scoring_settings
from test_fast_mode import _readout, readout_response
from test_hits_answers import _stream
from test_label_answers import _read
from test_reference_guidance import (  # noqa: F401 -- the fixtures
    CHOICE,
    JUDGED_LEVELS,
    LEVELS,
    MUSE,
    SOLO,
    UNJUDGED,
    YESNO,
    _c,
    _entry,
    _example,
    _house_examples,
    _json,
    _Model,
    _plan,
    _run,
    _stated,
    _user_images,
    checked_in,
    e2e,
)
from units import answering, pooling
from units import combining as units_combining
from units import detail as units_detail
from units import distribution as units_distribution
from units import judging as units_judging
from units import settings as units_settings
from units import unit as units_unit

BLOCK = scoring_settings.DEFAULT_RATING_PASS
STATED = ConfidenceConfig()


def _rated(top, block=BLOCK, calibration=None):
    """A rating readout over the digits ``top`` (digit = score − 1), rated."""
    return llm_confidence.rate_readout(_readout(top), block, calibration)


def _same_unit(pooled, one):
    """The same unit — its point exactly, its buckets' masses to the float (an average of three
    copies of a mass may differ from it in the last place)."""
    assert (pooled.type, pooled.point, pooled.censored, pooled.rule) == (
        one.type, one.point, one.censored, one.rule)
    assert [(b.lo, b.hi) for b in pooled.dist] == [(b.lo, b.hi) for b in one.dist]
    assert [b.p for b in pooled.dist] == pytest.approx([b.p for b in one.dist], abs=1e-12)


def _agrees(result, block):
    """The pool's unit judged by units gives the pool's verdict, and carries no rule."""
    assert result["unit"].rule is None
    if result["verdict"] is not None:
        assert units_judging.verdict_of(result["unit"], block) == result["verdict"]


# ===========================================================================
# Readouts — a rating
# ===========================================================================


def test_two_sure_readouts_that_disagree_pool_to_a_tie_and_fail():
    """The user's example: "9 at 0.95" and "2 at 0.95", each with its rest in its own band, pool to
    PASS 0.5 / FAIL 0.5 (MARGINAL 0) — a tie, so the LOWER band: FAIL, its likeliest score 2,
    confidence 50 (never F7's MARGINAL 5.5, a verdict no readout gave)."""
    nine, two = _rated({"8": 0.95, "9": 0.05}), _rated({"1": 0.95, "0": 0.05})
    assert (nine["score"], nine["confidence"], two["score"], two["confidence"]) == (9, 100, 2, 100)
    pool = llm_confidence.mean_readouts([nine, two], BLOCK)
    assert (pool["score"], pool["verdict"], pool["confidence"]) == (2, "FAIL", 50)
    assert pool["reason"] == config.FAST_REASON.format(PASS=0.5, MARGINAL=0.0, FAIL=0.5)
    assert pool["block"]["verdict_probability"] == 0.5 and pool["block"]["band"]["MARGINAL"] == 0.0
    assert pool["block"]["headline"] == "readout" and pool["block"]["calibrated"] is None
    assert pool["unit"].point == 2
    assert {int(b.lo): round(b.p, 4) for b in pool["unit"].dist} == {1: 0.025, 2: 0.475,
                                                                    9: 0.475, 10: 0.025}
    _agrees(pool, BLOCK)
    # Under adaptive its confidence is the signal: 50 < escalate_below 80 escalates.
    assert pool["confidence"] < 80


def test_two_pass_readouts_pool_to_their_pass_mass():
    """The user's example: PASS 0.95 and PASS 0.85 → PASS at round(100 × 0.9) = 90, the score the
    pool's most probable PASS score (9 at 0.475 over 8 at 0.425)."""
    a, b = _rated({"8": 0.95, "1": 0.05}), _rated({"7": 0.85, "2": 0.15})
    assert (a["confidence"], b["confidence"]) == (95, 85)
    pool = llm_confidence.mean_readouts([a, b], BLOCK)
    assert (pool["score"], pool["verdict"], pool["confidence"]) == (9, "PASS", 90)
    assert pool["reason"] == config.FAST_REASON.format(PASS=0.9, MARGINAL=0.0, FAIL=0.1)
    _agrees(pool, BLOCK)


def test_the_score_is_read_inside_the_winning_band_a_tie_to_the_lower():
    """The pool's FAIL band wins (0.6) though its single likeliest score is a PASS 10 (0.4): the
    score is the likeliest INSIDE the band — 1 and 2 tie at 0.275, so the lower, 1."""
    a, b = _rated({"9": 0.8, "1": 0.1, "0": 0.1}), _rated({"1": 0.45, "0": 0.45, "2": 0.1})
    pool = llm_confidence.mean_readouts([a, b], BLOCK)
    assert (pool["score"], pool["verdict"], pool["confidence"]) == (1, "FAIL", 60)
    assert max(pool["unit"].dist, key=lambda bucket: bucket.p).lo == 10
    _agrees(pool, BLOCK)


def test_a_band_tie_goes_to_the_lower_band():
    """PASS 0.5 against MARGINAL 0.5: MARGINAL, its likeliest score 5."""
    a, b = _rated({"8": 0.9, "7": 0.1}), _rated({"4": 0.9, "3": 0.1})
    pool = llm_confidence.mean_readouts([a, b], BLOCK)
    assert (pool["score"], pool["verdict"], pool["confidence"]) == (5, "MARGINAL", 50)
    _agrees(pool, BLOCK)


@pytest.mark.parametrize("top, block", [
    ({"9": 0.50, "8": 0.10, "6": 0.33, "2": 0.02, "1": 0.05}, BLOCK),
    ({"9": 0.40, "5": 0.30, "4": 0.30}, BLOCK),
    ({"8": 0.4, "7": 0.4, "1": 0.2}, BLOCK),                         # a score tie: the lower
    ({"6": 0.30, "7": 0.25, "0": 0.45}, {"min": 7, "marginal_min": 7}),  # two bands
    ({"5": 0.5, "2": 0.5}, {"min": 6, "marginal_min": 3}),           # a band tie: the lower
])
def test_a_pool_of_one_readout_or_of_its_copies_is_that_readout(top, block):
    """Judged EXACTLY like one answer: one readout pooled alone — or with copies of itself — is
    that readout, its score, verdict, confidence, reason and unit."""
    one = _rated(top, block)
    for copies in (1, 2, 3):
        pool = llm_confidence.mean_readouts([one] * copies, block)
        assert (pool["score"], pool["verdict"], pool["confidence"], pool["reason"]) == (
            one["score"], one["verdict"], one["confidence"], one["reason"])
        _same_unit(pool["unit"], one["unit"])
        assert pool["block"]["verdict_probability"] == one["block"]["verdict_probability"]


def test_a_pool_is_calibrated_only_when_every_readout_was():
    calibration = FastCalibration(temperature=1.3)
    a, b = _rated({"8": 0.9, "1": 0.1}, calibration=calibration), _rated({"7": 0.8, "2": 0.2},
                                                                          calibration=calibration)
    pool = llm_confidence.mean_readouts([a, b], BLOCK)
    assert pool["block"]["headline"] == "calibrated" and pool["block"]["calibrated"] == pool["confidence"]
    mixed = llm_confidence.mean_readouts([a, _rated({"7": 0.8, "2": 0.2})], BLOCK)
    assert mixed["block"]["headline"] == "readout" and mixed["block"]["calibrated"] is None


# ===========================================================================
# Readouts — a count, a label
# ===========================================================================

NUMBER_PATH = HitsScheme(kind="number", cap=None, max_tokens=config.HITS_NUMBER_MAX_TOKENS,
                         need=None)


def _counts(probs: dict[int, float]):
    """A believed number-path readout of the counts ``probs``, every branch resolved."""
    rows = [(n, n, p) for n, p in probs.items()]
    return SimpleNamespace(buckets=lambda: rows, coverage=1.0, unseen_bound=0.0,
                           unresolved_mass=0.0, steps=1, tokens=2)


def _rated_hits(probs, answer):
    return llm_answers.rate_hits(_counts(probs), NUMBER_PATH, answer)


def _hits_answer(pass_min: int) -> dict:
    return _c(answer={"type": "hits", "pass": {"min": pass_min}}).resolved_answer()


def test_an_asymmetric_fail_side_count_pool(checked_in):
    """T1: pass.min 3; "1 0.6 / 5 0.4" and "2 0.7 / 6 0.3" pool to 1 0.3, 2 0.35, 5 0.2, 6 0.15 —
    read as one readout: the likeliest count 2, FAIL, its confidence the pool's P(count < 3) 0.65
    (never the readouts' lowest, 60, nor F7's mean count 1.5), on detail.answer too; the reason the
    readout sentence over the pool; the unit the pooled distribution, its bands, no rule."""
    answer = _hits_answer(3)
    a, b = _rated_hits({1: 0.6, 5: 0.4}, answer), _rated_hits({2: 0.7, 6: 0.3}, answer)
    assert (a["count"], a["confidence"], b["count"], b["confidence"]) == (1, 60, 2, 70)
    pool = llm_answers.guided_mean([a, b], answer, judged=True, readouts=True)
    assert (pool["score"], pool["verdict"], pool["confidence"]) == (
        scoring_settings.SCORE_LO, "FAIL", 65)
    assert pool["detail"]["count"] == 2 and pool["detail"]["confidence"] == 65
    assert pool["detail"]["censored"] is False and pool["detail"]["calls"] == 2
    top = config.FAST_LABEL_REASON_SEP.join(
        config.FAST_HITS_REASON_ITEM.format(count=n, mark="", p=p,
                                            decimals=units_settings.DETAIL_FLOAT_DECIMALS)
        for n, p in (("2", 0.35), ("1", 0.3), ("5", 0.2)))
    assert pool["reason"] == config.FAST_HITS_REASON.format(
        top=top, min=3, p=0.35, decimals=units_settings.DETAIL_FLOAT_DECIMALS)
    report = units_detail.report_for(pool["unit"], "llm", {"answer": answer})
    assert "rule" not in report and report["bands"] == {"PASS": 0.35, "FAIL": 0.65,
                                                       "unsettled": 0.0}
    assert [(row["lo"], row["p"]) for row in report["distribution"]] == [
        (1, 0.3), (2, 0.35), (5, 0.2), (6, 0.15)]
    _agrees(pool, {"min": 3})


def test_two_sure_counts_that_disagree_pool_to_the_lower_tie(checked_in):
    """The rating example's count analogue: "5 at 0.95" and "0 at 0.95" pool to 0 and 5 at 0.475
    each — a tie, so the lower count, 0, FAIL at 50 (F7 said PASS 2.5)."""
    answer = _hits_answer(2)
    a, b = _rated_hits({5: 0.95, 4: 0.05}, answer), _rated_hits({0: 0.95, 1: 0.05}, answer)
    pool = llm_answers.guided_mean([a, b], answer, judged=True, readouts=True)
    assert (pool["detail"]["count"], pool["verdict"], pool["confidence"]) == (0, "FAIL", 50)
    _agrees(pool, {"min": 2})


@pytest.mark.parametrize("probs", [{1: 0.6, 5: 0.4}, {3: 0.5, 2: 0.5}, {0: 0.2, 7: 0.7, 9: 0.1}])
def test_a_pool_of_one_count_readout_is_that_readout(checked_in, probs):
    answer = _hits_answer(3)
    one = _rated_hits(probs, answer)
    for copies in (1, 2):
        pool = llm_answers.guided_mean([one] * copies, answer, judged=True, readouts=True)
        assert (pool["score"], pool["verdict"], pool["confidence"], pool["reason"]) == (
            one["score"], one["verdict"], one["confidence"], one["reason"])
        _same_unit(pool["unit"], one["unit"])
        assert pool["detail"]["count"] == one["count"]


def test_a_count_pool_reads_its_cap_bucket_as_one_readout_does():
    """The scheme's "C or more" bucket is a count a readout may answer (censored); an
    unresolved branch below it never is."""
    block = {"min": 2}
    a = units_unit.hits_unit(
        9, units_distribution.from_buckets([(9, None, 0.6), (1, 1, 0.4)]), censored=True)
    b = units_unit.hits_unit(
        0, units_distribution.from_buckets([(9, None, 0.5), (0, 0, 0.5)]), censored=True)
    pool = pooling.pool_readouts([a, b], block, cap=9)
    assert (pool.unit.point, pool.unit.censored, pool.verdict, pool.confidence) == (9, True, "PASS", 55)
    branch = units_unit.hits_unit(1, units_distribution.from_buckets([(4, None, 0.9), (1, 1, 0.1)]))
    pool = pooling.pool_readouts([branch], block, cap=None)
    assert (pool.unit.point, pool.unit.censored, pool.verdict) == (1, False, "FAIL")


def test_a_judged_label_readout_pool_is_the_single_readout_rule(checked_in):
    """T2: a judged choice (pass 'utility bill'): "0.7 / 0.2 / 0.1" (PASS at 70) and "0.2 / 0.5 /
    0.3" (FAIL at 80) pool to 0.45 / 0.35 / 0.2 — P(pass) 0.45, FAIL, the likeliest label on the
    FAIL side 'permit', confidence 55: exactly ``rate_label``'s judgement of that distribution."""
    c = _c(answer=CHOICE)
    answer = c.resolved_answer()
    a, b = _read(c, [0.7, 0.2, 0.1]), _read(c, [0.2, 0.5, 0.3])
    assert (a["verdict"], a["confidence"], b["verdict"], b["confidence"]) == ("PASS", 70, "FAIL", 80)
    pool = llm_answers.guided_mean([a, b], answer, judged=True, readouts=True)
    assert (pool["verdict"], pool["detail"]["label"], pool["confidence"]) == ("FAIL", "permit", 55)
    single = llm_answers.judge_distribution([0.45, 0.35, 0.2], answer, judged=True)
    assert (single["verdict"], single["index"], single["confidence"]) == ("FAIL", 1, 55)
    assert pool["reason"] == config.FAST_LABEL_REASON.format(
        top=config.FAST_LABEL_REASON_SEP.join(
            config.FAST_LABEL_REASON_LABEL.format(label=label, p=p,
                                                  decimals=units_settings.DETAIL_FLOAT_DECIMALS)
            for label, p in (("utility bill", 0.45), ("permit", 0.35), ("other", 0.2))),
        p=0.45, decimals=units_settings.DETAIL_FLOAT_DECIMALS)
    _agrees(pool, answering.pass_block("llm", {"answer": answer}))
    # A yes / no: "yes 0.9" and "yes 0.3" pool to yes 0.6 — PASS, 'yes', 60.
    yn = _c(answer=YESNO)
    pool = llm_answers.guided_mean([_read(yn, [0.9, 0.1]), _read(yn, [0.3, 0.7])],
                                   yn.resolved_answer(), judged=True, readouts=True)
    assert (pool["verdict"], pool["detail"]["label"], pool["confidence"]) == ("PASS", "yes", 60)


@pytest.mark.parametrize("answer, judged, probs", [
    (CHOICE, True, [0.6, 0.3, 0.1]),
    (UNJUDGED, False, [0.2, 0.2, 0.6]),
    (LEVELS, False, [0.4, 0.4, 0.2]),                               # a tie: the first listed
])
def test_a_pool_of_one_label_readout_is_that_readout(checked_in, answer, judged, probs):
    c = _c(score=judged, answer=answer)
    one = _read(c, probs)
    for copies in (1, 2):
        pool = llm_answers.guided_mean([one] * copies, c.resolved_answer(), judged=judged,
                                       readouts=True)
        assert (pool["score"], pool["verdict"], pool["confidence"], pool["reason"]) == (
            one["score"], one["verdict"], one["confidence"], one["reason"])
        assert pool["detail"]["label"] == one["label"] and pool["unit"].rule is None
        assert pool["unit"].dist == one["unit"].dist and pool["unit"].point == one["unit"].point


# ===========================================================================
# Reasoned calls — a rating
# ===========================================================================


def _said(score, confidence, reason=None, rating_pass=BLOCK):
    """A reasoned rating answer as the validator returns it (judged under ``rating_pass``)."""
    from scoring.banding import verdict_from_score

    return {"score": score, "verdict": verdict_from_score(score, rating_pass),
            "confidence": confidence, "reason": reason or f"{score} at {confidence}",
            "stated_defaulted": False}


def _pooled(answers, conf=STATED, rating_pass=BLOCK):
    """``mean_stated`` and what the result reports from it (``assess``, ``rating_unit``)."""
    answer = llm_confidence.mean_stated(answers, conf, rating_pass)
    block, headline = confidence_assessment.assess(answer, conf, rating_pass)
    return answer, block, headline, llm_confidence.rating_unit(answer, conf)


@pytest.mark.parametrize("calls, expected", [
    # The user's worked examples (default bands).
    ([(9, 95), (2, 95)], (2, "FAIL", 48, "2 at 95")),        # support 47.5 / 47.5: a tie → FAIL
    ([(9, 95), (8, 90)], (8.5, "PASS", 92, "9 at 95")),      # round(92.5) → 92; 9 and 8 tie: first
    ([(9, 95), (6, 60)], (9, "PASS", 48, "9 at 95")),        # PASS 47.5 over MARGINAL 30
    # A band tie between PASS and MARGINAL: the lower.
    ([(8, 80), (5, 80)], (5, "MARGINAL", 40, "5 at 80")),
    # Never a score outside its band: PASS 100/3 over FAIL 30 — the PASS calls' mean 8 (the mean
    # of all three, 5.6667, would be a MARGINAL no call gave); 9 and 7 tie for nearest: the first.
    ([(9, 50), (7, 50), (1, 90)], (8, "PASS", 33, "9 at 50")),
    # Supports that count, not votes: one FAIL at 90 outweighs two PASS calls at 40.
    ([(9, 40), (8, 40), (2, 90)], (2, "FAIL", 30, "2 at 90")),
    # No support anywhere: the lowest band a call answered (MARGINAL) — never a FAIL no call gave.
    ([(9, 0), (5, 0)], (5, "MARGINAL", 0, "5 at 0")),
    # The reason is the winning band's call NEAREST its mean, wherever it stands: 7, 9, 10 → 26/3
    # (stored 8.6667), the 9's (neither the band's first call, the 7, nor its last, the 10);
    # 7, 10, 8 → 25/3 (8.3333), the 8's (its last call, neither the first nor the middle).
    ([(7, 90), (9, 90), (10, 90)], (8.6667, "PASS", 90, "9 at 90")),
    ([(7, 90), (10, 90), (8, 90)], (8.3333, "PASS", 90, "8 at 90")),
])
def test_reasoned_ratings_pool_by_support(calls, expected):
    answer, block, headline, unit = _pooled([_said(s, c) for s, c in calls])
    assert (answer["score"], answer["verdict"], headline, answer["reason"]) == expected
    assert block["headline"] == "stated" and block["stated"] == expected[2]
    # The unit's point is the EXACT mean the stored number stands for (26/3 for 8.6667).
    assert unit.point == Fraction(expected[0]).limit_denominator(100) and unit.rule is None
    assert units_judging.verdict_of(unit, BLOCK) == expected[1]


@pytest.mark.parametrize("rating_pass, calls, expected", [
    # A lower PASS line (min 6): the 6 is PASS — PASS 40 over FAIL 30 — where the default bands
    # would call it MARGINAL.
    ({"min": 6, "marginal_min": 3}, [(6, 80), (2, 60)], (6, "PASS", 40, "6 at 80")),
    # Two bands (min = marginal_min = 7): the 5 and the 6 are FAIL — FAIL 100/3 over PASS 20 —
    # where the default bands would call them MARGINAL; their mean 5.5, the 5 and the 6 equally
    # near it: the first.
    ({"min": 7, "marginal_min": 7}, [(8, 60), (5, 50), (6, 50)], (5.5, "FAIL", 33, "5 at 50")),
])
def test_reasoned_ratings_pool_under_the_criterions_pass_block(rating_pass, calls, expected):
    """A call's band is read under the CRITERION's rating pass block, never the default bands."""
    answer, block, headline, unit = _pooled([_said(s, c, rating_pass=rating_pass) for s, c in calls],
                                            rating_pass=rating_pass)
    assert (answer["score"], answer["verdict"], headline, answer["reason"]) == expected
    assert block["stated"] == expected[2]
    assert unit.point == Fraction(expected[0]).limit_denominator() and unit.rule is None
    assert units_judging.verdict_of(unit, rating_pass) == expected[1]
    assert (
        units_judging.verdict_of(unit, BLOCK) != expected[1])  # the default bands disagree


def test_a_reasoned_pools_score_is_its_exact_mean_stored_to_four_places():
    """The winning band's mean is EXACT on the unit (22/3) and STORED as
    ``units.rounding.as_number`` stores it — 7.3333, never a rounded 7.3 or 7 —; the reason the
    call nearest it (the first 7)."""
    answer, block, headline, unit = _pooled([_said(7, 90, "a"), _said(7, 90, "b"),
                                             _said(8, 90, "c")])
    assert (answer["score"], answer["verdict"], headline, answer["reason"]) == (
        7.3333, "PASS", 90, "a")
    assert unit.point == Fraction(22, 3) and units_judging.verdict_of(unit, BLOCK) == "PASS"


def test_a_calibrated_headline_pools_the_calls_calibrated_numbers(checked_in):
    """muse-glimmer's headline is calibrated (on the stated signal): each call's support is its
    CALIBRATED confidence, the pool's calibrated number those pooled on the winning band — never
    the curve applied again to the pooled stated number (curve(0.48) is 0)."""
    conf = checked_in.get(MUSE).confidence
    assert conf.headline == "calibrated"
    c95 = confidence_assessment.assess(_said(9, 95), conf, BLOCK)[1]
    assert c95 == 93
    answer, block, headline, unit = _pooled([_said(9, 95), _said(2, 95)], conf)
    assert (answer["score"], answer["verdict"]) == (2, "FAIL")
    assert block["headline"] == "calibrated" and headline == block["calibrated"] == 46  # round(46.5)
    assert block["stated"] == 48
    assert int(round(confidence_assessment.apply(conf.calibration.points, 0.48))) == 0
    # The scale decides: stated support says FAIL (128 > 95), calibrated PASS (93 > 2 × 44).
    c64 = confidence_assessment.assess(_said(2, 64), conf, BLOCK)[1]
    assert c64 == 44
    answer, block, headline, _ = _pooled([_said(9, 95), _said(2, 64), _said(3, 64)], conf)
    assert (answer["score"], answer["verdict"], headline) == (9, "PASS", 31)
    assert block["stated"] == 32


def test_a_headline_not_every_call_has_pools_every_calls_stated_number():
    """One scale: under ``headline: calibrated`` on a signal one call lacks, the pool is on EVERY
    call's stated number, never calibrated and stated numbers mixed. Call 0 measured a
    distribution (PASS 9 stated 95; verdict_probability 0.3 → calibrated 30, its headline), call 1
    measured nothing (FAIL 2 stated 60, its headline the stated 60). Stated support: PASS 47.5
    over FAIL 30 → PASS 9 at 48 — ``calibrated`` null, the pooled stated number the headline,
    ``confidence.wording.CONFIDENCE_POOLED_STATED_NOTE`` the note. (Each call's own headline as
    support — 30 and 60 — would answer FAIL 2 at 30.)"""
    from common.logprobs import Distribution

    conf = ConfidenceConfig.model_validate({
        "method": "logprobs", "headline": "calibrated",
        "calibration": {"signal": "verdict_probability", "points": [[0.0, 0.0], [1.0, 100.0]]}})
    measured = {**_said(9, 95), inference_measurement.DIST_KEY: Distribution(
        probs={9: 0.3, 2: 0.7}, unresolved=(), coverage=1.0, sampled=9, lo=1, hi=10)}
    bare = _said(2, 60)
    one, top = confidence_assessment.assess(measured, conf, BLOCK)
    assert (one["headline"], one["calibrated"], top) == ("calibrated", 30, 30)
    one, top = confidence_assessment.assess(bare, conf, BLOCK)
    assert (one["headline"], one["calibrated"], top) == ("stated", None, 60)
    answer, block, headline, unit = _pooled([measured, bare], conf)
    assert (answer["score"], answer["verdict"], headline, answer["reason"]) == (
        9, "PASS", 48, "9 at 95")
    assert (block["headline"], block["stated"], block["calibrated"]) == ("stated", 48, None)
    assert block["note"].endswith(
        "; " + confidence_wording.CONFIDENCE_POOLED_STATED_NOTE.format(
            signal="verdict_probability"))
    assert block["note"].startswith("the mixture of 1 of 2 calls' distributions")
    assert block["verdict_probability"] == 0.3                  # the measured call's: a shadow
    assert units_judging.verdict_of(unit, BLOCK) == "PASS"


# ===========================================================================
# Reasoned calls — a count, a label
# ===========================================================================


def _hits_calls(answer, calls):
    return [_stated(answer, {"count": n, "confidence": c, "reason": f"{n} at {c}"}, True)
            for n, c in calls]


@pytest.mark.parametrize("calls, expected", [
    ([(4, 80), (1, 60)], (4, "PASS", 40, "4 at 80")),          # PASS 40 over FAIL 30
    ([(2, 80), (1, 60)], (2, "PASS", 40, "2 at 80")),          # a count AT pass.min is PASS
    ([(4, 80), (1, 80)], (1, "FAIL", 40, "1 at 80")),          # a tie: FAIL
    ([(4, 90), (3, 80)], (3.5, "PASS", 85, "4 at 90")),        # one side: the mean count
    ([(4, 90), (1, 30), (0, 30)], (4, "PASS", 30, "4 at 90")),  # support, not votes
    # The reason is the winning side's call NEAREST its mean count: 2, 5, 6 → 13/3 (stored
    # 4.3333), the 5's — not the side's first call, the 2.
    ([(2, 80), (5, 80), (6, 80)], (4.3333, "PASS", 80, "5 at 80")),
])
def test_reasoned_counts_pool_by_support(checked_in, calls, expected):
    answer = _hits_answer(2)
    pool = llm_answers.guided_mean(_hits_calls(answer, calls), answer, judged=True, readouts=False)
    assert (pool["detail"]["count"], pool["verdict"], pool["confidence"], pool["reason"]) == expected
    assert pool["detail"]["confidence"] == expected[2] and pool["detail"]["source"] == "stated"
    assert pool["unit"].point == Fraction(expected[0]).limit_denominator(100)   # exact: 13/3
    report = units_detail.report_for(pool["unit"], "llm", {"answer": answer})
    assert "rule" not in report and report["point"] == expected[0]
    _agrees(pool, {"min": 2})


def _label_calls(c, calls):
    answer = c.resolved_answer()
    return [_stated(answer, {"answer": label, "confidence": conf, "reason": f"{label} at {conf}"},
                    c.has_verdict())
            for label, conf in calls]


@pytest.mark.parametrize("answer, judged, calls, expected", [
    # A judged choice: FAIL side 90 / 3 over PASS 60 / 3; on it 'permit' (50) over 'other' (40).
    (CHOICE, True, [("utility bill", 60), ("permit", 50), ("other", 40)],
     ("FAIL", "permit", 30, "permit at 50")),
    # A yes / no tie: FAIL, 'no'.
    (YESNO, True, [("yes", 80), ("no", 80)], ("FAIL", "no", 40, "no at 80")),
    # A judged levels: PASS side 80 / 3 over 50 / 3; 'mid' and 'high' tie — the first listed.
    (JUDGED_LEVELS, True, [("high", 40), ("mid", 40), ("low", 50)],
     ("PASS", "mid", 27, "mid at 40")),
    # Unjudged: the most supported label — support, not votes: 'permit' 90 over 'other' 80.
    (UNJUDGED, False, [("permit", 90), ("other", 40), ("other", 40)],
     (None, "permit", 30, "permit at 90")),
    # Unjudged levels tie: the first listed, the lower level.
    (LEVELS, False, [("high", 50), ("low", 50)], (None, "low", 25, "low at 50")),
])
def test_reasoned_labels_pool_by_support(checked_in, answer, judged, calls, expected):
    c = _c(score=judged, answer=answer)
    pool = llm_answers.guided_mean(_label_calls(c, calls), c.resolved_answer(), judged=judged,
                                   readouts=False)
    assert (pool["verdict"], pool["detail"]["label"], pool["confidence"], pool["reason"]) == expected
    assert pool["detail"]["confidence"] == expected[2]
    assert pool["score"] == (
        None if expected[0] is None else scoring_settings.SCORE_HI if expected[0] == "PASS"
        else scoring_settings.SCORE_LO)
    report = units_detail.report_for(pool["unit"], "llm", {"answer": c.resolved_answer()})
    assert "rule" not in report and report["point"] == expected[1]
    assert report["distribution"][expected[1]] == 1.0                 # one stated answer's
    _agrees(pool, answering.pass_block("llm", {"answer": c.resolved_answer()}))


# ===========================================================================
# What stays: aggregate levels, a value, pooled support's rounding
# ===========================================================================


def test_an_aggregate_levels_mean_is_untouched():
    """Rule C is only the guided combine of one unit's calls: a pages / documents mean keeps
    ``units.combining.combine``'s formula — a rating's unrounded mean (9 and 2 → a MARGINAL 5.5),
    a count's mean, a label's mixture, each tagged ``mean``."""
    level = units_combining.combine(
        [units_unit.rating_unit(9), units_unit.rating_unit(2)], "mean", judged=True)
    assert (level.point, level.rule) == (Fraction(11, 2), "mean")
    assert units_judging.judge_rating(level.point, BLOCK) == "MARGINAL"
    level = units_combining.combine(
        [units_unit.hits_unit(5), units_unit.hits_unit(0)], "mean", judged=True)
    assert (level.point, level.rule) == (Fraction(5, 2), "mean")


def test_a_value_has_no_pool():
    found = units_unit.value_unit("0042", found=True, format="text")
    with pytest.raises(ValueError):
        pooling.pool_readouts([found, found], {})
    with pytest.raises(ValueError):
        pooling.pool_stated([found, found], [80, 80], {})


def test_pooled_support_rounds_half_to_even_over_every_call():
    assert pooling.pooled_support([95, 95], [1], 2) == 48               # 47.5
    assert pooling.pooled_support([95, 90], [0, 1], 2) == 92            # 92.5
    assert pooling.pooled_support([95, 90], [0, 1], 2) != math.ceil(92.5)
    assert pooling.pooled_support([100, 100, 100], [0, 1, 2], 3) == 100


# ===========================================================================
# End to end (analyze_document; the model scripted at inference.transport._send)
# ===========================================================================


def test_a_guided_reasoned_rating_mean_end_to_end(e2e, monkeypatch):
    """The worked example through the pipeline: [PASS 9, FAIL 1] then [PASS 8] on qwen3.8-solo —
    "PASS 9 conf 95" and "FAIL 2 conf 95" — answers FAIL 2 at 48, the FAIL call's reason, its
    unit's point 2 and no rule; both rows answered and chosen."""
    c = _c("has a house", model=SOLO, hint="presence", reference={"combine": "mean"})
    ex = _house_examples((9, "PASS"), (1, "FAIL"), (8, "PASS"))
    said = {ex[0][1]: {"score": 9, "verdict": "PASS", "confidence": 95, "reason": "a house"},
            ex[2][1]: {"score": 2, "verdict": "FAIL", "confidence": 95, "reason": "no house"}}
    monkeypatch.setattr(transport, "_send", _Model(
        lambda prompt, _: _json(said[_user_images(prompt)[0]])))
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
    assert entry["status"] == "ok", entry["error"]
    assert (entry["score"], entry["verdict"], entry["confidence"], entry["reason"]) == (
        2, "FAIL", 48, "no house")
    assert entry["detail"]["confidence"]["stated"] == 48
    assert entry["detail"]["unit"]["point"] == 2 and "rule" not in entry["detail"]["unit"]
    rows = entry["detail"]["reference"]["calls"]
    assert sorted(row["score"] for row in rows) == [2, 9] and all(row["chosen"] for row in rows)


@pytest.mark.parametrize("scores, expected", [
    # 7, 7, 8 → the exact mean 22/3 STORED as 7.3333; the two 7s are equally near it: the first.
    ((7, 7, 8), (7.3333, "the first call")),
    # 7, 9, 10 → 26/3, stored 8.6667; the 9 is nearest it — not the band's first call, the 7.
    ((7, 9, 10), (8.6667, "the second call")),
])
def test_a_guided_reasoned_rating_means_stored_score_end_to_end(e2e, monkeypatch, scores, expected):
    """Three PASS calls on qwen3.8-solo at 90 ([PASS, FAIL], [PASS], [PASS]) pool to PASS at 90
    with their exact mean STORED to four places (the entry's score and its unit's point) and the
    model's reason of the call nearest that mean (the first on a tie)."""
    c = _c("has a house", model=SOLO, hint="presence", reference={"combine": "mean"})
    ex = _house_examples((7, "PASS"), (1, "FAIL"), (8, "PASS"), (9, "PASS"))
    said = {ex[0][1]: (scores[0], "the first call"), ex[2][1]: (scores[1], "the second call"),
            ex[3][1]: (scores[2], "the third call")}

    def answer(prompt, _):
        score, reason = said[_user_images(prompt)[0]]
        return _json({"score": score, "verdict": "PASS", "confidence": 90, "reason": reason})

    monkeypatch.setattr(transport, "_send", _Model(answer))
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
    assert entry["status"] == "ok", entry["error"]
    assert len(entry["detail"]["reference"]["calls"]) == 3
    assert (entry["score"], entry["verdict"], entry["confidence"], entry["reason"]) == (
        expected[0], "PASS", 90, expected[1])
    assert entry["detail"]["unit"]["point"] == expected[0] and "rule" not in entry["detail"]["unit"]


def test_a_guided_escalations_reasoned_calls_pool_on_the_escalation_model(e2e, monkeypatch):
    """C: an adaptive rating's guided escalation (muse-glimmer, a calibrated headline) pools its
    calls by rule C too — "PASS 9 at 95" and "FAIL 2 at 95" → FAIL 2, the calibrated headline the
    calls' calibrated 93s pooled (46), the stated 48 — marked ``unguided`` (decision A)."""
    c = _c("has a house", model=SOLO, mode="adaptive", hint="presence",
           reference={"combine": "mean"})
    ex = _house_examples((9, "PASS"), (1, "FAIL"), (8, "PASS"))
    said = {ex[0][1]: {"score": 9, "verdict": "PASS", "confidence": 95, "reason": "a house"},
            ex[2][1]: {"score": 2, "verdict": "FAIL", "confidence": 95, "reason": "no house"}}

    def answer(prompt, model_id):
        if model_id == SOLO:
            return readout_response({"9": 0.4, "5": 0.3, "1": 0.3})         # unsure: escalates
        return _json(said[_user_images(prompt)[0]])

    monkeypatch.setattr(transport, "_send", _Model(answer))
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])), "has a house")
    assert entry["status"] == "ok", entry["error"]
    assert entry["detail"]["model"] == MUSE and entry["detail"]["mode"] == "reasoned"
    assert (entry["score"], entry["verdict"], entry["confidence"], entry["reason"]) == (
        2, "FAIL", 46, "no house")
    assert entry["detail"]["confidence"]["headline"] == "calibrated"
    assert entry["detail"]["confidence"]["stated"] == 48
    assert (
        entry["detail"]["reference"]["calibration"]
        == confidence_wording.REFERENCE_CALIBRATION_UNGUIDED)
    assert len(entry["detail"]["reference"]["escalation_calls"]) == 2


def test_a_guided_fast_judged_label_mean_end_to_end(e2e, monkeypatch):
    """T2 through the pipeline: a judged choice's two guided readouts (each calibrated by
    qwen3.8-solo's choice leaf first) pool to their rows' averaged distribution, judged as one
    readout: the verdict, label and confidence ``judge_distribution`` gives that pool."""
    c = _c(model=SOLO, mode="fast", answer=CHOICE, reference={"combine": "mean"})
    ex = [_example("r00000000000a", "q", {"type": "label", "kind": "choice",
                                          "label": "utility bill"}, "PASS", score=10, value=80),
          _example("r00000000000b", "q", {"type": "label", "kind": "choice", "label": "permit"},
                   "FAIL", score=1, value=60),
          _example("r00000000000c", "q", {"type": "label", "kind": "choice",
                                          "label": "utility bill"}, "PASS", score=10, value=40)]
    tops = {ex[0][1]: {"utility bill": 0.7, "permit": 0.2, "other": 0.1},
            ex[2][1]: {"utility bill": 0.2, "permit": 0.5, "other": 0.3}}

    def answer(prompt, _):
        from test_reference_guidance import _symbols

        symbols = _symbols(prompt)
        return readout_response({symbols[k]: p for k, p in tops[_user_images(prompt)[0]].items()})

    monkeypatch.setattr(transport, "_send", _Model(answer))
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])))
    assert entry["status"] == "ok", entry["error"]
    rows = entry["detail"]["reference"]["calls"]
    assert len(rows) == 2 and {row["verdict"] for row in rows} == {"PASS", "FAIL"}
    labels = ["utility bill", "permit", "other"]
    pooled = [sum(row["unit"]["distribution"][label] for row in rows) / 2 for label in labels]
    single = llm_answers.judge_distribution(pooled, c.resolved_answer(), judged=True)
    assert entry["verdict"] == single["verdict"] == "FAIL"
    assert entry["detail"]["answer"]["label"] == labels[single["index"]] == "permit"
    assert abs(entry["confidence"] - single["confidence"]) <= 1
    unit = entry["detail"]["unit"]
    assert "rule" not in unit and unit["bands"]["PASS"] == pytest.approx(pooled[0], abs=2e-4)


def test_a_guided_fast_asymmetric_count_mean_end_to_end(e2e, monkeypatch):
    """T1 through the pipeline (the number path, qwen3.8-solo's prefill): pass.min 3; "1 0.6 / 5
    0.4" and "2 0.7 / 6 0.3" pool to the likeliest count 2 — FAIL at 65, its reason over the
    pool."""
    c = _c(model=SOLO, mode="fast", answer={"type": "hits", "pass": {"min": 3}},
           reference={"combine": "mean"})
    ex = [_example("r00000000000a", "q", {"type": "hits", "count": 4, "censored": False},
                   "PASS", value=80),
          _example("r00000000000b", "q", {"type": "hits", "count": 0, "censored": False},
                   "FAIL", value=60),
          _example("r00000000000c", "q", {"type": "hits", "count": 5, "censored": False},
                   "PASS", value=40)]
    first = {ex[0][1]: [("1", 0.6), ("5", 0.4)], ex[2][1]: [("2", 0.7), ("6", 0.3)]}

    def answer(prompt, _):
        if prompt["messages"][-1]["role"] == "assistant":             # a continuation readout
            return _stream([("<|im_end|>", 1.0)])
        return _stream(first[_user_images(prompt)[0]], [("<|im_end|>", 1.0)])

    monkeypatch.setattr(transport, "_send", _Model(answer))
    entry = _entry(_run([c], _plan(c, [e for e, _ in ex])))
    assert entry["status"] == "ok", entry["error"]
    assert (entry["detail"]["answer"]["count"], entry["verdict"], entry["confidence"]) == (2, "FAIL", 65)
    assert entry["detail"]["answer"]["confidence"] == 65
    assert sorted(row["answer"]["count"] for row in entry["detail"]["reference"]["calls"]) == [1, 2]
    assert entry["reason"].endswith("P(count >= 3) 0.3500.")
