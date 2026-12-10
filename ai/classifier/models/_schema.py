"""The rest of an entry and the file: ModelEntry, RegistryFile, ReasoningConfig, MaxTokens, the id /
env-name grammars, TOKEN_KINDS.
"""

from __future__ import annotations

import re
from typing import Any, Literal, Optional
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator

from models._base import _RESERVED_BODY_KEYS, _Strict
from models._fast import FastConfig
from models.confidence import ConfidenceConfig

# The call kinds a budget is set per. "box" covers all three box-loop calls
# (ask, refine, verify) — they answer ~60 tokens of JSON each.
TOKEN_KINDS: tuple[str, ...] = ("score", "box", "select", "describe")

# chat_template_kwargs keys that set a reasoning depth (Muse Glimmer's, the
# qwen family's). A system_line model may not also send one of these.
_REASONING_KWARGS = frozenset({"reasoning_strength", "reasoning_effort"})

# A model id is a metrics label value and a URL-ish token in error messages.
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ReasoningConfig(_Strict):
    """How an entry's reasoning depth reaches the model."""

    style: Literal["chat_template_kwargs", "system_line", "none"] = "none"
    key: Optional[str] = Field(
        default=None, description="The chat_template_kwargs variable (chat_template_kwargs only)."
    )
    value: Optional[str] = Field(
        default=None,
        description="chat_template_kwargs: the variable's value. system_line: the whole line.",
    )

    @model_validator(mode="after")
    def _shape(self) -> "ReasoningConfig":
        if self.style == "chat_template_kwargs":
            if not self.key or not self.value:
                raise ValueError("style chat_template_kwargs needs both `key` and `value`")
        elif self.style == "system_line":
            if self.key is not None:
                raise ValueError("style system_line takes only `value` (the whole line), no `key`")
            if not self.value or not self.value.strip():
                raise ValueError("style system_line needs `value`: the line to append")
        elif self.key is not None or self.value is not None:
            raise ValueError("style none takes no `key` / `value`")
        return self


class MaxTokens(_Strict):
    """The completion budget per call kind."""

    score: int = Field(ge=16)
    box: int = Field(ge=16)
    select: int = Field(ge=16)
    describe: int = Field(ge=16)


class ModelEntry(_Strict):
    """One ``models:`` entry, as written in the file."""

    description: str = Field(min_length=1)
    url: str
    served_name: str = Field(min_length=1)
    api_key_env: Optional[str] = None
    api_key_header: str = Field(default="Authorization", min_length=1)
    vision: bool
    max_images_per_prompt: Optional[int] = Field(default=None, ge=0)
    reasoning: Optional[ReasoningConfig] = None
    extra_body: dict[str, Any] = Field(default_factory=dict)
    json_mode: bool = True
    token_param: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    max_tokens: MaxTokens
    timeout_s: float = Field(gt=0)
    max_concurrent: int = Field(ge=1)
    text_char_budget: int = Field(ge=0)
    confidence: ConfidenceConfig = Field(default_factory=ConfidenceConfig)
    fast: Optional[FastConfig] = None

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        parts = urlsplit(value.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(f"url must be a full http:// or https:// URL, got {value!r}")
        return value.strip()

    @field_validator("api_key_env")
    @classmethod
    def _env_name(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not _ENV_NAME_RE.match(value):
            raise ValueError(f"api_key_env must be an environment variable NAME, got {value!r}")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> "ModelEntry":
        if self.vision:
            if self.max_images_per_prompt is None:
                self.max_images_per_prompt = 1
            if self.max_images_per_prompt < 1:
                raise ValueError("a vision model takes at least one image per prompt")
        else:
            if self.max_images_per_prompt not in (None, 0):
                raise ValueError("a text-only model (vision: false) takes 0 images per prompt")
            self.max_images_per_prompt = 0
        reserved = sorted(_RESERVED_BODY_KEYS & set(self.extra_body))
        if reserved:
            raise ValueError(
                f"extra_body may not set {reserved} — model is served_name, the token "
                "field is token_param / max_tokens, response_format is json_mode"
            )
        kwargs = self.extra_body.get("chat_template_kwargs")
        if kwargs is not None and not isinstance(kwargs, dict):
            raise ValueError("extra_body.chat_template_kwargs must be a mapping")
        kwargs = kwargs or {}
        reasoning = self.reasoning or ReasoningConfig()
        if reasoning.style == "chat_template_kwargs" and reasoning.key in kwargs:
            raise ValueError(
                f"the reasoning key {reasoning.key!r} is set twice — in `reasoning` and in "
                "extra_body.chat_template_kwargs; keep it in `reasoning` only"
            )
        if reasoning.style == "system_line":
            clash = sorted(_REASONING_KWARGS & set(kwargs))
            if clash:
                raise ValueError(
                    f"reasoning style system_line together with chat_template_kwargs {clash}: "
                    "a model gets its reasoning depth one way, not both"
                )
        if self.confidence.slots > self.max_concurrent:
            raise ValueError(
                f"confidence.sampling.n {self.confidence.slots} via n_param holds "
                f"{self.confidence.slots} slots of max_concurrent {self.max_concurrent} per "
                "score call (n sequences on the server) — raise max_concurrent, lower n, "
                "or use via: repeat"
            )
        return self


class RegistryFile(_Strict):
    """The whole file."""

    default: str = Field(min_length=1)
    models: dict[str, ModelEntry] = Field(min_length=1)

    @field_validator("models")
    @classmethod
    def _ids(cls, models: dict[str, ModelEntry]) -> dict[str, ModelEntry]:
        bad = [m for m in models if not _ID_RE.match(m)]
        if bad:
            raise ValueError(
                f"model ids must be 1-64 of letters, digits, '.', '_', '-' (starting with a "
                f"letter or digit); got {bad}"
            )
        return models

    @model_validator(mode="after")
    def _known_default(self) -> "RegistryFile":
        if self.default not in self.models:
            raise ValueError(
                f"default {self.default!r} is not one of the models ({sorted(self.models)})"
            )
        return self
