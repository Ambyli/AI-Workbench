"""The JSON-safe payload POST /assess stores at enqueue time.

A payload round-trips through a file on disk (``common.jobs.payloads``), so
each document's bytes are base64 and the validated request is dumped to
plain JSON and re-validated by the runner. That is what lets a queued job
survive a container restart — and what makes the ``job_id`` ride INSIDE the
payload: the row is registered before the payload is written, so the id is
already known here, and the runner needs it to name the artifact directory.

    PAYLOAD_SCHEMA         — 7: a LIST of documents, each with its kind and
                             page count as counted at submit, and criteria
                             in the box-loop object shape (ZT-603 phase 4:
                             an llm criterion's options.boxes is an object
                             of the loop's settings or null, and
                             options.reference is {criterion, combine,
                             boxes} — the loop's reference settings in its
                             boxes: ask, refine, verify, text; 6 dropped
                             the position check's position / min_iou,
                             which a schema-5 dump of every
                             options.reference.boxes object carries; 7 —
                             ZT-603 phase 7b — guides every answer type and
                             mode: options.reference.combine is null when
                             unset (the answer type's default), and the
                             references plan carries each criterion's
                             ``skipped`` examples — those that do not fit
                             it — and examples of every answer type). A
                             payload with any other schema is
                             stale: the runner raises StalePayloadError
                             (resubmit) rather than half-running it. Drain
                             the queue before deploying a schema change —
                             see API.md § Deploying.
    SubmittedDocument      — one document as the endpoint resolved it.
    build_assess_payload() — an /assess job's payload.
    build_reference_payload() — a reference creation job's (POST
                             /references): ONE document and the page of it,
                             the reference's criteria (as sent — the job
                             runs them so), and what the submit already
                             resolved — a ``from_job``'s observations and
                             regions, the caller's regions (in page pixels)
                             over them. Same schema number, with ``type:
                             "reference"``.

The bytes are the ones resolved AT SUBMIT: a URL was fetched, inline text
encoded, a multipart upload read, an SVG's external images fetched and
inlined (when CLASSIFIER_SVG_FETCH_IMAGES is on) — so the worker never
touches the network for its input, and the item cap already ran on exactly
these bytes.

Optional keys, present only when they have a value:

    references   (an assess payload) the plan ``references.resolve`` built at
                 submit, when the request listed references;
    model        (either payload) the request's job-level registry id, when
                 the request named one — without it the job runs on the
                 registry default;
    warnings     (a document entry) what the submit noticed about the
                 document (an SVG image it could not fetch, and why); the
                 runner prepends them to the loader's own in
                 ``Document.warnings``.

Process flow position: called by ``api.assess`` / ``api.references`` at
submit time; read by ``jobs.runners.run_assess`` / ``run_reference`` after a
worker claims the row.
"""

import base64
from dataclasses import dataclass, field
from typing import Any, Optional

from api.schemas import AssessRequest, CriterionInput

PAYLOAD_SCHEMA = 7


@dataclass
class SubmittedDocument:
    """One document as submitted: bytes, name, declared type, kind, pages,
    and the submit's warnings about it (see the module docstring)."""

    raw: bytes
    filename: str
    content_type: Optional[str]
    kind: str
    pages: int
    warnings: list[str] = field(default_factory=list)


def build_assess_payload(
    request: AssessRequest,
    documents: list[SubmittedDocument],
    *,
    job_id: Optional[str] = None,
    references: Optional[dict[str, Any]] = None,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Serialise one validated submission for the payload store.

    ``references`` is the plan ``references.resolve`` built at submit, present
    only when the request listed references; ``model`` (the request's
    job-level registry id) only when the request named one (the module
    docstring's optional keys).
    """
    payload = {
        "schema": PAYLOAD_SCHEMA,
        "documents": [_document_entry(d) for d in documents],
        "criteria": [c.model_dump() for c in request.criteria],
        "job_id": job_id,
    }
    if references is not None:
        payload["references"] = references
    if model is not None:
        payload["model"] = model
    return payload


def _document_entry(d: SubmittedDocument) -> dict[str, Any]:
    """One document's JSON-safe entry — shared by both payload types.
    ``warnings`` only when there are some."""
    entry: dict[str, Any] = {
        "file_b64": base64.b64encode(d.raw).decode("ascii"),
        "filename": d.filename,
        "content_type": d.content_type or "application/octet-stream",
        "kind": d.kind,
        "pages": d.pages,
    }
    if d.warnings:
        entry["warnings"] = list(d.warnings)
    return entry


def build_reference_payload(
    *,
    reference_id: str,
    job_id: str,
    document: SubmittedDocument,
    page: int,
    criteria: list[CriterionInput],
    supplied: dict[str, dict[str, Any]],
    source: dict[str, Any],
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Serialise one validated POST /references for the payload store.

    ``supplied`` is ``{name: {"observed"?, "regions"?, "regions_source"?}}``
    exactly as ``references.finalize.merge`` reads it — ``observed`` a
    ``from_job``'s whole result for the item (``references.finalize.observed_on``);
    the regions are already in ORIGINAL page pixels (grid converted at submit).
    ``model`` (the creation job's registry id) is present only when the
    request named one.
    """
    payload = {
        "schema": PAYLOAD_SCHEMA,
        "type": "reference",
        "reference_id": reference_id,
        "job_id": job_id,
        "document": _document_entry(document),
        "page": int(page),
        "criteria": [c.model_dump() for c in criteria],
        "supplied": supplied,
        "source": source,
    }
    if model is not None:
        payload["model"] = model
    return payload
