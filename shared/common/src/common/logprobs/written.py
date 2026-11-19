"""Reading a WRITTEN answer's tokens: what the model wrote, and each token's probability.

The implementation behind ``common.logprobs.written_tokens`` (the package docstring is
the guide). A greedy answer that is written out rather than read off one position — a
short list of numbers such as ``12, 13`` — is the tokens the model generated, in order.
An OpenAI-compatible server asked for ``logprobs: true`` returns one entry per generated
token: its text (``token``), its log-probability (``logprob``) and, when asked, the
alternatives (``top_logprobs``) and the raw ``bytes``. This reader keeps what the step
itself produced: each generated token's text and ``exp(logprob)``, in order — the end
token too where the server lists it (vLLM lists ``<|im_end|>`` when generation stops on
it).

It computes nothing from them: no product, no mean, no aggregate. A product of the
probabilities says how sure the model was of the whole answer but throws away WHICH
token was unsure, and it cannot be undone; a caller that wants one computes it from what
this returns.

Never raises. A stream that is not a list, an entry that is not a mapping, a token that
is not a string, or a logprob that is not a finite number at most 0 is ``None`` — a
garbled stream is not this step's data (a positive value within ``1e-6`` of 0 is float
noise and reads as 0, probability 1). An empty list is ``[]``: the server listed no
token. Stdlib only.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Optional


def _probability(value: Any) -> Optional[float]:
    """``exp(logprob)``, or None when ``value`` is not a usable log-probability (a JSON
    integer too large for a float included)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    if not math.isfinite(value) or value > 1e-6:
        return None
    return math.exp(min(0.0, value))


def written_tokens(entries: Any) -> Optional[list[tuple[str, float]]]:
    """Each generated token and its probability, in the order written.

    Args:
        entries: The stream's per-token entries — the list at the provider's logprobs
                 path (``resolve_path(data, "choices.0.logprobs.content")``); each a
                 mapping with ``token`` (str) and ``logprob`` (a number ≤ 0). Other keys
                 (``bytes``, ``top_logprobs``) are ignored.

    Returns:
        ``[(token, p), ...]`` — ``p = exp(logprob)`` — one per entry, the end token
        included where the server listed one; ``[]`` for an empty list; None for a stream
        that is not a list or holds a garbled entry (not a mapping, a non-string token, a
        logprob that is not a finite number ≤ 0).
    """
    if not isinstance(entries, list):
        return None
    out: list[tuple[str, float]] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            return None
        token = entry.get("token")
        if not isinstance(token, str):
            return None
        p = _probability(entry.get("logprob"))
        if p is None:
            return None
        out.append((token, p))
    return out
