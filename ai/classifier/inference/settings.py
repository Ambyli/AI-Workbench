"""MAX_LLM_RETRIES (parse retries of a JSON call)."""

from __future__ import annotations

# MAX_LLM_RETRIES: how many times to retry if the LLM returns unparseable JSON.
# The seconds ONE model request may take are per model (models.yaml
#   `timeout_s`). Responses are NOT streamed, so that bounds the WHOLE
#   generation — queue, prefill, every reasoning token, the JSON answer — and
#   a timeout is an HTTP error: NOT retried, it fails that criterion
#   (call_model) or that localisation attempt (call_model_json). The wait for
#   the model's concurrency slot is outside it.
MAX_LLM_RETRIES: int = 3
