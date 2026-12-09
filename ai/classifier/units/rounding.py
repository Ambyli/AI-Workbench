"""Rounding: how an exact number is stored and printed (ZT-603 phase 3b).

Numbers are exact (``fractions.Fraction``) end to end; one is rounded only to be stored or
printed, and then on the same side of each of its criterion's lines: :func:`as_number` (stored —
an int when integral, else ``DETAIL_FLOAT_DECIMALS`` places), :func:`score_text` /
:func:`count_text` (printed in a reason), :func:`value_text` (a value answer's value as printed)
and ``_outward`` (an interval end as stored, rounded outward so the stored interval still holds
it).

Read by the evaluators (``analysis.text_eval``, ``references``), the aggregator, the weighting,
``api.references``, ``references.finalize``, ``llm.answers`` / ``llm.prompts`` — and by
``units.detail`` (every number of ``detail.unit``). Imports the standard library,
``common.exactness`` and ``units.settings`` only.
"""

from __future__ import annotations

import math
from decimal import Decimal
from fractions import Fraction
from typing import Any, Optional, Sequence

from common import exactness

from units.settings import DETAIL_FLOAT_DECIMALS


def as_number(x: Any, lines: Sequence[Any] = ()) -> Any:
    """How an exact value is STORED: an int when integral, else rounded to
    ``DETAIL_FLOAT_DECIMALS`` places on the SAME SIDE of every line in ``lines`` as ``x`` (the
    nearest such value — a mean of 6.99996 under a line at 7 stores 6.9999, never 7.0)."""
    if x is None:
        return None
    value = exactness.exact(x)
    if value.denominator == 1:
        return int(value)
    unit = Fraction(1, 10 ** DETAIL_FLOAT_DECIMALS)
    c = round(value, DETAIL_FLOAT_DECIMALS)
    for line in lines:
        t = exactness.exact(line)
        if value < t <= c:
            c = math.ceil(t / unit) * unit - unit          # the largest stored value under the line
        elif c < t <= value:
            c = math.ceil(t / unit) * unit                 # the smallest stored value at or over it
    return float(c)


def score_text(x: Any, lines: Sequence[Any] = ()) -> str:
    """How an exact score is PRINTED in a reason: the stored number, trailing zeros stripped
    ('7', '6.75', '0.3333')."""
    v = as_number(x, lines)
    if isinstance(v, int):
        return str(v)
    return f"{v:.{DETAIL_FLOAT_DECIMALS}f}".rstrip("0").rstrip(".")


count_text = score_text


def value_text(value: Any) -> str:
    """How a stored value (a value answer's ``value``: text, a JSON number, an ISO date) is
    PRINTED — in a reference example's caption, a catalogue line, a number's written text: a
    string as stored, a JSON number in plain decimal notation (an int's digits, a float's
    shortest form — never an exponent)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, int):
        return str(value)
    return format(Decimal(repr(value)), "f")


def _outward(x: Fraction, up: bool) -> Any:
    """An interval end as stored: an int when integral, else rounded OUTWARD (``lo`` down,
    ``hi`` up) to ``DETAIL_FLOAT_DECIMALS`` places, so the stored interval still holds it."""
    if x.denominator == 1:
        return int(x)
    scale = 10 ** DETAIL_FLOAT_DECIMALS
    n = x * scale
    return float(Fraction(math.ceil(n) if up else math.floor(n), scale))


def _number_text(value: Any) -> str:
    """A JSON number (the model wrote one) as plain decimal text: an int's digits, a float's
    shortest form without an exponent (``value_text``)."""
    return value_text(value)


def _r(value: Optional[float]) -> Optional[float]:
    return None if value is None else round(float(value), DETAIL_FLOAT_DECIMALS)
