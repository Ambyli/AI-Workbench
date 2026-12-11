"""Tests for common.chat.completion — reading an OpenAI-compatible chat completion.

Token counts (count, usage_counts — never raising on an odd ``usage``), the JSON object in a
choice's content (parse_content, with its fenced fallback and its errors), dropping the logprob
payload (drop_logprobs), and recognising a server's top_logprobs refusal (refused_top_logprobs).
Stdlib only: the HTTP error is a stand-in with a ``response``.
"""

from __future__ import annotations

import json

import pytest

from common.chat import completion


# ── count / usage_counts ───────────────────────────────────────────────────

@pytest.mark.parametrize("value, expected", [
    (0, 0), (12, 12), (3.0, 3), (2.9, 2), (-1, None), (True, None), (False, None),
    ("5", None), (None, None), ([1], None),
])
def test_count(value, expected):
    assert completion.count(value) == expected


def test_usage_counts_reads_every_field():
    data = {"usage": {
        "prompt_tokens": 100, "completion_tokens": 20,
        "prompt_tokens_details": {"cached_tokens": 64},
        "completion_tokens_details": {"reasoning_tokens": 12},
    }}
    assert completion.usage_counts(data) == {
        "prompt": 100, "cached": 64, "completion": 20, "reasoning": 12,
    }


@pytest.mark.parametrize("data", [
    None, {}, {"usage": None}, {"usage": "x"}, {"usage": {"prompt_tokens": "x"}},
    {"usage": {"prompt_tokens_details": None, "completion_tokens_details": 3}}, [1, 2],
])
def test_usage_counts_never_raises_on_odd_usage(data):
    assert completion.usage_counts(data) == {
        "prompt": None, "cached": None, "completion": None, "reasoning": None,
    }


# ── parse_content ──────────────────────────────────────────────────────────

def _body(*contents):
    return {"choices": [{"message": {"content": c}} for c in contents]}


def test_parse_content_reads_the_json_object():
    assert completion.parse_content(_body('{"score": 7}')) == {"score": 7}


def test_parse_content_falls_back_to_the_first_object_in_fenced_text():
    text = 'Here it is:\n```json\n{"score": 7, "reason": "x"}\n```'
    assert completion.parse_content(_body(text)) == {"score": 7, "reason": "x"}


def test_parse_content_reads_the_choice_asked_for():
    assert completion.parse_content(_body('{"n": 1}', '{"n": 2}'), 1) == {"n": 2}


@pytest.mark.parametrize("content, message", [
    ("no json here", "no JSON in response: no json here"),
    (None, "no JSON in response: "),
    ("[1, 2]", "expected a JSON object, got list"),
])
def test_parse_content_refusals_are_value_errors(content, message):
    with pytest.raises(ValueError) as info:
        completion.parse_content(_body(content))
    assert str(info.value) == message


def test_parse_content_quotes_at_most_200_characters():
    with pytest.raises(ValueError) as info:
        completion.parse_content(_body("x" * 500))
    assert str(info.value) == "no JSON in response: " + "x" * 200


@pytest.mark.parametrize("data, error", [
    ({}, KeyError), ({"choices": []}, IndexError), ({"choices": [{}]}, KeyError),
])
def test_parse_content_on_a_body_that_is_not_a_chat_completion(data, error):
    with pytest.raises(error):
        completion.parse_content(data)


def test_parse_content_raises_a_json_error_for_a_broken_object():
    with pytest.raises(json.JSONDecodeError):
        completion.parse_content(_body("see {not json}"))


# ── drop_logprobs ──────────────────────────────────────────────────────────

def test_drop_logprobs_forgets_every_choices_payload():
    data = {"choices": [{"message": {}, "logprobs": {"content": [1]}}, {"logprobs": None}, "x"],
            "usage": {"prompt_tokens": 1}}
    completion.drop_logprobs(data)
    assert data == {"choices": [{"message": {}}, {}, "x"], "usage": {"prompt_tokens": 1}}


@pytest.mark.parametrize("data", [{}, {"choices": None}, {"choices": "x"}, [1], None])
def test_drop_logprobs_never_raises_on_an_odd_body(data):
    completion.drop_logprobs(data)


# ── refused_top_logprobs ───────────────────────────────────────────────────

class _Response:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self._text = text

    @property
    def text(self):
        if isinstance(self._text, Exception):
            raise self._text
        return self._text


class _HTTPError(Exception):
    def __init__(self, response=None):
        super().__init__("http error")
        self.response = response


@pytest.mark.parametrize("response, expected", [
    (_Response(400, "top_logprobs must be <= 20 (--max-logprobs)"), True),
    (_Response(422, "LOGPROBS too high"), True),
    (_Response(400, "bad request"), False),
    (_Response(500, "logprobs"), False),
    (_Response(399, "logprobs"), False),
    (_Response(400, None), False),
    (_Response(400, UnicodeDecodeError("utf-8", b"", 0, 1, "x")), False),
    (None, False),
])
def test_refused_top_logprobs(response, expected):
    assert completion.refused_top_logprobs(_HTTPError(response)) is expected


def test_refused_top_logprobs_on_an_error_without_a_response():
    assert completion.refused_top_logprobs(ValueError("no response attribute")) is False
