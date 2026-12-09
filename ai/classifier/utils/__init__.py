"""Shared utility functions that depend on nothing else of the service.

Kept minimal so any module in the classifier package — at any layer — can
import from here without risking circular imports.

    text.py       strip_markers — a fast prompt's chat-template markers removed

A caller imports the submodule that defines a name (``from utils.text import
strip_markers``); this ``__init__.py`` re-exports nothing. A score's verdict
under a rating pass block (``verdict_from_score``, ``score_band``) is
``scoring.banding``; ``exact`` (a number as the exact value it was written as)
is ``common.exactness.exact``.
"""
