"""Tests for common.phrasing — or_list ("a, b or c") and plural (singular when one).

Stdlib only.
"""

from __future__ import annotations

import pytest

from common import phrasing


@pytest.mark.parametrize("items, expected", [
    (["rating"], "rating"),
    (["rating", "hits"], "rating or hits"),
    (["rating", "hits", "label"], "rating, hits or label"),
    (("a", "b", "c", "d"), "a, b, c or d"),
])
def test_or_list(items, expected):
    assert phrasing.or_list(items) == expected


def test_or_list_takes_any_sequence_and_keeps_the_items_as_written():
    assert phrasing.or_list(("x y", "'z'")) == "x y or 'z'"
    assert phrasing.or_list(iter(["a", "b"])) == "a or b"


def test_or_list_of_nothing_is_an_error():
    with pytest.raises(IndexError):
        phrasing.or_list([])


@pytest.mark.parametrize("count, expected", [(1, "unit"), (0, "units"), (2, "units"), (-1, "units")])
def test_plural(count, expected):
    assert phrasing.plural(("unit", "units"), count) == expected
