"""What a call is sent of the document text: the text layer cut to the model's budget (_budgeted,
_Sent, _text_sent).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from models.runtime import ModelSpec
from service.log import logger


def _budgeted(text: str, budget: int) -> tuple[str, bool]:
    """The text truncated to the model's ``text_char_budget``, and whether it was."""
    if budget and len(text) > budget:
        logger.info("_budgeted: truncating %d chars to the %d-char budget", len(text), budget)
        return text[:budget], True
    return text, False


@dataclass
class _Sent:
    """The call whose answer a unit reports: its model, and what it was sent
    (``detail.model`` / ``image_sent`` / ``text_sent``)."""

    spec: ModelSpec
    image_sent: bool
    text_sent: dict


def _text_sent(text: str, truncated: bool, spec: ModelSpec, layer: Any) -> dict:
    """``detail.text_sent`` for a call that was sent ``text`` under ``spec``'s
    budget."""
    return {
        "chars": len(text),
        "truncated": truncated,
        "budget": spec.text_char_budget,
        "source": layer.source,
    }
