"""Every models.yaml default and bound: the confidence: block's (CONFIDENCE_*), the fast: block's
(FAST_DEFAULT_*, FAST_MIN_*, FAST_PREFILL_*, FAST_DEFAULT_RESOLVE_*, FAST_VERIFY_CALIBRATION), the
escalation thresholds (ESCALATE_BELOW_MIN / _MAX, FAST_DEFAULT_ESCALATE_BELOW) and
ESCALATION_MODEL_ENV.
"""

from __future__ import annotations

from scoring.settings import FAST_DIGITS

# How a scoring call's confidence is measured is per model (API.md
# § Confidence; models.yaml's header documents each knob). An entry's own
# value wins over each default here, and an entry with no block is all of
# them — method `stated`, which asks the server for nothing extra and is safe
# on any provider. Constants, not env vars. The fast readout's own logprob
# knobs are below (FAST_DEFAULT_TOP_LOGPROBS, FAST_DEFAULT_MIN_COVERAGE):
# the same values today, kept apart so raising one never changes the other's
# body. The Literal types of method / headline / fallback / number_tokens /
# via stay written out in models.confidence.
#
# confidence.method: what is measured — logprobs | sampling | stated.
CONFIDENCE_DEFAULT_METHOD: str = "stated"
# confidence.headline: which number is the top-level `confidence` — stated |
# calibrated (calibrated needs a fitted confidence.calibration).
CONFIDENCE_DEFAULT_HEADLINE: str = "stated"
# confidence.fallback: what is reported when the measurement is missing.
CONFIDENCE_FALLBACK: str = "stated"

# Merged into a SCORE body; copied per entry, never shared. top_logprobs must
# stay at or under the server's --max-logprobs (vLLM's default is 20).
CONFIDENCE_LOGPROBS_DEFAULT_REQUEST: dict = {"logprobs": True, "top_logprobs": 20}
# Where the response keeps the [{token, logprob, <top_key>}] list
# (inference.measurement; the fast readout reads it at the same path).
CONFIDENCE_LOGPROBS_DEFAULT_ENTRIES_PATH: str = "choices.0.logprobs.content"
# The alternatives' key inside each entry.
CONFIDENCE_LOGPROBS_DEFAULT_TOP_KEY: str = "top_logprobs"
# How the tokenizer writes a number — auto | single | digits
# (common.logprobs.NUMBER_TOKEN_MODES).
CONFIDENCE_LOGPROBS_DEFAULT_NUMBER_TOKENS: str = "auto"
# Below this numeric share of the score position the fallback is reported
# (confidence/assessment.py assess).
CONFIDENCE_LOGPROBS_DEFAULT_MIN_COVERAGE: float = 0.5
# Answers per score call, and the bounds an entry's `n` must stay inside (via
# n_param one call holds n slots of the entry's max_concurrent).
CONFIDENCE_SAMPLING_DEFAULT_N: int = 5
CONFIDENCE_SAMPLING_MIN_N: int = 2
CONFIDENCE_SAMPLING_MAX_N: int = 32
# How the n answers are asked for — n_param (one request, `n` in the body) |
# repeat (n requests, one slot each).
CONFIDENCE_SAMPLING_DEFAULT_VIA: str = "n_param"

# fast.calibration / fast.escalate_below are keyed by answer type, then a
# label's kind ({rating, hits, label: {yesno, choice, levels}} — ANSWER_RULES'
# types and LABEL_KINDS; models._fast FastCalibrations / FastThresholds; a value
# answer has an escalate_below.value leaf and NO calibration leaf yet — its fast confidence
# is the raw probability of the whole written answer, and the form a fitted leaf takes is
# left to its fitting step, so fast.calibration.value is refused at load): a
# hits or label calibration is applied at run time; bin/confidence_calibration.py
# --mode fast fits the rating's and (ZT-603 phase 5, --answer yesno | choice) the
# label yesno / choice ones. fast.calibration also takes FAST_VERIFY_CALIBRATION —
# the BOX loop's fast verify readout (llm/boxes.py _verify_fast), a temperature that
# bin/grounding_experiment.py --fit-verify fits — which is no answer type, so it has
# no escalate_below (FastConfig.calibration_for reads it; escalate_below_for refuses it).
FAST_VERIFY_CALIBRATION: str = "verify"

# The readout letters a label answer is listed with (fast.alphabet's
# default): the 26 capitals, then the 26 small letters — one token each on
# both fast models (box probe 2026-11-13). A model's one-token label_cap is
# min(len(alphabet), fast.top_logprobs - 1); above it the readout writes
# number codes (config.ANSWER_CODE_TIERS).
FAST_DEFAULT_ALPHABET: str = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
# The fewest characters a fast.alphabet may have (yes / no needs two).
FAST_MIN_ALPHABET: int = 2

# The load-time floor on fast.top_logprobs: every digit, plus one more token.
FAST_MIN_TOP_LOGPROBS: int = len(FAST_DIGITS) + 1
# Alternatives asked for — vLLM's --max-logprobs default; never above the server's.
FAST_DEFAULT_TOP_LOGPROBS: int = 20
# Below this share of the answer position on the labels, the readout is incomplete.
FAST_DEFAULT_MIN_COVERAGE: float = 0.5
# The probability cap: an unseen_bound at or above it refuses the readout.
FAST_DEFAULT_MAX_UNSEEN_MASS: float = 0.02
# Merged into a fast body (greedy); copied per entry, never shared.
FAST_DEFAULT_EXTRA_BODY: dict = {"temperature": 0}

# fast.prefill's defaults (models._fast PrefillConfig): the body keys that make the server continue
# the final assistant message (vLLM v0.27.1 and llama.cpp b10840 both take these two — API.md § Answers),
# the path probability under which an open digit branch stays unresolved, the extra calls per unit,
# and the token texts that END a written number besides an empty / whitespace-only token (the box
# probe reports each model's end entry; an entry whose end token differs sets its own end_tokens).
FAST_PREFILL_DEFAULT_BODY: dict = {"continue_final_message": True, "add_generation_prompt": False}
FAST_DEFAULT_RESOLVE_MIN_MASS: float = 0.005
FAST_DEFAULT_RESOLVE_MAX_CALLS: int = 8
FAST_PREFILL_DEFAULT_END_TOKENS: tuple[str, ...] = ("<|im_end|>", "<|endoftext|>")

# The env var naming the ONE models.yaml entry an adaptive criterion
# escalates to — read by models.registry parse_registry from the env mapping it
# is given (never at import). Unset or empty = the registry `default`.
# An id that is not in models.yaml stops startup (decided on static facts —
# no DNS at load); an unavailable entry (its key unset) logs a startup WARN
# and makes adaptive a 400 at submit. It may be external (an https entry
# with a key): the operator designates it, and GET /models `escalation`
# reports where adaptive may send pages.
ESCALATION_MODEL_ENV: str = "CLASSIFIER_ESCALATION_MODEL"
# The bounds of a threshold — options.escalate_below and an entry's
# fast.escalate_below.<answer type>[.<label kind>]: the readout's 0-100 confidence under it
# escalates (0 = never on confidence, only an incomplete / capped readout;
# 100 = always, unless the readout says 100).
ESCALATE_BELOW_MIN: int = 0
ESCALATE_BELOW_MAX: int = 100
# fast.escalate_below for an answer type the entry does not set. A guess
# until bin/confidence_calibration.py --mode fast's escalation curve sets it
# per model.
FAST_DEFAULT_ESCALATE_BELOW: int = 80
