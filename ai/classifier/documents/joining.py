"""A document's pages' text joined for a document-scope search: PAGE_SEPARATOR, JoinedText,
JoinedSink, join_pages and split_hits (hits back to pages).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from common.documents import TextHit, TextLayer

from artifacts import textlayer as artifacts_textlayer

if TYPE_CHECKING:
    from analysis.context import DocumentContext

# Called with (key, payload) once per distinct document-scope joined layer.
JoinedSink = Callable[[str, dict], Awaitable[None]]

# Joined between a document's pages (each stripped of its own leading and
# trailing whitespace) for a document-scope text search. One plain space:
# the last word of one page and the first word of the next stay two words —
# nothing is glued into a new token — and a phrase that runs over the page
# break reads exactly as it would mid-page. A word HYPHENATED across the
# break ("installa-" / "tion") is not rejoined; the matcher sees "installa-
# tion", which `fuzzy` still finds.
PAGE_SEPARATOR = " "


@dataclass
class JoinedText:
    """A document's pages' text layers joined in page order.

    ``segments`` maps the joined string back to the pages: segment
    ``(start, end, item_ctx, offset)`` says that ``joined[start:end]`` is
    ``item_ctx``'s layer text starting at character ``offset`` (the
    whitespace each page was stripped of is what ``offset`` accounts for).
    """

    key: str
    settings: dict
    text: str
    segments: list[tuple[int, int, DocumentContext, int]]
    layers: dict[int, TextLayer]

    def source(self) -> str:
        """"native" / "ocr" / "none", or "mixed" when the pages differ."""
        sources = {layer.source for layer in self.layers.values() if layer.text.strip()}
        if not sources:
            return "none"
        return sources.pop() if len(sources) == 1 else "mixed"

    def payload(self, document: int) -> dict[str, Any]:
        """The ``text.d{i}.<key>.json`` body — the exact string searched."""
        return {
            "key": self.key,
            "scope": "document",
            "document": document,
            "settings": dict(self.settings),
            "separator": PAGE_SEPARATOR,
            "source": self.source(),
            "chars": len(self.text),
            "text": self.text,
            "segments": [
                {
                    "item": ctx.item,
                    "page": ctx.page.index,
                    "start": start,
                    "end": end,
                    "page_offset": offset,
                    "file": artifacts_textlayer.item_text_file(ctx.item, self.key),
                }
                for start, end, ctx, offset in self.segments
            ],
        }


def join_pages(
    key: str, settings: dict, pairs: list[tuple[DocumentContext, TextLayer]]
) -> JoinedText:
    parts: list[str] = []
    segments: list[tuple[int, int, DocumentContext, int]] = []
    cursor = 0
    for ctx, layer in pairs:
        stripped = layer.text.strip()
        if not stripped:
            continue
        if parts:
            parts.append(PAGE_SEPARATOR)
            cursor += len(PAGE_SEPARATOR)
        offset = len(layer.text) - len(layer.text.lstrip())
        segments.append((cursor, cursor + len(stripped), ctx, offset))
        parts.append(stripped)
        cursor += len(stripped)
    return JoinedText(
        key=key,
        settings=settings,
        text="".join(parts),
        segments=segments,
        layers={ctx.item: layer for ctx, layer in pairs},
    )


def split_hits(joined: JoinedText, hits: list[TextHit]) -> dict[int, list[TextHit]]:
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
