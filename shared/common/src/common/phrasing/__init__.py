"""common.phrasing — small English helpers for caller-facing sentences.

Any service that words its own refusals and summaries (a 400 listing what it accepts, a tally
line) needs the same two joins, written once:

    or_list(items)          "a", "a or b", "a, b or c" — one or more items as written, joined
                            with commas and a final "or" (one item: itself; no Oxford comma;
                            none is an IndexError)
    plural(nouns, count)    nouns[0] (the singular) when count is 1, else nouns[1]

Stdlib only, pure. Used by ``classifier`` (an answer type's refusal listing the types a
criterion takes; a type's aggregate rules as its accepted schema states them; the escalation
tally's summary).
"""

from typing import Sequence

__all__ = ["or_list", "plural"]


def or_list(items: Sequence[str]) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " or " + items[-1]


def plural(nouns: tuple[str, str], count: int) -> str:
    return nouns[0] if count == 1 else nouns[1]
