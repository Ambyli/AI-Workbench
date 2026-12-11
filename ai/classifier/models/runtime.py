"""ModelSpec — one entry ready to call: its request bodies (body, fast_body, prefill_body), limits,
capabilities (require_fast: the no-fast-block refusal) and its reasoning line (reasoning_line, which
prompt.frame._system_prompt appends); BODY_BUDGET_KIND.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlsplit

from common.jobs.limits import ConcurrencyLimit

from models._fast import FastConfig
from models.confidence import ConfidenceConfig

# A body kind that spends another kind's budget: a reasoned hits or label answer
# (call kind "answer", llm/answers.py) is a scoring call's size — reasoning
# plus a short JSON answer — so it uses max_tokens.score. It is NOT a score
# body: no confidence request (logprobs / n) rides on it. MaxTokens,
# models.yaml and GET /models max_tokens do not change.
BODY_BUDGET_KIND: dict[str, str] = {"answer": "score"}


@dataclass(eq=False)
class ModelSpec:
    """One loaded registry entry.

    ``_headers`` carries the resolved API key and is the ONLY place it lives;
    it is excluded from ``repr`` and never part of ``public()``.
    """

    id: str
    description: str
    url: str
    served_name: str
    vision: bool
    max_images_per_prompt: int
    reasoning: dict[str, Any]
    extra_body: dict[str, Any]
    json_mode: bool
    token_param: str
    max_tokens: dict[str, int]
    timeout_s: float
    max_concurrent: int
    text_char_budget: int
    api_key_env: Optional[str] = None
    api_key_header: str = "Authorization"
    available: bool = True
    unavailable_reason: Optional[str] = None
    # The parsed `confidence:` block (defaults = method stated). Read by
    # body() for score calls, by inference.measurement (what to extract) and by
    # confidence.assessment (the signals, the headline).
    confidence: ConfidenceConfig = field(default_factory=ConfidenceConfig)
    # The parsed `fast:` block, or None (fast / adaptive are then a 400 on
    # this entry). Read by fast_body(), inference.reading.call_readout (top_logprobs,
    # min_coverage, max_unseen_mass), llm.prompts (strip_markers) and
    # analysis.llm_eval (calibration, escalate_below).
    fast: Optional[FastConfig] = None
    _headers: dict[str, str] = field(default_factory=dict, repr=False)
    limit: ConcurrencyLimit = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.limit = ConcurrencyLimit(self.max_concurrent, name=f"llm:{self.id}")

    # ── What a request needs ──────────────────────────────────────────────
    def headers(self) -> dict[str, str]:
        """The request headers (the auth header when the entry has a key)."""
        return dict(self._headers)

    @property
    def authenticated(self) -> bool:
        return self.api_key_env is not None

    @property
    def reasoning_line(self) -> Optional[str]:
        """The system-prompt line a ``system_line`` model gets, else None."""
        if self.reasoning.get("style") == "system_line":
            return self.reasoning.get("value")
        return None

    def body(self, messages: list[dict], kind: str, *, reasoning: bool = True) -> dict[str, Any]:
        """A chat-completion request body for one call of ``kind``.

        Key order is model, messages, the token field, response_format, then
        the extras — the order the builders always produced, so a request is
        recognisable in a log. ``chat_template_kwargs`` is the extras' own
        merged with the reasoning variable (a clash was refused at load).

        A ``score`` call also carries what the entry's ``confidence.method``
        asks for (``ConfidenceConfig.score_body``: the logprobs request, or
        ``n`` plus the sampling extras), after ``extra_body`` so a sampling
        override wins for the score call alone. Box, select and describe
        bodies never change. An ``answer`` call (a reasoned hits or label answer)
        spends the ``score`` budget (``BODY_BUDGET_KIND``) and carries no
        confidence request — it is never measured.

        ``reasoning=False`` is the box loop's FAST ask and grid refine
        (``options.boxes.mode: "fast"``, ``llm.prompts.build_bbox_prompt(style=
        "fast")``): the same ``box`` body — key order, ``max_tokens.box``,
        ``response_format`` (the entry's ``json_mode``; the box probe showed it
        works with reasoning off) and the entry's ``extra_body`` — with
        reasoning turned off as :meth:`fast_body` turns it off:
        ``chat_template_kwargs`` is the entry's own WITHOUT its reasoning key,
        then ``fast.chat_template_kwargs`` merged LAST. No logprobs, no ``n``
        change, the entry's own sampling. The default (``True``) is the body
        every reasoned call always had, byte for byte.

        Raises:
            ValueError: ``reasoning=False`` on an entry with no ``fast:`` block,
                or for a ``kind`` other than ``box``.
        """
        if not reasoning:
            self.require_fast()
            if kind != "box":
                raise ValueError(
                    f"a body with reasoning off is the box loop's fast ask (kind 'box'), not {kind!r}"
                )
        out: dict[str, Any] = {
            "model": self.served_name,
            "messages": messages,
            self.token_param: int(self.max_tokens[BODY_BUDGET_KIND.get(kind, kind)]),
        }
        if self.json_mode:
            out["response_format"] = {"type": "json_object"}
        extra = {k: v for k, v in self.extra_body.items() if k != "chat_template_kwargs"}
        out.update(extra)
        if kind == "score":
            out.update(self.confidence.score_body())
        if reasoning:
            kwargs = dict(self.extra_body.get("chat_template_kwargs") or {})
            if self.reasoning.get("style") == "chat_template_kwargs":
                kwargs[self.reasoning["key"]] = self.reasoning["value"]
        else:
            kwargs = self._fast_template_kwargs()
        if kwargs:
            out["chat_template_kwargs"] = kwargs
        return out

    def fast_body(self, messages: list[dict], *, max_tokens: int = 1) -> dict[str, Any]:
        """A READOUT request body (``options.mode: "fast"``): one token, or
        — a label answer's number code, a hits count — ``max_tokens`` (the code's
        width + ``config.FAST_CODES_EXTRA_TOKENS``, ``llm.answers.ReadoutScheme``;
        a hits readout's ``llm.answers.HitsScheme.max_tokens``).

        Beside :meth:`body`, from the entry's ``fast:`` block:

          * the token field is set to ``max_tokens`` directly (default 1;
            ``MaxTokens`` refuses budgets under 16 — this is not a budget, it
            is the answer);
          * no ``response_format`` (the answer is one bare token, not JSON),
            no sampling ``n`` (an ``n`` in ``extra_body`` is dropped) and none
            of the ``confidence`` request keys;
          * the entry's ``extra_body`` (minus ``chat_template_kwargs`` and
            ``n``), then ``logprobs: true, top_logprobs: fast.top_logprobs``,
            then ``fast.extra_body`` (default ``{temperature: 0}``);
          * ``chat_template_kwargs`` = the entry's own, WITHOUT its reasoning
            key (``reasoning.key`` — a reasoning depth would turn thinking back
            on), then ``fast.chat_template_kwargs`` merged LAST (the switch
            that turns reasoning off, e.g. ``enable_thinking: false``).

        Key order is model, messages, the token field, the extras, logprobs,
        top_logprobs, the fast extras, chat_template_kwargs.

        Raises:
            ValueError: The entry has no ``fast:`` block, or ``max_tokens``
                is under 1.
        """
        self.require_fast()
        if isinstance(max_tokens, bool) or int(max_tokens) < 1:
            raise ValueError(f"a readout writes at least one token, got max_tokens {max_tokens!r}")
        out: dict[str, Any] = {
            "model": self.served_name,
            "messages": messages,
            self.token_param: int(max_tokens),
        }
        out.update({
            k: v for k, v in self.extra_body.items() if k not in ("chat_template_kwargs", "n")
        })
        out["logprobs"] = True
        out["top_logprobs"] = int(self.fast.top_logprobs)
        out.update(self.fast.extra_body)
        kwargs = self._fast_template_kwargs()
        if kwargs:
            out["chat_template_kwargs"] = kwargs
        return out

    def _fast_template_kwargs(self) -> dict[str, Any]:
        """``chat_template_kwargs`` with reasoning OFF — :meth:`fast_body`'s, and :meth:`body`'s
        for ``reasoning=False``: the entry's own WITHOUT its reasoning key, then
        ``fast.chat_template_kwargs`` merged last."""
        kwargs = dict(self.extra_body.get("chat_template_kwargs") or {})
        if self.reasoning.get("style") == "chat_template_kwargs":
            kwargs.pop(self.reasoning["key"], None)
        kwargs.update(self.fast.chat_template_kwargs)
        return kwargs

    def prefill_body(self, messages: list[dict], text: str, *, max_tokens: int) -> dict[str, Any]:
        """A hits readout's CONTINUATION body (``llm.client.call_hits_readout``): the same
        messages as its first readout plus a final assistant message ``text`` — the EXACT
        generated text of the open branch it resolves, lead included (``"[4"``, ``"12"``) — as
        :meth:`fast_body` builds it, with ``fast.prefill.extra_body`` (which makes the server
        continue that message) merged after the fast extras, before
        ``chat_template_kwargs``.

        Raises:
            ValueError: The entry has no ``fast.prefill`` block, or ``text`` is empty or starts
                with whitespace (the chat template trims message content, so such a prefix
                would condition the continuation on another context).
        """
        if self.fast is None or self.fast.prefill is None:
            raise ValueError(f"model {self.id!r} has no fast.prefill block in models.yaml")
        if not text or text[0].isspace():
            raise ValueError(f"a continuation's prefill must not be empty or start with whitespace: {text!r}")
        body = self.fast_body([*messages, {"role": "assistant", "content": text}], max_tokens=max_tokens)
        kwargs = body.pop("chat_template_kwargs", None)
        body.update(self.fast.prefill.extra_body)
        if kwargs is not None:
            body["chat_template_kwargs"] = kwargs
        return body

    # ── What it supports ──────────────────────────────────────────────────
    @property
    def supports_boxes(self) -> bool:
        return self.vision

    @property
    def supports_references(self) -> bool:
        return self.vision and self.max_images_per_prompt >= 2

    @property
    def supports_contrastive(self) -> bool:
        return self.vision and self.max_images_per_prompt >= 3

    @property
    def supports_fast(self) -> bool:
        """Whether ``options.mode: "fast"`` may run here (a ``fast:`` block)."""
        return self.fast is not None

    def require_fast(self, error: type[Exception] = ValueError) -> None:
        """Raise ``error`` ("model '<id>' has no fast block in models.yaml") when the entry has no
        ``fast:`` block — the check every fast body builder and readout makes first (a readout's
        failure is an ``LLMCallError``, a builder's a ``ValueError``)."""
        if self.fast is None:
            raise error(f"model {self.id!r} has no fast block in models.yaml")

    def public(self) -> dict[str, Any]:
        """The GET /models entry. Never a key value — only whether there is one.

        ``fast`` is null without a ``fast:`` block, else ``{top_logprobs,
        min_coverage, max_unseen_mass, alphabet, label_cap, calibrated: {rating, hits,
        label: {yesno, choice, levels}, value, verify} (booleans; value always false),
        escalate_below: {rating, hits, label: {…}, value} (0-100),
        prefill: null | {min_mass, max_calls, end_tokens}}`` — never the body extras."""
        parts = urlsplit(self.url)
        return {
            "id": self.id,
            "description": self.description,
            "served_name": self.served_name,
            "endpoint": {"scheme": parts.scheme, "host": parts.hostname, "port": parts.port},
            "authenticated": self.authenticated,
            "available": self.available,
            "unavailable_reason": self.unavailable_reason,
            "vision": self.vision,
            "max_images_per_prompt": self.max_images_per_prompt,
            "supports": {
                "boxes": self.supports_boxes,
                "references": self.supports_references,
                "contrastive_references": self.supports_contrastive,
                "text_only_scoring": not self.vision,
                "fast": self.supports_fast,
            },
            "reasoning": dict(self.reasoning),
            "text_char_budget": self.text_char_budget,
            "max_tokens": dict(self.max_tokens),
            "timeout_s": self.timeout_s,
            "max_concurrent": self.max_concurrent,
            "in_flight": self.limit.in_flight,
            # How detail.confidence is measured and whether the headline is
            # calibrated — not the points, not the request body.
            "confidence": {
                "method": self.confidence.method,
                "headline": self.confidence.headline,
                "calibrated": self.confidence.calibration is not None,
            },
            # The one-token readout (options.mode "fast" / "adaptive"): null =
            # not here.
            "fast": self.fast.public() if self.fast is not None else None,
        }

    def where(self) -> dict[str, Any]:
        """``{id, host, authenticated, available}`` — where a request to this
        entry goes (GET /models ``escalation``)."""
        return {
            "id": self.id,
            "host": urlsplit(self.url).hostname,
            "authenticated": self.authenticated,
            "available": self.available,
        }
