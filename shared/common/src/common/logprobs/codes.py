"""Reading a NUMBER-CODE answer's distribution — and a NUMBER answer's: a model asked to
"answer with the number of your answer" over the codes ``lo..hi`` (every code the same width,
none starting with 0 — ``10``-``99``, ``100``-``999``), or asked for a count, written out.

The implementation behind ``common.logprobs.code_distribution`` and ``number_step`` (the
package docstring is the guide). ONE walk (:func:`_walk`) reads the stream for both readers:
the lead, the written path, each position's candidates split into their leading ASCII digits
and the rest, and the unlisted estimate per position; each reader classifies the candidates
(its ``accept``).

The code reader. A one-token readout (``option_distribution``) works while every answer is
ONE token; past that, the answer is a short number written greedily (temperature 0) over a few
positions. Two tokenizers:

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

The number reader (:func:`number_step`, :class:`NumberTree`) reads a count written out — one
stream, or a continuation stream whose answer was prefilled with an open branch's text. ``C``
(``cap``) is the value from which everything is ONE bucket, "C or more" (None: no bucket — the
need is unbounded, up to the ceiling ``10 ** max_digits``). Unlike the code reader, it reads a
fresh stream's LEAD positions too (no blind spot before the answer): the written lead token's
probability is multiplied into ``pi``, and every OTHER candidate at a lead position is read as
an answer starting there — the rules below, as at the answer's first position (a bare ``12``
beside a written ``[`` is its own branch; another lead or a word is outside coverage). On the
written path (a continuation is already past the answer's start: no lead, and its masses are
conditional on its branch), each candidate is classified IN THIS ORDER:

1. a leading ``0`` with more digits (``05``): not a number — outside coverage (``0`` alone is
   a complete answer);
2. ``C`` set and ``int(s) >= C``: the bucket "C or more" — exact, whatever follows (``25]`` at
   ``C = 20`` is the bucket);
3. ``len(s) > max_digits`` (only when ``C`` is None): UNRESOLVED mass at the ceiling, never a
   bucket — counted toward the probability cap;
4. an END: no digits and an end-marker text, past the answer's start → ended at
   ``int(prefix)``; digits followed by an end marker → ended at ``int(s)``. An end marker is
   empty or whitespace-only text, a text in ``end_tokens``, or the closing bracket of the
   written lead (``]`` after ``[``, ``)`` after ``(``), optionally followed by whitespace. At
   the answer's first position a candidate with no digits is not a number;
5. any other non-digit rest or token (``,`` ``.`` ``x``, a word, ``1,`` of ``1,200``, ``1.`` of
   ``1.5``): OUTSIDE COVERAGE — never read as the end of the number;
6. the written token, otherwise: followed to the next position;
7. any other digit candidate: an OPEN :class:`Branch` whose ``text`` is the EXACT generated
   text so far plus the candidate's own token (``[4``, not ``4``). It is RESOLVABLE only when
   that text can be sent back as an assistant message — chat templates trim message content,
   so a text that starts with whitespace stays open but unresolvable. A twin of the written
   token (``[2`` / `` 2`` beside the written ``2``) is its own branch, never merged.

``single_digit`` (the one-digit path, ``C`` the top digit): the first digit IS the answer, by
the prompt's own definition — every one-digit candidate at the first position is its value (the
top digit the bucket), never an open branch. A candidate there with more digits in its token
(``12``), and on the written path the next position's DIGIT candidates, ran past the one digit:
that mass is outside coverage AND kept apart as ``run_past`` (a longer number the one-digit
reader cannot read — never the bucket, never a value), which :class:`NumberReadout` counts in
``unseen_bound``, so the probability cap sees it; every other candidate after the written digit
leaves it standing. The stream ending on the written path with the number unfinished (number
path) leaves the written prefix an open branch with mass ``pi``.

Never raises on a garbled stream (only on a bad argument): no entries, no position whose token
is more than whitespace and brackets, or no usable candidate at that position, is ``None``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Mapping, Optional

from common.logprobs.extract import Unresolved, _candidates, _token
from common.logprobs.options import TRIM_CHARS

# ASCII digits only: ``\d`` would also take other scripts' digits, which
# ``int()`` reads but no code is written in.
_LEADING_DIGITS = re.compile(r"[0-9]+")
# The closing bracket of each lead bracket (a number ends at the one its lead opened).
_CLOSERS = {"[": "]", "(": ")"}


# ---------------------------------------------------------------------------------------------
# The shared walk
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Cand:
    """One candidate at a position, split for the readers."""

    token: str          # the token as the stream wrote it
    trimmed: str        # what the trim at a fresh answer's first position removed (its own lead)
    digits: str         # the leading ASCII digits of the read text
    rest: str           # the read text after the digits
    p: float
    written: bool       # the first candidate with the written token's exact text


@dataclass(frozen=True)
class _Pos:
    """Where the walk stands when it asks ``accept`` about a candidate."""

    at_start: bool      # a fresh stream's first answer position (j0)
    prefix: str         # the digits written so far on the written path
    pi: float           # the written path's probability so far
    path_text: str      # the exact generated text before this position (a branch's text included)
    lead: str           # the written lead (for a candidate at j0, add its own ``trimmed``)


# accept's answer: ("follow", None) (the written candidate only), ("mass", payload),
# ("skip", None) — outside coverage — or ("run_past", None) — outside coverage too, and tallied
# apart (a one-digit answer that ran past its digit) — plus the next-value group it shows (or None).
_Accept = Callable[[_Pos, _Cand], tuple[str, Any, Optional[str]]]


@dataclass
class _Walked:
    marks: list            # [(payload, mass)]
    outside: float         # mass read as outside coverage (run_past included)
    run_past: float        # the part of ``outside`` accept answered "run_past"
    unseen_est: float
    first_token: str
    first_listed: list
    lead: str              # the written lead
    tokens: int            # positions consumed, from index 0
    written_payload: Any   # the written candidate's payload when it was a mass, else None
    stop: Optional[tuple]  # (prefix, pi, path_text, lead) when the written path ran out / hit junk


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


def _split(token: str, p: float, *, at_start: bool, written: bool) -> _Cand:
    """A candidate split for the readers: at a fresh answer's first position its leading trim
    characters are dropped (its own lead), then its leading ASCII digits and the rest."""
    text = token.lstrip(TRIM_CHARS) if at_start else token
    match = _LEADING_DIGITS.match(text)
    digits = match.group() if match else ""
    return _Cand(token=token, trimmed=token[:len(token) - len(text)], digits=digits,
                 rest=text[len(digits):], p=p, written=written)


def _walk(entries: list, *, top_key: str, fresh: bool, prefix: str, path_text: str, lead: str,
          accept: _Accept, groups: Callable[[_Pos], set], keep_same_text: bool,
          read_leads: bool = False) -> Optional[_Walked]:
    """Walk the WRITTEN path from the answer's start (a fresh stream: the first entry whose
    sampled token is more than ``TRIM_CHARS``; a continuation: the first entry), asking
    ``accept`` about every candidate at each position. A fresh stream's lead tokens are read
    conditionally (the code reader), or — ``read_leads`` (the number reader) — with the written
    lead token's probability multiplied in and every other candidate at a lead position asked
    about as an answer starting there. None when there is no answer position or it has no
    usable candidate."""
    if fresh:
        j0 = next((j for j, e in enumerate(entries) if _token(e).strip(TRIM_CHARS)), None)
        if j0 is None:
            return None
        before = "".join(_token(e) for e in entries[:j0])
        lead, path_text = before, before
    else:
        j0 = 0
    first_token = _token(entries[j0]) if j0 < len(entries) else ""
    first_listed = _listed(entries[j0], top_key) if j0 < len(entries) else []
    marks: list = []
    outside = 0.0
    run_past = 0.0
    unseen_est = 0.0
    written_payload = None
    pi = 1.0
    if fresh and read_leads:
        for j in range(j0):
            entry = entries[j]
            cands = _candidates(entry, top_key, keep_same_text) if isinstance(entry, Mapping) else []
            written = _token(entry)
            so_far = "".join(_token(e) for e in entries[:j])
            pos = _Pos(at_start=True, prefix="", pi=pi, path_text=so_far, lead=so_far)
            shown: set = set()
            p_written: Optional[float] = None
            for token, p in cands:
                if p_written is None and token == written:
                    p_written = p                           # the written lead: multiplied into pi
                    continue
                kind, payload, group = accept(pos, _split(token, p, at_start=True, written=False))
                if group is not None:
                    shown.add(group)
                if kind == "mass":
                    marks.append((payload, pi * p))
                else:
                    outside += pi * p
                    if kind == "run_past":
                        run_past += pi * p
            unshown = len(groups(pos) - shown)
            if unshown and cands:
                listed = _listed(entry, top_key)
                unseen_est += pi * unshown * min(listed) if listed else pi
            if p_written is not None:
                pi *= p_written
    j = j0
    tokens = j0
    stop: Optional[tuple] = None
    while True:
        if j >= len(entries):
            if j == j0:
                return None                                 # a continuation with no entries
            stop = (prefix, pi, path_text, lead)            # the written path ran out
            break
        entry = entries[j]
        cands = _candidates(entry, top_key, keep_same_text)
        written = _token(entry)
        if not isinstance(entry, Mapping) or not cands:
            if j == j0:
                return None                                 # the answer position itself is unreadable
            stop = (prefix, pi, path_text, lead)            # a later position that cannot be read
            tokens = j + 1
            break
        tokens = j + 1
        at_start = fresh and j == j0
        pos = _Pos(at_start=at_start, prefix=prefix, pi=pi, path_text=path_text, lead=lead)
        shown: set = set()
        follow: Optional[tuple] = None
        written_seen = False
        for token, p in cands:
            is_written = token == written and not written_seen
            written_seen = written_seen or is_written
            cand = _split(token, p, at_start=at_start, written=is_written)
            kind, payload, group = accept(pos, cand)
            if group is not None:
                shown.add(group)
            if kind == "follow" and is_written:
                follow = (prefix + cand.digits, p, token, (lead + cand.trimmed) if at_start else lead)
            elif kind == "mass":
                marks.append((payload, pi * p))
                if is_written:
                    written_payload = payload
            else:
                outside += pi * p
                if kind == "run_past":
                    run_past += pi * p
        unshown = len(groups(pos) - shown)
        if unshown:
            listed = _listed(entry, top_key)
            unseen_est += pi * unshown * min(listed) if listed else pi
        if follow is None:
            break                                           # the answer is complete, or the model stopped
        prefix, pi, path_text, lead = follow[0], pi * follow[1], path_text + follow[2], follow[3]
        j += 1
    return _Walked(marks=marks, outside=outside, run_past=run_past, unseen_est=unseen_est,
                   first_token=first_token, first_listed=first_listed, lead=lead, tokens=tokens,
                   written_payload=written_payload, stop=stop)


# ---------------------------------------------------------------------------------------------
# The code reader
# ---------------------------------------------------------------------------------------------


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

    codes = tuple(str(c) for c in range(lo, hi + 1))

    def group(prefix: str) -> tuple[int, ...]:
        return tuple(int(c) for c in codes if c.startswith(prefix))

    def next_digits(pos: _Pos) -> set:
        return {c[len(pos.prefix)] for c in codes if c.startswith(pos.prefix) and len(c) > len(pos.prefix)}

    def accept(pos: _Pos, c: _Cand) -> tuple[str, Any, Optional[str]]:
        if not c.digits:
            return "skip", None, None                       # not a code (outside coverage / a stop)
        s = pos.prefix + c.digits
        if len(s) > width or (len(s) < width and c.rest != ""):
            return "skip", None, None                       # too long, or ended short inside the token
        if len(s) == width:
            code = int(s)
            if lo <= code <= hi:
                return "mass", ("code", code, s), s[len(pos.prefix)]
            return "skip", None, None
        members = group(s)
        if not members:
            return "skip", None, None                       # no code starts this way
        if c.written:
            return "follow", None, s[len(pos.prefix)]
        if len(members) == 1:
            return "mass", ("code", members[0], None), s[len(pos.prefix)]
        return "mass", ("group", members, None), s[len(pos.prefix)]

    walked = _walk(entries, top_key=top_key, fresh=True, prefix="", path_text="", lead="",
                   accept=accept, groups=next_digits, keep_same_text=False)
    if walked is None:
        return None
    resolved: dict[int, float] = {}
    unresolved: list[Unresolved] = []
    for (kind, value, _), mass in walked.marks:
        if kind == "code":
            resolved[value] = resolved.get(value, 0.0) + mass
        else:
            unresolved.append(Unresolved(value, mass))
    if walked.stop is not None:
        prefix, pi = walked.stop[0], walked.stop[1]
        unresolved.append(Unresolved(group(prefix), pi))
    written = walked.written_payload
    sampled_code = written[2] if (written is not None and written[0] == "code") else None

    merged: dict[tuple[int, ...], float] = {}
    for u in unresolved:
        if u.values:
            merged[u.values] = merged.get(u.values, 0.0) + u.mass
    unresolved_t = tuple(Unresolved(values, mass) for values, mass in merged.items())
    resolved_mass = sum(resolved.values())
    unresolved_mass = sum(u.mass for u in unresolved_t)
    coverage = min(1.0, resolved_mass + unresolved_mass)
    unlisted = max(0.0, min(1.0 - coverage, walked.unseen_est))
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
        p_min_listed=min(walked.first_listed, default=0.0),
        listed=len(walked.first_listed),
        first_token=walked.first_token,
        sampled=sampled_code,
        width=width,
        tokens=walked.tokens,
    )


# ---------------------------------------------------------------------------------------------
# The number reader
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Branch:
    """An open branch of a number readout: a digit candidate whose continuation was not
    generated.

    Attributes:
        text:   The EXACT generated text up to and including the branch's own token (the
                written lead tokens, the written tokens after them, then the candidate's own
                token, its spelling kept: ``[4``, not ``4``) — what a continuation prefills.
        digits: The number's digits so far.
        lead:   The written lead on this branch (``""``, ``"["``, ``"("`` …): its closing
                bracket ends the number.
        mass:   Its path probability.
    """

    text: str
    digits: str
    lead: str
    mass: float

    @property
    def resolvable(self) -> bool:
        """Its text can be sent back as an assistant message: chat templates trim message
        content, so a text that starts with whitespace would condition on another context."""
        return bool(self.text) and not self.text[0].isspace()


@dataclass(frozen=True)
class NumberStep:
    """What ONE stream of a number readout says (the first readout, or a continuation whose
    masses are CONDITIONAL on its branch).

    Attributes:
        values:        ``{v: mass}`` — numbers that ended (each under ``cap``).
        bucket:        The mass on "cap or more" (0 when ``cap`` is None).
        ceiling:       The mass past ``max_digits`` digits (only with ``cap`` None):
                       unresolved, never a value.
        branches:      The open branches.
        outside:       The mass read as outside coverage (not a number, a run-past digit).
        run_past:      The part of ``outside`` that ran past the one digit (``single_digit``: a
                       longer number the one-digit reader cannot read; 0 on the number path).
        unseen_est:    The estimate of the valid next-value groups no candidate listed.
        cap, max_digits: As read.
        first_token:   The sampled token at the answer's first position read.
        lead:          The written lead.
        sampled:       The number the written path ended at (a value, or the bucket's own
                       number), else None.
        tokens:        The positions consumed, from index 0.
        listed, p_min_listed: The answer's first position's alternatives list.
    """

    values: dict[int, float]
    bucket: float
    ceiling: float
    branches: tuple[Branch, ...]
    outside: float
    run_past: float
    unseen_est: float
    cap: Optional[int]
    max_digits: int
    first_token: str
    lead: str
    sampled: Optional[int]
    tokens: int
    listed: int
    p_min_listed: float


def _is_end(text: str, lead: str, end_tokens: tuple[str, ...]) -> bool:
    """An end marker: empty / whitespace-only text, a text in ``end_tokens``, or the closing
    bracket of the lead, optionally followed by whitespace."""
    if not text.strip():
        return True
    if text in end_tokens:
        return True
    opener = lead.strip()[-1:] if lead.strip() else ""
    closer = _CLOSERS.get(opener)
    return closer is not None and text.rstrip() == closer


def number_step(
    entries: Any,
    *,
    cap: Optional[int],
    max_digits: int,
    branch: Optional[Branch] = None,
    single_digit: bool = False,
    end_tokens: tuple = (),
    top_key: str = "top_logprobs",
) -> Optional[NumberStep]:
    """Read ONE stream of a number answer (module docstring): the first readout
    (``branch`` None) or a continuation whose answer was prefilled with ``branch.text`` (the
    stream starts at the first generated token after it; ``prefix = branch.digits``).

    Args:
        entries:      The logprob entries (``choices[0].logprobs.content``).
        cap:          ``C``: from it on every value is ONE bucket "C or more"; None = none.
        max_digits:   The ceiling: a number past this many digits is unresolved (``cap`` None).
        branch:       The open branch a continuation resolves.
        single_digit: The one-digit path: the first digit is the answer (needs ``cap``).
        end_tokens:   Token texts that end a number besides empty / whitespace ones.
        top_key:      The alternatives list's key in each entry.

    Returns:
        A :class:`NumberStep`, or None for a garbled stream (no entries, no answer position,
        or no usable candidate there).

    Raises:
        ValueError: ``cap`` < 1 or above ``10 ** max_digits``, ``max_digits`` < 1, a branch
            whose ``digits`` are not ASCII digits, ``single_digit`` without ``cap`` or with a
            branch.
    """
    if isinstance(max_digits, bool) or not isinstance(max_digits, int) or max_digits < 1:
        raise ValueError(f"max_digits must be an int >= 1, got {max_digits!r}")
    if cap is not None and (isinstance(cap, bool) or not isinstance(cap, int) or cap < 1
                            or cap > 10 ** max_digits):
        raise ValueError(f"cap must be None or an int 1..10**max_digits, got {cap!r}")
    if branch is not None and (not isinstance(branch, Branch) or not branch.digits
                               or not _LEADING_DIGITS.fullmatch(branch.digits)):
        raise ValueError(f"a branch's digits must be ASCII digits, got {branch!r}")
    if single_digit and (cap is None or branch is not None):
        raise ValueError("the one-digit path needs a cap and reads no continuation")
    end_tokens = tuple(t for t in end_tokens if isinstance(t, str))
    if not isinstance(entries, list) or not entries:
        return None
    ceiling = 10 ** max_digits

    def value_key(s: str) -> tuple:
        return ("bucket", int(s)) if (cap is not None and int(s) >= cap) else ("value", int(s))

    def gkey(prefix: str, d: str) -> Optional[str]:
        """The next-value group a digit ``d`` after ``prefix`` opens (None: not a number)."""
        s = prefix + d
        if s[0] == "0" and len(s) > 1:
            return None
        if cap is not None and int(s) >= cap:
            return "bucket"
        if len(s) > max_digits:
            return "ceiling"
        return d

    def groups(pos: _Pos) -> set:
        if single_digit and not pos.at_start:
            return {"end"}
        out = {g for g in (gkey(pos.prefix, d) for d in "0123456789") if g is not None}
        if not pos.at_start:
            out.add("end")
        return out

    def accept(pos: _Pos, c: _Cand) -> tuple[str, Any, Optional[str]]:
        lead = pos.lead + c.trimmed if pos.at_start else pos.lead
        if single_digit:
            if pos.at_start:
                if not c.digits:
                    return "skip", None, None               # not a number: outside coverage
                if len(c.digits) > 1:
                    return "run_past", None, None           # ran past one digit inside its token
                key = value_key(c.digits)
                group = gkey("", c.digits)
                if c.written and c.rest == "":
                    return "follow", None, group            # read the next position for a run-past
                return "mass", key, group
            if c.digits:
                return "run_past", None, None               # ran past the one digit
            return "mass", value_key(pos.prefix), "end"     # the written digit stands
        if not c.digits:
            if pos.at_start or not _is_end(c.rest, lead, end_tokens):
                return "skip", None, None                   # not a number / not an end
            return "mass", value_key(pos.prefix), "end"
        s = pos.prefix + c.digits
        group = gkey(pos.prefix, c.digits[0])
        if s[0] == "0" and len(s) > 1:
            return "skip", None, None                       # 1: a leading 0 with more digits
        if cap is not None and int(s) >= cap:
            return "mass", ("bucket", int(s)), "bucket"     # 2: "C or more", whatever follows
        if len(s) > max_digits:
            return "mass", ("ceiling", ceiling), "ceiling"  # 3: unresolved at the ceiling
        if c.rest and _is_end(c.rest, lead, end_tokens):
            return "mass", ("value", int(s)), group         # 4: ended inside the token
        if c.rest:
            return "skip", None, None                       # 5: "1," "1." — outside coverage
        if c.written:
            return "follow", None, group                    # 6
        return "mass", ("open", Branch(text=pos.path_text + c.token, digits=s, lead=lead,
                                        mass=0.0)), group    # 7 (mass set by the caller)

    walked = _walk(entries, top_key=top_key, fresh=branch is None,
                   prefix=branch.digits if branch else "", path_text=branch.text if branch else "",
                   lead=branch.lead if branch else "", accept=accept, groups=groups,
                   keep_same_text=True, read_leads=True)
    if walked is None:
        return None
    values: dict[int, float] = {}
    bucket = 0.0
    ceiling_mass = 0.0
    branches: list[Branch] = []
    for payload, mass in walked.marks:
        kind = payload[0]
        if kind == "value":
            values[payload[1]] = values.get(payload[1], 0.0) + mass
        elif kind == "bucket":
            bucket += mass
        elif kind == "ceiling":
            ceiling_mass += mass
        else:
            branches.append(replace(payload[1], mass=mass))
    if walked.stop is not None:
        prefix, pi, path_text, lead = walked.stop
        if single_digit:
            key = value_key(prefix)                         # nothing ran past: the digit stands
            if key[0] == "bucket":
                bucket += pi
            else:
                values[key[1]] = values.get(key[1], 0.0) + pi
        elif prefix:
            branches.append(Branch(text=path_text, digits=prefix, lead=lead, mass=pi))
    sampled = None
    if walked.written_payload is not None and walked.written_payload[0] in ("value", "bucket"):
        sampled = walked.written_payload[1]
    return NumberStep(
        values=values, bucket=bucket, ceiling=ceiling_mass, branches=tuple(branches),
        outside=walked.outside, run_past=walked.run_past, unseen_est=walked.unseen_est, cap=cap,
        max_digits=max_digits,
        first_token=walked.first_token, lead=walked.lead, sampled=sampled, tokens=walked.tokens,
        listed=len(walked.first_listed), p_min_listed=min(walked.first_listed, default=0.0),
    )


@dataclass(frozen=True)
class OpenMass:
    """Mass a number readout could not settle: an open branch (``text`` its prefill,
    ``resolvable`` whether it can be sent) or the ceiling (``text`` None); every completion
    is ``lo`` or more."""

    text: Optional[str]
    lo: int
    mass: float
    resolvable: bool

    @property
    def sendable(self) -> bool:
        """A branch a continuation could send (:attr:`Branch.resolvable`'s test) — not the
        ceiling, not written after whitespace; ``resolvable`` is that and not given up."""
        return bool(self.text) and not self.text[0].isspace()


@dataclass(frozen=True)
class NumberReadout:
    """A number readout, every stream read (:meth:`NumberTree.close`).

    Attributes:
        values:          ``{v: raw mass}`` — exact values under ``cap``.
        bucket:          The raw mass on "cap or more" (0 when ``cap`` is None).
        cap:             ``C``, or None.
        unresolved:      :class:`OpenMass` per still-open branch and the ceiling's mass.
        unresolved_mass: Their total.
        coverage:        values + bucket + unresolved, at most 1 — over every stream read: a
                         continuation's mass outside coverage (``1,`` after its branch) lowers it.
        run_past:        The one-digit path's mass that ran past its digit (outside coverage,
                         and counted in ``unseen_bound``); 0 on the number path.
        unlisted_bound:  ``min(1 - coverage - run_past, unseen_est)``.
        unseen_bound:    ``unresolved_mass + unlisted_bound + run_past`` (at most 1).
        steps:           The streams read.
        first_token, lead, sampled: The first readout's.
        tokens:          The positions consumed over every stream.
    """

    values: dict[int, float]
    bucket: float
    cap: Optional[int]
    unresolved: tuple[OpenMass, ...]
    unresolved_mass: float
    coverage: float
    run_past: float
    unlisted_bound: float
    unseen_bound: float
    steps: int
    first_token: str
    lead: str
    sampled: Optional[int]
    tokens: int

    def buckets(self) -> list[tuple[int, Optional[int], float]]:
        """Every mass as ``(lo, hi, p)`` normalised over ``coverage``: a value ``(v, v, p)``,
        the bucket ``(cap, None, p)``, an unresolved branch ``(lo, None, p)`` (every completion
        of its digits is ``lo`` or more; one at or past ``cap`` joins the bucket)."""
        if self.coverage <= 0.0:
            return []
        acc: dict[tuple, float] = {}
        for v, m in self.values.items():
            acc[(v, v)] = acc.get((v, v), 0.0) + m
        if self.bucket > 0.0:
            acc[(self.cap, None)] = acc.get((self.cap, None), 0.0) + self.bucket
        for u in self.unresolved:
            key = (self.cap, None) if (self.cap is not None and u.lo >= self.cap) else (u.lo, None)
            acc[key] = acc.get(key, 0.0) + u.mass
        return sorted(((lo, hi, m / self.coverage) for (lo, hi), m in acc.items() if m > 0.0),
                      key=lambda r: (r[0], math.inf if r[1] is None else r[1]))


@dataclass(frozen=True)
class NumberTree:
    """A number readout being resolved: the first readout's step, then continuations
    (``extend``) for open branches, each multiplied by its branch's mass. Immutable."""

    cap: Optional[int]
    max_digits: int
    values: tuple = ()
    bucket: float = 0.0
    ceiling: float = 0.0
    outside: float = 0.0
    run_past: float = 0.0
    branches: tuple[Branch, ...] = ()
    stuck: frozenset = field(default_factory=frozenset)
    unseen_est: float = 0.0
    steps: int = 0
    tokens: int = 0
    first_token: str = ""
    lead: str = ""
    sampled: Optional[int] = None

    @classmethod
    def start(cls, step: NumberStep) -> "NumberTree":
        """The tree of a first readout."""
        return cls(cap=step.cap, max_digits=step.max_digits, values=tuple(sorted(step.values.items())),
                   bucket=step.bucket, ceiling=step.ceiling, outside=step.outside,
                   run_past=step.run_past, branches=step.branches, unseen_est=step.unseen_est,
                   steps=1, tokens=step.tokens,
                   first_token=step.first_token, lead=step.lead, sampled=step.sampled)

    def extend(self, branch: Branch, step: NumberStep) -> "NumberTree":
        """Replace the open ``branch`` with its continuation ``step``'s masses, each times the
        branch's mass. Only that ONE branch is replaced: another open branch equal to it (two
        rows of one text and mass, kept as two masses) stays open. Raises ValueError for a
        branch this tree does not hold open, or a step read with another cap / ceiling."""
        if branch not in self.branches:
            raise ValueError(f"not an open branch of this tree: {branch!r}")
        if step.cap != self.cap or step.max_digits != self.max_digits:
            raise ValueError("a continuation must be read with the tree's cap and max_digits")
        m = branch.mass
        values = dict(self.values)
        for v, p in step.values.items():
            values[v] = values.get(v, 0.0) + p * m
        at = self.branches.index(branch)
        rest = self.branches[:at] + self.branches[at + 1:]
        added = tuple(replace(b, mass=b.mass * m) for b in step.branches)
        return replace(
            self, values=tuple(sorted(values.items())), bucket=self.bucket + step.bucket * m,
            ceiling=self.ceiling + step.ceiling * m, outside=self.outside + step.outside * m,
            run_past=self.run_past + step.run_past * m, branches=rest + added,
            unseen_est=self.unseen_est + step.unseen_est * m, steps=self.steps + 1,
            tokens=self.tokens + step.tokens)

    def give_up(self, branch: Branch) -> "NumberTree":
        """Keep ``branch`` open but never offer it again (a continuation that failed: it is
        never retried, and its mass counts toward the cap)."""
        if branch not in self.branches:
            raise ValueError(f"not an open branch of this tree: {branch!r}")
        return replace(self, stuck=self.stuck | {branch.text})

    def open(self, min_mass: float = 0.0) -> tuple[Branch, ...]:
        """The RESOLVABLE open branches with at least ``min_mass``, the largest first (then by
        text, so the order is deterministic)."""
        out = [b for b in self.branches
               if b.resolvable and b.text not in self.stuck and b.mass >= min_mass]
        return tuple(sorted(out, key=lambda b: (-b.mass, b.text)))

    def close(self) -> NumberReadout:
        """The readout: every open branch (resolvable or not) and the ceiling unresolved."""
        unresolved = tuple(OpenMass(text=b.text, lo=int(b.digits), mass=b.mass,
                                    resolvable=b.resolvable and b.text not in self.stuck)
                           for b in self.branches if b.mass > 0.0)
        if self.ceiling > 0.0:
            unresolved += (OpenMass(text=None, lo=10 ** self.max_digits, mass=self.ceiling, resolvable=False),)
        values = {v: p for v, p in self.values if p > 0.0}
        unresolved_mass = sum(u.mass for u in unresolved)
        coverage = min(1.0, sum(values.values()) + self.bucket + unresolved_mass)
        run_past = min(max(0.0, 1.0 - coverage), self.run_past)
        unlisted = max(0.0, min(1.0 - coverage - run_past, self.unseen_est))
        return NumberReadout(
            values=values, bucket=self.bucket, cap=self.cap, unresolved=unresolved,
            unresolved_mass=unresolved_mass, coverage=coverage, run_past=run_past,
            unlisted_bound=unlisted, unseen_bound=min(1.0, unresolved_mass + unlisted + run_past),
            steps=self.steps, first_token=self.first_token, lead=self.lead, sampled=self.sampled,
            tokens=self.tokens)
