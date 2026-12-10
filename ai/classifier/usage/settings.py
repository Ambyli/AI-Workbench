"""LLM_CALL_ERROR_MAX_CHARS."""

from __future__ import annotations

# LLM_CALL_ERROR_MAX_CHARS: the llm_calls row's `error` (usage.accounting
#   build_row) is the exception's class and message, never a traceback, cut
#   to this many characters.
LLM_CALL_ERROR_MAX_CHARS: int = 500
