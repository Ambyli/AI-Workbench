"""Loading and holding the registry: parse_registry / load_registry (the load checks), Registry
(resolve, fast_ids, escalation, …), get_registry / use_registry, startup_check, DEFAULT_PATH, the
default entry (spec_or_default), which entry a unit runs on (model_for), a request's model-id field
(model_id_field) and check_model_id (known AND available); the plain-http key check asks
common.net.locality.dotted_host.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping, Optional
from urllib.parse import urlsplit

import yaml
from common import validation
from common.net.locality import dotted_host
from pydantic import Field, ValidationError

from models._schema import ModelEntry, ReasoningConfig, RegistryFile
from models.runtime import ModelSpec
from models.settings import ESCALATION_MODEL_ENV
from service.log import logger

# The checked-in registry. The container bind-mounts the box's copy over this
# exact path (/app/ai/classifier/models.yaml), so code, tests and the
# container all read "the file next to the package".
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "models.yaml"


class RegistryError(RuntimeError):
    """``models.yaml`` cannot be served — the container must not start."""


class Registry:
    """The loaded entries, by id, the default and the escalation model.

    ``escalation`` (``escalation_id``) is the ONE entry an ``options.mode:
    "adaptive"`` criterion escalates to — ``CLASSIFIER_ESCALATION_MODEL``
    (``models.settings.ESCALATION_MODEL_ENV``), read by :func:`parse_registry`; None
    here means the default. It is the same ``ModelSpec`` as its entry, so it
    shares that entry's ``ConcurrencyLimit`` (and ``database.connection.pool_max`` does not
    change). It may be unavailable (its key unset): adaptive is then a 400 at
    submit (``api.schemas.check_model_rules``)."""

    def __init__(
        self,
        models: dict[str, ModelSpec],
        default: str,
        *,
        path: Optional[Path] = None,
        escalation: Optional[str] = None,
    ):
        self.models = dict(models)
        self.default_id = default
        self.path = path
        self.escalation_id = escalation or default

    @property
    def default(self) -> ModelSpec:
        return self.models[self.default_id]

    @property
    def escalation(self) -> ModelSpec:
        """The entry an adaptive criterion escalates to (the default when
        ``CLASSIFIER_ESCALATION_MODEL`` is unset)."""
        return self.models[self.escalation_id]

    def ids(self) -> list[str]:
        return list(self.models)

    def get(self, model_id: str) -> ModelSpec:
        """The entry; KeyError for an unknown id."""
        return self.models[model_id]

    def resolve(self, model_id: Optional[str]) -> ModelSpec:
        """``model_id``'s entry, or the default for None.

        An id that is no longer in the registry (the file changed between a
        job's submit and its run) falls back to nothing: KeyError, which the
        caller's unit turns into ``status: "error"``.
        """
        if model_id is None:
            return self.default
        try:
            return self.models[model_id]
        except KeyError:
            raise KeyError(
                f"model {model_id!r} is not in the registry any more "
                f"(models: {self.ids()})"
            ) from None

    def check_selectable(self, model_id: str) -> ModelSpec:
        """The entry a request may select. Raises ValueError (a 400) for an
        unknown or unavailable id, naming the valid ones."""
        spec = self.models.get(model_id)
        if spec is None:
            raise ValueError(
                f"unknown model {model_id!r}; valid models: {self.ids()} (GET /models)"
            )
        if not spec.available:
            raise ValueError(f"model {model_id!r} is unavailable: {spec.unavailable_reason}")
        return spec

    def fast_ids(self) -> list[str]:
        """The ids ``options.mode: "fast"`` (and the readout of ``"adaptive"``)
        may run on: entries with a ``fast:`` block that are available, in file
        order."""
        return [mid for mid, spec in self.models.items() if spec.supports_fast and spec.available]

    def box_fast_ids(self) -> list[str]:
        """The ids ``options.boxes.mode: "fast"`` (the box loop with reasoning off) may run
        on: entries with a ``fast:`` block AND vision (the loop asks about images), that
        are available, in file order — the ones ``config.BOX_MODE_NO_FAST_BLOCK`` names and
        GET /criterion-types ``box_loop.mode.fast_models`` lists."""
        return [mid for mid, spec in self.models.items()
                if spec.supports_fast and spec.supports_boxes and spec.available]

    def prefill_ids(self) -> list[str]:
        """The ids a hits readout may write the number out on (``fast.prefill``), available,
        in file order — the ones ``config.HITS_NEEDS_PREFILL`` names."""
        return [mid for mid, spec in self.models.items()
                if spec.fast is not None and spec.fast.prefill is not None and spec.available]

    def total_concurrency(self) -> int:
        """Σ max_concurrent — every request slot the registry can hold at once.
        The escalation model is one of the entries, counted once."""
        return sum(spec.max_concurrent for spec in self.models.values())

    def public(self) -> dict[str, Any]:
        """The GET /models payload: ``{default, escalation: {id, host,
        authenticated, available}, models: [...]}`` — ``escalation`` says
        where an adaptive criterion may send its pages."""
        return {
            "default": self.default_id,
            "escalation": self.escalation.where(),
            "models": [spec.public() for spec in self.models.values()],
        }


def _build(model_id: str, entry: ModelEntry, env: Mapping[str, str]) -> ModelSpec:
    reasoning = (entry.reasoning or ReasoningConfig()).model_dump(exclude_none=True)
    looks_muse = "muse" in model_id.lower() or "muse" in entry.served_name.lower()
    if reasoning.get("style") == "system_line" and looks_muse:
        raise RegistryError(
            f"models.yaml: {model_id}: reasoning style system_line on Muse Glimmer — its "
            "chat template reads `reasoning_strength`, and a reasoning line in the system "
            "prompt overrides that variable. Use {style: chat_template_kwargs, key: "
            "reasoning_strength, value: <low|medium|high|xhigh>}"
        )
    headers: dict[str, str] = {}
    available, reason = True, None
    if entry.api_key_env is not None:
        host = urlsplit(entry.url).hostname or ""
        if urlsplit(entry.url).scheme == "http" and dotted_host(host):
            raise RegistryError(
                f"models.yaml: {model_id}: api_key_env {entry.api_key_env} on plain "
                f"http:// to {host!r} would send the key in clear text — use https, or a "
                "service name on ai_shared"
            )
        key = (env.get(entry.api_key_env) or "").strip()
        if not key:
            available = False
            reason = (
                f"its API key variable {entry.api_key_env} is not set in the container "
                f"environment (list it in docker-compose.classifier.yml as "
                f"`- {entry.api_key_env}=${{{entry.api_key_env}:-}}` and set it in .env)"
            )
        elif entry.api_key_header.lower() == "authorization":
            headers[entry.api_key_header] = f"Bearer {key}"
        else:
            headers[entry.api_key_header] = key
    return ModelSpec(
        id=model_id,
        description=" ".join(entry.description.split()),
        url=entry.url,
        served_name=entry.served_name,
        vision=entry.vision,
        max_images_per_prompt=int(entry.max_images_per_prompt or 0),
        reasoning=reasoning,
        extra_body=dict(entry.extra_body),
        json_mode=entry.json_mode,
        token_param=entry.token_param,
        max_tokens=entry.max_tokens.model_dump(),
        timeout_s=float(entry.timeout_s),
        max_concurrent=int(entry.max_concurrent),
        text_char_budget=int(entry.text_char_budget),
        api_key_env=entry.api_key_env,
        api_key_header=entry.api_key_header,
        available=available,
        unavailable_reason=reason,
        confidence=entry.confidence,
        fast=entry.fast,
        _headers=headers,
    )


def parse_registry(
    data: Any, *, env: Optional[Mapping[str, str]] = None, path: Optional[Path] = None
) -> Registry:
    """A parsed YAML document → ``Registry``. Raises ``RegistryError``.

    ``env`` (default ``os.environ``) gives each entry's API key and
    ``CLASSIFIER_ESCALATION_MODEL`` (``models.settings.ESCALATION_MODEL_ENV``): the
    entry adaptive criteria escalate to — unset or empty is the default; an
    id that is not an entry is a ``RegistryError``. Every check here is on
    STATIC facts — the file and the env mapping: nothing resolves a host or
    opens a connection (the image build and the offline test registries
    call this, and a DNS lookup would fail them whenever the target is
    down). An unavailable escalation entry loads; ``startup_check`` warns."""
    env = os.environ if env is None else env
    where = str(path) if path else "models.yaml"
    try:
        parsed = RegistryFile.model_validate(data)
    except ValidationError as exc:
        raise RegistryError(
            f"{where} is not a valid model registry: {validation.format_errors_raw(exc)}"
        ) from None
    specs = {mid: _build(mid, entry, env) for mid, entry in parsed.models.items()}
    escalation = (env.get(ESCALATION_MODEL_ENV) or "").strip() or None
    if escalation is not None and escalation not in specs:
        raise RegistryError(
            f"{ESCALATION_MODEL_ENV}={escalation!r} names no entry in {where} (models: "
            f"{list(specs)}) — set it to one of them, or leave it empty for the default "
            f"{parsed.default!r}"
        )
    registry = Registry(specs, parsed.default, path=path, escalation=escalation)
    if not registry.default.available:
        raise RegistryError(
            f"{where}: the default model {parsed.default!r} is unavailable — "
            f"{registry.default.unavailable_reason}; every request without a `model` "
            "would fail"
        )
    return registry


def load_registry(
    path: Optional[Path | str] = None, *, env: Optional[Mapping[str, str]] = None
) -> Registry:
    """Read and validate ``path`` (default: ``DEFAULT_PATH``). Raises ``RegistryError``."""
    path = Path(path) if path is not None else DEFAULT_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RegistryError(f"cannot read the model registry {path}: {exc}") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise RegistryError(f"{path} is not valid YAML: {exc}") from None
    return parse_registry(data, env=env, path=path)


_registry: Optional[Registry] = None


def get_registry() -> Registry:
    """The process-wide registry, loaded from ``DEFAULT_PATH`` on first use."""
    global _registry
    if _registry is None:
        _registry = load_registry()
    return _registry


def use_registry(registry: Optional[Registry]) -> Optional[Registry]:
    """Swap the process-wide registry (tests); returns the previous one.
    ``None`` makes the next ``get_registry()`` reload the file."""
    global _registry
    previous, _registry = _registry, registry
    return previous


def startup_check() -> Registry:
    """Load the registry (raising ``RegistryError`` for a bad file or an
    unknown ``CLASSIFIER_ESCALATION_MODEL``), log what loaded — the default
    marked ``[default]``, the escalation model ``[escalation]`` — and warn when
    the escalation model is unavailable (adaptive criteria are then refused at
    submit)."""
    registry = get_registry()
    for spec in registry.models.values():
        logger.info(
            "models: %s%s%s → %s (%s) vision=%s images=%d concurrent=%d timeout=%gs "
            "confidence=%s/%s fast=%s%s",
            spec.id, " [default]" if spec.id == registry.default_id else "",
            " [escalation]" if spec.id == registry.escalation_id else "",
            urlsplit(spec.url).hostname, spec.served_name, spec.vision,
            spec.max_images_per_prompt, spec.max_concurrent, spec.timeout_s,
            spec.confidence.method, spec.confidence.headline,
            f"top{spec.fast.top_logprobs}" if spec.fast is not None else "no",
            "" if spec.available else f" UNAVAILABLE: {spec.unavailable_reason}",
        )
    escalation = registry.escalation
    if not escalation.available:
        logger.warning(
            "models: the escalation model %s [escalation] (%s) is unavailable — %s; "
            "options.mode 'adaptive' is refused at submit until it is available or %s "
            "names another entry",
            escalation.id, ESCALATION_MODEL_ENV, escalation.unavailable_reason,
            ESCALATION_MODEL_ENV,
        )
    return registry


def model_for(option_model: Optional[str], job_model: Optional[str]) -> ModelSpec:
    """The registry entry a unit runs on: its criterion's ``options.model``, else the job's
    model, else the registry default — the one precedence rule the evaluator
    (``analysis.llm_eval``) and the submit-side checks (``api.schemas``, ``api.assess``) share.
    An id no longer in the registry is ``Registry.resolve``'s KeyError."""
    return get_registry().resolve(option_model or job_model)


def spec_or_default(model: Optional[ModelSpec]) -> ModelSpec:
    """``model``, or the registry default when None — the registry read at call time, so
    ``use_registry`` (tests) reaches every caller."""
    return model if model is not None else get_registry().default


def model_id_field(description: str, **kwargs: Any) -> Any:
    """A request's ``model`` field: a registry id of 1 to 64 characters, ``description`` and the
    field's other keywords (``default=None`` where it has one). Known AND available is
    :func:`check_model_id`'s, which each model's validator runs."""
    return Field(min_length=1, max_length=64, description=description, **kwargs)


def check_model_id(value: Optional[str]) -> Optional[str]:
    """A model id a request may select (known AND available), or ValueError —
    the one check every `model` field runs, so the messages agree."""
    if value is not None:
        get_registry().check_selectable(value)
    return value
