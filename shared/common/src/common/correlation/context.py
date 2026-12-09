"""The correlation id a request's log lines carry: :data:`request_id_var` and
:class:`RequestIDFilter`.

A service's middleware gives every inbound request a short id and sets it in
:data:`request_id_var`, a per-task ``ContextVar``, so any async code running within that request
reads it without it being threaded through function arguments (and a queue worker can restore a
job's). :class:`RequestIDFilter`, attached to the log handler at startup, injects it into every log
record as ``request_id``, so all log lines for a request share it.

Stdlib only.
"""

import logging
from contextvars import ContextVar

# asyncio-safe context variable — each concurrent request gets its own value.
# Default "-" is used for log lines emitted outside a request context
# (e.g. startup/shutdown messages).
request_id_var: ContextVar[str] = ContextVar("request_id", default="-")


class RequestIDFilter(logging.Filter):
    """Inject the current request ID into every log record as request_id.

    A log format that references %(request_id)s needs it: without this
    filter the attribute would not exist and logging would raise a KeyError.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get("-")
        return True
