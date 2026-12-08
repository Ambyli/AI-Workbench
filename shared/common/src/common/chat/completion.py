"""common.chat.completion — reading an OpenAI-compatible chat completion response.

What a model client does with the JSON body a ``/v1/chat/completions`` server answered, written
once:

    count(value)                  a non-negative int token count, or None for anything else
    usage_counts(data)            ``{prompt, cached, completion, reasoning}`` from the body's
                                  ``usage`` (vLLM's ``*_tokens_details`` included), None for
                                  each one missing; never raises
    parse_content(data, index=0)  the JSON object in choice ``index``'s ``message.content`` —
                                  the whole content, else the first ``{...}`` in it (a model
                                  that wraps its JSON in markdown fences); ``KeyError`` /
                                  ``IndexError`` when the body is not a chat completion,
                                  ``ValueError`` when there is no JSON object
    drop_logprobs(data)           forget every choice's ``logprobs`` once read (tens of KB)
    refused_top_logprobs(exc)     whether an HTTP error is the server refusing the logprobs
                                  request (a 4xx whose body mentions ``logprobs`` — vLLM's 400
                                  for a ``top_logprobs`` over its ``--max-logprobs``)

Stdlib only: ``refused_top_logprobs`` reads an httpx error's ``response`` by attribute, so httpx
is only a type here. Used by ``classifier`` (its model client and its ``llm_calls`` usage rows).
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    import httpx

__all__ = ["count", "drop_logprobs", "parse_content", "refused_top_logprobs", "usage_counts"]


def count(value: Any) -> Optional[int]:
    """A non-negative int token count, or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if value >= 0 else None


def usage_counts(data) -> dict[str, int | None]:
    """Token counts from a completion's ``usage``; None for each one missing.

    An OpenAI-compatible server reports ``prompt_tokens`` and
    ``completion_tokens`` always; vLLM adds
    ``completion_tokens_details.reasoning_tokens`` when a reasoning parser is
    on, and ``prompt_tokens_details.cached_tokens`` only with
    ``--enable-prompt-tokens-details``. Never raises: a response with no or
    odd ``usage`` simply reports nothing.
    """
    usage = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(usage, dict):
        usage = {}
    prompt_details = usage.get("prompt_tokens_details")
    completion_details = usage.get("completion_tokens_details")
    return {
        "prompt": count(usage.get("prompt_tokens")),
        "cached": count(
            prompt_details.get("cached_tokens") if isinstance(prompt_details, dict) else None
        ),
        "completion": count(usage.get("completion_tokens")),
        "reasoning": count(
            completion_details.get("reasoning_tokens")
            if isinstance(completion_details, dict) else None
        ),
    }


def parse_content(data: dict, index: int = 0) -> dict:
    """The JSON object in a completion's ``content`` (choice ``index``; a
    sampling call with ``n`` has several).

    With a reasoning parser the model's thinking lands in
    ``reasoning_content``; ``content`` is the answer and can be None if the
    budget ran out mid-reasoning — treated as a parse failure so the retry
    fires. The regex fallback survives a model that wraps its JSON in
    markdown fences despite ``json_object`` mode.

    Raises:
        KeyError / IndexError: The response is not a chat completion.
        ValueError: No JSON object in the content.
    """
    content = data["choices"][index]["message"].get("content") or ""
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", content)
        if not match:
            raise ValueError(f"no JSON in response: {content[:200]}")
        parsed = json.loads(match.group())
    if not isinstance(parsed, dict):
        raise ValueError(f"expected a JSON object, got {type(parsed).__name__}")
    return parsed


def drop_logprobs(data: dict) -> None:
    """Forget a response's logprob payload (tens of KB with reasoning) once it
    has been read. ``llm.usage.record_call`` already stored only ``usage`` and
    ``finish_reason``; nothing else keeps the body."""
    choices = data.get("choices") if isinstance(data, dict) else None
    for choice in choices if isinstance(choices, list) else []:
        if isinstance(choice, dict):
            choice.pop("logprobs", None)


def refused_top_logprobs(exc: httpx.HTTPError) -> bool:
    """Whether an HTTP error is the server refusing the logprobs request: a
    4xx whose body mentions ``logprobs`` (vLLM's 400 for a ``top_logprobs``
    over its ``--max-logprobs``)."""
    response = getattr(exc, "response", None)
    if response is None or not 400 <= response.status_code < 500:
        return False
    try:
        text = response.text
    except Exception:  # noqa: BLE001 — an unreadable body is not this case
        return False
    return "logprobs" in (text or "").lower()
