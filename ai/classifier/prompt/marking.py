"""Text helpers: :func:`strip_markers` (a fast prompt's ``fast.strip_markers``).

Read by ``prompt.exemplar`` (a reference example's caption), ``llm.prompts`` (which
shows the stripped text) and ``llm.answers``
(``readout_scheme``, which reads the labels as shown). Imports nothing.
"""

from __future__ import annotations


def strip_markers(text: str, markers) -> str:
    """``text`` with every one of ``markers`` removed (a fast prompt's
    ``fast.strip_markers``: chat-template markers that would turn reasoning
    back on). Repeated until none is left, so a marker split around another
    (``<|think<|think_on|>_on|>``) cannot reassemble.

    Here so ``llm.prompts`` (which shows the stripped text) and
    ``llm.answers.readout_scheme`` (which reads the labels as shown) share
    it — ``llm.prompts`` imports ``llm.answers``, never the reverse."""
    if not text or not markers:
        return text
    previous = None
    while previous != text:
        previous = text
        for marker in markers:
            if marker:
                text = text.replace(marker, "")
    return text
