"""The reference row, its id and file-name grammar, and what the model answers.

    Reference            one row of ``reference_examples``: the editable
                         metadata (title, description, tags), where it came
                         from (a document page, or an /assess job's item), its
                         creation job, its status, and — once ready — the
                         ``record``.
    new_reference_id()   ``r`` + 12 hex.
    is_reference_id()    the id grammar, checked before any lookup or path.
    composite_name()     ``c.<slug>.jpg`` — one criterion's example image.
    FILE_NAME_RE         every file a reference directory may hold; the files
                         route refuses anything else BEFORE touching the disk.
    guides()             whether the model answers a criterion (an ``llm``
                         criterion — any answer type, any mode — or a ``cv``
                         name with no OpenCV detector whose fallback resolves
                         to the llm): the criteria a reference keeps an
                         example image for.
    fit()                whether a usable record entry is an example for a
                         criterion answering a given (resolved) answer, and
                         why not — THE fit rule (ZT-603 phase 7b): the same
                         answer type and kind, a choice / levels' label set,
                         a value's format.

Statuses: ``pending`` (its creation job has not finished), ``ready`` (the
record is written and usable), ``failed`` (``error`` says why). A pending
reference whose job is gone is reconciled to failed at startup
(``references.store.reconcile``).

The record, once ready (``RECORD_SCHEMA`` 2 — a schema-1 record is not read;
API.md § Deploying this version says to delete them first)::

    {"schema": 2,
     "page": {"kind", "filename", "page", "geometry", "working"},
     "criteria": {name: {"input", "slug", "guides", "composite", "regions",
                         "region_source", "expected", "observed", "usable"}},
     "source": {"kind": "document" | "from_job", "job_id", "item", "page"},
     "job_id": the creation job,
     "warnings": [...]}

``input`` is the criterion as validated (``CriterionInput.model_dump``) — as
sent: its mode, answer, box loop and ``key`` (the label ``references.resolve``
matches keyed criteria by; optional — a criterion without one is matched by
name). ``guides`` is whether the model answers it (:func:`guides`) — such a
criterion has a ``composite``.

``expected`` is the ANSWER KEY — what an example teaches — or None (no
example)::

    {"answer": {"type": "rating", "score"}
             | {"type": "hits", "count", "censored"}   # count a decimal for a reasoned guided mean
             | {"type": "label", "kind", "label"}
             | {"type": "value", "format", "value", "found"},
     "verdict": PASS | MARGINAL | FAIL | None,   # under the criterion's own pass block
     "score": 1-10 | None,
     "reason": str | None, "reason_source": "model" | "caller" | None,
     "source": "pipeline" | "caller"}

written from the observed answer at creation (``references.finalize``,
``source: "pipeline"``) and replaced by ``PATCH answers`` (``source:
"caller"``). ``observed`` is the creation run's (or the ``from_job`` job's)
WHOLE result for the page — the result's unit entry for the item (status,
score, verdict, confidence, reason, error, its whole ``detail``, …) plus the
answering ``method`` and the ``job_id`` — never edited; None when nothing ran.
``usable`` is ``guides`` and an expected answer. ``regions`` are in ORIGINAL
page pixels; ``region_source`` is ``caller`` | ``pipeline`` | ``whole_page``.

What a ready record's PATCH changes (``api.references.patch_reference``):
``input.key`` (``criteria_keys`` — how the reference is found), ``expected``
and ``usable`` (``answers``), and ``regions`` / ``region_source`` with the
composite drawn again (``regions``). The criteria and the page never change.

Process flow position: the bottom of the references package — imported by
every other module in it and by ``api.references``.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from typing import Any, Optional

from common.vision import slugify_criterion

from api.criterion_options import answer_unfit, stored_answer
from api.schemas import CriterionInput
from config import REFERENCE_UNFIT_UNREADABLE

RECORD_SCHEMA = 2

STATUSES: tuple[str, ...] = ("pending", "ready", "failed")

_ID_RE = re.compile(r"^r[0-9a-f]{12}$")

# page.jpg | working.jpg | c.<slug>.jpg | regions.json | record.json. A slug is
# common.vision's lowercase [a-z0-9-] ending in a 4-hex hash, so it can never
# contain a dot or a separator.
FILE_NAME_RE = re.compile(
    r"^(?:page\.jpg|working\.jpg|regions\.json|record\.json|c\.[a-z0-9][a-z0-9-]{0,63}\.jpg)$"
)

PAGE_FILE = "page.jpg"
WORKING_FILE = "working.jpg"
REGIONS_FILE = "regions.json"
RECORD_FILE = "record.json"


def new_reference_id() -> str:
    """A fresh id: ``r`` + 12 hex — never confusable with a 12-hex job id."""
    return "r" + secrets.token_hex(6)


def is_reference_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_ID_RE.match(value))


def composite_name(name: str) -> str:
    """``c.<slug>.jpg`` for criterion ``name``."""
    return f"c.{slugify_criterion(name)}.jpg"


def file_url(reference_id: str, name: str) -> str:
    """Where ``GET /references/{id}/files/{name}`` serves a file — relative,
    for the same reason job artifact URLs are (direct :8005 and the LiteLLM
    pass-through both reach it)."""
    return f"/references/{reference_id}/files/{name}"


def guides(c: CriterionInput) -> bool:
    """True when the model answers ``c`` — the criteria a reference is a worked example for,
    and keeps a composite for.

    ``llm`` always — every answer type, every mode (a fast readout's answer is an example
    like any other); ``cv`` only when no OpenCV detector matches the name and the resolved
    fallback is the llm (the fallback's answer has the llm shape). ``text`` / ``detector`` /
    an OpenCV-answered ``cv`` never — the model is not what answers them, so an example
    cannot steer them. Whether a request criterion CAN be guided is
    ``CriterionInput.guided_by_llm`` (every criterion the model answers); which stored
    examples fit it is :func:`fit`.
    """
    return c.answered_by_model()


def fit(entry: dict[str, Any], answer: dict[str, Any]) -> Optional[str]:
    """Why a USABLE record ``entry`` is not an example for a criterion whose RESOLVED answer is
    ``answer`` (``CriterionInput.resolved_answer``) — None when it fits (ZT-603 phase 7b, the
    user's rule; ``api.criterion_options.answer_unfit``): the same answer type and kind, a
    choice / levels the same label set (by ``llm.answers.label_key`` — order, meanings and
    ``pass.labels`` may differ), a value the same format; a rating never fits a typed criterion,
    nor the reverse. The entry's answer is its stored ``input``'s, resolved alone
    (``api.criterion_options.stored_answer``) — one that no longer validates does not fit. An
    entry that is not ``usable`` is no example at all (the caller skips it without a word)."""
    try:
        theirs = stored_answer(entry.get("input") or {})
    except ValueError as exc:
        return REFERENCE_UNFIT_UNREADABLE.format(error=str(exc).splitlines()[0])
    return answer_unfit(answer, theirs)


@dataclass
class Reference:
    """One ``reference_examples`` row."""

    id: str
    status: str
    source_kind: str
    created_at: str
    updated_at: str
    title: Optional[str] = None
    description: Optional[str] = None
    description_source: Optional[str] = None
    tags: list[str] = field(default_factory=list)
    job_id: Optional[str] = None
    source_job_id: Optional[str] = None
    source_item: Optional[int] = None
    error: Optional[str] = None
    record: Optional[dict[str, Any]] = None

    def criteria_summary(self) -> list[dict[str, Any]]:
        """``[{name, key, type, guides, usable, answer, verdict, score, region_source}]`` —
        what the list endpoint shows without the full record: each criterion's expected
        answer in its type's own fields (``answer``: a rating's score, a hits count, a
        label, a value and whether it was found — None without an expected answer) and its
        verdict and score. ``key`` is None when unset."""
        entries = ((self.record or {}).get("criteria") or {})
        out = []
        for name, entry in entries.items():
            expected = entry.get("expected") or {}
            out.append({
                "name": name,
                "key": (entry.get("input") or {}).get("key"),
                "type": (entry.get("input") or {}).get("type"),
                "guides": bool(entry.get("guides")),
                "usable": bool(entry.get("usable")),
                "answer": expected.get("answer"),
                "verdict": expected.get("verdict"),
                "score": expected.get("score"),
                "region_source": entry.get("region_source"),
            })
        return out

    def summary(self) -> dict[str, Any]:
        """The list endpoint's row: everything but the record body."""
        return {
            "reference_id": self.id,
            "status": self.status,
            "title": self.title,
            "description": self.description,
            "description_source": self.description_source,
            "tags": list(self.tags),
            "job_id": self.job_id,
            "source": {
                "kind": self.source_kind,
                "job_id": self.source_job_id,
                "item": self.source_item,
            },
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "criteria": self.criteria_summary(),
        }
