"""Walk-up .env loader.

Use ``load_env()`` at the top of an entry-point module (before importing
anything that reads ``os.environ`` at import time) to populate the process
environment from the nearest ``.env`` file found by walking up from the
current working directory.

The walk-up behavior matters when a service lives several directories deep
in a monorepo — e.g. ``ai/roofix/scraper/app.py`` uses the repo-root ``.env``.

``env_flag(name, default)`` reads one boolean knob the same way everywhere:
``1`` / ``true`` / ``yes`` / ``on`` (any case, surrounding whitespace ignored)
is True, anything else False; ``default`` is the text used when the variable
is unset. Used by ``classifier`` (its ``config.py`` flags).

``env_int(name, default, *, minimum, maximum, empty_is_default)`` and
``env_float(...)`` read one numeric knob: ``int()`` / ``float()`` of its text
(``default`` when unset — and, with ``empty_is_default``, when set to the empty
string), raised to ``minimum`` then lowered to ``maximum`` when given. A value
``int()`` / ``float()`` refuses raises its ``ValueError``: read at import, a
malformed knob fails the service at startup instead of running on a guess.
Used by ``classifier`` (its ``config.py`` / ``*/settings.py`` numbers).
"""

from __future__ import annotations

import os
from typing import Optional


def load_env(path: Optional[str] = None) -> Optional[str]:
    """Load a .env file into ``os.environ``.

    Parameters
    ----------
    path : str | None
        Explicit path to a .env file. When None (default), walks up from the
        current working directory looking for a .env.

    Returns
    -------
    str | None
        The .env path that was loaded, or None if nothing was found / loaded.

    Notes
    -----
    Values already present in the environment are NOT overridden — .env is
    a fallback source, not an override. This matches the standard dotenv
    convention and lets operators use environment injection (docker-compose,
    CI, k8s secrets) to override the file.
    """
    try:
        from dotenv import find_dotenv, load_dotenv
    except ImportError:
        # python-dotenv not installed — silent no-op so the library remains
        # importable when the optional dep is missing.
        return None

    dotenv_path = path or find_dotenv(usecwd=True)
    if not dotenv_path:
        return None
    load_dotenv(dotenv_path, override=False)
    return dotenv_path


def env_flag(name: str, default: str) -> bool:
    """A boolean environment knob: 1 / true / yes / on (any case) is True."""
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


def env_int(name: str, default: int, *, minimum: Optional[int] = None,
            maximum: Optional[int] = None, empty_is_default: bool = False) -> int:
    """An integer environment knob: ``int()`` of its text (``default`` when unset; with
    ``empty_is_default``, also when set to ``""``), then ``max(minimum, value)`` and
    ``min(maximum, value)`` when given.

    Raises:
        ValueError: ``int()`` refuses the text (an empty one included, unless
            ``empty_is_default``) — at import, the service fails at startup.
    """
    raw = os.environ.get(name)
    if raw is None or (empty_is_default and raw == ""):
        raw = default
    value = int(raw)
    if minimum is not None:
        value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


def env_float(name: str, default: float, *, minimum: Optional[float] = None,
              maximum: Optional[float] = None) -> float:
    """A float environment knob: ``float()`` of its text (of ``default`` when unset, so an int
    default reads as a float), then ``max(minimum, value)`` and ``min(maximum, value)`` when given
    (in that order: a NaN lands on ``minimum`` when one is given, else on ``maximum``; with
    neither it stays NaN).

    Raises:
        ValueError: ``float()`` refuses the text — at import, the service fails at startup.
    """
    raw = os.environ.get(name)
    value = float(default if raw is None else raw)
    if minimum is not None:
        value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value
