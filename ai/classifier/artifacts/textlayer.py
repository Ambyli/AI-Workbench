"""Text-layer files: item_text_file / document_text_file names, text_layer_payload,
write_text_layer, text_link.
"""

from __future__ import annotations

from typing import Any, Optional

from common.documents import TextLayer

from artifacts import naming as artifacts_naming
from artifacts import store as artifacts_store
from service.log import logger


def text_layer_payload(
    key: str, settings: dict, layer: TextLayer, engine: Optional[str], *, item: int = 0
) -> dict[str, Any]:
    """The ``text.p{n}.<key>.json`` body.

    ``text`` is byte-for-byte the string ``match_text`` searched (the layer's
    own text, unmodified), so a failed match can be diagnosed from this file
    alone. ``lines`` are the OCR lines with their polygons in ORIGINAL page
    pixels — ``layer.lines`` only, so ``text`` stays exactly their
    ``"\\n".join``; empty for native text — a .txt / .docx has no geometry,
    and a native PDF's layer is PyMuPDF's reading-order text (text hits on it
    are still located, via ``common.documents.pdf_text_regions``). The
    layer's ``native_lines`` (the PDF / SVG page's own line boxes, which the
    box loop's marks refine numbers) are NOT written: they carry no offsets
    into ``text``, and a ``lines`` entry that did not would break the file's
    one promise.
    """
    return {
        "key": key,
        "item": item,
        "settings": dict(settings),
        "source": layer.source,
        "engine": engine,
        "chars": len(layer.text),
        "confidence": layer.confidence,
        "text": layer.text,
        "lines": [
            {
                "text": str(line.get("text", "")),
                "polygon": line.get("box"),
                "confidence": line.get("confidence"),
            }
            for line in layer.lines
        ],
    }


def write_text_layer(job_id: str, name: str, payload: dict[str, Any]) -> None:
    """Write one text layer file. JSON is in the store's never-dropped set."""
    artifacts_store.store.write_json(job_id, name, payload)
    logger.debug("write_text_layer: job %s wrote %s (%d chars)",
                 job_id, name, payload.get("chars", 0))


def text_link(job_id: str, ref: dict) -> dict:
    """One text-layer link: where it is, and what it is."""
    link = {k: ref[k] for k in ("item", "document") if k in ref}
    link.update(
        key=ref["key"],
        url=artifacts_naming.artifact_url(job_id, ref["name"]),
        source=ref["source"],
        chars=ref["chars"],
    )
    return link


def item_text_file(item: int, key: str) -> str:
    """``text.p{n}.<key>.json`` — one item's text layer under one setting."""
    return f"text.p{item}.{key}.json"


def document_text_file(document: int, key: str) -> str:
    """``text.d{i}.<key>.json`` — one document's joined (scope: document) text."""
    return f"text.d{document}.{key}.json"
