"""Bytes to a Document (load_document_bytes, load_document_page), the declared-type allowlist, the
thumbnail check.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Optional

from common.documents import Document, UnsupportedDocumentError, load_document
from fastapi import HTTPException

from documents import decoding
from documents import settings as documents_settings
from documents.settings import (
    ACCEPTED_CONTENT_TYPES,
    MAX_ITEMS,
    MIN_IMAGE_HEIGHT,
    MIN_IMAGE_WIDTH,
    PDF_RENDER_DPI,
)
from service.log import logger


def validate_content_type(content_type: str | None) -> None:
    """Reject a declared upload type that is obviously not a document.

    Advisory only — the bytes are re-checked by ``detect_kind`` during load,
    which is what actually decides the kind. This exists so an obviously wrong
    upload (a video, say) is refused before its bytes are read into memory and
    queued.

    Args:
        content_type: The multipart part's Content-Type, if any.

    Raises:
        HTTPException(400): If the type is present and not in the allowlist.
    """
    if content_type and content_type.split(";")[0].strip().lower() not in ACCEPTED_CONTENT_TYPES:
        logger.warning("validate_content_type: rejected content_type=%s", content_type)
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported content type '{content_type}'. Accepted: JPEG/PNG/HEIC/HEIF/"
                "AVIF images, PDF, SVG, plain text, and .docx (see GET /document-kinds)."
            ),
        )


def validate_image_dimensions(w: int, h: int) -> None:
    """Reject page images that are too small to produce meaningful assessments.

    Images below MIN_IMAGE_WIDTH × MIN_IMAGE_HEIGHT pixels cannot provide
    enough detail for reliable LLM scoring and are refused early.

    Args:
        w, h: Image width and height in pixels.

    Raises:
        HTTPException(400): If either dimension is below the configured minimum.
    """
    logger.debug(
        "_validate_image_dimensions: w=%d h=%d (min %dx%d)",
        w,
        h,
        MIN_IMAGE_WIDTH,
        MIN_IMAGE_HEIGHT,
    )
    if w < MIN_IMAGE_WIDTH or h < MIN_IMAGE_HEIGHT:
        logger.warning("_validate_image_dimensions: image too small (%dx%d)", w, h)
        raise HTTPException(
            status_code=400,
            detail=f"Image too small ({w}×{h} px). Minimum is {MIN_IMAGE_WIDTH}×{MIN_IMAGE_HEIGHT} px.",
        )
    logger.debug("_validate_image_dimensions: dimensions valid")


def load_document_bytes(
    raw: bytes,
    filename: str | None = None,
    content_type: str | None = None,
    *,
    keep_source: bool = False,
    max_pages: int = MAX_ITEMS,
    warnings: Optional[list[str]] = None,
) -> Document:
    """Turn uploaded bytes into a Document, or fail with a 400.

    Kind detection is by magic bytes (``common.documents.detect_kind``), so a
    PDF uploaded as ``image/png`` still loads as a PDF and a legacy ``.doc``
    is rejected with an actionable message.

    Args:
        raw:          Complete file bytes.
        filename:     Original filename, recorded on the Document.
        content_type: Declared MIME type (error messages only).
        keep_source:  Retain the raw bytes on the Document — needed for a
                      native PDF, where ``common.documents.pdf_text_regions``
                      re-opens the file to ask PyMuPDF where a phrase is.
                      Regions are always collected now, so the runner always
                      passes True; it costs one copy of an upload the payload
                      already held.
        max_pages:    Pages to load. The runner passes the count read at
                      submit, which already passed CLASSIFIER_MAX_ITEMS.
        warnings:     Notes the SUBMIT already made about this document (an
                      SVG image it could not fetch, and why). Placed ahead of
                      the loader's own in ``Document.warnings``, so the
                      result's ``documents[].warnings`` reads in the order
                      things happened.

    Returns:
        A ``Document`` with every page — each becomes one item.

    Raises:
        HTTPException(400): Unsupported or unparseable bytes, or a PDF with
            more pages than ``max_pages`` (the item cap refuses these at
            submit; one reaching a worker anyway is refused, not truncated).
    """
    logger.debug(
        "load_document_bytes: %d bytes filename=%s content_type=%s keep_source=%s",
        len(raw),
        filename,
        content_type,
        keep_source,
    )
    doc = _load(raw, filename, content_type, max_pages=max(1, int(max_pages)),
                keep_source=keep_source, warnings=warnings, caller="load_document_bytes")

    if doc.truncated_pages:
        # Submit counted the pages; a document that has more than that by the
        # time a worker reads it is refused rather than silently half-read.
        raise HTTPException(
            status_code=400,
            detail=(
                f"document {filename or '(unnamed)'} has "
                f"{len(doc.pages) + doc.truncated_pages} pages, more than the "
                f"{max_pages} counted at submit"
            ),
        )
    logger.info(
        "load_document_bytes: kind=%s pages=%d has_text=%s has_image=%s warnings=%d",
        doc.kind,
        len(doc.pages),
        doc.has_text(),
        doc.has_images(),
        len(doc.warnings),
    )
    return doc


def load_document_page(
    raw: bytes,
    filename: str | None = None,
    content_type: str | None = None,
    *,
    page: int = 0,
    keep_source: bool = True,
    warnings: Optional[list[str]] = None,
) -> Document:
    """One page of an upload, as a one-page ``Document`` — or a 400.

    A reference example is ONE page: a photo (JPEG/PNG/HEIC/HEIF/AVIF), an
    SVG, or page ``page`` of a PDF.
    Only the pages up to it are rendered (a PDF's pages render in order),
    and the result is a view holding just that page, so the pipeline sees a
    one-item document. ``Page.index`` stays the page's index IN ITS PDF,
    which is what ``common.documents.pdf_text_regions`` needs to re-open the
    right page (hence ``keep_source``). ``warnings`` are the submit's notes
    on the document, prepended to the loader's as in ``load_document_bytes``.

    Raises:
        HTTPException(400): Unsupported bytes, a text-only kind (.txt /
            .docx have no page image to show the model), or a page index the
            document does not have.
    """
    doc = _load(raw, filename, content_type, max_pages=max(1, int(page) + 1),
                keep_source=keep_source, warnings=warnings, caller="load_document_page")
    if doc.kind not in ("image", "pdf", "svg"):
        raise HTTPException(
            status_code=400,
            detail=f"a {doc.kind} document has no page image; a reference is one "
                   "JPEG/PNG/HEIC/HEIF/AVIF photo, one SVG, or one PDF page",
        )
    if page >= len(doc.pages):
        raise HTTPException(
            status_code=400,
            detail=f"page {page} is not in {filename or 'the document'} "
                   f"({len(doc.pages) + doc.truncated_pages} page(s))",
        )
    return replace(doc, pages=[doc.pages[page]], truncated_pages=0)


def _load(
    raw: bytes,
    filename: str | None,
    content_type: str | None,
    *,
    max_pages: int,
    keep_source: bool,
    warnings: Optional[list[str]],
    caller: str,
) -> Document:
    """``common.documents.load_document`` with this service's settings (the PDF render DPI, the
    image decoder, the SVG warning URL cut) — the load both loaders share: an unsupported or
    unparseable upload is a 400 (logged as ``caller``'s: the name, a code constant, is written into
    the format string, as each loader wrote it), and the submit's ``warnings`` go ahead of the
    loader's own."""
    try:
        doc = load_document(
            raw,
            filename=filename,
            content_type=content_type,
            max_pages=max_pages,
            render_dpi=PDF_RENDER_DPI,
            image_decoder=decoding._decode_image_bgr,
            keep_source=keep_source,
            max_warning_url_chars=documents_settings.SVG_WARNING_URL_MAX_CHARS,
        )
    except UnsupportedDocumentError as exc:
        logger.warning(f"{caller}: rejected %s: %s", filename, exc)
        raise HTTPException(status_code=400, detail=str(exc))
    if warnings:
        doc.warnings = list(warnings) + doc.warnings
    return doc
