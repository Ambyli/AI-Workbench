"""A submitted document's bytes: base64, url (validate_url through common.net,
SSRF guard) or text.
"""

from __future__ import annotations

import base64

from common import net
from common.net import BlockedURLError, FetchError
from common.net import validate_url as _validate_url
from fastapi import HTTPException

from documents.settings import BLOCKED_NETWORKS, FETCH_TIMEOUT, FETCH_USER_AGENT
from service.log import logger
from service.settings import HTTP_CONNECT_TIMEOUT


def validate_url(url: str) -> None:
    """Raise HTTP 400 if the URL targets a private or internal network address.

    Args:
        url: The URL string supplied by the caller.

    Raises:
        HTTPException(400): If the URL scheme is invalid, the hostname cannot
            be resolved, or a resolved IP is in a blocked network.
    """
    logger.debug("validate_url: checking url=%s", url[:120])
    try:
        _validate_url(url, BLOCKED_NETWORKS)
    except BlockedURLError as exc:
        logger.warning("validate_url: refused url=%s: %s", url[:120], exc)
        raise HTTPException(status_code=400, detail=str(exc))
    logger.debug("validate_url: url passed SSRF check")


async def load_input_bytes(data: str, type_: str) -> bytes:
    """The raw document bytes for a base64 string, a remote URL, or inline text.

    For URL inputs: ``common.net.fetch_url`` performs the SSRF check before
    fetching, refuses redirects (a 3xx could point past the check), and the
    request carries a descriptive User-Agent (``documents.settings.FETCH_USER_AGENT``) to
    avoid 403 responses from servers that block default request libraries.
    No size cap — the item cap and the payload store bound what a document
    can cost — and the same FETCH_TIMEOUT / HTTP_CONNECT_TIMEOUT
    per-operation timeouts as always.

    Args:
        data:  Base64 string, URL string, or the document text itself.
        type_: "base64", "url", or "text" (encoded as UTF-8 — a .txt).

    Returns:
        Raw file bytes (format is determined later, from the bytes themselves).

    Raises:
        HTTPException(400): Invalid base64 data or SSRF-blocked URL.
        HTTPException(502): HTTP error, redirect, or transport failure while
            fetching the URL.
    """
    data_repr = data[:80] if type_ == "url" else f"base64[{len(data)} chars]"
    logger.debug("load_input_bytes: type=%s data=%s", type_, data_repr)

    if type_ == "text":
        raw = data.encode("utf-8")
    elif type_ == "base64":
        # Decode the base64 payload directly — no network call needed
        try:
            raw = base64.b64decode(data)
        except Exception as exc:
            logger.error("load_input_bytes: invalid base64 data: %s", exc)
            raise HTTPException(status_code=400, detail=f"Invalid base64 data: {exc}")
    else:
        # fetch_url runs the SSRF check before it requests anything; the
        # explicit call first keeps the refusal's log line and 400 identical
        # to every other URL input in this service.
        validate_url(data)
        try:
            raw = await net.fetch_url(
                data,
                timeout=FETCH_TIMEOUT,
                connect_timeout=HTTP_CONNECT_TIMEOUT,
                blocked_networks=BLOCKED_NETWORKS,
                headers={"User-Agent": FETCH_USER_AGENT},
            )
            logger.debug("load_input_bytes: fetched %d bytes from URL", len(raw))
        except BlockedURLError as exc:
            # Resolved differently the second time — refuse, like the first.
            raise HTTPException(status_code=400, detail=str(exc))
        except FetchError as exc:
            logger.error(
                "load_input_bytes: failed to fetch URL '%s': %s", data[:80], exc
            )
            raise HTTPException(
                status_code=502, detail=f"Failed to fetch document URL: {exc}"
            )

    if not raw:
        raise HTTPException(status_code=400, detail="Document input was empty.")
    return raw
