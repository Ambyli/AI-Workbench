"""A text layer's identity: ocr_settings, layer_key, the LayerSink type."""

from __future__ import annotations

import hashlib
import json
from typing import Awaitable, Callable, Optional

from common.documents import TextLayer

from documents import ocr as documents_ocr
from documents.settings import OCR_MIN_NATIVE_CHARS

# Called with (key, settings, layer, engine_name) once per distinct layer.
LayerSink = Callable[[str, dict, TextLayer, Optional[str]], Awaitable[None]]


def ocr_settings(mode: str, min_native_chars: int = OCR_MIN_NATIVE_CHARS) -> dict:
    """Every setting that can change a text layer, resolved."""
    return {
        "mode": mode,
        "min_native_chars": int(min_native_chars),
        "engine": documents_ocr.configured_engine(),
    }


def layer_key(settings: dict) -> str:
    """A short, stable, filename-safe name for a settings dict.

    The bare mode when everything else is this server's default — which today
    is always — so the files are ``text.p0.auto.json`` /
    ``text.p0.always.json`` / ``text.p0.never.json``. A non-default extra
    setting adds an 8-hex hash of the whole dict, so two different settings
    can never share a file name.
    """
    defaults = ocr_settings(settings["mode"])
    if settings == defaults:
        return settings["mode"]
    digest = hashlib.sha1(
        json.dumps(settings, sort_keys=True).encode("utf-8")
    ).hexdigest()[:8]
    return f"{settings['mode']}-{digest}"
