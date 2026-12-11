"""A ``TIMESTAMPTZ`` both ways, as an asyncpg store reads and writes it: :func:`iso_utc` and
:func:`utc_datetime`.

asyncpg hands a ``TIMESTAMPTZ`` back as an aware ``datetime`` and wants one as a parameter; a
service's API speaks ISO 8601 strings. One format for every store: UTC with microseconds and
``+00:00`` — ``common.jobs.progress.now_iso``'s. Stdlib only.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional


def iso_utc(value: Any) -> Optional[str]:
    """A ``TIMESTAMPTZ`` as asyncpg returns it → ``common.jobs.progress.now_iso``'s format: ISO
    8601 in UTC with microseconds. A naive datetime is read as UTC, ``None`` stays ``None`` and
    anything that is not a datetime is ``str()``-ed."""
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds")
    return str(value)


def utc_datetime(value: Any) -> Optional[datetime]:
    """An ISO-8601 string (or a datetime) → an aware UTC datetime for a
    ``TIMESTAMPTZ`` parameter; a naive value is read as UTC. ``None`` passes
    through.

    Raises:
        ValueError: Not an ISO-8601 date or datetime.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
