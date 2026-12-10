"""classifier_artifact_bytes / classifier_artifact_dirs."""

from __future__ import annotations

from prometheus_client import Gauge

artifact_bytes = Gauge(
    "classifier_artifact_bytes",
    "Total bytes held in CLASSIFIER_ARTIFACT_DIR across all jobs",
)
artifact_dirs = Gauge(
    "classifier_artifact_dirs",
    "Number of per-job artifact directories currently on disk",
)
