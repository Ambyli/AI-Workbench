"""The /references routes: save a worked example, list, read, edit, delete.

    POST   /references                   202 {reference_id, status: "pending", job_id}
    GET    /references                   summaries, newest first (?status= ?tag= ?limit= ?offset=)
    GET    /references/{id}              the summary, the full record, the file URLs
    GET    /references/{id}/files/{name} page.jpg | working.jpg | c.<slug>.jpg |
                                         regions.json | record.json
    PATCH  /references/{id}              title / description / tags, and — a ready
                                         reference's — criteria_keys, answers (each
                                         criterion's expected answer) and regions
                                         (+ region_units); the criteria and page are fixed
    DELETE /references/{id}              204; 409 while a queued or running job uses it
                                         (``?force=true`` deletes anyway)

POST takes the same two encodings /assess does, parsed into ONE model
(``api.reference_schemas.ReferenceRequest``):

    application/json     {"document": {"type", "data", "filename"}, "page": 0,
                          "criteria": [...], "regions": {...},
                          "region_units": "px", "title", "description", "tags",
                          "model"}
                         — or "from_job" + "from_job_item" instead of a document.
                         ``model`` (optional) is the creation job's registry
                         model and must be a VISION model (400 otherwise), as
                         must every criterion's own ``options.model``.
    multipart/form-data  ONE `file` part, and the
                          other keys as fields — `criteria`, `regions` and
                          `tags` holding JSON (`tags` may instead repeat, one
                          tag per field).

There is no answer key on POST: every criterion /assess accepts is accepted
(any answer type, any mode, any box mode) and the creation job runs it AS SENT;
what it answers is the reference's expected answer, and PATCH ``answers``
replaces one.

Then, before anything is queued — every one of these is an error on THIS
request, never a creation job that fails a minute later:

  0. (first of all, before the body is read) room in the queue
     (``queue.check_room``) — at CLASSIFIER_QUEUE_LIMIT open jobs a 429 with
     a Retry-After;
  1. the model (``ReferenceRequest``): shape, criteria rules, keys unique
     within the reference, the model rules, region shapes and grid ranges —
     400;
  2. CLASSIFIER_REFERENCE_MAX_COUNT references already exist — 409;
  3. the source:
       ``document``  its bytes resolved like /assess (base64, inline text, an
                     SSRF-checked URL), its kind from the bytes: a photo
                     (JPEG/PNG/HEIC/HEIF/AVIF), an SVG, or a PDF with
                     ``page`` in range; .txt / .docx are
                     a 400 (a reference shows the model a page image). The
                     page's pixel size is read without rendering it. An SVG's
                     external images are fetched and inlined here, as for
                     /assess, when CLASSIFIER_SVG_FETCH_IMAGES is on;
       ``from_job``  404 unknown job; 409 not a completed /assess job; 400 an
                     item it does not have, or one with no page image; 410 its
                     artifacts are gone (the TTL sweeper, a DELETE, or the byte
                     cap dropped ``p{item}.base.jpg``). The page is that base
                     image — the job's ORIGINAL pixels, so its regions apply
                     unchanged. The job's criteria come from its
                     ``result.request.criteria`` — a result without them is
                     a 409 (``config.FROM_JOB_NO_REQUEST``), and so is one
                     whose criteria do not validate here (send ``criteria``
                     explicitly). Inherited criteria are the job's as it ran
                     them — every mode and answer type — keeping their
                     ``key``s (two sharing one is a 400: send ``criteria``
                     explicitly) and losing only ``options.reference`` (a
                     reference's own criteria are never guided).
                     Each criterion whose type, ``score`` and resolved
                     options match the job's (``_same_question``: the key,
                     ``options.model``, ``options.mode`` and
                     ``options.escalate_below`` are not compared) takes the
                     job's WHOLE result for that item as its observation
                     (``references.finalize.observed_on`` — a fast readout's,
                     an adaptive one's escalated or not, a hits / label /
                     value answer's, an errored unit's) and its ACCEPTED
                     regions there as supplied;
  4. every regions key names a criterion; every pixel region lies inside the
     page (``grid`` regions are converted to pixels here) — 400;
  5. register the creation job ("staging", metadata type "reference" —
     ``queue.admit``, a 429 if the queue filled meanwhile), insert the
     ``pending`` reference, write the payload, wake a worker — 202.

The creation job (``jobs.runners.run_reference``) does the rest and marks the
reference ``ready`` or ``failed``. References are kept until DELETE: nothing
sweeps them, and their creation jobs expire on JOB_TTL_HOURS like any job.

PATCH edits a READY reference's record (``_edited``) in one write: each named
criterion's ``key`` (``criteria_keys``), its expected answer (``answers`` —
validated against the REFERENCE criterion's answer type by ``_caller_expected``:
a rating's score 1-10, a hits count 0..CLASSIFIER_HITS_CAP, a label among its
labels, a value parsed as its format; the verdict derived under its own pass
block; null clears it) and its regions (``regions`` + ``region_units``, the
composite drawn again from ``working.jpg``). Everything is checked before
anything is written; the row first, then the files (the composites,
``record.json``, ``regions.json``).

Process flow position: the top of the stack beside ``api.assess``. Mounted
by ``main``; hands work to ``jobs.queue``.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import io
import json
from dataclasses import dataclass, field
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError

from common.correlation.context import request_id_var
from common.documents import (
    UnsupportedDocumentError,
    detect_kind,
    ensure_image_support,
    pdf_page_count,
    pdf_page_size,
    svg_page_size,
)
from common import validation
from common.vision import PageGeometry, content_type_for

from analysis import load_input_bytes, resolve_svg_images, validate_content_type
from analysis.loading import _validate_image_dimensions
from api.assess import _json_filename
from api.criterion_options import identity
from api.reference_schemas import AnswerPatch, ReferencePatch, RegionInput, ReferenceRequest
from api.schemas import (
    ClassifierMetadata,
    CriterionInput,
    check_criteria_rules,
    check_model_rules,
    check_unique_keys,
)
# A module, not names: SVG_FETCH_IMAGES is read at call time (see api.assess).
import config
from config import (
    FROM_JOB_NO_REQUEST,
    LLM_BBOX_GRID,
    MODE_NOT_REQUEST_LEVEL,
    PDF_RENDER_DPI,
    REFERENCE_MAX_COUNT,
    REFERENCE_PATCH_ACCEPTS,
    REFERENCE_PATCH_ANSWER_FIELD,
    REFERENCE_PATCH_ANSWERS_WHAT,
    REFERENCE_PATCH_LABEL_UNKNOWN,
    REFERENCE_PATCH_NO_WORKING_IMAGE,
    REFERENCE_PATCH_NOT_CRITERIA,
    REFERENCE_PATCH_NOT_READY,
    REFERENCE_PATCH_STALE_CRITERION,
    REFERENCE_PATCH_UNKNOWN_KEY,
    REFERENCE_PATCH_VALUE_UNPARSED,
    REFERENCE_PATCH_WRONG_FIELD,
    REFERENCE_REGION_OFF_PAGE,
)
from jobs.payloads import SubmittedDocument, build_reference_payload
from jobs.queue import jobs_registry, queue
from llm import answers as llm_answers
from metrics import jobs_total
from references.finalize import observed_on, stored_regions
from references.model import (
    FILE_NAME_RE,
    RECORD_FILE,
    REGIONS_FILE,
    STATUSES,
    WORKING_FILE,
    file_url,
    is_reference_id,
    new_reference_id,
)
from references.render import redraw_composites, regions_document
from references.store import UNSET, reference_files, reference_registry, refresh_gauges
from regions.artifacts import base_image_name
from regions.store import store as artifact_store
from scoring import banding
from service.log import logger
from units import answering, rounding
from units import judging as units_judging

router = APIRouter(tags=["references"])

# Multipart fields this endpoint reads. `file` is the ONE page.
_FORM_FIELDS = {
    "file", "page", "from_job", "from_job_item", "criteria",
    "regions", "region_units", "title", "description", "tags", "model",
}
_JSON_FORM_FIELDS = ("criteria", "regions")
_INT_FORM_FIELDS = ("page", "from_job_item")

# How far a pixel region may overshoot the page before it is refused: one
# pixel of rounding (a PDF page's render size is an integer rectangle).
_PX_SLACK = 1.0

_OPENAPI = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {"schema": ReferenceRequest.model_json_schema()},
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "file": {"type": "string", "format": "binary",
                                 "description": "ONE JPEG, PNG, SVG or PDF"},
                        "page": {"type": "integer"},
                        "from_job": {"type": "string"},
                        "from_job_item": {"type": "integer"},
                        "criteria": {"type": "string", "description": "JSON array"},
                        "regions": {"type": "string", "description": "JSON object"},
                        "region_units": {"type": "string", "enum": ["px", "grid"]},
                        "title": {"type": "string"},
                        "description": {"type": "string"},
                        "tags": {"type": "string",
                                 "description": "JSON array, or repeat the field"},
                        "model": {"type": "string",
                                  "description": "The creation job's model (a vision "
                                                 "registry id, GET /models)"},
                    },
                }
            },
        },
    }
}


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=detail)


def _validate(body: Any) -> ReferenceRequest:
    try:
        return ReferenceRequest.model_validate(body)
    except ValidationError as exc:
        raise _bad(f"Invalid reference: {validation.validation_message(exc)}")


@dataclass
class _Upload:
    raw: bytes
    filename: str
    declared: Optional[str]


@dataclass
class _Source:
    """The example page as submit resolved it, plus what it already knows."""

    raw: bytes
    filename: str
    declared: Optional[str]
    kind: str
    pages: int
    page: int
    width: int
    height: int
    criteria: list[CriterionInput]
    source: dict[str, Any]
    supplied: dict[str, dict[str, Any]] = field(default_factory=dict)
    # What the submit noticed about the page's FILE (an SVG image not
    # fetched) — rides on the payload's document entry; the creation job
    # merges it into the reference's warnings.
    document_warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Parsing — two encodings, one model
# ---------------------------------------------------------------------------


async def _from_json(request: Request) -> tuple[ReferenceRequest, Optional[_Upload]]:
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise _bad(f"Request body is not valid JSON: {exc}")
    if not isinstance(body, dict):
        raise _bad("Request body must be a JSON object")
    model = _validate(body)
    upload = None
    if model.document is not None:
        raw = await load_input_bytes(model.document.data, model.document.type)
        upload = _Upload(raw=raw, filename=_json_filename(model.document), declared=None)
    return model, upload


async def _from_form(request: Request) -> tuple[ReferenceRequest, Optional[_Upload]]:
    form = await request.form()
    keys = list(form.keys())
    if "mode" in keys:
        raise _bad(f"Invalid reference: {MODE_NOT_REQUEST_LEVEL}")
    if "text" in keys:
        raise _bad("A reference is one page image; inline 'text' has none. Send a 'file'.")
    unknown = sorted({k for k in keys if k not in _FORM_FIELDS})
    if unknown:
        raise _bad(f"Unknown form field(s) {unknown}; expected {sorted(_FORM_FIELDS)}")
    parts = form.getlist("file")
    if len(parts) > 1:
        raise _bad("A reference is ONE page: send one 'file' part")
    for key in _FORM_FIELDS - {"file", "tags"}:
        if len(form.getlist(key)) > 1:
            raise _bad(f"Send '{key}' once")

    body: dict[str, Any] = {}
    upload = None
    if parts:
        part = parts[0]
        if isinstance(part, str):
            raise _bad("'file' must be a file part, not a plain form value")
        validate_content_type(part.content_type)
        raw = await part.read()
        if not raw:
            raise _bad(f"Empty document file {part.filename or '(unnamed)'!r}")
        filename = part.filename or "upload"
        upload = _Upload(raw=raw, filename=filename, declared=part.content_type)
        body["document"] = {
            "type": "base64", "data": base64.b64encode(raw).decode("ascii"),
            "filename": filename,
        }
    for key in _JSON_FORM_FIELDS:
        value = form.get(key)
        if value is None:
            continue
        try:
            body[key] = json.loads(str(value))
        except json.JSONDecodeError as exc:
            raise _bad(f"'{key}' is not valid JSON: {exc}")
    for key in _INT_FORM_FIELDS:
        value = form.get(key)
        if value is None:
            continue
        try:
            body[key] = int(str(value))
        except ValueError:
            raise _bad(f"'{key}' must be an integer, got {str(value)[:40]!r}")
    for key in ("from_job", "region_units", "title", "description", "model"):
        value = form.get(key)
        if value is not None:
            body[key] = str(value).strip() if key == "model" else str(value)
    tags = [str(v) for v in form.getlist("tags")]
    if len(tags) == 1 and tags[0].lstrip().startswith("["):
        try:
            body["tags"] = json.loads(tags[0])
        except json.JSONDecodeError as exc:
            raise _bad(f"'tags' is not valid JSON: {exc}")
    elif tags:
        body["tags"] = tags
    return _validate(body), upload


# ---------------------------------------------------------------------------
# The source page
# ---------------------------------------------------------------------------


def _image_size(raw: bytes) -> tuple[int, int]:
    """An image's (width, height) AFTER EXIF rotation, from its header only —
    the same frame ``analysis.loading`` decodes it into.

    The one swap serves every format: a HEIC/HEIF opens with the
    container's rotation already in its size and the EXIF tag reset to 1
    (pillow-heif), while an AVIF opens at its stored size with that rotation
    reported AS the EXIF tag (Pillow). ``unit-tests/classifier/
    test_image_formats.py`` pins both against the decoder."""
    from PIL import Image

    try:
        ensure_image_support(raw)
    except UnsupportedDocumentError as exc:
        raise _bad(f"Could not read the image: {exc}")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            width, height = img.size
            orientation = img.getexif().get(0x0112)
    except Exception as exc:  # PIL raises a zoo of exception types
        raise _bad(f"Could not read the image: {exc}")
    if orientation in (5, 6, 7, 8):  # the transposing orientations
        width, height = height, width
    return int(width), int(height)


def _resolve_document(model: ReferenceRequest, upload: _Upload) -> _Source:
    try:
        kind = detect_kind(upload.raw, filename=upload.filename, content_type=upload.declared)
    except UnsupportedDocumentError as exc:
        raise _bad(f"document {upload.filename!r}: {exc}")
    if kind not in ("image", "pdf", "svg"):
        raise _bad(
            f"document {upload.filename!r} is {kind}, which has no page image; a reference "
            "is one JPEG/PNG/HEIC/HEIF/AVIF photo, one SVG, or one PDF page — the example "
            "is shown to the vision model"
        )
    page = model.page or 0
    pages = 1
    if kind == "image":
        if page != 0:
            raise _bad(f"an image has one page (page 0); got page {page}")
        width, height = _image_size(upload.raw)
    elif kind == "svg":
        if page != 0:
            raise _bad(f"an SVG has one page (page 0); got page {page}")
        try:
            width, height = svg_page_size(upload.raw, render_dpi=PDF_RENDER_DPI)
        except UnsupportedDocumentError as exc:
            raise _bad(f"document {upload.filename!r}: {exc}")
    else:
        try:
            pages = pdf_page_count(upload.raw)
            if page >= pages:
                raise _bad(f"page {page} is not in {upload.filename!r} ({pages} page(s))")
            width, height = pdf_page_size(upload.raw, page, render_dpi=PDF_RENDER_DPI)
        except UnsupportedDocumentError as exc:
            raise _bad(f"document {upload.filename!r}: {exc}")
    _validate_image_dimensions(width, height)
    return _Source(
        raw=upload.raw, filename=upload.filename, declared=upload.declared, kind=kind,
        pages=pages, page=page, width=width, height=height,
        criteria=list(model.criteria or []),
        source={"kind": "document", "job_id": None, "item": None, "page": page},
    )


def _same_question(a: CriterionInput, b: CriterionInput) -> bool:
    """Whether a job's answer to ``b`` answers ``a`` — same type, same
    ``score``, same resolved options. Weight and depends_on change how an
    answer counts, not what it is; ``options.model`` / ``options.mode``
    change who answered and how, not the question (``identity``); a ``key``
    changes how a reference is found, not the question, so it is not
    compared either."""
    return (
        a.type == b.type and a.score == b.score
        and identity(a.resolved_options(), a.type) == identity(b.resolved_options(), b.type)
    )


def _as_reference_criterion(c: CriterionInput) -> CriterionInput:
    """A job's criterion as a reference's: as the job ran it — every mode, answer type and
    box loop — with only ``options.reference`` dropped (a reference's own criteria are never
    guided; the job's answer still stands)."""
    if getattr(c.options, "reference", None) is None:
        return c
    return c.model_copy(update={"options": c.options.model_copy(update={"reference": None})})


async def _resolve_from_job(model: ReferenceRequest) -> _Source:
    job_id = model.from_job or ""
    job = await jobs_registry.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"no job {job_id!r}")
    job_type = job.metadata.get("type", "assess")
    if job_type != "assess":
        raise HTTPException(
            status_code=409,
            detail=f"job {job_id!r} is a {job_type!r} job; from_job takes a completed /assess job",
        )
    if job.phase != "completed" or not isinstance(job.result, dict):
        raise HTTPException(
            status_code=409,
            detail=f"job {job_id!r} is {job.phase}; from_job takes a COMPLETED /assess job",
        )
    result = job.result
    item = model.from_job_item or 0
    geometries = result.get("page_geometry") or []
    if not 0 <= item < len(result.get("items") or []):
        raise _bad(
            f"job {job_id!r} has {len(result.get('items') or [])} item(s); "
            f"from_job_item {item} is not one of them"
        )
    geo = next((g for g in geometries if g.get("item") == item), None) or {}
    if not geo.get("width") or not geo.get("height"):
        raise _bad(f"job {job_id!r} item {item} has no page image (a .txt / .docx page)")
    gone = (
        f"job {job_id!r}'s artifacts are gone — the TTL sweeper or a DELETE removed "
        "them, or the byte cap dropped the page image; re-run the job, or send the "
        "page as 'document'"
    )
    raw = artifact_store.open(job_id, base_image_name(item))
    regions_doc = artifact_store.read_json(job_id, "regions.json")
    if raw is None or regions_doc is None:
        raise HTTPException(status_code=410, detail=gone)

    stored = (result.get("request") or {}).get("criteria")
    if stored is None:
        raise HTTPException(status_code=409, detail=FROM_JOB_NO_REQUEST.format(job_id=job_id))
    try:
        job_criteria = [CriterionInput.model_validate(c) for c in stored]
    except ValidationError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"job {job_id!r}'s criteria do not validate on this container "
                   f"({validation.validation_message(exc)}); send 'criteria' explicitly",
        )
    # A guided job's criteria carry options.reference; a reference's own
    # criteria are never guided, so it is dropped (the answer still stands).
    # Everything else is as the job ran it — its mode and answer included.
    job_criteria = [_as_reference_criterion(c) for c in job_criteria]
    criteria = list(model.criteria) if model.criteria is not None else job_criteria
    if model.criteria is None:
        try:
            check_criteria_rules(criteria)
        except ValueError as exc:
            raise _bad(f"Invalid reference: the job's criteria: {exc}")
        # An /assess may repeat a key; a reference may not. The job's keys
        # ride in its result.request.criteria, so a keyed job's reference
        # inherits them — unless two collide.
        try:
            check_unique_keys(criteria)
        except ValueError as exc:
            raise _bad(
                f"Invalid reference: the job's criteria: {exc} — send `criteria` "
                "explicitly to choose the keys"
            )

    per = (result.get("assessment") or {}).get("per_criterion_scores") or {}
    region_entries = regions_doc.get("criteria") or {}
    job_by_name = {c.name: c for c in job_criteria}
    supplied: dict[str, dict[str, Any]] = {}
    for c in criteria:
        theirs = job_by_name.get(c.name)
        if theirs is None or not _same_question(c, theirs):
            continue
        entry: dict[str, Any] = {}
        # The job's WHOLE result for the item, whatever answered it — a fast readout, an
        # adaptive one (escalated or not), a hits / label / value answer, an errored unit.
        # references.finalize writes the expected answer from it (a readout's service
        # sentence never becomes expected.reason).
        observed = observed_on(per.get(c.name), item, job_id)
        if observed is not None:
            entry["observed"] = observed
        located = [
            {"kind": r.get("kind", "box"), "points": r.get("points") or []}
            for r in (region_entries.get(c.name) or {}).get("regions") or []
            if int(r.get("page", -1)) == item
            and (r.get("attrs") or {}).get("accepted") is not False
        ]
        if located:
            entry["regions"] = located
            entry["regions_source"] = "pipeline"
        if entry:
            supplied[c.name] = entry
    return _Source(
        raw=raw, filename=f"{job_id}-p{item}.jpg", declared="image/jpeg", kind="image",
        pages=1, page=0, width=int(geo["width"]), height=int(geo["height"]),
        criteria=criteria,
        source={"kind": "from_job", "job_id": job_id, "item": item, "page": None},
        supplied=supplied,
    )


def _regions_px(
    name: str, regions: list[RegionInput], units_: str, width: int, height: int,
) -> list[dict[str, Any]]:
    """One criterion's regions as sent → ``[{kind, points}]`` in ORIGINAL page pixels
    (``grid`` converted), each checked against the ``width`` × ``height`` page — POST and
    PATCH alike.

    Raises:
        HTTPException: 400, a region falls outside the page.
    """
    sx = width / LLM_BBOX_GRID if units_ == "grid" else 1.0
    sy = height / LLM_BBOX_GRID if units_ == "grid" else 1.0
    converted = []
    for i, region in enumerate(regions):
        points = [(x * sx, y * sy) for x, y in region.points()]
        over = [
            (round(x, 1), round(y, 1)) for x, y in points
            if x > width + _PX_SLACK or y > height + _PX_SLACK
        ]
        if over:
            raise _bad(REFERENCE_REGION_OFF_PAGE.format(
                field=f"regions[{name!r}][{i}]", width=width, height=height, at=over[0]))
        converted.append({"kind": region.kind, "points": [[x, y] for x, y in points]})
    return converted


def _caller_regions(model: ReferenceRequest, src: _Source) -> None:
    """The caller's regions over whatever ``from_job`` supplied, converted to page pixels
    and checked against the page."""
    try:
        model.check_keys([c.name for c in src.criteria])
    except ValueError as exc:
        raise _bad(f"Invalid reference: {exc}")
    for name, regions in model.regions.items():
        entry = src.supplied.setdefault(name, {})
        entry["regions"] = _regions_px(name, regions, model.region_units, src.width, src.height)
        entry["regions_source"] = "caller"


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.post("/references", status_code=202, openapi_extra=_OPENAPI)
async def create_reference(request: Request):
    """Save a worked example. Returns 202 with the reference id and the job
    that builds it; poll ``GET /references/{id}`` until ``status`` is
    "ready" or "failed".

    A full queue (CLASSIFIER_QUEUE_LIMIT) is a 429 + Retry-After, checked
    first (``queue.check_room``, before the body is read) and again at
    registration (``queue.admit``) — which comes BEFORE the reference row,
    so a refused submit leaves no reference, no job and no payload.
    """
    await queue.check_room("reference")
    content_type = (request.headers.get("content-type") or "").lower()
    if content_type.startswith(("multipart/form-data", "application/x-www-form-urlencoded")):
        model, upload = await _from_form(request)
    elif content_type.startswith("application/json") or not content_type:
        model, upload = await _from_json(request)
    else:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported Content-Type {content_type!r}: send application/json "
                   "or multipart/form-data",
        )

    existing = await reference_registry.count()
    if existing >= REFERENCE_MAX_COUNT:
        raise HTTPException(
            status_code=409,
            detail=f"{existing} references exist, the CLASSIFIER_REFERENCE_MAX_COUNT cap "
                   f"({REFERENCE_MAX_COUNT}); DELETE some before saving more",
        )

    if model.document is not None:
        assert upload is not None
        src = _resolve_document(model, upload)
        if src.kind == "svg" and config.SVG_FETCH_IMAGES:
            # At submit, like /assess: the creation job never fetches.
            src.raw, src.document_warnings = await resolve_svg_images(src.raw)
    else:
        src = await _resolve_from_job(model)
        if model.criteria is None:
            # The job's own criteria: their options.model must see images too.
            try:
                check_model_rules(src.criteria, model.model, require_vision=True)
            except ValueError as exc:
                raise _bad(f"Invalid reference: the job's criteria: {exc}")
    _caller_regions(model, src)

    reference_id = new_reference_id()
    # The job row first ("staging", the authoritative queue-limit check):
    # a 429 here leaves nothing behind — the reference row is created next.
    job_id = await queue.admit(
        ClassifierMetadata(
            type="reference", request_id=request_id_var.get("-"), reference_id=reference_id,
        ),
        "reference",
    )
    await reference_registry.create(
        reference_id,
        source_kind=src.source["kind"],
        job_id=job_id,
        title=model.title,
        description=model.description,
        tags=model.tags or [],
        source_job_id=src.source.get("job_id"),
        source_item=src.source.get("item"),
    )
    payload = build_reference_payload(
        reference_id=reference_id,
        job_id=job_id,
        document=SubmittedDocument(
            raw=src.raw, filename=src.filename, content_type=src.declared,
            kind=src.kind, pages=src.pages, warnings=list(src.document_warnings),
        ),
        page=src.page,
        criteria=src.criteria,
        supplied=src.supplied,
        source=src.source,
        model=model.model,
    )
    try:
        depth = await queue.enqueue(job_id, payload)
    except Exception:
        await reference_registry.fail(reference_id, "could not persist the creation job's payload")
        await refresh_gauges()
        raise HTTPException(status_code=500, detail="Could not persist job payload")
    jobs_total.labels(type="reference", status="pending").inc()
    await refresh_gauges()
    logger.info(
        "references: queued %s (job_id=%s, %s, %d criteria, %d supplied) queue_depth=%d",
        reference_id, job_id, src.source["kind"], len(src.criteria), len(src.supplied), depth,
    )
    return JSONResponse(
        status_code=202,
        content={"reference_id": reference_id, "status": "pending", "job_id": job_id},
    )


@router.get("/references")
async def list_references(
    status: Optional[str] = Query(default=None, description="pending | ready | failed"),
    tag: Optional[str] = Query(default=None, description="Only references with this tag."),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """Reference summaries, newest first."""
    if status is not None and status not in STATUSES:
        raise _bad(f"status must be one of {', '.join(STATUSES)}; got {status!r}")
    refs, total = await reference_registry.list(status=status, tag=tag, limit=limit, offset=offset)
    return {
        "references": [r.summary() for r in refs],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


async def _get_or_404(reference_id: str):
    ref = await reference_registry.get(reference_id) if is_reference_id(reference_id) else None
    if ref is None:
        raise HTTPException(status_code=404, detail=f"no reference {reference_id!r}")
    return ref


def _full(ref) -> dict[str, Any]:
    files = [
        {**f, "url": file_url(ref.id, f["name"])} for f in reference_files.list(ref.id)
    ]
    return {**ref.summary(), "record": ref.record, "files": files}


@router.get("/references/{reference_id}")
async def get_reference(reference_id: str):
    """One reference: its summary, the record, and its file URLs."""
    return _full(await _get_or_404(reference_id))


@router.get("/references/{reference_id}/files/{name}")
async def get_reference_file(reference_id: str, name: str):
    """One file of a reference. The name must match the reference file grammar
    (``page.jpg``, ``working.jpg``, ``c.<slug>.jpg``, ``regions.json``,
    ``record.json``) before the disk is touched — 400 otherwise."""
    if not FILE_NAME_RE.match(name or ""):
        raise _bad(
            f"{name!r} is not a reference file name (page.jpg, working.jpg, "
            "c.<slug>.jpg, regions.json, record.json)"
        )
    ref = await _get_or_404(reference_id)
    raw = reference_files.open(ref.id, name)
    if raw is None:
        detail = (
            f"reference {ref.id!r} is {ref.status}; its files are written when it is ready"
            if ref.status != "ready" else f"reference {ref.id!r} has no file {name!r}"
        )
        raise HTTPException(status_code=404, detail=detail)
    return Response(content=raw, media_type=content_type_for(name))


def _caller_expected(name: str, c: CriterionInput, answer: AnswerPatch) -> dict[str, Any]:
    """A PATCH ``answers`` entry → the criterion's expected answer (``source: "caller"``),
    validated against the REFERENCE criterion ``c``'s answer type: the one field it takes
    (``config.REFERENCE_PATCH_ANSWER_FIELD``) — a rating's score (stored on its verdict's
    side of each line), a hits count (0..CLASSIFIER_HITS_CAP, by its model;
    ``censored`` false: the caller states the count), a label among its labels
    (``llm.answers.label_key``, stored in the criterion's own spelling), a value parsed as
    its format (``llm.answers.read_stated_value``, the parser a value answer uses; null = not
    on the page). The verdict and score are derived under ``c``'s own pass block, as its
    evaluator judges them (``units``); a choice / levels without ``pass.labels`` has none.

    Raises:
        HTTPException: 400 — another type's field, a label it does not have, a value that
            does not parse.
    """
    type_ = c.answer_type()
    opts = c.resolved_options()
    resolved = opts.get("answer") or {}
    sent = answer.field()
    if sent != REFERENCE_PATCH_ANSWER_FIELD[type_]:
        raise _bad("Invalid patch: " + REFERENCE_PATCH_WRONG_FIELD.format(
            name=name, what=REFERENCE_PATCH_ANSWERS_WHAT[type_].format(
                kind=resolved.get("kind"), format=resolved.get("format")),
            accepts=REFERENCE_PATCH_ACCEPTS[type_], field=sent,
        ))
    if type_ == "rating":
        block = answering.rating_pass(c.type, opts)
        score = rounding.as_number(answer.score, banding.rating_lines(block))
        verdict = units_judging.judge_rating(answer.score, block)
        stated: dict[str, Any] = {"type": "rating", "score": score}
    elif type_ == "hits":
        if c.type == "text":
            # The text rubric — no match ratio was stated, so a count under pass.min is a miss.
            score, verdict = units_judging.judge_hits_text(answer.count, None, opts)
        else:
            score, verdict = units_judging.judge_hits_llm(
                answer.count, answering.pass_block(c.type, opts),
            )
        stated = {"type": "hits", "count": answer.count, "censored": False}
    elif type_ == "label":
        labels = answering.labels_of(resolved) or []
        wanted = llm_answers.label_key(answer.label)
        label = next((x for x in labels if llm_answers.label_key(x) == wanted), None)
        if label is None:
            raise _bad("Invalid patch: " + REFERENCE_PATCH_LABEL_UNKNOWN.format(
                name=name, label=answer.label, labels=labels))
        block = answering.pass_block(c.type, opts)
        if block is None:
            score, verdict = None, None
        else:
            score, verdict = units_judging.judge_label(1.0 if label in block["labels"] else 0.0)
        stated = {"type": "label", "kind": resolved.get("kind"), "label": label}
    else:
        fmt = resolved.get("format")
        try:
            _, value, found = llm_answers.read_stated_value(answer.value, fmt)
        except llm_answers.ValueUnparsed as exc:
            raise _bad("Invalid patch: " + REFERENCE_PATCH_VALUE_UNPARSED.format(
                name=name, format=fmt, why=exc))
        score, verdict = units_judging.judge_value(found)
        stated = {"type": "value", "format": fmt, "value": value, "found": found}
    return {
        "answer": stated,
        "verdict": verdict,
        "score": score,
        "reason": answer.reason,
        "reason_source": "caller" if answer.reason is not None else None,
        "source": "caller",
    }


def _edited(ref, patch: ReferencePatch) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """A copy of ``ref.record`` with the patch's record fields applied — each named
    criterion's ``input.key`` (``criteria_keys``), ``expected`` and ``usable``
    (``answers``), ``regions`` and ``region_source`` (``regions``, in page pixels) — and the
    entries whose regions changed (their composites to draw again). Nothing else moves: the
    criteria's questions, ``observed``, slugs, the page.

    Raises:
        HTTPException: 409 the reference is not ready (a pending one has no criteria yet, a
            failed one never will) or a criterion no longer validates on this container;
            400 a name that is not one of its criteria, keys that would no longer be
            unique, an answer its criterion does not take, a region off the page.
    """
    fields = patch.record_fields()
    if ref.status != "ready" or not isinstance(ref.record, dict):
        raise HTTPException(status_code=409, detail=REFERENCE_PATCH_NOT_READY.format(
            id=ref.id, status=ref.status, fields=" / ".join(fields)))
    record = copy.deepcopy(ref.record)
    entries = record.get("criteria") or {}
    for edit in fields:
        unknown = sorted(name for name in getattr(patch, edit) if name not in entries)
        if unknown:
            raise _bad("Invalid patch: " + REFERENCE_PATCH_NOT_CRITERIA.format(
                field=edit, unknown=unknown, id=ref.id, known=sorted(entries)))
    for name, key in (patch.criteria_keys or {}).items():
        entries[name]["input"] = {**(entries[name].get("input") or {}), "key": key}
    criteria: dict[str, CriterionInput] = {}
    for name, entry in entries.items():
        try:
            criteria[name] = CriterionInput.model_validate(entry.get("input") or {})
        except ValidationError as exc:
            raise HTTPException(status_code=409, detail=REFERENCE_PATCH_STALE_CRITERION.format(
                id=ref.id, name=name, why=validation.validation_message(exc)))
    if patch.criteria_keys:
        try:
            check_unique_keys(list(criteria.values()))
        except ValueError as exc:
            raise _bad(f"Invalid patch: criteria_keys: {exc}")
    for name, answer in (patch.answers or {}).items():
        entry = entries[name]
        entry["expected"] = None if answer is None else _caller_expected(name, criteria[name], answer)
        entry["usable"] = bool(entry.get("guides") and entry["expected"] is not None)
    redraw: dict[str, dict[str, Any]] = {}
    if patch.regions:
        page = PageGeometry.from_dict((record.get("page") or {}).get("geometry") or {})
        for name, regions in patch.regions.items():
            entry = entries[name]
            px = _regions_px(name, regions, patch.region_units, page.width, page.height)
            entry["regions"] = stored_regions(px, name, "caller", page)
            entry["region_source"] = "caller" if entry["regions"] else "whole_page"
            if entry.get("composite"):      # a criterion the model does not answer has none
                redraw[name] = entry
    return record, redraw


def _patch_refused(exc: ValidationError) -> str:
    """A refused ``ReferencePatch`` as its 400 detail — an unknown TOP-LEVEL key names the
    editable fields (an unknown key inside an ``answers`` entry is that entry's own)."""
    message = validation.validation_message(exc)
    if any(e.get("type") == "extra_forbidden" and len(e.get("loc") or ()) == 1
           for e in exc.errors()):
        message += REFERENCE_PATCH_UNKNOWN_KEY
    return f"Invalid patch: {message}"


@router.patch("/references/{reference_id}")
async def patch_reference(reference_id: str, request: Request):
    """Edit the title, description or tags, and — on a READY reference — each named
    criterion's ``key`` (``criteria_keys``), expected answer (``answers``) or regions
    (``regions`` + ``region_units``, its composite drawn again). Everything is checked
    before anything is written (``_edited``); then ONE row update, then the files. The
    criteria and the page are fixed."""
    ref = await _get_or_404(reference_id)
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise _bad(f"Request body is not valid JSON: {exc}")
    if not isinstance(body, dict):
        raise _bad("Request body must be a JSON object")
    try:
        patch = ReferencePatch.model_validate(body)
    except ValidationError as exc:
        raise _bad(_patch_refused(exc))
    fields = patch.model_fields_set
    record: Any = UNSET
    composites: dict[str, bytes] = {}
    if patch.record_fields():
        record, redraw = _edited(ref, patch)
        if redraw:
            working = reference_files.open(ref.id, WORKING_FILE)
            geometry = PageGeometry.from_dict(record["page"]["geometry"])
            try:
                if working is None:
                    raise ValueError("no working image")
                composites = await asyncio.to_thread(
                    redraw_composites, working, geometry, redraw
                )
            except ValueError:
                raise HTTPException(
                    status_code=409, detail=REFERENCE_PATCH_NO_WORKING_IMAGE.format(id=ref.id)
                )
    ref = await reference_registry.update_meta(
        reference_id,
        title=patch.title if "title" in fields else UNSET,
        description=patch.description if "description" in fields else UNSET,
        tags=patch.tags if "tags" in fields else UNSET,
        record=record,
    )
    if ref is None:  # deleted between the two calls
        raise HTTPException(status_code=404, detail=f"no reference {reference_id!r}")
    if record is not UNSET:
        # The files follow the row: the redrawn composites, record.json (the record's copy
        # the files route serves) and, after a regions edit, regions.json.
        for name, data in composites.items():
            reference_files.write(ref.id, name, data)
        reference_files.write_json(ref.id, RECORD_FILE, ref.record)
        if patch.regions:
            reference_files.write_json(ref.id, REGIONS_FILE, regions_document(
                ref.id, ref.record["page"]["geometry"], ref.record["criteria"]))
        logger.info("references: %s patched %s", ref.id, ", ".join(patch.record_fields()))
    return _full(ref)


@router.delete("/references/{reference_id}", status_code=204)
async def delete_reference(
    reference_id: str,
    force: bool = Query(
        default=False,
        description="Delete even while a queued or running job uses it; that job's "
                    "criteria then fail on the missing reference.",
    ),
):
    """Delete a reference and its files. 409 while a job that has not finished
    uses it (its creation job, or an /assess listing it), unless ``force``."""
    ref = await _get_or_404(reference_id)
    if not force:
        using = await reference_registry.jobs_using(
            ref.id, include_creation=ref.status == "pending"
        )
        if using:
            raise HTTPException(
                status_code=409,
                detail=f"reference {ref.id!r} is in use by job(s) {using} that have not "
                       "finished; wait for them, or DELETE with ?force=true",
            )
    await reference_registry.delete(ref.id)
    reference_files.delete(ref.id)
    await refresh_gauges()
    logger.info("references: deleted %s%s", ref.id, " (forced)" if force else "")
    return Response(status_code=204)
