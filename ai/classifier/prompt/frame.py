"""The scoring call's shared layout: the source sentence, the reasoned and fast request bodies
shared by the answer types (_answer_body, _fast_body), and _system_prompt (an instruction plus the
model's reasoning line when its entry has reasoning.style: system_line — never on Muse, whose depth
rides in chat_template_kwargs), and _image_and_text (the user turn: a prefix, the page image, the
text).
"""

from __future__ import annotations

from typing import Optional

from models import registry as models_registry
from models.runtime import ModelSpec
from prompt.exemplar import ReferenceExample, _guided_parts, _guided_system
from prompt.wording import (
    FAST_ANSWER_TEXT_ONLY_SENTENCE,
    JSON_ONLY_SENTENCE,
    SCORING_ANSWER_TEXT_ONLY_SENTENCE,
    SCORING_CONFIDENCE_SENTENCE,
    SCORING_IMAGE_AND_TEXT_SENTENCE,
    SCORING_IMAGE_ONLY_SENTENCE,
    SCORING_NO_IMAGE_SENTENCE,
    SCORING_ROLE_SENTENCE,
    SCORING_TEXT_ONLY_SENTENCE,
)


def _source_sentence(image_b64: str | None, document_text: str, text_only_page: bool) -> str:
    """The scoring system prompt's sentence about what the model is given —
    the page image, its text, or both (prompt.wording:
    ``SCORING_TEXT_ONLY_SENTENCE``, ``SCORING_IMAGE_AND_TEXT_SENTENCE``,
    ``SCORING_NO_IMAGE_SENTENCE``, ``SCORING_IMAGE_ONLY_SENTENCE``; the fast
    prompt swaps only the text-only one, ``FAST_TEXT_ONLY_SENTENCE``)."""
    if text_only_page:
        return SCORING_TEXT_ONLY_SENTENCE
    if document_text.strip():
        # Both modalities are available: say so explicitly, and warn that the
        # text may be OCR output so the model treats near-misses sensibly.
        return SCORING_IMAGE_AND_TEXT_SENTENCE if image_b64 else SCORING_NO_IMAGE_SENTENCE
    return SCORING_IMAGE_ONLY_SENTENCE


def _image_and_text(image_b64: str | None, user_text: str,
                    prefix: Optional[list[dict]] = None) -> list[dict]:
    """The user turn: ``prefix`` (a guided prompt's examples, guard and CANDIDATE heading —
    ``prompt.exemplar._guided_parts``; none unguided), the page image (when there is one), then
    the text."""
    content: list[dict] = list(prefix or [])
    if image_b64:
        content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}})
    content.append({"type": "text", "text": user_text})
    return content


def _answer_body(spec: ModelSpec, image_b64: str | None, document_text: str, user_text: str,
                 text_only_page: bool, references: Optional[list[ReferenceExample]]) -> dict:
    """A reasoned hits, label or value request: the rating's system prompt (role, source —
    ``SCORING_ANSWER_TEXT_ONLY_SENTENCE`` as the text-only one —, confidence, JSON, then
    ``REFERENCE_SYSTEM_SENTENCE`` when guided) plus a ``system_line`` model's reasoning line;
    the user turn the examples (when guided), the page image and ``user_text``; body kind
    ``answer``."""
    source_sentence = (
        SCORING_ANSWER_TEXT_ONLY_SENTENCE if text_only_page
        else _source_sentence(image_b64, document_text, text_only_page)
    )
    system_prompt = _system_prompt(
        _guided_system(
            f"{SCORING_ROLE_SENTENCE}{source_sentence}{SCORING_CONFIDENCE_SENTENCE}"
            f"{JSON_ONLY_SENTENCE}", references),
        spec,
    )
    return spec.body(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user",
             "content": _image_and_text(image_b64, user_text, _guided_parts(references))},
        ],
        "answer",
    )


def _fast_body(spec: ModelSpec, image_b64: str | None, document_text: str, user_text: str,
               text_only_page: bool, last: str, max_tokens: int,
               references: Optional[list[ReferenceExample]]) -> dict:
    """A fast hits, label or value request: the fast system prompt (role, source —
    ``FAST_ANSWER_TEXT_ONLY_SENTENCE`` as the text-only one —, ``last``, then
    ``REFERENCE_SYSTEM_SENTENCE`` when guided), no reasoning line; the user turn the examples
    (when guided — the entry's ``fast.strip_markers`` out of every caption), the page image and
    ``user_text``; ``fast_body(max_tokens=max_tokens)``."""
    source_sentence = (
        FAST_ANSWER_TEXT_ONLY_SENTENCE if text_only_page
        else _source_sentence(image_b64, document_text, text_only_page)
    )
    system_prompt = _guided_system(f"{SCORING_ROLE_SENTENCE}{source_sentence}{last}", references)
    prefix = _guided_parts(references, fast=True, markers=spec.fast.strip_markers)
    return spec.fast_body(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": _image_and_text(image_b64, user_text, prefix)},
        ],
        max_tokens=max_tokens,
    )


def _system_prompt(instruction: str, model: Optional[ModelSpec] = None) -> str:
    """A system prompt, plus the model's reasoning line when it has one.

    Only a registry entry with ``reasoning.style: system_line`` (a model whose
    chat template has no reasoning variable) has a line. Muse Glimmer's depth
    is ``chat_template_kwargs.reasoning_strength`` in the body, which its
    template renders into the system text itself — a line here would OVERRIDE
    that variable, so it never gets one (``models.registry`` refuses the
    combination at load).
    """
    line = models_registry.spec_or_default(model).reasoning_line
    if line:
        return f"{instruction}\n{line}"
    return instruction
