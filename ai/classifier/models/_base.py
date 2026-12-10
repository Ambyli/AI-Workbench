"""The strict base model of the YAML, the request-body keys the body builders own (refused in
extra_body) and refuse_reserved (every block's reserved-key refusal).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from models.settings import FAST_PREFILL_DEFAULT_BODY

# The body keys that make the server continue a prefilled final assistant
# message (models.settings.FAST_PREFILL_DEFAULT_BODY): only fast.prefill.extra_body sets
# them — an extra_body that did would turn every request into a continuation.
_PREFILL_KEYS = frozenset(FAST_PREFILL_DEFAULT_BODY)

# Body keys the prompt builders own. extra_body may not set them: a silent
# override of the model name or the token budget is exactly the kind of drift
# a validated file is for.
_RESERVED_BODY_KEYS = frozenset({
    "model", "messages", "max_tokens", "max_completion_tokens", "response_format",
}) | _PREFILL_KEYS


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def refuse_reserved(where: str, body: Any, reserved: frozenset[str], why: str) -> None:
    """Refuse a body that sets a ``reserved`` key: ``ValueError("<where> may not set [<keys>] —
    <why>")``, the keys sorted — every block's reserved-key check (extra_body, the confidence
    request / extras, fast.extra_body, fast.prefill.extra_body)."""
    clash = sorted(reserved & set(body))
    if clash:
        raise ValueError(f"{where} may not set {clash} — {why}")


# Body keys a confidence block may not set on top of the reserved ones: the
# merged chat_template_kwargs (reasoning lives there), streaming (the client
# reads one JSON body), and `n` (only sampling sets it, from `sampling.n`).
_CONFIDENCE_RESERVED = _RESERVED_BODY_KEYS | {"chat_template_kwargs", "stream", "n"}

# Body keys fast.extra_body may not set: the confidence block's reserved keys
# (model / messages / the token field / response_format / chat_template_kwargs
# — its own field below — stream / n, the two prefill keys) plus the two a
# readout owns.
_FAST_RESERVED = _CONFIDENCE_RESERVED | {"logprobs", "top_logprobs"}
