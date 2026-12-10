"""The byte cap: per_item_cap, job_byte_cap."""

from __future__ import annotations

from artifacts import store as artifacts_store


def job_byte_cap(job_id: str) -> int:
    """CLASSIFIER_ARTIFACT_MAX_BYTES × the job's item count (0 = no cap).

    Read from the manifest, so the lazy renderer caps a directory exactly as
    the job that wrote it did. A directory with no manifest yet counts as one
    item.
    """
    manifest = artifacts_store.store.read_json(job_id, "manifest.json") or {}
    return per_item_cap() * max(1, len(manifest.get("items") or {}))


def per_item_cap() -> int:
    """The store's cap (CLASSIFIER_ARTIFACT_MAX_BYTES, set in artifacts.store) —
    read off the store so the value lives in exactly one place."""
    return int(artifacts_store.store.max_bytes or 0)
