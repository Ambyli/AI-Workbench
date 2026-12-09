"""The ``units`` package — answer types, judging, combining, reporting and numbers (ZT-603 phase 3b);
every evaluator's unit, the scheduler's unit guard and the text evaluator's
hits / rating; the aggregate levels' invariant, every member's unit handed up and each level's
confidence by its formula, the gate, ``pages_outcome`` against the documents level and the
weighting through the pipeline.
"""

from __future__ import annotations

import itertools
import json
import math
import random
from dataclasses import replace
from fractions import Fraction as F
from types import SimpleNamespace

import pytest

import config
from scoring.banding import verdict_from_score
from scoring.settings import (
    DEFAULT_RATING_PASS,
    FAST_DIGITS,
    FAST_SCORE_OFFSET,
    SCORE_HI,
    SCORE_LO,
    SCORE_PASS_MIN,
)
from units import answering, rounding
from units import combining as units_combining
from units import detail as units_detail
from units import distribution as units_distribution
from units import judging as units_judging
from units import unit as units_unit
from units.settings import FUZZY_CREDIT_FLOOR
from vocabulary import ruleset, taxonomy

# ---------------------------------------------------------------------------------------------
# Answer types and pass blocks
# ---------------------------------------------------------------------------------------------


def test_the_type_tables_agree():
    for criterion_type, types in taxonomy.ANSWER_TYPES_BY_CRITERION.items():
        assert types[0] == taxonomy.DEFAULT_ANSWER_TYPE_BY_CRITERION[criterion_type]
    assert taxonomy.DEFAULT_ANSWER_TYPE_BY_CRITERION["cv"] == taxonomy.FIXED_ANSWER_TYPE
    assert taxonomy.DEFAULT_ANSWER_TYPE_BY_CRITERION["detector"] == taxonomy.FIXED_ANSWER_TYPE
    assert not set(taxonomy.LABEL_KINDS) & set(ruleset.ANSWER_RULES)
    assert (
        set(units_detail.UNIT_DETAIL) == set(ruleset.ANSWER_RULES)
        == {"rating", "hits", "label", "value"})
    assert taxonomy.ANSWER_DETAIL_TYPES == {"llm": ("hits", "label", "value")}
    # A value is llm only, and adds no other rule than a pick (no mean, no sum).
    assert "value" in taxonomy.ANSWER_TYPES_BY_CRITERION["llm"]
    assert "value" not in taxonomy.ANSWER_TYPES_BY_CRITERION["text"]
    assert ruleset.ANSWER_RULES["value"] == ("any", "worst", "all")


@pytest.mark.parametrize("criterion_type, answer, want", [
    ("llm", None, "rating"), ("text", None, "hits"), ("cv", None, "rating"), ("detector", None, "rating"),
    ("llm", {"type": "hits"}, "hits"), ("llm", "label", "label"), ("text", {"type": "rating"}, "rating"),
    ("llm", SimpleNamespace(type="label", kind="yesno"), "label"),
])
def test_answer_type_of(criterion_type, answer, want):
    assert answering.answer_type_of(criterion_type, answer) == want


@pytest.mark.parametrize("criterion_type, answer", [
    ("text", {"type": "label"}), ("cv", {"type": "hits"}), ("llm", {"type": "yesno"}), ("pdf", None),
])
def test_answer_type_of_refuses(criterion_type, answer):
    with pytest.raises(ValueError):
        answering.answer_type_of(criterion_type, answer)


def test_kind_of():
    assert answering.kind_of({"type": "label", "kind": "levels"}) == "levels"
    assert answering.kind_of({"type": "hits"}) is None and answering.kind_of(None) is None


@pytest.mark.parametrize("criterion_type, options, want", [
    ("llm", {"answer": None}, {"min": 7, "marginal_min": 4}),
    ("llm", {"answer": {"type": "rating", "pass": {"min": 8.5}}}, {"min": 8.5, "marginal_min": 4}),
    ("llm", {"answer": {"type": "rating", "pass": {}}}, {"min": 7, "marginal_min": 4}),
    ("llm", {"answer": {"type": "rating", "pass": None}}, {"min": 7, "marginal_min": 4}),
    ("llm", {"answer": {"type": "hits", "pass": None}}, {"min": 1}),
    ("text", {"answer": {"type": "hits", "pass": {"min": 3}}}, {"min": 3}),
    ("text", {"answer": {"type": "hits", "up_to": None}}, {"min": 1}),
    ("llm", {"answer": {"type": "label", "kind": "yesno", "pass": None}}, {"labels": ["yes"]}),
    ("llm", {"answer": {"type": "label", "kind": "choice", "pass": {"labels": ["a"]}}}, {"labels": ["a"]}),
    ("cv", {}, {"min": 7, "marginal_min": 4}),
    ("detector", {}, {"min": 7, "marginal_min": 4}),
    # The one answer without a verdict: a choice / levels without pass.labels.
    ("llm", {"answer": {"type": "label", "kind": "choice", "pass": None}}, None),
    ("llm", {"answer": {"type": "label", "kind": "levels", "pass": {}}}, None),
])
def test_pass_block(criterion_type, options, want):
    """The resolved pass block — read off the answer alone, never the criterion's score (ZT-603:
    score only leaves the overall). None exactly when the answer has no verdict
    (units.answering.has_verdict)."""
    assert answering.pass_block(criterion_type, options) == want
    assert answering.has_verdict(criterion_type, options) is (want is not None)


def test_rating_pass_defaults_where_no_rating_judges():
    assert answering.rating_pass("llm", {"answer": {"type": "rating", "pass": {"min": 9}}}) == {
        "min": 9, "marginal_min": 4}
    assert answering.rating_pass("llm", {"answer": {"type": "rating"}}) == DEFAULT_RATING_PASS
    assert answering.rating_pass("llm", {"answer": {"type": "hits"}}) == DEFAULT_RATING_PASS


@pytest.mark.parametrize("answer, want", [
    # A count is read in full (ZT-603, S2) — pass.min no longer caps it — or up to up_to.
    ({"type": "hits", "pass": {"min": 1}}, None),
    ({"type": "hits", "pass": {"min": 12}}, None),
    ({"type": "hits", "pass": {"min": 3}, "up_to": 9}, 9),
    ({"type": "hits", "pass": None, "up_to": 9}, 9),
    ({"type": "hits", "pass": None, "up_to": None}, None),
])
def test_hits_need(answer, want):
    assert answering.hits_need(answer) == want


# ---------------------------------------------------------------------------------------------
# Judging
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("score, block, want", [
    (7, DEFAULT_RATING_PASS, "PASS"), (6, DEFAULT_RATING_PASS, "MARGINAL"), (4, DEFAULT_RATING_PASS, "MARGINAL"),
    (3, DEFAULT_RATING_PASS, "FAIL"), (F(27, 4), DEFAULT_RATING_PASS, "MARGINAL"),      # 6.75 unrounded
    (F(699996, 100000), DEFAULT_RATING_PASS, "MARGINAL"),
    (8, {"min": 9, "marginal_min": 5}, "MARGINAL"), (9, {"min": 9, "marginal_min": 5}, "PASS"),
    (4.9, {"min": 9, "marginal_min": 5}, "FAIL"), (7.5, {"min": 7.5, "marginal_min": 7.5}, "PASS"),
    (7.4, {"min": 7.5, "marginal_min": 7.5}, "FAIL"), (7.4, {"min": 7.4, "marginal_min": 4}, "PASS"),
])
def test_judge_rating(score, block, want):
    assert units_judging.judge_rating(score, block) == want


def test_a_decimal_line_is_the_decimal_sent():
    """At threshold 0.85 a ratio of 0.87 is exactly 7.4, so a line sent as 7.4 PASSes it."""
    closeness = units_judging.rate_closeness(0.87, {"match": "fuzzy", "fuzzy_threshold": 0.85})
    assert closeness == F(37, 5)
    assert units_judging.judge_rating(closeness, {"min": 7.4, "marginal_min": 4}) == "PASS"


def test_verdict_from_score_requires_a_block():
    with pytest.raises(TypeError):
        verdict_from_score(7)                                       # noqa — the block is required
    with pytest.raises(ValueError):
        verdict_from_score(True, DEFAULT_RATING_PASS)


def test_normalised_score_is_the_identity_at_the_default_block():
    for s in [F(n, 4) for n in range(4, 41)]:
        assert units_judging.normalised_score(s, DEFAULT_RATING_PASS) == s


@pytest.mark.parametrize("block", [
    {"min": 9, "marginal_min": 5}, {"min": 8, "marginal_min": 8}, {"min": 10, "marginal_min": 2},
    {"min": 5, "marginal_min": 1}, {"min": 7.5, "marginal_min": 4.5},
])
def test_normalised_score_maps_each_band_onto_its_default_band(block):
    grid = [F(n, 8) for n in range(8, 81)]
    mapped = [units_judging.normalised_score(s, block) for s in grid]
    assert mapped == sorted(mapped)                                  # monotone
    for s, m in zip(grid, mapped):
        assert units_judging.judge_rating(m, DEFAULT_RATING_PASS) == units_judging.judge_rating(
            s, block)
        assert SCORE_LO <= m <= SCORE_HI
    if block["min"] == 10:
        assert units_judging.normalised_score(10, block) == 10


def _head_score_text(count, best_ratio, opts):
    """41be786's analysis.text_eval.score_text score (the oracle judge_hits_text must equal)."""
    if count >= max(1, opts["min_count"]):
        return SCORE_HI
    if opts["match"] == "fuzzy" and best_ratio >= FUZZY_CREDIT_FLOOR:
        near_miss_top = SCORE_PASS_MIN - 1
        span = max(1e-6, opts["fuzzy_threshold"] - FUZZY_CREDIT_FLOOR)
        closeness = min(1.0, (best_ratio - FUZZY_CREDIT_FLOOR) / span)
        return max(SCORE_LO, min(near_miss_top, int(round(SCORE_LO + (near_miss_top - SCORE_LO) * closeness))))
    return SCORE_LO


def _text_opts(match, need, threshold=0.85):
    return {"match": match, "fuzzy_threshold": threshold, "answer": {"type": "hits", "pass": {"min": need}}}


@pytest.mark.parametrize("match", ["contains", "exact", "regex", "fuzzy"])
def test_judge_hits_text_equals_the_head_rubric(match):
    for need, count, ratio, threshold in itertools.product(
            (1, 2, 3), (0, 1, 2, 3, 4), [r / 100 for r in range(0, 101, 3)], (0.7, 0.85, 1.0)):
        score, verdict = units_judging.judge_hits_text(
            count, ratio, _text_opts(match, need, threshold))
        want = _head_score_text(count, ratio, {"match": match, "min_count": need, "fuzzy_threshold": threshold})
        assert (score, verdict) == (want, verdict_from_score(want, DEFAULT_RATING_PASS))
    assert units_judging.judge_hits_text(0, 0.8, _text_opts("fuzzy", 1)) == (
        5, "MARGINAL")   # a near miss: MARGINAL


def test_the_text_rubric_is_monotone_and_any_worst_pick_the_max_min_score():
    """Over the FEASIBLE states (a hit needs a window at the threshold, so a count above 0
    has best_ratio >= the threshold and a count of 0 one below it; fractional counts included),
    the rubric is monotone along (count, best_ratio) and the (count, best_ratio) pick's score is
    the max / min score."""
    rng = random.Random(4)
    opts = _text_opts("fuzzy", 2)
    t = F("0.85")
    states = [(F(c, 2), F(r, 100)) for c in range(0, 9) for r in range(0, 101, 5)
              if (c > 0) == (F(r, 100) >= t)]
    for (c1, r1), (c2, r2) in itertools.product(states, repeat=2):
        if c1 <= c2 and r1 <= r2:
            assert (
                units_judging.judge_hits_text(c1, r1, opts)[0]
                <= units_judging.judge_hits_text(c2, r2, opts)[0])
    for _ in range(2000):
        members = [
            units_unit.hits_unit(c, best_ratio=r)
            for c, r in (rng.choice(states) for _ in range(rng.randint(2, 5)))]
        scores = [units_judging.judge_hits_text(m.point, m.best_ratio, opts)[0] for m in members]
        for rule, pick in (("any", max), ("worst", min)):
            k = units_combining.pick_hits(members, rule)
            assert units_judging.judge_hits_text(
                members[k].point, members[k].best_ratio, opts)[0] == pick(scores)


@pytest.mark.parametrize("ratio, threshold, want", [
    (0.85, 0.85, 7), (0.87, 0.85, F(37, 5)), (0.90, 0.85, 8), (0.95, 0.85, 9), (1.0, 0.85, 10),
    (0.84, 0.85, 6), (0.70, 0.85, 4), (0.3, 0.85, 1), (1.0, 1.0, 10), (0.99, 1.0, 6),
])
def test_rate_closeness_fuzzy(ratio, threshold, want):
    assert (
        units_judging.rate_closeness(ratio, {"match": "fuzzy", "fuzzy_threshold": threshold})
        == want)


@pytest.mark.parametrize("match", ["contains", "exact", "regex"])
def test_rate_closeness_exact_modes(match):
    assert units_judging.rate_closeness(1.0, {"match": match, "fuzzy_threshold": 0.85}) == SCORE_HI
    assert units_judging.rate_closeness(0.0, {"match": match, "fuzzy_threshold": 0.85}) == SCORE_LO


@pytest.mark.parametrize("p, want", [(0.5, "FAIL"), (0.50004, "FAIL"), (0.50006, "PASS"), (0.9, "PASS"), (0.1, "FAIL")])
def test_judge_label_reads_the_rounded_probability(p, want):
    score, verdict = units_judging.judge_label(p)
    assert verdict == want and score == (SCORE_HI if want == "PASS" else SCORE_LO)


def test_judge_hits_llm():
    assert units_judging.judge_hits_llm(3, {"min": 3}) == (SCORE_HI, "PASS")
    assert units_judging.judge_hits_llm(2, {"min": 3}) == (SCORE_LO, "FAIL")


# ---------------------------------------------------------------------------------------------
# Combining: each type's rule
# ---------------------------------------------------------------------------------------------


def _random_rating(rng):
    return units_unit.rating_unit(rng.randint(1, 10),
                                  units_distribution.from_probs(
                                      {s: rng.random() for s in rng.sample(range(1, 11), 3)}))


@pytest.mark.parametrize("rule", ["any", "worst", "all", "mean"])
def test_a_rating_level_is_its_rule(rule):
    """any / worst / all keep the first max / min member WHOLE (its own distribution), tagged with
    the rule; mean is the exact, unrounded mean of the points and carries no distribution —
    nothing is combined beyond the formula."""
    rng = random.Random(8)
    norm = "worst" if rule == "all" else rule
    for _ in range(30):
        members = [_random_rating(rng) for _ in range(rng.randint(2, 4))]
        got = units_combining.combine(members, rule, judged=True)
        points = [m.point for m in members]
        if norm == "mean":
            assert got == units_unit.Unit(
                type="rating", point=F(sum(points), len(points)), rule="mean")
        else:
            k = points.index(max(points) if norm == "any" else min(points))
            assert got == replace(members[k], rule=norm)


@pytest.mark.parametrize("rule", ["sum", "mean", "any", "worst", "all"])
def test_a_hits_level_is_its_rule(rule):
    """sum adds the counts, mean averages them (may be fractional), each censored when any member
    is; any / worst keep a member whole — the max / min count, a "9 or more" over an exact 9 for
    the max and an exact count under a lower bound for the min, so the kept member says whether
    the level's count is a lower bound."""
    rng = random.Random(9)
    norm = "worst" if rule == "all" else rule
    for _ in range(60):
        members = []
        for _ in range(rng.randint(2, 4)):
            c = rng.randint(0, 9)
            members.append(units_unit.hits_unit(
                c, units_distribution.from_probs({c: 0.8, rng.randint(0, 9): 0.2}),
                censored=rng.random() < 0.3))
        got = units_combining.combine(members, rule, judged=True)
        points = [m.point for m in members]
        if norm in ("sum", "mean"):
            total = sum(points, F(0))
            assert got.point == (total if norm == "sum" else total / len(points)) and got.dist == ()
            assert got.censored == any(m.censored for m in members) and got.rule == norm
        else:
            want = max(points) if norm == "any" else min(points)
            at = [m for m in members if m.point == want]
            assert got.point == want and got.rule == norm
            assert got.censored == (any(m.censored for m in at) if norm == "any" else all(m.censored for m in at))
            first = next(i for i, m in enumerate(members) if (m.point, m.censored) == (got.point, got.censored))
            assert got == replace(members[first], rule=norm)


def test_text_hits_combine_keeps_the_best_ratio():
    a = units_unit.hits_unit(1, best_ratio=0.9)
    b = units_unit.hits_unit(1, best_ratio=0.95)
    c = units_unit.hits_unit(0, best_ratio=0.7)
    assert units_combining.combine([a, b, c], "any", judged=True).best_ratio == F("0.95")
    assert units_combining.combine([a, b, c], "worst", judged=True).best_ratio == F("0.7")
    summed = units_combining.combine([a, b, c], "sum", judged=True)
    assert summed.point == 2 and summed.best_ratio == F("0.95")
    assert units_combining.combine([a, c], "mean", judged=True).point == F(1, 2)


def _label(p_pass, *, kind="yesno", index=None):
    passed = units_judging.judge_label(p_pass)[1] == "PASS"
    probs = [p_pass, 1 - p_pass] if kind == "yesno" else [p_pass, (1 - p_pass) / 2, (1 - p_pass) / 2]
    return units_unit.label_unit(0 if passed else 1 if index is None else index, probs, kind=kind,
                                 passed=passed, p_pass=p_pass)


@pytest.mark.parametrize("ps", [[0.6, 0.6], [0.2, 0.9, 0.55], [0.4, 0.3]])
def test_label_any_and_worst_keep_the_picked_members_own_probability(ps):
    """Phase 3's pick: judged any / worst keep the first member that passes / fails (else
    the first), WHOLE — its own distribution, P(pass) and confidence; no P(at least one / all
    pass) is computed."""
    members = [_label(p) for p in ps]
    passed = [units_judging.judge_label(p)[1] == "PASS" for p in ps]
    for rule, side in (("any", True), ("worst", False)):
        got = units_combining.combine(members, rule, judged=True)
        k = next((i for i, ok in enumerate(passed) if ok == side), 0)
        assert got == replace(members[k], rule=rule)
        assert got.passed == (any(passed) if rule == "any" else all(passed))
        assert units_judging.bands(got, {"labels": ["yes"]})["PASS"] == round(ps[k], 4)
        assert units_judging.label_confidence(got) == units_judging.label_confidence(members[k])


def test_a_judged_label_mean_is_the_mixture():
    """Phase 3's formula: the members' distributions mixed (a stated member one-hot), PASS iff the
    mixture's P(pass), rounded, is over 0.5, the point the most probable label on that side, the
    confidence 100 × the mixture's P(the verdict's side) — two members at 0.6: PASS at 0.6,
    confidence 60."""
    yes = {"labels": ["yes"]}
    got = units_combining.combine([_label(0.6), _label(0.6)], "mean", judged=True, pass_indexes=[0])
    assert (got.passed, got.point, got.rule) == (True, 0, "mean")
    assert got.p_pass == pytest.approx(0.6) and units_judging.label_confidence(got) == 60
    assert units_judging.bands(got, yes) == {"PASS": 0.6, "FAIL": 0.4}
    stated_no = units_unit.label_unit(1, [0, 1], kind="yesno", passed=False, p_pass=0.0)
    mixed = units_combining.combine([_label(0.9), stated_no], "mean", judged=True, pass_indexes=[0])
    assert mixed.p_pass == pytest.approx(0.45) and (mixed.passed, mixed.point) == (False, 1)
    assert units_judging.label_confidence(mixed) == 55
    with pytest.raises(ValueError):
        units_combining.combine([_label(0.6), _label(0.6)], "mean", judged=True)


def test_unjudged_labels():
    levels = [
        units_unit.label_unit(i, [1 if j == i else 0 for j in range(3)], kind="levels")
        for i in (1, 2, 0)]
    assert units_combining.combine(levels, "any", judged=False).point == 2
    assert units_combining.combine(levels, "worst", judged=False).point == 0
    yesno = [
        units_unit.label_unit(1, [0.2, 0.8], kind="yesno"),
        units_unit.label_unit(0, [0.7, 0.3], kind="yesno")]
    assert units_combining.combine(yesno, "any", judged=False).point == 0       # yes
    assert units_combining.combine(yesno, "worst", judged=False).point == 1     # no
    choice = [
        units_unit.label_unit(0, [0.6, 0.3, 0.1], kind="choice"),
        units_unit.label_unit(1, [0.1, 0.8, 0.1], kind="choice")]
    mean = units_combining.combine(choice, "mean", judged=False)
    assert mean.point == 1 and {int(b.lo): round(b.p, 12) for b in mean.dist} == {0: 0.35, 1: 0.55, 2: 0.1}
    assert units_judging.label_confidence(mean) == 55
    with pytest.raises(ValueError):
        units_combining.combine(choice, "any", judged=False)


def test_a_mean_over_kept_members_mixes_their_own_distributions():
    """An unjudged documents mean over pages any mixes each document's KEPT page's own
    distribution (phase 3) — never a max / min distribution, so the label cannot move."""
    pages0 = [
        units_unit.label_unit(1, [0.1, 0.6, 0.3], kind="levels"),
        units_unit.label_unit(2, [0.0, 0.2, 0.8], kind="levels")]
    pages1 = [
        units_unit.label_unit(0, [0.7, 0.2, 0.1], kind="levels"),
        units_unit.label_unit(1, [0.2, 0.5, 0.3], kind="levels")]
    doc0, doc1 = (
        units_combining.combine(pages0, "any", judged=False),
        units_combining.combine(pages1, "any", judged=False))
    assert (doc0.dist, doc1.dist) == (pages0[1].dist, pages1[1].dist)
    mean = units_combining.combine([doc0, doc1], "mean", judged=False)
    assert {int(b.lo): round(b.p, 12) for b in mean.dist} == {0: 0.1, 1: 0.35, 2: 0.55} and mean.point == 2


def test_combine_refuses_a_rule_the_type_does_not_take():
    with pytest.raises(ValueError):
        units_combining.combine(
            [units_unit.rating_unit(5), units_unit.rating_unit(6)], "sum", judged=True)
    with pytest.raises(ValueError):
        units_combining.combine([], "any", judged=True)
    with pytest.raises(ValueError):
        units_combining.combine(
            [units_unit.rating_unit(5), units_unit.hits_unit(1)], "any", judged=True)
    # One member left (the others errored) is still a level: the rule's result, tagged.
    one = units_unit.rating_unit(5)
    assert units_combining.combine([one], "mean", judged=True) == units_unit.Unit(
        type="rating", point=5, rule="mean")
    assert units_combining.combine([one], "any", judged=True) == replace(one, rule="any")


def test_a_units_distribution():
    """A unit's own buckets: sorted by lo (a point before an interval at the same lo, an open
    bucket last), merged, renormalised; likeliest the most mass, the lowest on a tie."""
    dist = units_distribution.from_buckets(
        [(9, None, 0.1), (3, 3, 0.4), (1, 10, 0.1), (3, 3, 0.2), (2, 2, 0.2), (0, 0, 0.0)])
    assert [(b.lo, b.hi, round(b.p, 12)) for b in dist] == [
        (1, 10, 0.1), (2, 2, 0.2), (3, 3, 0.6), (9, None, 0.1)]
    assert units_distribution.likeliest(dist).lo == 3
    assert units_distribution.likeliest(dist, among=lambda b: b.hi is None).lo == 9
    assert units_distribution.likeliest(dist, among=lambda b: False) is None
    assert units_distribution.point_dist(F(13, 2)) == (
        units_distribution.Bucket(F(13, 2), F(13, 2), 1.0),)
    for bad in ([(3, 2, 1.0)], [(1, 1, -0.1)], [(1, 1, 0.0)]):
        with pytest.raises(ValueError):
            units_distribution.from_buckets(bad)


# ---------------------------------------------------------------------------------------------
# Reporting and numbers
# ---------------------------------------------------------------------------------------------


def test_rating_bands_and_report():
    unit = units_unit.rating_unit(8, units_distribution.from_probs({8: 0.5, 6: 0.3, 2: 0.2}))
    assert units_judging.bands(unit, DEFAULT_RATING_PASS) == {
        "PASS": 0.5, "MARGINAL": 0.3, "FAIL": 0.2, "unsettled": 0.0}
    assert units_judging.bands(unit, {"min": 6, "marginal_min": 6}) == {
        "PASS": 0.8, "FAIL": 0.2, "unsettled": 0.0}
    rep = units_detail.report(unit, DEFAULT_RATING_PASS)
    assert rep == {"type": "rating", "point": 8,
                   "distribution": [{"lo": 2, "hi": 2, "p": 0.2}, {"lo": 6, "hi": 6, "p": 0.3}, {"lo": 8, "hi": 8, "p": 0.5}],
                   "bands": {"PASS": 0.5, "MARGINAL": 0.3, "FAIL": 0.2, "unsettled": 0.0}}
    assert units_judging.bands(unit, None) is None
    _check_declared(rep)
    # An interval that straddles a line is unsettled; its ends are stored outward.
    wide = units_unit.rating_unit(
        7, units_distribution.from_buckets([(7, 7, 0.6), (F(13, 3), F(22, 3), 0.4)]))
    assert units_judging.bands(wide, DEFAULT_RATING_PASS) == {
        "PASS": 0.6, "MARGINAL": 0.0, "FAIL": 0.0, "unsettled": 0.4}
    assert units_detail.report(wide, DEFAULT_RATING_PASS)["distribution"] == [
        {"lo": 4.3333, "hi": 7.3334, "p": 0.4}, {"lo": 7, "hi": 7, "p": 0.6}]


def test_a_rating_or_hits_level_reports_its_rule_and_point_only():
    """A level reports its rule's result — a mean's or a sum's point, the kept member's under
    any / worst — never a combined distribution or bands; the members' own are handed up."""
    members = [
        units_unit.rating_unit(s, units_distribution.from_probs({s: 0.6, max(1, s - 3): 0.4}))
        for s in (8, 7, 9, 5)]
    mean = units_combining.combine(members, "mean", judged=True)
    assert units_detail.report(mean, DEFAULT_RATING_PASS) == {
        "type": "rating", "point": 7.25, "rule": "mean"}
    assert units_judging.bands(mean, DEFAULT_RATING_PASS) is None
    worst = units_combining.combine(members, "all", judged=True)
    assert units_detail.report(worst, DEFAULT_RATING_PASS) == {
        "type": "rating", "point": 5, "rule": "worst"}
    counts = [
        units_unit.hits_unit(2, units_distribution.from_buckets([(2, 2, 0.9), (9, None, 0.1)])),
        units_unit.hits_unit(9, units_distribution.from_buckets([(9, None, 1.0)]), censored=True)]
    assert units_detail.report(units_combining.combine(counts, "sum", judged=True), {"min": 3}) == {
        "type": "hits", "point": 11, "censored": True, "rule": "sum"}
    assert units_detail.report(units_combining.combine(counts, "any", judged=True), {"min": 3}) == {
        "type": "hits", "point": 9, "censored": True, "rule": "any"}
    for rep in (units_detail.report(mean, DEFAULT_RATING_PASS),
                units_detail.report(
                    units_combining.combine(counts, "mean", judged=True), {"min": 3})):
        _check_declared(rep)


def test_hits_bands_and_report():
    unit = units_unit.hits_unit(
        3, units_distribution.from_buckets([(2, 2, 0.1), (3, 3, 0.82), (9, None, 0.08)]))
    assert units_judging.bands(unit, {"min": 3}) == {
        "PASS": pytest.approx(0.9), "FAIL": pytest.approx(0.1), "unsettled": 0.0}
    assert units_judging.bands(
        units_unit.hits_unit(4, units_distribution.from_buckets([(4, 4, 0.7), (2, None, 0.3)])),
        {"min": 3}) == {
        "PASS": pytest.approx(0.7), "FAIL": 0.0, "unsettled": pytest.approx(0.3)}
    rep = units_detail.report(unit, {"min": 3})
    assert rep["type"] == "hits" and rep["point"] == 3 and rep["censored"] is False
    assert rep["distribution"][-1] == {"lo": 9, "hi": None, "p": 0.08}
    text = units_unit.hits_unit(0, best_ratio=0.8)
    opts = _text_opts("fuzzy", 1)
    assert units_judging.bands(text, {"min": 1}, options=opts) == {
        "PASS": 0.0, "MARGINAL": 1.0, "FAIL": 0.0}
    with pytest.raises(ValueError):
        units_judging.bands(text, {"min": 1})


def test_label_report():
    yes = {"labels": ["yes"]}
    rep = units_detail.report(_label(0.6), yes, labels=["yes", "no"])
    assert rep == {"type": "label", "kind": "yesno", "point": "yes", "distribution": {"yes": 0.6, "no": 0.4},
                   "bands": {"PASS": 0.6, "FAIL": 0.4}}
    # A level: the kept member's own distribution and P(pass) (any / worst), tagged with the rule.
    worst = units_combining.combine([_label(0.6), _label(0.3)], "worst", judged=True)
    assert units_detail.report(worst, yes, labels=["yes", "no"]) == {
        "type": "label", "kind": "yesno", "point": "no", "distribution": {"yes": 0.3, "no": 0.7},
        "bands": {"PASS": 0.3, "FAIL": 0.7}, "rule": "worst"}
    unjudged = units_combining.combine(
        [
            units_unit.label_unit(0, [0.6, 0.4], kind="yesno"),
            units_unit.label_unit(1, [0.2, 0.8], kind="yesno")],
        "mean", judged=False)
    assert units_detail.report(unjudged, None, labels=["yes", "no"]) == {
        "type": "label", "kind": "yesno", "point": "no", "distribution": {"yes": 0.4, "no": 0.6},
        "bands": None, "rule": "mean"}


_JSON_KINDS = {"string": str, "number": (int, float), "boolean": bool, "array": list, "object": dict,
               "string_or_number": (str, int, float)}


def _check_declared(rep: dict) -> None:
    """A reported detail.unit against UNIT_DETAIL[its type]: the declared keys in order (a
    ``when`` key only where present), each value of its declared kind or a declared null."""
    declared = units_detail.UNIT_DETAIL[rep["type"]]
    assert list(rep) == [k for k in declared if declared[k].when is None or k in rep], rep
    for key, value in rep.items():
        field = declared[key]
        if value is None:
            assert field.nullable, key
        else:
            assert isinstance(value, _JSON_KINDS[field.kind]) and not (
                field.kind in ("number", "string_or_number") and isinstance(value, bool)), (key, value)


def test_every_report_matches_its_declaration():
    yes = {"labels": ["yes"]}
    two = [_label(0.6), _label(0.3)]
    level = units_detail.report(
        units_combining.combine(
            [units_unit.rating_unit(8), units_unit.rating_unit(5)], "mean", judged=True),
        DEFAULT_RATING_PASS)
    reps = [
        units_detail.report(units_unit.rating_unit(F(27, 4)), DEFAULT_RATING_PASS),
        # A rating / hits unit always has its block (score: false withholds none, ZT-603).
        units_detail.report(units_unit.rating_unit(8), {"min": 9, "marginal_min": 5}),
        level,
        units_detail.handed_up(
            {"unit": level, "aggregate": {"units": {"item 0": None, "item 1": None}}}),
        units_detail.report(
            units_unit.hits_unit(3, units_distribution.from_buckets([(3, 3, 0.9), (9, None, 0.1)])),
            {"min": 3}),
        units_detail.report(
            units_unit.hits_unit(F(1, 2), best_ratio=0.9), {"min": 1},
            options=_text_opts("fuzzy", 1)),
        units_detail.report(units_unit.hits_unit(4), {"min": 5}),
        units_detail.report(
            units_combining.combine(
                [units_unit.hits_unit(4), units_unit.hits_unit(2)], "sum", judged=True),
            {"min": 3}),
        units_detail.report(_label(0.6), yes, labels=["yes", "no"]),
        units_detail.report(
            units_combining.combine(two, "any", judged=True), yes, labels=["yes", "no"]),
        units_detail.report(
            units_combining.combine(two, "mean", judged=True, pass_indexes=[0]), yes,
            labels=["yes", "no"]),
        units_detail.report(
            units_unit.label_unit(1, [0.2, 0.5, 0.3], kind="levels"), None, labels=["a", "b", "c"]),
        # A value: its format, the value (a string, a JSON number, a date; null when not found).
        units_detail.report(units_unit.value_unit("12345678", found=True, format="text"), {}),
        units_detail.report(units_unit.value_unit(7.6, found=True, format="number"), {}),
        units_detail.report(units_unit.value_unit(None, found=False, format="date"), {}),
        units_detail.report(
            units_combining.combine(
                [
                    units_unit.value_unit(None, found=False, format="text"),
                    units_unit.value_unit("A", found=True, format="text")],
                "any", judged=True),
            {}),
    ]
    for rep in reps:
        _check_declared(rep)
    assert (
        {rep["type"] for rep in reps} == set(units_detail.UNIT_DETAIL) == set(ruleset.ANSWER_RULES))
    assert "rule" not in reps[0] and reps[2]["rule"] == "mean" and "units" in reps[3]
    assert not any("passing" in rep for rep in reps)


def test_handed_up_nests_a_levels_members():
    """A member's unit as its level hands it up: its detail.unit unchanged, and a member that is
    itself a level its own members' units under ``units`` — so every unit of every level reaches
    the result; a member with no unit hands up null."""
    page = units_detail.report(units_unit.rating_unit(8), DEFAULT_RATING_PASS)
    assert units_detail.handed_up({"unit": page, "metric": "score"}) == page
    level = {"unit": {"type": "rating", "point": 7.5, "rule": "mean"},
             "aggregate": {"rule": "mean", "units": {"item 0": page, "item 1": page}}}
    assert units_detail.handed_up(level) == {"type": "rating", "point": 7.5, "rule": "mean",
                                             "units": {"item 0": page, "item 1": page}}
    assert units_detail.handed_up({"unit": None, "aggregate": {"units": {"item 0": None}}}) is None
    assert units_detail.handed_up(None) is None


@pytest.mark.parametrize("block", [DEFAULT_RATING_PASS, {"min": 9, "marginal_min": 5},
                                   {"min": 7.5, "marginal_min": 7.5}])
def test_a_fast_ratings_confidence_is_its_verdicts_band(block):
    """A fast rating reads its bands under the criterion's pass block — the verdict
    the band with the most mass (a tie to the lower band), the score the likeliest inside it,
    the confidence round(100 × that band's mass) — the bands units.judging.bands reports."""
    from common.logprobs import OptionReadout
    from llm import confidence as llm_confidence

    rng = random.Random(23)
    for _ in range(200):
        raw = {str(d): rng.random() ** 3 for d in rng.sample(range(10), rng.randint(1, 10))}
        total = sum(raw.values())
        probs = {d: p / total for d, p in raw.items()}
        readout = OptionReadout(labels=tuple(FAST_DIGITS), probs=probs,
                                logprobs={d: math.log(p) for d, p in probs.items()},
                                coverage=1.0, first_token=max(probs, key=probs.get), n_unseen=0,
                                p_min_listed=min(probs.values()), unseen_bound=0.0, listed=len(probs))
        rated = llm_confidence.rate_readout(readout, block)
        by_score = {int(d) + FAST_SCORE_OFFSET: p for d, p in probs.items()}
        unit = units_unit.rating_unit(rated["score"], units_distribution.from_probs(by_score))
        bands = units_judging.bands(unit, block)
        assert rated["confidence"] == round(100 * bands[rated["verdict"]])
        assert units_judging.judge_rating(rated["score"], block) == rated["verdict"]
        order = [b for b in ("FAIL", "MARGINAL", "PASS") if b in bands]
        assert rated["verdict"] == max(order, key=lambda b: bands[b])
        assert ("MARGINAL" in rated["reason"]) == ("MARGINAL" in bands)


def test_attach_writes_the_unit_or_null():
    from results.evaluation import Outcome

    out = Outcome(status="ok", score=8, verdict="PASS", detail={"metric": "score"})
    out.unit = units_unit.rating_unit(8)
    got = units_detail.attach(out, DEFAULT_RATING_PASS)
    assert got.detail["unit"]["point"] == 8 and out.detail == {"metric": "score"}
    bare = Outcome(status="ok", detail={"metric": "score"})
    assert units_detail.attach(bare, None).detail["unit"] is None


@pytest.mark.parametrize("x, lines, want", [
    (7, (), 7), (F(13, 2), (), 6.5), (F(699996, 100000), (7,), 6.9999), (F(700004, 100000), (7,), 7.0),
    (F(99996, 100000), (1,), 0.9999), (F(1, 3), (), 0.3333), (F(2, 3), (), 0.6667), (None, (), None),
])
def test_as_number_keeps_every_lines_side(x, lines, want):
    got = rounding.as_number(x, lines)
    assert got == want and (isinstance(got, int) or got is None or isinstance(got, float))
    if x is not None:
        for line in lines:
            assert (F(str(got)) < line) == (F(x) < line)


@pytest.mark.parametrize("x, want", [(7, "7"), (F(27, 4), "6.75"), (F(1, 3), "0.3333"), (F(13, 2), "6.5")])
def test_score_text(x, want):
    assert rounding.score_text(x) == want and rounding.count_text(x) == want


def test_the_text_snippet_cap_is_the_matchers():
    from common.documents import textmatch

    assert config.TEXT_AGGREGATE_MAX_SNIPPETS == textmatch.MAX_SNIPPETS


def test_the_accepted_schema_sentences():
    """Composed once from the constants (each refusal will carry its type's)."""
    acc = config.ANSWER_ACCEPTS
    assert acc["rating"].startswith('a rating answer is {"type": "rating", "pass": {"min": 1-10, "marginal_min": 1-10}}')
    assert "it aggregates by any, worst / all or mean" in acc["rating"]
    assert f'"pass": {{"min": 1-{config.HITS_CAP}}}' in acc["hits"] and "mean or sum" in acc["hits"]
    assert acc["label"].startswith('a label answer is {"type": "label", "kind": "yesno" | "choice" | "levels"')
    for kind in taxonomy.LABEL_KINDS:
        assert acc[f"label.{kind}"] in acc["label"]
    for t in ("cv", "detector"):
        assert config.ANSWER_FIXED_RATING[t].startswith(f"a {t} criterion is judged in a fixed rating")
        assert config.CRITERION_ACCEPTS[t] == config.ANSWER_FIXED_RATING[t]
    for name in ("TEXT_ANSWER_TYPE_REFUSED", "ANSWER_KIND_UNKNOWN", "ANSWER_PASS_SHAPE", "ANSWER_PASS_KEY",
                 "RATING_PASS_OUT_OF_RANGE", "RATING_PASS_ORDER", "HITS_OUT_OF_RANGE", "HITS_UP_TO_TEXT",
                 "HITS_UP_TO_BELOW_PASS", "HITS_UP_TO_MEAN", "HITS_NEEDS_PREFILL",
                 "ADAPTIVE_RATING_PASS_THRESHOLD", "AGGREGATE_RULE_REFUSED"):
        assert "{accepts" in getattr(config, name), name


# ---------------------------------------------------------------------------------------------
# Every evaluator's unit, the scheduler's guard and the text evaluator
# ---------------------------------------------------------------------------------------------
# The real pipeline on generated PDFs with the goldens' scripted model (page markers MARK-n /
# LBL-i / TOP-k drive the answers); each criterion's unit outcomes are captured from the
# scheduler (``analysis.pipeline.run_units``) — the units are in memory only.

from test_units_goldens import DOC_A, DOC_B, DOC_ONE, _docs, scripted  # noqa: E402,F401


def _run_units(monkeypatch, docs, raw_criteria):
    import asyncio

    import analysis
    from analysis import pipeline
    from api.schemas import CriterionInput

    captured = {}
    real = pipeline.run_units

    async def capture(criteria, items, groups, **kw):
        runs = await real(criteria, items, groups, **kw)
        captured.update(runs)
        return runs

    monkeypatch.setattr(pipeline, "run_units", capture)
    criteria = [CriterionInput.model_validate(c) for c in raw_criteria]
    result = asyncio.run(analysis.analyze_document(_docs(*docs), criteria))
    return result, captured


_LABEL_CHOICE = {"type": "label", "kind": "choice", "labels": ["utility bill", "permit", "other"],
                 "pass": {"labels": ["utility bill"]}}


def test_every_evaluator_sets_the_unit_it_judged_from(scripted, monkeypatch):
    from analysis import text_eval

    raw = [
        {"name": "has a meter", "type": "llm", "options": {"hint": "presence"}},
        {"name": "is legible fast", "type": "llm", "options": {"hint": "quality", "mode": "fast"}},
        {"name": "has a meter yesno", "type": "llm", "options": {"answer": {"type": "label", "kind": "yesno"}}},
        {"name": "which document", "type": "llm", "options": {"answer": _LABEL_CHOICE, "mode": "fast"}},
        {"name": "Net 30", "type": "text"},
        {"name": "Net 30 twice", "type": "text",
         "options": {"pattern": "Net 30", "answer": {"type": "hits", "pass": {"min": 2}}}},
        {"name": "Net 30 joined", "type": "text", "options": {"pattern": "Net 30", "scope": "document"}},
        {"name": "exposure", "type": "cv"},
        {"name": "has bicycle", "type": "detector"},
    ]
    result, runs = _run_units(monkeypatch, (DOC_A, DOC_B), raw)
    seen = set()
    for name, run in runs.items():
        c = run.criterion
        for outcome in run.outcomes.values():
            assert outcome.status == "ok", (name, outcome.error)
            unit = outcome.unit
            assert unit is not None, name
            if c.type == "text":
                opts = text_eval.text_options(c)
                assert unit.type == "hits" and unit.point == outcome.detail["count"]
                assert unit.best_ratio == F(str(outcome.detail["best_ratio"])) or outcome.detail["count"] == 0
                assert (outcome.score, outcome.verdict) == units_judging.judge_hits_text(
                    unit.point, unit.best_ratio, opts)
                assert unit.dist == units_distribution.point_dist(unit.point)
            elif c.reports_answer():
                from llm import answers as llm_answers

                answer = c.resolved_options()["answer"]
                labels = [x["label"] for x in llm_answers.labels_of(answer)]
                passes = llm_answers.pass_of(answer)
                assert unit.type == "label" and unit.kind == answer["kind"]
                assert labels[unit.point] == outcome.detail["answer"]["label"]
                assert unit.passed == (outcome.verdict == "PASS")
                assert (labels[unit.point] in passes) == (outcome.verdict == "PASS")
                # Its P(pass) is detail.unit's (bands.PASS), the number the verdict reads.
                assert round(units_judging.bands(unit, {"labels": passes})["PASS"], 4) == \
                    outcome.detail["unit"]["bands"]["PASS"]
                assert "pass_probability" not in outcome.detail["answer"]
            else:
                assert unit.type == "rating" and unit.point == outcome.score
                assert outcome.verdict == units_judging.judge_rating(
                    unit.point, DEFAULT_RATING_PASS)
                if c.resolved_options().get("mode") == "fast":
                    # The readout's own distribution, its bands those detail.confidence reports.
                    assert len(unit.dist) > 1
                    band = outcome.detail["confidence"]["band"]
                    got = units_judging.bands(unit, DEFAULT_RATING_PASS)
                    assert {k: round(got[k], 4) for k in band} == band
                else:
                    assert unit.dist == units_distribution.point_dist(unit.point)
            seen.add(name)
    assert seen == {c["name"] for c in raw}


def test_a_measured_reasoned_rating_carries_its_distribution():
    from llm import confidence as llm_confidence
    from llm.models import ConfidenceConfig
    from common.logprobs import Distribution, Unresolved

    dist = Distribution(probs={7: 0.6, 8: 0.3}, unresolved=(Unresolved((1, 10), 0.1),), coverage=0.97,
                        sampled=7, lo=1, hi=10)
    answer = {"score": 7, "verdict": "PASS", "confidence": 80, llm_confidence.DIST_KEY: dist}
    measured = llm_confidence.rating_unit(answer, ConfidenceConfig(method="logprobs"))
    assert measured.point == 7
    assert {(b.lo, b.hi): round(b.p, 6) for b in measured.dist} == {(7, 7): 0.6, (8, 8): 0.3, (1, 10): 0.1}
    assert units_judging.bands(measured, DEFAULT_RATING_PASS)["unsettled"] == pytest.approx(0.1)
    # The entry measures nothing (stated): a point, as detail.confidence reports none.
    assert llm_confidence.rating_unit(
        answer, ConfidenceConfig()).dist == units_distribution.point_dist(7)


@pytest.mark.parametrize("ctype, scope", [("llm", "page"), ("text", "page"), ("text", "document"),
                                           ("cv", "page"), ("detector", "page")])
def test_the_unit_guard_fails_an_ok_outcome_without_a_unit_alone(scripted, monkeypatch, ctype, scope):
    """Checked on the evaluator's OWN return — the unit errors, every other criterion runs."""
    from dataclasses import replace

    from analysis import scheduler

    table = scheduler.DOCUMENT_EVALUATORS if scope == "document" else scheduler.EVALUATORS
    real = table[ctype]

    async def forgets(*args):
        return replace(await real(*args), unit=None)

    monkeypatch.setitem(table, ctype, forgets)
    names = {"llm": "has a meter", "text": "Net 30", "cv": "exposure", "detector": "has bicycle"}
    broken = {"name": names[ctype], "type": ctype,
              **({"options": {"scope": "document"}} if scope == "document" else {})}
    other = {"name": "other", "type": "llm" if ctype != "llm" else "text",
             **({"options": {"pattern": "Net 30"}} if ctype == "llm" else {})}
    result, runs = _run_units(monkeypatch, (DOC_ONE,), [broken, other])
    entries = result["assessment"]["per_criterion_scores"]
    assert entries[names[ctype]]["status"] == "error"
    assert config.UNIT_MISSING.format(evaluator=ctype, name=names[ctype]) in entries[names[ctype]]["error"]
    assert entries["other"]["status"] == "ok"
    assert all(o.unit is not None for o in runs["other"].outcomes.values())


def test_score_false_withholds_nothing(scripted, monkeypatch):
    """score: false only leaves the overall (ZT-603): a rating keeps its score, verdict,
    confidence, unit and detail.value; a text count its judgement; a label choice without
    pass.labels has no verdict of its own (score / verdict null) but keeps its unit and its
    confidence — its answer, not its score, decides that."""
    raw = [
        {"name": "has a meter", "type": "llm", "score": False, "options": {"hint": "presence", "boxes": True}},
        {"name": "Net 30", "type": "text", "score": False},
        {"name": "which document", "type": "llm", "score": False,
         "options": {"answer": {k: v for k, v in _LABEL_CHOICE.items() if k != "pass"}}},
    ]
    result, runs = _run_units(monkeypatch, (DOC_A,), raw)
    for outcome in runs["has a meter"].outcomes.values():
        assert outcome.status == "ok" and outcome.unit.type == "rating"
        assert None not in (outcome.score, outcome.verdict, outcome.confidence)
        assert outcome.detail["value"] == outcome.score and outcome.detail["confidence"] is not None
        assert outcome.detail["unit"]["type"] == "rating" and outcome.detail["unit"]["bands"] is not None
    for outcome in runs["Net 30"].outcomes.values():
        assert outcome.status == "ok" and outcome.unit.type == "hits" and outcome.unit.point == outcome.detail["count"]
        assert None not in (outcome.score, outcome.verdict) and outcome.detail["pass_min"] == 1
    for outcome in runs["which document"].outcomes.values():
        assert outcome.status == "ok" and outcome.unit.type == "label" and outcome.unit.passed is None
        assert (outcome.score, outcome.verdict) == (None, None) and outcome.confidence is not None
    # Left out of the overall, all three: nothing counted.
    assert result["assessment"]["weighted_score_breakdown"] is None
    # The Operations Assistant's contract: with every criterion score: false the overall score and
    # verdict stay null; `scored` stays the `score` flag (false — "counts toward the overall");
    # a verdict, where the answer has one, stays PASS / MARGINAL / FAIL.
    assessment = result["assessment"]
    assert (assessment["overall_score"], assessment["overall_verdict"]) == (None, None)
    entries = assessment["per_criterion_scores"]
    assert all(entries[c["name"]]["scored"] is False for c in raw)
    for name in ("has a meter", "Net 30"):
        for e in [entries[name], *(entries[name].get("items") or [])]:
            assert e["verdict"] in ("PASS", "MARGINAL", "FAIL"), (name, e["verdict"])
    assert entries["which document"]["verdict"] is None


# ── The text evaluator: hits against pass.min, the record, the reasons, the rating ──────────


def test_the_text_record_and_reasons(scripted, monkeypatch):
    """The record's pass_min and the absent tail "min N"; the shortfall sentence, the
    scores unchanged (contains 1 FAIL, fuzzy 6 MARGINAL); score: false changes none of it."""
    raw = [
        {"name": "Notice to Owner", "type": "text"},
        {"name": "absent", "type": "text", "options": {"pattern": "Lien Waiver"}},
        {"name": "short", "type": "text",
         "options": {"pattern": "Net 30", "answer": {"type": "hits", "pass": {"min": 2}}}},
        {"name": "short fuzzy", "type": "text",
         "options": {"pattern": "Notice to Owner", "match": "fuzzy",
                     "answer": {"type": "hits", "pass": {"min": 2}}}},
        {"name": "score false absent", "type": "text", "score": False, "options": {"pattern": "Lien Waiver"}},
    ]
    result, runs = _run_units(monkeypatch, (["Payment Terms: Net 30", "Notice to Owner"],), raw)

    def unit_on(name, item):
        return runs[name].outcomes[item]

    found = unit_on("Notice to Owner", 1)
    assert (found.score, found.verdict, found.reason) == (10, "PASS", "Found 1x via contains match.")
    assert found.detail["pass_min"] == 1 and "min_count" not in found.detail
    absent = unit_on("absent", 0)
    assert absent.reason.endswith("(contains match, min 1).") and (absent.score, absent.verdict) == (1, "FAIL")
    short = unit_on("short", 0)
    assert (short.score, short.verdict, short.reason) == (1, "FAIL", "Found 1x via contains match, under min 2.")
    assert short.detail["pass_min"] == 2 and short.detail["found"] is False
    fuzzy = unit_on("short fuzzy", 1)
    assert (fuzzy.score, fuzzy.verdict) == (6, "MARGINAL")
    assert fuzzy.reason == "Found 1x via fuzzy match (best ratio 1.00), under min 2."
    score_false = unit_on("score false absent", 0)
    assert score_false.detail["pass_min"] == 1 and score_false.reason.endswith("(contains match, min 1).")
    assert (score_false.score, score_false.verdict) == (1, "FAIL")
    assert score_false.unit.type == "hits" and score_false.unit.point == 0


@pytest.mark.parametrize("ratio, block, score, verdict", [
    (0.87, None, 7.4, "PASS"),
    (0.87, {"min": 7.4, "marginal_min": 4}, 7.4, "PASS"),       # the line as sent, the ratio as shown
    (0.87, {"min": 9, "marginal_min": 5}, 7.4, "MARGINAL"),
    (0.84, None, 6, "MARGINAL"),
    (0.84, {"min": 5, "marginal_min": 5}, 6, "PASS"),
    (0.3, {"min": 5, "marginal_min": 1}, 1, "MARGINAL"),         # no FAIL band
])
def test_a_text_rating_is_judged_by_its_pass_block(ratio, block, score, verdict):
    """Graded closeness, unrounded, judged by the criterion's rating pass block; a rating
    point; the reason names the closeness when the match reached the threshold."""
    from analysis import text_eval

    opts = {"match": "fuzzy", "fuzzy_threshold": 0.85, "pattern": "Notice to Owner",
            "answer": {"type": "rating", "pass": block}}
    got_score, got_verdict, reason, unit = text_eval.judge(1 if ratio >= 0.85 else 0, ratio, opts, 100)
    assert (got_score, got_verdict) == (score, verdict)
    assert unit.type == "rating" and unit.point == units_judging.rate_closeness(ratio, opts)
    if ratio >= 0.85:
        assert reason == f"Found 1x via fuzzy match (best ratio {ratio:.2f}, threshold 0.85): closeness {score}."
    elif ratio >= FUZZY_CREDIT_FLOOR:
        assert reason.startswith("Best fuzzy match scored")


def test_a_text_rating_of_an_exact_mode_is_ten_or_one():
    from analysis import text_eval

    opts = {"match": "contains", "fuzzy_threshold": 0.85, "pattern": "Net 30", "answer": {"type": "rating"}}
    assert text_eval.judge(2, 1.0, opts, 50)[:2] == (10, "PASS")
    score, verdict, reason, unit = text_eval.judge(0, 0.0, opts, 50)
    assert (score, verdict, unit.point) == (1, "FAIL", 1)
    assert reason == "'Net 30' not found in 50 characters of document text (contains match)."


# ---------------------------------------------------------------------------------------------
# The aggregate levels, the gate and the weighting
# ---------------------------------------------------------------------------------------------
# The real pipeline with the goldens' scripted model; an llm hits prompt (config.HITS_INSTRUCTION)
# is answered a count off its page's MARK-n (n mod 4). Every unit and every aggregate is
# captured in memory (``pipeline.run_units`` / ``pipeline.aggregate_criterion``).


async def _hits_or_golden(prompt: dict) -> dict:
    from test_units_goldens import _MARK, _reply, _send, _user_text

    user = _user_text(prompt)
    if config.HITS_INSTRUCTION in user:
        mark = int(_MARK.search(user).group(1)) if _MARK.search(user) else 0
        return _reply({"count": mark % 4, "confidence": 70, "reason": f"I count {mark % 4}."})
    return await _send(prompt)


@pytest.fixture
def counted(scripted, monkeypatch):
    """``scripted``, and an llm hits prompt answered a count."""
    from llm import client as llm_client

    monkeypatch.setattr(llm_client, "_send", _hits_or_golden)


def _run_all(monkeypatch, docs, raw_criteria):
    """``(result, runs, aggregated, groups)``: the result re-read from its JSON (the stored,
    rounded numbers), each criterion's units and both levels in memory."""
    import asyncio
    import json as _json

    import analysis
    from analysis import pipeline
    from api.schemas import CriterionInput

    runs, aggregated, seen_groups = {}, {}, []
    real_units, real_aggregate = pipeline.run_units, pipeline.aggregate_criterion

    async def capture_units(criteria, items, groups, **kw):
        out = await real_units(criteria, items, groups, **kw)
        runs.update(out)
        return out

    def capture_aggregate(c, run, groups):
        out = real_aggregate(c, run, groups)
        aggregated[c.name] = out
        seen_groups[:] = list(groups)
        return out

    monkeypatch.setattr(pipeline, "run_units", capture_units)
    monkeypatch.setattr(pipeline, "aggregate_criterion", capture_aggregate)
    criteria = [CriterionInput.model_validate(c) for c in raw_criteria]
    result = asyncio.run(analysis.analyze_document(_docs(*docs), criteria))
    return _json.loads(_json.dumps(result)), runs, aggregated, seen_groups


def _holds(c, verdict, score, point, *, best_ratio=None, stored=False) -> bool:
    """The invariant for one scored unit or aggregate: its verdict is its type's judgement
    of its point (in memory the exact point, a label's index; stored detail.unit.point, a
    label's text)."""
    from common import exactness

    how = units_detail.reporting(c.type, c.resolved_options())
    answer_type = c.answer_type()
    if answer_type == "rating":
        return verdict == units_judging.judge_rating(
            exactness.exact(point), answering.rating_pass(c.type, c.resolved_options()))
    if answer_type == "hits" and c.type == "llm":
        return verdict == ("PASS" if exactness.exact(point) >= exactness.exact(how["block"]["min"]) else "FAIL")
    if answer_type == "hits":
        return (score, verdict) == units_judging.judge_hits_text(
            exactness.exact(point), exactness.exact(best_ratio or 0), how["options"])
    passes = how["block"]["labels"] if stored else how["pass_indexes"]
    return (point in passes) == (verdict == "PASS")


_HITS_PAIRS = (("any", "any"), ("worst", "mean"), ("mean", "worst"), ("mean", "mean"), ("all", "any"),
               ("sum", "sum"), ("mean", "sum"))
_PAIRS = _HITS_PAIRS[:5]
_STEP8_BASES = [
    ("rating", {"type": "llm", "options": {"hint": "presence"}}, _PAIRS),
    ("rating block", {"type": "llm", "options": {"hint": "presence", "answer": {
        "type": "rating", "pass": {"min": 8, "marginal_min": 5}}}}, _PAIRS),
    ("rating fast", {"type": "llm", "options": {"hint": "quality", "mode": "fast", "answer": {
        "type": "rating", "pass": {"min": 6.5, "marginal_min": 3}}}}, _PAIRS),
    ("llm hits", {"type": "llm", "options": {"answer": {"type": "hits", "pass": {"min": 2}}}}, _HITS_PAIRS),
    ("text hits", {"type": "text", "options": {"pattern": "Net 30"}}, _HITS_PAIRS),
    ("text hits min 2", {"type": "text", "options": {"pattern": "Net 30", "answer": {
        "type": "hits", "pass": {"min": 2}}}}, _HITS_PAIRS),
    ("text rating", {"type": "text", "options": {"pattern": "Net 30", "answer": {"type": "rating"}}}, _PAIRS),
    ("yesno", {"type": "llm", "options": {"answer": {"type": "label", "kind": "yesno"}}}, _PAIRS),
    ("choice", {"type": "llm", "options": {"answer": _LABEL_CHOICE}}, _PAIRS),
    ("levels", {"type": "llm", "options": {"answer": {
        "type": "label", "kind": "levels", "levels": ["unreadable", "readable", "crisp"],
        "pass": {"labels": ["readable", "crisp"]}}}}, _PAIRS),
]


def _step8_criteria(bases=_STEP8_BASES) -> list:
    """Every base under each of its rule pairs (``<base> [<pages>/<documents>]``)."""
    out = []
    for base, raw, pairs in bases:
        for pages, documents in pairs:
            options = {**raw.get("options", {}), "aggregate": {"pages": pages, "documents": documents}}
            out.append({"name": f"{base} [{pages}/{documents}]", "type": raw["type"], "options": options})
    return out


def test_the_invariant_holds_on_every_unit_and_aggregate(counted, monkeypatch):
    """The invariant, strict: every judged unit and aggregate, in memory and re-read from the stored
    result (the side-preserving storage keeps it true at the stored precision). cv and
    detector find their detector by the criterion's name, so each runs once. A score: false copy
    of a rating, an llm hits count and a yesno holds it too (score only leaves the overall)."""
    score_false = [{**c, "name": f"{c['name']} (score false)", "score": False}
                   for c in _step8_criteria([_STEP8_BASES[0], _STEP8_BASES[3], _STEP8_BASES[7]])]
    raw = _step8_criteria() + score_false + [
        {"name": "exposure", "type": "cv", "options": {"aggregate": {"pages": "mean", "documents": "mean"}}},
        {"name": "has bicycle", "type": "detector", "options": {"aggregate": {"pages": "worst", "documents": "mean"}}},
    ]
    result, runs, aggregated, _ = _run_all(monkeypatch, (DOC_A, DOC_B), raw)
    entries = result["assessment"]["per_criterion_scores"]
    checked = {"memory": 0, "stored": 0}
    for name, run in runs.items():
        c = run.criterion
        if not c.has_verdict():
            continue
        agg = aggregated[name]
        for o in [*run.outcomes.values(), *agg.per_document, agg.final]:
            if o.status != "ok" or o.verdict is None:
                continue
            assert o.unit is not None, name
            assert _holds(c, o.verdict, o.score, o.unit.point, best_ratio=o.unit.best_ratio), (name, o.verdict, o.unit)
            checked["memory"] += 1
        entry = entries[name]
        assert entry["status"] == "ok", (name, entry["error"])
        for e in [entry, *entry["items"]]:
            if e["status"] != "ok" or e["verdict"] is None:
                continue
            d = e["detail"]
            assert _holds(c, e["verdict"], e["score"], d["unit"]["point"], best_ratio=d.get("best_ratio"),
                          stored=True), (name, e["verdict"], e["score"], d["unit"])
            checked["stored"] += 1
    assert checked["memory"] > 300 and checked["stored"] > 200, checked
    assert {c.answer_type() for run in runs.values() for c in [run.criterion]} == {"rating", "hits", "label"}


def test_an_aggregate_of_score_false_ratings_is_judged_and_keeps_every_unit(counted, monkeypatch):
    """score: false only leaves the overall: a rating's units are kept and judged at every level
    (its mean judged once from the exact mean), exactly as under score: true."""
    raw = [{"name": "has a meter", "type": "llm", "score": False,
            "options": {"hint": "presence", "boxes": True, "aggregate": {"pages": "mean", "documents": "mean"}}},
           {"name": "Net 30 rated", "type": "text", "score": False,
            "options": {"pattern": "Net 30", "answer": {"type": "rating"}}},
           {"name": "exposure", "type": "cv", "score": False}]
    result, runs, aggregated, _ = _run_all(monkeypatch, (DOC_A, DOC_B), raw)
    criteria = {name: run.criterion for name, run in runs.items()}
    for name, entry in result["assessment"]["per_criterion_scores"].items():
        assert entry["status"] == "ok", (name, entry["error"])
        assert entry["scored"] is False and entry["verdict"] is not None and entry["score"] is not None
        assert entry["detail"]["unit"] is not None and all(u["detail"]["unit"] is not None for u in entry["items"]), name
        assert all(u is not None for u in entry["detail"]["aggregate"]["units"].values()), name
        final = aggregated[name].final
        assert final.unit is not None and _holds(criteria[name], final.verdict, final.score, final.unit.point), name
    # Every one left out of the overall.
    assert result["assessment"]["weighted_score_breakdown"] is None


def test_pages_outcome_and_per_document_agree_for_every_rule(counted, monkeypatch):
    """The gate's pages aggregate (``aggregate.pages_outcome``, what a document-scope dependant
    reads) is the documents level's member (``Aggregated.per_document``), for every rule."""
    from analysis import aggregate

    _, runs, aggregated, groups = _run_all(monkeypatch, (DOC_A, DOC_B), _step8_criteria())
    assert len(groups) == 2
    for name, run in runs.items():
        for g in groups:
            items = [ctx.item for ctx in g.items]
            again = aggregate.pages_outcome(run.criterion, items, [run.outcomes[n] for n in items])
            assert again == aggregated[name].per_document[g.index], (name, g.index)


def test_the_gate_reads_each_criterions_own_judgement(counted, monkeypatch):
    """A text pages mean of counts [2, 0] is 1.0 — PASS at pass.min 1 (HEAD averaged the 10 and
    the 1: 5.5, MARGINAL) — so its document-scope dependant runs; under pass.min 2 it does not.
    A rating of 8 is PASS at the default block and MARGINAL at pass.min 9: its dependant is
    skipped (each criterion is judged under its own block)."""
    doc = ["Net 30 and Net 30 again MARK-8", "Notice to Owner MARK-3"]
    mean_pages = {"aggregate": {"pages": "mean", "documents": "any"}}
    raw = [
        {"name": "Net 30", "type": "text", "options": mean_pages},
        {"name": "Net 30 twice", "type": "text",
         "options": {**mean_pages, "pattern": "Net 30", "answer": {"type": "hits", "pass": {"min": 2}}}},
        {"name": "Notice joined", "type": "text", "depends_on": "Net 30",
         "options": {"pattern": "Notice", "scope": "document"}},
        {"name": "Notice joined twice", "type": "text", "depends_on": "Net 30 twice",
         "options": {"pattern": "Notice", "scope": "document"}},
        {"name": "meter", "type": "llm", "options": {"hint": "presence"}},
        {"name": "strict meter", "type": "llm", "options": {"hint": "presence", "answer": {
            "type": "rating", "pass": {"min": 9, "marginal_min": 5}}}},
        {"name": "has a roof", "type": "llm", "depends_on": "meter"},
        {"name": "has a door", "type": "llm", "depends_on": "strict meter"},
    ]
    result, runs, aggregated, _ = _run_all(monkeypatch, ([doc[0]], doc), raw)
    entries = result["assessment"]["per_criterion_scores"]
    # The text gate, on the two-page document (document 1).
    pages = aggregated["Net 30"].per_document[1]
    assert (pages.unit.point, pages.verdict) == (1, "PASS")
    assert entries["Notice joined"]["items"][1]["status"] == "ok"
    twice = aggregated["Net 30 twice"].per_document[1]
    assert twice.verdict != "PASS"
    skipped = entries["Notice joined twice"]["items"][1]
    assert skipped["status"] == "skipped" and skipped["reason"].startswith(
        "Skipped - dependency 'Net 30 twice' did not pass")
    # The rating gate, on the MARK-8 page (item 0).
    assert [u["score"] for u in entries["meter"]["items"]][0] == 8
    assert entries["has a roof"]["items"][0]["status"] == "ok"
    door = entries["has a door"]["items"][0]
    assert (entries["strict meter"]["items"][0]["verdict"], door["status"]) == ("MARGINAL", "skipped")
    assert door["reason"] == "Skipped - dependency 'strict meter' did not pass (verdict: MARGINAL)."


# ── The weighting ───────────────────────────────────────────────────────────────


def _weighted(rows, **criterion):
    """compute_weighted_score over ``rows`` [(name, score, unit point, answer)]."""
    from analysis.weighting import compute_weighted_score
    from api.schemas import CriterionInput
    from results.evaluation import Outcome

    criteria, outcomes = [], {}
    for name, score, point, answer in rows:
        options = {"answer": answer} if answer else {}
        c = CriterionInput.model_validate({"name": name, "type": "llm", "options": options, **criterion})
        block = answering.rating_pass("llm", c.resolved_options())
        verdict = units_judging.judge_rating(point, block)
        criteria.append(c)
        outcomes[name] = Outcome(status="ok", method="llm", score=score, verdict=verdict, confidence=80,
                                 reason="r", detail={}, unit=units_unit.rating_unit(point))
    return compute_weighted_score(criteria, outcomes)


def test_the_weighting_is_the_unrounded_weighted_mean():
    out = _weighted([("a", 7, 7, None), ("b", 7, 7, None), ("c", 6, 6, None)])
    assert (out["overall_score"], out["overall_verdict"], out["complete"]) == (6.6667, "MARGINAL", True)
    breakdown = out["weighted_score_breakdown"]
    assert set(breakdown) == {"formula", "total_weight", "weighted_sum", "final_score", "partial", "excluded",
                              "per_criterion"}
    assert breakdown["formula"] == "sum(normalised * weight) / total_weight"
    assert (breakdown["total_weight"], breakdown["weighted_sum"], breakdown["final_score"]) == (3, 20, 6.6667)
    assert breakdown["per_criterion"]["c"] == {"score": 6, "normalised": 6, "weight": 1.0, "contribution": 6}
    # A mean's unrounded point counts, not its stored score: 6.75 and 7 average under the line.
    out = _weighted([("a", 6.75, F(27, 4), None), ("b", 7, 7, None)])
    assert (out["overall_score"], out["overall_verdict"]) == (6.875, "MARGINAL")


def test_the_weighting_normalises_each_criterions_own_bands():
    strict = {"type": "rating", "pass": {"min": 9, "marginal_min": 5}}
    # 9 is its PASS line: normalised onto the default PASS line, 7; 5 (its MARGINAL line) onto 4.
    out = _weighted([("a", 9, 9, strict), ("b", 5, 5, strict)])
    per = out["weighted_score_breakdown"]["per_criterion"]
    assert (per["a"]["normalised"], per["b"]["normalised"]) == (7, 4)
    assert (out["overall_score"], out["overall_verdict"]) == (5.5, "MARGINAL")
    # The identity at the default block.
    out = _weighted([("a", 9, 9, {"type": "rating"}), ("b", 5, 5, None)])
    assert out["weighted_score_breakdown"]["per_criterion"]["a"]["normalised"] == 9
    assert out["overall_score"] == 7 and out["overall_verdict"] == "PASS"


def test_score_false_leaves_the_overall_and_only_the_overall():
    """The Operations Assistant's contract (ZT-603): a score: false criterion now carries its
    judgement, and the weighting still ignores it — every criterion score: false leaves the
    overall score, verdict and breakdown null (nothing counted) and the request complete; an
    error or an incomplete outcome on a score: false criterion never makes the request
    incomplete (one on a scored criterion does)."""
    from analysis.weighting import compute_weighted_score
    from api.schemas import CriterionInput
    from results.evaluation import Outcome

    def crit(name: str, score: bool = True) -> CriterionInput:
        return CriterionInput.model_validate({"name": name, "type": "llm", "score": score})

    def ok(point: int) -> Outcome:
        return Outcome(status="ok", method="llm", score=point,
                       verdict=units_judging.judge_rating(point, DEFAULT_RATING_PASS),
                       confidence=80, reason="r", detail={}, unit=units_unit.rating_unit(point))

    error = Outcome(status="error", method="llm", reason="r", error="boom")
    # Every criterion score: false, each judged (a PASS and a FAIL): nothing counted.
    out = compute_weighted_score([crit("a", False), crit("b", False)], {"a": ok(9), "b": ok(2)})
    assert out == {"overall_score": None, "overall_verdict": None, "complete": True,
                   "weighted_score_breakdown": None}
    # An error, or an incomplete outcome, on a score: false criterion leaves `complete` alone.
    for bad in (error, replace(ok(2), complete=False)):
        out = compute_weighted_score([crit("a"), crit("b", False)], {"a": ok(9), "b": bad})
        assert (out["overall_score"], out["overall_verdict"], out["complete"]) == (9, "PASS", True)
        breakdown = out["weighted_score_breakdown"]
        assert breakdown["excluded"] == {"b": "score: false"} and breakdown["partial"] is False
    # One on a scored criterion makes the request incomplete: overall null, breakdown partial.
    out = compute_weighted_score([crit("a"), crit("b")], {"a": ok(9), "b": error})
    assert (out["overall_score"], out["overall_verdict"], out["complete"]) == (None, None, False)
    assert out["weighted_score_breakdown"]["partial"] is True


# ── Every member's unit is handed up; each level's confidence is its formula's ────────


def _member_units(entry: dict) -> dict:
    """``{document label: {item label: its detail.unit}}`` from a criterion entry's ``items``."""
    out: dict = {}
    for unit in sorted(entry["items"], key=lambda u: u["item"]):
        out.setdefault(f"document {unit['document']}", {})[f"item {unit['item']}"] = unit["detail"]["unit"]
    return out


def _redo(rule: str, members: list) -> object:
    """A level's result recomputed from its members' handed-up units by its formula: a rating /
    hits point (pick, mean, sum) or a label level's distribution (the kept member's, or the
    mixture)."""
    rule = "worst" if rule == "all" else rule
    if members[0]["type"] == "label":
        if rule == "mean":
            keys = list(members[0]["distribution"])
            return {k: sum(m["distribution"][k] for m in members) / len(members) for k in keys}
        return None
    points = [F(str(m["point"])) for m in members]
    if rule == "mean":
        return sum(points) / len(points)
    if rule == "sum":
        return sum(points)
    return max(points) if rule == "any" else min(points)


def test_every_level_hands_up_every_members_unit(counted, monkeypatch):
    """The result carries every unit of every level — the documents level's
    ``aggregate.units`` holds each document's unit as handed up, a two-page document's with its
    pages' own units under ``units`` (each page's detail.unit unchanged) — and each level's
    point (a label mean's distribution) can be computed again from them by its formula."""
    result, runs, _, _ = _run_all(monkeypatch, (DOC_A, DOC_B), _step8_criteria())
    checked = 0
    for name, entry in result["assessment"]["per_criterion_scores"].items():
        assert entry["status"] == "ok", (name, entry["error"])
        used = entry["aggregate_used"]
        block = entry["detail"]["aggregate"]
        pages = _member_units(entry)
        assert set(block["units"]) == set(pages) == {"document 0", "document 1"}
        handed = []
        for doc, own in pages.items():
            got = block["units"][doc]
            assert got["units"] == own, (name, doc)
            assert got["rule"] == ("worst" if used["pages"] == "all" else used["pages"]), (name, got)
            want = _redo(used["pages"], list(own.values()))
            if isinstance(want, dict):
                assert got["distribution"] == pytest.approx(want, abs=1e-4), (name, doc)
            elif want is not None:
                assert F(str(got["point"])) == pytest.approx(want, abs=1e-4), (name, doc)
            handed.append({k: v for k, v in got.items() if k != "units"})
        top = entry["detail"]["unit"]
        assert top["rule"] == ("worst" if used["documents"] == "all" else used["documents"])
        want = _redo(used["documents"], handed)
        if isinstance(want, dict):
            assert top["distribution"] == pytest.approx(want, abs=1e-4), name
        elif want is not None:
            assert F(str(top["point"])) == pytest.approx(want, abs=1e-4), name
        else:
            # A label any / worst: the kept document's own distribution and P(pass).
            kept = block["units"][block["from"]]
            assert (top["distribution"], top["bands"]) == (kept["distribution"], kept["bands"]), name
        assert "passing" not in json.dumps(entry)
        checked += 1
    assert checked == len(_step8_criteria())


def _redo_ratio(rule: str, members: list) -> F:
    """A text hits level's best ratio from its members' handed-up units by its formula: the
    members' highest under mean / sum, the kept member's under any / worst
    (``units.combining.pick_hits``: the first max / min by count, then ratio)."""
    rule = "worst" if rule == "all" else rule
    keys = [(F(str(m["point"])), F(str(m["best_ratio"]))) for m in members]
    if rule in ("mean", "sum"):
        return max(k[1] for k in keys)
    return (max(keys) if rule == "any" else min(keys))[1]


def test_a_text_hits_verdict_is_read_again_from_aggregate_units_alone(counted, monkeypatch):
    """A text hits verdict reads the count AND the best ratio (the rubric's second input), and
    every handed-up unit carries both: each level's best ratio, and its (score, verdict), is
    recomputed from ``aggregate.units`` alone — a fuzzy near miss deciding some of them."""
    from test_units_goldens import DOC_F1, DOC_F2

    base = [("fuzzy", {"type": "text", "options": {"pattern": "Notice of Completion", "match": "fuzzy"}},
             _HITS_PAIRS)]
    result, runs, aggregated, _ = _run_all(monkeypatch, (DOC_F1, DOC_F2), _step8_criteria(base))
    near = 0
    for name, entry in result["assessment"]["per_criterion_scores"].items():
        assert entry["status"] == "ok", (name, entry["error"])
        c = runs[name].criterion
        opts = units_detail.reporting(c.type, c.resolved_options())["options"]
        used = entry["aggregate_used"]
        block = entry["detail"]["aggregate"]
        handed = []
        for index, doc in enumerate(("document 0", "document 1")):
            got = block["units"][doc]
            ratio = F(str(got["best_ratio"]))
            assert ratio == pytest.approx(_redo_ratio(used["pages"], list(got["units"].values())), abs=1e-4)
            level = aggregated[name].per_document[index]
            assert units_judging.judge_hits_text(F(str(got["point"])), ratio, opts) == (
                level.score, level.verdict), (
                name, doc, got)
            handed.append({k: v for k, v in got.items() if k != "units"})
        top = entry["detail"]["unit"]
        ratio = F(str(top["best_ratio"]))
        assert ratio == pytest.approx(_redo_ratio(used["documents"], handed), abs=1e-4), name
        assert units_judging.judge_hits_text(F(str(top["point"])), ratio, opts) == (
            entry["score"], entry["verdict"]), (
            name, top)
        near += entry["verdict"] == "MARGINAL"
    assert near, "no level was decided by a near miss"


def test_a_level_with_one_member_left_is_still_a_level(scripted, monkeypatch):
    """Two pages, one errored: the pages level is a level all the same — its detail.unit is the
    rule's result tagged with the rule (a rating mean of one: its point, no distribution of its
    own), and the ok member's own unit is handed up in ``aggregate.units``."""
    from dataclasses import replace

    from analysis import scheduler

    real = scheduler.EVALUATORS["llm"]

    async def second_page_fails(c, ctx, *rest):
        out = await real(c, ctx, *rest)
        if ctx.item == 1:
            return replace(out, status="error", error="boom", score=None, verdict=None, confidence=None,
                           unit=None)
        return out

    monkeypatch.setitem(scheduler.EVALUATORS, "llm", second_page_fails)
    raw = [{"name": "has a meter", "type": "llm",
            "options": {"hint": "presence", "aggregate": {"pages": "mean", "documents": "mean"}}}]
    result, _ = _run_units(monkeypatch, (DOC_A,), raw)
    entry = result["assessment"]["per_criterion_scores"]["has a meter"]
    assert entry["status"] == "ok", entry["error"]
    unit, block = entry["detail"]["unit"], entry["detail"]["aggregate"]
    assert unit == {"type": "rating", "point": entry["score"], "rule": "mean"}
    assert list(block["units"]) == ["item 0"] and block["units"]["item 0"]["point"] == entry["score"]
    assert "rule" not in block["units"]["item 0"] and "distribution" in block["units"]["item 0"]


def test_a_levels_confidence_is_its_formula(counted, monkeypatch):
    """A level's confidence is its rule's — any / worst / all the kept
    member's own; a rating mean the members' mean; a hits mean / sum (text or llm) the members'
    lowest; a label mean the mixture's (phase 3) — never a combined probability. An llm hits /
    label level's ``detail.answer.confidence`` is the same number."""
    _, runs, aggregated, groups = _run_all(monkeypatch, (DOC_A, DOC_B), _step8_criteria())
    checked = 0
    for name, run in runs.items():
        c = run.criterion
        which = c.aggregate_rules()["pages"]
        which = "worst" if which == "all" else which
        for g in groups:
            members = [run.outcomes[ctx.item] for ctx in g.items]
            level = aggregated[name].per_document[g.index]
            confidences = [m.confidence for m in members if m.confidence is not None]
            if which in ("any", "worst"):
                want = members[units_combining.pick(
                    [m.unit for m in members], which, judged=c.has_verdict())].confidence
            elif c.answer_type() == "label":
                want = units_judging.label_confidence(level.unit)
            elif c.answer_type() == "hits":
                want = min(confidences)
            else:
                want = round(sum(confidences) / len(confidences))
            assert level.confidence == want, (name, g.index, level.confidence, want)
            if c.reports_answer():
                assert level.detail["answer"]["confidence"] == want, name
            checked += 1
    assert checked == 2 * len(_step8_criteria())
