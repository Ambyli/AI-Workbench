"""SCORE_LO / SCORE_HI, the default bands (SCORE_PASS_MIN, SCORE_MARGINAL_MIN, DEFAULT_RATING_PASS),
CONFIDENCE_MIN / CONFIDENCE_MAX, and the score as the one-token readout writes it (FAST_DIGITS,
FAST_SCORE_OFFSET: 1-10 read as the digits 0-9).
"""

from __future__ import annotations

# Every criterion of every type is scored on ONE integer scale, SCORE_LO to
# SCORE_HI, and its verdict is read off the score by scoring.banding.verdict_from_score:
# PASS from SCORE_PASS_MIN up, MARGINAL from SCORE_MARGINAL_MIN up, FAIL below
# — 7-10, 4-6, 1-3. A DEFINITION, not a knob: the same scale is written out as
# text the model and the caller read — config.HINT_RUBRICS, the scoring and verify
# prompts in llm/prompts.py (pinned by hash), config.FAST_RUBRICS / FAST_INSTRUCTION
# (the readout's digits are this scale moved down by one), the AnswerPatch
# score description (api/reference_schemas.py), classifier.schemas.json's score
# bounds and API.md — and each CV detector's curve places its scores in these
# bands (opencv/_*.py: the curve is the detector's own, only
# its clamp to the scale reads these). Change all of them together. A clamp
# to the scale reads SCORE_LO / SCORE_HI (llm/validate.py, llm/boxes.py,
# llm/confidence.py, confidence/assessment.py, inference/measurement.py, analysis/aggregate.py,
# weighting/overall.py,
# analysis/references.py, analysis/text_eval.py, analysis/detector_eval.py,
# api/reference_schemas.py, the opencv/ detectors); a line that IS the
# PASS line reads SCORE_PASS_MIN (config.LLM_BBOX_VERIFY_PASS's default, a
# detector hit under config.DETECTOR_STRONG_SCORE, a fuzzy near miss's ceiling).
# Each criterion's own rating pass block (options.answer.pass — ZT-603 phase
# 3b) moves ITS lines; the box loop's presence gate is that block's min
# (llm/boxes.wants_boxes).
#
# The lowest score: absent, unreadable, nothing found.
SCORE_LO: int = 1
# The highest score: clearly present, a full hit.
SCORE_HI: int = 10
# The lowest PASS score; the PASS band is SCORE_PASS_MIN..SCORE_HI.
SCORE_PASS_MIN: int = 7
# The lowest MARGINAL score; below it is FAIL, from SCORE_LO.
SCORE_MARGINAL_MIN: int = 4
# The default rating pass block (options.answer {"type": "rating"} with no pass; every cv /
# detector criterion; the request-level overall verdict, weighting/overall.py).
# scoring.banding.verdict_from_score takes a pass block as a REQUIRED argument: a site with no
# criterion of its own passes this. scoring.banding.score_band reads it too: the integer scores each
# default verdict spans (a cv detector's score is clamped into its verdict's band,
# opencv/measurement.cv_result — ZT-603 phase 3b).
DEFAULT_RATING_PASS: dict[str, int] = {"min": SCORE_PASS_MIN, "marginal_min": SCORE_MARGINAL_MIN}

# The confidence scale. A model's STATED confidence (llm/validate.py clamp_answer /
# stated_confidence, which the label and hits validators share) is clamped to
# CONFIDENCE_MIN..CONFIDENCE_MAX by scoring.clamping.clamp_confidence — a label or hits
# readout's confidence too (llm/answers.py, through scoring.clamping.percent); what a missing or
# unreadable one becomes is config.py's STATED_CONFIDENCE_DEFAULT / STATED_SCORE_DEFAULT.
CONFIDENCE_MIN: int = 0
CONFIDENCE_MAX: int = 100

# The fast readout's scale (config.py § Prompt wording, "The fast readout",
# spells it out): the labels read from the answer token
# (inference.reading.call_readout) and what llm.confidence.rate_readout adds to a
# digit to make the 1-10 score. A DEFINITION, not a knob: it is tied to the
# score scale (SCORE_LO / SCORE_HI — ten digits for ten scores, digit 0 is
# SCORE_LO) and the verdict bands (SCORE_PASS_MIN / SCORE_MARGINAL_MIN, above),
# and "score = digit + 1" is also written out in config's FAST_RUBRICS,
# FAST_INSTRUCTION, prompt.wording's FAST_TEXT_ONLY_SENTENCE "answer 4", the LLMOptions.mode
# description (LLM_MODE_FIELD_DESCRIPTION) and criterion_types()'s mode block
# (MODE_FAST_SUMMARY), LLM_RESULT's confidence FieldSpec (analysis/llm_eval.py),
# the fast verify scale (llm/prompts.py, from config.VERIFY_SCALE_ANCHORS) and
# API.md § Fast mode — change all of them together.
FAST_DIGITS: tuple[str, ...] = tuple("0123456789")
FAST_SCORE_OFFSET: int = SCORE_LO
