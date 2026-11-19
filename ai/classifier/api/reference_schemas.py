"""Pydantic request models for the /references endpoints.

    POST /references
      ReferenceRequest
        ├── document + page        one page: a photo (JPEG/PNG/HEIC/HEIF/AVIF), an
        │                          SVG, or page `page` of a PDF
        │   (or from_job + from_job_item — a completed /assess job's item)
        ├── criteria   : list[CriterionInput]   — the same model /assess uses
        ├── breakdown  : {name: BreakdownInput} — the answer key, per criterion
        ├── regions    : {name: [RegionInput]}  — where; [] = the whole page
        ├── region_units : "px" | "grid"
        ├── model      : the creation job's registry model (vision only)
        └── title, description, tags

    PATCH /references/{id}
      ReferencePatch — title / description / tags, and criteria_keys (each
      criterion's matching key); the content is not editable.

Everything checkable without the store or the bytes is checked HERE, so it is
a 400 naming the field: one source, not two; ``page`` only with a document;
``criteria`` required unless ``from_job`` supplies them; the cross-criterion
rules (``api.schemas.check_criteria_rules`` — the same function /assess
runs) and criterion keys unique within the reference
(``check_unique_keys``, which /assess does not run: there keys may repeat);
a breakdown verdict that disagrees with its score under the named
criterion's resolved rating pass block (``units.judge_rating`` — the default
bands unless its ``options.answer`` sends a pass block; checked with the
criteria, ``ReferenceRequest.check_keys``); a breakdown for a ``score: false``
criterion; a request-level ``mode`` and a criterion with ``options.mode: "fast"``
or ``"adaptive"`` (a reference records reasoned 1-10 answers —
``config.REFERENCE_REFUSES_READOUT_MODE``), or with an llm hits or label
``options.answer`` (``config.REFERENCE_REFUSES_ANSWER``; a rating with a pass
block is accepted);
breakdown / regions keys that name no criterion; a malformed box or polygon;
grid coordinates outside 0–1000; a blank ``criteria_keys`` value. What needs
the bytes (the page exists, a pixel region lies inside it) or the store
(``from_job``'s job, PATCH's record) is checked by ``api.references`` before
anything is queued or written.

Process flow position: imported by ``api.references`` only.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from api.criterion_options import NAME_MAX_CHARS, check_model_id
from api.schemas import (
    CriterionInput,
    DocumentInput,
    check_criteria_rules,
    check_model_rules,
    check_unique_keys,
    clean_key,
)
from config import (
    LLM_BBOX_GRID,
    MODE_NOT_REQUEST_LEVEL,
    READOUT_MODES,
    REFERENCE_DESCRIPTION_MAX_CHARS,
    REFERENCE_MAX_TAGS,
    REFERENCE_REASON_MAX_CHARS,
    REFERENCE_REFUSES_READOUT_MODE,
    REFERENCE_REFUSES_ANSWER,
    REFERENCE_TAG_MAX_CHARS,
    REFERENCE_TITLE_MAX_CHARS,
    SCORE_HI,
    SCORE_LO,
)
import units

# A job id is common.jobs' 12 hex.
_JOB_ID_RE = re.compile(r"^[0-9a-f]{12}$")


class BreakdownInput(BaseModel):
    """One criterion's expected answer: the score, and optionally its verdict
    (which must agree with the score under the criterion's rating pass block —
    ``ReferenceRequest.check_keys``, which fills it in) and a reason."""

    model_config = ConfigDict(extra="forbid")

    score: int = Field(ge=SCORE_LO, le=SCORE_HI, description="The expected 1-10 score.")
    verdict: Optional[Literal["PASS", "MARGINAL", "FAIL"]] = Field(
        default=None,
        description="Optional; must be the score's verdict under the criterion's pass block "
                    "(options.answer.pass; the defaults: 7-10 PASS, 4-6 MARGINAL, 1-3 FAIL).",
    )
    reason: Optional[str] = Field(
        default=None,
        max_length=REFERENCE_REASON_MAX_CHARS,
        description="Why — shown to the model as the example's caption.",
    )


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
        description="Required with `document`; with `from_job`, omitted means the job's own.",
    )
    breakdown: dict[str, BreakdownInput] = Field(
        default_factory=dict,
        description="{criterion name: {score, verdict?, reason?}} — the answer key. "
                    "Missing names are classified by the creation job.",
    )
    regions: dict[str, list[RegionInput]] = Field(
        default_factory=dict,
        description="{criterion name: [{box} | {polygon}]} — where. A missing name is "
                    "located automatically; [] means the whole page is the example.",
    )
    region_units: Literal["px", "grid"] = Field(
        default="px",
        description="'px': original page pixels. 'grid': 0-1000 on both axes "
                    "(recommended for a PDF page, whose pixel size depends on the render DPI).",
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
        return check_model_id(value)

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
            # Explicit fast / adaptive criteria (both start with a readout,
            # and adaptive's stays the answer whenever it does not escalate).
            for mode in READOUT_MODES:
                names = [
                    c.name for c in self.criteria
                    if c.reads_out() and c.resolved_options().get("mode") == mode
                ]
                if names:
                    raise ValueError(REFERENCE_REFUSES_READOUT_MODE.format(mode=mode, names=names))
            # Hits and label answers: a reference records reasoned 1-10 answers
            # (its expected answer becomes a later prompt's caption); a rating
            # with a pass block is accepted.
            typed = [c.name for c in self.criteria if c.reports_answer()]
            if typed:
                raise ValueError(REFERENCE_REFUSES_ANSWER.format(names=typed))
            self.check_keys([c.name for c in self.criteria], {c.name: c for c in self.criteria})
        # Every model the creation job uses must see images: the job model,
        # and each criterion's own options.model. (A from_job reference's
        # criteria are only known once the job is read; api.references
        # checks them then.)
        check_model_rules(self.criteria or [], self.model, require_vision=True)
        if self.region_units == "grid":
            for name, regions in self.regions.items():
                for region in regions:
                    if any(v > LLM_BBOX_GRID for v in region.coordinates()):
                        raise ValueError(
                            f"regions[{name!r}]: grid coordinates run 0-{int(LLM_BBOX_GRID)}"
                        )
        return self

    def check_keys(self, names: list[str], by_name: dict[str, CriterionInput]) -> None:
        """Every breakdown / regions key names a criterion; no breakdown for a
        ``score: false`` criterion; each breakdown's verdict agrees with its score under
        the named criterion's resolved rating pass block (``units.judge_rating``), and an
        omitted one is filled in from it. Raises ValueError. Called again by the
        endpoint once ``from_job`` has supplied the criteria."""
        known = set(names)
        for field, keys in (("breakdown", self.breakdown), ("regions", self.regions)):
            stray = sorted(k for k in keys if k not in known)
            if stray:
                raise ValueError(
                    f"{field} names {stray}, which are not criteria of this reference "
                    f"(known: {sorted(known)})"
                )
        unscored = sorted(k for k in self.breakdown if not by_name[k].score)
        if unscored:
            raise ValueError(
                f"breakdown for {unscored}: a score: false criterion has no expected answer"
            )
        for name, bd in self.breakdown.items():
            c = by_name[name]
            block = units.rating_pass(c.type, c.resolved_options(), c.score)
            derived = units.judge_rating(bd.score, block)
            if bd.verdict is not None and bd.verdict != derived:
                raise ValueError(
                    f"breakdown[{name!r}]: verdict {bd.verdict} does not match score {bd.score} "
                    f"(a {bd.score} is {derived} under the criterion's pass block "
                    f"min {block['min']}, marginal_min {block['marginal_min']}); send the score alone or the matching verdict"
                )
            bd.verdict = derived


class ReferencePatch(_Meta):
    """PATCH /references/{id}: the metadata, and the criteria's keys.

    An explicit null clears a title or description. ``criteria_keys`` maps a
    criterion name to its new key (null clears it): a key changes how the
    reference is FOUND, not what it teaches, so it sits with the lookup
    metadata — and a reference saved without keys can be keyed without being
    re-created. Everything else (the criteria themselves, answers, regions,
    page) is immutable — a new answer key is a new reference. Here only the
    key grammar is checked (``api.schemas.clean_key`` and the length cap);
    that each name is a criterion, that the reference is ready and that its
    keys stay unique need the record — ``api.references.patch_reference``.
    """

    criteria_keys: Optional[
        dict[str, Optional[Annotated[str, Field(max_length=NAME_MAX_CHARS)]]]
    ] = Field(
        default=None,
        description="{criterion name: key | null} — set (or, with null, clear) each "
                    "named criterion's reference-matching key. Ready references only; "
                    "keys stay unique within the reference.",
    )

    @field_validator("criteria_keys", mode="before")
    @classmethod
    def _criteria_keys(cls, value: Any) -> Any:
        if value is None:
            raise ValueError(
                "criteria_keys is an object {criterion name: key | null}; null clears "
                "one criterion's key, not the map"
            )
        if isinstance(value, dict):
            if not value:
                raise ValueError("criteria_keys is empty; name at least one criterion")
            return {
                name: clean_key(key, f"the key for {name!r}", "null to clear it")
                for name, key in value.items()
            }
        return value

    @model_validator(mode="after")
    def _something(self) -> "ReferencePatch":
        if not self.model_fields_set:
            raise ValueError(
                "send at least one of 'title', 'description', 'tags', 'criteria_keys'"
            )
        return self
