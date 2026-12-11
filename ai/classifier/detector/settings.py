"""DETECTOR_URL (empty = off), DETECTOR_MIN_SCORE, DETECTOR_TIMEOUT_S,
DETECTOR_MAX_LABELS_PER_CALL.
"""

from __future__ import annotations

import os

from common import env

# The `ai/detector` container (OWLv2 by default) turns a free-text label into
# boxes, which is what lets an arbitrary "has bicycle" criterion localise
# without a vision LLM. Used by `detector` criteria, and by `cv` criteria with
# no OpenCV detector when their `fallback` resolves to "detector".
#
# DETECTOR_URL empty = the feature is off. A `detector` criterion (or a `cv`
# criterion whose `fallback` is explicitly "detector") is then refused at
# submit with a 400, and a `cv` criterion's default fallback resolves to "llm"
# instead. A detector that IS configured but fails at run time fails only the
# criterion that asked it (status "error"), never the job.
#
# DETECTOR_MIN_SCORE is the default confidence floor (a `detector`
# criterion's `options.threshold` overrides it) — sent as the detector's
# `threshold` AND used to decide whether the criterion passes on the
# detector's evidence alone. It is deliberately the same number: two floors
# would mean boxes that count as regions but not as evidence.
#
# DETECTOR_TIMEOUT_S bounds one /detect call. A page image on the shared GPU
# answers in a few hundred ms; the CPU fallback takes a few seconds, and 30 s
# is generous for either without letting a wedged service hold a worker.
#
# DETECTOR_MAX_LABELS_PER_CALL bounds how many labels go in one request. The
# detector embeds every label as its own query, so its cost is linear and its
# own DETECTOR_MAX_LABELS caps the list; a page needing more labels than this
# is split across several calls rather than rejected.
DETECTOR_URL: str = os.environ.get("DETECTOR_URL", "").strip().rstrip("/")
DETECTOR_MIN_SCORE: float = env.env_float("DETECTOR_MIN_SCORE", 0.25)
DETECTOR_TIMEOUT_S: float = env.env_float("DETECTOR_TIMEOUT_S", 30)
DETECTOR_MAX_LABELS_PER_CALL: int = env.env_int("DETECTOR_MAX_LABELS_PER_CALL", 16, minimum=1)
