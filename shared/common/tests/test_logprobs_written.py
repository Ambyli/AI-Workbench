"""common.logprobs.written_tokens — a written answer's tokens and their probabilities.

Shaped like what qwen3.8-solo (vLLM, ``enable_thinking: false``, greedy, ``logprobs:
true``) returned for the classifier's fast marks answer in the ZT-603 phase 4 probe
(2026-11-18): one token per digit, ``,`` and `` `` (or ``, ``) between numbers, and the
``<|im_end|>`` entry listed after the answer.

Pinned: every generated entry in order, ``p = exp(logprob)``, the end token kept; an
empty list is ``[]``; a stream that is not a list, an entry that is not a mapping, a
token that is not a string, or a logprob that is not a finite number ≤ 0 (a JSON integer
past a float's range included) is None (a tiny positive float error reads as 1);
``bytes`` / ``top_logprobs`` are ignored; nothing garbled raises; it computes no product
or aggregate.
"""

from __future__ import annotations

import json
import math

import pytest

from common.logprobs import resolve_path, written_tokens


def _e(token, p, **extra) -> dict:
    return {"token": token, "logprob": math.log(p), **extra}


def test_a_plain_stream_in_order():
    out = written_tokens([_e("1", 0.99), _e("2", 0.97), _e(",", 0.9), _e(" ", 0.8), _e("1", 0.7),
                          _e("3", 0.95)])
    assert [t for t, _ in out] == ["1", "2", ",", " ", "1", "3"]
    assert [p for _, p in out] == pytest.approx([0.99, 0.97, 0.9, 0.8, 0.7, 0.95])


def test_the_end_token_is_kept_where_listed():
    out = written_tokens([_e("3", 0.998), _e("7", 0.99), _e("<|im_end|>", 0.999)])
    assert [t for t, _ in out] == ["3", "7", "<|im_end|>"]
    assert out[-1][1] == pytest.approx(0.999)


def test_an_empty_stream_is_an_empty_list():
    assert written_tokens([]) == []


@pytest.mark.parametrize("stream", [None, {}, "12", 12, ({"token": "1", "logprob": 0.0},)])
def test_a_stream_that_is_not_a_list_is_none(stream):
    assert written_tokens(stream) is None


@pytest.mark.parametrize("bad", [
    "12",                                   # not a mapping
    None,
    {"logprob": -0.1},                      # no token
    {"token": 12, "logprob": -0.1},         # a token that is not a string
    {"token": None, "logprob": -0.1},
    {"token": "1"},                         # no logprob
])
def test_a_garbled_entry_is_none(bad):
    assert written_tokens([_e("1", 0.9), bad]) is None


@pytest.mark.parametrize("logprob", [
    float("nan"), float("inf"), float("-inf"), "-0.1", None, True, False, 0.5, [0.0],
])
def test_a_logprob_that_is_not_a_finite_number_at_most_zero_is_none(logprob):
    assert written_tokens([{"token": "1", "logprob": logprob}]) is None


@pytest.mark.parametrize("digits", ["-1" + "0" * 400, "1" + "0" * 400])
def test_an_integer_logprob_past_a_floats_range_is_none_never_raises(digits):
    # JSON allows any integer; float() of one this large raises OverflowError.
    stream = json.loads('[{"token": "1", "logprob": ' + digits + "}]")
    assert written_tokens(stream) is None


def test_float_noise_above_zero_reads_as_certain():
    assert written_tokens([{"token": "1", "logprob": 1e-9}, {"token": "2", "logprob": 0}]) == [
        ("1", 1.0), ("2", 1.0)]


def test_bytes_and_top_logprobs_are_ignored():
    plain = [_e("1", 0.9), _e("2", 0.8)]
    rich = [
        _e("1", 0.9, bytes=[49], top_logprobs=[{"token": "1", "logprob": math.log(0.9)},
                                              {"token": "7", "logprob": math.log(0.05)}]),
        _e("2", 0.8, bytes=[50], top_logprobs="garbled"),
    ]
    assert written_tokens(rich) == written_tokens(plain)


def test_read_from_a_response_at_the_providers_path():
    data = {"choices": [{"message": {"content": "12, 13"}, "finish_reason": "stop",
                         "logprobs": {"content": [_e("1", 0.99), _e("2", 0.98), _e(",", 0.9),
                                                  _e(" ", 0.85), _e("1", 0.8), _e("3", 0.75),
                                                  _e("<|im_end|>", 0.99)]}}]}
    out = written_tokens(resolve_path(data, "choices.0.logprobs.content"))
    assert "".join(t for t, _ in out[:-1]) == "12, 13"
    assert len(out) == 7


def test_no_product_or_aggregate_is_returned():
    """Each token's own probability, nothing derived from them (D4')."""
    out = written_tokens([_e("1", 0.5), _e("2", 0.5)])
    assert out == [("1", pytest.approx(0.5)), ("2", pytest.approx(0.5))]
    assert all(isinstance(p, float) and 0.0 <= p <= 1.0 for _, p in out)
