"""common.logprobs — a NUMBER answer (a count written out): ``number_step``, ``Branch``,
``NumberTree`` (ZT-603 phase 3b).

Scripted logprob streams, shaped as the box's servers write a number: split digits (the qwen
family), the end of the answer as an entry after the last digit (``<|im_end|>``, or an empty /
whitespace token), sometimes a ``[`` lead. Pinned: the one-digit path (the first digit IS the
answer; a run-past digit is outside coverage, never the bucket, and counted in ``unseen_bound``
as ``run_past``); the number path's written path, open branches with their EXACT text,
whitespace-led and twin branches unresolvable; a lead position's alternatives read, never
dropped; only end markers end a number (``1,200`` / ``1.5`` are never a confident 1); the
bucket "C or more"; the ceiling; the stream ending mid-number; continuations multiplied into
their branch's mass, their own mass outside coverage lowering the closed coverage; resolving one
of two equal branches; the existing code / option readers untouched (their own suites).
"""

from __future__ import annotations

import math

import pytest

from common.logprobs import Branch, NumberReadout, NumberTree, OpenMass, number_step
from common.logprobs.extract import _candidates

END = "<|im_end|>"


def _e(token: str, top: list[tuple[str, float]]) -> dict:
    """One entry: the sampled ``token`` and its alternatives ``[(token, p)]``."""
    return {"token": token, "logprob": math.log(dict(top).get(token, 1.0)),
            "top_logprobs": [{"token": t, "logprob": math.log(p)} for t, p in top]}


def _n(entries, **kw):
    """number_step with the server's end-of-answer token as an end marker (the classifier
    passes its models.yaml / config list; common's default is none)."""
    kw.setdefault("end_tokens", (END,))
    return number_step(entries, **kw)


def _approx(d: dict) -> dict:
    return {k: pytest.approx(v) for k, v in d.items()}


# ---------------------------------------------------------------------------------------------
# The one-digit path
# ---------------------------------------------------------------------------------------------


def test_one_digit_and_the_end():
    step = _n([_e("3", [("3", 0.9), ("4", 0.06), ("9", 0.03), ("x", 0.01)]),
                        _e(END, [(END, 0.99), ("5", 0.01)])],
                       cap=9, max_digits=1, single_digit=True)
    assert step.values == _approx({3: 0.9 * 0.99, 4: 0.06})
    assert step.bucket == pytest.approx(0.03)               # 9 = "9 or more"
    assert step.outside == pytest.approx(0.01 + 0.9 * 0.01)  # "x", and the run past 3 into 35
    assert step.run_past == pytest.approx(0.9 * 0.01)        # only the run past
    assert step.branches == () and step.sampled == 3


def test_a_written_run_past_is_outside_coverage_never_the_bucket():
    step = _n([_e("1", [("1", 0.95), ("2", 0.05)]), _e("2", [("2", 0.8), (END, 0.2)])],
                       cap=9, max_digits=1, single_digit=True)
    assert step.values == _approx({1: 0.95 * 0.2, 2: 0.05})   # an unwritten "2" is its own value
    assert step.bucket == 0.0
    assert step.outside == pytest.approx(0.95 * 0.8)
    assert step.run_past == pytest.approx(0.95 * 0.8)


def test_the_run_past_counts_in_the_unseen_bound_so_the_cap_sees_it():
    # The 2026-11-17 probe's shape: "1" at 0.81, then mostly the end — 0.12 ran past into "12".
    step = _n([_e("1", [("1", 0.81), ("9", 0.12)] + [(d, 0.00875) for d in "02345678"]),
               _e(END, [(END, 0.85), ("2", 0.15)])], cap=9, max_digits=1, single_digit=True)
    readout = NumberTree.start(step).close()
    assert readout.run_past == pytest.approx(0.81 * 0.15)
    assert readout.coverage == pytest.approx(1 - 0.81 * 0.15)  # still outside coverage
    assert readout.unlisted_bound == 0.0                       # every digit listed, the end too
    assert readout.unseen_bound == pytest.approx(0.81 * 0.15)  # the cap sees it


def test_a_token_with_more_than_one_digit_at_the_start_ran_past():
    step = _n([_e("12", [("12", 0.6), ("1", 0.3), ("x", 0.1)]), _e(END, [(END, 1.0)])],
              cap=9, max_digits=1, single_digit=True)
    assert step.values == _approx({1: 0.3})
    assert step.run_past == pytest.approx(0.6)                 # a longer number, never a value
    assert step.outside == pytest.approx(0.7)                  # it and the word


def test_the_digit_path_stands_when_the_stream_ends_after_it():
    step = _n([_e("[", [("[", 1.0)]), _e("7", [("7", 0.7), ("8", 0.3)])],
                       cap=9, max_digits=1, single_digit=True)
    assert step.values == _approx({7: 0.7, 8: 0.3}) and step.lead == "["


# ---------------------------------------------------------------------------------------------
# The number path
# ---------------------------------------------------------------------------------------------


def test_a_leading_zero_with_more_digits_is_not_a_number():
    step = _n([_e("0", [("0", 0.9), ("1", 0.1)]), _e("5", [("5", 0.6), (END, 0.4)])],
                       cap=None, max_digits=4)
    assert step.values == _approx({0: 0.9 * 0.4})
    assert step.outside == pytest.approx(0.9 * 0.6)
    assert [(b.text, b.digits) for b in step.branches] == [("1", "1")]


def test_twelve_and_one_resolve_in_one_stream():
    step = _n([_e("1", [("1", 0.95), ("2", 0.05)]),
                        _e("2", [("2", 0.7), (END, 0.3)]),
                        _e(END, [(END, 1.0)])], cap=None, max_digits=4)
    assert step.values == _approx({12: 0.95 * 0.7, 1: 0.95 * 0.3})
    assert step.sampled == 12
    assert step.branches == (Branch("2", "2", "", pytest.approx(0.05)),)


def test_an_unwritten_digit_opens_a_branch_and_its_continuation_resolves_it():
    first = _n([_e("3", [("3", 0.8), ("4", 0.2)]), _e(END, [(END, 1.0)])],
                        cap=None, max_digits=4)
    (four,) = first.branches
    assert (four.text, four.digits, four.lead, four.resolvable) == ("4", "4", "", True)
    assert four.mass == pytest.approx(0.2)
    tree = NumberTree.start(first)
    assert tree.open(0.005) == (four,)
    cont = _n([_e(END, [(END, 0.7), ("5", 0.3)])], cap=None, max_digits=4, branch=four)
    assert cont.values == _approx({4: 0.7})
    assert [(b.text, b.digits) for b in cont.branches] == [("45", "45")]
    tree = tree.extend(four, cont)
    readout = tree.close()
    assert isinstance(readout, NumberReadout)
    assert readout.values == _approx({3: 0.8, 4: 0.2 * 0.7})
    assert readout.unresolved == (OpenMass("45", 45, pytest.approx(0.2 * 0.3), True),)
    assert readout.steps == 2 and readout.coverage == pytest.approx(1.0)
    assert readout.buckets() == [(3, 3, pytest.approx(0.8)), (4, 4, pytest.approx(0.14)),
                                 (45, None, pytest.approx(0.06))]


def test_a_bracket_led_path_keeps_its_lead_in_the_branch_text_and_ends_at_the_bracket():
    step = _n([_e("[", [("[", 1.0)]), _e("1", [("1", 0.9), ("4", 0.1)]),
                        _e("2", [("2", 1.0)]), _e("]", [("]", 0.95), ("3", 0.05)])],
                       cap=None, max_digits=4)
    assert step.values == _approx({12: 0.9 * 0.95})
    texts = {b.text: b for b in step.branches}
    assert set(texts) == {"[4", "[123"}
    assert texts["[4"].lead == "[" and texts["[4"].resolvable and texts["[4"].mass == pytest.approx(0.1)
    assert step.lead == "["


def test_a_lead_positions_alternatives_are_read_never_dropped():
    # "[" written at 0.51 beside a bare "12" at 0.49: the lead's probability is multiplied in and
    # the bare answer is its own branch (a continuation resolves it) — the 0.49 is never lost.
    step = _n([_e("[", [("[", 0.51), ("12", 0.49)]), _e("3", [("3", 1.0)]), _e("]", [("]", 1.0)])],
              cap=None, max_digits=4)
    assert step.values == _approx({3: 0.51})
    (twelve,) = step.branches
    assert (twelve.text, twelve.digits, twelve.lead, twelve.resolvable) == ("12", "12", "", True)
    assert twelve.mass == pytest.approx(0.49)
    readout = NumberTree.start(step).close()
    assert readout.coverage == pytest.approx(1.0) and readout.unresolved_mass == pytest.approx(0.49)
    # Another lead, or a word, at a lead position is outside coverage; a one-digit readout reads a
    # bare digit there as its value.
    other = _n([_e("[", [("[", 0.7), (" ", 0.2), ("x", 0.1)]), _e("3", [("3", 1.0)]), _e("]", [("]", 1.0)])],
               cap=None, max_digits=4)
    assert other.values == _approx({3: 0.7}) and other.outside == pytest.approx(0.3)
    digit = _n([_e("[", [("[", 0.8), ("4", 0.2)]), _e("3", [("3", 1.0)]), _e("]", [("]", 1.0)])],
               cap=9, max_digits=1, single_digit=True)
    assert digit.values == _approx({3: 0.8, 4: 0.2})


def test_a_whitespace_twin_is_its_own_unresolvable_branch():
    step = _n([_e("4", [("4", 0.9), (" 4", 0.1)]), _e(END, [(END, 1.0)])],
                       cap=None, max_digits=4)
    assert step.values == _approx({4: 0.9})
    (twin,) = step.branches
    assert (twin.text, twin.digits, twin.resolvable) == (" 4", "4", False)
    tree = NumberTree.start(step)
    assert tree.open() == ()
    readout = tree.close()
    assert readout.unresolved == (OpenMass(" 4", 4, pytest.approx(0.1), False),)
    assert readout.unseen_bound >= 0.1 - 1e-9


@pytest.mark.parametrize("after", [",", "."])
def test_a_comma_or_a_point_is_never_the_end(after):
    step = _n([_e("1", [("1", 1.0)]), _e(after, [(after, 0.9), (END, 0.1)])],
                       cap=None, max_digits=4)
    assert step.values == _approx({1: 0.1})
    assert step.outside == pytest.approx(0.9)


def test_two_empty_special_tokens_both_end_the_number():
    entries = [_e("3", [("3", 1.0)]),
               {"token": "", "logprob": math.log(0.6),
                "top_logprobs": [{"token": "", "logprob": math.log(0.6)},
                                 {"token": "", "logprob": math.log(0.4)}]}]
    step = _n(entries, cap=None, max_digits=4)
    assert step.values == _approx({3: 1.0})
    # The candidates keep both rows (keep_same_text); the old readers keep the first.
    assert [p for _, p in _candidates(entries[1], "top_logprobs", keep_same_text=True)] == [
        pytest.approx(0.6), pytest.approx(0.4)]
    assert len(_candidates(entries[1], "top_logprobs")) == 1


def test_end_tokens_end_a_number_and_an_unknown_special_token_does_not():
    entries = [_e("7", [("7", 1.0)]), _e("<eos>", [("<eos>", 0.6), ("<|weird|>", 0.4)])]
    plain = number_step(entries, cap=None, max_digits=4)
    assert plain.values == {} and plain.outside == pytest.approx(1.0)
    told = number_step(entries, cap=None, max_digits=4, end_tokens=("<eos>",))
    assert told.values == _approx({7: 0.6}) and told.outside == pytest.approx(0.4)


def test_the_bucket_at_a_cap():
    step = _n([_e("2", [("2", 0.8), ("3", 0.2)]), _e("1", [("1", 0.5), (END, 0.5)])],
                       cap=20, max_digits=4)
    assert step.values == _approx({2: 0.4})
    assert step.bucket == pytest.approx(0.4)                 # 21: "20 or more"
    assert step.branches == (Branch("3", "3", "", pytest.approx(0.2)),)
    whole = _n([_e("25", [("25", 0.9), ("3", 0.1)])], cap=20, max_digits=4)
    assert whole.bucket == pytest.approx(0.9) and whole.sampled == 25
    closed = _n([_e("[", [("[", 1.0)]), _e("25]", [("25]", 1.0)])], cap=20, max_digits=4)
    assert closed.bucket == pytest.approx(1.0)


def test_the_ceiling_is_unresolved_never_a_value():
    entries = [_e(d, [(d, 1.0)]) for d in "12345"] + [_e(END, [(END, 1.0)])]
    step = _n(entries, cap=None, max_digits=4)
    assert step.values == {} and step.ceiling == pytest.approx(1.0)
    readout = NumberTree.start(step).close()
    assert readout.unresolved == (OpenMass(None, 10_000, pytest.approx(1.0), False),)
    assert readout.unseen_bound == pytest.approx(1.0)


def test_the_stream_ending_mid_number_leaves_the_written_prefix_open():
    step = _n([_e("1", [("1", 0.9), ("2", 0.1)]), _e("3", [("3", 1.0)])],
                       cap=None, max_digits=4)
    texts = {b.text: b.mass for b in step.branches}
    assert texts == _approx({"2": 0.1, "13": 0.9})


def test_a_word_is_low_coverage():
    step = _n([_e("three", [("three", 0.95), ("3", 0.05)]), _e(END, [(END, 1.0)])],
                       cap=None, max_digits=4)
    readout = NumberTree.start(step).close()
    assert readout.coverage == pytest.approx(0.05)
    assert step.outside == pytest.approx(0.95)


def test_the_tree_multiplies_extends_gives_up_and_orders():
    first = _n([_e("5", [("5", 0.6), ("7", 0.25), ("8", 0.15)]), _e(END, [(END, 1.0)])],
                        cap=None, max_digits=4)
    tree = NumberTree.start(first)
    seven, eight = tree.open(0.0)
    assert (seven.digits, eight.digits) == ("7", "8")           # the largest mass first
    assert tree.open(0.2) == (seven,)
    tree = tree.give_up(seven)
    assert tree.open(0.0) == (eight,)
    cont = _n([_e(END, [(END, 1.0)])], cap=None, max_digits=4, branch=eight)
    tree = tree.extend(eight, cont)
    readout = tree.close()
    assert readout.values == _approx({5: 0.6, 8: 0.15})
    assert readout.unresolved == (OpenMass("7", 7, pytest.approx(0.25), False),)
    with pytest.raises(ValueError):
        tree.extend(eight, cont)                                 # no longer open


def test_extending_one_of_two_equal_branches_keeps_the_other():
    # Two top rows of one text and mass (kept as two masses): resolving one leaves the other open.
    first = _n([_e("1", [("1", 0.6), ("4", 0.2), ("4", 0.2)]), _e(END, [(END, 1.0)])],
               cap=None, max_digits=4)
    tree = NumberTree.start(first)
    four = tree.open(0.0)[0]
    tree = tree.extend(four, _n([_e(END, [(END, 1.0)])], cap=None, max_digits=4, branch=four))
    readout = tree.close()
    assert readout.values == _approx({1: 0.6, 4: 0.2})
    assert readout.unresolved == (OpenMass("4", 4, pytest.approx(0.2), True),)
    assert readout.coverage == pytest.approx(1.0)


def test_a_continuations_mass_outside_coverage_lowers_the_closed_coverage():
    # "2" written at 0.4 and ended; "1" unwritten at 0.6, whose continuation writes "," (1,xxx):
    # the closed readout's coverage keeps the 0.57 out, so a caller's coverage check sees it.
    first = _n([_e("2", [("2", 0.4), ("1", 0.6)]), _e(END, [(END, 1.0)])], cap=None, max_digits=4)
    tree = NumberTree.start(first)
    assert tree.close().coverage == pytest.approx(1.0)
    one = tree.open(0.0)[0]
    cont = _n([_e(",", [(",", 0.95), (END, 0.05)])], cap=None, max_digits=4, branch=one)
    readout = tree.extend(one, cont).close()
    assert readout.values == _approx({2: 0.4, 1: 0.6 * 0.05})
    assert readout.coverage == pytest.approx(0.4 + 0.03)


@pytest.mark.parametrize("kwargs", [
    {"cap": 0, "max_digits": 4}, {"cap": None, "max_digits": 0}, {"cap": 10 ** 5, "max_digits": 4},
    {"cap": None, "max_digits": 4, "single_digit": True},
    {"cap": None, "max_digits": 4, "branch": Branch("x", "x", "", 1.0)},
])
def test_bad_arguments_are_value_errors(kwargs):
    with pytest.raises(ValueError):
        _n([_e("1", [("1", 1.0)])], **kwargs)


def test_garbled_streams_are_none():
    assert _n([], cap=None, max_digits=4) is None
    assert _n([_e(" ", [(" ", 1.0)])], cap=None, max_digits=4) is None
    assert _n("junk", cap=None, max_digits=4) is None
