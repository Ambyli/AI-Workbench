"""The result-spec registry: register, @result_spec, spec_for (only what the decorators registered;
it loads nothing) and registered() (a copy of the registry). Loading every type's spec is
api.criterion_specs.specs().
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Optional

if TYPE_CHECKING:
    from results.specification import ResultSpec

# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------

_REGISTRY: dict[str, ResultSpec] = {}


def register(spec: ResultSpec) -> ResultSpec:
    """Register ``spec`` under its type. The same object twice is fine; a
    DIFFERENT spec for a type already registered is a bug."""
    existing = _REGISTRY.get(spec.type)
    if existing is not None and existing is not spec:
        raise ValueError(f"a result spec for {spec.type!r} is already registered")
    _REGISTRY[spec.type] = spec
    return spec


def result_spec(spec: ResultSpec) -> Callable[[Callable], Callable]:
    """Declare the ``detail`` shape an evaluator produces, beside it.

    Registers ``spec`` under ``spec.type`` and attaches it as ``fn.result_spec``;
    returns the function unchanged.
    """
    register(spec)

    def attach(fn: Callable) -> Callable:
        fn.result_spec = spec  # type: ignore[attr-defined]
        return fn

    return attach


def spec_for(method: Optional[str]) -> Optional[ResultSpec]:
    """The result spec for the path that answered (``Outcome.method``), as its evaluator
    registered it (``api.criterion_specs.specs()`` imports every evaluator)."""
    if not method:
        return None
    return _REGISTRY.get(method)


def registered() -> dict[str, ResultSpec]:
    """Every spec registered so far, by type (a copy) — what ``api.criterion_specs.specs()``
    returns once it has imported every evaluator."""
    return dict(_REGISTRY)
