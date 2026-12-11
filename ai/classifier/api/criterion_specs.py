"""Every criterion type's result spec: ``specs()``, with the four declaring evaluators imported.

A type's ``detail`` shape is declared with ``@result_spec(ResultSpec(...))`` beside its
evaluator's ``evaluate`` and registered by type name in ``results.registry`` when that
evaluator module is imported; ``results.registry.spec_for`` reads only what was registered.
This module imports the four declaring evaluators (llm, text, detector, cv — a new type's module
is imported here once), so ``specs()`` always holds every type. ``GET /criterion-types``
(``api.introspection``) starts from it, and so does a test that reads a spec without running an
evaluator.

Its own module because ``api.criterion_options`` (GET /criterion-types' builder) is imported by
the evaluators (through ``api.schemas``): importing them there would close a cycle. Nothing
below ``api`` imports this module.
"""

from __future__ import annotations

# The modules that declare a type, imported for their @result_spec registration.
import analysis.llm_eval  # noqa: F401
import analysis.text_eval  # noqa: F401
import analysis.detector_eval  # noqa: F401
import analysis.cv_eval  # noqa: F401
from results import registry as results_registry
from results.specification import ResultSpec


def specs() -> dict[str, ResultSpec]:
    """Every registered type's spec (the declaring modules are imported above)."""
    return results_registry.registered()
