"""Tests for common.validation — a pydantic ValidationError as one sentence per problem.

format_errors (the location joined with ".", a ``__root__`` segment left out, an optional
prefix), validation_message (format_errors with no prefix), and format_errors_raw (every
segment kept, no prefix) — and where the two formatters differ. pydantic builds the errors.
"""

from __future__ import annotations

import pytest

pydantic = pytest.importorskip("pydantic")
from pydantic import BaseModel, ValidationError, field_validator, model_validator  # noqa: E402

from common import validation  # noqa: E402


class Inner(BaseModel):
    n: int


class Model(BaseModel):
    a: int = 0
    tags: dict[str, int] = {}
    inner: Inner = Inner(n=1)
    word: str = "ok"

    @field_validator("word")
    @classmethod
    def _word(cls, value: str) -> str:
        if value == "bad":
            raise ValueError("word may not be 'bad'")
        return value

    @model_validator(mode="after")
    def _whole(self) -> "Model":
        if self.a == 13:
            raise ValueError("a may not be 13")
        return self


def _error(data: dict) -> ValidationError:
    with pytest.raises(ValidationError) as info:
        Model.model_validate(data)
    return info.value


def test_one_sentence_per_problem_joined():
    exc = _error({"a": "x", "inner": {"n": "y"}})
    assert validation.format_errors(exc) == (
        "a: Input should be a valid integer, unable to parse string as an integer; "
        "inner.n: Input should be a valid integer, unable to parse string as an integer"
    )


def test_pydantics_value_error_prefix_is_dropped():
    assert validation.format_errors(_error({"word": "bad"})) == "word: word may not be 'bad'"
    assert validation.format_errors_raw(_error({"word": "bad"})) == "word: word may not be 'bad'"


def test_the_prefix_and_an_error_with_no_location():
    exc = _error({"a": 13})
    assert validation.format_errors(exc) == "a may not be 13"
    assert validation.format_errors(exc, "options.") == "options: a may not be 13"
    assert validation.format_errors(_error({"a": "x"}), "options.").startswith("options.a: ")
    assert validation.format_errors_raw(exc) == "a may not be 13"


def test_validation_message_is_format_errors_without_a_prefix():
    exc = _error({"a": "x", "word": "bad"})
    assert validation.validation_message(exc) == validation.format_errors(exc)


def test_a_root_segment_is_left_out_by_format_errors_and_kept_by_the_raw_form():
    """The one input class on which the two formatters differ (why they are two functions)."""
    exc = _error({"tags": {"__root__": "x"}})
    assert validation.format_errors(exc).startswith("tags: Input should be a valid integer")
    assert validation.format_errors_raw(exc).startswith("tags.__root__: Input should be a valid integer")


def test_otherwise_the_two_formatters_agree():
    for data in ({"a": "x"}, {"inner": {"n": "y"}, "word": "bad"}, {"a": 13}, {"tags": {"k": "v"}}):
        exc = _error(data)
        assert validation.format_errors(exc) == validation.format_errors_raw(exc)
