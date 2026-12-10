"""The process-wide artifact store.

``common.vision.ArtifactStore`` holds no state — every call reads the
directory — so one instance serves the writers (``artifacts.writing``,
``artifacts.textlayer``), the TTL sweeper (``artifacts.sweeping``), the delete
hook, and the four artifact routes (``api.artifacts``, through
``artifacts.serving``). Sharing it is free and keeps
CLASSIFIER_ARTIFACT_MAX_BYTES in exactly one place.

Process flow position: the bottom of the artifacts package; imported by
its writers, renderers, serving and sweeping modules and by ``api.artifacts``,
``api.references`` and ``jobs.runners``.
"""

from __future__ import annotations

from common.vision import ArtifactStore

from artifacts.settings import ARTIFACT_DIR, ARTIFACT_MAX_BYTES

store = ArtifactStore(ARTIFACT_DIR, max_bytes=ARTIFACT_MAX_BYTES)
