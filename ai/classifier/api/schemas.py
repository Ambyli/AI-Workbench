"""Pydantic request models for the classifier API.

One request shape, accepted two ways and parsed into ONE model, so a JSON
caller and a multipart caller can never be treated differently:

  POST /assess
    AssessRequest
      ├── documents : list[DocumentInput]   — each base64 | url | text
      │   (document : DocumentInput         — the one-item shorthand)
      └── criteria  : list[CriterionInput]  — what to evaluate

    JSON body:  {"documents": [{...}, ...], "criteria": [...]}, or
                {"document": {...}, "criteria": [...]} — a single document is
                a one-item list; sending both keys is a 400.
    multipart:  repeated `file` parts and/or
                repeated `text` fields, plus a `criteria` field holding the
                same JSON array. ``api.assess`` turns each upload into a
                base64 DocumentInput and validates the SAME AssessRequest.

  POST /assess/validate — the dry run: /assess's JSON body without its documents
    AssessValidateRequest
      └── criteria, references, model — the same three fields

    Every rule on the criteria, the references and the model lives ONCE, on
    ``CriteriaRequest``, the base both request models share (its fields are
    declared once each, as ``RequestCriteria`` / ``RequestReferences`` /
    ``RequestModel``); AssessRequest adds the documents and their one rule
    (``_documents_rule``), which runs first, where it always ran.

A criterion's top level is only what every type shares — ``name``, ``type``,
``weight``, ``depends_on``, ``score`` (whether it counts toward the overall
weighted score and verdict — nothing else; ``analysis.weighting`` is its one
reader); everything type-specific is in
``options``, validated per type by ``api.criterion_options`` — ``mode``
included: a ``mode`` on the request or at a criterion's top level, and
``options.mode`` / ``options.escalate_below`` on a cv / text / detector
criterion, are each a named 400, and ``options.mode: "fast"`` /
``"adaptive"`` on a model without a ``fast:`` block (and adaptive with an
unavailable escalation model) is ``check_model_rules``'. So is
``options.answer`` on a cv / detector criterion (``config.ANSWER_FIXED_RATING``,
their fixed rating). An answer's rules that need the criterion (the labels
maximum, a choice / levels
without ``pass.labels`` — no verdict — only with ``score: false``, an ``up_to``
at or above ``pass.min`` and never with a ``mean`` level, a choice without a
verdict by ``mean`` only, adaptive on a non-default rating pass block only with
``escalate_below``) are ``CriterionInput``'s, a hits or label readout's scheme
on the effective model ``check_model_rules``'. ``options.reference.boxes`` on a cv criterion is a named
400 on its value (``config.BOX_OPTION_ON_CV``: its llm fallback never runs the box
loop); any other key a criterion's options model does not have is pydantic's
unknown-key 400. Seven questions are kept apart:
``answered_by_model()`` (the model rules apply), ``is_fast()`` /
``is_adaptive()`` (the one-token readout alone / with escalation;
``reads_out()`` either), ``reports_answer()`` (an llm hits, label or value answer —
``detail.answer``), ``has_verdict()`` (it has its OWN verdict — a property of
its resolved answer, never of ``score``: a rating, a hits count, a yesno and a
value always, a choice / levels only with ``pass.labels``), ``guided_by_llm()``
(references CAN guide it — every criterion the model answers, every mode and
answer type), and ``uses_references()`` (they DO, in this request: it can be
guided and has ``options.reference`` — a criterion is guided only on request);
``answer_type()`` is the unit it is judged in. The optional
``key`` is a caller's label used ONLY to match reference examples
(``references.resolve``): never shown to the model, never a file name, and
results, ``depends_on`` and prompts stay on ``name``. The
cross-criterion rules (unique names, dependencies that exist and have a
verdict, no cycles) are
checked here, on the request, so every one of them is a 400 at submit. Keys
may repeat on /assess; ``check_unique_keys`` is the reference-only rule.

``ClassifierMetadata`` is the other half of the shape: not a request body, but
the per-job blob stored in ``jobs.metadata`` and echoed by GET /jobs.

Process flow position: the bottom of the ``api`` package and the one module in
it that everything else imports — ``analysis``, ``llm``, ``regions`` and
``jobs`` all validate against these models, which is why ``api/__init__.py``
imports nothing (a router import there would close the cycle).
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Any, Literal, Optional, TypeVar, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from common.documents import Document, InvalidPatternError, match_text

from api.criterion_options import (
    NAME_MAX_CHARS,
    NOT_GUIDED,
    OPTIONS_MODELS,
    TextOptions,
    answer_of,
    answered_by_llm,
    check_model_id,
    guided_by_references,
    is_adaptive,
    is_fast,
    reads_out,
    reports_answer,
)
from config import (
    ADAPTIVE_ESCALATION_UNAVAILABLE,
    ADAPTIVE_RATING_PASS_THRESHOLD,
    # The labels maximum, a module-level name read at CALL time
    # (CriterionInput._typed_options) so a test can patch it here.
    ANSWER_MAX_LABELS,
    ANSWER_CRITERION_TYPES,
    ANSWER_FIXED_RATING,
    ANSWER_PASS_EMPTY,
    ANSWER_PASS_REQUIRED,
    ANSWER_TOO_MANY_LABELS,
    ANSWER_UNJUDGED_CHOICE_MEAN_ONLY,
    BOX_MODE_NO_FAST_BLOCK,
    BOX_OPTION_ON_CV,
    DEFAULT_CRITERIA,
    DEFAULT_RATING_PASS,
    DEPENDS_ON_FIELD_DESCRIPTION,
    DEPENDS_ON_NO_VERDICT,
    ESCALATE_BELOW_NOT_LLM,
    HITS_UP_TO_BELOW_PASS,
    HITS_UP_TO_MEAN,
    HITS_UP_TO_REFERENCE_MEAN,
    MODE_IN_OPTIONS,
    MODE_NOT_REQUEST_LEVEL,
    MODE_REFUSED_BY_TYPE,
    READOUT_ADAPTIVE_STARTS,
    READOUT_MODEL_SOURCE,
    READOUT_NO_FAST_BLOCK,
    READOUT_NONE_CAPABLE,
    REFERENCE_MAX_PER_REQUEST,
    REFERENCE_MAX_TAGS,
    REFERENCE_ESCALATES_TO,
    REFERENCE_NEEDS_PAIR_MODEL,
    REFERENCE_TAG_MAX_CHARS,
    REFERENCES_FIELD_DESCRIPTION,
    REFERENCES_UNUSED,
    SCORE_FIELD_DESCRIPTION,
)
from cv import get_detector
import units
from utils import exact
from llm import answers as llm_answers
# A module, not names: the registry is looked up at call time (tests swap it).
from llm import models as llm_models

CriterionType = Literal["llm", "text", "cv", "detector"]


class ClassifierMetadata(BaseModel):
    """Per-job metadata for the classifier, stored in ``jobs.metadata``.

    ``type`` is "assess" (POST /assess) or "reference" (the creation job
    POST /references queues); the worker fails a row of any other type
    (``config.JOB_TYPE_UNKNOWN``).

    ``reference_id`` is set on a "reference" job — the reference it builds.
    ``references`` lists the reference ids an "assess" job reads, which is
    what lets DELETE /references/{id} refuse (409) while one is queued or
    running. Both are left out of the stored JSON when unset, so a plain
    assess job's metadata is exactly ``{type, request_id}``.
    """

    type: str
    request_id: str
    reference_id: Optional[str] = None
    references: Optional[list[str]] = None

    def model_dump(self, **kwargs: Any) -> dict[str, Any]:
        kwargs.setdefault("exclude_none", True)
        return super().model_dump(**kwargs)

    def model_dump_json(self, **kwargs: Any) -> str:
        kwargs.setdefault("exclude_none", True)
        return super().model_dump_json(**kwargs)


def _format_errors(exc: ValidationError, prefix: str = "") -> str:
    """A pydantic ValidationError as one readable sentence per problem."""
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()) if p != "__root__")
        where = f"{prefix}{loc}" if loc else prefix.rstrip(".")
        msg = err.get("msg", "invalid")
        # "Value error, x" → "x": the prefix is pydantic's, not ours.
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        parts.append(f"{where}: {msg}" if where else msg)
    return "; ".join(parts)


def clean_key(value: Any, where: str = "a key", unset: str = "omit it") -> Any:
    """A criterion ``key`` stripped, and a blank one refused — the one rule
    ``CriterionInput.key`` and PATCH /references ``criteria_keys`` share
    (``where`` / ``unset`` word the message for each). Anything but a string
    is returned as it came, for pydantic to refuse by type; the length cap is
    the field's own."""
    if isinstance(value, str):
        value = value.strip()
        if not value:
            raise ValueError(
                f"{where} cannot be blank; send 1-{NAME_MAX_CHARS} characters, or {unset}"
            )
    return value


class CriterionInput(BaseModel):
    """One criterion: shared fields at the top, type-specific ones in options.

    ``options`` arrives as a plain object and is replaced, during validation,
    by the options model for ``type`` — so every consumer reads
    ``c.options.hint`` on an ``llm`` criterion and never a dict.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        min_length=1,
        max_length=NAME_MAX_CHARS,
        description="The criterion to evaluate; unique within the request.",
    )
    key: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=NAME_MAX_CHARS,
        description=(
            "Optional label used ONLY to find reference examples: the criterion is "
            "guided by the reference criteria with the same key (case-insensitive), "
            "whatever either is named, and never falls back to its name. "
            "options.reference.criterion wins over it. Never shown to the model; "
            "results, depends_on and prompts stay on `name`. May repeat in a request; "
            "unique within one reference."
        ),
    )
    type: CriterionType = Field(
        default="llm",
        description=(
            "'llm': the vision model scores it (one call per criterion). "
            "'text': deterministic search of the text layer. 'cv': a registered "
            "OpenCV detector by name (GET /cv-detectors), with options.fallback "
            "when none matches. 'detector': the open-vocabulary detector "
            "service, using the name as its text prompt."
        ),
    )
    weight: float = Field(
        default=1.0,
        gt=0.0,
        description="Relative weight in the overall score. Default 1.",
    )
    depends_on: Optional[str] = Field(default=None, description=DEPENDS_ON_FIELD_DESCRIPTION)
    score: bool = Field(default=True, description=SCORE_FIELD_DESCRIPTION)
    options: Any = Field(
        default=None,
        description="Type-specific options; see GET /criterion-types.",
    )

    @model_validator(mode="before")
    @classmethod
    def _mode_in_options(cls, data: Any) -> Any:
        """``mode`` at a criterion's top level is a named 400 (``config.MODE_IN_OPTIONS``),
        not a bare "extra inputs": it is per criterion, in ``options``."""
        if isinstance(data, dict) and "mode" in data:
            raise ValueError(MODE_IN_OPTIONS)
        return data

    @field_validator("key", mode="before")
    @classmethod
    def _clean_key(cls, value: Any) -> Any:
        return clean_key(value)

    @model_validator(mode="after")
    def _typed_options(self) -> "CriterionInput":
        model = OPTIONS_MODELS[self.type]
        raw = self.options
        if isinstance(raw, model):
            return self
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise ValueError(f"options must be an object, got {type(raw).__name__}")
        if "reference" in raw and self.type in ("text", "detector"):
            raise ValueError(f"options.reference: {NOT_GUIDED} (a {self.type} criterion)")
        if "mode" in raw and self.type != "llm":
            # Named per type (config.MODE_REFUSED_BY_TYPE), not a bare
            # "extra inputs".
            raise ValueError(f"options.mode: {MODE_REFUSED_BY_TYPE[self.type]}")
        if "escalate_below" in raw and self.type != "llm":
            raise ValueError(f"options.escalate_below: {ESCALATE_BELOW_NOT_LLM}")
        if "answer" in raw and self.type not in ANSWER_CRITERION_TYPES:
            # cv / detector: their fixed rating (config.ANSWER_FIXED_RATING), not
            # "extra inputs".
            raise ValueError(f"options.answer: {ANSWER_FIXED_RATING[self.type]}")
        if self.type == "cv":
            reference = raw.get("reference")
            if isinstance(reference, dict) and reference.get("boxes") is not None:
                # ReferenceOptions (with its boxes) is shared with llm, and a cv
                # criterion's llm fallback never runs the box loop. On the VALUE:
                # every cv dump carries boxes: null.
                raise ValueError(BOX_OPTION_ON_CV)
        try:
            self.options = model.model_validate(raw)
        except ValidationError as exc:
            raise ValueError(_format_errors(exc, "options.")) from None
        if self.type in ANSWER_CRITERION_TYPES:
            self._check_answer()
        if self.type == "text":
            _check_pattern(self.name, self.options)
        if self.type == "cv" and not self.answered_by_model():
            answered = (
                "an OpenCV detector" if get_detector(self.name) is not None
                else "the detector service (options.fallback)"
            )
            if self.options.reference is not None:
                raise ValueError(
                    f"options.reference: {NOT_GUIDED} — '{self.name}' is answered by {answered}"
                )
            if self.options.model is not None:
                raise ValueError(
                    f"options.model: '{self.name}' is answered by {answered}, not a model; "
                    "options.model on a cv criterion only picks the model of its llm fallback"
                )
        return self

    def _check_answer(self) -> None:
        """An ``options.answer``'s rules that need the CRITERION — its name, ``score`` and the
        other options — on the VALUE (criteria are dumped and validated again). In
        order: a label lists at most ``ANSWER_MAX_LABELS`` labels; a choice / levels without
        ``pass.labels`` (``pass`` missing, null or ``{}``) has no verdict, so it cannot count
        toward the overall — only with ``score: false`` (``score`` is read here for that alone:
        the overall's question); an EMPTY ``pass.labels`` is refused; an llm hits ``up_to``
        (any hits answer — the count is always read in full, or up to it) under ``pass.min``
        would straddle the pass line, and with a ``mean`` level — or a ``mean``
        ``options.reference.combine``, the same formula over its guided calls — a mean of
        bucketed counts cannot be read against ``pass.min``; a choice without a verdict
        aggregates by ``mean`` only (it has no best or worst label); ``mode: "adaptive"`` on a
        rating whose resolved pass block
        is not the default needs ``escalate_below`` (every fitted ``escalate_below.rating`` is
        fitted on the default bands — here, not in ``LLMOptions``, because the wording names
        the criterion). Every refusal ends with its type's accepted schema
        (``llm.answers.accepts``); the raise site adds the location (pydantic does not prefix a
        ``CriterionInput``-level error)."""
        answer = getattr(self.options, "answer", None)
        if answer is None:
            return
        type_, kind = answer.type, llm_answers.kind_of(answer)
        accepted = llm_answers.accepts(type_, kind)
        if kind is not None:
            n = len(llm_answers.labels_of(llm_answers.resolve(answer, criterion_type=self.type)))
            if n > ANSWER_MAX_LABELS:
                raise ValueError("options.answer: " + ANSWER_TOO_MANY_LABELS.format(
                    name=self.name, n=n, max=ANSWER_MAX_LABELS))
        block = getattr(answer, "pass_", None)          # a value takes no pass block
        no_verdict = kind in ("choice", "levels") and (block is None or block.labels is None)
        if no_verdict and self.score:
            raise ValueError("options.answer: " + ANSWER_PASS_REQUIRED.format(
                name=self.name, kind=kind, accepts=accepted))
        if block is not None and kind is not None and block.labels is not None and not block.labels:
            raise ValueError("options.answer: " + ANSWER_PASS_EMPTY.format(
                name=self.name, accepts=accepted))
        if type_ == "hits" and answer.up_to is not None:
            line = units.pass_block(self.type, self.resolved_options())["min"]
            if answer.up_to < line:
                raise ValueError("options.answer: " + HITS_UP_TO_BELOW_PASS.format(
                    name=self.name, up_to=answer.up_to, min=line, accepts=accepted))
            if "mean" in self.aggregate_rules().values():
                raise ValueError("options.aggregate: " + HITS_UP_TO_MEAN.format(
                    name=self.name, accepts=accepted))
            if (self.reference_options() or {}).get("combine") == "mean":
                raise ValueError("options.reference.combine: " + HITS_UP_TO_REFERENCE_MEAN.format(
                    name=self.name, accepts=accepted))
        if no_verdict and kind == "choice":
            given = self.options._given_rules()
            if any(rule != "mean" for rule in given.values()):
                raise ValueError("options.aggregate: " + ANSWER_UNJUDGED_CHOICE_MEAN_ONLY.format(
                    name=self.name, accepts=accepted))
        if (type_ == "rating" and getattr(self.options, "mode", None) == "adaptive"
                and getattr(self.options, "escalate_below", None) is None):
            block = units.rating_pass(self.type, self.resolved_options())
            if any(exact(block[k]) != exact(DEFAULT_RATING_PASS[k]) for k in DEFAULT_RATING_PASS):
                raise ValueError("options.answer: " + ADAPTIVE_RATING_PASS_THRESHOLD.format(
                    name=self.name, block=json.dumps(block), accepts=accepted))

    # ── Resolved values ───────────────────────────────────────────────────
    def resolved_options(self) -> dict[str, Any]:
        """Options after defaults and caps — echoed as ``options_used``. Never reads
        ``score``: a ``score: false`` criterion resolves exactly as a ``score: true`` one."""
        return self.options.resolve(self.name)

    def answered_by_model(self) -> bool:
        """Whether a registry model answers it (``llm``, or a ``cv`` name
        answered by the llm fallback) — the criteria the model rules
        (``check_model_rules``) apply to, fast ones included."""
        return answered_by_llm(self.type, self.name, self.resolved_options())

    def is_fast(self) -> bool:
        """Whether it answers by the one-token readout alone (``options.mode:
        "fast"``)."""
        return is_fast(self.type, self.resolved_options())

    def is_adaptive(self) -> bool:
        """Whether it answers by the readout and, when unsure, the escalation
        model's reasoned call (``options.mode: "adaptive"``)."""
        return is_adaptive(self.type, self.resolved_options())

    def reads_out(self) -> bool:
        """Whether it starts with the one-token readout (fast or adaptive):
        its model needs a ``fast:`` block."""
        return reads_out(self.type, self.resolved_options())

    def reports_answer(self) -> bool:
        """Whether a model answers a hits count, a label or a value (an llm ``options.answer``
        hits / label / value — ``detail.answer``)."""
        return reports_answer(self.type, self.resolved_options())

    def has_verdict(self) -> bool:
        """Whether it has its OWN verdict (``units.has_verdict`` on its resolved options) — a
        property of its answer, never of ``score``: a rating (llm, text, cv, detector), a hits
        count and a label yesno always; a label choice / levels only with ``pass.labels``.
        Every "is it judged" site asks this (the evaluators' ``judged``, the aggregator's rule
        and shape, ``depends_on``); ``score`` is read by the overall alone
        (``analysis.weighting``)."""
        return units.has_verdict(self.type, self.resolved_options())

    def answer_type(self) -> str:
        """The unit it is judged in — ``rating``, ``hits``, ``label`` or ``value``: its resolved
        ``options.answer``'s type, else the criterion type's default
        (``units.answer_type_of``)."""
        return units.answer_type_of(self.type, self.resolved_options().get("answer"))

    def resolved_answer(self) -> dict[str, Any]:
        """Its RESOLVED answer (``llm.answers.resolve``'s canonical form): ``options_used.answer``
        on llm / text, the fixed rating's on cv / detector (``api.criterion_options.answer_of``)
        — what a reference example must fit (``references.model.fit``)."""
        return answer_of(self.type, self.resolved_options())

    def guided_by_llm(self) -> bool:
        """Whether references CAN guide it: the model answers it
        (:meth:`answered_by_model`) — every mode (reasoned, fast, adaptive's readout and
        escalation) and every answer type (ZT-603 phase 7b), by the stored examples that fit
        it (``references.model.fit``). Whether it IS guided in this request is
        :meth:`uses_references`."""
        return guided_by_references(self.type, self.name, self.resolved_options())

    def uses_references(self) -> bool:
        """Whether the request's references guide it — it can be guided
        (:meth:`guided_by_llm`) AND it has ``options.reference`` (ZT-603 phase 4,
        B21: absent or false = not guided). The test at every "will be guided"
        site: the plan's entries, the ``auto`` selection, the two-image model
        rule, ``analysis.references``."""
        return self.guided_by_llm() and self.reference_options() is not None

    def reference_options(self) -> Optional[dict[str, Any]]:
        """The resolved ``options.reference``, or None when it was not sent."""
        return self.resolved_options().get("reference")

    def model_id(self, job_model: Optional[str] = None) -> Optional[str]:
        """The registry id this criterion's model calls go to: its own
        ``options.model``, else ``job_model``; None means the registry
        default. Only meaningful when :meth:`answered_by_model`."""
        return self.resolved_options().get("model") or job_model

    def scope(self) -> str:
        """"document" for a text criterion with options.scope "document" — one
        unit per DOCUMENT — and "page" (one unit per item) for everything else."""
        if self.type == "text" and self.options.scope == "document":
            return "document"
        return "page"

    def aggregate_rules(self) -> dict[str, str]:
        """The resolved ``{"pages", "documents"}`` rules (see options.aggregate)."""
        return dict(self.resolved_options()["aggregate"])


class DocumentInput(BaseModel):
    """One document: base64 bytes, a URL to fetch, or inline text.

    The kind (a JPEG/PNG/HEIC/HEIF/AVIF photo, PDF, SVG, .txt, .docx) is
    determined from the BYTES, never from a filename or content type.
    ``text`` is plain text treated as a .txt
    document. A URL is SSRF-checked (``common.net``) before it is fetched, at
    submit time — the item cap needs the bytes (a PDF counts its pages).
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["base64", "url", "text"] = Field(
        description="'base64': data is the file base64-encoded. 'url': data is "
                    "an http(s) URL. 'text': data is the document text itself."
    )
    data: str = Field(min_length=1, description="The payload for `type`.")
    filename: Optional[str] = Field(
        default=None,
        max_length=255,
        description="Recorded in document_info; never used to detect the kind.",
    )


_REFERENCE_ID_RE = re.compile(r"^r[0-9a-f]{12}$")


class AutoReferences(BaseModel):
    """``references: {"auto": true, "tags": [...], "tags_match": "all" | "any"}``
    — let the service pick examples from the stored references. ``"auto"``
    alone is this with no tag filter."""

    model_config = ConfigDict(extra="forbid")

    auto: Literal[True]
    tags: list[str] = Field(
        default_factory=list,
        description="Only references carrying these tags (lowercased).",
    )
    tags_match: Literal["all", "any"] = Field(
        default="any", description="A reference needs all of the tags, or any one."
    )

    @field_validator("tags")
    @classmethod
    def _tags(cls, tags: list[str]) -> list[str]:
        out: list[str] = []
        for tag in tags:
            value = tag.strip().lower()
            if not value or len(value) > REFERENCE_TAG_MAX_CHARS:
                raise ValueError(f"each tag is 1-{REFERENCE_TAG_MAX_CHARS} characters")
            if value not in out:
                out.append(value)
        if len(out) > REFERENCE_MAX_TAGS:
            raise ValueError(f"at most {REFERENCE_MAX_TAGS} tags")
        return out


# The three fields /assess and its dry run (POST /assess/validate) share, each declared ONCE —
# an Annotated type (a default stays outside it: pydantic's rule), so the two request models
# cannot describe or bound them differently.
RequestCriteria = Annotated[list[CriterionInput], Field(
    default_factory=lambda: [CriterionInput.model_validate(c) for c in DEFAULT_CRITERIA],
    min_length=1,
    description=(
        "What to evaluate. Omitted: the criteria of the listed `references`, "
        "merged by name — or, without references, the four default quality criteria."
    ),
)]
RequestReferences = Annotated[
    Optional[Union[list[str], Literal["auto"], AutoReferences]],
    Field(description=REFERENCES_FIELD_DESCRIPTION),
]
RequestModel = Annotated[Optional[str], Field(
    min_length=1,
    max_length=64,
    description=(
        "The job's model — a registry id from GET /models. Used by every llm "
        "criterion (and cv llm fallback) without its own options.model, and by "
        "the references \"auto\" selection call. Omitted: the registry default."
    ),
)]


class CriteriaRequest(BaseModel):
    """Every rule on a request's ``criteria``, ``references`` and ``model`` — the base of
    ``AssessRequest`` (POST /assess) and ``AssessValidateRequest`` (POST /assess/validate, its
    dry run), which declare the fields (``RequestCriteria`` / ``RequestReferences`` /
    ``RequestModel``) and so can never accept different criteria.

    It holds no field of its own (a base's fields would come first, and the order a request's
    errors are listed in is its fields'), only the validators, in the order they always ran:
    a request-level ``mode`` (before), the ``model`` id and the ``references`` shape (field),
    then — after — the subclass's ``_documents_rule`` (AssessRequest's documents; nothing on the
    dry run), the cross-criterion rules, the static reference rules and the model rules. An
    after-validator stops at its first refusal, so each request gets ONE message, the same one
    on both routes."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _no_request_mode(cls, data: Any) -> Any:
        """A request-level ``mode`` is a named 400, not a bare 'extra inputs'."""
        if isinstance(data, dict) and "mode" in data:
            raise ValueError(MODE_NOT_REQUEST_LEVEL)
        return data

    @field_validator("model", check_fields=False)
    @classmethod
    def _known_model(cls, value: Optional[str]) -> Optional[str]:
        return check_model_id(value)

    def criteria_given(self) -> bool:
        """Whether the caller sent ``criteria`` (False = the default, or —
        with explicit references — theirs, inherited at submit)."""
        return "criteria" in self.model_fields_set

    def reference_ids(self) -> list[str]:
        """The explicit reference ids, or [] for none / auto."""
        return list(self.references) if isinstance(self.references, list) else []

    def auto_references(self) -> Optional[AutoReferences]:
        return self.references if isinstance(self.references, AutoReferences) else None

    @field_validator("references", mode="after", check_fields=False)
    @classmethod
    def _reference_shape(cls, value: Any) -> Any:
        if value is None:
            return None
        if value == "auto":
            return AutoReferences(auto=True)
        if isinstance(value, list):
            if not value:
                raise ValueError("references is an empty list; omit it, or list reference ids")
            bad = [v for v in value if not _REFERENCE_ID_RE.match(v)]
            if bad:
                raise ValueError(f"not reference ids (r + 12 hex): {bad}")
            dupes = sorted({v for v in value if value.count(v) > 1})
            if dupes:
                raise ValueError(f"duplicate reference ids: {dupes}")
            if len(value) > REFERENCE_MAX_PER_REQUEST:
                raise ValueError(
                    f"{len(value)} references exceeds CLASSIFIER_REFERENCE_MAX_PER_REQUEST="
                    f"{REFERENCE_MAX_PER_REQUEST}"
                )
        return value

    @model_validator(mode="after")
    def _documents(self) -> "CriteriaRequest":
        self._documents_rule()
        return self

    def _documents_rule(self) -> None:
        """The request's documents — none on the dry run (AssessValidateRequest has no
        ``documents`` field: one sent is pydantic's unknown-key 400); AssessRequest's override
        normalises them. Called by the FIRST after-validator, where it always ran."""

    def inherited_fields(self) -> dict[str, Any]:
        """What a rebuild of this request keeps beside ``criteria``, ``references`` and
        ``model`` when its criteria are inherited from the listed references
        (``references.resolve._inherit``): nothing on the dry run; AssessRequest's override,
        its documents."""
        return {}

    @model_validator(mode="after")
    def _cross_criterion_rules(self) -> "CriteriaRequest":
        check_criteria_rules(self.criteria)
        return self

    @model_validator(mode="after")
    def _reference_rules(self) -> "CriteriaRequest":
        """The reference rules that need no store lookup (``references.resolve``
        does the rest, at submit): ``options.reference`` needs ``references``, and
        ``references`` with ``criteria`` needs a criterion that uses them
        (``config.REFERENCES_UNUSED`` — a criterion is guided only with
        ``options.reference``). A request with no ``criteria`` is the inheritance
        path: ``references.resolve._inherit`` rebuilds it, and this rule runs on the
        rebuilt request."""
        guided = [c.name for c in self.criteria if c.reference_options() is not None]
        if self.references is None:
            if guided:
                raise ValueError(
                    f"options.reference on {guided} but the request lists no `references`"
                )
            return self
        if self.criteria_given() and not any(c.uses_references() for c in self.criteria):
            raise ValueError(REFERENCES_UNUSED)
        return self

    @model_validator(mode="after")
    def _model_rules(self) -> "CriteriaRequest":
        check_model_rules(
            self.criteria,
            self.model,
            references=self.references is not None,
            auto=self.auto_references() is not None,
        )
        return self


# Either request model, kept by what takes one and gives it back (references.resolve._inherit,
# resolve_references' Resolved, api.assess._resolve): an AssessRequest in, an AssessRequest out.
RequestT = TypeVar("RequestT", bound=CriteriaRequest)


class AssessRequest(CriteriaRequest):
    """The whole /assess request — JSON and multipart both land here.

    After validation ``documents`` is ALWAYS the list and ``document`` is
    None: the single-document shorthand is normalised into a one-item list,
    so nothing downstream has two shapes to handle.
    """

    documents: Optional[list[DocumentInput]] = Field(
        default=None,
        min_length=1,
        description=(
            "The documents, in order. Every page of every document is one item; "
            "the total is capped at CLASSIFIER_MAX_ITEMS."
        ),
    )
    document: Optional[DocumentInput] = Field(
        default=None,
        description="Shorthand for a one-item 'documents' list. Not with 'documents'.",
    )
    criteria: RequestCriteria
    references: RequestReferences = None
    model: RequestModel = None

    def _documents_rule(self) -> None:
        if self.document is not None and self.documents is not None:
            raise ValueError(
                "send either 'document' (one) or 'documents' (a list), not both"
            )
        if self.document is None and self.documents is None:
            raise ValueError(
                "no document: send 'documents' (a list of {type, data}) or 'document'"
            )
        if self.document is not None:
            self.documents = [self.document]
            self.document = None

    def inherited_fields(self) -> dict[str, Any]:
        return {"documents": [d.model_dump() for d in self.documents or []]}


class AssessValidateRequest(CriteriaRequest):
    """POST /assess/validate — /assess's JSON body without its documents: ``criteria``,
    ``references`` and ``model``, each exactly as /assess takes it (``documents`` or
    ``document`` is an unknown key). Every rule /assess applies to them is checked —
    ``criteria`` omitted means the default criteria, or with explicit ``references`` theirs —
    and nothing is queued and no model is called."""

    criteria: RequestCriteria
    references: RequestReferences = None
    model: RequestModel = None


def check_criteria_rules(criteria: list[CriterionInput]) -> None:
    """The cross-criterion rules, for any request that carries a criteria list.

    Unique names, dependencies that exist, have a verdict of their own
    (:meth:`CriterionInput.has_verdict` — a ``score: false`` target is fine) and
    are acyclic. Raises
    ``ValueError`` (a 400 through the request model that calls it) — shared
    by ``AssessRequest`` and POST /references' request model so the two can
    never accept different lists. Keys are not checked here: they may repeat
    on /assess (``check_unique_keys`` is the reference's own rule).
    """
    by_name: dict[str, CriterionInput] = {}
    for c in criteria:
        if c.name in by_name:
            raise ValueError(f"duplicate criterion name {c.name!r}; names must be unique")
        by_name[c.name] = c

    for c in criteria:
        if c.depends_on is None:
            continue
        if c.depends_on == c.name:
            raise ValueError(f"criterion {c.name!r} depends on itself")
        dep = by_name.get(c.depends_on)
        if dep is None:
            raise ValueError(
                f"criterion {c.name!r} depends_on {c.depends_on!r}, which is not "
                f"a criterion in this request (known: {sorted(by_name)})"
            )
        if not dep.has_verdict():
            raise ValueError(DEPENDS_ON_NO_VERDICT.format(name=c.name, target=c.depends_on))

    # Cycles: follow each chain; a revisit within one walk is a loop.
    for c in criteria:
        seen = [c.name]
        current = c
        while current.depends_on is not None:
            nxt = current.depends_on
            if nxt in seen:
                raise ValueError(
                    "dependency cycle: " + " -> ".join(seen + [nxt])
                )
            seen.append(nxt)
            current = by_name[nxt]


def check_unique_keys(criteria: list[CriterionInput]) -> None:
    """Keys unique within ONE reference, compared case-folded.

    The reference-only rule beside ``check_criteria_rules``: POST /references
    (``api.reference_schemas``, and a ``from_job``'s inherited criteria in
    ``api.references``) and PATCH ``criteria_keys`` run it. Two reference
    criteria sharing a key would give one candidate two conflicting captions
    on the same image. On /assess keys may repeat — several criteria guided
    by one example — so ``AssessRequest`` never calls it. Raises
    ``ValueError`` naming the key and both criteria.
    """
    seen: dict[str, str] = {}
    for c in criteria:
        if c.key is None:
            continue
        folded = c.key.casefold()
        if folded in seen:
            raise ValueError(
                f"key {c.key!r} is on both {seen[folded]!r} and {c.name!r}; a reference's "
                "criterion keys must be unique (case-insensitive)"
            )
        seen[folded] = c.name


def check_model_rules(
    criteria: list[CriterionInput],
    job_model: Optional[str],
    *,
    references: bool = False,
    auto: bool = False,
    require_vision: bool = False,
) -> None:
    """The rules that depend on WHICH model answers each criterion — every
    one a ``ValueError`` (a 400) at submit.

    For each criterion the model answers (``llm``, or a ``cv`` name answered
    by its llm fallback), its EFFECTIVE model is ``options.model``, else
    ``job_model``, else the registry default:

      * a text-only model (``vision: false``) with ``options.boxes`` — the
        box loop sends page crops;
      * a ``cv`` criterion whose llm fallback lands on a text-only model — a
        cv name is a visual question;
      * with ``references`` on the request, a model that cannot carry an
        example beside the candidate (not vision, or ``max_images_per_prompt``
        < 2) on a criterion that uses them (``uses_references``: it has
        ``options.reference``) — ``config.REFERENCE_NEEDS_PAIR_MODEL``; an
        adaptive one's escalation model too (its reasoned call is guided by
        the same examples — ``config.REFERENCE_ESCALATES_TO`` names it);
      * ``references: "auto"`` with a text-only JOB model — its per-item
        selection call sends the page image;
      * ``require_vision`` (POST /references): any text-only model at all —
        a reference is an image example, and its creation job locates on it;
      * ``options.mode: "fast"`` or ``"adaptive"`` (both start with the
        readout) on an effective model with no ``fast:`` block in
        ``models.yaml`` — named with where the model came from
        (``options.model``, the request's ``model``, the registry default)
        and the fast-capable ids;
      * ``options.boxes.mode: "fast"`` (the box loop with its reasoning off)
        on an effective model with no ``fast:`` block —
        ``config.BOX_MODE_NO_FAST_BLOCK``, naming the source and the
        fast-capable vision ids (``Registry.box_fast_ids()``); a text-only
        model with a ``fast:`` block is refused by the boxes rule above
        instead, after it;
      * a label ``options.answer`` read out (fast / adaptive) whose labels
        the readout cannot name on the effective model
        (``llm.answers.readout_scheme``: a label that is a readout letter
        with over ten labels, a digit label under the digits fallback, a
        label that is a number a code could be taken for, more labels than
        the codes number) — ``config.ANSWER_READOUT_*``;
      * ``options.mode: "adaptive"`` while the escalation model
        (``CLASSIFIER_ESCALATION_MODEL``, ``Registry.escalation``) is
        unavailable — ``config.ADAPTIVE_ESCALATION_UNAVAILABLE``. Its other
        capability rule — a text-only escalation model and a photo with no
        OCR — needs the documents (``api.assess._check_documents``); the
        box loop stays on the criterion's own model, and a guided adaptive
        criterion's escalation model must carry an example (above).

    A criterion without ``options.reference`` is not guided, so the references rule
    skips it.

    The one rule that needs the uploaded documents (a text-only model on an
    image-only document with no OCR) is ``api.assess._check_documents``'s.
    """
    registry = llm_models.get_registry()
    job_spec = registry.resolve(job_model)
    if require_vision and not job_spec.vision:
        raise ValueError(
            f"model {job_spec.id!r} is text-only; a reference is an image example and "
            "needs a vision model (GET /models)"
        )
    if auto and not job_spec.vision:
        raise ValueError(
            f"references \"auto\" selects examples with one call per page that sends the "
            f"page image, and the job's model {job_spec.id!r} is text-only; set `model` "
            "to a vision model"
        )
    for c in criteria:
        if not c.answered_by_model():
            continue
        spec = registry.resolve(c.model_id(job_model))
        opts = c.resolved_options()
        where = f"criterion {c.name!r} runs on model {spec.id!r}"
        # Where the effective model came from, for the fast-block 400s.
        source = READOUT_MODEL_SOURCE[
            "option" if opts.get("model") else "request" if job_model else "default"
        ]
        if c.reads_out() and spec.fast is None:
            raise ValueError(READOUT_NO_FAST_BLOCK.format(
                name=c.name, mode=opts.get("mode"), model=spec.id, source=source,
                starts=READOUT_ADAPTIVE_STARTS if c.is_adaptive() else "",
                capable=registry.fast_ids() or READOUT_NONE_CAPABLE,
            ))
        boxes = opts.get("boxes")
        if boxes is not None and boxes["mode"] == "fast" and spec.fast is None:
            # The fast box loop turns the criterion's own model's reasoning off.
            raise ValueError(BOX_MODE_NO_FAST_BLOCK.format(
                name=c.name, model=spec.id, source=source,
                capable=registry.box_fast_ids() or READOUT_NONE_CAPABLE,
            ))
        if (c.reads_out() and c.reports_answer() and spec.fast is not None
                and not llm_answers.is_value(opts["answer"])):
            # How the readout names the labels on THIS model — letters,
            # digits or number codes — or reads a hits count (one digit, or
            # the number written out, which needs fast.prefill); the run calls
            # the same functions on the run-time registry. A value's fast
            # answer is written out (no scheme): any fast-capable model reads it.
            if llm_answers.is_hits(opts["answer"]):
                try:
                    llm_answers.hits_scheme(opts["answer"], spec.fast)
                except llm_answers.HitsSchemeError as exc:
                    raise ValueError(exc.message(c.name, spec.id, registry.prefill_ids())) from None
            else:
                try:
                    llm_answers.readout_scheme(opts["answer"], spec.fast)
                except llm_answers.AnswerSchemeError as exc:
                    raise ValueError(exc.message(c.name, spec.id)) from None
        if c.is_adaptive() and not registry.escalation.available:
            escalation = registry.escalation
            raise ValueError(ADAPTIVE_ESCALATION_UNAVAILABLE.format(
                name=c.name, model=escalation.id, reason=escalation.unavailable_reason,
            ))
        if not spec.vision:
            if require_vision:
                raise ValueError(
                    f"{where}, which is text-only; a reference is an image example and "
                    "every model scoring it needs vision"
                )
            if c.type == "cv":
                raise ValueError(
                    f"{where} (its llm fallback), which is text-only, and a cv criterion "
                    "is a question about the image; give it options.model with a vision "
                    "model, or make it an llm criterion"
                )
            if opts.get("boxes"):
                raise ValueError(
                    f"{where}, which is text-only, so it cannot locate (options.boxes "
                    "sends page crops); drop boxes or pick a vision model"
                )
        if references and c.uses_references():
            # Every model that answers a guided criterion carries its examples: its own, and
            # an adaptive one's escalation model (its reasoned call is guided too).
            models = [(spec, where)]
            if c.is_adaptive():
                escalation = registry.escalation
                models.append((escalation, REFERENCE_ESCALATES_TO.format(
                    name=c.name, model=escalation.id)))
            for model, at in models:
                if not model.supports_references:
                    why = (
                        "is text-only" if not model.vision
                        else f"takes {model.max_images_per_prompt} image per prompt"
                    )
                    raise ValueError(REFERENCE_NEEDS_PAIR_MODEL.format(where=at, why=why))


def _check_pattern(name: str, options: TextOptions) -> None:
    """Compile a text pattern through the matcher's own path, at submit.

    Run against an empty document, so the rules (length cap, regex syntax)
    can never drift from ``common.documents.match_text`` — a bad regular
    expression is a 400 on the POST, not a job that fails in a worker. The
    matcher's ``min_count`` is the hits answer's ``pass.min`` (1 for a
    rating), as the evaluator passes it.
    """
    resolved = options.resolve(name)
    block = units.pass_block("text", resolved)
    need = int(block["min"]) if "marginal_min" not in block else 1
    try:
        match_text(
            Document(kind="txt", pages=[]),
            resolved["pattern"],
            resolved["match"],
            case_sensitive=resolved["case_sensitive"],
            fuzzy_threshold=resolved["fuzzy_threshold"],
            min_count=need,
        )
    except InvalidPatternError as exc:
        raise ValueError(f"options.pattern: {exc}") from None


def validation_message(exc: ValidationError) -> str:
    """The 400 body for a request that failed ``AssessRequest`` validation."""
    return _format_errors(exc)
