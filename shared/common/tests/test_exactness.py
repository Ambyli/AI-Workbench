"""Tests for common.exactness.exact — a number as the exact value it was written as.

An int or a Fraction as is, a float through its shortest decimal (7.4 is 37/5, not the binary
double), and a refusal for a bool or anything that is not a number. Stdlib only.
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

import pytest

from common import exactness


@pytest.mark.parametrize("value, expected", [
    (7, Fraction(7)),
    (0, Fraction(0)),
    (-3, Fraction(-3)),
    (Fraction(1, 3), Fraction(1, 3)),
    (7.4, Fraction(37, 5)),
    (0.1, Fraction(1, 10)),
    (2.0, Fraction(2)),
    (1e-7, Fraction(1, 10_000_000)),
])
def test_a_number_is_the_value_it_was_written_as(value, expected):
    got = exactness.exact(value)
    assert got == expected
    assert isinstance(got, Fraction)


def test_a_float_is_not_its_binary_double():
    """The point of it: 7.4 compares equal to the line 37/5, where Fraction(7.4) would not."""
    assert exactness.exact(7.4) != Fraction(7.4)
    assert exactness.exact(0.1) + exactness.exact(0.2) == exactness.exact(0.3)


@pytest.mark.parametrize("value", [True, False, "7", None, Decimal("7.4"), [7]])
def test_anything_else_is_refused(value):
    with pytest.raises(ValueError, match="not a number"):
        exactness.exact(value)
