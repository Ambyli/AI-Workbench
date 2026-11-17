"""common.logprobs — a number-code answer's distribution (``code_distribution``).

Shaped like what the box's servers returned on 2026-11-13 for a 60- and a
120-label codes readout (``max_tokens`` = width + 1, temperature 0):
qwen3.8-solo and qwen3.5-4b split digits (``3`` then ``7``) and wrote the code
cleanly — no ``[``, no space — with the unchosen first digits holding
0.0001-0.0165 of the mass.

Pinned: the walk follows the WRITTEN path digit by digit; a non-written
candidate short of the width is unresolved over the codes it starts (one
code: resolved), never guessed; a whole-number token covers a code in one
position; a lead of whitespace / brackets is skipped conditionally; ``2]``,
out-of-range and too-long candidates are not codes (never clamped); a stream
truncated mid-code leaves the path unresolved; the unlisted first-digit
groups feed the estimate; garbled streams are None, bad arguments a
ValueError.
"""

from __future__ import annotations

import math

import pytest

from common.logprobs import TRIM_CHARS, CodeReadout, code_distribution


def _e(token: str, top: list[tuple[str, float]], p: float | None = None) -> dict:
    """One entry: the sampled ``token`` and its alternatives ``[(token, p)]``."""
    sampled = p if p is not None else dict(top).get(token, 1.0)
    return {
        "token": token,
        "logprob": math.log(sampled),
        "top_logprobs": [{"token": t, "logprob": math.log(q)} for t, q in top],
    }


def _groups(readout: CodeReadout) -> list[tuple[tuple[int, ...], float]]:
    """The unresolved groups as ``(values, mass)`` — compared with
    ``pytest.approx`` masses (``exp(log(p))`` is not always ``p`` to the last
    bit)."""
    return [(u.values, u.mass) for u in readout.unresolved]


def test_a_confident_split_digit_code_has_a_tiny_bound():
    """23 with its first digit at 0.985: the other first digits are unresolved
    groups of ten, and the second position splits the 2x group."""
    first = [("2", 0.985), ("3", 0.006), ("1", 0.004), ("4", 0.002), ("<|im_end|>", 0.001)]
    second = [("3", 0.99), ("4", 0.006), ("2", 0.003), ("<|im_end|>", 0.001)]
    r = code_distribution([_e("2", first), _e("3", second)], 10, 69)
    assert isinstance(r, CodeReadout)
    assert r.labels == tuple(str(c) for c in range(10, 70))
    assert r.sampled == "23" and r.best() == "23" and r.width == 2 and r.tokens == 2
    assert r.first_token == "2"
    assert r.logprobs["23"] == pytest.approx(math.log(0.985 * 0.99))
    assert r.logprobs["24"] == pytest.approx(math.log(0.985 * 0.006))
    resolved = 0.985 * (0.99 + 0.006 + 0.003)
    assert r.probs["23"] == pytest.approx(0.985 * 0.99 / resolved)
    assert sum(r.probs.values()) == pytest.approx(1.0)
    assert r.unresolved_mass == pytest.approx(0.006 + 0.004 + 0.002)
    assert {u.values for u in r.unresolved} == {
        tuple(range(30, 40)), tuple(range(10, 20)), tuple(range(40, 50))}
    assert r.coverage == pytest.approx(resolved + 0.012)
    # The 5x / 6x groups were not listed (≤ 0.001 each at the first position):
    # 2 × 0.001; the 2x group's unlisted digits: 0.985 × 7 × 0.001.
    unlisted = min(1 - r.coverage, 2 * 0.001 + 0.985 * 7 * 0.001)
    assert r.unlisted_bound == pytest.approx(unlisted)
    assert r.unseen_bound == pytest.approx(0.012 + unlisted)
    assert r.unseen_bound < 0.02
    assert r.listed == 5 and r.p_min_listed == pytest.approx(0.001)


def test_a_torn_first_digit_is_mostly_unresolved():
    """2x at 0.6, 5x at 0.35: the 5x mass cannot be split — the cap's case."""
    first = [("2", 0.6), ("5", 0.35), ("3", 0.02), ("1", 0.01), ("4", 0.01), ("6", 0.01)]
    second = [("3", 0.9), ("8", 0.1)]
    r = code_distribution([_e("2", first), _e("3", second)], 10, 69)
    assert r.sampled == "23"
    assert r.unresolved_mass == pytest.approx(0.35 + 0.02 + 0.01 + 0.01 + 0.01)
    assert r.unseen_bound == pytest.approx(0.40, abs=0.005)
    assert r.probs["23"] == pytest.approx(0.9) and r.probs["28"] == pytest.approx(0.1)


def test_whole_number_tokens_cover_codes_in_one_position():
    top = [("23", 0.9), ("24", 0.05), ("31", 0.03), (" 23", 0.01), ("<|im_end|>", 0.01)]
    r = code_distribution([_e("23", top), _e("<|im_end|>", [("<|im_end|>", 1.0)])], 10, 69)
    assert r.sampled == "23" and r.tokens == 1           # the code completed at the first position
    assert r.probs["23"] == pytest.approx(0.91 / 0.99)   # " 23" counts at the lead position
    assert r.probs["31"] == pytest.approx(0.03 / 0.99)
    assert r.unresolved == () and r.unresolved_mass == 0.0
    assert r.coverage == pytest.approx(0.99)


@pytest.mark.parametrize("lead", [" ", "[", " [", "\n"])
def test_a_lead_of_whitespace_or_a_bracket_is_skipped(lead):
    entries = [_e(lead, [(lead, 0.9), ("2", 0.1)]), _e("2", [("2", 1.0)]), _e("3", [("3", 1.0)])]
    r = code_distribution(entries, 10, 69)
    assert r.sampled == "23" and r.first_token == "2"
    assert r.probs["23"] == pytest.approx(1.0)
    assert r.coverage == pytest.approx(1.0)             # the lead's own probability is not multiplied in
    assert r.tokens == 3                                 # the lead counts as consumed


def test_a_bracket_inside_the_first_token_is_trimmed_only_there():
    entries = [_e("[2", [("[2", 1.0)]), _e("3", [("3", 0.95), (" 4", 0.05)])]
    r = code_distribution(entries, 10, 69)
    assert r.sampled == "23"
    assert r.probs == {**{str(c): 0.0 for c in range(10, 70)}, "23": 1.0}
    assert r.coverage == pytest.approx(0.95)             # " 4" after the first digit is not a digit


def test_a_stream_truncated_mid_code_leaves_its_group_unresolved():
    r = code_distribution([_e("2", [("2", 1.0)])], 10, 69)
    assert r.sampled is None and r.best() is None
    assert _groups(r) == [(tuple(range(20, 30)), pytest.approx(1.0))]
    assert r.coverage == pytest.approx(1.0)
    assert r.unseen_bound == pytest.approx(1.0)
    assert r.tokens == 1 and r.n_unseen == 60


def test_a_number_ended_short_inside_a_token_is_not_a_code():
    """``2]`` as one token, or ``2`` then ``]``: the number stopped at one digit."""
    joined = code_distribution([_e("2]", [("2]", 0.9), ("23", 0.1)])], 10, 69)
    assert joined.sampled is None and joined.coverage == pytest.approx(0.1)
    split = code_distribution([_e("2", [("2", 1.0)]), _e("]", [("]", 0.97), ("3", 0.03)])], 10, 69)
    assert split.sampled is None
    assert split.coverage == pytest.approx(0.03)         # a premature stop is outside coverage
    assert split.probs["23"] == pytest.approx(1.0) and split.tokens == 2


def test_an_out_of_range_code_is_never_clamped():
    r = code_distribution([_e("7", [("7", 0.9), ("2", 0.1)]), _e("5", [("5", 1.0)])], 10, 69)
    assert r.sampled is None and r.tokens == 1           # no code starts with 7: not followed
    assert r.coverage == pytest.approx(0.1)
    assert _groups(r) == [(tuple(range(20, 30)), pytest.approx(0.1))]
    whole = code_distribution([_e("75", [("75", 0.8), ("9", 0.1), ("123", 0.1)])], 10, 69)
    assert whole.coverage == 0.0 and whole.best() is None   # 75 out of range, 9x empty, 123 too long


def test_a_group_of_one_code_resolves():
    """Codes 10-61: a ``6`` that was not written can only be 60 or 61 — a
    group; under 10-60 it can only be 60, so it resolves."""
    entries = [_e("2", [("2", 0.9), ("6", 0.1)]), _e("3", [("3", 1.0)])]
    two = code_distribution(entries, 10, 61)
    assert _groups(two) == [((60, 61), pytest.approx(0.1))]
    one = code_distribution(entries, 10, 60)
    assert one.unresolved == () and one.probs["60"] == pytest.approx(0.1)


def test_unlisted_first_digit_groups_feed_the_estimate():
    """Codes 100-399 on a 3-entry list: the 3xx group was never listed."""
    first = [("1", 0.97), ("2", 0.02), ("x", 0.01)]
    entries = [_e("1", first), _e("2", [("2", 1.0)]), _e("5", [("5", 1.0)])]
    r = code_distribution(entries, 100, 399)
    assert r.sampled == "125" and r.width == 3 and r.tokens == 3
    assert _groups(r) == [(tuple(range(200, 300)), pytest.approx(0.02))]
    # the 3xx group at the first position (one spelling × 0.01); the later
    # positions listed only the written digit at p = 1.0, so each unshown
    # digit there is estimated at that position's smallest listed p (1.0).
    assert r.unlisted_bound == pytest.approx(min(1 - r.coverage, 0.01 + 0.97 * 9 + 0.97 * 9))
    assert r.unlisted_bound == pytest.approx(1 - r.coverage)


def test_a_position_without_an_alternatives_list_is_bounded_by_coverage():
    entries = [{"token": "2", "logprob": math.log(0.9)}, {"token": "3", "logprob": 0.0}]
    r = code_distribution(entries, 10, 69)
    assert r.sampled == "23" and r.listed == 0 and r.p_min_listed == 0.0
    assert r.coverage == pytest.approx(0.9)
    assert r.unseen_bound == pytest.approx(0.1)          # min(1 - coverage, the whole path mass)


@pytest.mark.parametrize("entries", [None, [], "x", [1, 2], [{"token": " "}], [{"token": "[", "logprob": 0.0}],
                                     [{"token": "2", "logprob": "bad"}], [{"token": "2", "logprob": float("nan")}]])
def test_garbled_streams_are_none_never_an_exception(entries):
    assert code_distribution(entries, 10, 69) is None


def test_an_unreadable_later_position_leaves_the_path_unresolved():
    r = code_distribution([_e("2", [("2", 1.0)]), "garbage"], 10, 69)
    assert _groups(r) == [(tuple(range(20, 30)), pytest.approx(1.0))] and r.tokens == 2


@pytest.mark.parametrize("lo, hi", [(20, 10), (0, 9), (5, 12), (True, 9), (1.0, 9), (10, "99")])
def test_bad_arguments_are_a_value_error(lo, hi):
    with pytest.raises(ValueError):
        code_distribution([_e("2", [("2", 1.0)])], lo, hi)


def test_best_takes_the_first_code_on_a_tie_and_ascii_digits_only():
    r = code_distribution([_e("2", [("2", 1.0)]), _e("4", [("4", 0.5), ("3", 0.5)])], 10, 69)
    assert r.best() == "23"
    arabic = code_distribution([_e("٢", [("٢", 1.0)])], 10, 69)   # an Arabic-Indic two is not a digit here
    assert arabic.coverage == 0.0 and arabic.best() is None


def test_a_custom_top_key():
    entry = {"token": "23", "logprob": math.log(0.9), "alts": [{"token": "23", "logprob": math.log(0.9)},
                                                               {"token": "41", "logprob": math.log(0.1)}]}
    r = code_distribution([entry], 10, 69, top_key="alts")
    assert r.probs["41"] == pytest.approx(0.1) and r.listed == 2


def test_trim_chars_is_exported():
    assert TRIM_CHARS == " \t\r\n[]().:"
