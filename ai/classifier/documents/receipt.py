"""A document as received at submit: Upload (its bytes and the name the caller gave it; the api
routes build it), SubmittedDocument, its recorded file name (json_filename), its '#i filename'
label in a 400 (document_label).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from api.schemas import DocumentInput


@dataclass
class Upload:
    """One document as submitted: its bytes and what the caller called it."""

    raw: bytes
    filename: str
    declared: Optional[str]


def json_filename(doc: DocumentInput) -> str:
    """The filename recorded for a JSON document: given, derived, or a placeholder."""
    if doc.filename:
        return doc.filename
    if doc.type == "url":
        return doc.data.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1][:120] or "download"
    if doc.type == "text":
        return "inline.txt"
    return "inline"


def document_label(index: int, filename: str) -> str:
    return f"#{index} {filename}"


@dataclass
class SubmittedDocument:
    """One document as submitted: bytes, name, declared type, kind, pages,
    and the submit's warnings about it (see ``jobs.payloads``' module docstring)."""

    raw: bytes
    filename: str
    content_type: Optional[str]
    kind: str
    pages: int
    warnings: list[str] = field(default_factory=list)
