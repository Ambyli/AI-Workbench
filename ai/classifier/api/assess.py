"""POST /assess — the one analysis endpoint. Submit, don't wait. And POST
/assess/validate, its dry run, which analyses nothing.

One route, two encodings, ONE model. The handler branches on Content-Type
only to get the request into ``api.schemas.AssessRequest``; from there on a
JSON caller and a multipart caller take exactly the same path:

    application/json     {"documents": [{"type": "base64"|"url"|"text",
                          "data": "...", "filename": "..."}, ...],
                          "criteria": [...]}
                         — or the one-document shorthand {"document": {...}}.
                         Both keys at once is a 400.
    multipart/form-data  repeated `file` parts and/or repeated `text` fields,
                          in form order, plus a `criteria` field holding the same JSON array
                          and an optional `references` field (a JSON array of
                          reference ids, the word ``auto``, or the JSON
                          ``{"auto": true, ...}`` object), and an optional
                          `model` field (a registry id, GET /models).

Either way, an omitted ``criteria`` is genuinely omitted — the multipart path
does not fill in the defaults itself — so the model can tell "the caller
sent none" from "the caller sent these": with explicit ``references`` the
listed references' criteria are inherited; without, the four default
quality criteria apply.

Then, before anything is queued — every one of these is a 400 on THIS
request rather than a job that fails in a worker a minute later:

  0. (first of all, before the body is read) room in the queue:
     ``queue.check_room`` — at CLASSIFIER_QUEUE_LIMIT open jobs it is a 429
     with a Retry-After, and none of the work below is done;
  1. validate the request (per-type options, caps, text patterns, unique
     names, dependencies on criteria with a verdict, cycles, the static
     reference rules, the ``model``
     / ``options.model`` ids and what each criterion's effective model can
     do — boxes and references need vision, ``options.mode: "fast"`` /
     ``"adaptive"`` need a ``fast:`` block (and a label answer labels the
     readout can name, a hits answer a readout path), adaptive an available escalation model; a
     request-level ``mode``, JSON or multipart, is a named 400) —
     ``AssessRequest``;
  1b. resolve ``references`` against the store (``references.resolve``):
     unknown ids 400, not-ready 409, inherited criteria merged and
     re-validated, the per-criterion example cap — the plan the worker
     follows rides in the payload.
     ``references: "auto"`` fixes its candidate POOL here (and the catalogue
     the worker's per-item selection call reads);
  2. resolve every document's bytes: decode base64, encode inline text, or
     fetch the URL (SSRF-checked by ``common.net``) — at submit, because
     step 3 needs them;
  3. detect each document's kind from its bytes
     (``common.documents.detect_kind``) and count its pages — a PDF's page
     count is read from the cross-reference table without rendering, every
     other kind (an SVG included) is one page. The sum is the job's ITEM
     count, capped at CLASSIFIER_MAX_ITEMS inclusively; over it is a 400
     naming each document's pages. A ``detector``
     criterion is refused when DETECTOR_URL is unset; a criterion on a
     text-only model (or an
     adaptive one whose escalation model is text-only) is refused when a
     photo would give it no text (OCR off, or ``options.ocr: never``);
  3b. with CLASSIFIER_SVG_FETCH_IMAGES on, fetch each SVG's external
     ``<image>`` links and inline them (``analysis.resolve_svg_images``) —
     here, because the worker never touches the network. A link that cannot
     be fetched is blanked and becomes a ``documents[].warnings`` line; it
     never fails the request;
  4. register a job row in phase "staging" (``queue.admit`` — the
     authoritative queue-limit check, a 429 if the queue filled meanwhile),
     write the payload, flip the row to "pending", wake a worker —
     ``_enqueue`` — and return 202.

A criterion left out of the overall verdict is ``score: false`` here (it is
still evaluated, judged and reported in full).

POST /assess/validate — the dry run (``validate``): /assess's JSON body
without its documents (``api.schemas.AssessValidateRequest``: ``criteria``,
``references``, ``model``; a ``documents`` key is an unknown key, a 400 like
any other), JSON only (else 415, ``config.VALIDATE_JSON_ONLY``). It runs every
step above that needs no document, through the SAME functions, in the same
order — ``_json_object``, ``_validate`` (step 1: the request model's rules are
``api.schemas.CriteriaRequest``'s, the base both request models share),
``_resolve`` (step 1b, against the reference store) and ``_check_detector``
(step 3's one rule that reads no document) — so a request it accepts passes
those steps on /assess, and one it refuses gets /assess's own 400 / 409, byte
for byte. Not run: step 0 (it takes no queue slot: no ``check_room``, no
``admit``, nothing counts against CLASSIFIER_QUEUE_LIMIT), steps 2-3b (the
documents: URL fetches, kinds, page counts, the item cap, a text-only model on
a photo without OCR, SVG images) and step 4 (no job, no payload). No model is
called. A 200 says what /assess would run (``_dry_run``): the effective model
of the request and of each criterion, each criterion's ``options_used`` (what
the job's result echoes) and its readout scheme (``_readout`` — the scheme
functions the run itself calls), and the references plan's submit-time part
(``analysis.references.JobReferences.summary``, the job result's
``references`` block).

Process flow position: the top of the stack. Mounted by ``main``; hands work
to ``jobs.queue``.
"""

from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import dataclass
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.datastructures import UploadFile

from common.correlation.context import request_id_var
from common.documents import UnsupportedDocumentError, detect_kind, pdf_page_count
from common import validation

from analysis import load_input_bytes, resolve_svg_images, validate_content_type
from analysis.references import JobReferences
from api.schemas import (
    AssessRequest,
    AssessValidateRequest,
    ClassifierMetadata,
    CriteriaRequest,
    CriterionInput,
    DocumentInput,
)
# A module, not names: SVG_FETCH_IMAGES is read at call time, so a test (or a
# future live-reload) can flip it without re-importing this module.
import config
from config import (
    MAX_ITEMS,
    MODE_NOT_REQUEST_LEVEL,
    TEXT_ONLY_MODEL_ROLES,
    VALIDATE_BODY_NOT_OBJECT,
    VALIDATE_JSON_ONLY,
    VALUE_FAST_MAX_TOKENS,
)
from cv import get_detector
# A module, not names: is_configured() reads DETECTOR_URL at call time.
from detector import client as detector_client
from jobs.payloads import SubmittedDocument, build_assess_payload
from jobs.queue import queue
from llm import answers as llm_answers
# A module, not names: the registry is looked up at call time (tests swap it).
from llm import models as llm_models
from llm.models import ModelSpec
from metrics import jobs_total
from references.resolve import ReferenceResolutionError, RequestT, Resolved, resolve_references
from references.store import reference_registry
from scoring.settings import FAST_DIGITS
from service.log import logger
from units import answering

router = APIRouter(tags=["assess"])

# Multipart fields this endpoint reads. `file` / `text` may repeat —
# each occurrence is one document, in form order. Anything else is an unknown
# form field (a 400 naming it).
_FORM_FIELDS = {"file", "text", "criteria", "references", "model"}

# Documented request bodies for the OpenAPI page. The route reads the raw
# request (it has to, to accept two encodings on one path), so FastAPI
# cannot infer them.
_OPENAPI = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {"schema": AssessRequest.model_json_schema()},
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "file": {"type": "array",
                                 "items": {"type": "string", "format": "binary"},
                                 "description": "JPEG, PNG, PDF (any page count), SVG, .txt "
                                                "or .docx — repeat the part for more documents"},
                        "text": {"type": "array", "items": {"type": "string"},
                                 "description": "Inline text documents — repeat for more"},
                        "criteria": {"type": "string",
                                     "description": "JSON array of criterion objects"},
                        "references": {"type": "string",
                                       "description": "JSON array of reference ids, "
                                                      "'auto', or a JSON {\"auto\": true, ...}"},
                        "model": {"type": "string",
                                  "description": "The job's model: a registry id from "
                                                 "GET /models (default: the registry's)"},
                    },
                }
            },
        },
    }
}
# The dry run's: JSON only — /assess's JSON body without its documents.
_VALIDATE_OPENAPI = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": AssessValidateRequest.model_json_schema()}},
    }
}

# The job result's `references` keys the submit decides (JobReferences.summary), which the dry
# run reports; the run adds the rest — `resolved` (under auto, what each page's selection
# kept), `selection`, `calls`, `selection_calls`.
_PLAN_KEYS = ("mode", "requested", "pool", "pool_truncated", "inherited", "criteria")


@dataclass
class _Upload:
    """One document as submitted: its bytes and what the caller called it."""

    raw: bytes
    filename: str
    declared: Optional[str]


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=detail)


async def _json_object(request: Request, not_object: str) -> dict:
    """A JSON body that must be an object — /assess's and its dry run's (``not_object``: each
    route's own 400 for valid JSON that is not one)."""
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise _bad(f"Request body is not valid JSON: {exc}")
    if not isinstance(body, dict):
        raise _bad(not_object)
    return body


def _validate(body: Any, model: type[CriteriaRequest] = AssessRequest) -> CriteriaRequest:
    """Step 1: ``body`` as ``model`` — /assess's ``AssessRequest``, or its dry run's
    ``AssessValidateRequest``; every rule but the documents' is their shared base's
    (``api.schemas.CriteriaRequest``), and a refusal is ONE 400 either way."""
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        raise _bad(f"Invalid request: {validation.validation_message(exc)}")


def _json_filename(doc: DocumentInput) -> str:
    """The filename recorded for a JSON document: given, derived, or a placeholder."""
    if doc.filename:
        return doc.filename
    if doc.type == "url":
        return doc.data.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1][:120] or "download"
    if doc.type == "text":
        return "inline.txt"
    return "inline"


async def _from_json(request: Request) -> tuple[AssessRequest, list[_Upload]]:
    """JSON body → (model, one upload per document, in order)."""
    body = await _json_object(
        request, "Request body must be a JSON object with 'documents' and 'criteria'")
    model = _validate(body)
    uploads = []
    for doc in model.documents:
        raw = await load_input_bytes(doc.data, doc.type)
        uploads.append(_Upload(raw=raw, filename=_json_filename(doc), declared=None))
    return model, uploads


async def _from_form(request: Request) -> tuple[AssessRequest, list[_Upload]]:
    """Multipart form → the SAME model, each upload a base64 document."""
    form = await request.form()
    keys = list(form.keys())
    if "mode" in keys:
        raise _bad(f"Invalid request: {MODE_NOT_REQUEST_LEVEL}")
    unknown = sorted({k for k in keys if k not in _FORM_FIELDS})
    if unknown:
        raise _bad(
            f"Unknown form field(s) {unknown}; expected 'file' parts and/or 'text' "
            "fields, and 'criteria'"
        )
    if len(form.getlist("criteria")) > 1:
        raise _bad("Send 'criteria' once — one JSON array covers every document")
    if len(form.getlist("references")) > 1:
        raise _bad("Send 'references' once — one JSON array of reference ids")
    if len(form.getlist("model")) > 1:
        raise _bad("Send 'model' once — one registry id for the job (GET /models)")

    uploads: list[_Upload] = []
    documents: list[dict] = []
    for key, value in form.multi_items():
        if key == "file":
            if isinstance(value, str):
                raise _bad(
                    "'file' must be a file part, not a plain form value "
                    "(use 'text' for inline text)"
                )
            validate_content_type(value.content_type)
            raw = await value.read()
            if not raw:
                raise _bad(f"Empty document file {value.filename or '(unnamed)'!r}")
            filename = value.filename or "upload"
            uploads.append(_Upload(raw=raw, filename=filename, declared=value.content_type))
            documents.append({
                "type": "base64",
                "data": base64.b64encode(raw).decode("ascii"),
                "filename": filename,
            })
        elif key == "text":
            text = value if isinstance(value, str) else (await value.read()).decode("utf-8")
            if not text:
                raise _bad("A 'text' field is empty; drop it or give it the document text")
            uploads.append(_Upload(raw=text.encode("utf-8"), filename="inline.txt", declared=None))
            documents.append({"type": "text", "data": text, "filename": "inline.txt"})
    if not uploads:
        raise _bad(
            "No document. Send each file as a 'file' multipart part, or inline "
            "text as a 'text' field; either may repeat."
        )

    body: dict[str, Any] = {"documents": documents}
    raw_criteria = form.get("criteria")
    # Omitted stays omitted: the model's default (or, with references, the
    # inherited criteria) applies, and `criteria_given()` can tell.
    if raw_criteria is not None:
        try:
            body["criteria"] = json.loads(str(raw_criteria))
        except json.JSONDecodeError as exc:
            raise _bad(
                f"'criteria' is not valid JSON: {exc}. Expected a JSON array, e.g. "
                '[{"name": "has solar panels", "type": "llm", "options": {"hint": "presence"}}]'
            )
    raw_references = form.get("references")
    if raw_references is not None:
        text = str(raw_references).strip()
        if text == "auto":
            body["references"] = "auto"
        else:
            try:
                body["references"] = json.loads(text)
            except json.JSONDecodeError as exc:
                raise _bad(
                    f"'references' is not valid JSON: {exc}. Expected a JSON array of "
                    'reference ids, e.g. ["r0123456789ab"], or the word auto'
                )
    raw_model = form.get("model")
    if raw_model is not None:
        if not isinstance(raw_model, str):
            raise _bad("'model' must be a plain form value (a registry id), not a file")
        body["model"] = raw_model.strip()
    model = _validate(body)
    return model, uploads


async def _resolve(model: RequestT) -> Resolved[RequestT]:
    """Step 1b: the store-checked reference rules; the (maybe inherited) request and
    the worker's plan."""
    try:
        resolved = await resolve_references(model, reference_registry)
    except ReferenceResolutionError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail)
    return resolved


def _label(index: int, filename: str) -> str:
    return f"#{index} {filename}"


def _check_detector(model: CriteriaRequest) -> None:
    """Step 3's one rule that reads no document: a criterion the open-vocabulary detector
    answers (``detector``, or a ``cv`` name no OpenCV detector has, with ``fallback:
    "detector"``) needs DETECTOR_URL. Called by ``_check_documents`` where it always ran
    (after the item cap) and by the dry run."""
    if not detector_client.is_configured():
        needs = [
            c.name
            for c in model.criteria
            if c.type == "detector"
            or (c.type == "cv" and c.options.fallback == "detector" and get_detector(c.name) is None)
        ]
        if needs:
            raise _bad(
                f"criteria {needs} need the open-vocabulary detector, and this container "
                "has none configured (DETECTOR_URL is empty). Use type 'llm', or omit "
                "options.fallback so a cv criterion falls back to the llm."
            )


def _check_documents(model: AssessRequest, uploads: list[_Upload]) -> list[SubmittedDocument]:
    """Kind and page count per document, the item cap, and the rules that
    depend on what was uploaded. Returns one ``SubmittedDocument`` each."""
    submitted: list[SubmittedDocument] = []
    for index, up in enumerate(uploads):
        try:
            kind = detect_kind(up.raw, filename=up.filename, content_type=up.declared)
        except UnsupportedDocumentError as exc:
            logger.warning("assess: rejected document %s: %s", _label(index, up.filename), exc)
            raise _bad(f"document {_label(index, up.filename)}: {exc}")
        pages = 1
        if kind == "pdf":
            try:
                pages = pdf_page_count(up.raw)
            except UnsupportedDocumentError as exc:
                raise _bad(f"document {_label(index, up.filename)}: {exc}")
            if pages < 1:
                raise _bad(f"document {_label(index, up.filename)}: the PDF has no pages")
        submitted.append(SubmittedDocument(
            raw=up.raw, filename=up.filename, content_type=up.declared, kind=kind, pages=pages,
        ))

    total = sum(d.pages for d in submitted)
    if total > MAX_ITEMS:
        breakdown = ", ".join(
            f"{_label(i, d.filename)}: {d.pages} page{'s' if d.pages != 1 else ''}"
            for i, d in enumerate(submitted)
        )
        raise _bad(
            f"too many items: {total} pages across {len(submitted)} document(s) exceeds "
            f"CLASSIFIER_MAX_ITEMS={MAX_ITEMS} ({breakdown}). Every page of every "
            "document is one item; split the request."
        )

    _check_detector(model)

    # A text-only model reads a page's text layer and nothing else. A photo
    # (kind "image") has no native text, so with no OCR — the engine is off,
    # or the criterion's options.ocr is "never" — it would have nothing to
    # read. (A PDF or SVG page may carry native text, which is only known
    # once it is loaded; that case fails the unit at run time instead.) An
    # adaptive criterion's escalation model must answer its items too: a
    # text-only one is checked the same way.
    photos = [_label(i, d.filename) for i, d in enumerate(submitted) if d.kind == "image"]
    if photos:
        registry = llm_models.get_registry()
        no_ocr = not config.OCR_ENGINE or config.OCR_ENGINE == "none"
        blind_text = [
            f"{c.name!r} ({role} {spec.id!r})"
            for c in model.criteria
            if c.answered_by_model()
            and (no_ocr or c.resolved_options().get("ocr") == "never")
            for role, spec in (
                (TEXT_ONLY_MODEL_ROLES["model"], registry.resolve(c.model_id(model.model))),
                *(((TEXT_ONLY_MODEL_ROLES["escalation"], registry.escalation),)
                  if c.is_adaptive() else ()),
            )
            if not spec.vision
        ]
        if blind_text:
            raise _bad(
                f"criteria {blind_text} run on a text-only model, and the photo(s) "
                f"{photos} have no text for it to read without OCR (CLASSIFIER_OCR_ENGINE="
                f"{config.OCR_ENGINE or 'none'}, or options.ocr 'never'). Use a vision "
                "model, or OCR."
            )
    return submitted


async def _inline_svg_images(submitted: list[SubmittedDocument]) -> None:
    """Step 3b: each SVG's external images fetched and inlined, in place.

    A no-op unless CLASSIFIER_SVG_FETCH_IMAGES is on. Every SVG — and every
    image inside each — is fetched concurrently, so the added submit latency
    is about one CLASSIFIER_SVG_FETCH_TIMEOUT_S however many SVGs the request
    carries (one after another, 20 SVGs could hold the submit for 20 of
    them). In flight at once: at most CLASSIFIER_MAX_ITEMS ×
    CLASSIFIER_SVG_FETCH_MAX_IMAGES, both caps the submit already enforced.
    """
    if not config.SVG_FETCH_IMAGES:
        return
    svgs = [d for d in submitted if d.kind == "svg"]
    outcomes = await asyncio.gather(*(resolve_svg_images(d.raw) for d in svgs))
    for d, (raw, warnings) in zip(svgs, outcomes):
        d.raw = raw
        d.warnings.extend(warnings)


async def _enqueue(job_id: str, payload: dict) -> int:
    """Persist ``payload``, publish the job to the workers, return queue depth.

    The row was registered in phase "staging" so no worker can claim it
    before the payload exists. If the payload write fails the job is marked
    failed and the caller gets a 500 instead of a job that can never run.
    """
    try:
        return await queue.enqueue(job_id, payload)
    except Exception:
        # queue.enqueue already logged and marked the job failed
        raise HTTPException(status_code=500, detail="Could not persist job payload")


@router.post("/assess", status_code=202, openapi_extra=_OPENAPI)
async def assess(request: Request):
    """Submit an assessment job. Returns 202 with a job_id to poll.

    Accepts JSON or multipart (see the module docstring); both are parsed
    into the same ``AssessRequest``. Poll ``GET /jobs/{job_id}`` until
    ``phase`` is "completed", "failed" or "cancelled" (``POST
    /jobs/{job_id}/cancel``).

    A full queue (CLASSIFIER_QUEUE_LIMIT) is a 429 + Retry-After
    (``jobs.queue.QueueFullError``, answered by ``main``) — checked FIRST,
    before the body is read, so it costs no URL or SVG image fetch. A
    malformed request therefore gets its 429 while the queue is full and its
    400 on the retry.
    """
    await queue.check_room("assess")
    content_type = (request.headers.get("content-type") or "").lower()
    if content_type.startswith(("multipart/form-data", "application/x-www-form-urlencoded")):
        model, uploads = await _from_form(request)
    elif content_type.startswith("application/json") or not content_type:
        model, uploads = await _from_json(request)
    else:
        raise HTTPException(
            status_code=415,
            detail=(
                f"Unsupported Content-Type {content_type!r}: send application/json "
                "or multipart/form-data"
            ),
        )

    resolved = await _resolve(model)
    model = resolved.request
    submitted = _check_documents(model, uploads)
    await _inline_svg_images(submitted)
    logger.info(
        "assess: %d document(s) %s, %d item(s), criteria=%s",
        len(submitted),
        [f"{d.filename}({d.kind}, {d.pages}p)" for d in submitted],
        sum(d.pages for d in submitted),
        [f"{c.name}({c.type})" for c in model.criteria],
    )

    # The row, in "staging" — or a 429 when the queue filled up while this
    # request was being read (admit is the authoritative check; nothing is
    # written then).
    job_id = await queue.admit(
        ClassifierMetadata(
            type="assess",
            request_id=request_id_var.get("-"),
            # The ids this job reads, so DELETE /references/{id} can refuse
            # while it is queued or running. None (left out) without references.
            references=resolved.reference_ids or None,
        ),
        "assess",
    )
    depth = await _enqueue(
        job_id,
        build_assess_payload(
            model, submitted, job_id=job_id, references=resolved.plan, model=model.model,
        ),
    )
    jobs_total.labels(type="assess", status="pending").inc()
    logger.info("assess: queued job_id=%s queue_depth=%d", job_id, depth)
    return JSONResponse(status_code=202, content={"job_id": job_id, "phase": "pending"})


# ---------------------------------------------------------------------------
# POST /assess/validate — the dry run
# ---------------------------------------------------------------------------


def _readout(c: CriterionInput, spec: Optional[ModelSpec]) -> Optional[dict[str, Any]]:
    """How a criterion that starts with the readout (fast / adaptive: ``reads_out``) reads its
    answer on ``spec``, from the functions the run calls on the same entry
    (``analysis.llm_eval``'s ``_readout`` / ``_answer_readout``) — None for a reasoned
    criterion and for one no model answers:

      * a rating — one digit, ``scoring.settings.FAST_DIGITS`` (score = digit + FAST_SCORE_OFFSET);
      * a label — ``llm.answers.readout_scheme``: letters, digits when a label is itself a
        readout letter, number codes (``code_lo`` / ``code_hi``) above the entry's label_cap;
      * a hits count — ``llm.answers.hits_scheme``: one digit, or the number written out;
      * a value — written out, at most ``config.VALUE_FAST_MAX_TOKENS`` tokens (no scheme).

    The submit check (``check_model_rules``) already refused every scheme that cannot be
    read, so none raises here."""
    if spec is None or not c.reads_out():
        return None
    answer = c.resolved_options()["answer"]
    if answering.is_value(answer):
        return {"kind": "written", "max_tokens": VALUE_FAST_MAX_TOKENS}
    if answering.is_hits(answer):
        hits = llm_answers.hits_scheme(answer, spec.fast)
        return {"kind": hits.kind, "cap": hits.cap, "need": hits.need}
    if answering.is_label(answer):
        scheme = llm_answers.readout_scheme(answer, spec.fast)
        out: dict[str, Any] = {"kind": scheme.kind, "symbols": list(scheme.symbols)}
        if scheme.code_lo is not None:
            out.update(code_lo=scheme.code_lo, code_hi=scheme.code_hi)
        return out
    return {"kind": "digits", "symbols": list(FAST_DIGITS)}


def _dry_run(resolved: Resolved) -> dict[str, Any]:
    """The dry run's 200: what /assess would run for ``resolved`` (the request after its
    references were resolved — inherited criteria included): the request's effective model,
    then per criterion its effective model (None when no model answers it), its
    ``options_used`` (``CriterionInput.resolved_options``, what the job's result echoes) and
    its readout (``_readout``); and the references plan's submit-time part (``_PLAN_KEYS`` of
    ``JobReferences.summary``, the job result's ``references`` block), None without
    references."""
    registry = llm_models.get_registry()
    request = resolved.request
    criteria = []
    for c in request.criteria:
        spec = registry.resolve(c.model_id(request.model)) if c.answered_by_model() else None
        criteria.append({
            "name": c.name,
            "model": None if spec is None else spec.id,
            "options_used": c.resolved_options(),
            "readout": _readout(c, spec),
        })
    references = None
    if resolved.plan is not None:
        summary = JobReferences(plan=resolved.plan).summary()
        references = {key: summary[key] for key in _PLAN_KEYS}
    return {
        "model": registry.resolve(request.model).id,
        "criteria": criteria,
        "references": references,
    }


@router.post("/assess/validate", status_code=200, openapi_extra=_VALIDATE_OPENAPI)
async def validate(request: Request):
    """Check a request as POST /assess would, without documents: 200 with what it would run
    (``_dry_run``), or /assess's own 400 / 409 (module docstring).

    No job, no queue slot (``queue.check_room`` / ``admit`` are never called, so a full queue
    does not refuse it and it never counts toward CLASSIFIER_QUEUE_LIMIT), no model call, no
    network: it reads the running process's registry and the reference store."""
    content_type = (request.headers.get("content-type") or "").lower()
    if content_type and not content_type.startswith("application/json"):
        raise HTTPException(
            status_code=415, detail=VALIDATE_JSON_ONLY.format(content_type=content_type))
    model = _validate(await _json_object(request, VALIDATE_BODY_NOT_OBJECT), AssessValidateRequest)
    resolved = await _resolve(model)
    _check_detector(resolved.request)
    logger.info(
        "assess/validate: valid — criteria=%s references=%s",
        [f"{c.name}({c.type})" for c in resolved.request.criteria],
        resolved.reference_ids or None,
    )
    return JSONResponse(status_code=200, content=_dry_run(resolved))
