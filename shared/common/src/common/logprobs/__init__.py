"""common.logprobs — what a model's token probabilities say about one answer field.

A model asked for ``{"score": 7, ...}`` writes one number, but an
OpenAI-compatible server that is asked for ``logprobs: true, top_logprobs: N``
also returns, for every generated token, the N tokens it could have written
there and their log-probabilities. At the position where the score is written
that list IS the model's distribution over scores — a far better confidence
signal than a ``confidence`` number the model types into the same JSON after
it has already committed to the score.

This package reads that distribution generically, for any client of any
OpenAI-style chat-completions server that answers a JSON object with an
integer field:

    int_field_distribution(entries, key, lo, hi, *, content=None,
                           top_key="top_logprobs", number_tokens="auto")
                     → Distribution | None — the field's value distribution
                       over ``lo..hi`` (``extract`` explains how: answer
                       anchoring past a reasoning prefix, single-token vs
                       split-digit numbers, clamping, ``unresolved`` mass,
                       ``coverage``). None when the stream has no such field.
    from_samples(values, lo, hi)
                     → Distribution — the empirical distribution of n sampled
                       answers (coverage 1.0), so a "sample n times" method
                       feeds the same downstream code.
    resolve_path(data, "choices.0.logprobs.content")
                     → the entries list (or None) — where a provider keeps
                       them is configuration, not code.
    Distribution     ``probs`` {value: p}, ``unresolved`` (``Unresolved``:
                     values + mass), ``coverage``, ``sampled``; ``mass()``
                     (a lower bound), ``expected()``, ``entropy_bits()``,
                     ``certainty()``, ``even_split()``.
    NUMBER_TOKEN_MODES  ("auto", "single", "digits").

And for a ONE-TOKEN answer over a fixed set of labels (a digit, a letter —
a "readout": reasoning off, one generated token, the answer read from that
token's probabilities instead of from what was written):

    option_distribution(entries, labels, *, top_key="top_logprobs")
                     → OptionReadout | None — the FIRST non-whitespace
                       generated position's distribution over ``labels``
                       (``options`` explains how): a candidate token matches
                       a label after trimming whitespace and ``[ ( ) ] . :``
                       (``[B``, ``(B``, ``B]``, `` B`` all count as ``B``,
                       summed), exact case. None when the stream has no
                       usable position.
    OptionReadout    ``probs`` {label: p} (renormalised, every label),
                     ``logprobs`` {label: raw log p} (seen labels),
                     ``coverage`` (the matched mass before renormalising),
                     ``first_token``, ``n_unseen`` (labels absent from the
                     top-k), ``p_min_listed`` (the smallest listed
                     probability), ``unseen_bound`` = min(1 - coverage,
                     n_unseen × p_min_listed) — an estimate of what the
                     unseen labels hold (one spelling each; not a guarantee,
                     ``options`` says why) — ``listed``, ``best()``.
    softmax_temperature(logprobs, t)
                     → {label: p} ∝ exp(logprob / t) — temperature scaling
                       of a readout (a fitted calibration).
    platt(p, t=1.0, bias=0.0)
                     → sigmoid(logit(p) / t + bias) — Platt scaling of one
                       probability (a yes / no readout).
    TRIM_CHARS       " \\t\\r\\n[]().:" — what a candidate token is trimmed of
                     before it is compared with a label (a caller that
                     normalises label text the same way imports it).

And for a NUMBER-CODE answer (more labels than one token can name: the
model writes ``10``-``99`` or ``100``-``999`` greedily over a few positions):

    code_distribution(entries, lo, hi, *, top_key="top_logprobs")
                     → CodeReadout | None — the distribution over the codes
                       ``lo..hi`` (``codes`` explains how): the first answer
                       position past whitespace / brackets, then the WRITTEN
                       path digit by digit; a non-written candidate short of
                       the width is ``Unresolved`` over the codes it starts
                       (one code: resolved), never guessed; out of range,
                       ended short (``2]``) or too long is not a code — never
                       clamped. None when the stream has no usable position.
    CodeReadout      OptionReadout's fields (``labels``, ``probs`` over the
                     RESOLVED mass, ``logprobs`` raw joint, ``coverage`` =
                     resolved + unresolved, ``first_token``, ``n_unseen``,
                     ``p_min_listed``, ``listed``, ``unseen_bound``,
                     ``best()``) plus ``unresolved`` / ``unresolved_mass``,
                     ``unlisted_bound`` (``unseen_bound`` = unresolved +
                     unlisted, at most 1), ``sampled`` (the code written),
                     ``width`` and ``tokens`` (positions consumed).

And a NUMBER answer — a count written out (ZT-603 phase 3b), read over one or more streams:

    number_step(entries, *, cap, max_digits, branch=None, single_digit=False,
                end_tokens=(), top_key="top_logprobs")
                     → NumberStep | None — what ONE stream says (``codes`` explains how,
                       on the SAME walk as ``code_distribution``): ended ``values``, the
                       ``bucket`` "cap or more", the ``ceiling`` past ``max_digits``, the open
                       ``branches`` (a digit the model did not write), the ``outside`` mass
                       (``1,200`` and ``1.5`` are never a confident 1), ``run_past`` (a
                       one-digit readout that ran past its digit), ``unseen_est``. A fresh
                       stream's lead positions are read too (a bare ``12`` beside a written
                       ``[`` is its own branch). ``single_digit``: the first digit is the
                       answer. ``branch``: a continuation prefilled with that branch's text.
    Branch(text, digits, lead, mass)
                     an open branch: ``text`` the EXACT generated text up to and including its
                       own token (``[4``), what a continuation prefills; ``resolvable`` unless
                       it starts with whitespace (chat templates trim message content).
    NumberTree.start(step), tree.extend(branch, step), tree.give_up(branch),
    tree.open(min_mass), tree.close() → NumberReadout
                     the resolution: continuations multiply into their branch's mass;
                       ``open`` lists the RESOLVABLE branches, the largest first.
    NumberReadout    ``values`` / ``bucket`` (raw), ``unresolved`` (``OpenMass(text, lo, mass,
                     resolvable)`` per open branch and the ceiling), ``unresolved_mass``,
                     ``coverage`` (over every stream), ``run_past``, ``unlisted_bound``,
                     ``unseen_bound`` (unresolved + unlisted + run-past), ``steps``,
                     ``first_token``, ``lead``, ``sampled``, ``tokens``; ``buckets()`` every
                     mass as ``(lo, hi, p)`` over coverage — an open branch ``(lo, None)``.

And a WRITTEN answer (ZT-603 phase 4) — what a greedy model wrote, token by token:

    written_tokens(entries)
                     → [(token, p), ...] | None — each generated entry's text and
                       ``exp(logprob)``, in order, the end token included where the
                       server lists it (``written`` explains how); ``[]`` for an empty
                       stream, None for one that is not a list or holds a garbled entry.
                       No product and no aggregate: a caller that wants one computes it.

Measured on the box (2026-10-22): vLLM (muse-glimmer — ``10`` is ONE token;
qwen3.8-solo — digits split, and its stream includes the reasoning tokens)
and llama.cpp (qwen3.5-4b — digits split) all answer the request. Claude and
OpenAI reasoning models return no token probabilities; a caller decides per
model whether to ask (the classifier: ``models.yaml`` ``confidence.method``).

Stdlib only, pure, never raises on a garbled stream (only on a bad argument).
Logs one WARNING (logger ``common.logprobs``) when a pinned ``number_tokens``
contradicts the stream — never the text.

Measured on the box (2026-11-12, the readout): with ``enable_thinking:
false`` and ``max_tokens: 1`` qwen3.8-solo (vLLM) and qwen3.5-4b (llama.cpp)
write the answer token in ``content``, every digit and capital letter is one
token, and ``[B``-style variants carry 0.5-12% of the mass.

Used by: ``classifier`` (``ai/classifier/inference/reading.py`` → ``llm/confidence.py``;
``call_readout`` → ``option_distribution``, or ``code_distribution`` for a
typed answer over more labels than its model's one-token label cap;
``llm/answers.py`` trims label text with ``TRIM_CHARS``; ``inference/reading.py``
``call_written`` → ``written_tokens``, the box loop's fast marks answer).
"""

from common.logprobs.codes import (
    Branch,
    CodeReadout,
    NumberReadout,
    NumberStep,
    NumberTree,
    OpenMass,
    code_distribution,
    number_step,
)
from common.logprobs.extract import (
    NUMBER_TOKEN_MODES,
    Distribution,
    Unresolved,
    from_samples,
    int_field_distribution,
    resolve_path,
)
from common.logprobs.options import (
    TRIM_CHARS,
    OptionReadout,
    option_distribution,
    platt,
    softmax_temperature,
)
from common.logprobs.written import written_tokens

__all__ = [
    "NUMBER_TOKEN_MODES",
    "TRIM_CHARS",
    "Branch",
    "CodeReadout",
    "Distribution",
    "NumberReadout",
    "NumberStep",
    "NumberTree",
    "OpenMass",
    "OptionReadout",
    "Unresolved",
    "code_distribution",
    "from_samples",
    "int_field_distribution",
    "number_step",
    "option_distribution",
    "platt",
    "resolve_path",
    "softmax_temperature",
    "written_tokens",
]
