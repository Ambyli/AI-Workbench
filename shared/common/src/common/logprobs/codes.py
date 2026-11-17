"""Reading a NUMBER-CODE answer's distribution: a model asked to "answer with
the number of your answer" over the codes ``lo..hi`` (every code the same
width, none starting with 0 — ``10``-``99``, ``100``-``999``).

The implementation behind ``common.logprobs.code_distribution`` (the package
docstring is the guide). A one-token readout (``option_distribution``) works
while every answer is ONE token; past that, the answer is a short number
written greedily (temperature 0) over a few positions. Two tokenizers:

* **whole numbers** (``23`` is one token): the first position lists the codes
  themselves, so one position covers every code in the top-k;
* **split digits** (the qwen family: ``2``, ``3``): the first position gives
  the distribution over the FIRST digit (groups of ten or a hundred codes),
  the next position the digit inside the group the model chose, and so on.

The walk (width ``w``):

1. **The lead.** The first entry whose sampled token, trimmed of whitespace
   and ``[ ( ) ] . :`` (``TRIM_CHARS``), is not empty is where the answer
   starts (``j0``). Leading whitespace / bracket-only tokens are skipped and
   read CONDITIONALLY — their own probability is not multiplied in, as
   ``option_distribution`` reads its first non-whitespace position. At ``j0``
   a candidate's leading trim characters are dropped (``[2`` reads ``2``);
   after it, a candidate is read as written (a code's later digits follow
   with nothing in between).
2. **Each position on the written path.** ``prefix`` is the digits written
   so far and ``pi`` the product of the written tokens' own probabilities
   since ``j0``. Every candidate (the alternatives plus the sampled token,
   deduplicated by text) is split into its leading ASCII digits and the rest
   of the token; ``s = prefix + digits``:

   - no digits, ``s`` longer than ``w``, or ``s`` shorter than ``w`` with
     something after the digits inside the token (``2]`` — the number ended
     short) — NOT a code: its mass is outside ``coverage`` (at ``j0``) or a
     premature stop (after it);
   - ``s`` exactly ``w`` digits: the code ``int(s)`` gets ``pi * p`` when it
     is in ``lo..hi``; out of range is not a code — never clamped;
   - ``s`` short of ``w``, the WRITTEN token: followed to the next position;
   - ``s`` short of ``w``, another candidate: its continuation was never
     generated. When exactly one code starts with ``s`` it gets the mass;
     otherwise the mass is ``Unresolved`` over the codes starting with
     ``s`` — never guessed, never split. That holds for a TWIN of the
     written token too (``[2`` or `` 2`` beside the written ``2`` at
     ``j0``, same digits): its continuation may differ from the written
     one's, so it is not added to the followed path — unlike
     ``option_distribution``, which sums a one-token answer's spellings
     (the answer IS that token). Strict on purpose: a twin's mass counts
     toward the cap instead of being guessed onto the written path (both
     classifier fast models wrote the codes bare in the 2026-11-13 probe).

   When the written path runs out of entries (or reaches one it cannot read)
   with ``prefix`` still short, the path's own mass ``pi`` is ONE
   ``Unresolved`` over the codes starting with ``prefix``.
3. **The report.** ``coverage`` is the raw mass on valid code paths (resolved
   plus unresolved), at most 1; ``probs`` renormalises the RESOLVED mass over
   every code (0.0 for a code with none); ``logprobs`` is each resolved code's
   raw joint log-probability. ``unseen_bound`` = ``unresolved_mass`` (inside
   coverage: probability the reader cannot place on one code) + ``min(1 -
   coverage, unseen_est)``, where ``unseen_est`` sums, at each position read,
   ``pi`` × the valid next-digit groups no candidate showed × the smallest
   listed probability there (one spelling per group — an ESTIMATE, as
   ``option_distribution``'s is; a position with no alternatives list counts
   its whole ``pi``, so only ``1 - coverage`` bounds it).

Never raises on a garbled stream (only on a bad argument): no entries, no
position whose token is more than whitespace and brackets, or no usable
candidate at that position, is ``None``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from common.logprobs.extract import Unresolved, _candidates, _token
from common.logprobs.options import TRIM_CHARS

# ASCII digits only: ``\d`` would also take other scripts' digits, which
# ``int()`` reads but no code is written in.
_LEADING_DIGITS = re.compile(r"[0-9]+")


@dataclass(frozen=True)
class CodeReadout:
    """A number-code answer's distribution over the codes ``lo..hi``.

    Compatible with :class:`common.logprobs.OptionReadout` where a readout's
    caller reads one (``labels``, ``probs``, ``logprobs``, ``coverage``,
    ``first_token``, ``n_unseen``, ``p_min_listed``, ``unseen_bound``,
    ``listed``, ``best()``).

    Attributes:
        labels:          ``str(c)`` for every code, in order.
        probs:           ``{code: p}`` for EVERY code — the RESOLVED mass
                         renormalised (0.0 for a code with none; all 0.0
                         when nothing resolved).
        logprobs:        ``{code: log p}`` for the resolved codes only — the
                         raw joint probability over the positions read.
        coverage:        The raw mass on valid code paths (resolved +
                         unresolved), clamped to 0-1.
        unresolved:      ``Unresolved(values, mass)`` per group of codes the
                         stream cannot settle (raw masses, merged by group).
        unresolved_mass: Their total.
        unlisted_bound:  ``min(1 - coverage, unseen_est)`` — the share of
                         ``unseen_bound`` that estimates codes missing from
                         the alternatives lists.
        unseen_bound:    ``unresolved_mass + unlisted_bound`` (at most 1).
        n_unseen:        Codes with no resolved probability.
        p_min_listed:    The smallest listed probability at the first answer
                         position (0.0 when it listed none).
        listed:          How many alternatives that position listed.
        first_token:     The sampled token at the first answer position.
        sampled:         The code the model wrote, or None (it wrote
                         something else, or the stream stopped short).
        width:           The codes' digit count.
        tokens:          The generated positions consumed, from index 0,
                         the skipped lead included.
    """

    labels: tuple[str, ...]
    probs: dict[str, float]
    logprobs: dict[str, float]
    coverage: float
    unresolved: tuple[Unresolved, ...]
    unresolved_mass: float
    unlisted_bound: float
    unseen_bound: float
    n_unseen: int
    p_min_listed: float
    listed: int
    first_token: str
    sampled: Optional[str]
    width: int
    tokens: int

    def best(self) -> Optional[str]:
        """The most probable resolved code (the first in code order on a
        tie), or None when nothing resolved."""
        if not self.logprobs:
            return None
        return max(self.labels, key=lambda label: (self.probs[label], -self.labels.index(label)))


def _listed(entry: Any, top_key: str) -> list[float]:
    """The probabilities of a position's listed alternatives (the top-K the
    server returned), malformed rows dropped."""
    top = entry.get(top_key) if isinstance(entry, Mapping) else None
    out: list[float] = []
    for row in top if isinstance(top, list) else []:
        if not isinstance(row, Mapping) or not isinstance(row.get("token"), str):
            continue
        value = row.get("logprob")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if math.isnan(value) or value > 1e-6:
            continue
        out.append(math.exp(min(0.0, float(value))))
    return out


def code_distribution(
    entries: Any,
    lo: int,
    hi: int,
    *,
    top_key: str = "top_logprobs",
) -> Optional[CodeReadout]:
    """The answer's distribution over the number codes ``lo..hi``.

    Args:
        entries: The logprob entries, ``[{token, logprob, <top_key>: [{token,
                 logprob}]}]`` — an OpenAI-style ``choices[0].logprobs.content``
                 (read it with :func:`common.logprobs.resolve_path`).
        lo, hi:  The codes, inclusive: the same number of digits, no leading
                 0 (``lo`` ≥ 1).
        top_key: The alternatives list's key in each entry.

    Returns:
        A :class:`CodeReadout`, or None when there are no entries, no
        position whose sampled token is more than whitespace and brackets,
        or that position has no usable candidate.

    Raises:
        ValueError: ``lo`` / ``hi`` are not integers, ``lo > hi``, ``lo < 1``,
            or they differ in width.
    """
    for name, value in (("lo", lo), ("hi", hi)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{name} must be an integer, got {value!r}")
    if lo > hi:
        raise ValueError(f"lo {lo} > hi {hi}")
    if lo < 1:
        raise ValueError(f"codes start at 1 or more (no leading 0), got lo {lo}")
    width = len(str(lo))
    if len(str(hi)) != width:
        raise ValueError(f"lo {lo} and hi {hi} differ in width; every code has the same number of digits")
    if not isinstance(entries, list) or not entries:
        return None

    j0 = next((j for j, e in enumerate(entries) if _token(e).strip(TRIM_CHARS)), None)
    if j0 is None:
        return None

    codes = tuple(str(c) for c in range(lo, hi + 1))

    def group(prefix: str) -> tuple[int, ...]:
        return tuple(int(c) for c in codes if c.startswith(prefix))

    def next_digits(prefix: str) -> set[str]:
        return {c[len(prefix)] for c in codes if c.startswith(prefix) and len(c) > len(prefix)}

    resolved: dict[int, float] = {}
    unresolved: list[Unresolved] = []
    unseen_est = 0.0
    prefix = ""
    pi = 1.0
    sampled_code: Optional[str] = None
    first_token = _token(entries[j0])
    first_listed = _listed(entries[j0], top_key)
    j = j0
    tokens = j0
    while True:
        if j >= len(entries):
            # The written path ran out of positions with the code short.
            unresolved.append(Unresolved(group(prefix), pi))
            break
        entry = entries[j]
        candidates = _candidates(entry, top_key)
        written = _token(entry)
        if not isinstance(entry, Mapping) or not candidates:
            if j == j0:
                return None                                 # the answer position itself is unreadable
            # A later position that cannot be read: the path's mass stays unsettled.
            unresolved.append(Unresolved(group(prefix), pi))
            tokens = j + 1
            break
        tokens = j + 1
        shown: set[str] = set()
        follow: Optional[tuple[str, float]] = None
        for token, p in candidates:
            text = token.lstrip(TRIM_CHARS) if j == j0 else token
            match = _LEADING_DIGITS.match(text)
            if not match:
                continue                                    # not a code (outside coverage / a stop)
            digits = match.group()
            rest = text[match.end():]
            s = prefix + digits
            if len(s) > width or (len(s) < width and rest != ""):
                continue                                    # too long, or ended short inside the token
            if len(s) == width:
                code = int(s)
                if lo <= code <= hi:
                    resolved[code] = resolved.get(code, 0.0) + pi * p
                    shown.add(s[len(prefix)])
                    if token == written:
                        sampled_code = s
                continue
            members = group(s)
            if not members:
                continue                                    # no code starts this way
            shown.add(s[len(prefix)])
            if token == written:
                follow = (s, p)
            elif len(members) == 1:
                resolved[members[0]] = resolved.get(members[0], 0.0) + pi * p
            else:
                unresolved.append(Unresolved(members, pi * p))
        unshown = len(next_digits(prefix) - shown)
        if unshown:
            listed = _listed(entry, top_key)
            unseen_est += pi * unshown * min(listed) if listed else pi
        if follow is None:
            break                                           # the code is complete, or the model stopped
        prefix, pi = follow[0], pi * follow[1]
        j += 1

    merged: dict[tuple[int, ...], float] = {}
    for u in unresolved:
        if u.values:
            merged[u.values] = merged.get(u.values, 0.0) + u.mass
    unresolved_t = tuple(Unresolved(values, mass) for values, mass in merged.items())
    resolved_mass = sum(resolved.values())
    unresolved_mass = sum(u.mass for u in unresolved_t)
    coverage = min(1.0, resolved_mass + unresolved_mass)
    unlisted = max(0.0, min(1.0 - coverage, unseen_est))
    probs = {
        c: (resolved.get(int(c), 0.0) / resolved_mass if resolved_mass > 0.0 else 0.0) for c in codes
    }
    logprobs = {c: math.log(resolved[int(c)]) for c in codes if resolved.get(int(c), 0.0) > 0.0}
    return CodeReadout(
        labels=codes,
        probs=probs,
        logprobs=logprobs,
        coverage=coverage,
        unresolved=unresolved_t,
        unresolved_mass=unresolved_mass,
        unlisted_bound=unlisted,
        unseen_bound=min(1.0, unresolved_mass + unlisted),
        n_unseen=sum(1 for c in codes if c not in logprobs),
        p_min_listed=min(first_listed, default=0.0),
        listed=len(first_listed),
        first_token=first_token,
        sampled=sampled_code,
        width=width,
        tokens=tokens,
    )
