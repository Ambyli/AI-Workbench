"""The `text` evaluator — deterministic search of one text layer.

No tokens, no image: a ``text`` criterion is answered by
``common.documents.match_text`` against the text layer ITS ``options.ocr``
produces (native, or OCR'd — see ``analysis.context.text_layer``, which
memoises one layer per item and setting and stores each as
``text.p{n}.<key>.json``). The scoring rubric is the interesting part — a
fuzzy near miss scores 1-6 in proportion to how close it got, so "almost
there" is distinguishable from "not there at all".

A text criterion answers in one of two answer types (ZT-603 phase 3b — its
resolved ``options.answer``, ``units.answer_type_of``):

    hits    (the default) its matches, judged against ``answer.pass.min``:
            the count — exact, a point — is the unit
            (``units.hits_unit``, carrying the best ratio the rubric reads),
            ``units.judge_hits_text`` its score and verdict (today's
            scores; a near miss of 4-6 is MARGINAL), :func:`hits_reason` its
            sentence. Unjudged (``score: false``): the count, found at 1.
    rating  how close its best match comes, 1-10:
            ``units.rate_closeness`` — fuzzy: 7 at the threshold up to 10 at a
            perfect match, unrounded, a near miss 1-6; contains / exact /
            regex 10 / 1 — judged under the criterion's rating pass block
            (``units.judge_rating``). The unit is a rating point.

Two unit shapes, picked by ``options.scope``:

    "page"      (default) one unit per ITEM: this page's layer alone —
                ``evaluate(c, ctx)``, the shared evaluator interface.
    "document"  one unit per DOCUMENT: its pages' layers joined in page order
                with ``context.PAGE_SEPARATOR`` (``DocumentGroup.joined_text``,
                stored as ``text.d{i}.<key>.json``), so a phrase broken over
                a page break still matches — ``evaluate_document(c, group)``.
                Each hit's character offsets are mapped back to the page they
                landed on, and a hit that crosses the break is split into one
                part per page, so every region carries its own item.

    text_options()    — the criterion's resolved options, its resolved answer
                        among them.
    judge()           — a unit's ``(score, verdict, reason, unit)`` under its
                        answer type.
    hits_reason()     — the hits sentence for a count and a best ratio. Also
                        what a hits ``mean`` / ``sum`` aggregate words its
                        combined count with (``analysis.aggregate``, beside
                        ``units.judge_hits_text``), so the two cannot drift.
    _text_regions()   — where the hits landed, from whichever source has
                        geometry (OCR line polygons, or PyMuPDF on a native
                        PDF page).

Process flow position: one of the four evaluators ``analysis.scheduler``
dispatches to.
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from common.documents import (
    Document,
    Page,
    TextHit,
    TextLayer,
    match_text,
    ocr_line_regions,
    page_with_layer,
    pdf_text_regions,
)
from common.vision import Region

from analysis.context import DocumentContext, DocumentGroup, JoinedText, document_text_file
from analysis.outcome import Outcome
from analysis.result_specs import (
    AGGREGATE_FIELD,
    UNIT_FIELD,
    METRIC_FIELD,
    VALUE_FIELD,
    FieldSpec,
    ResultSpec,
    result_spec,
    with_metric,
)
import units
from api.schemas import CriterionInput
from config import (
    FUZZY_CREDIT_FLOOR,
    HITS_DEFAULT_PASS_MIN,
    SCORE_LO,
    TEXT_AGGREGATE_MAX_SNIPPETS,
    TEXT_RATING_REASON,
    TEXT_REASON_ABSENT,
    TEXT_REASON_ABSENT_UNJUDGED,
    TEXT_REASON_FOUND,
    TEXT_REASON_NEAR_MISS,
    TEXT_REASON_NO_TEXT,
    TEXT_REASON_RATIO,
    TEXT_REASON_UNDER_MIN,
    TEXT_REGION_MAX_HITS,
)
from logger import logger
from utils import exact


# The detail a `text` result carries — the match record — declared here,
# beside `_detail` / `_no_text_detail` and the aggregator's sum (which builds
# the same record), and registered by type (analysis.result_specs). Checked
# against real output by unit-tests/classifier/test_result_specs.py.
TEXT_RESULT = ResultSpec(
    type="text",
    metric="count",
    metric_from="detail",
    fields={
        "metric": METRIC_FIELD,
        "value": VALUE_FIELD,
        "found": FieldSpec(
            "Whether count reached answer.pass.min (unjudged, or a rating answer: 1)", "boolean",
        ),
        "count": FieldSpec(
            "Hits found — a whole number per unit; under a hits aggregate the combined count: "
            "sum adds, mean averages (may be fractional), any / worst the chosen member's",
            "number",
        ),
        "best_ratio": FieldSpec(
            "Best similarity seen, 0-1 — 1.0 for a literal/regex hit; under a hits mean / sum "
            "the members' best", "number",
        ),
        "mode": FieldSpec("The match mode used", "string", stable=True),
        "pattern": FieldSpec("What was searched for", "string", stable=True),
        "snippets": FieldSpec(
            f"Up to {TEXT_AGGREGATE_MAX_SNIPPETS} context excerpts around the hits; under a hits "
            "mean / sum the members' first, each tagged `from`", "array",
        ),
        "searched_chars": FieldSpec(
            "Characters searched; under a hits mean / sum the members' added", "integer",
        ),
        "case_sensitive": FieldSpec("Whether matching was case-sensitive", "boolean", stable=True),
        "pass_min": FieldSpec(
            "answer.pass.min — the hits a judged hits answer needs to PASS; null unjudged "
            "(score: false) and for a rating answer", "integer", stable=True, nullable=True,
        ),
        "fuzzy_threshold": FieldSpec(
            "Similarity a fuzzy window must reach; null for other modes", "number", stable=True,
            nullable=True,
        ),
        "text_source": FieldSpec(
            "native | ocr | none — or `mixed` under a hits mean / sum over members that differ",
            "string",
        ),
        "scope": FieldSpec(
            "`document` when the pages were searched joined", "string",
            stable=True, when="options.scope is document",
        ),
        "separator": FieldSpec(
            "What joined the pages", "string", stable=True, when="options.scope is document",
        ),
        "items_with_hits": FieldSpec(
            "Items the hits landed on", "array", when="options.scope is document",
        ),
        "unit": UNIT_FIELD,
        "aggregate": AGGREGATE_FIELD,
    },
    notes=("The full text searched is the `text.<key>.json` artifact the result links to.",),
)


def _confidence(layer: TextLayer) -> int:
    """How much to trust the text that was searched, 0-100.

    Native text is exact (100); OCR'd text is only as trustworthy as the
    recogniser said it was; no text at all is 0.
    """
    if not layer.text.strip():
        return 0
    if layer.source == "ocr":
        return int(round((layer.confidence or 0.0) * 100))
    return 100


def text_options(c: CriterionInput) -> dict:
    """``c``'s resolved text options — its resolved ``answer`` always in them: what the
    evaluator judges by (the hits aggregate reads the same, ``units.reporting``)."""
    return c.resolved_options()


def hits_need(opts: dict, judged: bool) -> int:
    """The hits a unit needs to be ``found``: ``answer.pass.min`` when the hits answer is
    judged, else 1 (an unjudged count, or a rating answer, which has no hits threshold)."""
    block = units.pass_block("text", opts, judged)
    if block is None or "min" not in block or "marginal_min" in block:
        return HITS_DEFAULT_PASS_MIN
    return int(block["min"])


def _min_text(need: int) -> str:
    return units.count_text(need)


def hits_reason(count, best_ratio: float, opts: dict, searched_chars: int, *, judged: bool = True) -> str:
    """The hits sentence for ``count`` hits (a point; under a hits mean a fraction) and the best
    ratio, against the criterion's ``answer.pass.min`` (``need``; unjudged 1):

      * at or over it — ``config.TEXT_REASON_FOUND`` (today's sentence);
      * a shortfall, ``0 < count < need`` — ``TEXT_REASON_UNDER_MIN`` ("Found 1x via
        contains match, under min 2."; the score is today's);
      * no hit, a fuzzy best ratio at or over ``FUZZY_CREDIT_FLOOR`` — ``TEXT_REASON_NEAR_MISS``
        (today's);
      * no hit — ``TEXT_REASON_ABSENT`` ("… (contains match, min 1)."), unjudged
        ``TEXT_REASON_ABSENT_UNJUDGED``.
    """
    need = hits_need(opts, judged)
    value = exact(count)
    ratio = TEXT_REASON_RATIO.format(best=best_ratio) if opts["match"] == "fuzzy" else ""
    shown = units.count_text(value, [need])
    if value >= need:
        return TEXT_REASON_FOUND.format(count=shown, match=opts["match"], ratio=ratio)
    if value > 0:
        return TEXT_REASON_UNDER_MIN.format(count=shown, match=opts["match"], ratio=ratio,
                                            min=_min_text(need))
    if opts["match"] == "fuzzy" and best_ratio >= FUZZY_CREDIT_FLOOR:
        return TEXT_REASON_NEAR_MISS.format(best=best_ratio, threshold=opts["fuzzy_threshold"])
    if not judged:
        return TEXT_REASON_ABSENT_UNJUDGED.format(pattern=opts["pattern"], searched=searched_chars,
                                                  match=opts["match"])
    return TEXT_REASON_ABSENT.format(pattern=opts["pattern"], searched=searched_chars,
                                     match=opts["match"], min=_min_text(need))


def judge(count, best_ratio: float, opts: dict, searched_chars: int, *,
          judged: bool) -> tuple[Any, str, str, units.Unit]:
    """One unit's ``(score, verdict, reason, unit)`` under the criterion's answer type:

      * hits — ``units.judge_hits_text`` (HEAD's score for any count against ``pass.min``, its
        verdict under the default bands), :func:`hits_reason`, a hits point carrying the best
        ratio (``units.hits_unit``). Unjudged, the rubric at ``pass.min`` 1 (the scheduler
        drops the judgement; the count is the report).
      * rating — ``units.rate_closeness`` (unrounded, stored by ``units.as_number`` on its
        verdict's side of each line), judged by the criterion's rating pass block; the reason
        ``config.TEXT_RATING_REASON`` when a fuzzy match reached the threshold, else the hits
        sentence at min 1; a rating point.
    """
    answer = opts.get("answer")
    if units.answer_type_of("text", answer) == "rating":
        block = units.rating_pass("text", opts, judged)
        exact_score = units.rate_closeness(best_ratio, opts)
        verdict = units.judge_rating(exact_score, block)
        score = units.as_number(exact_score, units.rating_lines(block))
        if opts["match"] == "fuzzy" and best_ratio >= opts["fuzzy_threshold"]:
            reason = TEXT_RATING_REASON.format(
                count=units.count_text(count), best=best_ratio, threshold=opts["fuzzy_threshold"],
                score=units.score_text(exact_score, units.rating_lines(block)))
        else:
            reason = hits_reason(count, best_ratio, opts, searched_chars, judged=False)
        return score, verdict, reason, units.rating_unit(exact_score)
    hits_opts = opts if judged else {**opts, "answer": {**(answer or {}), "pass": None}}
    score, verdict = units.judge_hits_text(count, best_ratio, hits_opts)
    reason = hits_reason(count, best_ratio, opts, searched_chars, judged=judged)
    return score, verdict, reason, units.hits_unit(count, best_ratio=best_ratio)


def _no_text(c: CriterionInput, opts: dict, source: str, ref: dict) -> Outcome:
    logger.info("text_eval: '%s' — no text layer under ocr=%s", c.name, opts["ocr"])
    if units.answer_type_of("text", opts.get("answer")) == "rating":
        verdict = units.judge_rating(SCORE_LO, units.rating_pass("text", opts, c.score))
        unit = units.rating_unit(SCORE_LO)
    else:
        verdict = "FAIL"
        unit = units.hits_unit(0, best_ratio=0)
    return Outcome(
        method="text",
        score=SCORE_LO,
        verdict=verdict,
        confidence=0,
        reason=TEXT_REASON_NO_TEXT.format(ocr=opts["ocr"]),
        detail=_no_text_detail(opts, source, c.score),
        text_layer=ref,
        unit=unit,
    )


def pass_min(opts: dict, judged: bool) -> Optional[int]:
    """The record's ``pass_min``: a judged hits answer's ``pass.min``, else null."""
    block = units.pass_block("text", opts, judged)
    if block is None or "marginal_min" in block:
        return None
    return int(block["min"])


def _match(view: Document, c: CriterionInput, opts: dict, locate: bool):
    return match_text(
        view,
        opts["pattern"],
        opts["match"],
        case_sensitive=opts["case_sensitive"],
        fuzzy_threshold=opts["fuzzy_threshold"],
        min_count=hits_need(opts, c.score),
        locate=locate,
        label=c.name,
    )


def _detail(res, opts: dict, source: str, judged: bool) -> dict:
    """The match record, in the declared shape (``analysis.result_specs``)."""
    detail = res.as_dict()
    detail.pop("pages", None)  # one page (or one joined document) per unit
    for snippet in detail.get("snippets", []):
        snippet.pop("page", None)
    detail.update(
        case_sensitive=opts["case_sensitive"],
        pass_min=pass_min(opts, judged),
        fuzzy_threshold=opts["fuzzy_threshold"] if opts["match"] == "fuzzy" else None,
        text_source=source,
    )
    return with_metric(detail, "text", detail.get("count", 0))


def _no_text_detail(opts: dict, source: str, judged: bool) -> dict:
    """The match record for "there was no text to search" — the same keys as
    any other text result, so a consumer never has to special-case it."""
    return with_metric(
        {
            "found": False,
            "count": 0,
            "best_ratio": 0.0,
            "mode": opts["match"],
            "pattern": opts["pattern"],
            "snippets": [],
            "searched_chars": 0,
            "case_sensitive": opts["case_sensitive"],
            "pass_min": pass_min(opts, judged),
            "fuzzy_threshold": opts["fuzzy_threshold"] if opts["match"] == "fuzzy" else None,
            "text_source": source,
        },
        "text",
        0,
    )


@result_spec(TEXT_RESULT)
async def evaluate(c: CriterionInput, ctx: DocumentContext) -> Outcome:
    """Score one text criterion against this item's own text layer."""
    opts = text_options(c)
    view, layer = await ctx.text_document(opts["ocr"])
    ref = ctx.layer_ref(opts["ocr"], layer)

    if not layer.text.strip():
        return _no_text(c, opts, layer.source, ref)

    locate = ctx.geometry is not None
    res = _match(view, c, opts, locate)
    score, verdict, reason, unit = judge(res.count, res.best_ratio, opts, res.searched_chars,
                                         judged=c.score)
    detail = _detail(res, opts, layer.source, c.score)
    regions = await asyncio.to_thread(_text_regions, view, c.name, opts, res) if locate else []
    logger.info(
        "text_eval: '%s' item=%d pattern=%r match=%s found=%s count=%d score=%s regions=%d",
        c.name, ctx.item, opts["pattern"], opts["match"], res.found, res.count, score,
        len(regions),
    )
    return Outcome(
        method="text",
        score=score,
        verdict=verdict,
        confidence=_confidence(layer),
        reason=reason,
        detail=detail,
        regions=regions,
        text_layer=ref,
        unit=unit,
    )


def _text_regions(view: Document, name: str, opts: dict, res) -> list[Region]:
    """Where the hits landed, from whichever source has geometry.

      OCR'd layer      ``match_text(locate=True)`` already mapped the offsets
                       to line polygons, in page-image pixels.
      Native PDF text  needs the file itself — ``pdf_text_regions`` re-opens
                       ``doc.source_bytes`` (always kept for a PDF here).
                       An SVG's ``<text>`` is the same case: MuPDF re-opens
                       it with ``filetype="svg"``.

    .txt / .docx have no geometry and yield nothing — their hits are still
    reported in ``detail.snippets``.
    """
    regions: list[Region] = list(res.regions)
    page = view.pages[0]
    if view.kind in ("pdf", "svg") and page.text_source == "native" and view.source_bytes:
        hits = list(res.hits)
        if hits or opts["match"] in ("contains", "exact"):
            regions.extend(
                pdf_text_regions(
                    view.source_bytes,
                    page,
                    hits,
                    pattern=opts["pattern"],
                    mode=opts["match"],
                    label=name,
                    max_regions=TEXT_REGION_MAX_HITS,
                    filetype=view.kind,
                )
            )
    return regions[:TEXT_REGION_MAX_HITS]


# ---------------------------------------------------------------------------
# scope: "document"
# ---------------------------------------------------------------------------


@result_spec(TEXT_RESULT)
async def evaluate_document(c: CriterionInput, group: DocumentGroup) -> Outcome:
    """Score one text criterion against a document's pages joined in order."""
    opts = text_options(c)
    joined = await group.joined_text(opts["ocr"])
    ref = {
        "key": joined.key,
        "name": document_text_file(group.index, joined.key),
        "source": joined.source(),
        "chars": len(joined.text),
    }
    if not joined.text.strip():
        return _no_text(c, opts, joined.source(), ref)

    # One synthetic page carrying the joined text: `match_text` searches it
    # exactly as it would a page, and its offsets index `joined.text`.
    flat = Document(
        kind=group.doc.kind,
        filename=group.doc.filename,
        pages=[Page(index=0, text=joined.text, text_source="native")],
    )
    res = _match(flat, c, opts, locate=True)
    score, verdict, reason, unit = judge(res.count, res.best_ratio, opts, res.searched_chars,
                                         judged=c.score)
    detail = _detail(res, opts, joined.source(), c.score)
    per_item = _split_hits(joined, res.hits)
    detail["scope"] = "document"
    detail["separator"] = joined.payload(group.index)["separator"]
    detail["items_with_hits"] = sorted(per_item)
    regions = await asyncio.to_thread(_document_regions, group, joined, per_item, c.name, opts)

    confidences = [
        _confidence(layer) for layer in joined.layers.values() if layer.text.strip()
    ]
    logger.info(
        "text_eval: '%s' document=%d (scope document, %d pages) count=%d score=%s regions=%d",
        c.name, group.index, len(group.items), res.count, score, len(regions),
    )
    return Outcome(
        method="text",
        score=score,
        verdict=verdict,
        # The joined text is only as trustworthy as its least trustworthy page.
        confidence=min(confidences) if confidences else 0,
        reason=reason,
        detail=detail,
        regions=regions,
        text_layer=ref,
        unit=unit,
    )


def _split_hits(joined: JoinedText, hits: list[TextHit]) -> dict[int, list[TextHit]]:
    """Joined-text hits → per-item hits in each page's OWN layer offsets.

    A hit crossing a page break yields one part per page it covers; the
    separator itself belongs to no page and is dropped.
    """
    out: dict[int, list[TextHit]] = {}
    for hit in hits:
        for start, end, ctx, offset in joined.segments:
            lo, hi = max(hit.start, start), min(hit.end, end)
            if lo >= hi:
                continue
            local_start = lo - start + offset
            local_end = hi - start + offset
            text = joined.text[lo:hi]
            out.setdefault(ctx.item, []).append(
                TextHit(ctx.page.index, local_start, local_end, hit.ratio, text)
            )
    return out


def _document_regions(
    group: DocumentGroup,
    joined: JoinedText,
    per_item: dict[int, list[TextHit]],
    name: str,
    opts: dict,
) -> list[Region]:
    """Each page's share of the hits → regions on THAT page (``page = item``).

    OCR'd pages map through their line polygons; native PDF (and SVG) pages
    through PyMuPDF word-span reconstruction — used for EVERY match mode
    here, since a literal ``search_for(pattern)`` cannot find half a phrase
    whose other half is on the next page. .txt / .docx pages have no
    geometry.
    """
    by_item = {ctx.item: ctx for ctx in group.items}
    regions: list[Region] = []
    for item, hits in sorted(per_item.items()):
        ctx = by_item[item]
        if ctx.geometry is None:
            continue
        layer: Optional[TextLayer] = joined.layers.get(item)
        page = page_with_layer(ctx.page, layer)
        found: list[Region] = []
        if layer is not None and layer.source == "ocr":
            found = ocr_line_regions(page, hits, name, max_regions=TEXT_REGION_MAX_HITS)
        elif (
            ctx.doc.kind in ("pdf", "svg")
            and page.text_source == "native"
            and ctx.doc.source_bytes
        ):
            found = pdf_text_regions(
                ctx.doc.source_bytes,
                page,
                hits,
                pattern=opts["pattern"],
                mode="fuzzy",
                label=name,
                max_regions=TEXT_REGION_MAX_HITS,
                filetype=ctx.doc.kind,
            )
        for region in found:
            region.page = item
        regions.extend(found)
    return regions[:TEXT_REGION_MAX_HITS]
