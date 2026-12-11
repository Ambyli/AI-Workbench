"""LLMCallError, AnswerUnparsed,
ReadoutIncomplete (deliberately not a ValueError), ReadoutCapped.
"""

from __future__ import annotations

from typing import Optional


class LLMCallError(RuntimeError):
    """The scoring call could not produce an answer.

    Raised for an HTTP failure (the model is down, a 4xx/5xx), an unexpected
    response shape, or ``MAX_LLM_RETRIES`` unparseable answers. The message
    is caller-facing: it lands in the criterion's ``error`` field.
    """


class AnswerUnparsed(LLMCallError):
    """The ``MAX_LLM_RETRIES`` unparseable answers case of
    :class:`LLMCallError`, told apart by type. Its message quotes the start of
    the model's last answer."""


class ReadoutIncomplete(RuntimeError):
    """A one-token readout answered, but too little of its answer position's
    probability fell on the labels (``fast.min_coverage``) — or the response
    carried no token probabilities to read.

    NOT a ``ValueError`` on purpose: nothing may mistake it for a parse
    failure and retry (a retry gets the same logits). ``reason`` is
    ``coverage`` here, ``cap`` on :class:`ReadoutCapped`; ``readout`` is the
    ``common.logprobs.OptionReadout`` (None when there was nothing to read).
    ``summary`` is the message without its remedy, for a caller that words
    its own. ``service_summary`` is ``summary`` with no model-written text, for
    a record that leaves the box (the box loop's ``verify_error`` /
    ``verify_partial_error``): :func:`inference.reading.call_readout`'s coverage refusal
    leaves out the token its ``summary`` quotes; its other refusals quote none, so the
    two are equal. (:func:`llm.client.call_hits_readout`'s coverage refusals — never a box
    loop's — name their first token in both.)
    """

    reason = "coverage"

    def __init__(self, message: str, *, summary: Optional[str] = None, readout=None,
                 service_summary: Optional[str] = None):
        super().__init__(message)
        self.summary = summary or message
        self.service_summary = service_summary or self.summary
        self.readout = readout


class ReadoutCapped(ReadoutIncomplete):
    """The probability cap: labels missing from the returned top-k could hold
    ``fast.max_unseen_mass`` or more of the probability (the readout's
    ``unseen_bound`` estimate), so its answer is not known well enough to
    report."""

    reason = "cap"
