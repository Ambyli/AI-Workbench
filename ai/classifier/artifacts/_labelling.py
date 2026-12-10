"""FileLabeler (file -> kind / format / item / document) and labeler_for."""

from __future__ import annotations

from typing import Any, Optional

from artifacts import store as artifacts_store
from artifacts.naming import (
    _BASE_FILE_RE,
    _FORMAT_FOR_SUFFIX,
    _LAYER_FILE_RE,
    _TEXT_FILE_RE,
    REFERENCES_NAME,
    artifact_url,
)


class FileLabeler:
    """Label every file of one job from its ``regions.json`` and item map.

    The ONE place a file name is turned into ``kind`` / ``format`` / ``item``
    / ``document`` / ``criteria``, used by both the job-result writer
    (``write_job_artifacts``) and the manifest endpoint, so the two cannot
    disagree. Everything is derived from the job's own records, never
    guessed:

      * regions per item — each region's ``page`` in regions.json;
      * text layers per criterion — regions.json's ``criteria[*].text_layers``
        (the same names the manifest's criterion map and each criterion's
        ``artifacts.text`` links carry);
      * document of an item — the ``items`` map (manifest, else regions.json).

    Args:
        regions_doc: The parsed regions.json (``criteria``, ``pages``, ``items``).
        items_map:   ``{"n": {"document", "page", "filename"}}``; defaults to
                     regions.json's own ``items``.
    """

    def __init__(self, regions_doc: dict, items_map: Optional[dict] = None) -> None:
        entries: dict[str, dict] = (regions_doc or {}).get("criteria") or {}
        self.items_map: dict[str, dict] = dict(
            items_map if items_map is not None else (regions_doc or {}).get("items") or {}
        )
        self.all_names: list[str] = sorted(entries)
        self.slug_to_name: dict[str, str] = {
            e.get("slug"): name for name, e in entries.items() if e.get("slug")
        }
        self.name_to_slug: dict[str, str] = {v: k for k, v in self.slug_to_name.items()}
        # item → criteria with at least one region there (any region, rejected
        # LLM attempts included: they are drawable with ?attempt=).
        self.region_items: dict[str, set[int]] = {}
        self.by_item: dict[int, set[str]] = {}
        # text layer file → criteria that read it.
        self.text_layers: dict[str, set[str]] = {}
        self.by_text: dict[str, set[str]] = {}
        for name, entry in entries.items():
            items = {int(r.get("page", 0)) for r in entry.get("regions") or []}
            self.region_items[name] = items
            for n in items:
                self.by_item.setdefault(n, set()).add(name)
            layers = set(entry.get("text_layers") or [])
            self.text_layers[name] = layers
            for layer in layers:
                self.by_text.setdefault(layer, set()).add(name)
        self.image_items: set[int] = {
            int(p.get("page", -1)) for p in (regions_doc or {}).get("pages") or []
        }

    # ── Per item / per document ───────────────────────────────────────────
    def document_of(self, item: int) -> Optional[int]:
        entry = self.items_map.get(str(item))
        return None if entry is None else entry.get("document")

    def items_of_document(self, document: int) -> list[int]:
        return sorted(
            int(n) for n, e in self.items_map.items() if e.get("document") == document
        )

    def text_items(self, layer: str) -> set[int]:
        """The items a text layer covers: its own for ``text.p{n}``, every page
        of document i for ``text.d{i}`` (the pages that search joined)."""
        match = _TEXT_FILE_RE.match(layer)
        if match is None:
            return set()
        if match.group("item") is not None:
            return {int(match.group("item"))}
        return set(self.items_of_document(int(match.group("document"))))

    def items_for(self, name: str) -> set[int]:
        """Items this criterion has regions on or read a text layer for."""
        items = set(self.region_items.get(name, set()))
        for layer in self.text_layers.get(name, set()):
            items |= self.text_items(layer)
        return items

    # ── One file ──────────────────────────────────────────────────────────
    def label(self, name: str) -> dict[str, Any]:
        """``{kind, format?, item, document, criteria}`` for one file name."""
        if name == "manifest.json":
            return self._label("manifest", None, None, None, self.all_names)
        if name == "regions.json":
            return self._label("regions", None, None, None, self.all_names)
        if name == REFERENCES_NAME:
            return self._label("references", None, None, None, self.all_names)
        match = _TEXT_FILE_RE.match(name)
        if match:
            criteria = self.by_text.get(name, set())
            if match.group("item") is not None:
                item = int(match.group("item"))
                return self._label("text", "json", item, self.document_of(item), criteria)
            return self._label("text", "json", None, int(match.group("document")), criteria)
        match = _BASE_FILE_RE.match(name)
        if match:
            item = int(match.group("item"))
            return self._label("base", None, item, self.document_of(item),
                               self.by_item.get(item, set()))
        match = _LAYER_FILE_RE.match(name)
        if match:
            item = int(match.group("item"))
            fmt = _FORMAT_FOR_SUFFIX[match.group("suffix")]
            slug = match.group("slug")
            if slug:
                owner = self.slug_to_name.get(slug)
                criteria = {owner} if owner else set()
            else:
                criteria = self.by_item.get(item, set())
            return self._label("layer", fmt, item, self.document_of(item), criteria)
        return self._label("other", None, None, None, set())

    @staticmethod
    def _label(kind: str, fmt: Optional[str], item: Optional[int],
               document: Optional[int], criteria) -> dict[str, Any]:
        label: dict[str, Any] = {"kind": kind}
        if fmt:
            label["format"] = fmt
        label.update(item=item, document=document, criteria=sorted(criteria))
        return label

    def describe(self, job_id: str, files: list[dict]) -> list[dict]:
        """Store entries (``name``, ``bytes``, ``content_type``) → labelled
        entries with their ``url`` — the shape of ``artifacts.files`` and the
        manifest endpoint's ``files``."""
        return [
            {**f, "url": artifact_url(job_id, f["name"]), **self.label(f["name"])}
            for f in files
        ]


def labeler_for(job_id: str) -> FileLabeler:
    """The labeler for a job's directory as it is on disk."""
    regions_doc = artifacts_store.store.read_json(job_id, "regions.json") or {}
    manifest = artifacts_store.store.read_json(job_id, "manifest.json") or {}
    return FileLabeler(regions_doc, manifest.get("items"))
