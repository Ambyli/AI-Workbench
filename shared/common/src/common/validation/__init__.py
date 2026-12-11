"""common.validation — a pydantic ``ValidationError`` as readable sentences.

Every FastAPI service in the repo answers a 400 from a pydantic error, and pydantic's own text
("1 validation error for X ... Value error, ...") is not what a caller should read. These turn
``exc.errors()`` into one ``<location>: <message>`` sentence per problem, joined with ``"; "``,
pydantic's ``"Value error, "`` prefix dropped:

    format_errors(exc, prefix="")   each location's segments joined with ".", a ``__root__``
                                    segment left out, ``prefix`` put in front (an error with
                                    no location reads ``prefix`` without its trailing ".", or
                                    the message alone when there is no prefix either)
    validation_message(exc)         ``format_errors(exc)`` — a request's 400 body
    format_errors_raw(exc)          every location segment as it is (``__root__`` kept), no
                                    prefix, the message ``str()``-ed — kept apart from
                                    ``format_errors`` because the two differ on those inputs

Stdlib only: pydantic is only a type here (the caller hands over the error). Used by
``classifier`` (its request and reference 400s, the model registry's load error).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pydantic import ValidationError

__all__ = ["format_errors", "format_errors_raw", "validation_message"]


def format_errors(exc: ValidationError, prefix: str = "") -> str:
    """A pydantic ValidationError as one readable sentence per problem."""
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()) if p != "__root__")
        where = f"{prefix}{loc}" if loc else prefix.rstrip(".")
        msg = err.get("msg", "invalid")
        # "Value error, x" → "x": the prefix is pydantic's, not ours.
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        parts.append(f"{where}: {msg}" if where else msg)
    return "; ".join(parts)


def validation_message(exc: ValidationError) -> str:
    """The 400 body for a request that failed ``AssessRequest`` validation."""
    return format_errors(exc)


def format_errors_raw(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()))
        msg = str(err.get("msg", "invalid"))
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts)
