"""A Postgres DSN from its parts: :func:`build_dsn`.

Every Postgres-backed service builds one from its ``*_DB_HOST`` / ``_PORT`` / ``_USER`` /
``_PASSWORD`` / ``_NAME``; quoting the credentials is the part that is easy to get wrong (a
password with ``@``, ``:`` or ``/`` in it breaks an unquoted DSN). What to do without a host is
the caller's (the classifier then has no DSN at all). Stdlib only.
"""

from __future__ import annotations

from urllib.parse import quote


def build_dsn(host: str, port: int, user: str, password: str, name: str) -> str:
    """``postgresql://user:password@host:port/name`` with the user, password
    and database name percent-quoted (``safe=""``), so no character in a
    credential can be read as DSN punctuation."""
    auth = quote(user, safe="")
    if password:
        auth += ":" + quote(password, safe="")
    return f"postgresql://{auth}@{host}:{int(port)}/{quote(name, safe='')}"
