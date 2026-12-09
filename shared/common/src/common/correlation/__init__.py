"""common.correlation — a request's correlation id across log lines.

    context    the request id: ``request_id_var`` (a ``ContextVar`` holding it, ``"-"`` outside a
               request) and ``RequestIDFilter`` (a ``logging.Filter`` that stamps it on every
               record as ``request_id``)

Stdlib only. A caller imports the module it means (``from common.correlation.context import
request_id_var``); the names are also exported here. Used by ``classifier`` (its log handler's
filter, the routes that queue a job, the queue worker that restores the id, the usage ledger; its
``CorrelationIDMiddleware`` sets the id per request).
"""

from .context import RequestIDFilter, request_id_var

__all__ = ["RequestIDFilter", "request_id_var"]
