"""CRITERION_NAME_MAX_CHARS (CLASSIFIER_CRITERION_NAME_MAX_CHARS): a criterion's and
options.reference.criterion's name cap.
"""

from __future__ import annotations

from common import env

# CRITERION_NAME_MAX_CHARS bounds a criterion's `name`. For `llm` criteria the
# name IS the prompt text, and it is also slugified into artifact file names,
# so this is what keeps both bounded. /criterion-types reports the live value.
# (The pattern-length cap, MAX_PATTERN_CHARS, stays in common.documents.textmatch
# because the matcher enforces it for every caller, not just this one.)
CRITERION_NAME_MAX_CHARS: int = env.env_int("CLASSIFIER_CRITERION_NAME_MAX_CHARS", 200, minimum=1)
