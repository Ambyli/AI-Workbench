"""Pydantic request models for the /references endpoints.

    POST /references
      ReferenceRequest
        ├── document + page        one page: a photo (JPEG/PNG/HEIC/HEIF/AVIF), an
        │                          SVG, or page `page` of a PDF
        │   (or from_job + from_job_item — a completed /assess job's item)
        ├── criteria   : list[CriterionInput]   — the same model /assess uses,
        │                                          every criterion it accepts
        ├── regions    : {name: [RegionInput]}  — where; [] = the whole page
        ├── region_units : "px" | "grid"
        ├── model      : the creation job's registry model (vision only)
        └── title, description, tags

    PATCH /references/{id}
      ReferencePatch — title / description / tags, criteria_keys (each
      criterion's matching key), answers (each criterion's expected answer —
      AnswerPatch, or null to clear it) and regions (+ region_units).

A reference stores what its creation job (or the ``from_job`` it was saved
from) ANSWERED: there is no answer key on POST — every criterion runs as sent
(a fast criterion fast, any answer type) and the expected answer is the
observed one; ``PATCH answers`` replaces it.

Everything checkable without the store or the bytes is checked HERE, so it is
a 400 naming the field: one source, not two; ``page`` only with a document;
``criteria`` required unless ``from_job`` supplies them; the cross-criterion
rules (``api.schemas.check_criteria_rules`` — the same function /assess
runs) and criterion keys unique within the reference
(``check_unique_keys``, which /assess does not run: there keys may repeat);
``options.reference`` on a reference's own criterion (a reference's criteria
are never guided); the model rules (``check_model_rules``, every model a
vision one); regions keys that name no criterion; a malformed box or polygon;
grid coordinates outside 0–1000; a blank ``criteria_keys`` value; an
``answers`` entry with no answer field, two of them, a ``verdict`` (always
derived) or a value out of its field's range. What needs the bytes (the page
exists, a pixel region lies inside it) or the store (``from_job``'s job,
PATCH's record — which answer field a criterion takes, a label among its
labels, a value in its format) is checked by ``api.references`` before
anything is queued or written.

Process flow position: imported by ``api.references`` only.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from api.schemas import (
    CriterionInput,
    DocumentInput,
    check_criteria_rules,
    check_model_rules,
    check_unique_keys,
    clean_key,
)
from config import (
    HITS_CAP,
    LLM_BBOX_GRID,
    MODE_NOT_REQUEST_LEVEL,
    REFERENCE_DESCRIPTION_MAX_CHARS,
    REFERENCE_MAX_TAGS,
    REFERENCE_PATCH_ANSWER_FIELD,
    REFERENCE_PATCH_EMPTY,
    REFERENCE_PATCH_MAP_EMPTY,
    REFERENCE_PATCH_MAP_NULL,
    REFERENCE_PATCH_NULL_CLEARS,
    REFERENCE_PATCH_ONE_ANSWER,
    REFERENCE_PATCH_REGION_UNITS_ALONE,
    REFERENCE_PATCH_VERDICT,
    REFERENCE_REASON_MAX_CHARS,
    REFERENCE_REGION_GRID_RANGE,
    REFERENCE_TAG_MAX_CHARS,
    REFERENCE_TITLE_MAX_CHARS,
)
from models import registry as models_registry
from scoring.settings import SCORE_HI, SCORE_LO
from vocabulary.settings import CRITERION_NAME_MAX_CHARS as NAME_MAX_CHARS

# A job id is common.jobs' 12 hex.
_JOB_ID_RE = re.compile(r"^[0-9a-f]{12}$")


class RegionInput(BaseModel):
    """One region: ``{"box": [x1, y1, x2, y2]}`` or ``{"polygon": [[x, y], ...]}``,
    in ``region_units``."""

    model_config = ConfigDict(extra="forbid")

    box: Optional[list[float]] = Field(default=None, description="[x1, y1, x2, y2]")
    polygon: Optional[list[list[float]]] = Field(
        default=None, description="Three or more [x, y] vertices."
    )

    @model_validator(mode="after")
    def _one_shape(self) -> "RegionInput":
        if (self.box is None) == (self.polygon is None):
            raise ValueError("a region is exactly one of 'box' or 'polygon'")
        if self.box is not None:
            if len(self.box) != 4:
                raise ValueError(f"a box is [x1, y1, x2, y2]; got {len(self.box)} numbers")
            x1, y1, x2, y2 = self.box
            if not (x1 < x2 and y1 < y2):
                raise ValueError(f"a box needs x1 < x2 and y1 < y2; got {self.box}")
        else:
            if len(self.polygon) < 3:
                raise ValueError("a polygon needs at least three vertices")
            if any(len(p) != 2 for p in self.polygon):
                raise ValueError("every polygon vertex is [x, y]")
        if any(v < 0 for v in self.coordinates()):
            raise ValueError("region coordinates cannot be negative")
        return self

    def coordinates(self) -> list[float]:
        if self.box is not None:
            return list(self.box)
        return [v for point in self.polygon or [] for v in point]

    def points(self) -> list[tuple[float, float]]:
        if self.box is not None:
            x1, y1, x2, y2 = self.box
            return [(x1, y1), (x2, y2)]
        return [(p[0], p[1]) for p in self.polygon or []]

    @property
    def kind(self) -> str:
        return "box" if self.box is not None else "polygon"


_REGIONS_DESCRIPTION = (
    "{criterion name: [{box} | {polygon}]} — where, in region_units; [] means the whole page "
    "is the example."
)
_REGION_UNITS_DESCRIPTION = (
    "'px': original page pixels. 'grid': 0-1000 on both axes (recommended for a PDF page, "
    "whose pixel size depends on the render DPI)."
)


def _check_grid(regions: Optional[dict[str, list[RegionInput]]], units: str) -> None:
    """Grid regions run 0-1000 on both axes — POST and PATCH alike (a pixel region's bounds
    need the page, ``api.references._regions_px``)."""
    if units != "grid":
        return
    for name, items in (regions or {}).items():
        for region in items:
            if any(v > LLM_BBOX_GRID for v in region.coordinates()):
                raise ValueError(REFERENCE_REGION_GRID_RANGE.format(
                    field=f"regions[{name!r}]", grid=int(LLM_BBOX_GRID)))


def _clean_tags(tags: Any) -> list[str]:
    """Stripped, lowercased, de-duplicated (first wins), bounded."""
    if tags is None:
        return []
    out: list[str] = []
    for tag in tags:
        if not isinstance(tag, str):
            raise ValueError("every tag is a string")
        value = tag.strip().lower()
        if not value:
            raise ValueError("a tag cannot be empty")
        if len(value) > REFERENCE_TAG_MAX_CHARS:
            raise ValueError(f"tag {value[:20]!r}… is over {REFERENCE_TAG_MAX_CHARS} characters")
        if value not in out:
            out.append(value)
    if len(out) > REFERENCE_MAX_TAGS:
        raise ValueError(f"at most {REFERENCE_MAX_TAGS} tags; got {len(out)}")
    return out


class _Meta(BaseModel):
    """The editable metadata, shared by POST and PATCH."""

    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, min_length=1, max_length=REFERENCE_TITLE_MAX_CHARS)
    description: Optional[str] = Field(
        default=None, min_length=1, max_length=REFERENCE_DESCRIPTION_MAX_CHARS,
        description="Omitted: generated from the page (CLASSIFIER_REFERENCE_DESCRIBE).",
    )
    tags: Optional[list[str]] = Field(
        default=None, description="Lowercased; filter GET /references and `auto` by them.",
    )

    @field_validator("tags", mode="before")
    @classmethod
    def _tags(cls, value: Any) -> Any:
        return value if value is None else _clean_tags(value)


class ReferenceRequest(_Meta):
    """The whole POST /references body — JSON and multipart both land here."""

    document: Optional[DocumentInput] = Field(
        default=None,
        description="The example: a JPEG/PNG/HEIC/HEIF/AVIF photo, an SVG, or a PDF "
                    "(one page of it).",
    )
    page: Optional[int] = Field(
        default=None, ge=0, description="Which PDF page (0-based). Default 0; 0 for an image."
    )
    from_job: Optional[str] = Field(
        default=None, description="A completed /assess job whose item to save instead."
    )
    from_job_item: Optional[int] = Field(
        default=None, ge=0, description="That job's global item index. Default 0."
    )
    criteria: Optional[list[CriterionInput]] = Field(
        default=None,
        min_length=1,
        description="Every criterion /assess accepts (any answer type, any mode), run as sent "
                    "by the creation job; its answer becomes the expected answer (PATCH "
                    "answers edits it). Required with `document`; with `from_job`, omitted "
                    "means the job's own.",
    )
    regions: dict[str, list[RegionInput]] = Field(
        default_factory=dict,
        description="{criterion name: [{box} | {polygon}]} — where. A missing name is "
                    "located automatically; [] means the whole page is the example.",
    )
    region_units: Literal["px", "grid"] = Field(
        default="px", description=_REGION_UNITS_DESCRIPTION,
    )
    model: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="The creation job's model — a registry id from GET /models, and a "
                    "VISION model: it scores, locates and describes the page. Omitted: "
                    "the registry default. A criterion's options.model still wins for it.",
    )

    @model_validator(mode="before")
    @classmethod
    def _no_request_mode(cls, data: Any) -> Any:
        """A request-level ``mode`` is a named 400, as on /assess."""
        if isinstance(data, dict) and "mode" in data:
            raise ValueError(MODE_NOT_REQUEST_LEVEL)
        return data

    @field_validator("model")
    @classmethod
    def _known_model(cls, value: Optional[str]) -> Optional[str]:
        return models_registry.check_model_id(value)

    @model_validator(mode="after")
    def _shape(self) -> "ReferenceRequest":
        if (self.document is None) == (self.from_job is None):
            raise ValueError("send exactly one of 'document' or 'from_job'")
        if self.document is not None:
            if self.from_job_item is not None:
                raise ValueError("'from_job_item' goes with 'from_job', not 'document'")
            if self.criteria is None:
                raise ValueError("'criteria' is required with 'document'")
        else:
            if self.page is not None:
                raise ValueError("'page' goes with 'document'; use 'from_job_item' with 'from_job'")
            if not _JOB_ID_RE.match(self.from_job or ""):
                raise ValueError(f"from_job {self.from_job!r} is not a job id (12 hex)")
        if self.criteria is not None:
            check_criteria_rules(self.criteria)
            check_unique_keys(self.criteria)
            guided = [c.name for c in self.criteria if c.reference_options() is not None]
            if guided:
                raise ValueError(
                    f"options.reference on {guided}: a reference's own criteria are "
                    "not guided by other references; drop it"
                )
            self.check_keys([c.name for c in self.criteria])
        # Every model the creation job uses must see images: the job model,
        # and each criterion's own options.model. (A from_job reference's
        # criteria are only known once the job is read; api.references
        # checks them then.)
        check_model_rules(self.criteria or [], self.model, require_vision=True)
        _check_grid(self.regions, self.region_units)
        return self

    def check_keys(self, names: list[str]) -> None:
        """Every ``regions`` key names a criterion. Raises ValueError. Called again by the
        endpoint once ``from_job`` has supplied the criteria."""
        known = set(names)
        stray = sorted(k for k in self.regions if k not in known)
        if stray:
            raise ValueError(
                f"regions names {stray}, which are not criteria of this reference "
                f"(known: {sorted(known)})"
            )


# The answer fields, one per answer type (config.REFERENCE_PATCH_ANSWER_FIELD).
_ANSWER_FIELDS: tuple[str, ...] = tuple(REFERENCE_PATCH_ANSWER_FIELD.values())


class AnswerPatch(BaseModel):
    """One criterion's new expected answer: the ONE field its answer type takes —
    ``score`` (a rating), ``count`` (hits), ``label`` (a label) or ``value`` (a value; null =
    not on the page) — and an optional ``reason``. Which field the reference criterion takes,
    a label among its labels and a value in its format need the record
    (``api.references._caller_expected``); the verdict is always derived there, under the
    reference criterion's own pass block, so a ``verdict`` key is refused by name."""

    model_config = ConfigDict(extra="forbid")

    score: Optional[Annotated[Union[StrictInt, StrictFloat], Field(ge=SCORE_LO, le=SCORE_HI)]] = Field(
        default=None,
        description=f"A rating's expected {SCORE_LO}-{SCORE_HI} score (a decimal allowed).",
    )
    count: Optional[StrictInt] = Field(
        default=None, ge=0, le=HITS_CAP,
        description="A hits answer's expected count (0 to CLASSIFIER_HITS_CAP).",
    )
    label: Optional[StrictStr] = Field(
        default=None, min_length=1,
        description="A label answer's expected label — one of its labels (compared as the "
                    "answer compares them; stored in the criterion's own spelling).",
    )
    value: Optional[Union[StrictStr, StrictInt, StrictFloat]] = Field(
        default=None,
        description="A value answer's expected value, parsed as its format (text, number or "
                    "date); null: the value is not on the page.",
    )
    reason: Optional[StrictStr] = Field(
        default=None, min_length=1, max_length=REFERENCE_REASON_MAX_CHARS,
        description="Why — shown to the model as the example's caption.",
    )

    @model_validator(mode="before")
    @classmethod
    def _one_answer(cls, data: Any) -> Any:
        """A ``verdict`` is named (it is derived), and exactly one answer field is sent."""
        if isinstance(data, dict):
            if "verdict" in data:
                raise ValueError(REFERENCE_PATCH_VERDICT)
            sent = [k for k in _ANSWER_FIELDS if k in data]
            if len(sent) != 1:
                raise ValueError(REFERENCE_PATCH_ONE_ANSWER.format(got=sent or "none"))
        return data

    def field(self) -> str:
        """The answer field sent (``score`` / ``count`` / ``label`` / ``value``)."""
        return next(k for k in _ANSWER_FIELDS if k in self.model_fields_set)


def _map_field(field: str, value: Any) -> Any:
    """A PATCH map (``criteria_keys`` / ``answers`` / ``regions``): an object naming at least
    one criterion — null (the whole map) and ``{}`` are refused by name."""
    if value is None:
        raise ValueError(REFERENCE_PATCH_MAP_NULL.format(
            field=field, what=REFERENCE_PATCH_NULL_CLEARS[field]))
    if isinstance(value, dict) and not value:
        raise ValueError(REFERENCE_PATCH_MAP_EMPTY.format(field=field))
    return value


class ReferencePatch(_Meta):
    """PATCH /references/{id}: the metadata, the criteria's keys, their expected answers and
    their regions.

    An explicit null clears a title or description. ``criteria_keys`` maps a criterion name
    to its new key (null clears it): a key changes how the reference is FOUND. ``answers``
    maps a criterion name to its new expected answer (``AnswerPatch``) or null (no expected
    answer — the criterion is then no example). ``regions`` maps a criterion name to its new
    outline (``[]`` = the whole page), in ``region_units``; its composite is drawn again. The
    criteria themselves and the page are fixed — a new question is a new reference. Here only
    the shapes are checked (``api.schemas.clean_key``, the length cap, ``AnswerPatch``, the
    region shapes and the grid range); that each name is a criterion, that the reference is
    ready, that keys stay unique, which answer field each criterion takes and that a pixel
    region lies on the page need the record — ``api.references.patch_reference``.
    """

    criteria_keys: Optional[
        dict[str, Optional[Annotated[str, Field(max_length=NAME_MAX_CHARS)]]]
    ] = Field(
        default=None,
        description="{criterion name: key | null} — set (or, with null, clear) each "
                    "named criterion's reference-matching key. Ready references only; "
                    "keys stay unique within the reference.",
    )
    answers: Optional[dict[str, Optional[AnswerPatch]]] = Field(
        default=None,
        description="{criterion name: {<its answer field>, reason?} | null} — set each named "
                    "criterion's expected answer (source: caller), the field its answer type "
                    "takes: score (rating), count (hits), label (label) or value (value; null "
                    "= not on the page); the verdict is derived under the criterion's own pass "
                    "block. null clears the expected answer (the criterion is then no "
                    "example). Ready references only.",
    )
    regions: Optional[dict[str, list[RegionInput]]] = Field(
        default=None, description=_REGIONS_DESCRIPTION + " Each named criterion's composite "
        "is drawn again; region_source becomes caller (whole_page for []). Ready references "
        "only.",
    )
    region_units: Literal["px", "grid"] = Field(
        default="px", description=_REGION_UNITS_DESCRIPTION + " Only with regions.",
    )

    @field_validator("criteria_keys", mode="before")
    @classmethod
    def _criteria_keys(cls, value: Any) -> Any:
        value = _map_field("criteria_keys", value)
        if isinstance(value, dict):
            return {
                name: clean_key(key, f"the key for {name!r}", "null to clear it")
                for name, key in value.items()
            }
        return value

    @field_validator("answers", mode="before")
    @classmethod
    def _answers(cls, value: Any) -> Any:
        return _map_field("answers", value)

    @field_validator("regions", mode="before")
    @classmethod
    def _regions(cls, value: Any) -> Any:
        return _map_field("regions", value)

    @model_validator(mode="after")
    def _something(self) -> "ReferencePatch":
        fields = self.model_fields_set
        if not fields - {"region_units"}:
            raise ValueError(
                REFERENCE_PATCH_REGION_UNITS_ALONE if fields else REFERENCE_PATCH_EMPTY
            )
        if "region_units" in fields and "regions" not in fields:
            raise ValueError(REFERENCE_PATCH_REGION_UNITS_ALONE)
        _check_grid(self.regions, self.region_units)
        return self

    def record_fields(self) -> list[str]:
        """The fields sent that edit the record (a ready reference's only), in order."""
        return [f for f in ("criteria_keys", "answers", "regions") if f in self.model_fields_set]
