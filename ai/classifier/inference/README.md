# `inference`

Calling a model: the per-loop HTTP transport (_send, THE test seam), the JSON call with parse retries (call_model), the one-token readout and the written answer, call labels -> kinds, confidence measured on the wire, the call metrics. No answer-type, mode or box logic.

## Modules

| Module | What it holds |
|---|---|
| `calling.py` | call_model (a JSON answer, parse retries, measured) and call_model_json (None on failure), and the retry loop both run (_with_retries: the failure mode is a flag). |
| `exceptions.py` | LLMCallError, AnswerUnparsed, ReadoutIncomplete (deliberately not a ValueError), ReadoutCapped. |
| `measurement.py` | Confidence measured inside a scoring call: _SCORING_KINDS, the logprob distribution, repeat sampling, _measure, and the private answer keys (PRIVATE_KEYS): it writes DIST_KEY / SAMPLES_KEY / NOTE_KEY (PASS_THROUGH: the three llm.validate carries through) and defines EXACT_SCORE_KEY / POOLED_CALIBRATED_KEY, which llm.confidence writes. |
| `metrics.py` | classifier_llm_* metrics (calls, latency, call seconds, token counters, readout_incomplete) and _record_usage. |
| `naming.py` | Call labels and kinds: _KIND_PREFIXES (the dispatch table, row order is behaviour), CALL_KINDS, call_kind. |
| `reading.py` | The one-token readout transport (call_readout, posted once, never retried; a hits answer's readout is llm.client.call_hits_readout, which its callers call directly) and the greedy written answer (call_written, Written), with their request and refusal helpers. |
| `settings.py` | MAX_LLM_RETRIES (parse retries of a JSON call). |
| `transport.py` | The per-event-loop httpx pool (_clients, _client, aclose), the call target var, _send (THE test seam) and _post (slot, metrics, log line, usage row). _send and _post stay in one module. |
| `wording.py` | The readout transport's own refusal sentences (CODES_CAP_SUMMARY, CODES_CAP_KNOBS). |

## Environment variables

None.

## Rules

- A readout is posted ONCE and never retried; ReadoutIncomplete is deliberately NOT a ValueError
- _KIND_PREFIXES row order is behaviour (fast/ and fast_reversed/ ahead of the generic rows, resolve/ right after fast/, escalate_answer/ after escalate/)
- Per-model max_concurrent is held around the HTTP request, every call kind
- _send is THE test seam: one binding, looked up at call time

## From llm/client.py

Talking to the models: one transport, two failure modes, a limit per model.

Every request is addressed to ONE registry entry (``models.runtime.ModelSpec``,
from ``models.yaml``): its URL, its headers (the API key, when it has one),
its timeout and its own concurrency limit. A caller passes the spec it built
the prompt with; ``None`` means the registry's default.

    aclose()                 — close the shared HTTP client (app shutdown).
    _post()                  — ONE HTTP request (``_send``) to the spec's URL,
                               holding a slot of that MODEL's limit
                               (``spec.limit``, models.yaml ``max_concurrent``)
                               for exactly its duration. Every call below goes
                               through it, so no call path — scoring, box ask,
                               refine, verify, select, describe — can get
                               around the limit, and every request is timed
                               and its token usage counted by call kind and
                               model there — and written as one ``llm_calls``
                               row linked to its job (``usage.ledger``), with the
                               registry id and the URL actually posted to.
    call_kind()              — label -> fast | resolve | escalate |
                               escalate_answer | score | answer | ask |
                               refine | verify | fast_ask | fast_refine |
                               fast_verify | select | describe | other
                               (the metric label; ``escalate`` is an
                               adaptive criterion's scoring call on the
                               escalation model, measured like ``score``;
                               ``answer`` / ``escalate_answer`` are a hits or
                               label answer's reasoned call and its
                               escalation — never measured; ``resolve`` a
                               hits readout's prefilled continuation;
                               ``fast_*`` the box loop's calls under
                               ``options.boxes.mode: "fast"`` — never
                               measured).
    call_model()              — the SCORING call. Retries a parse failure up to
                               MAX_LLM_RETRIES; raises ``LLMCallError`` on an
                               HTTP failure or when every attempt was
                               unparseable. The scheduler turns that into
                               ``status: "error"`` for the ONE criterion that
                               asked — a model outage fails that criterion,
                               never the job.
    call_model_json()         — the generic JSON call the enforcement loop's
                               prompts use. Returns None on failure instead of
                               raising, because a localisation that could not
                               be obtained must leave the score it was
                               annotating untouched.
    call_readout()            — the ONE-TOKEN readout (``options.mode:
                               "fast"``, a ``ModelSpec.fast_body`` prompt):
                               posted ONCE (never the parse-retry loop — the
                               same prompt gets the same logits), its answer
                               read from the first generated position's
                               probabilities (``common.logprobs
                               .option_distribution``) — or, for a label
                               answer's number codes (``codes=(lo, hi)``),
                               digit by digit (``code_distribution``). Raises
                               ``ReadoutIncomplete`` (coverage under
                               ``fast.min_coverage``; not a ``ValueError``)
                               or its subclass ``ReadoutCapped`` (labels
                               missing from the top-k could hold
                               ``fast.max_unseen_mass``), counted in
                               ``classifier_readout_incomplete_total{model,
                               kind, reason}``; a server's 4xx about
                               logprobs becomes the named ``LLMCallError``
                               "the server refused top_logprobs K".
    call_hits_readout()       — a hits answer's readout: the first readout
                               (one digit, or the number written out —
                               ``common.logprobs.number_step``), then — on
                               the number path — one prefilled CONTINUATION
                               readout per open digit branch (call kind
                               ``resolve``, largest mass first, at most
                               ``fast.prefill.max_calls``, never retried),
                               then the cap check once, on the closed tree.
    call_written()            — a short GREEDY answer written out (the box
                               loop's fast marks, ``options.boxes.mode:
                               "fast"``: the mark number(s), a
                               ``ModelSpec.fast_body`` prompt): posted ONCE
                               through the readout's request path (greedy, so
                               a retry writes the same), returned as
                               :class:`Written` — the text, the
                               ``finish_reason`` and each generated token
                               with its probability
                               (``common.logprobs.written_tokens``), the
                               payload dropped once read. Raises
                               ``LLMCallError`` like a readout; it reads
                               nothing into an answer — the caller does.

The difference in failure mode between the first two is the whole reason
they are separate functions.

**Measured confidence** (``models.yaml`` ``confidence.method``, score calls
only). ``logprobs``: the score call's body asked for token probabilities
(``ModelSpec.body``); after parsing, ``common.logprobs`` reads the score's
distribution from them and the payload is dropped — it is never stored
(``llm_calls`` keeps ``usage`` and ``finish_reason`` only). ``sampling``: via
``n_param`` ONE request asks for n completions and holds n slots of the
model's limit (``ConcurrencyLimit.hold``; the registry refuses n above
``max_concurrent``); via ``repeat`` n requests each hold one. The reported
answer is the first parseable sample. Either way the answer dict gains the
private keys ``confidence.assessment.assess`` reads; a missing or unreadable
measurement is a note and the fallback, never a failed call. A test that
replaces ``call_model`` returns plain answers and gets the fallback.

``llm_calls_total`` and ``llm_latency`` live in ``inference.metrics`` rather than in ``metrics``
because both calls produce them and nothing else reads them — and so do the
per-request ``classifier_llm_call_seconds`` histogram and the four
``classifier_llm_*_tokens_total`` counters ``_post`` records from each
response's ``usage``. Those are labelled by call KIND — fast, resolve,
escalate, escalate_answer, score, answer, ask, refine, verify, fast_ask,
fast_refine, fast_verify, select, describe, other — derived from the
``label`` every caller
already passes (:func:`call_kind`), and by ``model`` — the REGISTRY id, a
fixed set from ``models.yaml`` — so they say where time goes without a
criterion name or a free-form string ever becoming a label value.
``llm_latency`` stays unlabelled on purpose, so an existing query on it keeps
meaning what it meant. ``_post`` also writes one INFO line per model request
with the same numbers (and the job id).

The counters cannot say what one JOB cost, and a log line does not survive
rotation, so ``_post`` also writes one row per request — ok or error — to the
``llm_calls`` table of ``classifier-db`` through ``usage.ledger``: the job, the
criterion / item / document it was for (from context vars the queue and the
scheduler set), the model, the seconds, every token count and the raw
``usage`` object. Those rows outlive the job's TTL; ``GET /jobs/{id}/usage``
and ``GET /usage`` read them (``api.usage``).

Tests script the model by replacing ``call_model`` / ``call_model_json`` (the
calls) or ``_send`` (the bare transport under ``_post``, which keeps the limit
in play and measurable). ``_send`` keeps its one-argument signature for that
reason: the kind travels in ``_post``, which tests never replace, and so does
the model — ``_post`` sets ``_target`` (a ContextVar) to the spec for the
duration of the request, and ``_send`` reads the URL, the headers and the
timeout from it.

Process flow position: ``call_model`` is the ``llm`` evaluator's scoring call
(``analysis.llm_eval``), ``call_readout`` its fast one; ``call_model_json`` is
every JSON round of ``llm.boxes`` (each reasoned call, and the fast ask and
grid refine), ``call_readout`` its fast verify and ``call_written`` its fast
marks.

Where each name lives now: ``aclose``, ``_send`` and ``_post`` in ``inference.transport``;
``call_kind`` in ``inference.naming``; ``call_model`` / ``call_model_json`` in
``inference.calling``; ``call_readout`` / ``call_written`` in ``inference.reading``;
``call_hits_readout`` still in ``llm.client``; the measured confidence in
``inference.measurement``; the metrics in ``inference.metrics``; ``LLMCallError`` and the
readout refusals in ``inference.exceptions``.
