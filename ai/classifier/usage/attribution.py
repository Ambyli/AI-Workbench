"""The call-attribution context vars (job_id_var, job_type_var, unit_var) and unit_scope."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Optional

job_id_var: ContextVar[Optional[str]] = ContextVar("classifier_llm_job_id", default=None)
job_type_var: ContextVar[Optional[str]] = ContextVar("classifier_llm_job_type", default=None)
# {"criterion": str | None, "item": int | None, "document": int | None}
unit_var: ContextVar[Optional[dict[str, Any]]] = ContextVar("classifier_llm_unit", default=None)


@contextmanager
def unit_scope(
    *,
    criterion: Optional[str] = None,
    item: Optional[int] = None,
    document: Optional[int] = None,
) -> Iterator[None]:
    """Attribute every model call inside the block to this unit.

    The whole unit is set, not merged into an outer one, so a caller says
    everything it knows: ``run_item`` sets item + document (its selection
    call has no criterion), ``_evaluate`` sets all three. Reset on exit, so
    nothing leaks into whatever the task runs next.
    """
    token = unit_var.set({"criterion": criterion, "item": item, "document": document})
    try:
        yield
    finally:
        unit_var.reset(token)
