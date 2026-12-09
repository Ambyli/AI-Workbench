# Classifier API

FastAPI service that assesses **documents** — JPEG/PNG/HEIC/HEIF/AVIF photos
(an iPhone's HEIC as it comes), PDFs of any
page count (native or scanned), SVG drawings, plain text, and .docx, several
per request — against a list of criteria, each answered by an OpenCV detector,
deterministic text matching, the open-vocabulary detector, or the vision LLM.
Every page of every document is one **item**; each criterion runs once per item and its
per-item results are aggregated into one answer (see
[§ Documents, pages and items](#documents-pages-and-items)). Which model
answers is chosen from a checked-in **model registry**,
[`models.yaml`](models.yaml) (`GET /models`; see [§ Models](#models)): per
request (`model`) and per criterion (`options.model`). The default is Meta's
Muse-Glimmer-30B served by the `muse-glimmer` vLLM container; see
[VLLM.md § Muse Glimmer 30B](../vllm/VLLM.md#muse-glimmer-30b--tensor-parallel--dflash-speculative-decoding).
Its reasoning depth rides in every request body as
`chat_template_kwargs: {"reasoning_strength": "low"}` (the registry entry's
`reasoning`) — the stock chat template renders "Reasoning strength: low." into
the system text itself, so the classifier sends no reasoning line; its
thinking is stripped server-side by the `muse_glimmer` reasoning parser, so
only the JSON answer reaches the classifier.

An `llm` criterion may instead ask for a **fast** answer, `options.mode:
"fast"`: reasoning off and ONE generated token — a digit read from its
probabilities, no reason written — on a model whose registry entry has a
`fast` block (`qwen3.8-solo`, `qwen3.5-4b`; not Muse Glimmer, whose reasoning
cannot be turned off). See [§ Fast mode](#fast-mode--a-one-token-readout).
Or an **adaptive** one, `options.mode: "adaptive"`: that readout, and — only
when it is unsure or could not be read — the reasoned scoring call on the
**escalation model** (`CLASSIFIER_ESCALATION_MODEL`, by default the registry
default). See [§ Adaptive mode](#adaptive-mode--escalate-when-unsure).

And it may answer something other than the 1-10 rating, `options.answer`: a
count (`hits` — "how many X on the page") or one label of a list (`label`:
yes or no, a choice, or a level) — judged by its pass block (a choice or
levels without one reports its label with no verdict), in any of the three
modes; a rating may carry
its own pass block too (its PASS and MARGINAL lines). A `text` criterion
answers in hits (its matches, the default) or a rating (how close its best
match comes). See [§ Answers](#answers--optionsanswer).

---

## Models

Every model call — scoring, the box loop's ask / refine / verify, the
`references: "auto"` selection, a reference's description — goes to one
entry of [`ai/classifier/models.yaml`](models.yaml), validated at startup by
`llm/models.py`. An entry is any OpenAI-compatible chat-completions endpoint:
a local service on `ai_shared` with no key, or an `https://` provider with an
API key. **Keys never live in the YAML**: an entry names an environment
variable (`api_key_env`), which must also be listed in the classifier
compose `environment:` as `- VAR=${VAR:-}`.

**Which model a call uses** — the first that is set:

1. the criterion's `options.model` (`llm` criteria, and a `cv` criterion
   answered by its llm fallback — on a `cv` name an OpenCV detector or the
   detector service answers it is a 400);
2. the request's `model` (`POST /assess`, JSON or a multipart `model` field);
3. the registry's `default` (`muse-glimmer`).

The `auto` selection call always uses the request's model (2, then 3): it
serves every criterion on the item. `POST /references` takes the same
top-level `model` for its creation job (scoring, box loop, description).
Nothing ever picks an external model on its own — except the
operator-designated **escalation model**, for a criterion that asked for
`options.mode: "adaptive"` (below); an external entry sends document pages
and text to that provider, and `GET /models` reports each entry's host (and
the escalation model's, as `escalation`) so a caller can see where the data
goes.

**The escalation model — `CLASSIFIER_ESCALATION_MODEL`.** The one model
setting that is an environment variable, not a `models.yaml` field: it names
the ONE entry an adaptive criterion escalates to — the reasoned scoring call
that answers when the criterion's fast readout is unsure
([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)). Unset or empty, it
is the registry `default` (`muse-glimmer`).

* **Checked at startup, on static facts only.** An id that names no entry
  stops the container (`CLASSIFIER_ESCALATION_MODEL='x' names no entry in
  /app/ai/classifier/models.yaml (models: […]) — set it to one of them, or
  leave it empty for the default 'muse-glimmer'`). Loading the registry never resolves a host
  or opens a connection — the image build and the offline test registries
  load it too.
* **An unavailable entry** (its `api_key_env` variable unset) loads: startup
  logs a WARNING beside the `[escalation]` marker, `GET /models` →
  `escalation.available` is false, and every adaptive criterion is a 400 at
  submit until it is available or the variable names another entry.
* **It may be external** — Claude, say, an `https://` entry with a key. The
  operator designates it explicitly, and `GET /models` → `escalation: {id,
  host, authenticated, available}` shows callers where adaptive may send
  their pages.
* **It is the entry itself**, so it shares that entry's `max_concurrent`
  slots with every other call to it (the database pool does not grow).
* **Changing it** is an env change: set it in the box's `.env`, then `make
  up classifier` (a recreate) — `docker restart classifier` does not re-read
  `.env`.

**What an entry sets** (every field is validated; an unknown key, invalid
YAML, an unknown `default`, an `api_key_env` on plain `http://` to a dotted
host, a reasoning key set twice, a `system_line` reasoning on Muse Glimmer,
an unavailable default, or an invalid `confidence` block — a reserved body
key in it, `headline: calibrated` without a calibration, a calibration signal
the method cannot produce, non-monotone points, `sampling` via `n_param` with
`n` above `max_concurrent` — or an invalid `fast` block — a reserved key in
`fast.extra_body`, `top_logprobs` under 11, a calibration or an
`escalate_below` for an answer type other than `rating`, `yesno`, `choice` or
`levels`, an `escalate_below` outside 0-100, a `fast.alphabet` under 2
characters, repeating one, or holding a digit, whitespace or one of `[ ] ( )
. :` — or a `CLASSIFIER_ESCALATION_MODEL` that names no entry, stops
the container at startup with the reason in its log):

| Field | Meaning |
|---|---|
| `description` | What it is — served by `GET /models` |
| `url` | Full chat-completions URL, `http://` or `https://` |
| `served_name` | The request body's `model` |
| `api_key_env` / `api_key_header` | The NAME of the env var holding the key (`null` = no auth); `Authorization` sends `Bearer <key>`, any other header the raw key. Unset or empty → the entry is `available: false` and selecting it is a 400 |
| `vision` | `false` = text-only (below) |
| `max_images_per_prompt` | Images one request may carry — never more than the server accepts (entry ≤ server): vLLM's `--limit-mm-per-prompt`, which defaults to 999 images when the flag is unset (not one). 3 = contrastive references, 2 = one example per call, 1 = no references; 0 for a text-only model |
| `reasoning` | `{style: chat_template_kwargs, key, value}` → `chat_template_kwargs: {key: value}` in the body (Muse Glimmer: `reasoning_strength`; the qwen family: `reasoning_effort`); `{style: system_line, value}` → that line appended to every system prompt, for a model whose template has no variable (refused on Muse Glimmer, where a system line overrides the variable); `{style: none}` |
| `extra_body` | Merged into every body (sampling, other `chat_template_kwargs`); may not set `model`, `messages`, the token field, `response_format` or the reasoning key |
| `json_mode` / `token_param` | `response_format: json_object`; `max_tokens` or `max_completion_tokens` |
| `max_tokens` | Completion budget per call kind: `score`, `box` (each ask / refine / verify), `select`, `describe` — reasoning tokens count against it |
| `timeout_s` | Seconds ONE request may take. Not streamed, so it bounds queue + prefill + reasoning + answer; a timeout is not retried |
| `max_concurrent` | Requests to THIS model in flight across every job — its own limit, held around the HTTP request in `llm/client.py` |
| `text_char_budget` | Characters of the text layer pasted into a scoring prompt |
| `confidence` | Optional — how an llm result's confidence is MEASURED and which number is the headline: `{method: stated (default) \| logprobs \| sampling, logprobs: {request, entries_path, top_key, number_tokens, min_coverage}, sampling: {n, via: n_param \| repeat, extra_body}, fallback: stated, headline: stated (default) \| calibrated, calibration: null \| {signal, points, n, fitted_on, ground_truth}}`. No block = `stated`: nothing extra is requested. Only the SCORE call's body changes. See [§ Confidence](#confidence--measured-then-calibrated) |
| `fast` | Optional — this entry can answer `options.mode: "fast"` (a readout read from token probabilities — a digit for the rating, a letter per label for a label answer, a count's digits for a hits answer) and run the readout an `"adaptive"` criterion starts with: `{chat_template_kwargs, extra_body, top_logprobs, min_coverage, max_unseen_mass, strip_markers, alphabet, calibration, escalate_below, prefill}`. No block = `mode: "fast"` / `"adaptive"` on this entry is a 400. Every field, and how to adjust it, is below ([§ Fast mode](#fast-mode--a-one-token-readout) and [§ Answers](#answers--optionsanswer) are what a caller gets) |

The checked-in entries: **`muse-glimmer`** (the default — 3 images,
`reasoning_strength: low`, budgets 8192 / 1024 / 2048 / 1024, 240 s, 6 in
flight of its 8 sequences so 2 stay free for the LiteLLM chat chains, 60 000
characters), **`qwen2.5-vl`** (the `vllm-qwen-vl` service, the old manual
fallback: 1 image so no references, no reasoning, budgets sized for its
8192-token context), **`qwen3.5-4b`** (the CPU-only `qwen3.5-4b` llama.cpp
service in [`ai/llama`](../llama/LLAMA.md#qwen35-4b--a-small-cpu-model-for-route-policy):
text only, thinking off through `extra_body.chat_template_kwargs:
{enable_thinking: false}`, a 512-token score budget = the server's
`--n-predict`, 90 s, 2 in flight = its `--parallel 2`, 12 000 characters — the
model route-policy's `llm_classifier` evaluator sends conversation transcripts
to, one `text` document and one presence criterion per route; seconds per
call, so not a document model; fast-capable, `top_logprobs: 20`) and
**`qwen3.8-solo`** (the `qwen3.8-solo` vLLM service, which is also order 1 of
three LiteLLM chat chains: vision, 3 images per prompt (boxes, references,
contrastive references), `reasoning_effort: low`, budgets 8192 / 1024 / 2048 /
1024, 240 s, 60 000 characters, **3** in flight = all of its `--max-num-seqs
3`, which chat shares; fast-capable, `top_logprobs: 64` = its
`--max-logprobs 64`). `qwen3.5-4b` and `qwen3.8-solo` measure confidence with
`confidence: {method: logprobs}` (probed on the box 2026-10-22); `qwen2.5-vl`
is `stated`, and so is `muse-glimmer` since ZT-603 phase 5: it reasons before
it scores, so its score token is near-certain on every answer and its logprob
signals carried nothing on the evaluation set (AUROC 0.50, ~400 KB a
response), while its stated number tracked correctness (AUROC 0.88). Its
headline is `calibrated` — the stated number through an isotonic fit (signal
`stated`, fitted 2026-11-30 on 287 scored pairs); every other headline is
still the stated number (shadow, [§ Confidence](#confidence--measured-then-calibrated)).
Check what a Muse request renders on the box:

```bash
curl -s muse-glimmer:8000/tokenize -H 'content-type: application/json' \
  -d '{"model":"muse-glimmer","messages":[{"role":"user","content":"hi"}],"chat_template_kwargs":{"reasoning_strength":"low"},"return_token_strs":true}'
# the system text contains "Reasoning strength: low."
```

Editing `models.yaml` on the box takes effect with `docker restart
classifier` (it is bind-mounted read-only over `/app/ai/classifier/models.yaml`;
compose cannot see the edit, so it is a recreate-class change, not a swap). It
is also baked into the image — the build's import check loads it, so an
invalid registry fails `make build classifier`.

More on the checked-in entries:

- **`muse-glimmer`'s `max_concurrent: 6`** is 6 of its `--max-num-seqs 8`
  because `muse-glimmer` is also in LiteLLM's chain aliases and the overflow
  hook spills chat (eventually to Claude) once vLLM's waiting queue stays
  non-empty. Watch `classifier_llm_call_seconds{kind, model}` before raising it.
- **`qwen3.5-4b`** uses `reasoning: {style: none}` plus
  `extra_body.chat_template_kwargs.enable_thinking: false`, because
  `reasoning.value` is a string (it cannot carry the boolean); it sets
  `json_mode`, and `timeout_s: 90`. It is route-policy's classifier — one
  `text` document per job, never a document model — and route-policy's
  `history.max_chars` (ruleset config) must stay at or under its
  `text_char_budget` (12 000). Its `max_concurrent: 2` and score budget 512
  change together with the llama.cpp service's `--parallel 2` /
  `--n-predict 512` / `-c 32768`.
- **`qwen3.8-solo`** is a vision document model AND a chat model.
  Probed on the box (2026-11-12): `Qwen3_5ForConditionalGeneration` with an
  unquantised vision tower; one image and three in one request are both
  accepted (the service sets no `--limit-mm-per-prompt`, so vLLM's limit is
  its default, 999). Its `max_concurrent: 3` is all of the service's
  `--max-num-seqs 3` (a decision: overflow is not a concern there): while the
  classifier holds all three, a chat turn queues
  (`vllm:num_requests_waiting` > 0) and LiteLLM's overflow hook spills it to
  the chain's next order. A fast readout holds its slot for well under a
  second; a reasoned scoring call for seconds. LiteLLM still declares no
  vision for its chat chains — that is LiteLLM's setting, not the model's.

**The `fast` block — configuring the one-token readout.** An entry whose
reasoning can be turned OFF may carry a `fast` block; `options.mode: "fast"`
— and the readout `"adaptive"` starts with — runs only on such an entry
(`GET /models` → `supports.fast`), and on any other it is a 400 naming the
entries that can ([§ Fast mode](#fast-mode--a-one-token-readout) is what a
caller gets). Muse Glimmer has none — its template's lowest reasoning level
is `low` — and neither has `qwen2.5-vl`; either can still be the escalation
model, which answers reasoned. The checked-in blocks (`qwen3.8-solo`'s
`calibration` and `escalate_below` were measured on the ZT-603 evaluation set
— [§ Adaptive mode](#adaptive-mode--escalate-when-unsure); `qwen3.5-4b` sets
neither yet: the raw readout, escalating under 80):

```yaml
  qwen3.5-4b:
    fast:
      chat_template_kwargs: {enable_thinking: false}
      top_logprobs: 20                # what was probed on the box (llama.cpp)
  qwen3.8-solo:
    fast:
      chat_template_kwargs: {enable_thinking: false}
      top_logprobs: 64                # = qwen3.8-solo's --max-logprobs 64 (ai/vllm)
      strip_markers: ["<|think_on|>", "<|think_minimal|>", "<|think_low|>", "<|think_medium|>",
                      "<|think_high|>", "<|think_xhigh|>", "<|think_max|>", "<|think_extreme|>",
                      "<|think_ultracode|>"]
      calibration:
        rating: {temperature: 1.834, n: 287, fitted_on: "2026-11-16", ground_truth: mixed}
      escalate_below: {rating: 50}
      prefill: {}                     # the number path — probed 2026-11-17 (§ Answers, measured on the box)
```

| Field | Default | What it does |
|---|---|---|
| `chat_template_kwargs` | `{}` | Merged LAST into the readout body's `chat_template_kwargs`, after the entry's own with its `reasoning` key DROPPED — the switch that turns reasoning off. The qwen family: `{enable_thinking: false}`. **Not** `reasoning_effort: none`: vLLM's qwen3 reasoning parser then files the one-token answer under `reasoning_content`, and `content` comes back null (measured 2026-11-12) |
| `extra_body` | `{temperature: 0}` | Merged into the readout body after the entry's `extra_body` (greedy; the logprobs read are the raw ones, before temperature). May not set `model`, `messages`, the token field, `response_format`, `chat_template_kwargs` (the field above), `stream`, `n`, `logprobs` or `top_logprobs` — a startup error |
| `top_logprobs` | `20` (at least 11, so all ten digits fit) | Alternatives asked for at the answer position. **Never above the server's own ceiling**, vLLM's `--max-logprobs` (default 20; `-1` = no cap): a request over it is refused (the error below). More alternatives make the probability cap fire less, and set the entry's `label_cap` (below) |
| `min_coverage` | `0.5` | The share of the answer position's probability that must fall on the labels (the ten digits, bracket variants included); below it the readout is **incomplete**: the unit errors in mode `fast`, and mode `adaptive` escalates ([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)) |
| `max_unseen_mass` | `0.02` (above 0, at most 1) | The **probability cap**. A token missing from the returned list is at most as probable as the smallest one listed, so what the missing labels hold is estimated as `unseen_bound = min(1 − coverage, (labels missing) × (smallest listed probability))`; at or above this value the readout is **capped**: the unit errors in mode `fast`, and mode `adaptive` escalates. A confident answer whose other labels simply fell off the list has a tiny estimate (about 6e-5 on a 19-way choice probed on the box) and stays far below it. It is a heuristic, not a guarantee: it counts one spelling per missing label, while the match accepts several (`3`, ` 3`, `[3`, `3.` …), each of which could sit just under the smallest listed probability; only `1 − coverage` is a hard ceiling. `0` is refused at load (every readout, even one listing all ten digits, would be capped) |
| `strip_markers` | `[]` | Strings removed from the criterion name, the text layer and a label answer's labels and meanings ([§ Answers](#answers--optionsanswer)) — in a fast prompt only: chat-template markers that would turn thinking back on whatever `enable_thinking` says (`ai/jinja/qwen_fixed_chat_template.jinja` reads `<\|think_on\|>`, `<\|think_low\|>`, … in any user or system text; `<\|think_off\|>` only turns it off, so it is not listed). Removed repeatedly, so a marker split around another cannot reassemble |
| `alphabet` | `A`-`Z` then `a`-`z` (52) | The readout letters a label answer's labels are listed with, in order ([§ Answers](#answers--optionsanswer)). Each must be ONE token on the model in the readout context, with little probability on its other-case twin (the readout matches in exact case) — both checked-in entries pass with the default (probed 2026-11-13). The entry's **`label_cap`** = min(its length, `top_logprobs` − 1): the most labels a label answer reads with one letter each (52 on `qwen3.8-solo`, 19 on `qwen3.5-4b`); above it the readout writes number codes. At least 2 characters, each once, no digit (digits are the fallback and the codes), whitespace or `[ ] ( ) . :` — an invalid one stops the container. Set it only for a model that splits a letter or leaks onto twins (e.g. the 26 capitals: `label_cap` 26) |
| `calibration` | `{}` | Per answer type, then label kind — `{rating, hits, label: {yesno, choice, levels}}` — plus `verify`, each `{temperature, n, fitted_on, ground_truth}` (`label.yesno` also `bias`). For `rating` the digits' raw log-probabilities are scaled `p ∝ exp(logprob / temperature)` before the band is chosen, and the result's headline says `calibrated`; for `hits` a temperature over the ten digits of the one-digit path (never the number path); for `label.yesno` Platt scaling, `sigmoid(logit(p_yes) / temperature + bias)`; for `label.choice` / `.levels` a temperature over the listed letters; never on a number-code readout, nor on a debiased label answer (the mean of its two raw readouts — [§ Answers](#answers--optionsanswer), *Debias*); `verify` — the box loop's fast verify readout, no answer type and so no `escalate_below` — a temperature over its ten digits before the band rule reads P(score ≥ `CLASSIFIER_LLM_BBOX_VERIFY_PASS`) ([§ The LLM enforcement loop](#the-llm-enforcement-loop)). `{}` reports the raw readout. `bin/confidence_calibration.py --mode fast` fits and prints the `rating` one, and with `--answer yesno` / `choice` the `label.yesno` Platt / `label.choice` temperature ([§ Confidence](#confidence--measured-then-calibrated)); `bin/grounding_experiment.py --fit-verify` fits `verify` from the box-mode gate's records; `hits` and `label.levels` are not fitted yet; a value answer has no leaf at all yet (`calibration.value` is refused — its fast confidence is the raw probability of the whole written answer, and the form a fitted leaf takes is left to its fitting step). Re-fit after a model, prompt or template change |
| `escalate_below` | `{}` (every leaf filled in at load with **80**) | The same nesting plus `value` (a value answer's written readout), `{rating, hits, label: {yesno, choice, levels}, value}`, each a 0-100 readout confidence under which an `options.mode: "adaptive"` criterion of that answer type (and label kind) on this entry escalates to the escalation model ([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)); the confidence is the readout's headline, after `calibration` (a debiased label answer: its raw mean, read against the same `label.<kind>` threshold). A criterion's `options.escalate_below` wins. A fitted `rating` threshold holds for the DEFAULT bands only: a rating criterion with its own pass block must send `options.escalate_below` under adaptive (a 400 otherwise). `GET /models` shows the values in force (`fast.escalate_below`). `0` escalates only an unreadable readout; `100` escalates every readout short of 100. Set it from the escalation curve `bin/confidence_calibration.py --mode fast` prints (it prints this beside the calibration — re-fit both together; `rating`, and with `--answer yesno` / `choice` that label kind's); a value outside 0-100 or a key other than those stops the container |
| `prefill` | absent (`null` — no number path) | Present only on an entry whose server continues a prefilled assistant message, set ONLY after the box probe passed for that entry (ZT-603 phase 3b): a fast hits count on it ALWAYS writes the number out, and each digit branch the model did not write is resolved by a short **continuation readout** — the same prompt plus `{"role": "assistant", "content": <the branch's exact text>}` ([§ Answers](#answers--optionsanswer), *Hits*). `{extra_body, min_mass, max_calls, end_tokens}`: `extra_body` the body keys that make the server continue the message (default `{continue_final_message: true, add_generation_prompt: false}` — vLLM and llama.cpp both take them; reserved, so neither `fast.extra_body` nor the entry's `extra_body` may set them), `min_mass` (`0.005`, above 0 and under `max_unseen_mass`) the branch probability under which a branch is not followed, `max_calls` (`8`, at least 1) the continuations per unit, `end_tokens` (`<\|im_end\|>`, `<\|endoftext\|>`) the token texts that end a written number besides an empty or whitespace-only token. `prefill: {}` takes the defaults. Without it a hits count reads ONE digit (0-9, "9 or more"), and a count that needs more is a 400 at submit (`GET /models` → `fast.prefill`) |

The readout is read where the entry's `confidence.logprobs.entries_path` /
`top_key` say (defaults `choices.0.logprobs.content` / `top_logprobs`) — the
same place a logprobs confidence is read, so there is no second knob. The
body (`ModelSpec.fast_body`) is the scoring body's model, messages and
`extra_body` (minus `n` and `chat_template_kwargs`), the token field set to
**1** directly (a label answer's number-code readout: the code's digits + 1;
a hits readout: 2 on the one-digit path, the digits + 2 on the number path —
[§ Answers](#answers--optionsanswer)), `logprobs: true`, `top_logprobs`, `fast.extra_body`, then
`chat_template_kwargs` — and never `response_format`, the sampling `n` or the
`confidence` request keys. `qwen3.8-solo`'s:

```json
{"model": "qwen3.8-solo", "messages": ["…"], "max_tokens": 1, "logprobs": true, "top_logprobs": 64,
 "temperature": 0, "chat_template_kwargs": {"enable_thinking": false}}
```

**Adjusting it.** An edit takes effect with `docker restart classifier`, as
for any `models.yaml` change.

* **`top_logprobs` and the server's `--max-logprobs` change together.**
  Raising: the server FIRST (`ai/vllm/docker-compose.vllm.yml`, then `make up
  vllm <service>` — a recreate; chat on that model pauses while it restarts),
  then the entry, then `docker restart classifier`. Lowering: the entry
  first. In the other order every readout in between is refused with "the
  server refused top_logprobs K". `qwen3.8-solo` runs `--max-logprobs 64` for
  its entry's 64 (root `CLAUDE.md` § Cross-folder rules, *Fast readout
  logprobs*). The flag is only a ceiling: a request asking for fewer
  alternatives, or none — a chat turn, a reasoned score call's 20 — is
  unaffected by it.
* **When the cap fires** ("probability cap reached"), raise `top_logprobs`
  with `--max-logprobs` as above; raising `max_unseen_mass` instead accepts
  readouts whose missing digits could have moved the verdict. With ten
  digits and 64 alternatives the cap fires only on a readout spread thin over
  many tokens that are not digits. A label answer's number-code readout is
  different: its cap counts the first digits the model did not follow, which
  more alternatives cannot settle — send such a criterion `adaptive` or
  `reasoned` ([§ Answers](#answers--optionsanswer)); so is a hits count on
  the number path, whose cap counts the digit branches its continuations did
  not reach (`fast.prefill.max_calls`, `min_mass`).
* **When coverage is low** ("readout incomplete: coverage …"), the model
  wanted to write something other than a digit: that criterion, worded that
  way, does not suit a one-digit answer — send it `reasoned`. Lowering
  `min_coverage` hides it, and the reported probabilities (renormalised over
  the digits) then overstate how sure the model was.

The full error list is in
[§ Fast-mode errors and troubleshooting](#fast-mode-errors-and-troubleshooting).

**Text-only models** (`vision: false`) score from the page's text layer
alone: the scoring prompt carries no image and says so ("You are assessing
the text of a single document page…"; a criterion about how the page looks
is answered "uncertain"), and `detail.image_sent` is false. Refused at submit
(400) for such a model: `options.boxes`; a request with `references` on a
criterion that uses them (also any model with `max_images_per_prompt` < 2);
a `cv` criterion whose llm fallback would land on it; `references: "auto"`
with it as the job model; a photo while OCR is off (`CLASSIFIER_OCR_ENGINE=none`)
or the criterion's `options.ocr` is `never`; and any `POST /references`
(a reference is an image example). A page that turns out to have no text at
run time fails that unit (`status: "error"`, "no text available for a
text-only model").

**Recording.** Each result's `detail.model` names the registry id that
answered; `request.model` in the result is the job's model, resolved. Every
`llm_calls` row carries `model_id` and the URL actually posted to
(`api_url`); the usage views group `by_model` and `GET /usage` filters by
`model` (see [§ Model usage](#model-usage)). The `classifier_llm_*` metrics
carry a `model` label (registry ids only).

Base URL (direct): `http://<host>:8005` — `PORT_CLASSIFIER`, published by the
[`ai/edge`](../edge/EDGE.md) HAProxy (limited to `EDGE_ALLOWED_CIDRS`). The
classifier is recreated, not swapped, on `make up`; while it restarts the edge
answers `503` with `Retry-After: 10` and `{"detail": "classifier has no healthy copy right now…"}`, so retry.
Base URL (via LiteLLM passthrough): `http://<host>:4001/v1/classifier`

All passthrough requests require `Authorization: Bearer <master-key>`.

**One analysis endpoint.** `POST /assess` is the only one. A criterion
left out of the overall verdict is `"score": false` on a criterion of `/assess` (see [§ Left out of the overall](#left-out-of-the-overall--score-false)).

---

## Module layout

> **Out of date while the feature-first restructure is in progress** (the full rewrite is its docs step): `logger.py` is now `service/log.py`, `utils/verdicts.py` is `scoring/banding.py`, `units/answer_types.py` is `units/answering.py` (its `reporting` is `units/detail.py`); `analysis/outcome.py`'s `Outcome` is `results/evaluation.py`, and the result-spec registry and `FieldSpec` / `ResultSpec` / `KINDS` are `results/registry.py` / `results/specification.py` (`analysis/result_specs.py` keeps `REFERENCE_FIELD` and `aggregated_detail`); `units/` and `utils/` re-export nothing; the core constants moved to `service/`, `scoring/`, `vocabulary/` and `units/`. Each package's `README.md` is current.

One level of subpackages, imported by bare name — the container sets
`PYTHONPATH=/app/ai/classifier` and runs `uvicorn main:app`, so a module reads
`from analysis.pipeline import analyze_document`, never `from classifier.…`.

```
ai/classifier/
  main.py              FastAPI app, lifespan, router registration — nothing else
  config.py            every constant and env knob in the service, one file
  models.yaml          the model registry: every model a job or criterion may select (GET /models)
  db.py                the one asyncpg pool on classifier-db, shared by the three stores
  logger.py            the one "classifier" logger every module imports
  middleware.py        correlation IDs: the ContextVar, the filter, the middleware
  metrics.py           the Prometheus objects produced in one module, read in none
  utils/               small helpers any layer imports (config, logger, common.exactness and the
                       stdlib only); __init__.py re-exports every name (from utils import
                       verdict_from_score); exact is common.exactness.exact
    verdicts.py        verdict_from_score(score, rating_pass) — the PASS/MARGINAL/FAIL line
                       under a pass block (config.DEFAULT_RATING_PASS when the criterion has
                       none of its own); score_band
    text.py            strip_markers (a fast prompt's chat-template markers, re-exported by
                       llm/prompts.py)
  units/               answers as units (config and utils only); __init__.py re-exports every
                       public name (units.combine); a submodule imports only those above it
    distribution.py    a unit's own distribution: Bucket, Dist, from_buckets, from_probs,
                       point_dist, likeliest
    unit.py            Unit and its builders: rating_unit, hits_unit, label_unit
    answer_types.py    the answer types and pass blocks: answer_type_of, pass_block,
                       rating_pass, rating_lines, labels_of, pass_indexes, reporting, hits_need
    judging.py         the one place a verdict is read off a unit: judge_rating,
                       judge_hits_llm, judge_hits_text, judge_label, bands, verdict_of,
                       readout_rating / readout_count (one readout's rule)
    combining.py       each aggregate level's rule: combine / pick
    pooling.py         a guided mean's calls judged as ONE answer (rule C): pool_readouts,
                       pool_stated, pooled_support
    rounding.py        the stored numbers: as_number, score_text / count_text, value_text
    detail.py          detail.unit and aggregate.units: report, report_for, handed_up —
                       UNIT_DETAIL; attach (the one writer of detail.unit)
  api/                 the HTTP layer
    schemas.py         AssessRequest (a documents list) and AssessValidateRequest (the dry run's, no
                       documents) on their shared base CriteriaRequest (every rule on the criteria,
                       references and model), DocumentInput, CriterionInput + the cross-criterion rules
    criterion_options.py  LLMOptions / TextOptions / CVOptions / DetectorOptions: defaults, caps,
                       options.aggregate and its defaults table; ReferenceOptions (options.reference);
                       the box loop's per-criterion settings resolved against the service
                       defaults (box_loop_settings — the one place the service reads those env vars)
    criterion_specs.py specs(): every criterion type's declared `detail` shape, the four
                       evaluators imported (result_specs.spec_for reads only the registry)
    assess.py          POST /assess — JSON or multipart, one model, the submit-time checks and the item cap;
                       POST /assess/validate, its dry run — the same checks but the documents', no job
    introspection.py   GET /models, /criterion-types, /hints, /answer-types, /cv-detectors,
                       /document-kinds, /health
    artifacts.py       the four /jobs/{id}/artifacts routes and the lazy layer renderer
    reference_schemas.py  ReferenceRequest / ReferencePatch — POST and PATCH /references
    references.py      the /references routes: save a worked example (a "reference" job
                       builds it), list, read, files, edit, delete
    usage.py           GET /jobs/{id}/usage and GET /usage — the model calls a job made
  analysis/            the engine
    loading.py         bytes → Document: content type, EXIF, kind, URL + SSRF, every page
                       (+ the submit-time SVG image inliner)
    ocr.py             the OCR engine singleton
    geometry.py        the ≤1000-px working image and its PageGeometry
    context.py         DocumentContext: what every unit on ONE item shares, read-only; the
                       per-item OCR memo; DocumentGroup and the joined text of scope "document"
    outcome.py         Outcome — the one shape every evaluator returns
    result_specs.py    the registry of each type's declared `detail` shape (declared beside each
                       evaluator with @result_spec), the aggregate block, and the helpers
    cv_eval.py         the `cv` evaluator (and its fallback)
    text_eval.py       the `text` evaluator (one page, or a document's pages joined)
    llm_eval.py        the `llm` evaluator: one scoring call (or its reference-guided calls,
                       combined, or one fast readout, or an adaptive readout and — when
                       unsure — its escalation), then maybe the box loop
    references.py      a job's reference plan (JobReferences): which examples guide which
                       criterion, the `auto` selection call per item, the result block — and
                       the reference page's description call
    detector_eval.py   the `detector` evaluator
    scheduler.py       (criterion, item) units, per-item dependency gating, the per-job unit cap,
                       error isolation
    aggregate.py       pages → per document → per request, per criterion (options.aggregate)
    weighting.py       the weighted score (per item, and overall), and `complete`
    pipeline.py        analyze_document: items → units → aggregate → weigh → store → assemble
  regions/             "where did you find it" → files and result fields
    store.py           the one ArtifactStore instance for the process
    collect.py         visible_regions, inline_regions
    artifacts.py       regions.json, text.p{n}.<key>.json, the base images, the manifest (item map),
                       the per-item byte cap, render_layer
    sweeper.py         the TTL task, the DELETE hook's directory half, the disk gauges
  references/          stored worked examples — never imports analysis or llm
    model.py           the Reference row and its record (schema 2), the id and file-name
                       grammar, guides (the model answers it), fit (which stored example
                       guides which criterion: the same answer type and kind, label set,
                       value format)
    store.py           ReferenceRegistry (`reference_examples` in classifier-db), the
                       sweeper-less file store at CLASSIFIER_REFERENCE_DIR, reconcile, gauges
    resolve.py         an /assess request's `references` against the store, at submit: the
                       plan the worker follows, the matching order (criterion → key →
                       name), inherited criteria, the `auto` pool
    finalize.py        observed answers + supplied regions → the record: observed_on (a
                       page's whole result), observed_expected (the answer key per type)
    render.py          page.jpg / working.jpg / c.<slug>.jpg, and the `auto` catalogue
  llm/
    models.py          the registry: models.yaml validated into ModelSpecs (endpoint, key,
                       budgets, reasoning, timeout, a concurrency limit each; the `fast`
                       block and fast_body; the escalation model,
                       CLASSIFIER_ESCALATION_MODEL), get_registry
    prompts.py         the single-criterion scoring prompt (with reference examples; its
                       style="fast" one-digit form; a label answer's list and a hits
                       answer's count, reasoned or read out), the loop's two small ones,
                       the reference describe and selection prompts
    client.py          per-model routing + limit (_post), call_model, call_readout (the
                       one-token fast readout, or a number code read digit by digit),
                       call_hits_readout (a count: one digit, or the number and its
                       prefilled continuations), call_model_json (the image encoder is
                       common.vision.codec, the completion readers common.chat.completion);
                       reads a score call's logprobs / samples (models.yaml `confidence`)
    answers.py         answers (options.answer — rating, hits, label): the request models
                       and their checks, the label key, resolve (the canonical form), the
                       readout schemes (labels: letters / digits / number codes; hits:
                       hits_scheme, one digit or the number), judging a readout or a stated
                       answer (detail.answer), the aggregate's detail.answer, and each
                       type's @answer_spec declaration (GET /answer-types)
    confidence.py      detail.confidence: band mass, signals, mixture, the headline;
                       rate_readout (a fast readout's rating); fit_isotonic / apply (the
                       calibration curve)
    usage.py           UsageStore (`llm_calls` in classifier-db): one row per model request,
                       attributed to its job / criterion / item through context vars
    validate.py        find the answer, clamp it, derive the verdict from the score under
                       the criterion's pass block, flag a defaulted confidence
                       (stated_defaulted); a label answer's validator (the written label
                       matched to a label) and a hits answer's (a whole-number count)
    boxes.py           the bounding-box enforcement loop
  cv/                  REGISTRY + get_detector in __init__.py
    quality.py         check_blur, check_exposure — whole-page, no regions
    features.py        vegetation, sky, faces, water, text — each with regions
    regions.py         the two region shapes the detectors build
  detector/
    client.py          the ai/detector HTTP client (transport only)
  jobs/
    payloads.py        the one payload shape (schema 5: a list of documents)
    runners.py         run_assess, run_reference (the job POST /references queues)
    queue.py           ClassifierQueue + the registry / queue / sweeper singletons, each
                       job type's progress STAGES, the cancel cleanup (finish_cancelled)
                       and the DELETE hook (delete_job_side_data)
  bin/
    grounding_experiment.py   operator tool — runs where the model is
    reference_box_assess.py   operator tool — the box loop measured end to end through
                              the API: stored references, /assess jobs, the job result
    confidence_calibration.py operator tool — measures the confidence signals, fits a
                              calibration; --mode fast: the readout's temperature and
                              adaptive's escalation curve (§ Confidence)
```

Import direction is strictly one way:

```
config → logger / metrics / utils / db → api.criterion_options → api.schemas
       → cv, llm, detector, regions, references → analysis → jobs → api (routers) → main
```

`references` never imports `analysis` or `llm`: the pipeline side of
references (the guided calls, the selection, the description) is
`analysis.references`, and `llm.prompts.ReferenceExample` is
a plain dataclass, so the model layer never sees a reference object.

`analysis` may import `regions`, `llm`, `cv` and `detector`; `regions` must
never import `analysis` — that is what keeps storing geometry additive, so
asking *where* can never move a score (`analysis.pipeline` hands `regions`
plain outcomes and a callback). `api/__init__.py` deliberately imports
nothing: `regions`, `analysis` and `llm` all import `api.schemas`, and a
router import there would close the cycle back through `jobs`.
`api.criterion_options` imports `cv` (to know whether a `cv` name has an
OpenCV detector) and `detector.client` (whether DETECTOR_URL is set); neither
imports back.

---

## Async job pattern

`POST /assess` returns **202 Accepted** immediately with a job ID. Poll
`GET /jobs/{job_id}` until `phase` is `"completed"`, `"failed"` or
`"cancelled"`, then read the `result` field — preferably long-polled,
`?wait=30`, which holds each request until the job ends (at most 60 s; see
[`GET /jobs/{job_id}`](#get-jobsjob_id) for why and the client pattern).
While it runs, `metadata.progress` says how far along it is (see
[§ Progress](#progress)). A job you no longer want is stopped with
[`POST /jobs/{job_id}/cancel`](#post-jobsjob_idcancel) — within about a
second, even mid-analysis. With `CLASSIFIER_QUEUE_LIMIT` set, a submit to a
full queue is a **429** with a `Retry-After` instead of a 202: wait that
long and resubmit ([§ Concurrency and durability](#concurrency-and-durability)).

```
POST /assess  →  {"job_id": "abc123", "phase": "pending"}
                         ↓  poll
GET /jobs/abc123  →  {"phase": "processing", "metadata": {"progress": {"percent": 43.2, …}}}
GET /jobs/abc123  →  {"phase": "completed", "result": {...}, "metadata": {...}}
GET /jobs/abc123?wait=30  →  held until the job ends (or 30 s), then the same body
POST /jobs/abc123/cancel  →  {"job_id": "abc123", "cancelled": true, "was_phase": "processing"}
```

Job tracking is powered by the shared `common.jobs` package
(`shared/common/src/common/jobs/`), which the interceptor service also
uses. The endpoint shapes and response fields are documented there.

### Concurrency and durability

**Where the state lives.** Every row the classifier keeps is in one Postgres
database, the compose-managed `classifier-db` container (`postgres:17-alpine`,
on `ai_shared`, host port `PORT_CLASSIFIER_DB` = 5439): the job queue
(`jobs`, `common.jobs.postgres.PostgresRegistry`), each job's progress
history (`job_progress`, see [§ Progress](#progress)), saved references
(`reference_examples`) and one row per model request (`llm_calls`). The
stores share one asyncpg pool (`db.py`, `CLASSIFIER_MAX_CONCURRENT` + every
model's `max_concurrent` + `DB_POOL_HEADROOM` (8, a `config.py` constant)
connections — `db.pool_max()`; adding registry entries grows it, e.g. the
`qwen3.5-4b` and `qwen3.8-solo` entries took Σ `max_concurrent` from 8 to 11
and the pool by 3, and `qwen3.8-solo`'s rise from 1 to 3 took it to 13).
The database is the only store:
with `CLASSIFIER_DB_HOST` unset, or the database unreachable, the service
refuses to start and says why. `CLASSIFIER_DB_HOST` (`classifier-db`) and the
port are fixed in the compose file, never in `.env`; the credentials are
`CLASSIFIER_DB_USER` / `_PASSWORD` / `_NAME` (all `classifier` — dev defaults,
override the password before exposing `PORT_CLASSIFIER_DB` past the host), and
the DSN is built with `urllib.parse.quote` on user and password, so any
character is safe in them. Files live under `CLASSIFIER_DATA_DIR` (`/data`,
fixed in the compose file) on the `classifier_data` volume. The same database is federated into Trino as
the `postgres_classifier` catalog (read-only `trino_reader` role), so jobs,
references and per-call cost can be queried from Trino and Superset. That
role is created by `ai/classifier/db-init/10-trino-reader.sh` on the first
start of an empty `classifier_db` volume, with
`CLASSIFIER_TRINO_READER_PASSWORD` from `.env` (`openssl rand -hex 32`; empty
skips it with a log line, and only the Trino catalog breaks) — re-run the
script by hand for an existing volume or to rotate the password: edit `.env`,
`make up classifier` (so `classifier-db`'s env has it), `docker exec
classifier-db sh /docker-entrypoint-initdb.d/10-trino-reader.sh`, then `make
up trino` (the coordinator's env). The role is `pg_read_all_data` +
`default_transaction_read_only`, with no `BYPASSRLS` (nothing here uses RLS);
it reads every job result and reference, so treat its password as a real
secret. The script is a `.sh` that must stay safe to SOURCE — the postgres
entrypoint sources an init script that has no exec bit — so no `exit` and no
`set`. Files
stay on the `classifier_data` volume: queued payloads, artifact directories
and reference files. A job's `result` column is `JSON`, not `JSONB` — JSONB
sorts object keys, and `per_criterion_scores` lists criteria in request order.

The jobs table **is** the queue. Inside a job the unit of work is **(criterion,
item)** — one criterion on one page of one document in, one result out (a
`text` criterion with `options.scope: "document"` is one unit per document) —
so there are four limits, the last two process-wide (`common.jobs.limits.ConcurrencyLimit`, an
`asyncio.Semaphore` that is safe across event loops, since every worker runs
in the one process) — and the model-call one is per MODEL:

| Knob | Bounds | Default |
|---|---|---|
| `CLASSIFIER_MAX_CONCURRENT` | jobs at once — worker tasks each atomically claiming the oldest `pending` row | 4 |
| `CLASSIFIER_MAX_UNITS_PER_JOB` | units ONE job evaluates at once — ten criteria on twenty pages is 200 units, this many in flight. A unit waiting on its `depends_on` does not hold a slot. Matched to the default model's `max_concurrent` so a lone job can fill every slot of that model. A slot is held for a whole unit, so a slow model's units can occupy a job's slots while its other units wait | 6 |
| `max_concurrent` (per model, [`models.yaml`](models.yaml)) | requests to THAT model in flight across ALL jobs, every call type — scoring, a fast readout, box ask, refine, verify, select, describe. Each model has its own limit, acquired in `llm/client.py` around the HTTP request itself, so no call path gets around it and a slow model never takes another's slots; a retry takes a fresh slot. Size it to the model: `muse-glimmer` schedules 8 sequences (`--max-num-seqs 8`) and the classifier takes 6, leaving 2 for the LiteLLM chat chains that also use it — their overflow hook spills chat to the next order (eventually Claude) once vLLM's waiting queue stays non-empty, so filling all 8 here would push chat off the local model | muse-glimmer: 6 |
| `CLASSIFIER_OCR_WORKERS` | OCR passes at once (one ONNX inference each, in a worker thread) | 4 |

Phases: `staging` → `pending` → `processing` → `completed` | `failed`, or
`cancelled` from any of the first three
([`POST /jobs/{job_id}/cancel`](#post-jobsjob_idcancel)). `staging` is the
few milliseconds between the row being created and its payload landing on
disk; workers never claim it, and the flip to `pending` happens only from
`staging`, so a cancel that lands mid-submit stays cancelled.

**The end of the line: `CLASSIFIER_QUEUE_LIMIT`** (default `0` = no limit).
Without it every submit is a 202 and a burst waits out the whole backlog
behind it (p95 submit → finish was 739 s against a p50 of 21 s, Nov 2026).
With it set, the limit counts every **open** job — `staging` + `pending` +
`processing`, waiting AND running — and a submit that would make more is
refused with **429** before anything is queued. Counting the running jobs is
what makes it a concurrency knob as well as a cap on the wait:

| Limit vs `CLASSIFIER_MAX_CONCURRENT` | Effect |
|---|---|
| equal | every accepted job starts at once; nothing waits |
| smaller | at most `limit` jobs ever run; the other workers stay idle (startup logs a WARNING) |
| larger | `limit − CLASSIFIER_MAX_CONCURRENT` jobs may wait — the old behaviour with an end to the line |

Both submit endpoints, [`POST /assess`](#post-assess) and
[`POST /references`](#post-references), check twice. First thing in the
handler, before the body is read, a cheap count (`count_open()`): a full
queue answers before any `type: "url"` fetch (up to 120 s each) or SVG image
fetch is done — so a malformed request gets its 429 while the queue is full,
and its 400 on the retry. Then at registration, the authoritative check: the
`staging` row is inserted only if fewer than `limit` jobs are open, counted
and inserted in one transaction behind a Postgres advisory lock
(`common.jobs.postgres.PostgresRegistry.register(max_open=)`), so two
submits racing for the last slot cannot both get it — the slot is taken at
registration, before the payload is written. A reference refused there
leaves no reference row, no job row and no payload.

The 429 is FastAPI's shape, with `Retry-After` in whole seconds:

```
HTTP/1.1 429 Too Many Requests
Retry-After: 14

{"detail": "the classifier queue is full: 32 jobs waiting or running, the CLASSIFIER_QUEUE_LIMIT cap (32). Retry after 14 s."}
```

`Retry-After` is an **estimate**, not a constant — jobs run from ~2 s
(route-policy's) to minutes (a multi-page document), and through
`/v1/classifier` every retry is a metered gateway request: the median run
time (claim → result) of the last 50 completed or failed jobs × the slots
that must free up (`open − limit + 1`: one, unless a restart or a lowered
limit left more open) ÷ the jobs that finish in parallel (`min(limit,
CLASSIFIER_MAX_CONCURRENT)`), rounded up and clamped to 2–60 s; 10 s (the
edge's own 503 value) until a job has finished since startup. The constants
are in `config.py`, not env vars. There is no job id, so a refused caller
has nothing to cancel or delete — it waits `Retry-After` and resubmits.

A job that ends frees its slot at once — completed, failed, or cancelled
([`POST /jobs/{job_id}/cancel`](#post-jobsjob_idcancel)); a
[`DELETE /jobs/{job_id}`](#delete-jobsjob_id) of an unfinished job frees it
too (the row is gone). A running job's runner takes up to
`CANCEL_CHECK_INTERVAL_S` (1 s) to stop after its slot is freed, so with a
limit below `CLASSIFIER_MAX_CONCURRENT` (idle workers waiting) a stopped job
and the one admitted in its place can overlap for up to that second. A
restart requeues the rows it left open and they keep
their slots, so a container that comes back with more open than the limit
(or one whose limit was lowered) answers 429 until they drain — startup
logs that. The edge's `listen classifier` retries connection failures only,
so a 429 passes it untouched, and LiteLLM's pass-through forwards the status,
the body and the header. Route-policy records a 429 as `unavailable` (no
retry inside the cycle — the next message is a new attempt); the in-repo
batch tools (`bin/reference_box_assess.py`, `regions_report.py`) sleep
`Retry-After` and resubmit for up to 10 minutes. **Lower the limit only once
every caller treats a 429 that way** — the Operations Assistant (ZT-526)
included; until then keep it at 32 or more (a limit of 32 would have refused
nothing in a day of production traffic; 24 would have refused 2.4 % of
submits) or 0. `GET /document-kinds` → `limits.queue_limit` shows the live
value (`null` = none).

Job inputs (the document bytes, resolved AT SUBMIT, plus the validated
criteria) are written to `PAYLOAD_DIR` (default `/data/payloads`, on the
`classifier_data` volume) and deleted when the job reaches a terminal phase. On startup the
service requeues any `processing` rows a previous container left behind and
sweeps orphaned payload files, so a restart mid-job re-runs the job rather
than losing it.

**Retention.** `JOB_TTL_HOURS` (24) is enforced: the artifact sweeper deletes a
terminal job's artifact directory **and its row** past the TTL, on startup and
every `CLASSIFIER_ARTIFACT_SWEEP_INTERVAL_S`. A job still `pending` or
`processing` is never swept, however old.

**The model request timeout.** Each model's `timeout_s` (muse-glimmer: 240)
bounds ONE request to it. Responses are not streamed, so it covers the whole
generation — any wait in vLLM's own queue, prefill, all reasoning tokens and
the JSON answer — and a timeout is an HTTP error, which is **not** retried: it
fails that criterion (`status: "error"`), or that box-loop attempt. The wait
for the model's `max_concurrent` slot happens before the request and is not
counted. Raise it if `classifier_llm_call_seconds{outcome="error", model=…}`
shows calls dying at the limit; lowering that model's `max_concurrent`
shortens each call instead. Fetching a `type: "url"` document has its own fixed 120 s timeout.

Metrics: `classifier_jobs_total{type, status}` (`pending` at submit, then
`completed` | `failed` | `cancelled` — a cancel, or a running job deleted),
`classifier_job_queue_depth` (rows in `pending`), `classifier_jobs_open`
(`staging` + `pending` + `processing` — what `CLASSIFIER_QUEUE_LIMIT` counts)
against `classifier_job_queue_limit` (set at start, 0 = none) — snapshots:
the depth is refreshed at each submit, cancel and service start, and
`classifier_jobs_open` at those and at each refusal (a 429), never when a job
is claimed or finishes, so an emptied queue keeps showing the last count (a
submit's counts its own job); a live count of open jobs is the `jobs` table
(§ `GET /jobs`),
`classifier_jobs_rejected_total{type, reason="queue_full"}` (the 429s — a
refused submit never counts as `pending`),
`classifier_jobs_in_flight` (rows being processed), `classifier_llm_calls_total{status, model}`
and `classifier_llm_latency_seconds` (every successful model request,
unlabelled on purpose), plus a per-request breakdown by call **kind** and
**model** (the registry id, a fixed set from `models.yaml`) — `fast` (a
one-token readout, `options.mode: "fast"` and the start of `"adaptive"`),
`escalate` (an adaptive criterion's reasoned scoring call on the escalation
model — measured like `score`), `score` (a
scoring call, reference-guided ones included), `ask` / `refine` / `verify`
(the box loop), `fast_ask` / `fast_refine` / `fast_verify` (the box loop under
`options.boxes.mode: "fast"`), `select` (`references: "auto"`), `describe` (a
reference's description), `other`:

| Metric | What |
|---|---|
| `classifier_llm_call_seconds{kind, outcome, model}` | histogram of each HTTP request's duration (`outcome`: `ok` \| `error`); a parse retry is a second observation |
| `classifier_llm_prompt_tokens_total{kind, model}` | `usage.prompt_tokens` |
| `classifier_llm_cached_prompt_tokens_total{kind, model}` | `usage.prompt_tokens_details.cached_tokens` — prompt tokens vLLM's prefix cache served. Zero unless `muse-glimmer` runs `--enable-prompt-tokens-details` |
| `classifier_llm_completion_tokens_total{kind, model}` | `usage.completion_tokens` (reasoning included) |
| `classifier_llm_reasoning_tokens_total{kind, model}` | `usage.completion_tokens_details.reasoning_tokens` (reported because the server runs a reasoning parser) |
| `classifier_readout_incomplete_total{model, kind, reason}` | One-token readouts that answered but were not believed — each failing its unit in mode `fast`, escalating it in mode `adaptive`; a box-loop verify readout (kind `fast_verify`) rejects its attempt: `reason` `coverage` (under `fast.min_coverage` of the answer position's probability on the labels, or no logprobs in the response) or `cap` (the probability cap, `fast.max_unseen_mass`) — [§ Fast mode](#fast-mode--a-one-token-readout) |
| `classifier_llm_bbox_attempts_total{outcome, mode}` | Box-loop attempts by `outcome` (`accepted` \| `rejected_invalid` \| `rejected_verify` \| `exhausted`) and `mode` (`reasoned` \| `fast` — the attempt's `options.boxes.mode`; a Prometheus label, not the request field) — [§ The LLM enforcement loop](#the-llm-enforcement-loop) |
| `classifier_escalations_total{model, why, outcome}` | Adaptive units whose readout escalated: `model` the escalation model's registry id, `why` `confidence` (under the threshold) \| `incomplete` \| `cap`, `outcome` `ok` (the reasoned answer is the result) \| `failed` (a complete readout's answer stood; after an unreadable one the unit errored). The escalation rate is this over the adaptive units' readouts (kind `fast` counts the fast criteria's readouts too) — [§ Adaptive mode](#adaptive-mode--escalate-when-unsure) |

The kind is derived from the label each call site already passes (`fast/…`,
`escalate/…`, `score/…`, `bbox/…`, `refine/…`, `verify/…`, `bbox_fast/…`,
`refine_fast/…`, `refine_marks_fast/…`, `verify_fast/…`,
`verify_partial_fast/…`, `reference/select…`, `reference/describe`), never
from a criterion name, so the label set stays small — and a fast box-loop
prefix is its own first segment, so a reasoned criterion NAMED `fast/x` never
reads as a fast call. Every request also writes one INFO log line — `llm call job=<id>
model=muse-glimmer kind=score label=score/<name> attempt=1 12.34s prompt=… cached=… completion=…
reasoning=…` — so one slow job can be read call by call, and one row in the
`llm_calls` table, which outlives the log (see [§ Model usage](#model-usage)). Prefill vs reasoning vs retries:
`rate(classifier_llm_cached_prompt_tokens_total) /
rate(classifier_llm_prompt_tokens_total)` is the cache hit share,
`rate(…reasoning_tokens_total) / rate(…completion_tokens_total)` the share of
generation spent thinking, and `classifier_llm_call_seconds_count` against
`classifier_llm_calls_total{status="success"}` the retry overhead. vLLM's own
`vllm:prefix_cache_queries` / `vllm:prefix_cache_hits` counters (tokens) give
the server-wide hit rate across chat traffic too.

### Progress

Every job runs under a progress **gauge** (`common.jobs.progress.ProgressGauge`,
wired in `jobs/queue.py`). The job is cut into stages, each worth a share of
100, and moves through them at checkpoints:

```
percent = Σ weight of the completed stages  +  weight × index / length   (the running stage)
```

| Job type | Stages (weight) |
|---|---|
| `assess` | `load` "Loading documents" (10) → `units` "Evaluating criteria" (85) → `artifacts` "Writing artifacts" (5) |
| `reference` | `load` (5) → `units` (70) → `artifacts` (5) → `finalize` "Building reference" (20) |

- **`load`** — one step per document, credited as each finishes loading (in its worker thread).
- **`units`** — one step per (criterion, item) unit, except an `llm` criterion
  with `options.boxes`, which is **two**: scored, then located. The scoring
  call's checkpoint (`"<name>: scored"`) is the first; the unit finishing is
  the second — whether the box loop ran, was short-circuited by a low score,
  or the page had no image. A unit skipped by its `depends_on` gate, or one
  that errored, still counts in full, so the stage always reaches its length.
  A `text` criterion with `scope: "document"` is one step per document.
- **`artifacts`** — entered when the job starts writing its artifact directory.
- **`finalize`** (reference jobs) — two steps: the page description, then the
  reference files. A reference whose criteria were all supplied runs no units;
  entering `finalize` completes `units` and `artifacts` on the way.

`percent` never decreases, and stays below 100 until the job has actually
finished — `100` means done, not "the last counter filled up".

**The snapshot** is stored on the job row as `metadata.progress`, so
`GET /jobs/{job_id}` shows it with no extra call:

```json
{
  "state": "running", "percent": 59.6,
  "stage": "units", "stage_title": "Evaluating criteria",
  "label": "has a roof: scored", "index": 7, "length": 12,
  "attempt": 1, "seq": 19, "updated_at": "2026-10-09T15:00:04.511204+00:00",
  "stages": [{"name": "load", "title": "Loading documents", "weight": 10.0, "index": 1, "length": 1},
             {"name": "units", "title": "Evaluating criteria", "weight": 85.0, "index": 7, "length": 12},
             {"name": "artifacts", "title": "Writing artifacts", "weight": 5.0, "index": 0, "length": 0}]
}
```

| `state` | When |
|---|---|
| `queued` | Written at submit (attempt 0, 0%), and again for a job a restart sent back to the queue |
| `running` | A worker is on it |
| `done` | Finished — `percent` is 100. Written before the job's `phase` turns `completed` |
| `failed` | The job itself failed; `label` is `failed: <error>` and `percent` stays where it stopped. Written before `phase` turns `failed` |
| `cancelled` | Stopped by [`POST /jobs/{job_id}/cancel`](#post-jobsjob_idcancel); `percent`, `stage` and the counters stay where it stopped. Written AFTER `phase` turns `cancelled` — once the runner has stopped, within about a second |

`index` / `length` are the running stage's; `label` is the last checkpoint's
(`"<criterion> · item <n>"` when a unit finishes). The snapshot is written at
most once per `CLASSIFIER_PROGRESS_FLUSH_INTERVAL_S` (default 1 s, floor
0.2), only when something moved, in one transaction with the history rows —
so a poll can be up to a second behind. The terminal `done` / `failed` is
always written, before the job's result. `cancelled` is the one state the
gauge never writes: a cancel stops it without a final flush (checkpoints
since its last flush are lost), and the cancel's cleanup then writes
`cancelled` on top of the last snapshot stored — for a job cancelled in its
first second, or before it ran, that is attempt 0's `queued` one.

**Attempts.** A job interrupted by a restart is requeued and run again from
the start; each run is a new **attempt** (1, 2, …) with its own history, and
attempt 0 holds the one `queued` event written at submit. The snapshot always
describes the latest.

**History.** Every checkpoint is also one row of `job_progress` in
classifier-db (`job_id, attempt, seq, at, stage, label, idx, length, percent,
state`), served page by page at
[`GET /jobs/{job_id}/progress`](#get-jobsjob_idprogress) and readable from
Trino as `postgres_classifier.public.job_progress`. Its `job_id` is a foreign
key to `jobs` **`ON DELETE CASCADE`**: `DELETE /jobs/{job_id}` and the TTL
sweeper take a job's history with its row — unlike `llm_calls`, which outlives
the job on purpose.

Every checkpoint also writes one log line, `[progress 59%] units 7/12: has a
roof: scored`, so `docker logs classifier` shows a job's progress too.
Progress never fails a job: a database error while writing it is logged
(once per streak) and the job carries on.

### Deploying this version

**Recreate `muse-glimmer` FIRST, with `--limit-mm-per-prompt '{"image": 3}'`.**
A reference-guided scoring call sends up to three images, and a vLLM started
without the flag rejects every one of them (each guided unit then errors).
`make up vllm muse-glimmer`, then check its startup log for an OOM or a lower
`Maximum concurrency` — if either, drop `--gpu-memory-utilization` to `0.85`
([VLLM.md § Muse Glimmer 30B](../vllm/VLLM.md#muse-glimmer-30b--tensor-parallel--dflash-speculative-decoding))
— and send one three-image chat completion to it directly. Only then recreate
the classifier. **The `muse-glimmer` entry's `max_images_per_prompt` in
`models.yaml` must match the flag**: 3 with `{"image": 3}`; 2 sends one example
per call; 1 (or a vLLM without the flag) disables references on that model —
`/assess` refuses them at submit. The LiteLLM
pass-through needs `PATCH` for `PATCH /references/{id}` (`make up litellm`).
The new tables and directories are created at startup; nothing to migrate.

**The model registry (`models.yaml`).** This version replaces the
`VISION_LLM_*` / `CLASSIFIER_MAX_LLM_CALLS` / `CLASSIFIER_HTTP_TIMEOUT_S` /
`CLASSIFIER_REASONING_STRENGTH` / … env vars with
[`models.yaml`](models.yaml) (see [§ Models](#models)) — remove them from the
box's `.env` (none is read). `make build
classifier && make up classifier` (the compose file gains the read-only
bind mount), then check `GET /models`. Muse Glimmer's reasoning now rides as
`chat_template_kwargs` instead of a system-prompt line; same `low` depth. The
`llm_calls` table gains `model_id` at startup (`ALTER TABLE … ADD COLUMN IF
NOT EXISTS`); older rows keep `NULL` there. A payload queued by the previous
container runs unchanged on the default model.

**Concurrency 4 → 6: recreate `muse-glimmer` before the classifier.** The
classifier's `muse-glimmer` `max_concurrent` (models.yaml) /
`CLASSIFIER_MAX_UNITS_PER_JOB` defaults are now 6, sized for `muse-glimmer` running `--max-num-seqs 8` (and
`--enable-prompt-tokens-details`, which fills the cached-token metric). A
classifier sending 6 calls at a vLLM still admitting 4 keeps vLLM's waiting
queue non-empty, which makes LiteLLM's overflow hook spill chat traffic off
`muse-glimmer` — so `make up vllm muse-glimmer` first, confirm the startup log
still reports `Maximum concurrency for 262144 tokens per request: 4.21x` (or
close), then recreate the classifier.

**Drain the queue before recreating the container.** Payloads became
`schema: 3` (a list of documents, each with its kind and page count — `schema: 4`
since the answers and units build, below); a
payload queued by an older container — a `schema: 2` single-document assess,
an older shape, or any `compare` / `locate` job — is refused by the new runner
with a message naming why, and the job fails rather than half-running. Wait
for `classifier_job_queue_depth` to reach 0 (or `GET /jobs?phase=pending` to
come back empty) before `up -d --force-recreate`. (That check predates today's: `GET /jobs` ignores `?phase=` and the depth gauge is a snapshot — count open jobs in the `jobs` table, [§ `GET /jobs`](#get-jobs).)

**Rename in `.env`.** `CLASSIFIER_MAX_CRITERIA_PER_JOB` is now
`CLASSIFIER_MAX_UNITS_PER_JOB` (default since raised from 2 to 4, then 6) — the old name is not read
any more. `CLASSIFIER_MAX_ITEMS` (20) is new, and
`CLASSIFIER_ARTIFACT_MAX_BYTES` is now a per-item allowance.

**Criterion `key`** ([§ matching order](#how-a-criterion-finds-its-examples--the-matching-order))
is code only: no env var, no `models.yaml` edit, no queue drain — `key` is
optional, and a criterion without one is matched by name. `make build classifier &&
make up classifier`; `GET /criterion-types` → `shared_fields.key` confirms the
new build is live.

**The box loop's per-criterion options** (`refine`, `verify_partial`,
`verify_min_span`, `reference.boxes`, `reference.text` — since moved into
`options.boxes` / `options.reference.boxes` by ZT-603 phase 4, below;
[§ The box loop's options](#the-box-loops-options--per-criterion)) were code
only too: the `CLASSIFIER_LLM_BBOX_REFINE_MODE` / `_VERIFY_PARTIAL` /
`_VERIFY_MIN_SPAN` and `CLASSIFIER_REFERENCE_BOX_*` env vars keep their
names and their (off) defaults and become the service defaults; no drain —
a queued payload or stored reference without the keys runs as before.
**Deploy the classifier BEFORE any caller sends the options** (the
Operations Assistant, ZT-526): an older container refuses them as unknown
keys, a 400 on every request. `GET /criterion-types` → `box_loop` confirms
the build. Results change only in what `options_used` / `GET
/criterion-types` show (the new keys at their defaults) and in
`request.criteria` (the new keys, `null` when unset).

**The queue limit** (`CLASSIFIER_QUEUE_LIMIT`,
[§ Concurrency and durability](#concurrency-and-durability)) defaults to 0 —
no limit — in the code, the compose file and `.env.example`, so deploying
the code changes nothing. To turn it on, add `CLASSIFIER_QUEUE_LIMIT=32` to
the box's `.env` and `make up classifier` (a recreate: the edge answers
`503` + `Retry-After` for a few seconds, and startup requeues open jobs,
which count against the limit). No schema change, no drain. The shared
`common.jobs` change (`register(max_open=)`, `count_open()`) ships inside the
classifier image; the sandbox and the interceptor need no redeploy.
`make up route-policy` in either order (it records a 429 as `unavailable`).
Check `GET /document-kinds` → `limits.queue_limit` (32), then chart
`classifier_jobs_open` against `classifier_job_queue_limit` and
`classifier_jobs_rejected_total`. To see the 429 end to end, in a quiet
window set the limit to 1, submit twice with `curl -i` both on `:8005` and on
`https://api.zeoenergy.com/v1/classifier/assess` — both should show `429`
and `Retry-After` (LiteLLM forwards the header) — then put 32 back. Lower it
below 32 only once the Operations Assistant (ZT-526) waits `Retry-After` and
resubmits on a 429.

**Fast mode** (`options.mode`, ZT-603 phase 1 —
[§ Fast mode](#fast-mode--a-one-token-readout)) changes `models.yaml`
(`qwen3.8-solo` becomes a vision entry with 3 images, `max_concurrent` 1 → 3
and a `fast` block; `qwen3.5-4b` gains a `fast` block) and the
`qwen3.8-solo` vLLM service (`--max-logprobs 64`). **Recreate `qwen3.8-solo`
FIRST**: `make up vllm qwen3.8-solo` (a recreate — chat on it pauses while it
restarts; the chains move to their next order meanwhile). Until it runs with
the flag, every fast readout on it is refused ("the server refused
top_logprobs 64"). Then `make build classifier && make up classifier`. No env
var, no payload-schema bump, no drain: `options.mode` is optional, so a
payload or stored reference without it runs as before. The pool grows by 2
(Σ `max_concurrent` 11 → 13). **Deploy the classifier BEFORE any caller sends
`options.mode`** — an older container refuses it as an unknown key, a 400 on
every such request. `GET /criterion-types` → `mode` confirms the build, and
`GET /models` → `supports.fast` lists where it may run. On every entry whose
`models.yaml` block did not change otherwise (`muse-glimmer`, `qwen2.5-vl`,
`qwen3.5-4b`, and `qwen3.8-solo` on a document with no page image), a
criterion without `options.mode` is answered and reported exactly as before
(the reasoned prompts and bodies are pinned by hash); results change only in
`request.criteria`, whose `options` gain `mode` (`null` when unset), and in
what `GET /models` / `GET /criterion-types` show. **`qwen3.8-solo` is a vision
entry now**, so reasoned criteria on it change on purpose: on a page with an
image they are sent the image (the vision prompt — "as an image and as
extracted text" — and `detail.image_sent: true`, where it was the text-only
prompt and `false`), and `boxes: true` and references on it are accepted
rather than refused at submit.

**Adaptive mode** (`options.mode: "adaptive"`, ZT-603 phase 2 —
[§ Adaptive mode](#adaptive-mode--escalate-when-unsure)) adds ONE env var,
`CLASSIFIER_ESCALATION_MODEL` (empty = the registry default, `muse-glimmer`),
and `fast.escalate_below` in `models.yaml` (set on neither fast entry yet, so
80). The compose file gains `- CLASSIFIER_ESCALATION_MODEL=${CLASSIFIER_ESCALATION_MODEL:-}`:
add `CLASSIFIER_ESCALATION_MODEL=` (empty, or an entry id) to the box's
`.env`, then `make build classifier && make up classifier`. An id that names
no entry stops startup (the reason is in `docker logs classifier`); an
unavailable one logs a WARNING and adaptive is refused until it is fixed. No
payload-schema bump, no drain: `options.escalate_below` is optional, so a
payload or stored reference without it runs as before. **Deploy the
classifier BEFORE any caller sends `mode: "adaptive"` or `escalate_below`** —
an older container refuses both (an unknown mode, an unknown key).
`GET /criterion-types` → `mode.adaptive` confirms the build, and `GET /models`
→ `escalation` shows where adaptive escalates. A criterion without `mode:
"adaptive"` is answered and reported exactly as before (the prompts and
bodies are pinned by hash, and the env var changes no body); results change
only in `request.criteria`, whose `options` gain `escalate_below` (`null`
when unset), and in what `GET /models` (`escalation`, `fast.escalate_below`)
and `GET /criterion-types` (`mode`) show. Rolling BACK to an older container
needs a drained queue: it refuses the `escalate_below` key every queued
`llm` criterion now carries — and every reference created since stores it
in its criteria (see the answers' rollback below).

**Answers and units** (`options.answer`, ZT-603 phases 3 and 3b —
[§ Answers](#answers--optionsanswer),
[§ Units and distributions](#units-and-distributions--detailunit)) reach the
box together (it runs a build from before both). The code is baked into the
image and the classifier's pydantic floor is 2.11 (`serialize_by_alias`), so
`make build classifier && make up classifier` (a recreate). Before it:

* **The box's `.env`.** Add `CLASSIFIER_ANSWER_MAX_LABELS=200` (or leave it
  out for the default; the compose file passes
  `- CLASSIFIER_ANSWER_MAX_LABELS=${CLASSIFIER_ANSWER_MAX_LABELS:-200}`).
  Rename `CLASSIFIER_TEXT_MIN_COUNT_CAP` to `CLASSIFIER_HITS_CAP` if it is set
  — the old name is not read, and the compose file passes only the new one,
  so the container never sees the old name and **nothing warns**: check the
  box `.env` by hand. The new one bounds a hits `pass.min` / `up_to` on text
  and llm criteria (default 1000).
* **The queue.** Payloads are now `schema: 4`. Every job still queued (or
  retried) when the new container starts fails as a stale payload ("this
  job's payload has schema 3, … resubmit the request") — without the bump, every queued job
  with a text criterion would fail on the `min_count` its stored criteria
  carry, which its caller never sent. Deploy with the queue empty or near it
  (`classifier_job_queue_depth`, `GET /jobs?phase=pending`), and tell the
  Operations Assistant owner that a stale job must be resubmitted. (That check predates today's: `GET /jobs` ignores `?phase=` and the depth gauge is a snapshot — count open jobs in the `jobs` table, [§ `GET /jobs`](#get-jobs).)
* **`from_job`** on a job retained from the older build with a text criterion
  answers 409 (its stored criteria carry `min_count`) until the job's 24 h TTL
  sweeps it: send `criteria` explicitly.
* **`models.yaml`**: `qwen3.8-solo` carries `fast.prefill: {}` (the number
  path, [§ Models](#models); the box probe passed on 2026-11-17), so every fast
  hits count on it writes the number out; `qwen3.5-4b` has none and reads one
  digit (0-9, "9 or more"). An entry gets `fast.prefill` only after the box
  probe passed for it, then `docker restart classifier`.
* **Route-policy** needs nothing: it sends presence llm criteria under the
  default any / all, unguided, so every score it reads is still a JSON
  integer, and it reads only `id` / `host` / availability from `GET /models`.

**Confirm:** `GET /answer-types` lists `types.hits` and
`types.label.kinds`; `GET /criterion-types` → `answer.types.text` is
`["hits", "rating"]`; `GET /models` shows the nested `fast.escalate_below`
and `fast.prefill`. **Deploy the classifier BEFORE any caller sends
`options.answer`** — an older container refuses it as an unknown key.

**What changes for callers** (tell the Operations Assistant owner):

* `overall_score` is unrounded and band-normalised
  ([§ Scores per item, and overall](#scores-per-item-and-overall)) — about
  half of complete assessments change it, and the overall verdict moves for
  about 3.5-5%, mostly down (PASS → MARGINAL, MARGINAL → FAIL: unrounding);
  the `cv` clamp below can move it UP — a PASS exposure or sharpness scored
  under 7 now adds a 7 (none moved up in the measured week, but nothing
  rules it out). A mean's `score` is a decimal too (6.6667, not 7), and every
  mean's reason prints its exact mean with no fixed two decimals ("= 10.",
  "= 8.5.", where it read "= 10.00.", "= 8.50."). The
  `weighted_score_breakdown`'s numbers are written as integers when
  integral (`contribution` 10, `total_weight` 20 — beside a caller's `weight`
  echoed as sent, 1.0).
* Every result's `detail` gains `unit`, every aggregate block `units`;
  `options_used` gains `answer` on every llm and text criterion;
  `request.criteria` echoes `"answer": null` on each one that sends none; the
  text match record's `min_count` is `pass_min`, and a text miss's reason
  ends "(contains match, min 1)."; `options.min_count` is a 400.
* A `cv` score that contradicted its verdict moves into the verdict's band
  (no cv UNIT verdict moves) — so a `cv` `mean` aggregate can change verdict
  (a clamped 5 → 7 lifts it, a clamped 9 → 6 lowers it), an `any` / `worst`
  / `all` can keep a different member where the clamp made two scores equal
  (its detail, measurements and reason with it), and the overall score moves
  (above); a guided `combine: mean` is unrounded; text explicit aggregates
  combine hits ([§ Aggregation](#aggregation--optionsaggregate)).
* A criterion that sends no `options.answer` is otherwise answered as
  before: the rating and label prompts and bodies are pinned by hash, and
  unguided llm, cv, detector and text hits units keep their integer scores.
  A caller that caches results by their bytes keeps the old ones beside the
  new.

**Rolling BACK** needs the queue empty (or its jobs resubmitted): the older
runner reads only `schema: 3` payloads. A reference created on this build
stores each criterion as validated, `options.answer` included, and an older
container cannot inherit it — a `POST /assess` that names it and sends no
`criteria` fails with a 500; send `criteria` explicitly, or re-create the
reference on the old build. `from_job` on a job made by this build answers
409 on the older one until the TTL sweeps it.

**Box loop object and fast mode** (`options.boxes` as an object,
`options.boxes.mode: "fast"`, guidance only with `options.reference` — ZT-603
phase 4; [§ The box loop's options](#the-box-loops-options--per-criterion),
[§ The LLM enforcement loop](#the-llm-enforcement-loop),
[§ References](#references)). No vLLM change and no `models.yaml` value
change (the probe settled that `json_object` works with reasoning off, so
there is no `fast.json_mode` knob). Before `make build classifier && make up
classifier` (a recreate — the code is baked into the image):

* **Drain the queue first.** Payloads are now `schema: 5`: every llm
  criterion's dump changed shape (`boxes` an object or null, no top-level loop
  keys, `reference.text` / `.position` / `.min_iou` inside `reference.boxes`,
  no `reference.use`). Pause the Operations Assistant during the restart, let
  queued and running jobs finish (`classifier_job_queue_depth`, `GET
  /jobs?phase=pending`), then recreate. A `schema: 4` job left in the queue
  fails with "stale payload — resubmit". (That check predates today's: `GET /jobs` ignores `?phase=` and the depth gauge is a snapshot — count open jobs in the `jobs` table, [§ `GET /jobs`](#get-jobs).)
* **The box's `.env`.** Add `CLASSIFIER_LLM_BBOX_FAST_MARKS_MAX_TOKENS=24` with
  its comment (optional — the compose default is 24 — but keep the box `.env`
  in step with `.env.example`), and reword the comments that changed: the
  block's opening comment (`options.boxes` true or an object; a criterion
  that reached its PASS line gets a box), the
  `CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS` cost (at most 4 calls per attempt, 5 with
  `boxes.mode` fast and `verify_partial`), `CLASSIFIER_LLM_BBOX_VERIFY_PARTIAL`
  (no extra call in reasoned mode; one yes / no readout per read verify under
  `boxes.mode` fast), and every comment naming `options.refine`,
  `options.verify_partial`, `options.verify_min_span`, `options.max_attempts`,
  `options.reference.text` / `.position` / `.min_iou` (now `options.boxes.*`
  and `options.reference.boxes.*`). The `CLASSIFIER_LLM_BBOX_MARKS_MAX=80`
  override stays.
* **The 2 stored references break** (both `ready`, created 2026-11-05): their
  criteria inputs are full dumps holding `max_attempts: null` (all three) and
  `refine` / `verify_partial` / `verify_min_span: null` (two) — keys that moved
  into `options.boxes` — so inheriting one (a request with `references` and no
  `criteria`) is a 500, and `PATCH` a 409 ("does not validate … save a new
  reference"). A request that sends its own `criteria` still matches them.
  Delete them (`DELETE /references/{id}`) and re-create new ones on this build.
* **Confirm:** `GET /criterion-types` → `box_loop.mode.fast_models` is
  `["qwen3.8-solo"]` and `box_loop.fast_marks_max_tokens` is 24; an `/assess`
  with `"boxes": {"mode": "fast"}` on `muse-glimmer` answers the 400 naming
  the missing `fast` block; one with `"refine": "marks"` at the top of
  `options` answers the plain unknown-key 400 (*criteria.0: options.refine:
  Extra inputs are not permitted*); the Operations Assistant's `boxes: true` criterion still locates, with
  `options_used.boxes.mode` `"reasoned"`.
* **Route-policy** needs nothing: it sends no loop setting and lists no
  references.

**What changes for callers** (tell the Operations Assistant owner): its
`boxes: true` keeps working, and it sends none of the moved keys and no hint
quality with boxes. **Deploy the classifier before any caller sends an
object `boxes`** — an older build answers 400. Then:

* `options.boxes` takes an object (the loop's own settings inside it, its
  reference settings in `options.reference.boxes`; `true` still works); a
  setting at its old path is the plain unknown-key 400 (below); hint `quality`
  with `boxes` is a 400.
* `options_used.boxes` is the full resolved object (or null), and
  `result.request.criteria[].options.boxes` echoes the validated object
  (`true` comes back as `{mode: null, …}`).
* A request that lists `references` now guides only the criteria with
  `options.reference`; one with none is a 400 (`references` with no guided
  criterion); `options.reference.use` is an unknown-key 400. `result.references.criteria[*]`
  (and `references.json`'s `summary.criteria[*]`) no longer carry `use`; their
  `position` is `options.reference.boxes.position`. Known callers listing
  references: none in the last 14 days.
* New `llm_calls.kind` values (`fast_ask`, `fast_refine`, `fast_verify`)
  appear only for `boxes.mode: "fast"` criteria;
  `classifier_llm_bbox_attempts_total` gains a `mode` label (queries summing
  by `outcome` keep working); `classifier_readout_incomplete_total` gains
  `kind="fast_verify"`.
* The closed `box_attempt` schema gains `mode`, `verify_readout`,
  `verify_partial_readout`, `verify_error`, `verify_partial_error` and
  `marks_tokens` (and, with ZT-603 phase 7b, `verify_calibration`) — a
  consumer validating with the old schema fails on fast attempts only.
* **Do not send `boxes.mode: "fast"`** before the gate
  ([§ The LLM enforcement loop](#the-llm-enforcement-loop), "Measured —
  boxes.mode fast") recommends it.
* **No named 400 for a removed name.** A key the request model does not have
  is pydantic's plain unknown-key 400 (*criteria.0: options.refine: Extra
  inputs are not permitted*), never a sentence naming where it went: the box
  loop's settings at their old paths (`options.max_attempts` / `.refine` /
  `.verify_partial` / `.verify_min_span`, `options.reference.text` /
  `.position` / `.min_iou`), `options.reference.use`, `min_count` (in
  `options` or at a criterion's top level) and a top-level `hint` /
  `pattern` / `match` / `case_sensitive` / `fuzzy_threshold`. A `cv`
  criterion's `options.reference.boxes` is still refused by name (its llm
  fallback never runs the box loop).
* **Multipart takes `file` only** (`POST /assess`, `POST /references`): a
  part named `image` is an unknown form field, a 400.
* **`from_job`** on a job whose result records no `request` is a 409 (*the
  result of job '…' records no request (result.request.criteria), so
  from_job cannot read its criteria; …*) — its criteria are never rebuilt
  from `options_used`.
* **A queued job of a type this build does not run** fails with *job type
  '…' is not one this classifier runs (assess, reference); resubmit the
  request*.
* **`CLASSIFIER_TEXT_MIN_COUNT_CAP`** draws no startup warning any more —
  only `CLASSIFIER_HITS_CAP` is read; check the box `.env` by hand. Nor do the
  env vars `models.yaml` replaced (`VISION_LLM_*`, `CLASSIFIER_MAX_LLM_CALLS`,
  …): startup does not name them; none is read.
* **The multipart form fields `ocr`, `regions` and `llm_boxes`** are plain
  unknown form fields (*Unknown form field(s) […]*), not named with where
  each went.
* **A scoring answer must be the flat object the prompt asks for**
  (`{"score", "verdict", "confidence", "reason"}`): a model answer in the
  multi-criterion `{"assessment": {"per_criterion_scores": …}}` shape is a
  parse failure, retried like any other.
* **A stale payload's message** is *this job's payload has schema N, and this
  classifier runs schema 5; resubmit the request* (a reference job's names
  its type too).

Callers sending a removed name now get plain 400s. The Operations Assistant
is unaffected: it sends `file`, and none of the removed keys.

**Rolling BACK** (revert on the box checkout, then `make build classifier &&
make up classifier`): queued phase-4 jobs fail on the older runner (schema 5
≠ 4: "stale payload — resubmit"), so roll back with the queue empty;
`from_job` on a phase-4 job answers 409 there until the 24 h TTL (its stored
`request.criteria` carry the object shape); a reference created on this
build stores the object shape, which the older build cannot inherit (a 500 —
send `criteria`, or re-create the reference); stored results keep the
phase-4 shapes until the TTL sweeps them.

**The position check is removed** (`options.reference.boxes.position` /
`.min_iou`; [§ References](#references)). A reference's regions are
EXAMPLES the model is shown — composites, crops, captions — and never a
place a candidate's box is compared with: two documents' layouts differ. No
vLLM change, no `models.yaml` change. Before `make build classifier && make
up classifier` (a recreate):

* **Drain the queue first.** Payloads are now `schema: 6`: a `schema: 5`
  dump of every `options.reference.boxes` object carries `position` and
  `min_iou`, which this build refuses, so a job left in the queue fails with
  *this job's payload has schema 5, and this classifier runs schema 6;
  resubmit the request*. Wait for `classifier_job_queue_depth` to reach 0
  (`GET /jobs?phase=pending` empty), then recreate. (That check predates today's: `GET /jobs` ignores `?phase=` and the depth gauge is a snapshot — count open jobs in the `jobs` table, [§ `GET /jobs`](#get-jobs).)
* **The box's `.env`.** Remove `CLASSIFIER_REFERENCE_POSITION_MIN_IOU`,
  `CLASSIFIER_REFERENCE_POSITION_MAX_OFFSET` and
  `CLASSIFIER_REFERENCE_POSITION_CAP` with their comment block, and reword the
  `CLASSIFIER_REFERENCE_BOX_ASK` comment (the ask sees composites) — as
  `.env.example`. Nothing reads them, and the compose file no longer passes
  them.
* **The guided ask always sees composites.** A criterion that sent
  `position: "check"` with the ask step on was shown the examples' region
  crops in its ask; every guided ask is now shown the composites. No other
  prompt changes (the reasoned box prompts are pinned by hash).
* **What changes for callers:** `options.reference.boxes.position` /
  `.min_iou` are pydantic's plain unknown-key 400 (*criteria.0:
  options.reference.boxes.position: Extra inputs are not permitted*), never a
  named one; no score is capped by a box's position any more;
  `options_used.reference.boxes` is
  `{ask, refine, verify, text}`; `detail.reference` drops `position`;
  `result.references.criteria[*]` (and `references.json`'s
  `summary.criteria[*]`) drop `position`; `localization.references[]` drops
  `ask_images` (the ask is shown composites whenever `ask` is `true`);
  `GET /criterion-types` drops `reference.position`, the
  `box_loop.options` lines `reference.boxes.position` / `.min_iou` and
  `box_loop.service_defaults.reference.boxes.min_iou`; the 400 for
  `position: "check"` against a whole-page example is gone. No known caller
  sends `position`: the Operations Assistant sent none in the last 14 days,
  and route-policy lists no references.
* **Rolling BACK** needs the queue empty too (the older runner refuses
  `schema: 6` as stale).

**Debias and the calibrations' tools** (ZT-603 phase 5 — `options.answer.debias`,
`fast.calibration.verify`, `bin/confidence_calibration.py --answer`,
`bin/grounding_experiment.py --fit-verify`). No payload schema change
(`debias` is a new optional key: an older payload resolves it `false`), no
vLLM change, no env var. `make build classifier && make up classifier`; with
nothing set in `models.yaml` every prompt, body and result is what it was,
except:

* **`options_used.answer`** of every label yesno / choice criterion gains
  `"debias": false` (the resolved form; part of the identity — equal when
  unset, and references never hold label answers).
* **`GET /models`** → `fast.calibrated` gains `verify` (`qwen3.8-solo`:
  `label.yesno` and `verify` true, below); **`GET /answer-types`**
  lists `debias` (`accepts`, `answer_schema`, `allows.debias`); every label
  yesno / choice refusal's accepted-schema sentence names `debias?`.
* **New** (opt-in): `debias: true` (a 400 on a reasoned criterion, a levels /
  rating / hits answer); its second readout's call label
  `fast_reversed/<name>` (kind `fast`); `detail.answer.orders`.
* **The fitted values** (`qwen3.8-solo`, 2026-11-30, in this
  `models.yaml` — a later re-fit is a `models.yaml` edit and `docker restart
  classifier`): `fast.calibration.label.yesno` (Platt) with
  `escalate_below.label.yesno` 80 (the default, now written out) make its yes
  / no fast answers report calibrated probabilities
  (`detail.answer.calibrated: true`) and adaptive escalate under 80 of that
  calibrated confidence — a debiased answer stays the mean of its two raw
  readouts, never calibrated ([§ Answers](#answers--optionsanswer),
  *Debias*); `fast.calibration.verify` makes a fast box loop accept by the
  calibrated verify (`verify_readout.calibrated`) — its holdout accepts /
  rejects were unchanged, so the box-mode gate's fast arms were not re-run
  (the user's call). Then (2026-12-01) `fast.calibration.label.choice` (a
  temperature) with `escalate_below.label.choice` 75 do the same for its
  choice fast answers.

**`score: false` only leaves the overall verdict** (ZT-603, before phase 7 —
[§ Left out of the overall](#left-out-of-the-overall--score-false),
[§ The verdict](#the-verdict--pass-and-what-score-false-leaves-alone)). Code
only: no env var, no `models.yaml` change, no vLLM change and no
payload-schema bump — the request shape is unchanged, so a queued job runs
under the new rules and nothing needs draining. `make build classifier &&
make up classifier` (a recreate). A criterion's `score` now means ONE thing,
whether it counts toward the overall weighted score and verdict; whether it
has a verdict of its own is its answer's — a rating, a hits count and a
yesno always; a label choice / levels only with `pass.labels`. Breaking
changes (tell the Operations Assistant owner: if it sends `score: false`, it
now receives filled values where it got `null`s):

* **A `score: false` result is complete.** Its `score`, `verdict`,
  `confidence`, `detail.unit` (a rating's too), an llm criterion's
  `detail.value` and `detail.confidence` block, and adaptive's
  `escalation.signal` and `escalation.fast` score / verdict / confidence
  are reported instead of `null`; a readout that stood keeps its band /
  P(pass) / P(count >= min) probabilities in its `reason`;
  `options_used.answer.pass` is the resolved block (was `null`); its
  aggregates take the judged shapes (a `mean` keeps the stable keys, `from`
  `null`, where it kept its first member whole). The overall still excludes
  it. The one answer without a verdict — a label choice / levels without
  `pass.labels` — keeps `score`, `verdict` and `detail.unit.bands` `null`,
  and now reports its label's probability as `confidence` (was `null`).
* **A rating / hits / yesno `pass` block with `score: false` is accepted**
  (was the 400 *score: false reports without judging; drop pass*).
* **A fast llm count is read in full, or up to `up_to`** — never cut at
  `pass.min` — so a judged count's readout resolves past `pass.min` (more
  `resolve/<name>#<k>` continuation readouts on a model with
  `fast.prefill`). On a model without `fast.prefill` (`qwen3.5-4b`) a fast
  or adaptive count needs an `up_to` of 9 or less (was: a judged `pass.min`
  of 9 or less with no `mean` level); without one it is the reworded
  `HITS_NEEDS_PREFILL` 400.
* **`up_to` is accepted on a judged count** (was a 400); an `up_to` under
  `pass.min`, or beside a `mean` level, is a new 400.
* **`depends_on` may name a `score: false` criterion** (was a 400); naming a
  criterion without a verdict (a choice / levels without `pass.labels`) is
  the new 400.
* **Two refusals are gone**: `score: false` on a criterion that "cannot
  produce any geometry, so it would return nothing", and `score: false` on a
  request whose documents are all .txt / .docx.
* **Reworded**: the 400s for a choice / levels without `pass.labels` under
  `score: true` (`ANSWER_PASS_REQUIRED`), an empty `pass.labels`, and a
  choice without `pass.labels` aggregated by any / worst; every rating /
  hits refusal's accepted-schema sentence (`ANSWER_ACCEPTS`: no "none under
  score: false"; hits takes `up_to` beside `pass`); `GET /answer-types` →
  `allows.score_false` (*yes — leaves the overall verdict; its own answer,
  verdict and unit are reported*) and `judging.score_false`; the `score` /
  `depends_on` field descriptions; `GET /criterion-types` →
  `aggregate.defaults`' label key `llm (label choice / levels, no
  pass.labels)` (was `llm (label, score: false)`).
* **References**: a `breakdown` for a `score: false` criterion is accepted
  (was a 400), and `from_job` copies a `score: false` criterion's answer
  like any other; typed answers stay refused until phase 7.
* A request that sends no `score: false` is answered as before — prompts,
  bodies and results (the hash pins pass) — except a fast / adaptive llm
  count, whose readout now resolves past `pass.min`.

**Rolling BACK** needs only a rebuild; a request using a newly accepted
shape (`pass` beside `score: false`, `up_to` on a judged count, `depends_on`
naming a `score: false` criterion, `score: false` on a criterion with no
geometry or on text-only documents) is a 400 again there, and a queued job
carrying one fails when it runs — roll back with the queue empty or near it.

**The `value` answer type, and `hint` belongs to the rating alone** (ZT-603,
before phase 7 — [§ Values](#values--read-off-the-page)). Code only: no env
var, no `models.yaml` value to set (only its header comment changed; every entry's `fast.escalate_below.value` is
filled at load with the default, 80), no vLLM change, no payload-schema bump
(`schema: 6`) and no result `schema_version` bump (it stays **3**: a new
answer type is additive). `make build classifier && make up classifier` (a
recreate). New: `options.answer: {"type": "value", "format": "text" | "number"
| "date"}` on an llm criterion — the value the criterion names, read off the
page, reported as `detail.answer.value` (PASS when found, FAIL when not). Fast,
it is a written answer, and not found is an EMPTY one — the model ends its
answer at once (the end token alone, its probability listed): `value` `null`,
`written` `""`, FAIL; there is no sentinel word, so a model that writes "not
found" anyway has written text (found, as text). An empty answer with no listed
token probability is never read (a unit error in fast, an escalation in
adaptive). Changes:

* **New (additive)**: the `value` answer type — its `detail.answer` /
  `detail.unit` shapes (`$defs.value_answer_detail`, `value_unit_detail`);
  `GET /answer-types` → `types.value`, `result.unit.value`,
  `result.answer.value` and `criterion_types.llm.types` + `value`; `GET
  /criterion-types` → `answer.types.llm`, `answer.rules.value`,
  `aggregate.defaults["llm (value)"]`; `GET /models` → every fast entry's
  `fast.escalate_below.value` (80 unless set) and `fast.calibrated.value`
  (always `false`: no calibration leaf yet). A schema consumer with a CLOSED
  enum of answer types (`hits`, `label`, …), unit types or calibrated /
  escalate_below keys sees a new member.
* **Breaking — `hint` is the rating's alone.** `options.hint` now defaults to
  unset (`null`) and `resolve()` fills `auto` for a rating only. ANY `hint` —
  `auto` included — on a hits, label or value answer is a 400 (`options: hint
  'auto' picks a rating's 1-10 rubric, and a label yesno answer
  (options.answer) has none; drop hint`; was: `auto` accepted and ignored).
  A typed answer's `options_used` carries no `hint` (was `"hint": "auto"`),
  and every request echo (`result.request.criteria[].options.hint`) shows
  `null` where none was sent (was `"auto"`). A rating's `options_used.hint` is
  unchanged (`auto` when unset). `GET /answer-types` →
  `types.{hits,label,value}.allows.hint` (and each label kind's) read *no —
  hint picks a rating's 1-10 rubric, which this answer has none of; any hint
  (auto included) is a 400*. route-policy sends `hint: presence` on ratings
  only — unaffected.
* **Drain hits / label jobs first.** A hits or label criterion queued by the
  previous container was dumped with `hint: "auto"`, which this version
  refuses when the worker re-validates it — such a job fails at run. Deploy
  with the queue empty of typed-answer jobs (route-policy's are ratings).
  `from_job` on an OLD job with hits / label criteria answers 409 (*… do not
  validate on this container …*) where it answered the 400
  `FROM_JOB_ANSWER` — either way not copyable.
* **Reworded** (wording only): `TEXT_ANSWER_TYPE_REFUSED` (now names the type
  and why — label: *a deterministic search has no label distribution*, value:
  *… reads no value off the page*), `ANSWER_HINT_REFUSED`,
  `ANSWER_BOXES_REFUSED` (a value locates where it was found),
  `REFERENCE_REFUSES_ANSWER` / `FROM_JOB_ANSWER` (*hits / label / value*),
  `ANSWER_TYPE_UNKNOWN`'s list (*rating, hits, label or value*),
  `CRITERION_ACCEPTS["llm"]`, the `options.answer` and `options.hint` field
  descriptions, `MODE_FAST_SUMMARY` and the `options.mode` description.
* Every request that sends no `value` and no `hint` on a typed answer is
  answered as before — prompts, bodies and results (every hash pin passes
  unchanged) — but for the typed answers' `options_used` / echo `hint` above.
* **The Operations Assistant** (ZT-526) should move its value-reading
  criteria to `value` ([§ Values → Moving the Operations Assistant
  over](#moving-the-operations-assistant-over)); its rating criteria are
  unaffected, and it must stop sending `hint` beside any typed answer.

**Rolling BACK** needs only a rebuild; a queued `value` job fails at run
there (an unknown answer type), and a hits / label criterion sent without
`hint` echoes `"auto"` again.

**References store every answer type and every mode — record schema 2**
(ZT-603 phase 7a, storage — [§ References](#references), [§ The
record](#the-record), [§ `PATCH /references/{reference_id}`](#patch-referencesreference_id)).
Code only: no env var, no `models.yaml` change, no vLLM change, no
payload-schema bump (`schema: 6` — an `/assess` payload is unchanged) and no
result `schema_version` bump (it stays **3**). `make build classifier && make
up classifier` (a recreate).

**Before deploying, delete every existing reference.** A reference record is
now schema 2, and a schema-1 record is not read, migrated or even detected —
the new build would misread it. List them (`GET /references?limit=200`,
paging with `offset`) and `DELETE /references/{id}` each — a `pending` one with
`?force=true` (its queued creation job then fails as deleted), so no
old-shape creation payload is left in the queue either. Re-create the ones
still needed after the deploy: `POST /references`, then `PATCH … answers` for
any answer key the creation job's own answer does not match.

Breaking changes (tell the Operations Assistant owner; route-policy sends no
references — unaffected):

* **`POST /references` takes no answer key.** `breakdown` is removed — a 400
  (*breakdown: Extra inputs are not permitted*; multipart: *Unknown form
  field(s) ['breakdown']*). The creation job's observed answer IS the
  expected one; set another with `PATCH /references/{id}` `answers` once the
  reference is ready. A criterion with supplied `regions` is therefore still
  answered by the creation job (one model call) — a breakdown and regions
  used to cost none.
* **`POST /references` accepts every criterion `/assess` accepts** and runs
  each AS SENT: `options.mode` `fast` / `adaptive` (was the 400
  `REFERENCE_REFUSES_READOUT_MODE`) and hits / label / value answers (was the
  400 `REFERENCE_REFUSES_ANSWER`). The creation job forces the box loop on a
  label yesno and a value too (as on a presence / auto rating) when no
  regions were supplied; never on hits / choice / levels.
* **`from_job` copies everything as the job ran it**: its criteria keep
  `options.mode` / `options.escalate_below` (were dropped; only
  `options.reference` is dropped), and every criterion takes the job's whole
  result for the item — a fast readout's, an adaptive readout's that stood,
  an errored unit's (were never copied: a `FROM_JOB_READOUT_NOT_COPIED`
  warning, and the creation job re-scored them reasoned). A job with hits /
  label / value criteria is no longer the 400 `FROM_JOB_ANSWER`.
* **The record** (`GET /references/{id}` `record`, `record.json`): `schema` 2;
  `guides_llm` → **`guides`**, now "the model answers it" (fast, adaptive and
  typed criteria included — was "it can be guided"), and such a criterion now
  gets a composite; `expected` `{score, verdict, reason, source}` →
  **`{answer, verdict, score, reason, reason_source, source}`** — `answer` in
  the type's own fields, `reason` null (was `""`) when nobody wrote one, and
  null for a readout's service sentence and a text / cv / detector reason;
  `observed` is the page's WHOLE result — the result's unit entry plus
  `method` and `job_id` (was `{status, method, score, verdict, confidence,
  reason, error, job_id?, unit}`: the unit is now `observed.detail.unit`);
  each entry's keys in the order `input, slug, guides, composite, regions,
  region_source, expected, observed, usable`.
* **The summaries** (`GET /references`, `GET /references/{id}`):
  `criteria[]` `guides_llm` → `guides`, plus `answer` (the expected answer in
  its type's fields, or null).
* **`PATCH /references/{id}`** gains `answers`, `regions` and `region_units`
  (additive); its unknown-key 400 is reworded (*the editable fields are …; the
  criteria and the page are fixed: a new question is a new reference*), and
  its not-ready 409 names the fields sent (*… is pending; answers needs a
  ready reference …*).
* **The creation job's warnings**: *"you said PASS, the model scored …"* is
  gone (no answer key on POST); *"… no expected answer — the pipeline returned
  status …"* now ends *"; set one with PATCH /references/{id} answers"* (was
  *"and no breakdown was supplied"*); the failed reference's error reads *no
  criterion of this reference has an expected answer: the pipeline answered
  none of them (and from_job supplied none) — …*.
* **Guidance is unchanged** — still the reasoned rating's alone (7b extends
  it): a rating is guided only by examples whose `expected.answer.type` is
  `rating` (a stored hits / label / value example is never its example,
  explicit or `auto`), and the fast / adaptive / typed refusals and
  `detail.reference.note`s keep their wording. Every `/assess` request is
  answered as before — every prompt, body and result pin passes unchanged —
  except that a guided result's top-level `references.criteria[name].examples[]
  .expected` echoes the stored expected answer, so it now carries `answer` and
  `reason_source` (and `reason: null` where a schema-1 record had `""`).
* **Removed** (`config.py`): `REFERENCE_REFUSES_READOUT_MODE`,
  `REFERENCE_REFUSES_ANSWER`, `FROM_JOB_ANSWER`, `FROM_JOB_READOUT_NOT_COPIED`,
  `FROM_JOB_RAN_AS`, `FROM_JOB_THEN_BREAKDOWN`, `FROM_JOB_THEN_RESCORED`.
* **`bin/reference_box_assess.py`** creates its references with their region
  only (one scoring call each) and sets their answer key with `PATCH …
  answers`; `unit-tests/classifier/utility_bill_reference_report.py` likewise.

**Rolling BACK**: delete the schema-2 references first (an older build
cannot read them), then rebuild; a `POST /references` with a fast / adaptive or
typed criterion is a 400 again there.

**References guide every answer type and every mode** (ZT-603 phase 7b —
[§ References](#references), [§ How each answer type is
guided](#how-each-answer-type-is-guided)). Code only: no env var, no
`models.yaml` change, no vLLM change, no reference-record change (records stay
schema 2 — nothing to delete or re-create; a stored hits count may now be a
decimal, below), and no result `schema_version`
bump (it stays **3**; the headline answer stays at
`per_criterion_scores[<name>].detail.answer`). Every UNGUIDED request is
answered byte for byte as before — every prompt, body and result pin passes
unchanged — and so is a guided reasoned rating's prompt. Before `make build
classifier && make up classifier` (a recreate):

* **Drain the queue first.** Payloads are now `schema: 7` (a guided
  criterion's plan entry carries `skipped`, and `options.reference.combine` is
  null until resolved per answer type), so a `schema: 6` job left in the queue
  fails with *this job's payload has schema 6, and this classifier runs schema
  7; resubmit the request*. A restart also requeues every job still RUNNING
  (`processing`, and `staging`) with its schema-6 payload, so the queue must
  hold NO open job at all: pause the Operations Assistant, wait until
  `classifier-db` holds no open job —
  `docker exec classifier-db psql -U classifier -c "SELECT phase, count(*) FROM jobs WHERE phase IN ('staging', 'pending', 'processing') GROUP BY phase"`
  returns no rows (or the same SELECT on `postgres_classifier.public.jobs`
  through Trino — § `GET /jobs`), with `classifier_jobs_in_flight` at 0 —
  then recreate and unpause.
  Neither `classifier_jobs_open` (a snapshot taken at each submit, cancel,
  service start and refusal, never when a job finishes: it keeps the last
  submit's count) nor `GET /jobs` (no filter: the 20 most recently updated
  jobs of every phase) is a drain check. Route-policy submits
  `/assess` jobs too (seconds long), OFF its `/decide` path: an analysis
  caught by the recreate fails as stale, route-policy records it `failed`,
  and its `llm_classifier` abstains for that prefix (*verdict failed:
  failed*) — routing itself is unaffected; pause route-policy too if not even
  one analysis may be lost.
* **Cost.** A guided fast / adaptive / typed criterion now makes one call (or
  readout) per example group instead of being refused — up to 3 per item
  (two per group under `debias`; a hits number path adds its continuations;
  an adaptive escalation one call per group on the escalation model). Each
  guided readout holds one of qwen3.8-solo's 3 slots, which chat shares
  ([§ What the model is shown](#what-the-model-is-shown-and-what-it-costs)).

Breaking changes (tell the Operations Assistant owner; route-policy sends no
references — unaffected):

* **`options.reference` is accepted on every criterion the model answers**:
  `options.mode` `fast` / `adaptive` (was the 400 *… references guide the
  reasoned call only*) and a hits / label / value `options.answer` (was the
  400 *… not guided until phase 7b*). With `references` on the request, such a
  criterion is now GUIDED — or `applied: false` with the matching note; the
  notes *options.mode 'fast' / 'adaptive' is not guided …* and *a label answer
  (options.answer) is not guided by references: a reference records reasoned
  1-10 answers* are gone. Inheriting (`criteria` omitted) now adds
  `options.reference: {}` to an inherited fast / adaptive / typed criterion
  too, so it is guided. A fast / adaptive / typed criterion WITHOUT
  `options.reference`, in a request that lists references, no longer carries
  `detail.reference` at all (it carried `{applied: false, note}`), nor
  `localization.references` for a fast box loop — as a reasoned rating
  without the block never did.
* **`options.boxes.mode: "fast"` is shown examples** wherever the reasoned
  loop is: a SENT `options.reference.boxes` step or `text` that is `true` was
  the 400 *options.boxes.mode 'fast' shows the box loop no reference examples
  …* and now runs; an env-default step (`CLASSIFIER_REFERENCE_BOX_*`) now
  resolves to its default instead of `false` (`options_used.reference.boxes`
  shows it), and `localization.references[].note` no longer says the fast
  loop is shown none. The fast loop's prompts WITH examples are new
  (`FAST_BOX_GUIDED_GOLDEN`); without examples they are unchanged.
* **An example guides only a criterion it fits** (was: a rating example
  only, a rating criterion only): a stored hits / label / value example now
  guides a request criterion of its type (kind, label set, format); a rating
  is still never shown a typed one. A matched example that does not fit is
  skipped and named: `detail.reference.note` *skipped N example(s) that do not
  fit this criterion: <id> '<criterion>' (<why>)* and the new
  `references.criteria[name].skipped` (`[{reference_id, criterion, why}]`,
  also in `references.json`'s summary). An `options.reference.criterion`
  naming an unfit criterion is a 400 in new words (*criterion 'q':
  options.reference.criterion 'X' names reference r…'s criterion 'X', which
  does not fit: … — an example guides only a criterion answering the same
  type (a choice / levels: the same labels; a value: the same format)*; was
  *… is not a usable criterion …*).
* **`options.reference.combine`** is the answer type's own aggregate formula
  under `any` / `all` (its `mean` pools — the bullet below). Unset it is `null` in `request.criteria` and resolves per type in
  `options_used.reference.combine` and `references.criteria[*].combine` —
  `any`, or `mean` for a choice without `pass.labels`. New 400s: `sum`
  (pydantic's literal error), `mean` on a value, `any` / `all` on a choice
  without `pass.labels` (*options: reference.combine … is not a rule … combines
  its guided calls by …*), and `mean` on a hits count with an `up_to`
  (*options.reference.combine: criterion 'q': up_to reads every count at up_to
  or more as one bucket, …*, as a `mean` level refuses it). A rating's `any` /
  `all` are unchanged; its `mean` now POOLS (next bullet).
* **A guided `combine: mean` POOLS its calls into ONE answer judged as one
  is** (the user's rule C, 2026-12-04 —
  [§ How each answer type is guided](#how-each-answer-type-is-guided)), for
  every answer type and mode — no longer an aggregate level's mean. This
  changes the one guided mean that existed before 7b, a REASONED rating's: it
  was the mean of every call's score (*PASS 9* and *FAIL 2* → a MARGINAL 5.5)
  at the calls' stated confidences averaged (95); each call's headline
  confidence (on one scale: calibrated when every call's headline is, else
  every call's stated number) is now SUPPORT for its own verdict band, the most supported band
  wins (a tie to the lower — FAIL < MARGINAL < PASS), its calls' mean score
  is the score, its support the confidence (*FAIL 2* at 48) and its call's
  reason the reason. Fast / adaptive readouts average their distributions
  and read everything off that average as one readout's (*9* and *2* at 0.95
  each → FAIL 2 at 50, which adaptive escalates under 80); a hits / label
  answer likewise (a count: the pool's likeliest count, or the winning side's
  mean stated count; a label: the pool's judgement, or the most supported
  label on the winning side). A guided mean's `detail.unit` is one answer's —
  no `rule`, its distribution and bands (a hits answer's guided `any` / `all`
  keeps its tag). The adaptive signal is the pooled confidence.
* **`detail.reference`** gains `calibration` (`"unguided"` | `null`) on every
  criterion with `options.reference` (`applied: false` included),
  `escalation_calls` when a guided adaptive criterion escalated, and
  `examples[].expected.answer` (the stored answer in its type's fields); a
  hits / label / value answer's `calls[]` rows are `{call, images, score,
  verdict, confidence, reason, answer, unit, chosen, error}`. `polarity` can be
  `unjudged` (a label without a verdict; a censored count — *5 or more* — below
  the request's `pass.min`, which has no verdict under that line and rides in a
  call of its own). A fast guided rating's `calls[]` are its readouts. The result's
  `references.calls` counts every guided call, one per example group's call —
  a fast criterion's readout groups (a debiased label's two orders and a hits
  number path's continuations count once) and a guided escalation's calls
  included — and `references.json`'s `calls[]` gains `kind: "escalation"` and
  a typed call's `answer`. The same mark A on the box loop: a fast attempt
  whose verify readout was shown reference crops AND rated by
  `fast.calibration.verify` (fitted on unguided readouts) gains
  `verify_calibration: "unguided"` (the closed `box_attempt` lists it; absent
  otherwise, so an unguided attempt's record is unchanged).
* **Every shown verdict is re-judged at submit too**: the result's (and the
  dry run's) `references.criteria[name].examples[]` carry each example's
  `polarity` and `expected.verdict` re-judged under the REQUEST criterion's
  pass block — what `detail.reference.examples` and the model are shown —
  where 7a echoed the stored ones; a hits / label / value example's
  `expected.score` follows that verdict (10 / 1, null without one) in both
  places — and in the `auto` plan's `catalogue[].criteria[]` (references.json)
  —, a rating's stays its stored score.
* **Notes**: a criterion whose every matched example was skipped as unfit says
  only *skipped N example(s) that do not fit this criterion: …* (not *no listed
  reference has a usable criterion …*); under `auto` the no-example note words
  its rule as the explicit one's (*… a usable criterion named 'x' at confidence
  >= 60*); a guided adaptive unit that escalated after some or every guided
  readout failed says *N of M reference-guided readouts failed; the unit
  escalated*; the box loop's note says *only a label yesno's 'no' examples or a
  value's not-found ones have regions, …* when only those have one.
* **New refusals where there were none**: inheriting a stored criterion
  today's rules refuse (its `options.model` since removed or unavailable) is
  the 400 *reference r…'s criterion 'X' is not a valid criterion any more: …*
  (was a 500, on `/assess` too); a guided unit whose model no longer takes an
  example beside the candidate (the registry changed after submit) errors
  with *model 'X' takes 1 image(s) per prompt now …* (an adaptive escalation
  fails with it, so the readout stands). And inheriting (`criteria` omitted) a
  reasoned hits / label / value criterion stored with `options.model` on a
  one-image vision model (`qwen2.5-vl`, the only one in `models.yaml`) is now
  the 400 *the criteria inherited from the references are not a valid
  request: criterion 'X' runs on model 'qwen2.5-vl', which takes 1 image per
  prompt, …; send `criteria` explicitly to choose (inheriting adds
  options.reference to every criterion a model answers)* — the block
  inheritance adds to every criterion the model answers (7a ran such a typed
  criterion unguided; a rating stored there was already this 400). Send
  `criteria` explicitly to leave it out or move it. Every refusal of an
  inherited request now ends with that clause (the 400 was *… not a valid
  request: {the rule's message}*, which told the caller to drop an
  `options.reference` it never sent; `config.REFERENCE_INHERITED_REQUEST_INVALID`).
  (A fast or adaptive criterion cannot be stored there: that model has no
  `fast` block.)
* **The reference record**: a stored hits `expected.answer.count` may be a
  DECIMAL — a guided `combine: mean` of reasoned calls answers its winning
  side's mean count (a 4 and a 3 → 3.5), and
  `from_job` (or a creation run) stores it as observed;
  `$defs.reference_expected_answer` takes a number. `PATCH … answers` still
  takes a whole `count` (a person states a true count). A cv criterion
  answered by its llm fallback stores only the MODEL's words as
  `expected.reason` (7a kept the service's *No OpenCV detector matches 'X';
  answered by the llm fallback.* before them, which every guided caption then
  quoted); references made before keep theirs until `PATCH … answers` sets a
  reason.
* **The `auto` pool and its catalogue**: a reference joins the pool when one
  of its usable criteria matches AND fits a guided request criterion (was: a
  usable rating criterion); the selection's catalogue lists every usable
  criterion in its answer type's words (*'solar panels' counted 3 (PASS)*,
  *'document type' was 'utility bill' (PASS)*, *'account number' was not on
  the page*) — was rating lines only — so a pool holding typed criteria sends
  a different selection prompt (and the plan's `catalogue[].criteria[]` adds
  `answer`).
* **A guided adaptive criterion** needs an escalation model that takes
  references (vision, `max_images_per_prompt` ≥ 2), else a 400 naming it
  (*criterion 'q' (options.mode 'adaptive') escalates to model 'X'
  (CLASSIFIER_ESCALATION_MODEL), which …*) — muse-glimmer (3) passes.
* **`GET /criterion-types`** `reference` gains `fits` and `combine` (`{rules,
  label_choice_without_pass_labels, default}`), and `requires_model` names the
  escalation model; `GET /answer-types` `allows.references` is yes for every
  type and kind.
* **`bin/grounding_experiment.py --box-mode fast`** takes the examples flags
  and every `--configs` (all five by default, as reasoned; was `off` only,
  the rest refused).
* **Removed** (`config.py`): `FAST_NOT_GUIDED`, `ADAPTIVE_NOT_GUIDED`,
  `FAST_NOT_GUIDED_NOTE`, `ADAPTIVE_NOT_GUIDED_NOTE`, `ANSWER_NOT_GUIDED`,
  `ANSWER_NOT_GUIDED_NOTE`, `BOX_MODE_FAST_GUIDED`,
  `BOX_MODE_FAST_NOT_GUIDED_NOTE`; `references.model.rating_example` (now
  `references.model.fit`).

**Rolling BACK** needs the queue empty too (the older runner refuses
`schema: 7` as stale); there `options.reference` on a fast / adaptive / typed
criterion, and a SENT `reference.boxes` step under `boxes.mode: "fast"`, are
400s again.

**`POST /assess/validate` — the dry run** (ships with ZT-603 phase 7b, in the
same build — [§ `POST /assess/validate`](#post-assessvalidate)). Code only: no
env var, no `models.yaml` change, no payload-schema change (it queues nothing;
7b's drain above covers this deploy), no LiteLLM change (the `/v1/classifier`
pass-through already forwards the subpath — `include_subpath: true`, `POST`,
`auth: true`) and no edge change. Every other route answers byte for byte as
before (`AssessRequest`'s rules moved onto the shared base `CriteriaRequest`,
in their order; its JSON schema and the OpenAPI page are unchanged). Confirm
after `make up classifier`:

```bash
curl -s http://localhost:4001/v1/classifier/assess/validate \
  -H "Authorization: Bearer sk-1234" -H "Content-Type: application/json" \
  -d '{"criteria": [{"name": "x", "options": {"model": "qwen3.8-solo", "mode": "fast",
       "answer": {"type": "label", "kind": "yesno"}}}]}'
# → {"model": "muse-glimmer", "criteria": [{"name": "x", "model": "qwen3.8-solo", …,
#    "readout": {"kind": "letters", "symbols": ["A", "B"]}}], "references": null}
```

For callers it is a new route only: an older build answers it 404, so the
Operations Assistant calls it once this build is live. **Rolling BACK** with
7b removes it (404 again); nothing is stored.

---

## Documents

Every upload is normalised by
[`common.documents`](../../shared/common/src/common/documents/__init__.py) into
**pages** that may carry an image, a text layer, or both — one page for a
photo, an SVG, a `.txt` or a `.docx`, every page for a PDF — and every page
becomes one [item](#documents-pages-and-items). Criteria then run against whichever of
those they need, so the same criteria list works across kinds.

| Kind | Extensions | Detected by | Page image | Native text |
|---|---|---|---|---|
| `image` | `.jpg` `.jpeg` `.png` `.heic` `.heif` `.avif` | magic bytes `FF D8 FF` / `89 50 4E 47 0D 0A 1A 0A`; HEIC / HEIF / AVIF by the brands of the leading ISO-BMFF `ftyp` box ([below](#heic--heif--avif)) | yes (rotated upright once) | no — needs OCR |
| `pdf` | `.pdf` | `%PDF-` in the first 1 KB | yes, every page rendered at `CLASSIFIER_PDF_RENDER_DPI` (150) | yes when the PDF is digital; a scan has none |
| `svg` | `.svg` | UTF-8 XML whose first element is `<svg>` / `<prefix:svg>` (after any XML declaration, comments, DOCTYPE) — checked **before** `txt` | yes, rendered by MuPDF at `CLASSIFIER_PDF_RENDER_DPI`, scaled down to at most 25 000 000 pixels | yes — its `<text>` elements (never its markup) |
| `txt` | `.txt` | decodes as UTF-8 (BOM ok), no NUL bytes, mostly printable | **no** | yes |
| `docx` | `.docx` | ZIP magic `PK\x03\x04` containing `word/document.xml` | **no** | yes (paragraphs + table cells in document order) |

**Detection is by content, never by filename or `Content-Type`.** A PDF
uploaded as `image/png` still loads as a PDF. The declared content type of a
multipart part is only used for an early allowlist reject (`image/jpeg`,
`image/png`, `image/heic`, `image/heif`, `image/avif`, `image/svg+xml`,
`application/pdf`, `text/plain`, the .docx type,
`application/octet-stream`, and `application/msword` — the last one only so a
legacy `.doc` reaches the magic-byte check and gets its specific "convert to
.docx" 400). The kind is detected on the `POST /assess` request itself, per
document, so an unsupported file is a 400 at submit time (naming the document,
`document #1 old.doc: …`) and never becomes a job. Three near-misses get a
message of their own: a legacy `.doc` (convert to .docx), gzip / `.svgz`
(decompress to .svg), and a video — an MP4 or MOV, such as the `.MOV` half of
an iPhone Live Photo — which is told to send the still photo instead.

`GET /document-kinds` returns this table live from a running container, plus
the OCR engine's actual availability and, under the image kind's `formats`,
which image formats this container can decode.

### HEIC / HEIF / AVIF

An iPhone saves photos as HEIC; they are accepted wherever a JPEG is
(`/assess`, `/references`), as the same one-item `image` kind:

* **Detection** reads the brands of the file's leading ISO-BMFF `ftyp` box
  (`common.documents.image_format`): a HEIC brand (`heic`, `heix`, `hevc`, …)
  anywhere wins — a Samsung photo is major `mif1` with compatible `heic` —
  then an AVIF brand (`avif`, `avis`), then a generic HEIF one (`mif1`,
  `msf1`). An `ftyp` with none of them is a video, refused as above.
  `documents[].document_info.content_type` is `image/heic`, `image/heif` or
  `image/avif` accordingly.
* **Decoding**: HEIC/HEIF through
  [pillow-heif](https://pillow-heif.readthedocs.io/), AVIF through Pillow's
  own plugin (≥ 11.3). Both are checked when the image is built
  (`available_image_formats()`), so a container that cannot decode them
  fails its build, not its first photo.
* **Primary image only.** Burst frames, depth maps, thumbnails and HDR gain
  maps are ignored, and a 10/12-bit image is reduced to 8-bit.
* **Orientation is applied once.** A HEIF says how to turn its pixels in the
  container (`irot` / `imir`) and an iPhone writes the EXIF orientation tag
  too; the decoder applies the container's rotation and mirroring exactly
  once, so the page — and `p{n}.base.jpg`, and every region — is upright.
* Everything downstream sees a decoded array, re-encoded as JPEG / PNG (the
  vision prompt, `p{n}.base.jpg`, reference images, detector requests), so
  nothing after the decode knows the upload was a HEIC. The one exception
  is the [SVG image inliner](#external-references-in-svg), which forwards
  original bytes and so still takes PNG or JPEG only.

### Limitations

* **At most `CLASSIFIER_MAX_ITEMS` (20) items per request**, counted at
  submit — see [§ Items and the cap](#items-and-the-cap). A PDF's page count
  is read with PyMuPDF from the cross-reference table
  (`common.documents.pdf_page_count`), without rendering anything. Photos,
  SVGs, `.txt` and `.docx` are one page by nature (python-docx reads XML, not
  a laid-out page; an SVG is one drawing).
* **Legacy `.doc` is not supported.** An OLE2 file (`D0 CF 11 E0 A1 B1 1A E1`)
  is rejected with HTTP 400 telling the caller to convert to `.docx`.
* **`.svgz` is not supported.** Any gzip data (`1F 8B`) is rejected with a
  400 telling the caller to decompress it to `.svg`. Inflating it would mean
  carrying a decompression-bomb guard for a format nobody needs to send.
* **An SVG's external references are not drawn.** MuPDF fetches nothing an
  SVG points at; each reference becomes a line in the result's
  `documents[].warnings` — see [§ External references in SVG](#external-references-in-svg).
* **An SVG declares its own size**, so its render is capped at 25 000 000
  pixels (`common.documents.DEFAULT_MAX_RENDER_PIXELS`): past that the zoom
  is scaled down to fit rather than refused. PDF pages are not capped.
* **`.txt` and `.docx` have no page image**, so `cv` and `detector` units
  on them come back `status: "skipped"` and are excluded from the aggregate
  and the weighted score — "not applicable", not "failed" — the `llm` prompt
  is text-only, and the box loop locates nothing there (with a mix, the
  text-only items simply locate nothing).
* **One candidate image per LLM prompt** — one unit is one item, so that is its page.
  A reference-guided call adds the example image(s) before it
  ([§ What the vision model sees](#what-the-vision-model-sees)).

### External references in SVG

An SVG can point outside itself — `<image href="https://cdn…/logo.png">`, an
external `<use>`, CSS `@import` / `url()` / `@font-face`, a `<foreignObject>`,
an external DTD or an XXE entity. **MuPDF, which renders it, fetches none of
them**: no network request, no local file read, no entity expansion — only
`data:` images are drawn. That is verified, not assumed:
`shared/common/tests/test_documents_svg.py` loads an SVG carrying every one of
those vectors against a local HTTP listener and a `file://` PNG on disk, and
asserts zero requests and zero drawn pixels.

So by default an external image is a **blank region**, and the document entry
says so — one line per reference (`<image>`, `<feImage>`, `<use>`), capped at
10 plus a `+N more` line:

```json
"warnings": ["external image not rendered: https://assets.acme-roofing.example/logo.png"]
```

**Opt-in fetching — `CLASSIFIER_SVG_FETCH_IMAGES=true`.** The submit then
fetches each external `<image>` link itself and inlines it as a `data:` URI
**before the job is queued** — never in the worker, which never touches the
network for its input:

| Bound | Knob (default) |
|---|---|
| Distinct URLs fetched per SVG; the rest are blanked with an `over the 10-image limit` warning | `CLASSIFIER_SVG_FETCH_MAX_IMAGES` (10) |
| Bytes per image; streamed, a bigger body is abandoned mid-download (or refused up front when `Content-Length` says so) | `CLASSIFIER_SVG_FETCH_MAX_BYTES` (5 000 000) |
| Seconds per image, start to finish — a wall-clock deadline, so a server dripping a byte a second still trips it (every SVG's images in a request are fetched concurrently, so this is also roughly the latency they add to a submit) | `CLASSIFIER_SVG_FETCH_TIMEOUT_S` (10) |

Every URL goes through `common.net.fetch_url`: the same SSRF blocklist as a
`type: "url"` document, http(s) only, **no redirects** (a 3xx could point past
the check), and the body must be a PNG or JPEG by its bytes — not a nested SVG,
not an HTML error page, and not a HEIC / AVIF either (MuPDF draws only JPEG
and PNG `data:` images, though the same file uploaded as a document of its
own is fine). A link that fails any of that is **blanked** (drawn as
nothing) and becomes a warning naming why; it never fails the
request:

```json
"warnings": [
  "external image not fetched (blocked: URL resolves to a blocked network address): https://intranet.example/logo.png",
  "external image not fetched (not a PNG or JPEG image): https://cdn.example/page.html",
  "external <use> reference not rendered: https://cdn.example/sprites.svg#star"
]
```

`<use>` and `<feImage>` are never fetched, so they still get the "not
rendered" line; no reference is reported twice. `POST /references` does the
same at its submit, and the lines land on the reference's `record.warnings`.

**Why it is off by default.** Every fetch is a **beacon**: it tells whoever
wrote the SVG that — and when, and from which address — the document was
processed. On customer documents that is a privacy cost a deployment should
choose to pay, not inherit. `GET /document-kinds` reports the live setting
under the svg kind's `external_images`.

### OCR

Scans and photos have no text layer, so a `text` criterion would have nothing
to search and the vision model would have to read pixels alone. The bundled
OCR engine (RapidOCR / PP-OCRv6 ONNX, `CLASSIFIER_OCR_ENGINE=rapidocr`, models
baked into the image at build time) fills that gap.

OCR is a **per-criterion** setting — `options.ocr` on every `text` and `llm`
criterion — and it decides the text layer that criterion reads:

| `options.ocr` | The criterion's text layer |
|---|---|
| `auto` (default) | Recognised when the page has an image and its native text is under `CLASSIFIER_OCR_MIN_NATIVE_CHARS` (20); the native text otherwise. A native PDF / .txt / .docx therefore never loads the models. |
| `always` | Recognised whenever the page has an image, regardless of native text. |
| `never` | Native text only. A `text` criterion on an image-only document scores 1/FAIL with `"No text available for this document under ocr=never…"`. |

**One pass per page and setting.** The text layers are memoised per ITEM by
their resolved settings (`analysis.context`): criteria with identical settings
share ONE recognition pass on each page; different settings and different
pages each get their own, run concurrently up to `CLASSIFIER_OCR_WORKERS`. OCR
runs only for criteria that need text — a job of `cv` criteria never touches
the engine. The layers are produced by
`common.documents.recognize_text_layer`, which never mutates the page, which
is what lets two settings coexist on one document.

`CLASSIFIER_OCR_ENGINE=none` disables OCR deployment-wide (`GET
/document-kinds` reports `ocr.available: false`); an `auto` / `always`
criterion then gets the native layer, and
`documents[i].document_info.ocr.layers[].note` says OCR was wanted but
unavailable.

Every layer the job produced is listed in its document's
`document_info.ocr.layers` (`item`, `key`, `mode`, `ran`, `source`, `chars`,
`confidence`, `note`) and stored as `text.p{item}.<key>.json` — see
[§ The text a criterion searched](#the-text-a-criterion-searched).

### What the vision model sees

Each `llm` unit — one criterion on one item — is **one scoring call of its
own**: that item's page image (the ≤1000-px working copy) plus the text layer
its `options.ocr` produced on that page — a
`DOCUMENT TEXT (extracted, may contain OCR errors)` block, truncated at its
model's `text_char_budget` (muse-glimmer: 60 000 characters) with a note when
truncated — and the rubric its `options.hint` selects. A text-only model
([§ Models](#models)) gets the text and no image. The answer is one flat JSON object,
`{"score", "verdict", "confidence", "reason"}`; the verdict is always
recomputed from the clamped score. What was sent is in the result's
`detail`: `{metric: "score", value, hint, model, image_sent, text_sent: {chars,
truncated, budget, source}, confidence}` — `model` is the registry id that answered — `value` is the score;
`confidence` is the MEASURED confidence (the score's token
distribution for a `logprobs` model; [§ Confidence](#confidence--measured-then-calibrated))
(see [§ Result details](#result-details--the-same-shape-on-every-type)).

> **Images per call.** A unit is one item, so its page image is the one
> CANDIDATE image — a ten-page PDF is ten calls per `llm` criterion, never one
> call with ten images. Every call that is not reference-guided — the plain
> scoring call, the box loop's ask / refine / verify, a reference's describe
> call, the `auto` selection call — sends exactly one image. Only a
> reference-guided call carries more: up to the model's
> `max_images_per_prompt` (muse-glimmer: 3) — a PASS example, a FAIL example
> and the candidate ([§ References](#references)). That is every guided
> scoring call, and — behind a criterion's `options.reference.boxes` (service
> default: the `CLASSIFIER_REFERENCE_BOX_*` knobs, off) — the box loop's ask /
> refine / verify
> ([§ What the model is shown](#what-the-model-is-shown-and-what-it-costs)).
> `muse-glimmer` runs with `--limit-mm-per-prompt '{"image": 3}'` for this;
> its registry entry may not exceed it (`qwen3.8-solo` sets no flag, so
> vLLM's default limit, 999, covers its 3).

A document with no page image sends a text-only prompt (still
`response_format: json_object`), and the system prompt tells the model to judge
from the text.

A fast criterion (`options.mode: "fast"`) sends the same page image, context
line and `DOCUMENT TEXT` block, but asks for one digit with reasoning off and
reads the answer from that token's probabilities — no JSON
([§ Fast mode](#fast-mode--a-one-token-readout)). An adaptive criterion
sends that readout first and, when it escalates, the reasoned prompt above to
the escalation model — with the page image only if that model has vision,
and the text layer cut to ITS `text_char_budget`
([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)).

> **Prompt order is deliberate — prefix caching.** The user message is laid
> out page image → context line → `DOCUMENT TEXT` block → rubric →
> `CRITERION: <name>` → instructions and answer scaffold. Everything up to the
> rubric depends only on the item and the criterion's text layer, so every
> criterion scored on the same page with the same `options.ocr` sends a
> byte-identical prefix (system prompt included), and muse-glimmer's
> `--enable-prefix-caching` serves it from cache instead of re-prefilling up
> to ~15k tokens of identical text per criterion. Do not move the text block
> back below the criterion. A reference-guided call puts its examples before
> the candidate, so its prefix differs per criterion anyway.
> `classifier_llm_cached_prompt_tokens_total{kind="score"}` (see
> [§ Concurrency and durability](#concurrency-and-durability)) shows what the
> cache saved.

---

## Documents, pages and items

A request carries a **list of documents**, and every page of every document is
one **item**, numbered globally in request order: document 0's pages first,
then document 1's, and so on. A photo, an SVG, a `.txt` and a `.docx` are one
item each; a PDF is one item per page.

```
documents: [two.pdf (2 pages), a.png, notes.txt]   →   items 0, 1 (two.pdf p0, p1), 2 (a.png), 3 (notes.txt)
```

The unit of work is **(criterion, item)** — exactly the single-page evaluation
this service has always done, run once per item with that item's page image
and text layer. Each criterion's per-item results are then **aggregated** into
the criterion's answer, and the overall score is weighed from those answers.

### Items and the cap

Items are counted **at submit**, from the bytes, without rendering: 1 per
non-PDF document (an SVG included), the page count for a PDF. `CLASSIFIER_MAX_ITEMS` (default
20) is **inclusive** — 20 items is accepted, 21 is a 400 that names every
document's pages and the total against the limit:

```
too many items: 21 pages across 11 document(s) exceeds CLASSIFIER_MAX_ITEMS=20
(#0 inv0.pdf: 2 pages, #1 inv1.pdf: 2 pages, …, #10 inline.txt: 1 page).
Every page of every document is one item; split the request.
```

Documents are named `#<index> <filename>` — the filename given (or the
multipart part's), `inline.txt` for inline text, the URL's last path segment
for a URL, `inline` for bare base64.

### Units and dependencies

A criterion runs once per item (the scheduler holds at most
`CLASSIFIER_MAX_UNITS_PER_JOB` units of one job in flight). `depends_on` is
**gated per item**: criterion B runs on item k only if A's result **on item
k** is PASS; otherwise B is `skipped` on item k without being evaluated — no
model call, no OCR pass — and still runs on every item where A passed. A
failed unit fails alone (`status: "error"` on that item).

When the two sides have different [scopes](#text-across-pages--scope-document),
"A on this unit" means: a document-scope A's result for the item's document
(for a page-scope B), or a page-scope A's **pages aggregate** for the document
(for a document-scope B).

### Aggregation — `options.aggregate`

Every type takes `options.aggregate`: either one rule for both levels, or
`{"pages": <rule>, "documents": <rule>}`. The levels run in order — **pages →
per document**, then **documents → per request**. Each level applies its rule
to its members' **units** — the point each verdict was judged from
([§ Units and distributions](#units-and-distributions--detailunit)) — and
judges the result ONCE, against the criterion's own pass block
([§ Answers](#answers--optionsanswer)). Which rules a criterion takes is its
answer type's (`config.ANSWER_RULES`; another rule is a 400 that describes the
type's accepted schema):

| Rule | `rating` (llm, text rating, cv, detector) | `hits` (text, llm) | `label` (llm) |
|---|---|---|---|
| `any` | The highest score (the first on a tie) — PASS if any member passes | The highest count (the first on a tie; a "9 or more" over an exact 9; text: then the higher best ratio) | With a verdict: the first member that passes, else the first; a `levels` without `pass.labels`: the highest level; a `choice` without: a 400 |
| `worst` | The lowest score — every member must pass | The lowest count (an exact count under a "9 or more"; text: then the lower best ratio) | With a verdict: the first member that fails, else the first; a `levels` without `pass.labels`: the lowest level; a `choice` without: a 400 |
| `all` | **Alias of `worst`** — the same rule, for a caller who thinks "all pages must pass". Echoed as sent | | |
| `mean` | The mean of the members' scores, **unrounded** — 7, 7, 6 is 6.6667 MARGINAL, never a rounded 7 | The mean count (may be fractional), judged against `pass.min` | The members' label probabilities mixed (a stated member votes one-hot), judged once: PASS iff the mixture's rounded P(pass) > 0.5, score 10 / 1, never MARGINAL |
| `sum` | A 400 — scores do not add | The members' counts added, judged against `pass.min` — `pass.min: 3` can be met by one hit on each of three pages | A 400 — labels do not add |

Omitted levels default from the criterion's answer type (and an `llm`
rating's hint) — `GET /criterion-types` → `aggregate.defaults`:

| Criterion | `pages` | `documents` |
|---|---|---|
| `llm` rating, hint `presence`; `detector` | `any` | `all` |
| `llm` rating, hint `quality` / `auto`; `cv` | `worst` | `worst` |
| `llm` hits | `sum` | `sum` |
| `llm` label with a verdict (a yesno; a choice / levels with `pass.labels`) | `worst` | `worst` |
| `llm` label choice / levels without `pass.labels` (no verdict) | `mean` | `mean` |
| `text` hits (the default) | `sum` | `sum` |
| `text` rating | `any` | `any` |

A presence question asks "is it on SOME page of each document", then wants
every document to have it; a quality question wants every page good. A
count adds up. A label with a verdict wants every page to pass (send
`aggregate: {"pages": "any"}` for "on some page"); one without reports the
mixture of its pages' answers. An omitted level is always the type's default, so a
text `{"pages": "mean"}` alone resolves documents to `sum` — the mean hits
per page of each document, then those added.

**Hits combine as hits.** A text criterion's levels hand up COUNTS, never a
score, so every pairing works (contains, `pass.min` 1 unless stated):

| Request | Result |
|---|---|
| pages `mean` over [hit, miss] | count 0.5 → 1 FAIL, "mean over 2 item(s): Found 0.5x via contains match, under min 1." |
| fuzzy 0.85, pages `mean` over [hit at 0.90, near miss at 0.80] | 0.5, best ratio 0.90 → 6 MARGINAL (a shortfall) |
| fuzzy, pages `mean` over [near 0.80, near 0.60] | 0 hits, best 0.80 → near miss 5 MARGINAL |
| pages `mean` + documents `sum`, document 0 [1, 0], document 1 [0, 1] | 0.5 + 0.5 = 1 → 10 PASS |
| 3 documents × 3 pages, one hit each, pages `mean` + documents `sum` | 1/3 × 3 = 1 exactly → PASS |
| `pass.min` 3, pages `any` + documents `sum`, document 0 [1, 2], document 1 [1] | 2 + 1 = 3 → PASS |

A text hits `mean` / `sum` builds ONE match record (`count` the combined
count, `best_ratio` the highest, `searched_chars` the sum, the first 8
snippets tagged `from`, `text_source` single, `mixed` or `none`, `pass_min`)
judged by the text rubric, with `aggregate.from` `null`. Any / worst keep the
chosen member's record whole.

**A level's confidence is its formula's**, as before units: `any` / `worst` /
`all` the kept member's own; a rating `mean` the mean of the members'; a hits
`mean` / `sum` (text and llm) the lowest member's; a label `mean` the
mixture's (with a verdict: its P(verdict side); without: its label's
probability).

The rules around the rules:

* **One member passes straight through.** A level with one member returns
  it unchanged, unit included, so **a single single-page document reproduces
  the one-item behaviour exactly**.
* **Any / worst keep the chosen member's outcome whole** (its detail, the
  regions union aside), its `detail.unit` reduced to the level's result (the
  rule and the member's point) and its `aggregate` block the level's; its
  verdict IS the level's (a max / min commutes with a monotone verdict rule).
  **Mean / sum build a new outcome**, judged once from the level's point.
* **Every member's unit is handed up** in `detail.aggregate.units`, at both
  levels and nested, whatever the rule — so the stored result can be
  computed again ([§ Units and distributions](#units-and-distributions--detailunit)).
* **Skipped and errored units are excluded** from an aggregate. Any errored
  unit makes the criterion **incomplete** — `complete: false` on the
  criterion, and on the assessment (overall score and verdict `null`, the
  partial breakdown still shown), exactly as an errored criterion always did.
  A criterion with no unit left is `error` if any unit errored and `skipped`
  otherwise — so a criterion skipped on every item is itself skipped.
* **Geometry is always the union** of every unit's regions, whatever the
  rule picked — each region carries its own item as `page`.
* **`score: false` changes nothing here**: the criterion aggregates, and is
  judged at every level, exactly as with `score: true` — it only leaves the
  overall. A label without a verdict (a choice / levels without
  `pass.labels`) aggregates its label (`detail.unit`, `detail.answer`) with
  `score` and `verdict` `null` at every level, its `confidence` its label's
  probability.
* **The `depends_on` gate** reads the pages level's verdict — the same
  function as the per-document answer — so a text dependency of pages `mean`
  [2 hits, 0] at `pass.min` 1 PASSes (1.0) and its dependant runs; a rating
  dependency with `pass.min` 9 and a score of 8 is MARGINAL, and its dependant
  is skipped.
* The resolved rules are echoed as the criterion's `aggregate_used` and in
  `options_used.aggregate`; `GET /criterion-types` serves the tables
  (`aggregate.rules`, `aggregate.defaults`, `aggregate.label_answers`).

### Units and distributions — `detail.unit`

Every `ok` result — every unit, every aggregate, every type — carries
`detail.unit` (ZT-603 phase 3b; the `units/` package — `units/detail.py`).
A **unit's** is its own data: the point its verdict was judged from, and its
own distribution of that quantity — what was measured, nothing derived from
other units:

```json
{"type": "rating", "point": 8,
 "distribution": [{"lo": 7, "hi": 7, "p": 0.16}, {"lo": 8, "hi": 8, "p": 0.71}, {"lo": 9, "hi": 9, "p": 0.13}],
 "bands": {"PASS": 1.0, "MARGINAL": 0.0, "FAIL": 0.0, "unsettled": 0.0}}
{"type": "hits", "point": 3, "censored": false,
 "distribution": [{"lo": 2, "hi": 2, "p": 0.1}, {"lo": 3, "hi": 3, "p": 0.82}, {"lo": 9, "hi": null, "p": 0.08}],
 "bands": {"PASS": 0.9, "FAIL": 0.1, "unsettled": 0.0}}
{"type": "hits", "point": 1, "censored": false, "distribution": [{"lo": 1, "hi": 1, "p": 1.0}],
 "bands": {"PASS": 1.0, "MARGINAL": 0.0, "FAIL": 0.0}}
{"type": "label", "kind": "levels", "point": "readable",
 "distribution": {"unreadable": 0.02, "partly readable": 0.1, "readable": 0.6, "crisp": 0.28},
 "bands": {"PASS": 0.88, "FAIL": 0.12}}
{"type": "value", "format": "number", "value": 1200, "found": true}
{"type": "value", "format": "date", "value": null, "found": false}
```

| Key | Meaning |
|---|---|
| `type` | The answer type: `rating` (llm, text rating, cv, detector), `hits`, `label` or `value` — always `options_used.answer.type` (cv / detector: `rating`) |
| `kind` | A label's kind (`yesno` \| `choice` \| `levels`) |
| `format` / `value` / `found` | A value's whole unit — its format, the value read (as `detail.answer.value` stores it; `null` when not found) and whether it was found (the verdict's one input). A value has no `point`, `distribution` or `bands`: nothing about it is measured beyond its answer (`detail.answer` keeps how it was read) |
| `point` | What the verdict was judged from: a rating's score (unrounded), a hits count, a label's text (with a verdict: the most probable label on the verdict's side; without: the most probable) |
| `censored` | Hits: the point is a lower bound — a readout's "C or more" bucket ("9 or more") |
| `best_ratio` | Text hits: the best match's similarity ratio (0-1; a literal or regex match 1 or 0) — the rubric's second input beside the count, so a text hits verdict is read again from the unit alone; stored to 4 decimals on its side of `fuzzy_threshold` and of the near-miss floor |
| `distribution` | The unit's own, every bucket kept. Numeric types: a bucket list `[{lo, hi, p}]`, `lo` ascending — `lo == hi` a point, `hi` `null` "lo or more", else an interval holding its mass somewhere inside (a measured rating's unresolved group, an llm hits readout's unresolved digit branch); one point when nothing was measured (a stated answer, a text count, a cv / detector score). A label: `{label: p}` in label order (one-hot for a stated answer) |
| `bands` | The probability of each verdict under the criterion's pass block, read from that distribution — rating `PASS` / `MARGINAL` / `FAIL` / `unsettled` (no `MARGINAL` when the block has no MARGINAL band); llm hits `PASS` / `FAIL` / `unsettled`, P(count ≥ `pass.min`); text hits `PASS` / `MARGINAL` / `FAIL`, one-hot on the rubric's verdict (the count and its ratio are exact); label `PASS` / `FAIL`, its P(pass). `unsettled` is the mass of buckets that straddle a line — never guessed into either side. `null` for a label choice / levels without `pass.labels` (no verdict) |

An **aggregate level's** `detail.unit` is its rule's result — what the
formula of [§ Aggregation](#aggregation--optionsaggregate) computed and
judged, nothing more: `{type, point, rule}` for a rating, `{type, point,
censored, rule}` for hits (`point` the kept member's, a mean's — unrounded —
or a sum's; a mean / sum is censored when any member is; text adds
`best_ratio`, the kept member's or the members' highest), and for a label
`{type, kind, point, distribution, bands, rule}` — the distribution and
P(pass) its rule read: the kept member's own under `any` / `worst`, the
members' mixture under `mean`; a value `{type, format, value, found, rule}`
— the kept member's (`any`: the first that found it, `worst` / `all`: the
first that did not). No level combines distributions or
probabilities beyond that: a rating or hits level carries no distribution
and no `bands` of its own.

A **guided** hits, label or value answer combined by `any` / `all`
([§ How each answer type is guided](#how-each-answer-type-is-guided)) is
reported the same way: its unit is the kept call's, tagged with that rule
(`all` reads as `worst`) — on the page's own `items[]` entry too, the one
place an item's `detail.unit` carries a `rule`. A guided **`mean`** is no
level: its calls POOL into one answer (rule C), so its unit is one answer's,
untagged — a readout pool's averaged distribution and its bands, a reasoned
pool's stated answer (a point; a label one-hot). Its calls' own units are in
`detail.reference.calls[].unit` (an adaptive escalation's in
`detail.reference.escalation_calls[].unit`). A guided rating's unit is never
tagged: the kept call's, or the pool's (a reasoned pool's distribution the
calls' measured mixture).

**`detail.aggregate.units`** hands every counted member's unit up
UNCHANGED, by member label (`item n`, `document n`), beside `values`. A
member that is itself a level — a document aggregated over its pages —
carries its own members' units under `units`, nested, so a documents-level
result holds every page's unit:

```json
"unit": {"type": "hits", "point": 4, "censored": false, "rule": "sum"},
"aggregate": {"rule": "sum", "level": "documents", "from": null,
  "values": {"document 0": 3, "document 1": 1},
  "units": {
    "document 0": {"type": "hits", "point": 3, "censored": false, "rule": "sum",
                   "units": {"item 0": {"type": "hits", "point": 1, "censored": false,
                                        "distribution": [{"lo": 1, "hi": 1, "p": 1.0}],
                                        "bands": {"PASS": 1.0, "MARGINAL": 0.0, "FAIL": 0.0}},
                             "item 1": {"type": "hits", "point": 2, "…": "…"}}},
    "document 1": {"type": "hits", "point": 1, "censored": false,
                   "distribution": [{"lo": 1, "hi": 1, "p": 1.0}],
                   "bands": {"PASS": 1.0, "MARGINAL": 0.0, "FAIL": 0.0}}}}
```

So every unit's own data reaches the result and the stored job, and a
reference keeps the whole result its creation observed, unit included
(`record.criteria[name].observed.detail.unit`,
[§ `GET /references/{reference_id}`](#get-referencesreference_id)). Every
level's point, its verdict (a text hits one through its `best_ratio`) and a
label level's distribution can be computed again from `aggregate.units`
alone: if an aggregate formula proves wrong, a stored result carries what
the corrected one needs. A level's confidence is computed from its members'
confidences, and a unit's reason and detail are its own: those are in
`items[]` (each page's entry), not in `aggregate.units`. Its numbers are
stored to 4 decimals, each on its side of its criterion's lines (below), so
a level computed again from them is exact to that precision. A one-page
document passes its page's unit through unchanged; a level whose other
members errored or were skipped is a level all the same (its `detail.unit`
the rule's result, tagged with the rule — a mean of one is its point).

* **The verdict reads the point.** A unit's `distribution` and `bands` are
  reports of what was measured — a readout's probabilities, a logprobs or
  sampling measurement, one point for a stated answer, a text count or a cv /
  detector score.
* **Never null** — `score: false` included (it only leaves the overall):
  every unit and every level carries its `detail.unit`; a label without a
  verdict carries its point and distribution, with `bands` `null`.
* **Stored numbers keep their side of each line.** A point, a mean score, an
  `overall_score` is stored rounded to 4 decimals on the SAME side of every
  line of its criterion as the exact value: a mean of 6.99996 stores 6.9999
  (MARGINAL), never 7.0. So the verdict always agrees with the stored number.
  Unguided llm, cv, detector and text hits units keep integer scores and
  counts; a mean, a text rating's closeness and a guided `combine: mean` of
  reasoned calls carry decimals.

Who writes it: for a unit, the scheduler
(`units.attach` — evaluators never write it); for an aggregate, the `unit`
rebuilt key from the level's result (`units.combine`), and `aggregate.units`
from each member's (`units.handed_up`). Declared once, `units.UNIT_DETAIL`
(served as `GET /answer-types` → `result.unit`, generated as
`$defs.unit_detail`, a union on `type`), and every type's `detail` lists
`unit` (`ref unit_detail`). `GET /answer-types` → `unit` and
`GET /criterion-types` → `answer.unit` say the same in one paragraph.

### Text across pages — `scope: "document"`

A `text` criterion searches one page at a time by default (`options.scope:
"page"`), so a phrase broken over a page break is on neither page. With
`options.scope: "document"` the unit is **(criterion, document)**: the
document's pages' text layers (under the criterion's `options.ocr`) are joined
in page order and searched as one string.

* **The separator is one space.** Each page's text is stripped of its own
  leading and trailing whitespace and the pages are joined with `" "`, so the
  last word of one page and the first word of the next stay two words (nothing
  is glued into a new token), and a phrase running over the break reads as it
  would mid-page. A word **hyphenated** across the break (`installa-` /
  `tion`) is not rejoined — `fuzzy` still finds it.
* **Hits map back to their pages.** Each hit's character offsets are mapped
  to the page they landed on; a hit that crosses the break is split into one
  part per page, so every region carries the right item. On an OCR'd page the
  parts resolve to line polygons (`source: "ocr"`); on a native PDF page to
  PyMuPDF word boxes (`source: "pdf-text"`, by word-span reconstruction for
  every match mode — a literal `search_for` cannot find half a phrase).
* **Only the documents level aggregates.** There is no pages level (each
  document is one unit); `aggregate_used` says so with `"pages": null` and a
  `note`.
* **Documents are never joined to each other** — two photos are two
  documents, and a phrase split across them does not match.
* The joined text is stored as `text.d{i}.<key>.json` (see
  [§ The text a criterion searched](#the-text-a-criterion-searched)).

### Scores per item, and overall

Each item gets its own weighted score and verdict (`items[]` at the top of
the result), from that item's per-criterion unit results with the usual
weighting rules; a document-scope criterion has no per-item result and is
listed in that item's exclusions as `scope: document`. The **overall** score
and verdict (`assessment.overall_score` / `overall_verdict`, and `verdict`)
come from the **aggregated** criterion results (`analysis/weighting.py`):

* Each counted criterion contributes its score **normalised onto the
  default bands** — the piecewise-linear map of its own pass block's bands
  onto PASS 7-10, MARGINAL 4-7 and FAIL 1-4 — times its weight. At the
  default block (every cv and detector criterion, and every rating without a
  pass block) that is the score itself, and so it is for a hits, label or value
  score (10 / 1) and a text rubric's 1-6. A criterion with `pass.min` 9 that
  scored 8 is MARGINAL, and contributes 6.4 — inside the default MARGINAL
  band, never a PASS-band 8.
* `overall_score` = Σ normalised × weight ÷ Σ weight, **unrounded** (7, 7, 6
  → 6.6667), computed exactly (a weight as sent: `0.1` is one tenth) and
  stored on its verdict's side of each default line (a mean of 6.99996 stores
  6.9999, MARGINAL).
* `overall_verdict` is that mean's band under the DEFAULT bands (PASS from 7,
  MARGINAL from 4) — there is no request-level pass block.
* `weighted_score_breakdown` is `{formula: "sum(normalised * weight) /
  total_weight", total_weight, weighted_sum (Σ normalised × weight),
  final_score (= overall_score), partial, excluded, per_criterion: {name:
  {score, normalised, weight, contribution}}}` — `contribution` is normalised
  × weight.

---

## Request

One request, accepted two ways, parsed into ONE pydantic model
(`api.schemas.AssessRequest`) — so a JSON caller and a multipart caller can
never be treated differently.

To check a request WITHOUT submitting it — its criteria, references and model,
every rule below, with no document, no job and no model call — send the same
JSON body without its documents to
[`POST /assess/validate`](#post-assessvalidate): a 200 says what `/assess`
would run, a refusal is `/assess`'s own 400 / 409, byte for byte.

**JSON** (`Content-Type: application/json`):

```json
{
  "documents": [
    {"type": "base64", "data": "<base64>", "filename": "invoice.pdf"},
    {"type": "url", "data": "https://example.com/roof.jpg"},
    {"type": "text", "data": "Notice to Owner …"}
  ],
  "criteria": [ … ],
  "references": ["r1a2b3c4d5e6f"],
  "model": "muse-glimmer"
}
```

`model` is optional — the job's model, a registry id from `GET /models`, used
by every `llm` criterion (and `cv` llm fallback) without its own
`options.model` and by the `auto` selection call. Omitted: the registry
default. Unknown or unavailable is a 400 listing the valid ids; what each
criterion's effective model can do is checked at submit (see
[§ Models](#models)).

There is **no request-level `mode`**. How a model answers — reasoned, a
fast one-token readout ([§ Fast mode](#fast-mode--a-one-token-readout)), or
that readout escalated when unsure
([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)) — is each `llm`
criterion's `options.mode`. `model` has a job default because
job-wide calls (the `references: "auto"` selection) need a model; nothing
job-wide has a mode. A top-level `mode`, in a JSON body or as a multipart
field, is a 400: *mode is per criterion: set options.mode on each llm
criterion. A request has a `model` default because job-wide calls (the
references "auto" selection) need one; nothing job-wide has a mode*.

`references` is optional — stored worked examples to show the vision model
beside each criterion that has `options.reference` (a criterion without it is
not guided, and a request listing references with no such criterion is a
400): a list of reference ids, `"auto"`, or `{"auto": true, "tags": [...],
"tags_match": "all" | "any"}`. See [§ References](#references).

`documents` is the list, in order; every page of every document is one
[item](#documents-pages-and-items). `{"document": {…}}` is still accepted as
the one-item shorthand; sending **both** `document` and `documents` is a 400
(`send either 'document' (one) or 'documents' (a list), not both`), and so is
sending neither.

| `type` | `data` is | Notes |
|---|---|---|
| `base64` | the file, base64-encoded | |
| `url` | an `http(s)` URL | Fetched **at submit** (the item cap needs the bytes — a PDF counts its pages), after the SSRF check (`common.net`: private, loopback and link-local addresses refused). Redirects are not followed. 400 when blocked, 502 when the fetch fails (a redirect included) |
| `text` | the document text itself | Treated as a `.txt`, UTF-8; its filename is `inline.txt` |

`filename` is optional and only recorded in `documents[i].filename`.

**Multipart** (`Content-Type: multipart/form-data`):

| Field | Required | Description |
|---|---|---|
| `file` | at least one `file` or `text` | A document. **Repeat the part** for more documents |
| `text` | at least one `file` or `text` | Inline text, same as the JSON `type: "text"`. Repeatable; an empty one is a 400 |
| `criteria` | no | The same JSON array as the JSON body's `criteria`, as a string, **once** — it covers every document. Omitted: with explicit `references`, the references' criteria ([inherited](#inheritance-auto-and-optionsreference)); otherwise the four default quality criteria. The form parser does not fill the defaults in itself, so the model can tell "omitted" from "sent" |
| `references` | no | **Once**: a JSON array of reference ids, the word `auto`, or the JSON `{"auto": true, …}` object |
| `model` | no | **Once**: the job's model, a plain registry id (`muse-glimmer`) — same as the JSON `model` |

The documents are taken in **form order**, `file` and `text` parts
interleaved exactly as sent (note that a client building the form from
separate "files" and "fields" maps — httpx's `files=` / `data=`, for one —
may put every plain field first).

Any other form field is a 400 (*Unknown form field(s) ['ocr']; expected
'file' parts and/or 'text' fields, and 'criteria'*). A `Content-Type` that is
neither JSON nor multipart is **415**.

### `CriterionInput`

The top level holds only what every type shares; everything type-specific is
in `options`:

| Field | Type | Default | Description |
|---|---|---|---|
| `name` | string (1–200, `CLASSIFIER_CRITERION_NAME_MAX_CHARS`) | — | The criterion. Unique in the request. For `text` it is also the default `pattern`; for `cv` it is matched against the OpenCV registry; for `detector` it is the text prompt |
| `key` | string (1–200, stripped) \| null | `null` | Used **only** to find reference examples: a keyed criterion is guided by the reference criteria with the same key (case-insensitive), whatever either is named, and never falls back to its name — see [§ How a criterion finds its examples](#how-a-criterion-finds-its-examples--the-matching-order). Never shown to the model; results, `depends_on` and prompts stay on `name`. May repeat in a request; unique within one reference. Echoed on each result entry |
| `type` | `llm` \| `text` \| `cv` \| `detector` | `llm` | The evaluation path — see below |
| `weight` | number > 0 | `1` | Relative weight in the overall score |
| `depends_on` | string \| null | `null` | Another criterion that must **PASS** first — one with a verdict of its own (`score: false` is fine; a label choice / levels without `pass.labels` has none) — see [§ Dependencies](#dependencies) |
| `score` | bool | `true` | Whether the criterion counts toward the overall weighted score and verdict; `false` leaves it out and changes nothing else (it is judged and reported in full) — required by a label choice / levels without `pass.labels`, which has no verdict to count — see [§ Left out of the overall](#left-out-of-the-overall--score-false) and [§ Answers](#answers--optionsanswer) |
| `options` | object | `{}` | Per type, below. `GET /criterion-types` serves each type's JSON schema, resolved defaults and caps |

| `type` | `options`, with defaults |
|---|---|
| `llm` | `hint` (`quality` \| `presence` \| `auto` — a rating's rubric; default `null`, which a rating resolves to `auto`; any hint on a hits, label or value answer is a 400), `boxes` (default off — the [bounding-box loop](#the-llm-enforcement-loop): `true` ≡ `{}`, every default, or an object of the loop's own settings — `mode` (`reasoned` \| `fast`, unset = `reasoned`), `max_attempts` (default and cap `CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS`; may be lowered, never raised), `refine` (`grid` \| `marks`), `verify_partial` (bool), `verify_min_span` (0–1), each unset = the service default (off); `false` / absent = no loop; refused with hint `quality` — see [§ The box loop's options](#the-box-loops-options--per-criterion)), `ocr` (`auto` \| `always` \| `never`, default `auto` — the text layer sent with the prompt), `reference` (the criterion is guided by the request's references only with it: `true` ≡ `{}` the defaults, or `{criterion, combine, boxes}` — its `boxes` the loop's reference settings — [§ References](#references); only with `references`), `model` (a registry id from `GET /models`; default: the request's `model`, else the registry default — [§ Models](#models)), `mode` (`reasoned` \| `fast` \| `adaptive`; default `null` = `reasoned` — `fast` is a one-token readout on a model with a `fast` block, [§ Fast mode](#fast-mode--a-one-token-readout); `adaptive` is that readout, escalated to the escalation model's reasoned call when unsure, [§ Adaptive mode](#adaptive-mode--escalate-when-unsure)), `escalate_below` (0–100, `adaptive` only; default `null` = the model's `fast.escalate_below.<answer type>[.<label kind>]`), `answer` (default `null` = the 1-10 rating at the default bands; or `{"type": "rating", "pass": {"min", "marginal_min"}}` — its own PASS / MARGINAL lines; `{"type": "hits", …}` — a count; `{"type": "label", "kind": "yesno" \| "choice" \| "levels", …}` — one label; `{"type": "value", "format": "text" \| "number" \| "date"}` — the value read off the page (PASS when found); judged by its pass block (a choice / levels without one has no verdict), in any mode — [§ Answers](#answers--optionsanswer)), `aggregate` |
| `text` | `pattern` (default: the name; max 500 characters), `match` (`contains` default \| `exact` \| `regex` \| `fuzzy`), `case_sensitive` (`false`), `fuzzy_threshold` (`0.85`, 0–1), `ocr` (`auto`), `scope` (`page` default \| `document` — [text across pages](#text-across-pages--scope-document)), `aggregate`, `answer` (default `null` = hits, `pass.min` 1; or `{"type": "hits", "pass": {"min": N}}` — N 1 to `CLASSIFIER_HITS_CAP` (1000), the matches it needs to PASS; or `{"type": "rating"}` — how close its best match comes, 1-10 — [§ `text` criteria](#text-criteria)) |
| `cv` | `fallback` (`detector` \| `llm`) — what answers when no OpenCV detector matches the name. Default: `detector` when `DETECTOR_URL` is configured on this container, `llm` otherwise. `reference` and `model` (only when the llm fallback is what answers — `model` picks the fallback's registry model). `aggregate` |
| `detector` | `threshold` (0–1, default `DETECTOR_MIN_SCORE`), `aggregate` |

`aggregate` is on every type — a rule (`any` \| `worst` \| `all` \| `mean` \|
`sum`) for both levels, or `{"pages": rule, "documents": rule}`; the rules
it takes are its answer type's (`sum` adds hits only). Defaults and meanings:
[§ Aggregation](#aggregation--optionsaggregate).

**Validation** — every one is a **400 at submit**, naming the field, and
nothing is queued:

* an unknown key, at a criterion's top level or in its `options` (a box-loop
  setting outside `options.boxes` / `options.reference.boxes` included:
  `criteria.0: options.refine: Extra inputs are not permitted`), a value of
  the wrong type (options are strict: `"2"` is not an integer, `"yes"` is not a boolean), an `aggregate` that is not a
  rule or a `{pages, documents}` object, a rule its answer type does not
  take (`options: aggregate 'sum' is not a rating rule (scores do not add): a
  rating answer is …`), or a value past a cap
  (`criteria.0: options.boxes.max_attempts: max_attempts 9 exceeds this
  server's cap (CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS=3)…`);
* `options.reference.boxes` with the loop off
  (*options.reference.boxes guides the bounding-box loop, which runs only with
  options.boxes …*); hint `quality` with `options.boxes` (*options.boxes
  locates the feature, and hint 'quality' asks how good the page is, which has
  no location …*); `boxes.verify_min_span` outside 0–1, a `boxes.refine`
  other than `grid` / `marks`, a `boxes.mode` other than `reasoned` / `fast`;
  `boxes` on a `text` / `detector` / `cv` criterion is an unknown key, and
  `options.reference.boxes` on a `cv` criterion is refused by name (its llm
  fallback never locates) — [§ The box loop's options](#the-box-loops-options--per-criterion);
* `options.boxes.mode: "fast"` on an effective model with no `fast` block
  (*criterion 'X' has options.boxes.mode 'fast', and its model 'muse-glimmer'
  (the registry default) has no `fast` block in models.yaml — the fast box
  loop turns its reasoning off; fast-capable vision models: ['qwen3.8-solo'] …*) —
  [§ The LLM enforcement loop](#the-llm-enforcement-loop);
* an unusable text pattern (empty, over 500 characters, an invalid regex),
  compiled through the matcher's own path;
* duplicate names; a `depends_on` naming an unknown criterion, itself, or a
  criterion without a verdict (a label choice / levels without `pass.labels`:
  *criterion 'b' depends_on 'which', which has no verdict (a choice / levels
  without pass.labels), so nothing could satisfy the dependency; …*) — a
  `score: false` target is fine; a dependency cycle (`dependency cycle: a ->
  c -> b -> a`); a blank `key` or one over 200 characters (a repeated key is
  fine here — it is unique only within a reference);
* a `detector` criterion (or a `cv` one with an explicit `fallback:
  "detector"` and no OpenCV match) when `DETECTOR_URL` is empty;
* every reference rule — `options.reference` on a criterion the model does
  not answer, or with no `references`; `references` with no criterion that
  has `options.reference`; a bad
  `references` list; and the
  store-checked ones (unknown ids, a reference not ready — **409**, an
  inheritance conflict). The full table is in
  [§ References](#refusals-at-submit);
* an unknown or unavailable `model` / `options.model` (the message lists the
  valid ids), `options.model` on a `cv` name an OpenCV detector or the
  detector service answers, and what an effective model cannot do: a
  text-only model with `options.boxes`, with `references`, as a `cv` llm
  fallback, as the job model of `references: "auto"`, or on a photo with no
  OCR; a model with fewer than 2 images per prompt with `references` — see
  [§ Models](#models);
* `mode` in the wrong place, each named: at the request's top level (above);
  at a criterion's top level (*mode belongs in options: options.mode on an
  llm criterion (reasoned | fast | adaptive)*); `options.mode` on a `text`,
  `detector` or `cv` criterion (*only an llm criterion has a mode …* — a `cv`
  llm fallback always runs reasoned); a value other than `reasoned` / `fast`
  / `adaptive` / `null`; `options.mode: "fast"` or `"adaptive"` on an
  effective model with no `fast` block, naming the mode, where that model
  came from (`options.model`, the request's `model` or the registry default)
  and the fast-capable ids (*criterion 'X' has options.mode 'fast', and its
  model 'muse-glimmer' (the registry default) has no `fast` block in
  models.yaml — its reasoning cannot be turned off; fast-capable models:
  ['qwen3.5-4b', 'qwen3.8-solo'] …*; for adaptive it adds *(adaptive starts
  with the fast readout)*) —
  [§ Fast mode](#fast-mode--a-one-token-readout);
* the adaptive rules ([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)):
  `options.escalate_below` (an integer 0–100) on a criterion whose mode is not
  `adaptive` (*escalate_below is the adaptive mode's threshold …*) or on a
  `text` / `detector` / `cv` criterion (*only an llm criterion with
  options.mode 'adaptive' has an escalation threshold …*); an adaptive
  criterion while the escalation model is unavailable (*… the escalation
  model 'x' (CLASSIFIER_ESCALATION_MODEL; GET /models escalation) is
  unavailable: …*); an adaptive criterion whose escalation model is text-only
  on a photo with OCR off or `options.ocr: "never"` (named `(escalation model
  'x')` in the text-only refusal above);
* the answer rules ([§ Answers](#answers--optionsanswer), *Refusals* — each
  ends with the type's accepted schema): a malformed `options.answer` (an
  unknown type or kind, a key the type does not take, a `pass` that is not
  an object or names another type's key, a rating line outside 1-10 or
  `marginal_min` above `min`, a hits `pass.min` / `up_to` outside 1 to
  `CLASSIFIER_HITS_CAP`, a blank, too long or multi-line label, fewer than 2
  labels, more than `CLASSIFIER_ANSWER_MAX_LABELS`, labels and meanings over
  12 000 characters together, a repeated label), a `pass.labels` that names
  an unknown label, one twice, every label or none; a `choice` / `levels`
  without `pass.labels` under `score: true` (no verdict to count), `up_to`
  under `pass.min` or with a `mean` level; any `hint` (`auto` included) with
  a hits, label or value answer,
  or `boxes` on hits or a `choice` / `levels`; `label`, `value` or `up_to` on a
  `text` criterion, `options.answer` on a `detector` / `cv` one; a value's
  `pass`, an unknown `format` or `debias`; a rule its
  answer type does not take (`sum` on a rating, a label or a value, `mean` on a value; a `choice`
  without `pass.labels` with `any` / `worst` / `all`); `options.reference` on a hits or
  label answer; `mode: "adaptive"` on a rating with its own pass block and
  no `options.escalate_below`; and, in fast / adaptive, a label the readout
  could misread (a readout letter beside 11 or more labels, a digit under
  digits, a number the codes could take), more than 900 labels, or a hits
  count that needs more than one digit (no `up_to`, or one over 9) on a
  model without `fast.prefill`.

Each result echoes `options_used`: the options after defaults and caps, so
`pattern` shows the name it defaulted to. An `llm` criterion's `boxes` is
always there: the full resolved loop object `{mode, max_attempts, refine,
verify_partial, verify_min_span}` (`mode` `"reasoned"` when unset,
`max_attempts` the cap it was held to) with the loop on, `null` with it off;
and `reference` exactly when the criterion is guided — `{criterion, combine,
boxes}`, its `boxes` the resolved `{ask, refine, verify, text}` (the steps
and `text` `false` under `boxes.mode` fast) with the loop on, `null` with it
off: each the criterion's value, else this container's
service default — the value the loop ran with (or would have, had it run).
`options.model` appears there only when sent; the model that
actually answered is `detail.model`. `options.mode` too appears there (and as
`detail.mode`) only when sent, so a criterion without it echoes exactly what
it always did; so does `options.escalate_below` (the threshold that ran,
when it was not sent, is `detail.escalation.threshold`). None of
`options.model`, `options.mode` and `options.escalate_below` is part of a
criterion's identity — a reference saved under one model guides the same
criterion on any other, and an explicit `mode: "reasoned"` is the same
criterion as no mode. `options.answer` is ALWAYS there on an `llm` and a
`text` criterion, in its canonical resolved form with every default filled
in (a rating's pass lines, hits' `pass.min`, labels trimmed, each `{"label",
"means"}`, `pass.labels` in label order, yesno's default filled in when
judged — [§ Answers](#answers--optionsanswer)) — a valid input — and it IS
part of the identity in that form; the criterion type's null resolution
(`{"type": "rating"}` on llm, `{"type": "hits"}` on text) equals unset.

### The four types

| `type` | Answered by | Cost |
|---|---|---|
| `llm` | One vision-model call per item — that page's image + its text layer, the rubric for its `hint`. With `options.boxes` the enforcement loop runs after, on that page. Guided by [references](#references), one call per example group instead. With `options.mode: "fast"`, one one-token readout per item instead ([§ Fast mode](#fast-mode--a-one-token-readout)); with `"adaptive"`, that readout and — only when it is unsure — one reasoned call on the escalation model ([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)). With a hits, label or value `options.answer`, a count or one label instead of a 1-10 score ([§ Answers](#answers--optionsanswer)) | 1 call per item (adaptive: 1, or 2 when it escalates; a fast hits count on a model with `fast.prefill`: + up to `fast.prefill.max_calls` short continuations; + up to 4 per loop attempt (5 with `boxes.mode` fast and `verify_partial`); guided: `max(#PASS-side, #FAIL)` examples) |
| `text` | `common.documents.match_text` over its text layer (native or OCR'd) — its hits, or how close its best match comes ([§ `text` criteria](#text-criteria)) | none |
| `cv` | A registered OpenCV detector on the working image (in a worker thread). With no match, its `fallback`: the detector (scored from boxes) or the llm (default llm options: hint `auto`, no boxes, ocr `auto`). `method` says which answered, and `reason` says a fallback was used | none, or the fallback's |
| `detector` | The open-vocabulary detector service, one call per item with the name as the label, scored from the boxes | one detector call per item |

### `text` criteria

Deterministic, free (no tokens), and exact about *where* a phrase was found.

| `match` | Semantics | Use it for |
|---|---|---|
| `contains` | Substring anywhere (metacharacters are literal) | The default; known exact wording |
| `exact` | Whole word / whole line, word-boundary anchored | `"Total"` must not match `"Subtotal"` |
| `regex` | Python `re.search` | Case numbers, dates, dollar amounts |
| `fuzzy` | Best sliding-window similarity (`difflib`) over words | **OCR'd text**, where `Notice to Owner` arrives as `Notlce to 0wner` |

A text criterion answers in **hits** — the default: its matches, counted
exactly and judged against `options.answer.pass.min` (default 1) — or in a
**rating**, how close its best match comes, 1-10 (`options.answer: {"type":
"rating"}`; [§ Answers](#answers--optionsanswer)). `label` and `up_to` are 400s on text (a search has no label distribution,
and counts every match exactly).

**Hits** — the rubric (its scores are the scale's, so a near miss of 4-6 is
MARGINAL):

| Situation | Score | Verdict | Reason |
|---|---|---|---|
| Found, `count >= pass.min` | `10` | PASS | `Found 2x via contains match.` (fuzzy adds ` (best ratio 0.91)`) |
| Found, but under `pass.min` (`pass.min` 2 or more) | fuzzy: `6` (its matches reach the threshold); otherwise `1` | MARGINAL / FAIL | `Found 1x via contains match, under min 2.` |
| `fuzzy` near miss — no window reaches `fuzzy_threshold`, best ratio ≥ 0.5 | `1`–`6`, scaled between the 0.5 floor and `fuzzy_threshold` | FAIL / MARGINAL | `Best fuzzy match scored 0.80, below the 0.85 threshold.` |
| Not found (or a fuzzy ratio below 0.5) | `1` | FAIL | `'Net 30' not found in 445 characters of document text (contains match, min 1).` |
| The text layer is empty | `1` | FAIL | names the `ocr` setting |

`score: false` changes none of it (it only leaves the overall). A hits
aggregate combines COUNTS — `sum`
adds them (the default at both levels), `mean` averages them (may be
fractional), `any` / `worst` keep the member with the most / fewest hits — and
judges the level's count by the same rubric
([§ Aggregation](#aggregation--optionsaggregate)).

**Rating** — the closeness of the best window, unrounded:

| Best match | Score |
|---|---|
| `fuzzy`, ratio `r` at or over the threshold `t` | `7 + 3·(r − t)/(1 − t)` — 7 at the threshold, 10 at an exact match (t 0.85: 0.85 → 7, 0.88 → 7.6, 0.90 → 8, 0.95 → 9, 1.0 → 10) |
| `fuzzy` near miss (`r` under `t`, at least 0.5) | the near-miss score above, 1-6 (t 0.85: 0.84 → 6, 0.70 → 4) |
| `fuzzy` under 0.5; `contains` / `exact` / `regex` not found | `1` |
| `contains` / `exact` / `regex` found | `10` |

The score is judged by the criterion's rating pass block (`options.answer.pass`,
default 7 / 4): with `pass.min` 9 a match at the threshold (7) is MARGINAL,
with `pass.min` 5 a near miss of 5-6 PASSes. The ratio and the threshold count
as the decimals shown, so at t 0.85 a ratio of 0.87 is exactly 7.4, and a
`pass.min` of 7.4 PASSes it. The reason is `Found 1x via fuzzy match (best
ratio 0.88, threshold 0.85): closeness 7.6.` at or over the threshold, else
the hits reasons at min 1. A rating aggregates by `any` (the default at both
levels), `worst` / `all` or `mean` — `sum` is a 400 (scores do not add).

`confidence` is 100 for native text, the OCR confidence ×100 for recognised
text, and 0 when there is none. `detail` carries the match record, for both
answer types:

```json
"detail": {
  "metric": "count", "value": 1,
  "found": true, "count": 1, "best_ratio": 0.8571, "mode": "fuzzy",
  "pattern": "Notice to Owner",
  "snippets": [{"text": "…33601 NOTICE TO OWNER Under Florida law…", "ratio": 0.8571}],
  "searched_chars": 577,
  "case_sensitive": false, "pass_min": 1, "fuzzy_threshold": 0.85, "text_source": "ocr",
  "unit": {"type": "hits", "point": 1, "censored": false, "distribution": [{"lo": 1, "hi": 1, "p": 1.0}],
           "bands": {"PASS": 1.0, "MARGINAL": 0.0, "FAIL": 0.0}}
}
```

`pass_min` is the hits threshold that judged the record (`null` for a
rating); `found` is `count >= pass_min` (a rating: a count of 1 or more). A rating keeps `metric` `count` and `value`
the hit count; its closeness is the entry's `score` and `detail.unit.point`
(`{"type": "rating", "point": 7.6, …}`). Under a hits `mean` / `sum` the
record is the level's own whole match record — `count` the combined count, a
mean's stored on its side of `pass_min` — and `aggregate.units` holds each
member's unit ([§ Units and distributions](#units-and-distributions--detailunit)).

The same keys come back when there was no text to search at all (`found:
false`, `count: 0`, `searched_chars: 0`), so a consumer never special-cases it.
The exact text searched is not inlined — it is linked, as
`artifacts.text` (see [§ The text a criterion searched](#the-text-a-criterion-searched)).

### Scoring rubrics (`llm`)

| `hint` | Score mapping | Verdict thresholds |
|---|---|---|
| `quality` | 1-10 quality level | 1-3 = FAIL, 4-6 = MARGINAL, 7-10 = PASS |
| `presence` | 10=clearly present, 5=uncertain, 1=clearly absent | 7-10 = PASS, 4-6 = MARGINAL, 1-3 = FAIL |
| `auto` | LLM infers from name | Same thresholds |

A fast criterion (`options.mode: "fast"`, and an adaptive one's readout — its
escalation is asked the rubric above) is asked the same rubric moved down
one, on the digits 0-9 (score = digit + 1: 0-2 FAIL, 3-5 MARGINAL, 6-9 PASS;
presence 9 / 4 / 0), so its score and verdict use these same thresholds —
[§ Fast mode](#fast-mode--a-one-token-readout).

A rating with its own pass block (`options.answer.pass`) is asked the same
rubric — the prompts do not move — and judged by its own lines. A hits or
label answer has no rubric: a count is asked as a count, a label by its list
and meanings, a value by its format; ANY `hint` is a 400 on it (`auto`
included — unset, `options_used` carries no `hint`; on a rating, unset is
`auto`), and it is judged PASS / FAIL by its pass block (a value: found)
([§ Answers](#answers--optionsanswer)).

### Built-in `cv` detector names

| Names | Technique | `detail.metric` | Other `measurements` | `state` |
|---|---|---|---|---|
| `sharpness`, `is sharp`, `is blurry` | Laplacian variance | `laplacian_variance` | — | — |
| `exposure`, `proper exposure`, `is exposed` | Mean pixel intensity | `mean_intensity` (0-255) | — | `underexposed` / `normal` / `overexposed` |
| `has trees`, `has vegetation`, `has greenery`, `has plants` | HSV green masking | `green_ratio` | `green_px`, `total_px` | — |
| `has sky` | Upper-region blue/grey analysis | `sky_ratio` (of the top band) | `sky_px`, `blue_px`, `grey_px`, `analysed_px` | — |
| `has faces`, `has people`, `has person` | OpenCV Haar cascade | `faces_count` | `faces_high_count`, `faces_low_count` (null when the loose pass did not run) | `high_confidence` / `low_confidence` / `none` / `unavailable` |
| `has water`, `has pool`, `has swimming pool` | Blue/teal hue + flat-texture | `water_ratio` | `water_px`, `total_px`, `blue_blobs_count`, `candidates_count`, `flat_count`, `rejected_textured_count` | — |
| `has text`, `has text regions`, `has writing` | Sobel edge density per block | `dense_block_ratio` | `dense_blocks_count`, `total_blocks_count`, `text_regions_count` | — |

**A `cv` result is structured.** The sentence a person reads is `reason`;
the numbers are in `detail`, in the same shape for every detector:

```json
"sharpness": {
  "status": "ok", "method": "cv", "score": 9, "verdict": "PASS", "confidence": 100,
  "reason": "Laplacian variance: 412.3 (threshold: 100.0)",
  "detail": {
    "detector": "check_blur",
    "metric": "laplacian_variance", "value": 412.3141,
    "measurements": {"laplacian_variance": 412.3141},
    "thresholds": {"pass_at_or_above": 100.0, "full_score_at": 300.0},
    "parameters": {},
    "image": {"width": 1000, "height": 750, "frame": "working", "working_scale": 0.2334}
  }
}
```

| Key | What it is |
|---|---|
| `detector` | The OpenCV function that ran (`GET /cv-detectors` maps names to it) |
| `metric`, `value` | The headline number and its name — the same two keys on every detector, so pages and jobs compare without knowing which detector ran. Always equal to `measurements[metric]` |
| `measurements` | Everything the detector counted. Names carry their unit: `*_ratio` is 0-1, `*_px` pixels, `*_count` a count. Floats are rounded to 4 decimal places |
| `thresholds` | The lines that decide the verdict: `pass_above` / `marginal_from` for the coverage detectors, `pass_at_or_above` / `full_score_at` for sharpness, `normal_min` / `normal_max` for exposure |
| `parameters` | The config values it measured with — HSV ranges, block sizes, cascade settings — so a result says how it was produced |
| `state` | A categorical outcome, where the detector has one |
| `image` | The frame every `*_px` figure is in: the **working** image the detector saw (≤1000 px on the long side), not the original page. Regions are rescaled to original pixels; measurements are not |

Per-item entries in the criterion's `items` carry the same `detail`. A
`cv` criterion answered by its `fallback` has the detector's or the model's
`detail` shape instead, and `method` says which.

**A `cv` score always sits inside its verdict's band** (PASS 7–10, MARGINAL
4–6, FAIL 1–3; [§ Verdict thresholds](#verdict-thresholds)): the detector's
curve decides the verdict, and `cv.result.cv_result` clamps its score into
that verdict's band — an exposure or sharpness PASS never scores under 7, a
coverage MARGINAL (vegetation at a green ratio of 8–15%, say) never over 6. No
cv unit's verdict moves (ZT-603 phase 3b); its score does, and so can what is
built from it — a `mean` aggregate's verdict, the member an `any` / `worst` /
`all` keeps among scores the clamp made equal, and the overall score and
verdict ([§ Deploying this version](#deploying-this-version)).

Names are matched exactly (case-insensitive), then by `difflib` at
`CV_NAME_FUZZY_CUTOFF` (0.8) so typos still land — `has textt` → `has text`.
Anything less similar uses the criterion's `fallback`. See `GET /cv-detectors`
for the live list.

### Result details — the same shape on every type

Every criterion's `detail` is declared, per type, beside the evaluator that
builds it (`@result_spec` on `llm_eval` / `text_eval` / `detector_eval` /
`cv_eval`), and `GET /criterion-types` serves the declaration as each type's
`result` block. Two keys are common to
every type, so the headline number reads the same whatever ran:

| Type | `metric` | `value` is | Other `detail` keys |
|---|---|---|---|
| `llm` | `score` | the model's score (a hits, label or value answer's is 10 / 1; **null** for a label choice / levels without `pass.labels`, which has no verdict) | `hint`, `model`, `image_sent`, `text_sent`, `confidence` (below) — under `adaptive`, of the call that answered; a hits, label or value `options.answer` has `answer` ([§ Answers](#answers--optionsanswer)) in place of `hint` and `confidence`, which are the 1-10 rating's; `mode` (`reasoned` \| `fast` — under `adaptive`, `fast` when the readout stood, `reasoned` when it escalated) only when `options.mode` was sent; `escalation` (the page's) and `escalations` (the tally over every page the result covers — "escalated on 2 of 5 pages") only under `options.mode: "adaptive"` ([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)); `reference` when the request listed references (below) |
| `text` | `count` | `detail.count`, the hits | the match record above; `scope`, `separator`, `items_with_hits` with `scope: "document"` |
| `detector` | `best_score` | `detail.best_score` | `detector_matches`, `min_score` |
| `cv` | per detector | `detail.measurements[metric]` | `detector`, `measurements`, `thresholds`, `parameters`, `state`, `image` — keys per detector in `GET /cv-detectors` |

Every type's `detail` also carries **`unit`** — the unit its verdict was
judged from: a unit's own point and distribution, or an aggregate level's
rule result with every member's unit in `aggregate.units` — never `null`
([§ Units and distributions](#units-and-distributions--detailunit)).

A `cv` criterion answered by its `fallback` has the `llm` or `detector`
shape; `method` says which. An errored or skipped criterion has `detail: null`.

**`detail.reference`** — on every llm-answered unit with `options.reference`
in a request that listed `references` — every answer type and every mode
(reasoned, fast, adaptive's readout and escalation), guided by the examples
that fit it ([§ How each answer type is guided](#how-each-answer-type-is-guided));
a criterion without `options.reference` has none — declared once as
`REFERENCE_FIELD` on the llm type's spec
(`analysis/result_specs.py`); a `cv` criterion answered by the llm fallback
has it too, through the llm shape:

```json
"reference": {
  "applied": true, "mode": "explicit", "combine": "any",
  "examples": [{"reference_id": "r1a2b3c4d5e6f", "criterion": "has a house",
                "expected": {"answer": {"type": "rating", "score": 10}, "score": 10,
                             "verdict": "PASS"}, "polarity": "pass",
                "region": "caller", "call": 0},
               {"reference_id": "r9f8e7d6c5b4a", "criterion": "has a house",
                "expected": {"answer": {"type": "rating", "score": 2}, "score": 2,
                             "verdict": "FAIL"}, "polarity": "fail",
                "region": "whole_page", "call": 0}],
  "calls": [{"call": 0, "images": 3, "score": 9, "verdict": "PASS", "confidence": 80,
             "verdict_probability": 0.97, "reason": "…", "chosen": true, "error": null}],
  "note": null, "calibration": "unguided"
}
```

A hits, label or value answer's rows and examples:
[§ How each answer type is guided](#how-each-answer-type-is-guided).

`applied: false` (empty `examples` / `calls`, a `note` saying why — no matching
reference, every matching one skipped because it does not fit, an empty `auto`
pool, a failed selection) when the criterion scored without an example. `examples[].call` is the call it was
shown in (`null` past the call cap); `calls[].images` counts the candidate.
`detail.reference` is **not** a stable key: under `mean` it is only in
`items[]`.
`calls[].verdict_probability` is that call's measured probability of its own
verdict (`null` when its model measures nothing — see `detail.confidence`).

**`detail.confidence`** — on every llm-answered unit that answers the 1-10
rating (a hits, label or value answer's measurement is its `detail.answer` and
`detail.unit` — [§ Answers](#answers--optionsanswer)): how sure the model was,
MEASURED the way its `models.yaml` entry's `confidence.method` says
(`llm/confidence.py`; [§ Confidence](#confidence--measured-then-calibrated)):

```json
"confidence": {
  "method": "logprobs", "source": "logprobs", "headline": "stated",
  "stated": 95, "stated_defaulted": false, "calibrated": null,
  "verdict_probability": 0.9812,
  "band": {"PASS": 0.9812, "MARGINAL": 0.0101, "FAIL": 0.0},
  "distribution": {"1": 0.0, "2": 0.0, "3": 0.0, "4": 0.0, "5": 0.0, "6": 0.0101,
                   "7": 0.0303, "8": 0.0505, "9": 0.1212, "10": 0.7792},
  "expected_score": 9.5, "entropy_bits": 1.1386, "certainty": 0.6572,
  "coverage": 0.99, "unresolved": [{"values": [1, 10], "mass": 0.0087}],
  "samples": null, "note": null
}
```

| Key | Meaning |
|---|---|
| `method` | What the entry is configured to measure: `logprobs` \| `sampling` \| `stated` — or `readout` for a fast criterion |
| `source` | What actually produced the signals — the method, or `stated` (the fallback) when it yielded nothing: no logprobs in the response, numeric `coverage` under `min_coverage`, no sample parsed. `note` says why. A scoring call never fails because of its measurement. `readout` for a fast criterion: the one-token readout IS the answer (a readout that yields nothing fails the unit instead — [§ Fast mode](#fast-mode--a-one-token-readout)) |
| `headline` | Which number the top-level `confidence` is: `stated` (shadow — the default) or `calibrated`; for a fast criterion `readout` (the readout's verdict-band probability) or `calibrated` (after the entry's `fast.calibration.rating`) |
| `stated` / `stated_defaulted` | The model's own 0-100 number (clamped); `stated_defaulted: true` when it omitted or garbled it and the 50 is ours. A fast criterion states nothing: `stated` is `null`, `stated_defaulted` `false` |
| `calibrated` | The entry's calibration curve at its signal (0-100), or `null` (no calibration, or the signal is unavailable on this answer) |
| `verdict_probability` | The probability mass on the reported verdict's band under the criterion's pass block (by default PASS 7-10, MARGINAL 4-6, FAIL 1-3) — a **lower bound**: `unresolved` mass that could land in two bands counts in neither |
| `band` | That mass for each band (`MARGINAL` 0.0 under a pass block with no MARGINAL band) |
| `distribution` | `"1"`..`"10"` → probability, renormalised over the mass that went to a number |
| `expected_score` / `entropy_bits` / `certainty` | Its mean, its entropy (0 = certain, 3.32 = uniform) and `1 - entropy / log2(10)` (unresolved mass split evenly) |
| `coverage` | The share of the score position's probability that went to SOME number, before renormalising (`1.0` for samples) |
| `unresolved` | `[{values, mass}]` — under a split-digit tokenizer a non-sampled `1` is 1 or 10; its split is unknown, so it is not guessed |
| `samples` | `sampling` only: `{asked, answered, agreement, stated_mean}` — `agreement` is the share with the majority verdict; else `null` |
| `note` | Why `source` or `headline` fell back, else `null` |
| `unseen_bound` | A fast criterion's block only: an estimate of the probability the digits missing from the returned top-k alternatives hold (`min(1 − coverage, (digits missing) × (smallest listed probability))` — one spelling per digit, so a heuristic, not a guarantee: [§ Models](#models), `max_unseen_mass`) — the probability cap's number |

With `source: "stated"` every distribution key is `null`. Under
`options.mode: "adaptive"` the block is the readout's (as for a fast
criterion) when the readout stood, and the escalation model's own
measurement (its `confidence.method` and headline) when it escalated. It is **not** a
stable key: under `mean` it is only in `items[]`; under `any` / `worst` /
`all` it is the chosen member's. A guided `combine: mean` POOLS its calls
(rule C): a reasoned pool's block is measured against the mixture of the
calls' distributions (shadow signals), its `stated` the winning band's
support in the calls' stated numbers and its `calibrated` the same in their
calibrated ones (the curve is never applied to a pooled number again; `null`
when not every call has one — the pool is then on the stated numbers, its
headline `stated` and its `note` saying so); a fast
/ adaptive readout pool's block is the averaged distribution's, its headline
confidence that average's mass on its verdict's band (its
`verdict_probability`), its reason the readout sentence over it. The logprob
payload
itself is never stored — `llm_calls` keeps `usage` and `finish_reason` only.

**Aggregates keep the shape.** When a criterion ran on more than one item or
document, its `detail` is still its type's shape, plus one block:

```json
"aggregate": {"rule": "any", "level": "documents", "from": "document 1",
              "values": {"document 0": 3, "document 1": 9}}
```

| Rule | `detail` |
|---|---|
| `any` / `worst` / `all` | The chosen member's detail, whole — its rebuilt keys excepted (below); `from` names it |
| `mean` | Only the type's **stable** keys — those that mean the same on every member (a `text` pattern, a `cv` detector's thresholds and parameters, an `llm` hint and `mode`) — plus `metric` and `value` = the mean of the members' values, and the rebuilt keys. For `cv` that is the mean measurement (e.g. mean `mean_intensity`), not the mean score. Per-member keys (`measurements`, `snippets`, `text_sent`, an adaptive unit's `escalation`) are in `items[]`. The stable keys are copied from the FIRST member: under `adaptive`, where one page may escalate and another not, `model`, `mode` and `image_sent` there are that member's — read each unit's in `items[]`, and the count in `escalations` |
| `mean` / `sum` of hits | `text`: ONE whole match record — `count` averaged / added, `best_ratio` the highest, `searched_chars` added, the first 8 snippets tagged `from` — with `from` `null`; an `llm` hits answer: the stable keys, `answer` rebuilt, `from` `null`. `values` holds each member's value |

**The table is one level's; the shape of the result follows both.** The
documents level keeps what the pages level made: under `any` / `worst` /
`all` the chosen document's own answer, whole — in the stable-keys shape when
that document's pages were combined by a judged `mean` (a one-page document
passes its page's full detail through). `score: false` changes no shape (it
only leaves the overall). A label without a verdict (a choice / levels
without `pass.labels`) keeps its first member's whole detail under `mean`
(`from` names it; `values` still holds every member's value), and a levels
one's `any` / `worst` keep the member they pick (the highest / lowest
level). So
`detail.aggregate.rule` alone does not say which shape a detail is — its keys
do: the stable-keys shape has the `aggregate` block and none of the
per-member keys (`text_sent`, `found` / `count` / `snippets` /
…, `detector_matches` / `best_score`, `measurements`). `classifier.schemas.json`
tells them apart the same way (`<type>_detail`) and admits each shape only
where the aggregator emits it ([`API_SCHEMAS.md`](API_SCHEMAS.md)).

A **rebuilt** key (`rebuilt: true` in [`GET /criterion-types`](#get-criterion-types);
today every type's `unit`, an adaptive `llm` criterion's `escalations` and
a hits, label or value answer's `answer`) is rebuilt from EVERY
counted member at every level, under every rule — never copied from the
chosen or the first member — so a criterion over five pages reads
"escalated on 2 of 5 pages" whichever page `any` / `worst` picked
([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)), a label
answer's `mean` reports the mixture of every page's answer
([§ Answers](#answers--optionsanswer)), and `unit` is the level's rule
result ([§ Units and distributions](#units-and-distributions--detailunit)). The combiner gets the
rule, the level, the criterion's resolved options and its `score`
(`result_specs.RebuildContext`). Skipped and
errored members are not counted, as in `values`.

`values` is always each member's `value`, by label (`item n` at the pages
level, `document n` at the documents level). A single member passes through
with no `aggregate` block. Each `items[]` entry's `detail` is that unit's own,
in the unaggregated shape. `unit-tests/classifier/test_result_specs.py` runs
every type through the pipeline and fails if a `detail` carries a key its
declaration does not list or misses one it requires; it also checks that each
type's spec is the one its own evaluator declares.

**Declaring a shape.** The standard is: declare it next to the code that
produces it, and register it under the key its consumers look it up by.

- An OpenCV detector's `detail` is declared with `@describes(DetectorSpec(...))`
  on the detector function (`ai/classifier/cv/result.py`); the detector
  `REGISTRY` is the lookup and `GET /cv-detectors` serves it.
  `unit-tests/classifier/test_cv_measurements.py` runs every detector.
- A criterion type's `detail` is declared with `@result_spec(ResultSpec(...))`
  on that type's evaluator (`analysis/{llm,text,detector,cv}_eval.py`); it
  registers by type name in `analysis/result_specs.py`, which the aggregator,
  the scheduler and `GET /criterion-types` look up by. A new type's module is
  also imported once in `api/criterion_specs.py` (`specs()`).
- `detail.reference` is ONE shared declaration, `REFERENCE_FIELD` in
  `analysis/result_specs.py`, listed on `LLM_RESULT` only.
- A hits, label or value answer's `detail.answer` is declared once per type,
  `HITS_DETAIL` / `LABEL_DETAIL` / `VALUE_DETAIL` in `llm/answers.py` beside the code that
  produces it (the readout, the stated answer, the aggregate's); `LLM_RESULT`'s
  `answer` field references it (`FieldSpec.ref`, the generated
  `$defs.answer_detail` — a union on `type`), and each answer type is
  declared with `@answer_spec(AnswerSpec(...))` on its resolver — `GET
  /answer-types` serves both.
- `detail.unit` is declared once, `units.UNIT_DETAIL` (per answer type),
  listed on every type's spec as `result_specs.UNIT_FIELD` (`ref
  unit_detail`, generated as `$defs.unit_detail`, a union on `type`); `GET
  /answer-types` serves it as `result.unit`.

Both tests fail on an undeclared key, a missing required key, or a wrong
`metric` / `value`. Adding a detector, a criterion type, or a key to an
existing `detail` updates its declaration in the same change.

### Dependencies

`depends_on` names another criterion **with a verdict of its own** — every
one but a label `choice` / `levels` without `pass.labels`; `score: false` is
fine (it only leaves the overall) — and is gated **per item**:
a dependant is **not evaluated at all** on item k until its dependency has
finished on item k; if the dependency's verdict there is not PASS (or it
errored, or was itself skipped) the dependant comes back `status: "skipped"`
on that item without being evaluated — no model call, no OCR pass — with a
reason naming the dependency, and still runs on every item where the
dependency passed. Chains propagate (A → B → C all skip on an item where A
fails). Each unit waits on exactly the unit it needs, so an independent
criterion is never held back by an unrelated slow one. Mixed scopes: see
[§ Units and dependencies](#units-and-dependencies).

### Left out of the overall — `score: false`

`score: false` means **don't count it**: the criterion runs, is judged and
reports exactly as a scored one would — its `score`, `verdict`,
`confidence`, `detail` (`unit`; an llm criterion's `confidence` block or
`answer`, adaptive's `escalation`) and `regions` — and is only left out of
the weighted score and the overall verdict (a request whose criteria all
have it has a `null` `overall_score` and `verdict`). It is accepted on every
criterion and every answer, a pass block included, and on a request with no
page image; another criterion may `depends_on` it (its verdict gates as any
other's).

```json
"criteria": [
  {"name": "has text", "type": "cv", "score": false},
  {"name": "Notice to Owner", "type": "text", "score": false, "options": {"match": "fuzzy", "ocr": "always"}},
  {"name": "a signature", "type": "llm", "score": false, "options": {"hint": "presence", "boxes": true}}
]
```

An `llm` criterion with `boxes` makes its scoring call and runs the box loop
where that call reached its PASS line, exactly as with `score: true`. The
one answer that NEEDS `score: false` is a label `choice` / `levels` without
`pass.labels`: it has no verdict of its own, so it cannot count toward the
overall — it reports its label (`detail.answer`, and `detail.unit` with
`bands` `null`) with `score` and `verdict` `null`, its `confidence` its
label's probability, and no criterion may depend on it
([§ Answers](#answers--optionsanswer)).

---

## References

A **reference** is a stored, reviewed example: ONE page — a JPEG/PNG/HEIC/HEIF/AVIF
photo, an SVG, or one
page of a PDF — with the criteria asked of it, everything the model answered
for each (`observed`), the answer each one should get (`expected`, the answer
key — a rating's score, a hits count, a label, a value, with its verdict and
reason) and where on the page the feature is. An
`/assess` that lists references shows the vision model those examples **beside
the candidate**, so the model knows what a criterion means HERE: a reference
whose `has a house` was PASS (10) with the house boxed teaches "a house" by
example, and a FAIL reference is a counter-example. The score still answers
the criterion — an example is guidance, never the answer. Which stored
criterion is an example for which requested one is ONE rule —
`options.reference.criterion`, else the criterion's `key`, else its `name`
([§ How a criterion finds its examples](#how-a-criterion-finds-its-examples--the-matching-order)).

**A criterion is guided only when it has `options.reference`.** `true` or
`{}` takes the defaults, an object sets them, and `false` or absent leaves the
criterion unguided — no plan entry, no `auto` selection, no examples, no
`options_used.reference`, no `detail.reference`. A request that lists
`references` and has criteria, none of which has `options.reference`, is a
400: *the request lists references, and no criterion has options.reference,
so they would guide nothing — add options.reference (true or {} for the
defaults) to each criterion they should guide, or drop references*.
(Inheriting — `references` and no `criteria` — adds the block
for you, [below](#inheritance-auto-and-optionsreference).)

**References guide the vision model only.** They apply to `llm` criteria and
to `cv` names that fall back to the llm (no OpenCV detector, `fallback`
resolving to `llm`). A `text`, `detector` or OpenCV-answered `cv` criterion is
not answered by the model, so `options.reference` on one is a 400: *references
guide the vision model; this criterion is not answered by it*. A reference
STORES criteria of any type — they are inherited by an `/assess` that lists it
(below) — but only the criteria the model answers (`guides: true`: `llm`, and
a `cv` name answered by its llm fallback) with an expected answer are examples
(`usable: true`), and only they get a composite image.

**A reference stores every answer type and every mode** (ZT-603 phase 7a):
`POST /references` takes every criterion `/assess` takes — a rating, a hits
count, a label yesno / choice / levels, a value, in mode reasoned, fast or
adaptive, any box mode — and its creation job runs each AS SENT; `from_job`
copies a job's answer whatever answered it.

**And every answer type, in every mode, is guided** (ZT-603 phase 7b): a
rating, a hits count, a label yesno / choice / levels and a value
([§ Answers](#answers--optionsanswer)), with `options.mode` reasoned, fast
([§ Fast mode](#fast-mode--a-one-token-readout)) or adaptive
([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)), and the box loop
in either `options.boxes.mode`. Each type is shown its examples in ITS OWN
prompt and combines its guided calls by its own aggregate formula (`any` /
`all`) or pools them into ONE answer judged as one (`mean`) —
[§ How each answer type is guided](#how-each-answer-type-is-guided).

**An example guides only a criterion it fits** — the same answer type (and
label kind); a choice / levels the same label SET (compared case- and
space-insensitively — the order, the meanings and `pass.labels` may differ);
a value the same format. So a rating example never reaches a yes / no's
prompt, nor the reverse. A matched example that does not fit is skipped and
named — in `detail.reference.note` (*skipped 1 example(s) that do not fit
this criterion: r1a2b3c4d5e6f 'has a meter' (it records a label yesno, and
this criterion answers a rating)*) and in the result's
`references.criteria[name].skipped` — and an explicit
`options.reference.criterion` naming one is a 400. Which answer a stored
example records is its stored criterion's (`input`), resolved alone, so a
stored `options.model` the registry no longer has never hides it. A readout's
service sentence is never an example's reason (its `expected.reason` is
null), so its caption has no "why". A label's caption spells the label as the
REQUEST criterion does — the entry of its labels with the same key — never as
the reference stored it (*'Utility Bill'*, not *'utility  bill'*);
`detail.reference.examples[].expected.answer` still reports the stored one.

**Every verdict the model or the loop sees is the REQUEST criterion's**: it
is re-judged from the example's stored answer (`expected.answer`) under the
pass block of the criterion it guides — a rating's score under its bands, a
count against its `pass.min` (a CENSORED count — *5 or more*, a lower bound
— is PASS at or above it and has NO verdict below it, where the true count
may be on either side: `unjudged`, captioned *counted 5 or more* with no
verdict, in a call of its own), a label against its `pass.labels` (none
without them: a choice / levels without `pass.labels` has no verdict, and
its examples are `unjudged`), a value by found or not. That verdict is the
example's caption, its side in the contrastive pairing and in the box loop's
selection (`polarity`), and its `auto` catalogue line and entry (a hits,
label or value example's `score` follows it — 10 / 1, null without one; a
reference criterion no request criterion matches and fits keeps its stored
verdict and score there).

### Creating one — `POST /references`

JSON, or multipart parsed into the same model (`api.reference_schemas.ReferenceRequest`):

```json
{
  "document": {"type": "base64", "data": "<base64>", "filename": "house.jpg"},
  "page": 0,
  "criteria": [
    {"name": "has a house", "type": "llm", "options": {"hint": "presence"}},
    {"name": "a roof", "type": "llm", "options": {"hint": "presence"}},
    {"name": "account number", "options": {"model": "qwen3.8-solo", "mode": "fast",
                                           "answer": {"type": "value", "format": "text"}}}
  ],
  "regions": {"has a house": [{"box": [120, 80, 940, 700]}]},
  "region_units": "px",
  "title": "Brick house, front",
  "description": "A two-storey brick house photographed from the street.",
  "tags": ["houses", "exterior"],
  "model": "muse-glimmer"
}
```

| Field | Description |
|---|---|
| `document` + `page` | The example page: base64, URL (SSRF-checked, fetched at submit) or — refused — inline text. A JPEG/PNG/HEIC/HEIF/AVIF photo or an SVG (page `0`), or page `page` (0-based, default 0) of a PDF. `.txt` / `.docx` are a 400: a reference is shown to the model as an image |
| `from_job` + `from_job_item` | **Instead of a document**: save item `from_job_item` (default 0) of a completed `/assess` job — see below |
| `criteria` | The same `CriterionInput` list as `/assess` — **every criterion it accepts** (any answer type, any `options.mode`, any box mode; the same cross-criterion rules and model rules). Required with `document`; with `from_job`, omitted means the job's own. The creation job runs each AS SENT and its answer becomes the expected answer — there is no answer key on POST: set one with [`PATCH … answers`](#patch-referencesreference_id) once the reference is ready. `options.reference` is refused here — a reference's own criteria are never guided. A criterion's `key` is stored with it and is how keyed `/assess` criteria find it ([§ matching order](#how-a-criterion-finds-its-examples--the-matching-order)); keys are **unique within a reference** (case-insensitive — a 400 naming both criteria), though they may repeat on `/assess` |
| `regions` | `{name: [{"box": [x1, y1, x2, y2]} \| {"polygon": [[x, y], …]}]}` — where. A name left out is **located** by the creation job (when it can be); `[]` means **the whole page** is the example. A criterion with regions is still answered by the creation job — only its box loop is not forced |
| `region_units` | `px` (default — ORIGINAL page pixels, after EXIF rotation; one pixel of overshoot is tolerated and clamped) \| `grid` (0–1000 on both axes; recommended for a PDF page, whose pixel size depends on `CLASSIFIER_PDF_RENDER_DPI`) |
| `model` | Optional: the creation job's registry model (`GET /models`) — scoring, the box loop and the description. Must be a **vision** model (400 otherwise), and so must every criterion's own `options.model`: a reference is an image example. Default: the registry default |
| `title` / `description` / `tags` | Catalogue metadata, editable with `PATCH` (as are, once it is ready, each criterion's key, expected answer and regions). Title ≤ 120 characters; description ≤ `CLASSIFIER_REFERENCE_DESCRIPTION_MAX_CHARS` (500) — **omitted, it is generated** from the page by one model call when `CLASSIFIER_REFERENCE_DESCRIBE` is on; tags are lowercased, stripped and de-duplicated, at most 20 of ≤ 40 characters |

Multipart: ONE `file` part, and the other keys as
form fields — `criteria` and `regions` holding JSON, `page` /
`from_job_item` integers, `tags` a JSON array or repeated once per tag. A
`text` field, a second file, or any unknown field is a 400.

**Returns** `202 Accepted` — `{"reference_id": "r1a2b3c4d5e6f", "status":
"pending", "job_id": "…"}`. Poll `GET /references/{id}` until `status` is
`ready` or `failed`.

**`from_job`** saves an already reviewed `/assess` job's item as a reference.
The job's payload is gone by then (it is deleted when the job finishes), so the
page is the job's `p{item}.base.jpg` — its ORIGINAL pixels, so the job's
regions apply unchanged (a PDF page is rasterised: its native text is lost and
a `text` criterion on the reference relies on OCR). The criteria are the job's
`result.request.criteria`; a result without them is a 409 (*the result of
job 'j' records no request (result.request.criteria), so from_job cannot read
its criteria; send criteria explicitly, with the page as 'document'*), and so is
one whose criteria do not validate on this container. Inherited criteria are
the job's **as it ran them** — every mode (`options.mode`,
`options.escalate_below`), answer type and box loop — keeping their `key`s
(two of them sharing one is a 400 — send `criteria` explicitly to choose) and
losing only `options.reference` (a reference's criteria are never guided).
Every criterion whose type, `score` and resolved options match the job's (a
`key` is not compared — it changes how a reference is found, not the
question; nor are `options.model`, `options.mode` and
`options.escalate_below`, which change who answered and how) takes the job's
**whole result for that item** as its `observed` — whatever answered it: a
reasoned call, a fast readout, an adaptive readout that stood or escalated, a
hits / label / value answer, an errored unit — and the expected answer from it
(`source: "pipeline"`; a readout's service-written reason stays in `observed`
and the expected `reason` is null), plus its ACCEPTED regions there — a
`boxes.mode: "fast"` loop's exactly as a reasoned loop's (it then guides later
loops of either box mode). The caller's own
`regions` win over the job's. A criterion whose job answer AND regions are
both there is not run again, so a reviewed, located job costs no model call
at all; one with no answer (an errored unit) or no regions is run by the
creation job as sent — the job's answer, when it has one, stays the
reference's (the run then only locates it). With explicit `criteria`, a
criterion and the job's of the same name that are different questions (a
hits and a rating answer, two ratings with different pass blocks) take
nothing from the job. A copied `expected.score` is the job's number as stored
(a mean's or a text closeness's may be a decimal), and agrees with its verdict
at the stored precision.

**A reference criterion may carry `options.boxes`**, `mode: "fast"`
included: the creation job then runs that loop (as sent — with supplied
regions too, whose regions win), on the criterion's model — which for a fast
loop needs a `fast` block (the request's `model` defaults to the registry
default, `muse-glimmer`, which has none: a 400). `options.boxes` (its `mode`
included) is part of the question's identity, so two references holding one
criterion under different box modes conflict when inherited together; a
criterion's `options.mode` is not (`identity`).

**Refused at submit**, nothing queued:

| Status | When |
|---|---|
| 400 | Any malformed input — both or neither of `document` / `from_job`; `page` with `from_job` or `from_job_item` with `document`; `criteria` missing with `document`; a criterion rule (the same model rules as `/assess`: fast / adaptive on a model without a `fast` block, …); `options.reference` on a criterion; a top-level `mode` (JSON or a multipart field — as on `/assess`); `breakdown` (an unknown key — POST takes no answer key); two criteria with the same `key` (case-insensitive — a `from_job`'s inherited criteria too); a `regions` key naming no criterion; a malformed box (`x1 < x2`, `y1 < y2`) or polygon (≥ 3 vertices); negative coordinates; grid coordinates past 1000; a pixel region outside the page; a `.txt` / `.docx`; a page the PDF does not have; a page image under the 32 × 32 floor; an item of `from_job` that does not exist or has no page image |
| 404 | `from_job`: no such job |
| 409 | `from_job`: the job is not a completed `/assess` job (still running, failed, or a reference job); its result records no `request`; its criteria do not validate on this container. **And** `CLASSIFIER_REFERENCE_MAX_COUNT` (500) references already exist |
| 410 | `from_job`: the job's artifacts are gone — the TTL sweeper or a `DELETE` took the directory, or the byte cap dropped `p{item}.base.jpg` |
| 429 | The queue is full: `CLASSIFIER_QUEUE_LIMIT` jobs are already waiting or running. Checked before the body is read, and again when the creation job is registered — before the reference row, so nothing is left behind. `Retry-After` says how long to wait ([§ Concurrency and durability](#concurrency-and-durability)) |

### The creation job

`POST /references` queues an ordinary job (`metadata.type: "reference"`,
`metadata.reference_id`) on the same queue as `/assess`; it is visible in
`GET /jobs` and writes an ordinary artifact directory while it lives. It:

1. loads the page;
2. drops only the criteria `from_job` fully supplied — the job's answer AND
   regions (the job's, or the caller's; `[]` counts). Regions alone never drop
   a criterion: its answer is what the run observes;
3. strips `depends_on` from the rest, so every one is evaluated on the example
   (the stored criteria keep theirs); every other setting is **as sent** — a
   fast criterion reads out, an adaptive one may escalate, a typed answer
   answers in its type;
4. forces the loop on criteria that can locate and have no supplied regions —
   an `llm` rating under hint presence / auto, a label yesno, a value — so the
   example is located: a sent `options.boxes` object is kept (a
   `boxes.mode: "fast"` criterion locates with the fast loop), an unset one
   becomes `{}`. Hits, choice and levels never locate (they refuse `boxes`);
   the loop's own gate still decides (a yesno answered yes, a value found, a
   rating at its `pass.min`);
5. runs the pipeline on what is left;
6. merges (`references.finalize`). **`observed`** is each criterion's WHOLE
   result for the page — the result's unit entry for the item (status, score,
   verdict, confidence, reason, error and its whole `detail`: `answer`,
   `unit`, the confidence block, `mode`, `escalation`, …) plus the answering
   `method` and the `job_id` — never edited (references are never swept, so a
   corrected aggregate or judging formula can be applied later). A `from_job`
   observation with an answer wins over the run's; an errored one is replaced
   by the run's. **`expected`** is written from it (`source: "pipeline"`, the
   [record](#the-record)); the regions are the supplied ones
   (`region_source: "caller"`, drawn with the `manual` stroke), else the
   pipeline's ACCEPTED regions (`"pipeline"`), else `"whole_page"`. A
   criterion with no answer (its unit errored) has `expected: null` and a
   **warning** (*"… no expected answer — the pipeline returned status 'error'
   …; set one with PATCH /references/{id} answers"*), and so does a PASS that
   could have been located and was not (*"… no region was supplied or located,
   so the whole page is the example"*);
7. describes the page with one single-image call when no `description` was
   sent (a failure is a warning; the reference is readied without one);
8. renders the files — `page.jpg` (original pixels), `working.jpg` (≤ 1000 px),
   and one `c.<slug>.jpg` per criterion the model answers: the working image
   with that criterion's regions drawn, the exact image an example shows the
   model;
9. marks the reference `ready`.

An exception marks it `failed` (`error` says why) — including the one hard
failure of the merge: **no criterion ended with an expected answer**
(every model call failed and `from_job` supplied none). A shutdown mid-job
leaves it `pending` for the requeued job to finish; a `pending` reference whose
job is gone, or finished without readying it, is failed at the next startup.
After `ready` its page and criteria never change. PATCH edits `title`,
`description` and `tags`, and inside the record each criterion's `key`
(`criteria_keys` — how the reference is FOUND), its expected answer
(`answers` — the answer key) and its regions (`regions`, the composite drawn
again) — [§ `PATCH /references/{reference_id}`](#patch-referencesreference_id).
`observed` is never edited; a new question is a new reference.

### The record

`GET /references/{id}` `record` (and `record.json`), **schema 2**
(`classifier.schemas.json` `$defs.reference_record`):

```json
{"schema": 2,
 "page": {"kind": "image", "filename": "house.jpg", "page": 0, "geometry": {…}, "working": {…}},
 "criteria": {
   "has a house": {
     "input": {"name": "has a house", "key": null, "type": "llm", …},
     "slug": "has-a-house-3f1a", "guides": true, "composite": "c.has-a-house-3f1a.jpg",
     "regions": [{"kind": "box", "points": [[120, 80], [940, 700]], …}],
     "region_source": "caller",
     "expected": {"answer": {"type": "rating", "score": 9}, "verdict": "PASS", "score": 9,
                  "reason": "a two-storey brick house", "reason_source": "model",
                  "source": "pipeline"},
     "observed": {"job_id": "…", "method": "llm", "item": 0, "document": 0, "page": 0,
                  "status": "ok", "score": 9, "verdict": "PASS", "confidence": 88,
                  "reason": "a two-storey brick house", "detail": {…}, "error": null,
                  "regions": 1, "text_layer": null},
     "usable": true}},
 "source": {"kind": "document", "job_id": null, "item": null, "page": 0},
 "job_id": "…",
 "warnings": []}
```

| Key | Meaning |
|---|---|
| `input` | The criterion as validated and stored — as sent: its mode, answer, box loop, `key` |
| `guides` | Whether the model answers it (`llm`; a `cv` name answered by the llm fallback) — such a criterion has a `composite` |
| `regions` / `region_source` | Where, in ORIGINAL page pixels — `caller` (POST or PATCH), `pipeline` (located), `whole_page` |
| `expected` | The ANSWER KEY — what an example teaches — or null (no example). `answer` is the answer in its type's own fields: `{"type": "rating", "score"}`, `{"type": "hits", "count", "censored"}` (`count` a decimal when a guided `combine: mean` of reasoned calls answered it — its winning side's mean count ([rule C](#how-each-answer-type-is-guided)), as observed; a caller's is whole), `{"type": "label", "kind", "label"}`, `{"type": "value", "format", "value", "found"}`; `verdict` / `score` under the criterion's OWN pass block, as recorded (null for a choice / levels without `pass.labels`); `reason` only when the model or the caller wrote it (`reason_source` `model` \| `caller` \| null — a readout's service sentence, and a text / cv / detector reason, stay in `observed`; a cv criterion answered by its llm fallback keeps the model's words only, never the service's *No OpenCV detector matches 'X'; answered by the llm fallback.* before them); `source` `pipeline` (observed) \| `caller` (PATCH) |
| `observed` | The creation run's (or the `from_job` job's) whole result for the page — never edited; null when nothing ran |
| `usable` | `guides` and an expected answer: the criterion is an example — for every request criterion it FITS ([§ References](#references): the same answer type and kind, label set, value format) |

A schema-1 record (before ZT-603 phase 7a) is not read — delete those
references before deploying ([§ Deploying this version](#deploying-this-version)).

### Using them — `references` on `/assess`

| Form | Meaning |
|---|---|
| `"references": ["r1a2b3c4d5e6f", …]` | These references, in this order. At most `CLASSIFIER_REFERENCE_MAX_PER_REQUEST` (10), no duplicates |
| `"references": "auto"` | Let the service pick, per page, from every ready reference |
| `"references": {"auto": true, "tags": ["houses"], "tags_match": "all" \| "any"}` | The same, from references carrying all / any of these tags (default `any`) |

**Matching.** Each criterion with `options.reference` finds its examples
among the references' usable criteria by one order — `options.reference.criterion`,
else its `key`, else its `name` — set out in full in the next section. More
than `CLASSIFIER_REFERENCE_MAX_PER_CRITERION` (3) matching examples for one
criterion is a 400.

### How a criterion finds its examples — the matching order

This is the one rule that decides which stored reference criteria are the
examples for a criterion of an `/assess` request. It is the same for
explicit reference ids, for the `auto` pool (which references are candidates,
fixed at submit) and for each item's `auto` pick (which criterion of a
selected reference is the example). For each criterion with
`options.reference`, the **first** of these that is set decides:

1. **`options.reference.criterion`** → the reference criterion with that
   **name** (`matched_by: "criterion"`).
2. Otherwise the criterion's **`key`** → the reference criteria with that
   **key**, whatever either is named (`matched_by: "key"`).
3. Otherwise its own **`name`** → the reference criteria with that **name**
   (`matched_by: "name"`).

* **Case-insensitive, stripped.** `Shape` matches `shape`, `HAS A HOUSE`
  matches `has a house`.
* **A keyed criterion never falls back to its name.** When no listed
  reference criterion has its key it scores without an example —
  `detail.reference.applied: false`, with a note naming the key (*"no listed
  reference has a usable criterion with key 'shape'"*) — even when a
  reference criterion has its exact name. A silent fallback would mix two
  rules and make "why did this example apply?" unanswerable.
* **A key-less criterion matches by name** — a reference criterion that HAS
  a key included: a key adds a way to be found and takes none away.
* **Only `usable` reference criteria are examples** — answered by the vision
  model, with an expected answer (`usable: true` on the reference) — and only
  for a criterion they FIT (the same answer type and kind, label set or value
  format — [§ References](#references)): a matched one that does not fit is
  skipped, named in the note and in `references.criteria[name].skipped`.
* **Finding nothing is a 400 under rule 1 only.** An
  `options.reference.criterion` that no listed reference has is a 400 — the
  caller named it — and so is one naming a criterion that does not fit
  (*criterion 'q': options.reference.criterion 'has a meter' names reference
  r1a2b3c4d5e6f's criterion 'has a meter', which does not fit: it records a
  label yesno, and this criterion answers a rating — …*). An unmatched (or
  unfit) key or name is not an error: that criterion scores unguided, with
  the note.
* **Keys may repeat on `/assess`** — several criteria guided by one example,
  below — but are **unique within one reference** (case-insensitive): a 400
  on `POST /references` (a `from_job`'s inherited criteria too) and on
  `PATCH … criteria_keys`, because two reference criteria sharing a key would
  give one candidate two conflicting captions. With `criteria` omitted, the
  inherited criteria keep their keys, and one name keyed differently in two
  references is an [inheritance](#inheritance-auto-and-optionsreference)
  conflict.
* **The key is never shown to the model** — not in a prompt, not in a file
  name. The example's caption quotes the REFERENCE criterion's name and its
  answer (*"in this reference 'is this square' was PASS (10)…"*), so the
  model is told what the example actually answered, and the candidate is
  asked its own `name`. Results, `depends_on`, artifact names and the
  `per_criterion_scores` keys stay on `name`; each entry echoes its `key`
  (null when unset), so an application that generates names can map them
  back.
* **The result says which rule applied**: the top-level
  `references.criteria[name]` carries `matched_by` (`criterion` | `key` |
  `name`) and `matched`, the value it matched.

Worked example — one reference, saved once (and its answer key set with
`PATCH … {"answers": {"is this square": {"score": 10}}}` once it is ready):

```json
{"criteria": [{"name": "is this square", "key": "shape", "type": "llm",
               "options": {"hint": "presence"}}],
 "document": {"type": "base64", "data": "<base64>"}}
```

— then an `/assess` whose two criteria are both guided by that one example:

```json
{"references": ["r1a2b3c4d5e6f"],
 "criteria": [{"name": "is this rectangle", "key": "shape", "options": {"reference": {}}},
              {"name": "is this square",    "key": "shape", "options": {"reference": {}}}],
 "documents": [{"type": "base64", "data": "<base64>"}]}
```

Both entries come back with `"key": "shape"` and
`references.criteria[*].matched_by: "key"`. Without the keys, `is this
square` would match by name and `is this rectangle` would find nothing.
Whether a square's example suits "is this rectangle" is the caller's design
choice; the caption still says what the example answered.

**Keying existing references.** A reference saved without keys is keyed in
place with
[`PATCH /references/{id}`](#patch-referencesreference_id) `criteria_keys` —
nothing else in it changes, and a job already queued keeps the examples its
submit resolved.

### Inheritance, `auto` and `options.reference`

**Inheritance.** With explicit ids and `criteria` **omitted**, the references'
criteria are the request's — merged by name in list order. The same name with
a different type, options, weight, `score`, `depends_on` or `key` in two
references is a 400 naming both; a stored criterion today's rules refuse — its
`options.model` since removed from `models.yaml` or made unavailable — is a 400
naming the reference and the criterion (*reference r…'s criterion 'X' is not a
valid criterion any more: …; send `criteria` explicitly to choose*), the same
on the dry run; the merged list goes back through every request rule, and a
rule it breaks is the 400 *the criteria inherited from the references are not
a valid request: …; send `criteria` explicitly to choose (inheriting adds
options.reference to every criterion a model answers)* — on the dry run too —
e.g. a criterion the model answers (any answer type) stored with
`options.model` on a one-image model (`qwen2.5-vl`), which inheriting guides. A stored reference criterion never holds `options.reference`
(its own criteria are never guided), so each inherited criterion the model
answers gets `options.reference: {}` — every answer type and mode, inherited
as stored (a fast one runs fast, guided as fast) — and the inherited request
is guided with the defaults; the others (`text`, `detector`, an
OpenCV-answered `cv`) stay unguided, and if none can be guided the rebuilt
request is refused (references with no guided criterion), inside the "the
criteria inherited from the references are not a valid request" 400.
An omitted multipart `criteria` field is therefore not filled in by the form
parser: with explicit references it means "inherit", without references the
four default quality criteria apply.

**`auto`.** Needs `criteria` (an omitted list is a 400 — there is nothing to
match on). The **pool** is fixed at submit: ready references with a usable
criterion that one of the request's criteria with `options.reference`
matches and FITS (by the
same [matching order](#how-a-criterion-finds-its-examples--the-matching-order)
— a keyed criterion admits references by key only), filtered by tags, newest
first, capped at `CLASSIFIER_REFERENCE_AUTO_POOL_MAX` (20; `pool_truncated`
says when it cut).
In the worker, each **item** makes ONE selection call — the candidate page as
the one image, plus a text catalogue of the pool (id, title, description,
tags, and every usable criterion as one line in its answer type's words —
*'has a house' was PASS (9)*, *'solar panels' counted 3 (PASS)*, *'document
type' was 'utility bill' (PASS)* (*was 'permit'* without a verdict),
*'account number' was '0042-1777-3'* or *'account number' was not on the
page* — its verdict re-judged under the request criterion it matches and
fits) — answered
with a ranked `{"matches": [{"id", "confidence", "reason"}]}`; ids outside
the pool are dropped and confidences clamped 0–100. It is memoised per item
and shared by every criterion on it, and it runs before a unit takes its slot.
Each criterion with `options.reference` (only those are selected for) then
keeps the matches that HAVE a criterion it matches (the same order) and that
criterion fits it (a selected one that does not is named in the note) with confidence ≥ `CLASSIFIER_REFERENCE_AUTO_MIN_CONFIDENCE`
(60), best first, at most
`CLASSIFIER_REFERENCE_MAX_PER_CRITERION`. No call is made when the pool is
empty or the item has no page image. **A failed selection is not fatal**: the
units score without examples (`applied: false`) and the error is in the
result's `references.selection`. The selection is only as good as the
descriptions it reads — give references real titles and descriptions.

**`options.reference`** — on `llm` criteria, and `cv` criteria answered by the
llm fallback; only with `references` on the request (a 400 otherwise). The
criterion is guided only with it: `true` ≡ `{}` (every default), `false` ≡
absent (not guided). It is `{criterion, combine, boxes}` — where references
hook into each feature: the scoring call (`criterion`, `combine`) and the box
loop (`boxes`):

| Field | Default | Meaning |
|---|---|---|
| `criterion` | unset — then the `key`, else the name, decides (`options_used` shows the name) | Which reference criterion is the example, by NAME (case-insensitive); it **wins over `key`** — rule 1 of the [matching order](#how-a-criterion-finds-its-examples--the-matching-order). Named but in no listed reference: a 400 |
| `combine` | `null` — the answer type's default: `any`, or `mean` for a choice without `pass.labels` (`options_used` shows the resolved rule) | How several example groups' calls become one answer ([§ How each answer type is guided](#how-each-answer-type-is-guided)): `any` the best and `all` the worst are the answer type's OWN aggregate formula, the chosen call kept whole (a rating `any` the highest score with its reason / `all` the lowest; a hits count the highest / the lowest; a label the first passing / the first failing call; a value the first call that found it / that did not); `mean` POOLS the calls into ONE answer judged as one answer of the type is (rule C — readouts' averaged distribution read as one readout; reasoned calls' confidences as support for their own band, the most supported band's mean score / count) — so it never reports a verdict no call gave. Allowed: a rating `any` / `all` / `mean`; hits `any` / `all` / `mean` (never `sum`; never `mean` beside an `up_to`); a label `any` / `all` / `mean` (a choice without `pass.labels` `mean` only); a value `any` / `all` (never `mean`). Another rule is a 400 |
| `boxes` | unset: each key its service default (below) | The [box loop](#the-llm-enforcement-loop)'s reference settings, an object of the four keys below, each optional. Needs `options.boxes` (true or an object; a 400 otherwise — *options.reference.boxes guides the bounding-box loop, which runs only with options.boxes …*); refused on `cv` (its llm fallback never locates). The same in both box modes (`options.boxes.mode` reasoned or fast) |

**`options.reference.boxes`** — `{ask, refine, verify, text}`:

| Field | Default | Meaning |
|---|---|---|
| `ask` / `refine` / `verify` | `CLASSIFIER_REFERENCE_BOX_ASK` / `_REFINE` / `_VERIFY` (all `false`) | Which of the loop's calls are shown the examples (a step left out keeps its default). `ask` sees the composites, `refine` and `verify` the region crops. Only examples with a region; a FAIL only when its reference criterion's hint is `presence`. **Same calls, more images**: each guided call carries 1 + examples images (2 with a PASS, 3 with a PASS and a FAIL), and a guided ask loses the prefix cache it shares with the page's other criteria. [§ What the model is shown](#what-the-model-is-shown-and-what-it-costs) |
| `text` | `CLASSIFIER_REFERENCE_BOX_TEXT` (`false`) | Each box-loop example's caption also quotes the text inside its region (*"The outlined area reads: "Amount due $193.33"."*), OCR'd from the reference's page once per job (no model call; one OCR pass per example under `CLASSIFIER_OCR_WORKERS`), cut to 80 characters. Only matters when a step is on |

`options_used.reference` appears exactly when the criterion is guided:
`{criterion, combine, boxes}`, its `boxes` the full resolved four-key object
with the loop on — the criterion's values, else the service defaults, so the
env-default steps that ran are visible on every guided criterion, in either
box mode — and `null` with the loop off; its `combine` the rule resolved for
the answer type.

### How each answer type is guided

Every answer the model gives is guided the same way (ZT-603 phase 7b): ONE
call per **example group** (below) in place of the unit's one call, each
showing the examples FIRST — each example's caption, then its composite —,
then the guard (*"The image(s) above are reference examples with known
answers, shown so you know what this criterion means here. Do not reward
resemblance the criterion does not ask about, and do not score the
examples."*) and the `CANDIDATE — score only this image:` heading, then that
type's UNGUIDED prompt unchanged — the candidate page, the text block, the
type's own question and answer format —, with *"Reference examples with known
answers come first; score ONLY the image marked CANDIDATE."* after the system
prompt. A reasoned call keeps its reasoning and JSON scaffold, a fast readout
its one-token (or written) answer. The guided reasoned rating prompt is byte
for byte the one before 7b.

| Answer | An example fits when it records | Its caption — *"REFERENCE EXAMPLE — in this reference 'X' …"* | Three images pair | `combine` (the default first) |
|---|---|---|---|---|
| rating | a rating | *… was PASS (8): two storeys; the coloured box outlines it.* — MARGINAL adds *— a borderline case*, FAIL *— an example of what does NOT satisfy the criterion*. A **fast** prompt prints the stored score − 1, on the readout's 0-9 scale (8 → *PASS (7)*, 7.5 → *6.5*) | a PASS-side (PASS, then MARGINAL) and a FAIL example | `any` the highest score, kept whole · `all` the lowest · `mean` the calls POOLED and judged as one rating (below): readouts' averaged distribution read as one readout; reasoned calls' confidences as support for their verdict bands, the most supported band's mean score |
| hits | a hits count | *… counted 3 (PASS): three panels; …* (*9 or more* for a stored lower bound; *… counted 5 or more; …*, no verdict, for one below the request's `pass.min`) | a PASS-side and a FAIL count (against the request's `pass.min`); an unjudged lower bound rides alone | `any` the highest count · `all` the lowest · `mean` the calls POOLED and judged as one count (below): readouts' averaged distribution's likeliest count; reasoned calls' confidences as support for their side of `pass.min`, the winning side's mean count — never beside an `up_to` (a readout's "up_to or more" bucket is a lower bound, as a `mean` level refuses it: a 400). Never `sum`: a sum of guided calls counts one page several times |
| label | a label of the same kind; a choice / levels the same label set | *… was 'utility bill' (PASS): …*; without a verdict (a choice / levels without `pass.labels`) *… was 'permit'; …* — the label as the REQUEST criterion spells it | two DIFFERENT labels, in list order — one label's examples always go in separate calls (a yes / no pairs a yes with a no) | `any` the first passing call · `all` the first failing · `mean` the calls POOLED and judged as one label (below): readouts' averaged distribution judged as one readout; reasoned calls' confidences as support for their labels, the most supported label on the winning side. A choice without `pass.labels`: `mean` only (no best or worst label). Levels without it: `any` the highest level · `all` the lowest · `mean` |
| value | a value of the same format | *… was '0042-1777-3'; …*, or *… was not on the page; …* | a found and a not-found example | `any` the first call that found it · `all` the first that did not. Never `mean` |

Each caption ends *"; the coloured box outlines it."* or *"; the whole image
is the example."*, with *": <reason>"* before it when the example has one; a
fast prompt strips the model's `fast.strip_markers` from it. The wording is
`config.REFERENCE_CAPTIONS`.

**`any` / `all` are the type's own aggregate formula** — exactly what an
aggregate level does over the same units
([§ How each type aggregates](#how-each-type-aggregates)): each call's unit
combined under the rule (`all` reads as `worst`), the chosen call kept whole
(its score, verdict, confidence and reason), `detail.answer` rebuilt as a
level rebuilds it.

**A `mean` POOLS the calls into ONE answer, judged exactly as one answer of
its type is** (the user's rule C, 2026-12-04; `units.pool_readouts` /
`pool_stated`) — so it never reports a verdict no call gave, and its score
always sits inside its verdict's band. It is not a level's mean: a pages or
documents `mean` keeps its formula.

* **Readouts** (fast, and adaptive's readout — each calibrated as an
  unguided readout first): each score / count / label's probability is
  averaged across the readouts, and that average is read as ONE readout — a
  rating's verdict the band with the most probability (a tie to the LOWER
  band), its score the most probable score inside it (a tie to the lower),
  its confidence round(100 × that band's probability); a count the likeliest
  count, judged against `pass.min`, its confidence the average's mass on that
  side (on `detail.answer.confidence` too); a label its P(pass) (rounded
  first) against 0.5 and the likeliest label on the verdict's side, its
  confidence that side's mass (without a verdict: the likeliest label's).
  The reason is the readout sentence over the average; `calibrated` when
  every readout was.
* **Reasoned calls** (each states one answer and one confidence, no
  distribution): each call's HEADLINE confidence is SUPPORT for its own band
  — a rating its verdict band, a count its side of `pass.min`, a label its
  label — and 0 for the others, each band's support averaged over the calls.
  The band with the most support wins (a tie to the LOWER band: FAIL <
  MARGINAL < PASS; among the bands some call answered), its score / count the
  MEAN of its calls' (stored on its side of each line), its confidence
  round(its support) (half to even), its reason the model's own from its call
  nearest that mean (the first on a tie; a label's, the first call that
  stated the reported label). A judged label's side is the side
  whose labels hold more support (a tie to FAIL) and its label the most
  supported label on that side (a tie to the first listed); without a verdict
  the most supported label (a tie to the first listed — a levels' lower
  level). A calibrated headline (muse-glimmer's) pools the calls' CALIBRATED
  numbers — `detail.confidence.calibrated` is that pool, `stated` the same
  pool of their stated numbers. The pool is on ONE scale, never calibrated
  and stated numbers mixed: when not every call's headline is calibrated
  (`headline: calibrated` on a signal one call lacks — no logprobs in its
  response; never with today's `models.yaml`, whose muse-glimmer calibrates
  the `stated` number every call has), EVERY call's stated number is its
  support, `detail.confidence.calibrated` is `null`, the headline is the
  pooled stated number and `note` ends *headline calibrated on 'X', which
  not every reference-guided call has; the calls' stated numbers are pooled
  and the pooled stated number is the headline*
  (`config.CONFIDENCE_POOLED_STATED_NOTE`).
* **Worked examples** (default bands): readouts *9* and *2* at 0.95 each, the
  rest in their own bands → PASS 0.5 / FAIL 0.5, a tie: FAIL, score 2,
  confidence 50 (adaptive with `escalate_below` 80 escalates); readouts PASS
  0.95 and PASS 0.85 → PASS at 90, the pool's most probable PASS score;
  reasoned *PASS 9 conf 95* + *FAIL 2 conf 95* → support 47.5 / 47.5, a tie:
  FAIL, score 2, confidence 48, the FAIL call's reason; *PASS 9 conf 95* +
  *PASS 8 conf 90* → PASS 8.5 at 92; *PASS 9 conf 95* + *MARGINAL 6 conf 60*
  → PASS 9 at 48 (47.5 over 30). A count: readouts *5* and *0* at 0.95 →
  0 (the lower of a tie), FAIL at 50 against `pass.min` 2; reasoned *4 at 80*
  + *1 at 60* → PASS 4 at 40.

The pool's `detail.unit` is one answer's — no `rule`, a readout pool's
averaged distribution and bands, a reasoned pool's stated answer — and
`units` judges it to the reported verdict; a hits, label or value answer's
`any` / `all` unit — the page's `items[]` entry's too — is the kept call's,
its `rule` the combine; the calls' own units are in
`detail.reference.calls[].unit`
([§ Units and distributions](#units-and-distributions--detailunit)). Unset
(`null`) resolves to the type's default; another rule is a 400 — *options:
reference.combine 'mean' is not a rule a text value combines its guided calls
by (any, all): a value has no mean — any keeps the first call that found it,
all the first that did not*; *… 'any' is not a rule a label choice combines
its guided calls by (mean): a choice without pass.labels has no best or worst
label — mean pools the calls' answers*; `sum` is pydantic's literal error.

**Fast** (`options.mode: "fast"`): one readout per example group — a
debiased label answer its two orders, each shown the SAME examples in the
same order (`fast/<name>/ref<k>`, `fast_reversed/<name>/ref<k>`); a hits
count's number path its continuation readouts (`resolve/<name>/ref<k>#j`),
each carrying the same prefix, examples included; a value its one written
answer. **Every readout is calibrated exactly as an unguided one** — the
entry's `fast.calibration.<answer type>` leaf, applied to each guided readout
before they combine — and **`detail.reference.calibration`** says so:
`"unguided"` when the answer's confidence came through a calibration fitted
on UNGUIDED answers (a readout's leaf, or a reasoned answer's
`confidence.calibration` headline, as muse-glimmer's), else `null`. Those
curves are not yet re-measured on guided answers. One refused readout among
several is left out and noted; when every guided readout FAILED and any was
refused, the unit fails with the first REFUSAL's message (*… — use mode
'reasoned' for this criterion*), as an unguided fast criterion does — the same
message whatever the call order —, and only when every failure is a transport
error with that error. A model that no longer takes
an example beside the candidate — its `max_images_per_prompt` lowered under 2
since the job was submitted — fails the unit with *model 'X' takes 1 image(s)
per prompt now (the registry changed since this job was submitted), so no
reference example fits beside the candidate; resubmit* (an adaptive
escalation fails with it instead, so a complete readout's answer stands).

**Adaptive** (`options.mode: "adaptive"`): the guided readouts as in fast,
and their COMBINED confidence is the signal read against `escalate_below` (a
`mean`'s the pool's, above). Every readout failed and ANY was refused —
whatever the call order, a transport error first included —: it escalates, as
a refused readout does — its note then says *N of M reference-guided readouts
failed; the unit escalated*, never that the answer combines the rest (so does
one that escalated after some readouts failed); every one a transport error:
the unit errors, as an unguided adaptive readout's does. When it
escalates, the escalation's reasoned call is **guided by the same examples**,
planned for the ESCALATION model's `max_images_per_prompt` (labels
`escalate/<name>/ref<k>`, `escalate_answer/<name>/ref<k>`) and combined by the
same rule (a `mean` pooled by its calls' support, on the ESCALATION model's
headline); its rows are `detail.reference.escalation_calls` (each with
`examples`, the indexes into `detail.reference.examples` it carried) and
`references.json` lists them with `kind: "escalation"`. A guided adaptive
criterion therefore needs an escalation model that takes references (vision,
`max_images_per_prompt` ≥ 2) — a 400 at submit otherwise (*criterion 'q'
(options.mode 'adaptive') escalates to model 'X' (CLASSIFIER_ESCALATION_MODEL),
which …, so a reference example cannot be shown beside the candidate …*);
muse-glimmer (3) takes them.

**`detail.reference`** — on every criterion with `options.reference` in a
request with references (`applied: false`, empty lists and a note when no
example applied):

```json
{"applied": true, "mode": "explicit", "combine": "any",
 "examples": [{"reference_id": "r1a2b3c4d5e6f", "criterion": "has a meter",
               "expected": {"answer": {"type": "label", "kind": "yesno", "label": "yes"},
                            "score": 10, "verdict": "PASS"},
               "polarity": "pass", "region": "pipeline", "call": 0},
              {"reference_id": "r2b3c4d5e6f7a", "criterion": "has a meter",
               "expected": {"answer": {"type": "label", "kind": "yesno", "label": "no"},
                            "score": 1, "verdict": "FAIL"},
               "polarity": "fail", "region": "whole_page", "call": 0}],
 "calls": [{"call": 0, "images": 3, "score": 10, "verdict": "PASS", "confidence": 93,
            "reason": "…", "answer": {"type": "label", "kind": "yesno", "label": "yes", "…": "…"},
            "unit": {"type": "label", "…": "…"}, "chosen": true, "error": null}],
 "note": null, "calibration": "unguided"}
```

A rating's call rows are `{call, images, score, verdict, confidence,
verdict_probability, reason, chosen, error}`; a hits, label or value answer's
carry the call's own `answer` (its `detail.answer`) and `unit` (its
`detail.unit`) in place of `verdict_probability`. `chosen` is the call `any` /
`all` kept — every answered call under `mean`. `polarity` is `pass`,
`marginal`, `fail` or `unjudged` (a label example under a criterion without a
verdict; a censored count below the criterion's `pass.min`). `escalation_calls`
appears only when a guided adaptive criterion
escalated. The result's `references.criteria[name]` lists the examples and the
`skipped` ones; `references.calls` counts the guided calls, one per example
group's call (a reasoned call, a readout group — a debiased label's two orders
and a hits number path's continuations count once — and each escalation call;
every model call is in `GET /jobs/{id}/usage`); `references.json` records each call's
examples, score, error and — a typed answer — `answer`.

**Prompts, for one example pair** (a PASS and a FAIL example; `qwen3.8-solo`,
the text block elided as `…`):

* a **fast rating** — the captions *"… was PASS (7): two storeys; …"* and *"…
  was FAIL (1) — an example of what does NOT satisfy the criterion; …"*, then
  the fast rating prompt (*"Rate this one criterion on the 0-9 scale above
  … Answer with one digit."*);
* **hits** — *"… counted 3 (PASS): three panels; …"* and *"… counted 0 (FAIL);
  the whole image is the example."* (a lower bound below `pass.min`, in a call
  of its own: *"… counted 5 or more; …"*), then *"Answer with a count: how many there
  are, 0 when there are none."* and the reasoned JSON scaffold (`count`,
  `confidence`, `reason`) — or, fast, *"Answer with the number, digits only,
  nothing else."*;
* a **yes / no** — *"… was 'yes' (PASS): a meter; …"* and *"… was 'no' (FAIL);
  …"*, then the label list (*"Answer yes or no:"*, reasoned `- "yes"` /
  `- "no"` and the `answer` scaffold; fast `A = yes` / `B = no` and *"Answer
  with the one letter of your answer."* — the reversed order `A = no` /
  `B = yes` after the SAME captions);
* a **choice** — *"… was 'utility bill' (PASS): PG&E statement; …"* and *"…
  was 'permit' (FAIL); …"* (without `pass.labels`: *"… was 'permit'; …"* and
  *"… was 'other'; …"*), then *"Choose exactly one of these answers:"*;
* a **value** — *"… was '0042-1777-3'; …"* and *"… was not on the page; …"*,
  then *"Answer with the value the criterion names, read off the page."* and
  the reasoned `value` scaffold — or, fast, *"Write only the value. When it is
  not on the page, write nothing: end your answer at once."*.

Each is pinned by hash (`unit-tests/classifier/test_reference_guidance.py`
`GUIDED_GOLDEN`, beside `GUIDED_RATING_PINS` — the reasoned rating's).

### What the model is shown, and what it costs

A guided criterion's ONE scoring call (or readout) per item becomes one per
**example group**, all in flight together (each takes its own slot of the
model's `max_concurrent`), planned for that criterion's model:

* With `max_images_per_prompt` ≥ 3 (muse-glimmer, qwen3.8-solo), call *i*
  pairs the *i*-th PASS-side example (PASS, then MARGINAL, in list or rank
  order) with the *i*-th FAIL example — **one contrastive call, three
  images**: the example, the counter-example, the candidate. One polarity
  only: two images. So one PASS + one FAIL reference is ONE call; two PASS
  references are two. A hits count pairs by its re-judged verdict, a value a
  found with a not-found example, and a label two DIFFERENT labels
  ([§ How each answer type is guided](#how-each-answer-type-is-guided)).
* With `max_images_per_prompt` = 2, every example is its own
  two-image call. With 1, or a text-only model, `references` is a 400 at
  submit for a criterion that uses them (and for a guided adaptive
  criterion's escalation model).

Each example is shown as its caption then its composite — *"REFERENCE EXAMPLE
— in this reference 'has a house' was PASS (10): a two-storey brick house; the
coloured box outlines it"* (or *"the whole image is the example"*), *"… was
FAIL (2) — an example of what does NOT satisfy the criterion …"*; each type's
caption in [§ How each answer type is guided](#how-each-answer-type-is-guided)
— then *"Do not reward resemblance the criterion does not ask about"*, the
`CANDIDATE — score only this image` heading, the candidate page, and the
usual text block. Only the candidate's text layer is sent. A call that fails
is left out of the combination (noted in `detail.reference.note`); when every
call fails the unit fails exactly as a plain scoring call's failure does (an
adaptive criterion's refused readouts escalate). A reference **deleted after
submit** fails the units it guided (`status: "error"`), nothing else.

**The box loop** then runs on the combined score, gated exactly as before.
With every step off (the default) it sends one image per call, exactly as it
did before references existed. The criterion's `options.reference.boxes`
turns each step on or off for that criterion; a step it leaves unset takes
its `CLASSIFIER_REFERENCE_BOX_*` service default
([§ The box loop's options](#the-box-loops-options--per-criterion)). Each
step on shows its calls the criterion's examples
([§ The LLM enforcement loop](#the-llm-enforcement-loop)):

| Step (`reference.boxes.*`; service default) | Call | Shown before the candidate |
|---|---|---|
| `ask` (`CLASSIFIER_REFERENCE_BOX_ASK`) | ask | the examples' **composites** — the reference page with the feature outlined: *"REFERENCE EXAMPLE — 'the utility's logo' was PASS here; the coloured box outlines it."* |
| `refine` (`CLASSIFIER_REFERENCE_BOX_REFINE`) | refine | the examples' **region crops** — each reference's ORIGINAL page cut around its first region, padded by `CLASSIFIER_LLM_BBOX_CROP_PAD`, no outline: *"REFERENCE EXAMPLE (from another document) — a crop showing 'the utility's logo' (PASS there)."* |
| `verify` (`CLASSIFIER_REFERENCE_BOX_VERIFY`) | verify | the same region crops; the question becomes *"Is this visible in the CANDIDATE crop: …?"*, still 1–10, with the reason written first (below) |

What the loop may be shown is chosen once per unit, after the gate passed:

* **Only examples with regions.** A whole-page example teaches no location.
* **A yes / no is shown its "yes" examples only, a value its found ones** —
  each as a PASS-side example (the loop locates a yes / a found value, whatever
  `pass.labels` says, so it is never shown the other side), its caption saying
  what it SHOWS with no verdict word — *"REFERENCE EXAMPLE — 'has a meter' was
  'yes' here; the coloured box outlines it."*, a crop *"… a crop showing 'has a
  meter' ('yes' there)."*, a value *"… 'account number' was '0042-1777-3'
  here; …"* (`config.BOX_ANSWER_CAPTIONS`) — so it never contradicts the
  scoring caption, which may re-judge that "yes" FAIL under `pass.labels`
  `["no"]`. A rating's
  examples by their re-judged side, as below. (A hits, choice or levels
  criterion takes no loop.) When only "no" / not-found examples have regions
  the loop is shown none, and `localization.references[].note` says so (*only
  a label yesno's 'no' examples or a value's not-found ones have regions, …*)
  — not that no example has a region.
* **A FAIL example only when its reference criterion's hint is `presence`.**
  The reference's hint counts, not the candidate's: a `key` match can pair
  different hints. Under `presence`, FAIL means "not there", so whatever is
  outlined is NOT the feature (*"… was FAIL here — the outlined thing is NOT
  the utility's logo; do not box it."*). Under `quality` / `auto`, FAIL can
  mean "there, but bad", and showing it as "do not box this" would steer the
  model off the right object. A reference criterion with no hint is not
  `presence`.
* **At most one PASS-side example (PASS before MARGINAL), plus one FAIL at
  three images.** With no PASS-side example, an eligible FAIL is shown alone
  at three images. At two images only a PASS-side example is shown. Every
  attempt shows the same examples.
* **Loading an example never fails the unit.** A reference deleted after
  submit, or a `page.jpg` that is missing or does not decode, drops that
  example from every step, with a note. The score is final by then.
* **Its text, opt-in** (`options.reference.boxes.text`; service default
  `CLASSIFIER_REFERENCE_BOX_TEXT`, off). Every step's
  caption of an example then quotes what its region says: *"… the coloured
  box outlines it. The outlined area reads: "Meter #: 4471 0923"."* on a
  composite, *"… (PASS there). The text at its centre reads: "…"."* on a
  crop. A reference keeps no text layer, so its region of `page.jpg` is
  recognised once per job, under `CLASSIFIER_OCR_WORKERS`, with context
  around it (padded 10%, and at least 5% of the page on each axis — on the
  fixture bills the OCR detector found nothing in a 427×65 crop of a legible
  account-number line, and read it in a crop 5% of the page tall), keeping
  only the lines centred inside the region (or, for a piece of one long line,
  the line overlapping it most).
  Whitespace is collapsed, `"` becomes `'`, and the text is cut to 80
  characters. A region with no legible text (a logo), no OCR engine, or an
  OCR failure gives the caption without the sentence, and never fails the
  unit. Each example's `localization.references[].examples[]` entry (and
  `references.json`) then carries `text` (null when there was none).

The prompt adds a guard after the examples. It says the examples show
*what* to box and that on the candidate it may be somewhere else. It says
the examples have no grid, so answer only on the CANDIDATE's grid, and that
`"bbox": null` is still the answer when the candidate does not show the
feature. Then comes a `CANDIDATE` heading, and one system-prompt sentence
(*"Reference examples come first; locate the feature ONLY in the image marked
CANDIDATE."*). The rejection feedback and the call labels are unchanged.

**The guided verify assumes the examples come from other documents**,
because a reference is normally a different company's page than the
candidate. An earlier wording told the model what the feature "looks like
here", and the model scored a correct logo 1 on every attempt (0 of 20
accepted, on two pairs of bills) because it was not the reference's brand. It
stayed neutral on the amount due and the account number, whose look does not
depend on the brand. Now:

* the crop captions say *"(from another document)"* and *"PASS there"*;
* the system sentence is *"Reference examples from other documents come
  first; judge ONLY the crop marked CANDIDATE."*;
* after the question comes *"The reference image(s) above come from OTHER
  documents. Each shows an example of the kind of thing '…' means; on the
  CANDIDATE it will usually look different (a different company, design or
  layout), and any name in the criterion refers to the CANDIDATE's own
  document, not to the reference's. Do not score lower because the CANDIDATE
  looks different from a reference: score whether the CANDIDATE crop shows ….
  A reference captioned FAIL shows something that does NOT count."*;
* it writes its reason first. The scaffold is `{"reason": "...", "score":
  0}`, and the prompt says *"Write 'reason' first, what you actually see in
  the CANDIDATE crop, in one sentence; then 'score'."* The 1–10 scale and
  the validator are unchanged.

The composite captions, the ask guard and every unguided prompt are
unchanged.

**In both box modes.** Under `options.boxes.mode: "fast"` the same steps show
the same examples (ZT-603 phase 7b): the guided ask and grid refine are the
reasoned loop's guided messages with reasoning off; the marks refine shows the
region crops first, then a guard (*"… The examples carry no marks: answer only
with the CANDIDATE image's mark numbers. If no marked line on the CANDIDATE is
the feature, 0 is still the answer."*) and the CANDIDATE heading; the verify
readouts show the crops first, then the *CANDIDATE — judge only this crop:*
heading, and open with *"Is this visible in the CANDIDATE crop: …?"* and the
other-documents note above (the `verify_partial` readout with the crop note,
then its question about the CANDIDATE crop). Each readout is rated and
calibrated exactly as an unguided one. Pinned by hash
(`test_reference_guidance.py` `FAST_BOX_GUIDED_GOLDEN`).

**Cost per guided criterion, per item:** one call per example group
(`max(#PASS-side, #FAIL)` at three images — at most
`CLASSIFIER_REFERENCE_MAX_PER_CRITERION`, 3) instead of 1, plus, under `auto`,
one selection call per item shared by every criterion. Per mode:

* **reasoned** — one scoring call per group;
* **fast** — one readout per group; a debiased label two (both orders); a
  hits number path adds its continuations (at most `fast.prefill.max_calls`
  per group); a value one written answer;
* **adaptive** — the fast readouts, plus, when it escalates, one escalation
  call per group planned for the escalation model.

**Prefix caching.** The examples come first, so a guided call shares no
prefix with the page's other criteria (an unguided readout's system prompt
and page are one prefix every criterion on the page reuses). Within one
criterion the prefix up to the question IS shared: a debiased pair's second
order differs only from its label list on, and a hits path's continuations
repeat the first readout's messages whole, so the server's prefix cache
serves the examples and the candidate once per group. Each guided call
carries 1 + its examples' images and holds its `max_concurrent` slot longer —
on qwen3.8-solo, whose 3 slots chat shares, a guided fast criterion with
three example groups holds all three for its readouts.

The box loop with a knob on makes **the same number of calls**, but each
guided call carries 1 + examples images:

* Every criterion re-processes the candidate. Without examples, the ask's
  system prompt and gridded page are one prefix shared by every criterion on
  the page, served from muse-glimmer's prefix cache. With examples first,
  each criterion sends a different prefix (retries of one criterion still
  share theirs).
* Each guided call holds its `max_concurrent` slot longer.

Measured on muse-glimmer (`bin/grounding_experiment.py`, utility bills,
one example per call), prompt tokens per call without → with examples:

| Call | Without | With one example | Extra seconds |
|---|---|---|---|
| ask (composite) | ~1,300 | ~2,400 | +1 to 1.5 |
| refine (region crop) | ~950–1,100 | ~1,250–1,350 | +0.1 to 0.5 |
| verify (region crop) | ~200–430 | ~400–550 | +0.2 to 0.5 |
| verify (composite, experiment only) | ~200–430 | ~1,350–1,550 | +0.3 to 0.6 |

Guided runs need FEWER calls when the example helps: a box accepted on
the first attempt saves the retries (the hard amount-due pages fell from
8.1 calls per run to 3.9). After turning an option on, watch
`classifier_llm_call_seconds{kind="ask"}` (and `refine` / `verify`).

### Refusals at submit

| Status | Rule |
|---|---|
| 400 | `options.reference` with no `references`; `references` with criteria none of which has `options.reference`; `options.reference` on a `text` / `detector` / OpenCV-answered `cv` criterion; an `options.reference.combine` the answer type does not take (`sum` anywhere; `mean` on a value; `any` / `all` on a choice without `pass.labels` — [§ How each answer type is guided](#how-each-answer-type-is-guided)); an empty list, duplicate ids, a malformed id, more than `CLASSIFIER_REFERENCE_MAX_PER_REQUEST`; `references` on a criterion (that uses them) whose model has `max_images_per_prompt` < 2 or is text-only — for a guided adaptive criterion, its escalation model too; `auto` with a text-only job model; unknown ids (all named); an inheritance conflict (both references named — a differing `key` included); an inherited criterion today's rules refuse (*reference r…'s criterion 'X' is not a valid criterion any more: …*), or an inherited request they refuse (*the criteria inherited from the references are not a valid request: …; send `criteria` explicitly to choose …* — e.g. a criterion stored with `options.model` on a one-image model); `auto` without `criteria`; an `options.reference.criterion` no listed reference has, or naming a criterion that does not fit (an unmatched `key` or name is not refused — [matching order](#how-a-criterion-finds-its-examples--the-matching-order)); more than `CLASSIFIER_REFERENCE_MAX_PER_CRITERION` examples for one criterion; `options.reference.boxes` without `options.boxes`, or on a `cv` criterion — [§ The box loop's options](#the-box-loops-options--per-criterion) |
| 409 | A listed reference is not `ready` (`pending` or `failed`) |

### Retention

**References are kept until `DELETE /references/{id}`** — there is no TTL.
They live in their own root, `CLASSIFIER_REFERENCE_DIR`, which nothing sweeps
(the artifact sweeper deletes every directory whose job row is gone, which is
exactly what a reference must survive), with their rows in the
`reference_examples` table of the same `classifier-db` database. The creation job
expires on `JOB_TTL_HOURS` like any job; the reference has already copied what
it needs. `CLASSIFIER_REFERENCE_MAX_COUNT` (500) is the only bound on their
disk.

**A reference is a copy of a customer document**, kept indefinitely: its page,
its working copy and its composites. Treat the directory as you would the
documents themselves, and delete references nobody needs. `DELETE` is a 409
while a queued or running job reads the reference (its creation job, or an
`/assess` that lists it — `metadata.references`); `?force=true` deletes anyway,
and those jobs' guided units then fail on the missing reference.

Metrics: `classifier_references{status}`, `classifier_reference_bytes`,
`classifier_reference_dirs`, `classifier_references_created_total{outcome}`,
`classifier_reference_describe_total{outcome}`,
`classifier_reference_calls_total{kind=selection|scoring|box_ask|box_refine|box_verify, outcome}`
(a box call that returned no usable answer is `failed`).

---

## Model usage

Every HTTP request the classifier makes to a model (any
[`models.yaml`](models.yaml) entry) — each scoring call, each box-loop
ask / refine / verify, each `references: "auto"` selection and reference
description, **and each parse retry** — is written as one row of the
`llm_calls` table in `classifier-db` (the same Postgres database as the jobs
and `reference_examples` tables — and so readable from Trino as
`postgres_classifier.public.llm_calls`). Failed
requests are recorded too. The Prometheus counters in
[§ Concurrency and durability](#concurrency-and-durability) say where the
model's time goes across the process; these rows say what **one job** cost.

**What a row holds.**

| Column | What |
|---|---|
| `id` | Row id, in insert order |
| `job_id` / `job_type` | The job that made the call (`assess` \| `reference`); `null` for a call made outside a job (none today) |
| `request_id` | The correlation id of the HTTP request that queued the job (`X-Request-ID`) |
| `started_at` | When the request went out (`TIMESTAMPTZ`; the API returns it as a UTC ISO string) (after its model's `max_concurrent` slot was granted) |
| `label` / `kind` | The call site's label (`fast/<name>`, `fast_reversed/<name>`, `resolve/<name>#1`, `escalate/<name>`, `escalate_answer/<name>`, `score/<name>`, `answer/<name>`, `bbox/<name>#2`, `bbox_fast/<name>#1`, `refine_marks_fast/<name>#1`, `verify_partial_fast/<name>#1`, `reference/select#3`, …) and its kind — the same `fast` / `resolve` / `escalate` / `escalate_answer` / `score` / `answer` / `ask` / `refine` / `verify` / `fast_ask` / `fast_refine` / `fast_verify` / `select` / `describe` / `other` the metrics use. The box loop under `options.boxes.mode: "fast"` writes `bbox_fast/` (kind `fast_ask`), `refine_fast/` and `refine_marks_fast/` (kind `fast_refine`), `verify_fast/` and `verify_partial_fast/` (kind `fast_verify`): a `fast_ask` or grid `refine_fast` row is the reasoned loop's JSON call with reasoning off (parse retries kept); a `refine_marks_fast` row is the marks number(s), greedy, posted once, `max_tokens` the `CLASSIFIER_LLM_BBOX_FAST_MARKS_MAX_TOKENS` ceiling, `finish_reason` `stop`, or `length` when it hit the ceiling (never read); a `fast_verify` row is a readout, `max_tokens` 1, never retried. A `fast` row is one readout: `max_tokens` 1 (a label answer's number code: its digits + 1; a hits readout: 3 on the one-digit path, the digits + 2 on the number path), `attempt` 1 (never retried), `finish_reason` usually `length` (the budget is the one token); a debiased label answer writes two, `fast/<name>` and `fast_reversed/<name>` (its labels listed in reverse). A `resolve` row (`resolve/<name>#<k>`) is one continuation readout of a fast hits count on the number path — the readout's prompt plus the prefilled branch — never retried, never measured. An `escalate` row is an adaptive criterion's reasoned scoring call on the escalation model (`model_id` is that model's), retried on a parse failure like any scoring call. An `answer` row is a hits, label or value answer's reasoned call ([§ Answers](#answers--optionsanswer)) and an `escalate_answer` row its adaptive escalation: the scoring call's budget, retried on a parse failure, never measured (no logprobs / samples) |
| `criterion` / `item` / `document` | The unit it was for. A selection call has its `item` and `document` but **no** `criterion` — it is made once per item on behalf of every criterion there; a `scope: "document"` unit has `item` `null`; a reference's describe call has none of them |
| `attempt` | 1-based parse-retry number (`MAX_LLM_RETRIES`) |
| `model_id` | The registry id (`models.yaml`) the request was addressed to; `null` on rows written before the registry |
| `model_requested` / `model_reported` | The `model` the request sent (the entry's `served_name`), and the one the response named |
| `api_url` / `max_tokens` | The URL the request was actually posted to, and its completion budget |
| `outcome` | `ok` (a 2xx) \| `error` (transport failure, timeout, non-2xx) |
| `http_status` / `error` | For an error: the status of a non-2xx (`null` for a timeout or a refused connection) and `"<ExceptionClass>: <message>"` |
| `finish_reason` | `stop`, or `length` when the budget ran out (often mid-reasoning, which then costs a retry) |
| `seconds` | Time inside the slot — the model, not the wait for a slot |
| `prompt_tokens` / `cached_tokens` / `completion_tokens` / `reasoning_tokens` / `total_tokens` | From the response's `usage`; `null` when not reported. `cached_tokens` is only reported when `muse-glimmer` runs `--enable-prompt-tokens-details`; `reasoning_tokens` is part of `completion_tokens` |
| `usage` | The response's `usage` object verbatim (a `JSONB` column), so nothing vLLM reports is lost — multimodal token counts, for one |

**How a call knows its job.** Context variables, not arguments: the queue's
`handle_job` sets the job id and type, and the scheduler sets the unit — item
and document before the selection call, and the criterion too around each
evaluator. asyncio copies them into every task underneath, and every unit is
its own task, so concurrent units never see each other's. The write happens
after the request's slot is released, and it **never fails the call**: an
accounting error is logged and counted in
`classifier_llm_usage_write_errors_total` — the only sign that a job's usage
is missing calls.

**Retention: the rows outlive the job.** The TTL sweeper removes expired job
rows and artifact directories and leaves `llm_calls` alone, so a job's cost
stays readable at `GET /jobs/{id}/usage` after the job itself is gone
(`job_present: false`). The only thing that removes a job's rows is `DELETE
/jobs/{id}` — which does so even when the job row has already expired (it
then answers 404 for the row). The table grows by one small row per model
request; prune it by hand (`DELETE FROM llm_calls WHERE started_at < '…'` in
`classifier-db`, e.g. `docker exec -it classifier-db psql -U classifier`) if
that ever matters.

**Where to read it.**

* `result.usage` on a completed job — the totals (see [§ Result shape](#result-shape)).
  A failed job has no result; its usage is still at the URL.
* [`GET /jobs/{job_id}/usage`](#get-jobsjob_idusage) — every call, the totals,
  and the same totals per kind, outcome and criterion.
* [`GET /usage`](#get-usage) — totals across jobs, by kind and by UTC day,
  filtered by time window and job type.

Token totals are sums over the calls that reported the number, and `null`
(not `0`) when none did — so a missing `--enable-prompt-tokens-details` shows
as `cached_tokens: null`, not as a 0% cache hit rate.

---

## Confidence — measured, then calibrated

The top-level `confidence` of an `llm` result has always been a number the
model types into its JSON after it has written the score. On the box's
stored jobs (2026-10) 68% of 14 546 llm results say 95-100 and 79% say ≥ 90:
it is not tied to how often the answer is right. So each result now also
carries what the model's sampling actually did (`detail.confidence`, [§ Result
details](#result-details--the-same-shape-on-every-type)), and the headline
can be switched, per model, to a calibrated number that means "right about
this often".

**How it is measured is per-model configuration** (`models.yaml`
`confidence`, [§ Models](#models)), never per-model code — token
probabilities are not universal:

| `method` | What it reads | Cost | Providers |
|---|---|---|---|
| `stated` (default) | the model's own number only | nothing | any |
| `logprobs` | the score token's alternatives (`logprobs: true, top_logprobs: 20` on the SCORE call only); a whole-number tokenizer (muse-glimmer writes `10` as one token) and a split-digit one (the qwen family: `1`, `0`) are both read exactly, and a reasoning prefix in the stream is skipped (`common.logprobs`) | request / response size | vLLM, llama.cpp, OpenAI non-reasoning chat — **not** Claude, **not** OpenAI reasoning models |
| `sampling` | the empirical distribution of `n` answers; the REPORTED answer is the first sample's, so the score never moves | n × the model's work (and, on an external entry, its bill); `via: n_param` holds n slots of `max_concurrent` per call | any (`via: repeat` where `n` is not supported) |

**Shadow first.** An entry's `headline` is `stated` until it is flipped
(below) — every entry's today except `muse-glimmer`'s: the top-level
number is unchanged, the stated number is also `detail.confidence.stated`,
and the measured signals sit beside it. The stated number is kept because it
is what every consumer (route-policy's `llm_classifier`, the reference
`auto` floor, reports) reads, and because a signal is only worth a headline
once it has been shown to rank right answers above wrong ones.

**Measure, then fit** — `bin/confidence_calibration.py`, in the container,
off-hours (its calls come on top of production's slots):

```bash
docker exec classifier uv run --no-sync python bin/confidence_calibration.py \
  --docs /data/calibration/docs --criteria /data/calibration/criteria.json \
  --model muse-glimmer --concurrency 1 --out /data/calibration.json
```

(`--no-sync` is required in the container: without it `uv run` tries to
sync the image's environment first.)

It runs every (criterion, page) through `analyze_document` as configured,
then again on a DELIBERATE copy of the entry (`<id>@deliberate`: reasoning
`xhigh`, `max_tokens.score` 32768, `timeout_s` 900) whose verdict is the label
— or a person's, from `--labels` (`--export-labels` writes the CSV to fill
in; its `fast_reason` column — like a record's `fast.reason` in `--out` — is
**model output**, the model's own words, which can quote the page or the
criterion). For each signal (`stated / 100`, `verdict_probability`, `certainty`,
`agreement`) it prints the agreement rate, AUROC for "fast verdict == label",
ECE, Brier and a histogram, the seconds and bytes per call, and the isotonic
fit of the best signal as a ready-to-paste block:

```yaml
    confidence:
      method: logprobs
      calibration:
        signal: verdict_probability
        points: [[0.41, 38.0], [0.88, 71.5], [0.99, 93.2]]
        n: 180
        fitted_on: "2026-10-30"
        ground_truth: deliberate
```

Paste it only when that signal beats `stated` on AUROC; `calibrated` then
appears in every result's `detail.confidence` while the headline stays
stated. **Flipping** a model is a separate edit: `headline: calibrated`, then
`docker restart classifier` — the top-level `confidence` becomes
`round(apply(points, x))` for that signal (monotone piecewise-linear between
the points, flat beyond them). An answer without the signal (no logprobs in
that response) keeps the stated headline and says so in `note`. A guided
`combine: mean` of reasoned calls pools their headlines on ONE scale — the
calls' calibrated numbers when every call's headline is calibrated, else
every call's stated number (`calibrated` then `null`, the pooled stated
number the headline, and `note` says so; [§ How each answer type is
guided](#how-each-answer-type-is-guided)). Re-fit after
a model, prompt or reasoning change: a curve describes one model answering
one prompt at one reasoning depth.

**`muse-glimmer` is flipped** (ZT-603 phase 5): `method: stated`, `headline:
calibrated`, `calibration.signal: stated` — its best signal on the evaluation
set, since its logprob signals carried nothing there (AUROC 0.50) and cost
~400 KB a response, so its score body asks for no logprobs. Fitted 2026-11-30
on 287 scored pairs (`ground_truth: mixed`; holdout of 140: Brier 0.057 →
0.050, ECE 0.080 → 0.073). Its results carry `detail.confidence` `{"method":
"stated", "source": "stated", "headline": "calibrated", "stated": <the
model's number>, "calibrated": <the fit at it>, …}` with no distribution, and
the top-level `confidence` is that `calibrated` number.

**A fast criterion is its own measurement** (`options.mode: "fast"`,
[§ Fast mode](#fast-mode--a-one-token-readout)). The model writes no number:
its answer IS the distribution over the ten digits at the one generated
position, so `detail.confidence` has `method` and `source` `readout`,
`stated: null`, the usual distribution keys over scores 1-10 (score = digit +
1), plus `unseen_bound`, and the top-level `confidence` is that distribution's
mass on the reported verdict's band — headline `readout`, never shadowed. The
entry's `confidence` block plays no part except where the readout is read
(`confidence.logprobs.entries_path` / `top_key`). An entry's
`fast.calibration.rating` (a temperature, `p ∝ exp(logprob / temperature)`)
is applied before the band is chosen, and the headline is then
`calibrated` (`qwen3.8-solo` has one, temperature 1.834; `qwen3.5-4b` reports
the raw readout). An adaptive criterion reports the
readout's block when the readout stood, and the escalation model's own
measurement (as above, by ITS `confidence` block) when it escalated.

**A hits, label or value answer** ([§ Answers](#answers--optionsanswer)) has no
`detail.confidence`: a readout's probabilities are its unit's own
distribution (`detail.unit`) and its confidence `detail.answer.confidence`,
and a reasoned hits, label or value call (kind `answer`) is never measured — its
confidence is the stated number. An entry's `fast.calibration.hits` (the
one-digit path only) / `.label.yesno` / `.label.choice` / `.label.levels` is
applied to its readouts when set (`qwen3.8-solo` has `.label.yesno`, Platt,
fitted 2026-11-30, and `.label.choice`, a temperature, fitted 2026-12-01;
never to a debiased answer, the mean of its two raw readouts); `--mode fast` below fits and checks the
`rating` answer type, and with `--answer yesno` / `choice` the label kind's
(*Fitting a label readout* below); hits and levels are not fitted yet. A rating's
measured bands, and a fast rating's verdict, are read under the criterion's
own pass block.

**Fitting a fast readout, and adaptive's threshold — `--mode fast`.** The
same tool, on LABELLED pages: `--labels` is required (`{file: {criterion:
verdict}}`, or `{file: {criterion: {item: verdict}}}` — a person's verdicts,
or the default mode's `--export-labels` CSV filled in and turned into that
JSON), and `--model` names the fast-capable entry (it needs a `fast` block;
the default `muse-glimmer` has none):

```bash
docker exec classifier uv run --no-sync python bin/confidence_calibration.py --mode fast \
  --docs /data/calibration/docs --criteria /data/calibration/criteria.json \
  --labels /data/calibration/labels.json --model qwen3.8-solo \
  --concurrency 1 --out /data/calibration-fast.json
```

For every (criterion, page) it runs the readout on `--model` (capturing the
raw digit log-probabilities; an incomplete or capped readout is recorded as
such — adaptive would escalate it — and its record keeps the readout's
log-probabilities, `coverage` and `unseen_bound` whenever the readout was
read at all, as a complete one's does) and the reasoned answer on the escalation
model (`--escalation-model`, else the registry's — `CLASSIFIER_ESCALATION_MODEL`,
else the default): what adaptive would escalate to. Then it:

1. **fits a temperature** for the `rating` answer type: the value on a
   log-spaced grid from 0.25 to 8 (1.0, the raw readout, included) that
   minimises the log loss of the labelled verdict's band under `p ∝
   exp(logprob / T)` — a stdlib grid search, no scipy;
2. **prints** accuracy, AUROC, ECE, Brier and seconds per unit for the raw
   readout, the calibrated readout and the reasoned baseline (each answer's
   headline confidence / 100 as the signal), over the units each one
   answered (`n`) — and `acc/all`, each one's accuracy over EVERY labelled
   unit with an unanswered one counted wrong, the like-for-like column;
3. **prints the escalation curve**: for each threshold 50, 55, … 95, the share
   of units adaptive would escalate (the calibrated readout's confidence
   under it, or an incomplete / capped readout), the accuracy of the adaptive
   result over every labelled unit (the readout at or over it, else the
   reasoned answer — a reasoned call that failed keeps a complete readout's;
   a readout whose own request failed is not escalated: the unit errors and
   counts wrong, as in production) and the model-seconds per item (the
   readout, plus the reasoned call when it escalated);
4. **suggests `escalate_below`** — the lowest threshold whose accuracy is
   within `--max-accuracy-loss` (default 0.01) of the reasoned `acc/all`,
   else 95 — and prints a block to merge under the entry's `fast:`:

```yaml
      calibration:
        rating: {temperature: 1.4142, n: 312, fitted_on: "2026-11-20", ground_truth: human}
      escalate_below: {rating: 75}
```

`--ground-truth` (default `human`) is what the block records. Re-fit both
together after a model, prompt or template change.

**A fixed temperature — the holdout run.** By default every run fits its
own temperature, so a holdout run would refit on holdout. Two flags (they
exclude each other — together they are an argument error) fix it instead,
and fit nothing:

| Flag | Temperature used | `temperature_source` |
|---|---|---|
| (none) | the fit on this run's complete readouts (1.0 when there is none) | `fitted` (`identity` with nothing to fit) |
| `--temperature T` | `T`, a finite number in [0.01, 100] (the fit's grid is 0.25–8) | `given` |
| `--no-fit` | the readout model's own `fast.calibration.rating` temperature; 1.0 (the raw readout) when it has none | `configured` / `identity` |

With either flag the calibrated row, the escalation curve,
`suggested_escalate_below` and the printed block are all at that
temperature; the summary's `temperature_fit` is null and the printed line
says the temperature was not fitted on this run. The printed block's
`calibration.rating` is then `{temperature: T}` (`given` — its `n` /
`fitted_on` are the tune run's), the entry's own calibration (`configured`)
or `{}` (`identity`). That block is a **holdout check, not a block to
paste**: its `escalate_below` was chosen on this run's data, so pasting it
would refit on holdout. The tool prints it under "Holdout check — … do NOT
paste this one", naming the `T` and the `max_unseen_mass` it was measured
under; only a fitted run prints "Merge under the … entry's `fast:` block".
A run with no complete labelled readout prints no block in any mode
(nothing was rated, so every curve row is the same).

**The holdout answer — `--escalate-below N`.** A holdout run ends with ONE
answer: PASS or FAIL for the threshold chosen on tune. `--escalate-below N`
(an integer in [0, 100]) names that threshold — the tune run's suggested
`escalate_below` — and is accepted only with `--temperature` or `--no-fit`
(a run that fits picks its own threshold, so there it is an argument
error); `--no-fit` without it checks the entry's own
`fast.escalate_below.rating`. The run reads the escalation curve at `N` —
the same computation as the curve's rows, over the same labelled units at
the fixed temperature, on the 50–95 grid or not — and the summary records
`checked_escalate_below`:

| Key | Value |
|---|---|
| `threshold` | `N` |
| `source` | `given` (`--escalate-below`) or `configured` (`--no-fit` without it: the entry's) |
| `escalation_rate`, `accuracy`, `model_seconds_per_item` | the curve's row at `N` |
| `reasoned_accuracy_all` | the reasoned baseline's `acc/all`; null when no reasoned call answered |
| `floor` | `reasoned_accuracy_all` − `--max-accuracy-loss` |
| `verdict` | `PASS` when `accuracy` ≥ `floor`, else `FAIL`; null when there is nothing to compare — no labelled unit, or no reasoned answer (every reasoned call failed: an `acc/all` of 0.0 is no baseline) |

The summary's last printed line is that answer, after the holdout block
(printed as before); only `wrote <path>` follows it, when `--out` is given:

```text
at escalate_below 75 (given, from tune): accuracy 0.912 vs reasoned 0.918 - 0.01 = 0.908 -> PASS; escalated 23.0%, 1.40 model-s/item
```

A `--temperature` run without `--escalate-below` records no check, and the
summary's last line says to pass one. A fitted run records and prints
neither — its summary and output are as before. The recipe:

1. Run the evaluation set's **`tune`** split with no flag (or with
   `--max-unseen-mass X`); note the printed temperature `T` and block (its
   `escalate_below` is the suggested `N`).
2. Run **`holdout` once** with `--temperature T --escalate-below N` **and
   the tune run's `--max-unseen-mass X`**, if it had one — the cap decides
   which readouts are rated and which escalate, so `T`, the curve and `N`
   were measured under it:

   ```bash
   docker exec classifier uv run --no-sync python bin/confidence_calibration.py --mode fast \
     --docs /data/calibration/holdout/docs --criteria /data/calibration/holdout/criteria.json \
     --labels /data/calibration/holdout/labels.json --model qwen3.8-solo \
     --temperature 1.4142 --escalate-below 75 --concurrency 1 --out /data/calibration-holdout.json
   ```

   Or paste the tune block (it carries that `max_unseen_mass`),
   `docker restart classifier`, and run holdout with `--no-fit` (the
   entry's own temperature, cap and threshold — the threshold it then
   checks; the readouts are also reported calibrated by the service). The
   summary's last line (just before `wrote <path>` when `--out` is given) is
   the answer, `checked_escalate_below.verdict`; never refit on holdout, and
   never paste the holdout block. The records keep the raw log-probabilities
   either way, so a run can be re-scored offline.

**The probability cap — `--max-unseen-mass X`.** Because a capped or
incomplete readout's record keeps its `unseen_bound`, the records'
`unseen_bound` distribution shows where `fast.max_unseen_mass` should sit.
`--max-unseen-mass X` runs the readouts under the cap `X` (0 < X ≤ 1)
instead of the entry's — a copy of the entry for this run, dropped when it
returns (a later run in the same process is back on the entry's own cap);
`models.yaml` is never edited — so the same pages show which readouts a
different cap would refuse. The summary records `max_unseen_mass` (the cap in force) and
`max_unseen_mass_source` (`given` | `configured`), the header line names the
override, and the printed block carries `max_unseen_mass: X` — the curve
and its threshold were measured under it.

**Errors never quote their message.** A validation error or a model error
can quote a criterion name, which is customer text, so the tool never prints
one. Every criterion is validated as each pass sends it (in `--mode fast`:
as the fast readout and as the escalation's reasoned call) BEFORE any model
call, and an invalid one stops the run, named by its position, its field
path and pydantic's error type only — a field name the schema does not
declare (an unknown key) shows as `<key>`, and a refusal raised by a
validator as `(criterion) value_error`:

```text
criteria.json: 1 invalid criterion, nothing was run (field path and pydantic error type only — the message can quote the criterion):
  criterion 3 of the list (as the fast readout): name string_too_long
```

A malformed `--criteria` shape — an entry that is not a name or `{name,
options}`, `options` that are not an object, a file's value that is not a
list — is named by its position (or file) and type, never quoted. A file
that fails while running is printed as its basename and the exception TYPE
only (`bill-01.pdf: skipped — ValueError`), and the service's own warnings
during the run are printed with every argument redacted (an exception as its
type, a number as itself, anything else as `<str>` / `<type>`), prefixed
with the file and, inside a unit, its item — the scheduler's unit-failure
line included (`bill-01.pdf item 0: error: call_readout(<str>): HTTP error:
ConnectError`, `bill-01.pdf item 0: warning: scheduler: '<str>' (<str>)
failed: LLMCallError`). This holds in both modes.

`--samples`, the `--deliberate-*` knobs and `--export-labels` belong to the
default mode, which `--mode fast` leaves unchanged; `--temperature`,
`--no-fit`, `--max-unseen-mass`, `--escalate-below`, `--answer`, `--bias` and
`--hints` belong to `--mode fast` — without it they are an argument error,
never silently ignored.

**Fitting a label readout — `--answer yesno | choice`** (ZT-603 phase 5).
`--answer` (default `rating`, everything above) asks each criterion as a
LABEL answer and fits that kind's `fast.calibration.label.<kind>` and
`fast.escalate_below.label.<kind>`:

```bash
# Tune: fit (yes / no on the presence pairs; PASS = yes, FAIL = no, MARGINAL left out)
docker exec classifier uv run --no-sync python bin/confidence_calibration.py --mode fast \
  --answer yesno --docs /data/calibration/zt603/docs/tune \
  --criteria /data/calibration/zt603/criteria.run2.json \
  --labels /data/calibration/zt603/labels/labels.json --model qwen3.8-solo \
  --concurrency 1 --out /data/calibration/zt603/runs/yesno_tune.json
# Holdout: the tune run's T, bias and threshold — never refit
docker exec classifier uv run --no-sync python bin/confidence_calibration.py --mode fast \
  --answer yesno --docs /data/calibration/zt603/docs/holdout \
  --criteria /data/calibration/zt603/criteria.run2.json \
  --labels /data/calibration/zt603/labels/labels.json --model qwen3.8-solo \
  --temperature 1.4 --bias -0.3 --escalate-below 75 \
  --concurrency 1 --out /data/calibration/zt603/runs/yesno_holdout.json
```

* **What is asked.** *yesno*: every criterion as `{"type": "label", "kind":
  "yesno"}` (its own `yes_means` / `no_means` kept; its `hint` dropped — a
  label takes no rubric), only those whose `options.hint` is in `--hints`
  (default `presence`: "is the feature there?" is the natural yes / no); the
  truth from `--labels` — PASS = yes, FAIL = no, MARGINAL left out (strict),
  or `yes` / `no` as written. *choice*: each criterion carries its own
  choice `options.answer` (judged when it sends `pass.labels`), and the truth
  is the right label's text (matched as a label is — case, spaces, quotes and
  brackets ignored).
* **Three readouts per unit**: the labels as listed (`fast/<name>`), the same
  prompt with the labels REVERSED (`fast_reversed/<name>` — both from one
  `options.answer.debias` pass; a refused first readout posts no second) and
  the reasoned label answer on the escalation model. Each record keeps both
  readouts' own data (`readouts.given` / `.reversed`: status, `probs` /
  `logprobs` keyed by the readout's symbol, `coverage`, `unseen_bound`,
  seconds), the reasoned answer's `{index, confidence}` and the truth as a
  label INDEX — no label text.
* **The fit** runs on the given-order readouts (the order production asks
  in): *yesno* a **Platt** `(T, bias)` — the log loss of the truth under
  `sigmoid(logit(P(yes)) / T + bias)`, a grid over the temperatures × biases
  -4..4, then Newton steps from the best cell; *choice* a temperature over its
  letters (a number-code readout is never calibrated, so it is left out). The
  rows, the escalation curve and the suggested `escalate_below` follow the
  rating's rules over the label readout's confidence (judged: the verdict
  side's probability), "right" meaning the label equals the truth. The block
  is `calibration: {label: {yesno: {temperature, bias, n, fitted_on,
  ground_truth}}}` beside `escalate_below: {label: {yesno: N}}`.
* **The holdout** takes `--temperature T` (and, yesno, `--bias B`; 0 when
  unset) with `--escalate-below N`, or `--no-fit` (the entry's own
  `label.<kind>` and `escalate_below.label.<kind>`), and ends with the same
  PASS / FAIL line as the rating's.
* **Order stability** — printed and in `summary.order_stability`, over the
  units read in BOTH orders: the **flip rate** (the likelier label differs
  between the orders), the **mean |ΔP(yes)|** (for choice the mean total
  variation of the two distributions), the **first-position lean** (the mean
  over both orders of P(the first-listed label) − 1 / the labels: positive =
  the model favours whatever is listed first, negative the second — what
  debias cancels), and the accuracy, AUROC, ECE and Brier of four answers:
  `given_raw` and `given_calibrated` (the service's answer without debias, on
  an entry without and with the kind's leaf), `reversed_raw` (the reversed
  readout alone) and `debiased_raw` (the service's answer with debias: the
  mean of the two raw readouts, `llm.answers.debiased_distribution` — never
  calibrated). No reversed or debiased row is calibrated: the leaf is fitted
  on the given order, and the service applies it to nothing else. A split is
  one run (its `--docs`); `order_stability(records)` takes several runs'
  records for a total (`qwen3.8-solo`'s: [§ Answers](#answers--optionsanswer),
  *Debias*).
* It prints counts and rates only — never a criterion, a label, a page or
  anything the model wrote.

## Fast mode — a one-token readout

`options.mode: "fast"` on an `llm` criterion asks the model for ONE token with
its reasoning OFF: the criterion's rubric on the digits 0-9, "Answer with one
digit." The classifier does not parse what the model wrote. It reads that one
position's top alternatives and their probabilities (`logprobs`), so the
answer is how likely each digit was — a distribution, not a single number. No
JSON, no stated confidence, no reason: prefill plus one token. It answers the
1-10 rating (score = digit + 1); the box loop after it runs per its own
`options.boxes.mode` (default reasoned), on the criterion's own model. A
label answer (`options.answer` `{"type": "label"}`) is read the same way, from
one letter per label — or a digit, or above the model's `label_cap` a 2-3
digit number code — and a hits answer from its count's digits: one digit 0-9
("9 or more"), or, on a model with `fast.prefill`, the number written out
with its unwritten digit branches resolved by short continuation readouts —
[§ Answers](#answers--optionsanswer). A value answer is the one fast answer
that is WRITTEN, not read from one position: the value written out greedily
(at most 64 tokens, posted once), its confidence the probability of the whole
written answer — [§ Values](#values--read-off-the-page).

**Where it runs.** Only on a model whose `models.yaml` entry has a `fast`
block ([§ Models](#models) — every field, and how to adjust it):
`qwen3.8-solo` (vision, 3 images) and `qwen3.5-4b` (text only) today.
`GET /models` → `supports.fast` and `GET /criterion-types` → `mode.fast_models`
list them for this container. The registry default, `muse-glimmer`, has
none — its reasoning cannot be turned off — so a fast criterion names a
fast-capable model in `options.model` (or the request's `model` does);
otherwise it is a 400 that says where the model came from and lists the
ones that can.

**What it costs.** Measured on the box (2026-11-12, a synthetic 384-px
image): 0.16 s per readout on `qwen3.8-solo` (p50 and p95 over 20 sequential
readouts, nothing else running); 0.18-0.20 s on `qwen3.5-4b` after a ~2 s
first call. A real page (~1000 px, ~2k prompt tokens) is expected at ~0.3-0.6
s; that is not measured yet. A reasoned scoring call on `muse-glimmer` takes
8.0 s at p50 and 19.2 s at p95 (the 14 days to 2026-11-12). A readout holds
one slot of its model's `max_concurrent` like any call — on `qwen3.8-solo`
those 3 slots are shared with chat — and writes one `llm_calls` row (kind
`fast`, `max_tokens` 1). The fast criteria on one page (with the same
`options.ocr`) send the same prefix
(system prompt, page image, context line, DOCUMENT TEXT block) and differ
only in the rubric, the `CRITERION:` line and the instruction, so the
server's prefix cache serves the page once. The fast system prompt is not
the reasoned one, so a page's fast and reasoned criteria do not share it.

**When to use it.** A criterion that a glance answers — a field is present,
the photo is sharp — gains little from seconds of reasoning. One that needs
reading and comparing (a total that must equal its line items) belongs on
`reasoned`. Accuracy against `reasoned` has not been measured yet (the ZT-603
evaluation set); compare on your own criteria before moving a production
list. A fast answer has no model-written reason; a caller who needs one uses
`reasoned`. A criterion that is usually a glance but sometimes needs reading
suits `adaptive`: the readout answers when it is sure, the reasoned call when
it is not ([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)).

**The request** — per criterion; the rest of the request is unchanged:

```json
{
  "documents": [{"type": "url", "data": "https://files.example.com/bill.pdf"}],
  "criteria": [
    {"name": "The amount due is visible",
     "options": {"hint": "presence", "model": "qwen3.8-solo", "mode": "fast"}},
    {"name": "The photo is sharp enough to read",
     "options": {"hint": "quality", "model": "qwen3.8-solo", "mode": "fast"}},
    {"name": "The total equals the sum of the line items", "options": {"hint": "presence"}}
  ]
}
```

* `mode`: `reasoned` (the default; `null` is the same), `fast`, or
  `adaptive` — this readout, escalated when unsure
  ([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)). Per
  criterion only — a request-level `mode` is a 400
  ([§ Request](#request)). `llm` criteria only: on `text` / `detector` / `cv`
  it is a 400 (a `cv` name's llm fallback always runs reasoned).
* It combines with `boxes` (the box loop runs after the readout per its own
  `options.boxes.mode` — default reasoned; it never follows `options.mode`
  ([§ The LLM enforcement loop](#the-llm-enforcement-loop)) — exactly as it
  does after a reasoned score: the readout's score gates it), `score: false` (it only
  leaves the overall: the readout is judged and reported as with `score:
  true`), `depends_on`, `aggregate`, `ocr` and `weight`, as any `llm`
  criterion.
* A text-only model (`qwen3.5-4b`) reads the page's text layer; its fast
  prompt says a criterion about how the page LOOKS cannot be judged from the
  text and is answered 4 (uncertain — score 5).
* It is guided by references like a reasoned criterion — one readout per
  example group, each calibrated as an unguided readout, combined by
  `options.reference.combine`
  ([§ How each answer type is guided](#how-each-answer-type-is-guided)).

**What the model is asked** (a presence criterion on a PDF page,
`qwen3.8-solo`; the body is `ModelSpec.fast_body`, [§ Models](#models)) —
the system prompt ends "Answer with one character, nothing else.", and the
user turn is the page image, then:

```
You are assessing a 1-page pdf document.

DOCUMENT TEXT (extracted, may contain OCR errors):
---
Total due $193.33
---


PRESENCE criterion — detect whether the feature is present in the document:
  9 = clearly present (PASS)  |  4 = uncertain or partially present (MARGINAL)  |  0 = clearly absent (FAIL)
  When DOCUMENT TEXT is provided above, a phrase in that text counts as evidence just as a visual observation does.

CRITERION: The amount due is visible

Rate this one criterion on the 0-9 scale above: 0-2 is FAIL, 3-5 is MARGINAL, 6-9 is PASS. Answer with one digit.
```

A `quality` criterion is asked to rate image quality on the 0-9 scale (0-2
FAIL, 3-5 MARGINAL, 6-9 PASS), and `auto` gets both, as in the reasoned
rubric. The wording is `config.py` § Prompt wording (`FAST_*`). The entry's
`fast.strip_markers` (chat-template markers that would turn thinking back
on) are removed from the criterion name and the text layer.

**How the answer is read** (`common.logprobs.option_distribution`, then
`llm.confidence.rate_readout`):

1. The first generated position that is not whitespace. Each listed
   alternative is trimmed of whitespace and `[ ( ) ] . :` and compared with
   the digits in exact case, so `9`, `[9`, `(9`, `9]` and ` 9` all count as
   `9`, summed (the model writes `[B`-style tokens for 0.5-12% of the mass).
2. `coverage` = the probability that matched a digit; under the entry's
   `fast.min_coverage` (0.5) the unit errors. `unseen_bound` = an estimate of
   what the digits missing from the list hold (a heuristic — [§ Models](#models),
   `max_unseen_mass`); at or above `fast.max_unseen_mass` (0.02) the unit
   errors (the probability cap). Mode `adaptive` escalates either instead
   ([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)).
3. The digits' probabilities, renormalised (and temperature-scaled when
   `fast.calibration.rating` is fitted), are the scores 1-10.
   **`verdict`** = the band with the most probability (FAIL 1-3, MARGINAL
   4-6, PASS 7-10 — or the criterion's own `options.answer.pass` bands, two
   when the block has no MARGINAL band; a tie goes to the lower band).
   **`score`** = the most
   probable score inside that band (a tie to the lower score) — so it can
   differ from the single most likely digit: digit 9 at 0.40 and digits 5
   and 4 at 0.30 each is MARGINAL (0.60), score 5. **`confidence`** = round(100 × that
   band's probability). **`reason`** = a service-written line of the band
   probabilities (`Fast readout (no reasoning): PASS 0.93, MARGINAL 0.05,
   FAIL 0.02.`; two bands under a block with no MARGINAL band — under
   `score: false` too).

A label answer's readout is read the same way over its own symbols — the
letters of the model's `fast.alphabet` (`A`, `B`, … in list order), the
digits 0-9 when a label is itself a readout letter, or, above the model's
`label_cap` (`GET /models` → `fast.label_cap`), number codes 10-99 /
100-999 written over 2-3 tokens and read digit by digit
(`common.logprobs.code_distribution`) — and judged by its `pass.labels`
instead of the bands. A yesno or choice answer with `debias: true` reads the
labels twice, as listed and reversed, and answers from the mean of the two
raw readouts, never calibrated ([§ Answers](#answers--optionsanswer), *Debias*). A hits answer's readout reads a count: one digit 0-9
("9 or more") on a model without `fast.prefill`, or, on one with it, the
number written out (`common.logprobs.number_step`), each digit branch the
model did not write resolved by a short prefilled continuation readout
(label `resolve/<name>#<k>`, call kind `resolve`, never retried) — and is
judged against `pass.min` ([§ Answers](#answers--optionsanswer), *Hits*).

**The result** — the same entry shape as any `llm` criterion (here the
scripted readout `9` 0.62, `8` 0.18, `[9` 0.05, …):

```json
"The amount due is visible": {
  "status": "ok", "type": "llm", "method": "llm", "score": 10, "verdict": "PASS", "confidence": 93,
  "reason": "Fast readout (no reasoning): PASS 0.93, MARGINAL 0.05, FAIL 0.02.",
  "detail": {
    "metric": "score", "value": 10, "hint": "presence", "model": "qwen3.8-solo",
    "image_sent": true, "text_sent": {"chars": 0, "truncated": false, "budget": 60000, "source": "none"},
    "confidence": {
      "method": "readout", "source": "readout", "headline": "readout",
      "stated": null, "stated_defaulted": false, "calibrated": null,
      "verdict_probability": 0.9278, "band": {"PASS": 0.9278, "MARGINAL": 0.0515, "FAIL": 0.0206},
      "distribution": {"1": 0.0052, "2": 0.0155, "3": 0.0, "4": 0.0, "5": 0.0206, "6": 0.0309,
                       "7": 0.0, "8": 0.0412, "9": 0.1856, "10": 0.701},
      "expected_score": 9.3351, "entropy_bits": 1.4026, "certainty": 0.5778,
      "coverage": 0.97, "unresolved": [], "samples": null, "note": null, "unseen_bound": 0.0
    },
    "mode": "fast"
  },
  "options_used": {"hint": "presence", "…": "…", "model": "qwen3.8-solo", "mode": "fast"},
  "…": "…"
}
```

`detail.mode` (and `options_used.mode`) appear only when the criterion sent
`options.mode`, so a criterion without it is answered and reported exactly
as before; an explicit `mode: "reasoned"` is the reasoned answer with
`detail.mode: "reasoned"`. `detail.confidence` is described in
[§ Result details](#result-details--the-same-shape-on-every-type) and
[§ Confidence](#confidence--measured-then-calibrated). A readout is never
saved as a reference's expected answer ([§ References](#references)).

### Fast-mode errors and troubleshooting

At submit, each a 400 naming the field and nothing queued: a request-level
`mode`; `mode` at a criterion's top level; `options.mode` on `text` /
`detector` / `cv`; a value other than `reasoned` / `fast` / `adaptive`;
`fast` on a model with no `fast` block; a label answer the
model's readout cannot name — a label that is a readout letter beside 11 or
more labels, a digit label under digits, a number the codes could take, more
than 900 labels; and a hits answer that needs more than one digit (no
`up_to`, or an `up_to` over 9) on a model without `fast.prefill`
([§ Answers](#answers--optionsanswer), *Refusals*).

At run time a readout is posted ONCE and **never retried** — the same prompt
gets the same probabilities — and a refused one fails its unit alone
(`status: "error"`, the message in `error`, `complete: false`); the job
completes. The first three count in
`classifier_readout_incomplete_total{model, kind, reason}`:

| The unit's `error` | Why | Fix |
|---|---|---|
| `readout incomplete: coverage 0.31 < 0.5 (models.yaml fast.min_coverage; the model wrote 'I') — use mode 'reasoned' for this criterion` (`reason="coverage"`) | Under `fast.min_coverage` of the answer position's probability went to a digit: the model wanted to write something else | Send the criterion `reasoned` — worded that way, it does not suit a one-digit answer on this page. Lowering `min_coverage` hides it, and the reported probabilities then overstate |
| `readout incomplete: the response carried no token probabilities at choices.0.logprobs.content (models.yaml confidence.logprobs.entries_path) — use mode 'reasoned' for this criterion` (`reason="coverage"`) | The response had no logprobs where the entry says to read them | Check the provider returns logprobs, and the entry's `confidence.logprobs.entries_path` / `top_key` |
| `probability cap reached: 3 of 10 labels were not among the top 20 alternatives and could hold up to 0.06 (fast.max_unseen_mass 0.02); raise models.yaml fast.top_logprobs together with the server's --max-logprobs — use mode 'reasoned' for this criterion` (`reason="cap"`) | The readout is spread thin, and digits the list did not include could hold enough to change the verdict | Raise the entry's `fast.top_logprobs` together with the server's `--max-logprobs` (server first — [§ Models](#models), *Adjusting it*), or send the criterion `reasoned` |
| `the server refused top_logprobs 64 — its --max-logprobs is lower: raise it (ai/vllm) or lower models.yaml fast.top_logprobs (model 'qwen3.8-solo')` | The server answered a 4xx about logprobs: the entry asks for more alternatives than the server allows — `qwen3.8-solo` recreated without `--max-logprobs 64`, or the entry raised before the server | Put the flag back (`make up vllm qwen3.8-solo`) or lower the entry, then `docker restart classifier` |
| `model 'X' has no fast block in models.yaml any more (the registry changed after this job was submitted) — use mode 'reasoned' for this criterion` | The entry lost its `fast` block between submit and run | Resubmit; the submit check now refuses it, naming the fast-capable models |
| `probability cap reached: the number answer (25 labels, over this model's one-token label_cap 19) was not settled — 0.4 went to number groups the model did not write and up to 0.0 to numbers not listed (fast.max_unseen_mass 0.02); raising fast.top_logprobs does not help a number answer; a reasoned answer settles it (mode 'adaptive' escalates to one) — use mode 'reasoned' for this criterion` (`reason="cap"`) | A label answer over the model's `label_cap` reads a number code, and the model was torn between first digits: the mass on the ones it did not follow is not guessed | Send that criterion `adaptive` (it escalates) or `reasoned`; fewer labels (up to `label_cap`) read as letters |
| `model 'X' can no longer read this criterion's answer in one readout (criterion 'Y': … — the submit check's wording; the registry changed after this job was submitted) — use mode 'reasoned' for this criterion` | A label or hits answer's readout no longer fits the entry (`top_logprobs`, `alphabet` or `prefill` changed between submit and run) | Resubmit; the submit check now says what to change |
| `probability cap reached: the count was not settled — 0.03 stayed on digit branches the resolution did not read (2 of fast.prefill.max_calls 8 continuations used; branches under fast.prefill.min_mass 0.005 are not followed, and a failed continuation is not retried) (fast.max_unseen_mass 0.02); mode 'adaptive' escalates such a count; mode 'reasoned' states it — use mode 'reasoned' for this criterion` (`reason="cap"`) | A hits count whose unsettled mass holds the cap, told part by part, each with what moves it: sendable branches the continuations did not read (`fast.prefill.max_calls` / `min_mass`), branches written after whitespace (no continuation can send them), counts past the readout's digits (`CLASSIFIER_HITS_CAP` sets them), a one-digit answer's run past its digit, unlisted digits (`fast.top_logprobs`) | Send it `adaptive` (it escalates) or `reasoned`; raise what its part names |
| `readout incomplete: coverage 0.43 < 0.5 (models.yaml fast.min_coverage; the model wrote '2' — after 1 continuation(s), which read part of their branches' mass as no number (a ',' or '.' after a digit: 1,200, 1.5)) — use mode 'reasoned' for this criterion` (`reason="coverage"`) | A number-path count whose continuations read too much of their branches' mass as no number (the `1,` of `1,200`) | Send it `adaptive` or `reasoned` |
| `readout incomplete: coverage 0.38 < 0.5 (models.yaml fast.min_coverage; the model wrote '1' — a one-digit answer that runs past its digit is outside coverage) — use mode 'reasoned' for this criterion` (`reason="coverage"`) | A one-digit hits readout whose model wrote more than one digit | Send it `adaptive` or `reasoned`, or use a model with `fast.prefill` (the number path) |
| `readout incomplete: coverage 0.31 < 0.5 (models.yaml fast.min_coverage; the model wrote 'I') (the reversed-order readout of a debiased answer) — use mode 'reasoned' for this criterion` (any refusal above, then the order) | One of a debiased label answer's two readouts was refused or capped — either order is the readout's failure (a half-debiased answer would be the biased one); a refused given readout posts no reversed one | Send it `adaptive` (it escalates) or `reasoned`, or drop `debias` |

Any other transport failure (a timeout, a 5xx) is the usual `model 'X' call
failed: …`, and a 2xx whose body is not JSON (a proxy's error page, a
truncated body) is `unexpected response from model 'X': not JSON (…)`; neither
is retried. To see readouts at work: `llm_calls` rows of
kind `fast` ([§ Model usage](#model-usage)),
`classifier_llm_call_seconds{kind="fast"}` and the counter above.

### Adaptive mode — escalate when unsure

`options.mode: "adaptive"` on an `llm` criterion runs the fast readout above
on the criterion's model and keeps it when it is sure. When it is not — its
confidence is under a threshold, or it could not be read — today's
**reasoned** scoring call on the **escalation model** answers instead. Most
pages then cost a readout, and only the unsure ones a reasoned call. It
answers the 1-10 rating, a count, a label or a value, like fast — a hits,
label or value answer escalates to its own reasoned call
([§ Answers](#answers--optionsanswer)).

**Where it runs.** The criterion's effective model needs a `fast` block (the
fast-mode 400 otherwise, naming the mode), and the escalation model must be
available. The escalation model is the entry `CLASSIFIER_ESCALATION_MODEL`
names — by default the registry default, `muse-glimmer`
([§ Models](#models)); `GET /models` → `escalation` and `GET
/criterion-types` → `mode.escalation` name it for this container. **It may be
an external host** (the operator designates it): an escalated page and its
text go there, so check `escalation.host` before sending pages that must stay
on the box. route-policy never sends adaptive criteria.

**The request** — per criterion, like `fast`:

```json
{"name": "The account number is legible",
 "options": {"hint": "quality", "model": "qwen3.8-solo", "mode": "adaptive", "escalate_below": 85}}
```

* `escalate_below` (optional, an integer 0-100, `adaptive` only — a 400 with
  any other mode, and on `text` / `detector` / `cv`) is the threshold. Unset,
  it is the criterion's model's `fast.escalate_below.<answer type>` in
  `models.yaml` — `.rating` for the 1-10 rating, `.hits` for a count,
  `.label.yesno` / `.label.choice` / `.label.levels` for a label, `.value`
  for a value (its written answer's probability; an unreadable written answer
  escalates whatever the threshold) (`GET
  /models` → `fast.escalate_below`; 80 where the entry sets none —
  [§ Models](#models)). `0` escalates only a readout that could not be read;
  `100` escalates every readout short of 100. A fitted
  `escalate_below.rating` is fitted on the default bands, so a rating with
  its own pass block must send `escalate_below` (a 400 otherwise: *mode
  'adaptive' escalates when the readout's confidence is under a threshold,
  and every fitted escalate_below.rating (GET /models) is fitted on the
  default bands (PASS 7, MARGINAL 4); this criterion's pass block is {"min":
  9, "marginal_min": 4} — send options.escalate_below (0-100) for it*) —
  under a block with no MARGINAL band the signal is never under 50.
* Everything else combines as for `fast`: `boxes`, `score: false`,
  `depends_on`, `aggregate`, `ocr`, `weight`. It is guided by references:
  the combined guided readouts' confidence is the signal, and an escalation
  is guided by the same examples on the escalation model
  ([§ How each answer type is guided](#how-each-answer-type-is-guided)).
* Neither `mode` nor `escalate_below` is part of the criterion's identity,
  and `options_used` echoes each only when sent.

**What happens, per item** (`analysis/llm_eval.py`):

1. **The readout** on the criterion's model, exactly as in fast mode (label
   `fast/<name>`, kind `fast`).
2. **The decision.** It escalates when the readout is **incomplete**
   (coverage under `fast.min_coverage`, or no logprobs in the response) or
   **capped** (the probability cap) — which fast mode would fail — or when
   its **signal**, the readout's headline confidence (after the entry's
   `fast.calibration.<answer type>[.<label kind>]` when one is fitted, read
   under the criterion's own pass block, and computed even for a `score:
   false` criterion — a label's then is its label's probability, a count's
   its count's), is **under** the threshold. At or over it, the readout is
   the answer.
3. **The escalation** is today's reasoned scoring call for the criterion —
   the same hint and rubric, the same text layer and `options.ocr` — on the
   escalation model, with ITS settings: its reasoning and token budgets, the
   text cut to its `text_char_budget`, the page image only if it has
   `vision`, and its `confidence` request and headline — guided by the
   criterion's examples when it has `options.reference` (one call per example
   group, `escalate/<name>/ref<k>`). Label `escalate/<name>`, call kind `escalate` — one
   `llm_calls` row per request, retried on a parse failure like any scoring
   call, holding a slot of the escalation model's `max_concurrent`. A hits,
   label or value answer escalates to its own reasoned call instead (the
   count's, the label list's or the value's answer-first scaffold): label
   `escalate_answer/<name>`, call kind `escalate_answer`, never measured
   (`detail.escalation.fast` adds a value readout's `value`).
4. **The answer** is the escalation's when it escalated (`detail.mode:
   "reasoned"`, `detail.model` the escalation model's id, its own
   `detail.confidence`, `image_sent` / `text_sent` and model-written
   `reason`), else the readout's (`detail.mode: "fast"`, the readout's
   service-written reason). The box loop (`options.boxes`) then runs on the
   criterion's OWN model, per its own `options.boxes.mode` (default
   reasoned), gated by that answer's score — exactly as after a reasoned
   score. The escalation model never locates.

**`detail.escalation`** — on every adaptive unit:

| Key | Meaning |
|---|---|
| `escalated` | `true` when the escalation's answer is the result |
| `model` | The escalation model's registry id (set whether or not it escalated) |
| `threshold` | The threshold that applied: `options.escalate_below`, else the model's `fast.escalate_below.<answer type>[.<label kind>]` |
| `signal` | The readout's confidence (a label without a verdict: its label's probability); `null` when the readout could not be read |
| `why` | `null` when the readout stood; else `confidence 62 < 80`, or the readout's own `readout incomplete: …` / `probability cap reached: …` |
| `error` | `null`, or why the escalation failed — the readout's answer then stands with `escalated: false` |
| `fast` | `null`, or — only when it escalated — the readout it replaced: `{model, score, verdict, confidence, label, count, coverage}`; `label` is a label answer's and `count` a hits answer's (`null` otherwise); `score` / `verdict` / `confidence` are `null` when the readout could not be read, and `score` / `verdict` for a label without a verdict; `coverage` is `null` when the response had no logprobs |

The escalated result (a quality criterion on `qwen3.8-solo`, escalating to
`muse-glimmer`):

```json
"The account number is legible": {
  "status": "ok", "type": "llm", "method": "llm", "score": 4, "verdict": "MARGINAL", "confidence": 50,
  "reason": "The last four digits are blurred.",
  "detail": {
    "metric": "score", "value": 4, "hint": "quality", "model": "muse-glimmer",
    "image_sent": true, "text_sent": {"chars": 1840, "truncated": false, "budget": 60000, "source": "native"},
    "confidence": {"method": "stated", "source": "stated", "headline": "calibrated", "stated": 70,
                   "calibrated": 50, "…": "…"},
    "mode": "reasoned",
    "escalation": {
      "escalated": true, "model": "muse-glimmer", "threshold": 85, "signal": 62,
      "why": "confidence 62 < 85", "error": null,
      "fast": {"model": "qwen3.8-solo", "score": 8, "verdict": "PASS", "confidence": 62, "label": null,
               "count": null, "coverage": 0.98}
    },
    "escalations": {
      "units": 1, "escalated": 1, "escalation_failed": 0, "readout_failed": 0,
      "why": {"confidence": 1, "incomplete": 0, "cap": 0}, "models": ["muse-glimmer"],
      "summary": "escalated on 1 of 1 page"
    }
  },
  "options_used": {"hint": "quality", "…": "…", "model": "qwen3.8-solo", "mode": "adaptive",
                   "escalate_below": 85},
  "…": "…"
}
```

A readout that stood carries `"mode": "fast"`, the readout's `model`,
`confidence` block and reason, `"escalation": {"escalated": false,
"model": "muse-glimmer", "threshold": 80, "signal": 93, "why": null,
"error": null, "fast": null}`, and its page's `escalations` with
`"escalated": 0`, `"models": []` and `"summary": "escalated on 0 of 1
page"`. Under a `mean` aggregate `escalation` is
per item (in `items[]` only), and the stable keys `model` / `mode` /
`image_sent` are the first member's — one page may have escalated and
another not ([§ Result details](#result-details--the-same-shape-on-every-type));
under `any` / `worst` / `all` they and `escalation` are the chosen page's.
`detail.escalations` (below) counts every page.
`score: false` changes none of it: `escalation.signal`, `escalation.fast`
and the reason are reported as with `score: true` (it only leaves the
overall). A label without a verdict (a choice / levels without
`pass.labels`) has no `fast.score` / `fast.verdict`; its `signal` and
`fast.confidence` are its label's probability
([§ Answers](#answers--optionsanswer)). An escalation whose answer could not
be parsed keeps the call's own message as its `error` (it quotes the
answer's start).

**`detail.escalations`** — what adaptive did across every page the result
covers, so a criterion over several pages or documents says it in one key
(`analysis/llm_eval.py` `combine_escalations`):

| Key | Meaning |
|---|---|
| `units` | The pages counted. A page counts itself (`1`); every aggregate adds its members' — the documents level adds each document's pages, so `units` is pages, never documents. An errored or skipped page is not counted, as it is left out of the aggregate's score and `values` (the criterion's `complete: false` and `reason` say so); an unreadable readout whose escalation also failed errors its page, so it is not counted either |
| `escalated` | Pages the escalation model answered |
| `escalation_failed` | Pages whose escalation failed — the readout's answer stood there (`escalation.error`) |
| `readout_failed` | Pages whose readout could not be read (incomplete / capped); each of them escalated |
| `why` | `{confidence, incomplete, cap}` — every page that escalated or tried to, by reason (the `why` of `classifier_escalations_total`); they add up to `escalated + escalation_failed` |
| `models` | The escalation model ids that answered, each once, in page order (`[]` when none did) |
| `summary` | `escalated on 2 of 5 pages`, plus ` and 1 escalation failed` when one did (`config.ESCALATIONS_SUMMARY*`; `1 page`, `2 escalations`) |

It is on every adaptive result — a single page's too (`units: 1`, so a
single-page criterion reads the same key), each `items[]` entry's (its own
page), and every aggregate's, where it is **rebuilt** from all the members
under every rule: never the chosen page's under `any` / `worst` / `all`, nor
the first page's under `mean` (`rebuilt: true` in `GET /criterion-types`).
`score: false` changes nothing here either. Five pages, page 1 escalated on
confidence and page 3 on an incomplete readout, `aggregate: "mean"`:

```json
"detail": {
  "metric": "score", "hint": "quality", "model": "qwen3.8-solo", "image_sent": true,
  "mode": "fast", "value": 6.8,
  "escalations": {
    "units": 5, "escalated": 2, "escalation_failed": 0, "readout_failed": 1,
    "why": {"confidence": 1, "incomplete": 1, "cap": 0}, "models": ["muse-glimmer"],
    "summary": "escalated on 2 of 5 pages"
  },
  "aggregate": {"rule": "mean", "level": "pages", "from": null,
                "values": {"item 0": 10, "item 1": 2, "item 2": 10, "item 3": 2, "item 4": 10}}
}
```

(`model` / `mode` are page 0's, whose readout stood; `items[1]` and
`items[3]` carry `"mode": "reasoned"`, `"model": "muse-glimmer"` and their
own `escalations` with `units: 1, escalated: 1`.)

**When something fails** — a failed escalation never costs a complete
readout's answer:

| Situation | Result |
|---|---|
| The readout was under the threshold; the escalation failed (an HTTP error, a timeout, no parseable answer after the retries, the escalation model unavailable at run time, a text-only escalation model on a page with no text) | The readout's answer stands: `escalated: false`, `why` set, `error` the failure (`escalation model 'x' is unavailable: …`, `escalation model 'x' is text-only and this page has no text layer (source 'none')`, or the call's own message) |
| The readout could not be read (incomplete / capped); the escalation answered | The escalation's answer: `escalated: true`, `signal: null`, `fast` with a null score / verdict / confidence |
| The readout could not be read AND the escalation failed | The unit errors (`status: "error"`): `readout incomplete: … — and the escalation to model 'muse-glimmer' failed: …` |
| The readout's own request failed (a timeout, a 5xx, the server refusing `top_logprobs`) | The unit errors, as in fast mode — a transport failure is not "unsure", so nothing escalates |
| The criterion's model lost its `fast` block after submit | The unit errors, as in fast mode |

At submit, each a 400 with nothing queued — besides fast mode's (above):
`escalate_below` with a mode other than `adaptive`, outside 0-100, or on a
`text` / `detector` / `cv` criterion; an adaptive criterion while the
escalation model is unavailable (*criterion 'X' has options.mode 'adaptive',
and the escalation model 'x' (CLASSIFIER_ESCALATION_MODEL; GET /models
escalation) is unavailable: … — make it available, point
CLASSIFIER_ESCALATION_MODEL at an available entry, or use mode 'fast' or
'reasoned'*); an adaptive criterion whose escalation model is text-only, on a
photo with OCR off or `options.ocr: "never"`; and an adaptive criterion in
`POST /references` `criteria` ([§ Creating one](#creating-one--post-references)).

**What it costs.** Per item, one readout (~0.2-0.6 s on its model, as in
fast mode) plus, for the escalated share, one reasoned call on the escalation
model (`muse-glimmer`: 8.0 s at p50, 19.2 s at p95 — [§ Fast mode](#fast-mode--a-one-token-readout)).
So model-seconds per item ≈ readout + escalation rate × reasoned call, and
the threshold sets the rate. Each call holds a slot of its OWN model's
`max_concurrent` — the readout on the criterion's model, the escalation on
the escalation model's — and a unit keeps its job slot while it waits for
either. Read it in `classifier_escalations_total{model, why, outcome}`
([§ Concurrency and durability](#concurrency-and-durability)), the
`escalate` kind of `classifier_llm_call_seconds` and of
[`GET /jobs/{job_id}/usage`](#get-jobsjob_idusage) → `by_kind`, and each
unit's `detail.escalation`.

**Tuning `escalate_below`.** The default 80 is a guess until it is measured
(`hits` and the label kinds — `yesno`, `choice`, `levels` — are 80 on both
fast entries until fitted; the tool below measures `rating`, and with
`--answer yesno` / `choice` that label kind's). `qwen3.8-solo`'s
`label.yesno` is measured and kept at 80, its `label.choice` measured at 75
(2026-12-01: tune's suggestion, 50, missed the holdout check by 2.5 points;
75 is the lowest line within one point of the reasoned answer on both splits
— holdout 87.1% against 87.9%, escalating 15–23% of pages; `models.yaml`
has the numbers).
`qwen3.8-solo`'s is measured (2026-11-16, the ZT-603 evaluation set, escalating
to `muse-glimmer`): 50, with the readout temperature 1.834. On the 140-pair
holdout adaptive answered 88.6% right against the reasoned 89.3% (the floor
88.3%), escalating 9.3% of pages at 1.75 model-seconds a page against 4.53;
thresholds 50–80 were within one or two pages of each other on both splits.
`bin/confidence_calibration.py --mode fast`
([§ Confidence](#confidence--measured-then-calibrated)) runs the readout and
the reasoned answer on labelled pages and prints, for each threshold from 50
to 95, the **escalation curve**: the share escalated, the accuracy of the
adaptive result and the model-seconds per item — beside the reasoned
baseline (both over every labelled unit, an unanswered one counted wrong).
It suggests the lowest threshold whose accuracy is within
`--max-accuracy-loss` (0.01) of the baseline, and prints it with the fitted
temperature as a block for the entry's `fast:` (`calibration` and
`escalate_below` — fit both together, since the threshold is read on the
calibrated confidence). Fit it on a `tune` split and check it once on a
`holdout` split at that temperature, cap and threshold
(`--temperature T --escalate-below N` with the tune run's
`--max-unseen-mass`, or `--no-fit` after pasting; the run ends with PASS or
FAIL for that threshold — `checked_escalate_below`; never a refit, and the
holdout run's block is read, not pasted —
[§ Confidence](#confidence--measured-then-calibrated)). Paste the tune block
and `docker restart classifier`; a caller with its own trade-off sends
`options.escalate_below`.

## Answers — `options.answer`

Every criterion answers in one of four **answer types** — its unit — and
`options.answer` names it (ZT-603 phases 3 and 3b, and the value type; code
`llm/answers.py`, the judging and each level's rule in `units/judging.py` and
`units/combining.py`):

| `type` | What is answered | Pass block (`pass`) | Verdicts | Criterion types |
|---|---|---|---|---|
| `rating` | a 1-10 score | `{"min": 7, "marginal_min": 4}` — the defaults; decimals allowed | PASS at `min` or more, MARGINAL at `marginal_min` or more, else FAIL (`min` = `marginal_min`: no MARGINAL band) | `llm` (the default), `text`, `cv` and `detector` (fixed, default bands) |
| `hits` | a count (0, 1, 2, …) | `{"min": 1}` — the default | `llm`: PASS (10) iff the count reaches `min`, else FAIL (1); `text`: its rubric ([§ `text` criteria](#text-criteria)) | `text` (the default), `llm` |
| `label` | one label of a list — `kind` `yesno`, `choice` or `levels` | `{"labels": [...]}` — yesno `["yes"]` by default; a choice / levels has a verdict only with it | PASS (10) iff the probability on the `pass` labels is over 0.5, else FAIL (1) — never MARGINAL | `llm` |
| `value` | the value the criterion names, read off the page — `format` `text`, `number` or `date` | none (a 400): its verdict is whether it was found | PASS (10) when found, FAIL (1) when not — never MARGINAL | `llm` |

```json
{"type": "rating"}
{"type": "rating", "pass": {"min": 8, "marginal_min": 5}}
{"type": "rating", "pass": {"min": 7.5, "marginal_min": 7.5}}
{"type": "hits", "pass": {"min": 2}}
{"type": "hits", "up_to": 20}
{"type": "label", "kind": "yesno", "pass": {"labels": ["yes"]}}
{"type": "label", "kind": "yesno", "yes_means": "a signature in ink", "no_means": "blank or typed"}
{"type": "label", "kind": "choice", "labels": ["PG&E", {"label": "SCE", "means": "Southern California Edison"}, "other"],
 "pass": {"labels": ["PG&E"]}}
{"type": "label", "kind": "levels", "levels": ["poor", "ok", "good"], "pass": {"labels": ["ok", "good"]}}
{"type": "value"}
{"type": "value", "format": "number"}
{"type": "value", "format": "date"}
```

**Per criterion type** (`config.ANSWER_TYPES_BY_CRITERION`, the one table —
`GET /answer-types` → `criterion_types`):

| Criterion type | `options.answer.type` takes | `null` means |
|---|---|---|
| `llm` | `rating`, `hits`, `label`, `value` | `{"type": "rating"}`, the default bands — the 1-10 rating every llm criterion always answered |
| `text` | `hits`, `rating` | `{"type": "hits"}`, `pass.min` 1 — its matches, as always |
| `cv` | — `options.answer` is a 400 that describes its fixed rating | the rating, default bands |
| `detector` | — the same | the rating, default bands |

`label` or `value` on a `text` criterion is a 400 (a deterministic search
has no label distribution, and reads no value off the page). Every type
works in every mode — `reasoned`, `fast`, `adaptive` — on `llm`, and on
`text` (which has no mode). **`options.hint` belongs to the rating alone**: it
picks the rating's 1-10 rubric and nothing else reads it — unset is `null`
(`auto` on a rating, filled by `resolve()`), and ANY `hint`, `auto` included,
on a hits, label or value answer is a 400; their `options_used` carries no
`hint`. [`GET /answer-types`](#get-answer-types)
serves every type's schema, defaults, rules and readouts for this container.

### The verdict — `pass` (and what `score: false` leaves alone)

Every answer is **judged** by its pass block, whatever `score` says
(`score: false` only leaves the criterion out of the overall) — except a
label `choice` / `levels` without `pass.labels`, which has no verdict:

* **Every pass key is optional**: unset is its default, so `"pass": {}` is
  the type's defaults on every type (rating 7 / 4, hits `min` 1, yesno
  `["yes"]`) and a block can send one key alone. A `choice` / `levels` has a
  verdict only with `pass.labels`; without them — missing, `null` or `{}` —
  it reports its label with `score` / `verdict` `null` and must be sent with
  `score: false` (otherwise a 400: it has no verdict to count toward the
  overall).
* **rating** — `min` is the PASS line and `marginal_min` the MARGINAL line,
  each a number 1-10 (an integer or a decimal: `7.5`), `marginal_min <= min`
  (equal: no MARGINAL band). Every rating verdict of the criterion is read
  against its block — the unit's, each aggregate level's, the
  [`depends_on` gate](#dependencies)'s, the [box loop](#the-llm-enforcement-loop)'s
  presence gate, a reference example's caption, adaptive's signal — and compared EXACTLY on the
  unrounded score, a decimal line as the decimal sent (`7.4` is 37/5, so a
  closeness of 7.4 PASSes a `min` of 7.4). The rubric the model is asked
  (`options.hint`) does not move: the pass block is the caller's judgement on
  top of the 1-10 scale, so the prompts are byte-identical whatever the block
  says. `cv` and `detector` criteria always judge by the default block.
* **hits** — `min` (an integer 1 to `CLASSIFIER_HITS_CAP` — 1000 by
  default; 1 when unset) is the count that PASSes. The count is read in
  full; an `llm` hits answer may send **`up_to`** (1 to the cap, `llm` only)
  to bound how far it must be exact: counts below it are resolved exactly
  and `up_to` or more is ONE bucket ("9+" at `up_to` 9). `up_to` is at least
  `pass.min` (the bucket then sits at or above the pass line, so it never
  moves the verdict) and never beside a `mean` level (a mean of bucketed
  counts cannot be read against `pass.min`) — each a 400.
* **label** — `pass.labels` names the labels that PASS: never one twice and
  never all of them (nothing could FAIL); an empty list is a 400.
* **value** — no `pass` (a 400): PASS when the value was found, FAIL when it
  is not on the page ([§ Values](#values--read-off-the-page)).
* A label without a verdict is left out of the weighting (it is `score:
  false`), and no criterion may `depends_on` it
  ([§ Left out of the overall](#left-out-of-the-overall--score-false)); a
  hits, label or value answer needs no geometry, so it is accepted without
  `options.boxes` and on a request with no page image.

**`options_used.answer`** is ALWAYS the resolved answer, on every `llm` and
`text` criterion, every default filled in — itself a valid input (cv and
detector carry none):

| Sent | `options_used.answer` |
|---|---|
| nothing on `llm`, or `{"type": "rating"}` | `{"type": "rating", "pass": {"min": 7, "marginal_min": 4}}` |
| nothing on `text`, or `{"type": "hits"}` | `{"type": "hits", "pass": {"min": 1}, "up_to": null}` |
| `{"type": "hits", "up_to": 9}` (`llm`) | `{"type": "hits", "pass": {"min": 1}, "up_to": 9}` |
| a label | `{"type": "label", "kind": …, the labels as `{"label", "means"}` (`means` `null` when not given), "pass": {"labels": [...]}}` — `pass.labels` in label order, yesno's default filled in (`null` for a choice / levels sent without one); a yesno or choice adds `"debias"` (`false` when unset — part of the identity: a debiased answer is another measurement) |
| `{"type": "value"}` | `{"type": "value", "format": "text"}` — `format` filled in (part of the identity: a number is another question than a text) |

A resolved rating line stays as sent (an int stays an int, a decimal a
float). It is part of the criterion's **identity** (`identity()`) in that
form: the criterion type's null resolution equals unset (`{"type":
"rating"}` on llm, `{"type": "hits"}` on text), and a non-default pass block
is another question where identity is compared — when `from_job` copies a
job's answers into a reference, and when two references' criteria of one name
are merged ([§ Inheritance](#inheritance-auto-and-optionsreference)). It does
not change how a reference finds the criterion
([§ The matching order](#how-a-criterion-finds-its-examples--the-matching-order)):
a reference still guides a rating with a pass block, its examples re-judged
under that block ([§ Boxes, hints and references](#boxes-hints-and-references)).
`request.criteria` echoes `answer` as sent (`null` when unset).

**Every refusal ends with the type's accepted schema** — the same sentence
`GET /answer-types` → `types.<type>.accepts` serves (`config.ANSWER_ACCEPTS`;
cv / detector: `ANSWER_FIXED_RATING`):

| Type | The sentence a refusal ends with |
|---|---|
| `rating` | `a rating answer is {"type": "rating", "pass": {"min": 1-10, "marginal_min": 1-10}} — pass optional (min 7, marginal_min 4 when unset; marginal_min <= min, equal = no MARGINAL band; decimals allowed); it aggregates by any, worst / all or mean` |
| `hits` | `a hits answer is {"type": "hits", "pass": {"min": 1-1000}, "up_to": 1-1000} — pass optional (min 1 when unset); up_to optional, llm only (counts below up_to are resolved exactly and up_to or more is one bucket — "9+" at up_to 9; at least pass.min, and never with a mean level); it aggregates by any, worst / all, mean or sum` |
| `label` | `a label answer is {"type": "label", "kind": "yesno" \| "choice" \| "levels", …, "pass": {"labels": [...]}} — yesno: yes_means?, no_means?, pass labels ["yes"] (the default) or ["no"], debias? (true: mode fast / adaptive only); choice: labels (2+), debias? (true: mode fast / adaptive only); levels: levels (2+, lowest first); choice / levels have a verdict only with pass (without it: score: false); it aggregates by any, worst / all or mean (a choice without pass by mean only)` |
| `value` | `a value answer is {"type": "value", "format": "text" \| "number" \| "date"} — format optional (text when unset); no pass (its verdict is whether it was found: PASS 10, else FAIL 1); llm only; it aggregates by any or worst / all` |
| `cv` / `detector` | `options.answer: a cv criterion is judged in a fixed rating — the 1-10 score its OpenCV detector's curve (or its fallback) gives, PASS 7 and up, MARGINAL 4 to under 7, FAIL under 4 — and takes no options.answer; aggregate it by any, worst / all or mean; use an llm criterion for hits or a label` (detector: "the 1-10 score its best box earns") |

### Labels, and the caps

* **The label key.** Labels are compared — for uniqueness, for
  `pass.labels`, for the readout's collisions and for a reasoned answer — by
  ONE normalisation (`llm/answers.label_key`): every run of whitespace (a
  non-breaking space included) one space, Unicode compatibility forms folded
  (NFKC: a fullwidth `Ａ` is `A`), whitespace, brackets, quotes, `.` and `:`
  trimmed at both ends, case folded. So `"(A)"`, `"A."` and `"a"` are one
  label, and so are `"utility  bill"` and `"Utility bill"` (listing both is a
  400); a label whose key is empty (`"()"`, `"..."`) is blank (a 400). A
  label keys the same as sent and as `options_used` shows it.
* **What the prompt shows** is each label and meaning with its ends trimmed
  and inner spaces collapsed. A label or a meaning is one line of plain text:
  a control character (a newline, a tab, …) or an invisible format character
  (Unicode category Cf: a zero-width space, a bidi override, a soft hyphen —
  and the zero-width joiners, so an emoji sequence or Persian / Indic text
  that needs them is refused too) is a 400 — a newline in a label would fake
  a line of the readout list, and an invisible character would let two labels
  that look alike pass as different. Not caught: combining marks such as a
  variation selector or the combining grapheme joiner, blank-looking letters
  (a Hangul filler, a Braille blank) and look-alike letters from another
  script (a Cyrillic `А` beside a Latin `A`) — keep labels plain.

| Cap (`GET /answer-types` → `caps`) | Value — a 400 past it |
|---|---|
| A hits `pass.min` / `up_to` | 1 to `CLASSIFIER_HITS_CAP` (default **1000**; `hits_max`) |
| Labels of a `choice` / `levels` | at least 2; at most `CLASSIFIER_ANSWER_MAX_LABELS` (default **200**, in every mode — every label is written into the prompt; `max_labels`) |
| One label | 100 characters (say more in its `means`) |
| One meaning (`means`, `yes_means`, `no_means`) | 500 characters |
| Every label and meaning of one answer, together | 12 000 characters |
| A `fast` / `adaptive` label answer | at most 900 labels, where the number codes run out (`fast_max_labels`; reachable only when `CLASSIFIER_ANSWER_MAX_LABELS` is raised past 900 — `reasoned` has no such limit) |

The 12 000-character list cap keeps the worst prompt inside `qwen3.5-4b`'s
16 384-token llama-server slot (`-c 32768 --parallel 2`,
[`ai/llama`](../llama/LLAMA.md)): a 12 000-character mostly-numeric page text
with a 20 000-character list came to 16 606 tokens on the box (2026-11-13),
over the slot.

### How each mode answers a label

**Reasoned** (`mode` unset or `reasoned`) is one call on the criterion's
model with the same system prompt, page image, context line and DOCUMENT
TEXT block as the rating's scoring call — so a page's label, hits and rating
criteria share the server's cached prefix — then the list and an
answer-first scaffold:

```
CRITERION: What kind of document is this page?

Choose exactly one of these answers:
  - "utility bill"
  - "permit"
  - "contract"
  - "site photo"
  - "other"

Answer this one criterion. Return ONLY this JSON object, filled in — 'answer' is one of the answers above, copied exactly, 'confidence' is 0-100, and 'reason' is one or two sentences of evidence:

{
  "answer": "...",
  "confidence": 0,
  "reason": "..."
}
```

(`yesno` lists `"yes"` and `"no"` under "Answer yes or no:"; `levels` says
"(listed lowest first)"; a label with a meaning reads `- "other" — another
utility, or no issuer is shown`.) The written answer is matched to a label by
its key (case, spaces, quotes and brackets ignored; a JSON `3` or `3.0`
matches the label `"3"`, and `true` / `false` match yes / no) — never
fuzzily: an answer that names no label is a parse failure, retried up to 3
times like any scoring call, then the unit's error. Label `answer/<name>`,
call kind **`answer`**, one `llm_calls` row per request: the scoring call's
token budget and **no confidence measurement** — no `logprobs` /
`top_logprobs` / `n`, one slot of `max_concurrent`, whatever the entry's
`confidence.method`. The `reason` is the model's own and the confidence the
stated number (`50`, with `stated_defaulted: true`, when it is missing). A
text-only model on a page with an image is told it reads the text only and
to pick the answer that fits best, with a low confidence.

**Fast** (`mode: "fast"`, a model with a `fast` block) is one readout: the
labels are listed with one symbol each, reasoning off, and the classifier
reads the probabilities of the symbol the model would write — the rating's
mechanism ([§ Fast mode](#fast-mode--a-one-token-readout)), with the same
`fast.min_coverage`, probability cap and never-retried rule:

```
CRITERION: Which utility issued this bill?

Choose exactly one of these answers:
  A = PG&E
  B = SCE
  C = SDG&E
  D = other — another utility, or no issuer is shown

Answer with the one letter of your answer.
```

The symbols are chosen per criterion and per model by ONE function
(`llm/answers.readout_scheme`), at submit — where a list it cannot read is a
400 — and again at run time (the registry may have changed); the first row
that applies wins:

| Labels | Readout | Listed as | Token field |
|---|---|---|---|
| more than the model's **`label_cap`** | **number codes**: 10-99 up to 90 labels, 100-999 up to 900 (no code starts with 0); more is a 400 | `10 = PG&E`, `11 = SCE`, … | the code's digits + 1 |
| up to `label_cap`, one of them itself a readout letter (its key is one character of the alphabet — energy ratings `A`-`G`) | **digits** 0-9 — at most 10 labels (11 or more is a 400) | `0 = G`, `1 = F`, … | 1 |
| otherwise | **letters**: the model's `fast.alphabet` in order (`A`-`Z`, then `a`-`z`) | `A = PG&E`, … | 1 |

* **`label_cap`** = min(the length of `fast.alphabet`, `fast.top_logprobs` −
  1) — `GET /models` → `fast.label_cap`: **52** on `qwen3.8-solo`
  (`top_logprobs` 64), **19** on `qwen3.5-4b` (20). `yesno` always reads `A`
  / `B`.
* **The labels as shown.** The fast prompt shows each label without the
  model's `fast.strip_markers` (chat-template markers), so every rule below
  reads the labels that way; a label that is blank, or the same as another,
  without them is a 400 (`qwen3.8-solo` strips its `<|think_…|>` markers).
* **Collisions are 400s**, so a readout symbol never meets label text: under
  digits, a label that is itself a digit, or all digits starting with a
  readout digit (`"15"` beside the digit `1`); under codes, a label that is all
  digits and equals a code, is the start of some (`"5"` with codes 10-69),
  or is a code followed by more digits (`"123"` with codes 10-69). `"0"`,
  `"05"` and `"10 kW"` are fine, and so is a single-letter label above
  `label_cap` (codes carry no letters). A label that only STARTS with a
  letter or a number (`"A-rated"`, `"10 kW"`) is accepted; if a fast readout
  confuses one with a symbol, send that criterion `reasoned`.
* **Number codes** are written greedily (temperature 0) over 2-3 tokens and
  read digit by digit (`common.logprobs.code_distribution`; a leading space
  or bracket is skipped): a code the model wrote gets the product of its
  digits' probabilities; mass on a first digit it did not follow is
  **unresolved** — never guessed — and counts in full, with an estimate of
  the codes missing from the listed alternatives, toward the probability cap
  (`fast.max_unseen_mass`, 0.02). So a fast answer over `label_cap` holds
  only when the model is about 98% sure of the code's first digit; a torn
  one is the cap — the unit's error in `fast`, an escalation in `adaptive`.
  **Very large lists suit `adaptive`** (or `reasoned`). The codes' system
  prompt ends "Answer with one number, nothing else." and the instruction is
  "Answer with the number of your answer, nothing else."; a codes readout is
  never calibrated.
* The entry's `fast.strip_markers` are removed from the name, the text,
  every label and every meaning (fast prompts only).

**Adaptive** (`mode: "adaptive"`) is that readout, and — when its signal is
under the threshold or it could not be read — a **reasoned label call on the
escalation model** (the reasoned prompt above, on `CLASSIFIER_ESCALATION_MODEL`'s
entry; label `escalate_answer/<name>`, call kind **`escalate_answer`**, never
measured). The threshold is `options.escalate_below`, else the criterion's
model's `fast.escalate_below.label.<kind>` — 80 where the entry sets none
(`GET /models` → `fast.escalate_below`). The signal is the readout's
confidence (below): with a verdict, the probability on the verdict's side
(at least 50); without (a choice / levels without `pass.labels`), the
reported label's probability (at least 100 / the number of labels) — so the
threshold means something there too. The rest is
[§ Adaptive mode](#adaptive-mode--escalate-when-unsure)'s: a failed
escalation keeps a complete readout, and an unreadable readout whose
escalation failed errors the unit.

**Judging a label.** A **readout** gives every label a probability `p`
(renormalised over the listed symbols; for codes over the resolved code
mass). An entry's fitted `fast.calibration.label.<kind>` is applied first —
`yesno` by Platt scaling, `sigmoid(logit(p_yes) / temperature + bias)`,
`choice` / `levels` by a temperature over the listed symbols — and
`calibrated` is then true; never on number codes. `bin/confidence_calibration.py
--mode fast --answer yesno | choice` fits `label.yesno` / `label.choice`
([§ Confidence](#confidence--measured-then-calibrated)). `qwen3.8-solo` has
`label.yesno` (Platt, temperature 1.2798, bias 1.1695, fitted 2026-11-30 on
the evaluation set's presence pairs — holdout accuracy 83.0% → 86.8%, Brier
0.130 → 0.099; `models.yaml` has the rest) and `label.choice` (temperature
1.3543, fitted 2026-12-01 on the evaluation set's doc-type and install-photo
pages, every page a model disagreed on reviewed by hand — holdout ECE 0.070 →
0.052, Brier 0.094 → 0.087); every other entry's and kind's label readout is
raw. A debiased answer (below) is never calibrated: it is
the mean of its two raw readouts. Then:

* **judged**: P(pass) = the sum of `p` over the `pass` labels, **rounded to 4
  decimals first** — what `detail.unit.bands.PASS` stores and every later
  decision reads (an unrounded 0.50004 is stored 0.5 and FAILS everywhere).
  PASS iff it is over 0.5 (a tie FAILS); the label is the most probable one
  **on the verdict's side** (the first on a tie), so a FAIL never names a
  `pass` label; the confidence is round(100 × P(verdict side)), at least 50.
* **no verdict** (a choice / levels without `pass.labels`): the label is the
  most probable one (the first on a tie), its confidence round(100 × `p`).
* **reason**: `Fast readout (no reasoning): 'readable' 0.6000, 'crisp'
  0.2800, 'partly readable' 0.1000; P(pass) 0.8800.` — the top three
  labels, and P(pass) when it has a verdict, each with 4 places (the stored,
  rounded numbers: the P(pass) shown is the one the verdict was read from).

A **stated** answer (reasoned, or an adaptive escalation) is the written
label: judged, score 10 when it is a `pass` label and 1 otherwise (its
`detail.unit` is one-hot: `bands.PASS` 1.0 / 0.0); its confidence is the
stated number.

### Debias — both orders (`options.answer.debias`)

A readout can lean toward a position in the list — `qwen3.8-solo`'s yes /
no readout leans toward the SECOND-listed label (*Measured*, below).
`"debias": true` on a label **yesno** or **choice** answer in mode **`fast`**
or **`adaptive`** cancels that lean (ZT-603 phase 5):

```json
{"name": "This document is an electric utility bill",
 "options": {"model": "qwen3.8-solo", "mode": "fast",
             "answer": {"type": "label", "kind": "yesno", "debias": true}}}
```

1. **Two readouts**, posted once each, in this order: the labels as listed
   (label `fast/<name>`), then the same prompt with the list REVERSED (label
   `fast_reversed/<name>`, call kind `fast` too). The symbols name POSITIONS
   (`readout_scheme` is the same for both orders), so in the reversed prompt
   `A` is the last label:

   ```
   Answer yes or no:          Answer yes or no:
     A = yes                    A = no
     B = no                     B = yes
   ```

   The prompts differ only in the list after `CRITERION:` — the system
   prompt, the image and the text block are one cached prefix, so the second
   readout costs about 1.1-1.2× one (it is one more `llm_calls` row and one
   more slot of the model's `max_concurrent`).
2. **Map back, raw.** Each readout's probabilities are mapped back to the
   labels as they are (number codes read in both orders like letters).
3. **The mean.** The answer's distribution (`detail.unit`) is the mean of the
   two RAW readouts: a lean toward a position moves the two readouts opposite
   ways, so it cancels. Its label is the likeliest (judged: on the verdict's
   side) and its confidence that side's mean probability. The judgement, the
   reason, the adaptive signal and the box gate (a yesno answered yes) all
   read the mean.
4. **No calibration.** The kind's `fast.calibration.label.<kind>` is applied
   to neither readout nor to the mean, so `detail.answer.calibrated` is
   `false` and the confidence is the raw mean's. The leaf was fitted on
   listed-order readouts: its bias corrects THAT order's lean, so on the
   reversed readout it corrects the lean a second time, and it does not
   describe the mean (*Measured*, below). **Adaptive** still reads the kind's
   `fast.escalate_below.label.<kind>` — there is no debiased threshold — and
   that threshold was chosen on CALIBRATED listed-order readouts, here held
   against the raw mean; send `options.escalate_below` to choose another.
5. **Either order refused** (incomplete, or the probability cap) is the
   readout's failure — `fast`: the unit errors, its message ending *(the
   reversed-order readout of a debiased answer)*; `adaptive`: it escalates,
   with that as `detail.escalation.why`. A half-debiased answer would be the
   biased one.

`detail.answer` keeps its keys, computed from the mean (`calibrated`
`false`, `coverage` the lower of the two readouts', `unseen_bound` the
higher, `tokens` both added), and adds **`orders`** — each readout's own
data, unchanged, in call order:

```json
"orders": [
  {"order": "given", "distribution": {"yes": 0.7, "no": 0.3}, "coverage": 1.0,
   "unseen_bound": 0.0},
  {"order": "reversed", "distribution": {"yes": 0.3, "no": 0.7}, "coverage": 1.0,
   "unseen_bound": 0.0}
]
```

(a model that always favours `A` at 0.7: given P(yes) 0.7, reversed 0.3 —
the mean 0.5, a tie, which FAILS, where the plain readout said yes at 70.)
Each `distribution` is that readout's RAW probabilities in label order (mapped
back from its positions), so the answer's distribution — their mean — is
recomputable from `orders` alone. An `any` / `worst` / `all` level keeps a
member's whole (`orders` included); a `mean` level has none (each member's is
in `items[]`).

* **Where it is refused** (400s, worded in `config.py`, ending with the
  kind's accepted schema): `debias: true` with `options.mode` unset or
  `reasoned` — *options: answer.debias reads the labels in both orders from
  two fast readouts, and options.mode 'reasoned' makes no readout (a reasoned
  call states one answer); set options.mode 'fast' or 'adaptive', or drop
  debias; …*; the key on a `levels` answer (listed lowest first — reversing
  would change what the order means), a rating or a hits answer, on `llm` and
  `text` — *options.answer: answer.debias is not a label levels field: debias
  reads a label list in both orders and averages the two readouts, which only
  a label yesno or choice takes (…); …*; a value other than `true`, `false`
  or `null`. `debias: false` is accepted in every mode.
* **`options_used.answer.debias`** is always there on a yesno or choice
  (`false` when unset) and part of the identity.
* **`GET /answer-types`** → `types.label.kinds.<kind>.allows.debias` says
  where it applies and what it costs.

**Measured — `qwen3.8-solo` yes / no** (2026-11-30, the ZT-603 evaluation
set: 425 presence units read in both orders, the tune and holdout splits
together; `bin/confidence_calibration.py --mode fast --answer yesno`, its
order stability):

* **Order stability.** The answer flips on **13.2%** of units when the labels
  are reversed, and the readout leans toward the SECOND-listed label:
  first-position lean **−0.087**.
* **The calibration's bias corrects one order.** The Platt bias fitted on
  listed-order readouts (`fast.calibration.label.yesno`, bias +1.17) corrects
  that lean for the listed order; applied to the REVERSED readout it corrects
  it twice: reversed accuracy 83.0% calibrated vs 88.5% raw.
* **Debias the raw readouts.** Calibrating each readout before the mean (how
  debias was first built) did worse than the raw mean: AUROC 0.788 vs 0.835,
  Brier 0.093 vs 0.086. So debias averages the raw readouts.

| | accuracy | AUROC | ECE | Brier |
|---|---|---|---|---|
| given raw | 0.860 | 0.741 | 0.050 | 0.112 |
| given calibrated — the answer without debias | 0.878 | 0.835 | 0.025 | 0.088 |
| reversed raw | 0.885 | 0.754 | 0.047 | 0.090 |
| debiased raw — the answer with debias | 0.878 | 0.835 | 0.031 | 0.086 |

On `qwen3.8-solo` the yes / no calibration gives about the same gain as
debias — the same accuracy and AUROC, ECE 0.025 vs 0.031, Brier 0.088 vs
0.086 — at no extra cost: one readout, where debias posts two. So debias is
for an entry with no fitted `fast.calibration.label.<kind>` (a choice on any
entry today, a yes / no on `qwen3.5-4b`), or where robustness to the list's
order matters more than a second readout's cost (about 1.1-1.2× one).

### Hits — a count

A **`text`** criterion's hits are its matches: the matcher counts them
exactly, judged against `pass.min` by the text rubric
([§ `text` criteria](#text-criteria)). This is every text criterion's default.

An **`llm`** criterion answers a count with `{"type": "hits"}` — "how many
solar panels are on the roof" — judged PASS (10) iff the count reaches
`pass.min`, else FAIL (1) — whatever `score` says. It defaults to
`sum` / `sum` (the pages' and documents' counts added). `hint`
`quality` / `presence` and `boxes` are refused on it (a count names no single
feature); references guide it like every answer type
([§ How each answer type is guided](#how-each-answer-type-is-guided)).

**Reasoned** is one call, the label call's prefix then the count's
instruction and scaffold (`HITS_GOLDEN` pins it):

```
CRITERION: How many solar panels are on the roof?

Answer with a count: how many there are, 0 when there are none.

Answer this one criterion. Return ONLY this JSON object, filled in — 'count' is a whole number, 'confidence' is 0-100, and 'reason' is one or two sentences of evidence:

{
  "count": 0,
  "confidence": 0,
  "reason": "..."
}
```

The written `count` must be a whole number — a JSON integer, an integral
float (`3.0`) or a string of digits (`"3"`); a negative or fractional number,
a bool, `null`, a list or a word is a parse failure, retried up to 3 times,
never made up. Label `answer/<name>`, call kind `answer`, never measured; the
count is exact (a point in `detail.unit`), the confidence the stated number.

**Fast** reads the count from the generated tokens' probabilities, on one of
two paths. **What the caller asked for** decides which: the censor point
`C`, from which on every count is ONE answer ("C or more"), is the
criterion's `up_to`, and without one there is none — the count is read in
full (`units.hits_need`), never cut at `pass.min`:

| Criterion | `C` |
|---|---|
| `up_to` sent | `up_to` — at least `pass.min` and never beside a `mean` level nor a `mean` `options.reference.combine` (each a 400), so a count in the bucket PASSes whatever it is and cannot move a `sum`, `any`, `worst` or `all` verdict |
| no `up_to` | none — the number itself |

and the path (`llm/answers.hits_scheme`, ONE function shared by the submit
check and the run):

| The criterion's model | Path |
|---|---|
| has **`fast.prefill`** | **always the number path** — the number written out (at most `len(str(CLASSIFIER_HITS_CAP))` digits, 4 by default), `C` its "C or more" bucket (none: up to the ceiling) |
| no `fast.prefill`, `C` set and at most 9 | **the one-digit path** — "Answer with one digit, 0-9; if there are 9 or more, answer 9."; 9 is "9 or more", which is at or over `C`, so exact for everything needed |
| no `fast.prefill`, otherwise | a 400 at submit (`HITS_NEEDS_PREFILL`, naming the models that have one); a registry change since submit is the unit's error (`READOUT_SCHEME_CHANGED`) |

* **The one-digit path** (`max_tokens` 3: the digit, with room for a lead
  token and for the position after the digit): the first digit IS the
  answer, by the prompt's own definition — every one-digit candidate at the
  first position is its value (9 the bucket), never a branch. A digit after
  the written digit, or a candidate with more than one digit in its token
  (the model running past "one digit"), is **outside coverage**, never a
  value and never "9+", and is counted apart as the **run-past** mass: it
  lowers `coverage` — a model that runs past by half fails
  `fast.min_coverage` (*— a one-digit answer that runs past its digit is
  outside coverage*) — and it counts in `unseen_bound`, so the probability
  cap catches a smaller run-past too (qwen3.8-solo's 12-dot page: `1` at
  0.81 with 0.12 running on into `12` is capped, never read as a confident
  1). Either is a unit error in `fast` and an escalation in `adaptive`. An
  entry's fitted `fast.calibration.hits` (a temperature over the ten digits)
  applies here only.
* **The number path** (`max_tokens` = the digits + 2) needs an entry whose
  server continues a prefilled assistant message — `fast.prefill` in
  `models.yaml` ([§ Models](#models)), set only after the box probe passed
  for that entry. The first readout (label `fast/<name>`, the number prompt
  "Answer with the number, digits only, nothing else.") is read digit by digit
  (`common.logprobs.number_step`): the written number's probability, every
  ended alternative ("1" then the end beside "12") resolved in the same
  stream, and every digit the model could have written but did not left as
  an **open branch** with its path probability. While an open branch holds at
  least `fast.prefill.min_mass` (0.005) and fewer than `fast.prefill.max_calls`
  (8) continuations were made, the classifier posts a **continuation
  readout** for the largest: the same prompt plus `{"role": "assistant",
  "content": <the branch's exact text — "[4" after a "[" lead>}` and the
  entry's `fast.prefill.extra_body` (`continue_final_message: true,
  add_generation_prompt: false`) — label `resolve/<name>#<k>`, call kind
  **`resolve`**, one `llm_calls` row each, never measured, **never retried**
  (a failed one leaves its branch open). Each continuation reads the end of
  the answer AND the next digits, so `1` vs `12` vs `123` is settled. A branch
  whose text starts with whitespace (`" 4"`) cannot be sent through the
  template, which trims message content: it stays open. What stays open is
  reported (an interval bucket `[digits, ∞)` — exact containment, never
  guessed) and counts toward the probability cap. Only an end marker ends a
  number — an empty or whitespace-only token, one of `fast.prefill.end_tokens`
  (default `<|im_end|>`, `<|endoftext|>`), or the lead's closing bracket;
  `,`, `.` and words are outside coverage, so `"1,200"` is never a confident 1.
* **The lead.** A token before the answer that is only whitespace or
  brackets (`[`) is read too, never skipped: its own probability is
  multiplied in, and every other candidate at that position is read as an
  answer starting there — a bare `12` beside a written `[` is its own branch
  (resolved by a continuation), another lead or a word is outside coverage —
  so no mass before the answer goes unread.
* **Coverage and the cap.** Coverage is checked on the FIRST readout — an
  answer that is not a number at all is incomplete (`readout incomplete:
  coverage 0.31 < 0.5 (models.yaml fast.min_coverage; the model wrote 'I')`)
  — and again once the continuations are read: a continuation's own mass
  outside coverage (the `1,` of `1,200` after its branch) lowers the closed
  readout's, so the outcome never depends on which digit the first readout
  happened to write (*— after 1 continuation(s), which read part of their
  branches' mass as no number …*). Then the cap, once, on the closed readout:
  `unseen_bound` — the unresolved branches and counts past the readout's
  digits, the unlisted-digit estimate and a one-digit run-past — at or over
  `fast.max_unseen_mass` is **`probability cap reached: the count was not
  settled — … (fast.max_unseen_mass 0.02); mode 'adaptive' escalates such a
  count; mode 'reasoned' states it`**, the `…` naming each part that holds
  mass with what moves it: *0.03 stayed on digit branches the resolution did
  not read (2 of fast.prefill.max_calls 8 continuations used; branches under
  fast.prefill.min_mass 0.005 are not followed, and a failed continuation is
  not retried)*; *… on digit branches written after whitespace, which no
  continuation can send (chat templates trim it)*; *… on counts of 10000 or
  more, past the 4 digits a readout writes (CLASSIFIER_HITS_CAP sets them)*;
  *… ran past the one digit (a longer number the one-digit readout cannot
  read)*; *up to … on digits not listed among the top 20 alternatives
  (fast.top_logprobs)*. A censored bucket never escalates: its true count
  cannot change the verdict.
* **Rating the readout** (`llm/answers.rate_hits`): the point is the most
  probable value or the "C or more" bucket — never an open branch, whose
  `lo` would read "4 or more" for a branch that may be 4 or 40-something —
  and `censored` iff it is the bucket. PASS iff the point reaches
  `pass.min`; the confidence is round(100 × P(the verdict's side)), read from
  the unit's own distribution (its `detail.unit.bands`) — the honest number,
  **possibly under 50** (the verdict reads the likeliest count, whose side can
  hold under half), under `score: false` too. The reason lists the top
  three counts: `Fast readout (no reasoning): 3 0.8200, 2 0.1000, 9+
  0.0800; P(count >= 2) 0.9000.`

**Adaptive** is that readout and — when its signal (P(verdict side)) is
under `options.escalate_below`, else the model's
`fast.escalate_below.hits` (80 where unset), or the readout is incomplete or
capped — the reasoned hits call on the escalation model (label
`escalate_answer/<name>`, kind `escalate_answer`). `detail.escalation.fast`
then carries the readout's `count` ([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)).

### Values — read off the page

An **`llm`** criterion answers with **the value it names**, read off the page,
with `{"type": "value", "format": "text" | "number" | "date"}` (`format` is
`text` when unset) — the Operations Assistant's meter numbers, statement dates,
module watts. The criterion's `name` IS the question, its instructions
included; the value is reported as `detail.answer.value`, a field — never
inside `reason`:

```json
{"name": "the electric meter's number as printed (the electric meter at the service address)",
 "type": "llm", "options": {"answer": {"type": "value"}, "boxes": true}}
{"name": "the PV module's rated power in watts, from the system summary sheet",
 "type": "llm", "options": {"answer": {"type": "value", "format": "number"}}}
{"name": "the date this bill was issued (not the due date or a read date)",
 "type": "llm", "options": {"answer": {"type": "value", "format": "date"}}}
```

| `format` | `detail.answer.value` | Parses | Does not parse (use `text`) |
|---|---|---|---|
| `text` (the default) | the string EXACTLY as the model wrote it, only trimmed at both ends — symbols, composition and line breaks kept; the service never rewrites it | anything non-blank | — |
| `number` | a JSON number in plain notation, **never an exponent**: an int when whole (`1200`), else a decimal equal to what was written (`7.6` for `7.60` — `written` keeps `"7.60"`) | digits, an optional sign, well-formed thousands separators (`1,200`, `12,345,678`) and a decimal point (`config.VALUE_NUMBER_PATTERN`) | a unit suffix (`400W`), a currency sign (`$45.20`), a credit marker (`12.30 CR`), a range (`100-200`), an exponent; a decimal under 0.0001 or with more digits than a double keeps (no exact plain JSON form) |
| `date` | ISO `YYYY-MM-DD` | a full, valid calendar date written `YYYY-MM-DD` (the prompt asks for it: the model reads the page and writes ISO — the service never guesses MM/DD vs DD/MM) | a month and year alone (`2024-02`), another order (`02/29/2024`), an invalid date (`2023-02-29`) |

**The verdict.** PASS (score 10) when the value was found, FAIL (score 1) when
it is not on the page — never MARGINAL; there is **no `pass` block** (a 400).
Every value has its own verdict (`units.judge_value`, the one place it is
read), so it counts toward the overall unless `score: false`, and it is a
valid [`depends_on`](#dependencies) gate. The top-level `confidence` is
`detail.answer.confidence`; the top-level `reason` is the model's evidence
(reasoned) or the service's line (fast) — never the value's carrier.

**Reasoned** is one call, the label / hits prompts' prefix (system prompt,
page image, context line, DOCUMENT TEXT — byte for byte, so the page's
criteria share the cached prefix), then the value's ask and an answer-first
scaffold (`VALUE_GOLDEN` pins it; label `answer/<name>`, call kind `answer`,
never measured):

```
CRITERION: the date this bill was issued (not the due date)

Answer with the value the criterion names, read off the page.
Write the date as YYYY-MM-DD.

Answer this one criterion. Return ONLY this JSON object, filled in — 'value' is the value as a string, or null when it is not on the page, 'confidence' is 0-100, and 'reason' is one or two sentences of evidence:

{
  "value": "...",
  "confidence": 0,
  "reason": "..."
}
```

The format line is `Write it exactly as printed.` (text), `Write the number
only, digits and a decimal point.` (number) or `Write the date as
YYYY-MM-DD.` (date). `null` (or a blank string) is not found; a string — or a
JSON number, read as its plain decimal text — is parsed as the format; one that
does not parse (`"12.30 CR"` as a number, `"Feb 29, 2024"` as a date), a bool,
a list or an object is a parse failure, retried up to 3 times, then the unit's
error (`model 'X''s answer could not be parsed after 3 attempts …`) — never
stored as text.

**Fast** (reasoning off; a model with a `fast` block — any, a value needs no
readout scheme) is ONE **written** answer, greedy, posted once and never
retried (`llm.client.call_written`, label `fast/<name>`, call kind `fast`,
`max_tokens` `VALUE_FAST_MAX_TOKENS` = 64; `FAST_VALUE_GOLDEN` pins it): the
same prefix, the format line, then *Write only the value. When it is not on
the page, write nothing: end your answer at once.*, its system prompt ending
*Answer with the value only, nothing else.* **Not found is an empty answer**:
the model ends its answer at once, generating only the end token — there is no
sentinel word. It is read by `llm.answers.read_written_value` — the first rule
that applies wins:

| The written answer | Read as |
|---|---|
| reached the 64-token ceiling (`finish_reason` `length`) | never read — `readout incomplete: the written value reached its 64-token ceiling (VALUE_FAST_MAX_TOKENS) and is never read` |
| empty (no characters, or whitespace only, before the end token), its token probabilities listed (the end token's, and any whitespace's) | **not found**: FAIL (score 1), `value` `null`, `written` `""` (the empty answer as written; a server's `null` content reads as `""`), `confidence` 100 × the listed tokens' product — the end token's probability |
| empty, no token probability listed (not even the end token's) | never read — `readout incomplete: the response carried no token probabilities, so the written value's probability cannot be read` |
| empty content, but a listed token before the end token writes text (the answer was filed outside the content, as reasoning) | never read — `readout incomplete: the written value was empty, but its listed tokens wrote text (an answer filed outside the content)` |
| carries no token probabilities | `readout incomplete: the response carried no token probabilities, …` |
| anything else | the trimmed text parsed as the format — whatever it says (`NOT FOUND` written out anyway is text: found, for format text); one that does not parse is `readout incomplete: the written value (11 characters) is not a number value — a number is digits …` (its shape — never its text) |

An unreadable answer is the unit's error in `fast` (*… — use mode 'reasoned'
for this criterion*) and an escalation in `adaptive`. Its **confidence** is
100 × the probability of the whole written answer — the product of its
written tokens' probabilities, the end token included where the server lists
it (`common.logprobs.written_tokens`), the empty answer's too (its end
token's) — **raw**:
`fast.calibration` has no `value` leaf yet (`GET /models` →
`fast.calibrated.value` is always `false`), so it is uncalibrated. The tokens
are kept in `detail.answer.written_tokens` (data, not a new metric). Its reason
is the service's: `Fast readout (no reasoning): "1,200" 0.9124.` — or, not
found, `Fast readout (no reasoning): not on the page (an empty answer, 0.9700).`

**Adaptive** is that written answer and — when its confidence is under
`options.escalate_below`, else the model's **`fast.escalate_below.value`** (80
where the entry sets none; `GET /models` shows it), or the answer could not be
read — the reasoned value call on the escalation model (label
`escalate_answer/<name>`, kind `escalate_answer`), whose answer is the unit's.
`detail.escalation.fast` then carries the readout's `value` (null when it was
not found or could not be read) beside its score / verdict / confidence
(`label`, `count` and `coverage` null).

**Aggregation** takes `any`, `worst` / `all` only (a value has no mean and no
sum — each a 400); the default is `any` / `any` (`config.VALUE_AGGREGATE`). The
classifier's verdict convention (`units.pick`), at the pages level and then the
documents level:

* `any` — PASS when any member found it; the level's answer is the **FIRST
  member that found it**, in page (then document) order, kept whole — "the plan
  set sheet that gives it answers"; none found → FAIL, the first member's;
* `worst` / `all` — FAIL when any member did not find it: the FIRST such
  member, kept whole; all found → the first member's.

So the criterion's own entry — `per_criterion_scores[<name>]` — carries ONE
page's answer as `detail.answer`, beside that page's `reason`, `score`,
`verdict` and `confidence` (`detail.aggregate.from` names the kept member at
each level); **every page's own answer is in `items[].detail.answer`**, and
every member's unit is handed up in `detail.aggregate.units`
(`{type: value, format, value, found}`, nested) — the level is recomputable
from them alone. A single-page document has no aggregate block: its entry is
its page.

**What else it takes.** `boxes` — yes: the loop runs where the FINAL answer
was found (`found` true — under adaptive the escalation's when it escalated),
never on a not-found page. `score: false` — leaves the overall only.
`hint` — a 400 (it picks a rating's 1-10 rubric). `debias` — a 400 (no list
to reverse). References — guided by value examples of the same format
(a found example and a not-found one per call), combined `any` (the first
call that found it) or `all` (the first that did not) —
[§ How each answer type is guided](#how-each-answer-type-is-guided); a
reference stores a value criterion as sent.

**`detail.answer`** of a value — reasoned, each format:

```json
{"type": "value", "format": "text", "value": "12345678", "written": " 12345678 ", "found": true,
 "confidence": 82, "source": "stated", "written_tokens": null, "stated_defaulted": false}
{"type": "value", "format": "number", "value": 7.6, "written": "7.60", "found": true,
 "confidence": 90, "source": "stated", "written_tokens": null, "stated_defaulted": false}
{"type": "value", "format": "date", "value": "2024-02-29", "written": "2024-02-29", "found": true,
 "confidence": 88, "source": "stated", "written_tokens": null, "stated_defaulted": false}
```

fast, each format (`confidence` = 100 × the product of the tokens' `p`):

```json
{"type": "value", "format": "text", "value": "12345678", "written": "12345678", "found": true,
 "confidence": 92, "source": "readout",
 "written_tokens": [{"token": "123", "p": 0.97}, {"token": "456", "p": 0.98}, {"token": "78", "p": 0.97},
                    {"token": "<|im_end|>", "p": 1.0}], "stated_defaulted": null}
{"type": "value", "format": "number", "value": 1200, "written": "1,200", "found": true,
 "confidence": 91, "source": "readout",
 "written_tokens": [{"token": "1", "p": 0.97}, {"token": ",", "p": 0.95}, {"token": "200", "p": 0.99},
                    {"token": "<|im_end|>", "p": 1.0}], "stated_defaulted": null}
{"type": "value", "format": "date", "value": "2024-02-29", "written": "2024-02-29", "found": true,
 "confidence": 84, "source": "readout",
 "written_tokens": [{"token": "2024", "p": 0.95}, {"token": "-", "p": 0.99}, {"token": "02", "p": 0.92},
                    {"token": "-", "p": 0.99}, {"token": "29", "p": 0.98}, {"token": "<|im_end|>", "p": 1.0}],
 "stated_defaulted": null}
```

not found (reasoned `null`; fast an empty answer — the end token alone):

```json
{"type": "value", "format": "number", "value": null, "written": null, "found": false,
 "confidence": 90, "source": "stated", "written_tokens": null, "stated_defaulted": false}
{"type": "value", "format": "date", "value": null, "written": "", "found": false,
 "confidence": 97, "source": "readout",
 "written_tokens": [{"token": "<|im_end|>", "p": 0.97}], "stated_defaulted": null}
```

and the criterion's entry over one two-page document where only the SECOND
page found it (`any`, the default — the second page's answer, reason, score,
verdict and confidence):

```json
"the electric meter's number as printed": {
  "status": "ok", "method": "llm", "scored": true, "score": 10, "verdict": "PASS", "confidence": 82,
  "reason": "any of 2 item(s) → item 1: The meter box on page 2 reads 12345678.",
  "detail": {"metric": "score", "value": 10, "model": "muse-glimmer", "image_sent": true, "text_sent": {"…": "…"},
             "answer": {"type": "value", "format": "text", "value": "12345678", "written": "12345678",
                        "found": true, "confidence": 82, "source": "stated", "written_tokens": null,
                        "stated_defaulted": false},
             "unit": {"type": "value", "format": "text", "value": "12345678", "found": true, "rule": "any"},
             "aggregate": {"rule": "any", "level": "pages", "from": "item 1",
                           "values": {"item 0": 1, "item 1": 10},
                           "units": {"item 0": {"type": "value", "format": "text", "value": null, "found": false},
                                     "item 1": {"type": "value", "format": "text", "value": "12345678", "found": true}}}},
  "options_used": {"boxes": null, "ocr": "auto", "aggregate": {"pages": "any", "documents": "any"},
                   "answer": {"type": "value", "format": "text"}},
  "items": [{"item": 0, "status": "ok", "score": 1, "verdict": "FAIL", "confidence": 90,
             "reason": "No meter number is printed on page 1.",
             "detail": {"…": "…", "answer": {"type": "value", "format": "text", "value": null, "written": null,
                                             "found": false, "confidence": 90, "…": "…"}}},
            {"item": 1, "status": "ok", "score": 10, "verdict": "PASS", "confidence": 82,
             "reason": "The meter box on page 2 reads 12345678.",
             "detail": {"…": "…", "answer": {"type": "value", "format": "text", "value": "12345678", "…": "…"}}}],
  "…": "…"
}
```

**Refusals** (each a 400 ending with the value's accepted schema): `pass`
(*answer.pass is not a value field: a value's verdict is whether it was found
…*); an unknown `format` (*answer.format must be one of text, number or date,
or null; got 'csv'*); `debias`; `aggregate` `mean` / `sum` (*aggregate 'mean' is
not a value rule (values do not average or add)*); any `hint`; `boxes` is
accepted; `options.reference`; a value on a `text` criterion (*answer.type
'value' is not a text answer (a deterministic search counts a pattern's
matches; it reads no value off the page)*), a `cv` or `detector` one (their
fixed rating); `fast` / `adaptive` on a model without a `fast` block.

#### Moving the Operations Assistant over

The Operations Assistant reads values today through llm **presence ratings**
with `score: false` and `boxes: true` whose NAMES carry the instructions —
*Fail when no meter number is printed. State the meter number exactly in the
reason, in double quotes*, `STATEMENT_DATE: "MM/DD/YYYY"`, `MODULE_WATTS:
<number>` — and parses the value back out of `reason`. Each becomes a value
criterion:

| Today | With `value` |
|---|---|
| `{"name": "…meter number… State the meter number exactly in the reason, in double quotes", "score": false, "options": {"hint": "presence", "boxes": true}}` | `{"name": "the electric meter's number as printed (the electric meter at the service address)", "options": {"answer": {"type": "value"}, "boxes": true}}` |
| `STATEMENT_DATE: "MM/DD/YYYY"` in the name, parsed from `reason` | `{"answer": {"type": "value", "format": "date"}}` — `value` is ISO `YYYY-MM-DD` (re-format it for display) |
| `MODULE_WATTS: <number>` | `{"answer": {"type": "value", "format": "number"}}` — `value` a JSON number, `written` its text |
| "Fail when absent" | nothing to say: not found is FAIL, `found` false, `value` null |

* **Read** `per_criterion_scores[<name>].detail.answer` — `value`, `found`,
  `confidence`, `written` — beside the entry's `reason` / `score` / `verdict`
  / `confidence`, which are the same page's (`detail.aggregate.from`); each
  page's own answer is `items[].detail.answer`. Stop parsing `reason`: it is
  evidence (reasoned) or the service's line (fast). A fast answer that is
  not on the page is an EMPTY written answer (`written` `""`), never a
  sentinel word.
* **Drop `hint`** from these criteria (and from every hits / label criterion):
  any hint on a typed answer is now a 400.
* `score: false` is optional now: a value has its own verdict either way
  (found); keep it to leave the criterion out of the overall.
* `boxes: true` works as before — the loop locates where the value was found.
* A value that is not a clean number or a full date (a credit marker, a
  range, a unit, a month and year) uses `text` — the service never guesses.
* The result's `schema_version` stays **3**.

### `detail.answer`

An `llm` hits, label or value unit's `detail` carries **`answer`** in place of
`hint` and `confidence` (which stay the rating's): `metric`, `value`,
`model`, `image_sent`, `text_sent`, `answer`, `unit`, then `mode` /
`escalation` / `escalations` / `reference` as for any llm criterion.
`value` is the score (10 / 1; `null` for a label without a verdict), and
the top-level `confidence` is `detail.answer.confidence`. A hits or label unit's
distribution and P(pass) are its `detail.unit`'s
([§ Units and distributions](#units-and-distributions--detailunit)) — one
home. Declared once beside the producers — `llm.answers.HITS_DETAIL` /
`LABEL_DETAIL`, served as `GET /answer-types` → `result.answer` and generated
into `classifier.schemas.json` as `$defs.answer_detail` (a union on `type`):

| `hits` key | Meaning |
|---|---|
| `type` | `hits` |
| `count` | The count the verdict was judged from (a readout's likeliest; a stated one as stated); under `mean` the average (may be fractional), under `sum` the total — a reference-guided `mean` POOLS its calls (rule C): readouts' averaged distribution's likeliest count, reasoned calls' winning side's mean count |
| `censored` | The count is a lower bound ("9 or more"): the readout's "C or more" bucket |
| `confidence` | 0-100 — a readout: P(the verdict's side) (may be under 50); stated: the stated number; under `any` / `worst` the kept member's, under `mean` / `sum` the members' lowest — a reference-guided `mean` POOLS its calls (rule C): readouts' averaged distribution's P(verdict side), reasoned calls' winning side's support |
| `source` | `readout` \| `stated`; an aggregate: the members' common source, else `mixed` |
| `calibrated` | `fast.calibration.hits` was applied (one-digit path only) |
| `coverage` | The probability on numbers over every readout read — the first readout's, less what its continuations read as no number; `null` stated; under `mean` / `sum` the lowest |
| `unseen_bound` | Unresolved branches and counts past the readout's digits + unlisted digits + a one-digit run-past; `null` stated; under `mean` / `sum` the highest |
| `unresolved_mass` | The probability left on branches no continuation resolved; `null` stated |
| `readout` | `digit` \| `number`; `null` stated (or members that differ) |
| `calls` | Readouts read: the first + each continuation that answered; `null` stated; under `mean` / `sum` the members' added |
| `tokens` | Generated positions read over every readout; `null` stated and at an aggregate |
| `stated_defaulted` | A stated answer's confidence was missing and made up (50); `null` for a readout |

| `label` key | Meaning |
|---|---|
| `type` / `kind` | `label`; `yesno` \| `choice` \| `levels` |
| `label` | The answer: its label as resolved (`options_used`) |
| `index` | Its position in the labels (yesno: 0 = yes; levels: 0 = the lowest) |
| `confidence` | 0-100 — a readout with a verdict: the verdict side's probability; without (a choice / levels without `pass.labels`): the label's; stated: the stated number; under `any` / `worst` the kept member's, under `mean` the mixture's (its P(verdict side), or its label's probability without a verdict) — a reference-guided `mean` POOLS its calls (rule C): readouts the same off their averaged distribution, reasoned calls the winning side's (label's) support |
| `source` | `readout` \| `stated`; under `mean` the members' common source, else `mixed` |
| `calibrated` | The kind's `fast.calibration.label` was applied (never on number codes, nor on a debiased answer — the mean of its two raw readouts; under `mean`: every member's was) |
| `coverage` | The readout's coverage — the probability on the listed symbols (codes: on valid code paths; debiased: the lower of the two); `null` stated; under `mean` the lowest |
| `unseen_bound` | The readout's estimate of what it could not place (codes: unresolved + unlisted; debiased: the higher of the two); `null` stated; under `mean` the highest |
| `readout` | `letters` \| `digits` \| `codes`; `null` stated (or members that differ) |
| `tokens` | Generated positions read (1 for letters / digits; a code's digits plus any lead; debiased: both readouts'); `null` stated and under `mean` |
| `stated_defaulted` | A stated answer's confidence was missing and made up (50); `null` for a readout |
| `orders` | Only on a debiased readout (`options.answer.debias`): its two readouts in call order, `[{order: given \| reversed, distribution: {label: p}, coverage, unseen_bound}]` — each one's own data: its RAW distribution in label order (the answer is the mean of the two, never calibrated, so recomputable from them alone); kept by any / worst, not by a `mean` level ([§ Debias](#debias--both-orders-optionsanswerdebias)) |

| `value` key | Meaning |
|---|---|
| `type` / `format` | `value`; `text` \| `number` \| `date` (as resolved) |
| `value` | The value read — text the string as written, trimmed; number a JSON number in plain notation (never an exponent); date `YYYY-MM-DD`; `null` when not found; at an aggregate level the kept member's |
| `written` | The answer exactly as the model wrote it, untrimmed — a readout's whole text (`""` for the empty answer that is not found), a stated answer's `value` (a JSON number as its plain decimal text); `null` when a stated answer wrote `null` |
| `found` | The value is on the page — the verdict (PASS when found) |
| `confidence` | 0-100 — a readout: 100 × the probability of the whole written answer (its tokens' product; uncalibrated); stated: the stated number; under `any` / `worst` the kept member's |
| `source` | `readout` \| `stated` |
| `written_tokens` | A readout's written tokens in order, `[{token, p}]` (the end token included where listed); `null` stated |
| `stated_defaulted` | A stated answer's confidence was missing and made up (50); `null` for a readout |

### How each type aggregates

The rules, the defaults and what each level reports are in
[§ Aggregation](#aggregation--optionsaggregate) and
[§ Units and distributions](#units-and-distributions--detailunit); in short:

| Type | Rules | Default (pages / documents) |
|---|---|---|
| `rating` | `any`, `worst` / `all`, `mean` (unrounded) — `sum` is a 400 (scores do not add) | `llm`: by `hint` (presence `any` / `all`; quality / auto `worst` / `worst`); `text` rating `any` / `any`; `cv` `worst` / `worst`; `detector` `any` / `all` |
| `hits` | `any`, `worst` / `all`, `mean`, `sum` (`mean` never beside an `up_to`) | `sum` / `sum` (`text` and `llm`) |
| `label` | `any`, `worst` / `all`, `mean` — `sum` is a 400 (labels do not add); a `choice` without `pass.labels` takes `mean` only | with a verdict `worst` / `worst`; a choice / levels without `pass.labels` `mean` / `mean` |
| `value` | `any`, `worst` / `all` — `mean` and `sum` are 400s (values do not average or add); `any` keeps the first member that found it, `worst` the first that did not | `any` / `any` |

An `llm` hits, label or value answer aggregates its **answers** — `detail.answer`
is rebuilt at every level by the level's rule (`aggregate._answer_level`,
`llm.answers.combine`), with the formulas phase 3 and text hits had: a
label's `any` / `worst` (with a verdict) keep the first member that passes / fails (by the
members' verdicts) whole — its own label, probability and confidence; a label
`mean` mixes the members' label probabilities (a stated member votes
one-hot) and is judged once — PASS iff the mixture's rounded P(pass) > 0.5,
score 10 / 1, never MARGINAL — its label and confidence the mixture's; a hits
`any` / `worst` keeps the member with the highest / lowest count, and a hits
`mean` / `sum` is judged once from the averaged / added count, its
confidence the members' lowest (`HITS_AGGREGATE_REASON`: `sum over 2 item
count(s): 5 — PASS at 2 or more.`). A label mean's reason is `mean of 3 item
answer(s): 'readable' 0.6200.`. Every member's own unit is handed up in
`detail.aggregate.units`. Under any / worst the chosen member's detail is
kept whole (`aggregate.from` names it); a hits `mean` / `sum` and a label
`mean` with a verdict keep the stable keys with `from` `null` (a label
without one keeps its first member's whole detail).

### Boxes, hints and references

* **`boxes: true`** takes a `rating` (the loop locates when the score
  reaches the criterion's `pass.min` — [§ The LLM enforcement loop](#the-llm-enforcement-loop)),
  a `value` (where the FINAL answer was found) or a `label` `yesno`: the loop runs where the FINAL answer is **yes** —
  whatever `pass` says (a `pass: {"labels": ["no"]}`
  scores 10 on a no and is not located), and under adaptive the
  escalation's answer when it escalated. On `hits` and on a `choice` /
  `levels` it is a 400 (none names a single feature).
* **`hint`** is the rating's rubric and nothing else reads it: unset is
  `null` (`auto` on a rating, filled by `resolve()`); ANY `hint` — `auto`
  included — with a hits, label or value answer is a 400, and their
  `options_used` carries none.
* **References guide every answer type** (ZT-603 phase 7b): a hits, label
  or value answer is shown the examples of its own type (a label of its kind
  and label set, a value of its format) in its own prompt, and its guided
  calls combine by its own aggregate formula (`any` / `all`) or pool into
  ONE answer judged as one (`mean`)
  ([§ How each answer type is guided](#how-each-answer-type-is-guided)). A
  reference STORES them (ZT-603 phase 7a): `POST /references` runs a hits /
  label / value criterion as sent and `from_job` copies its answer whole —
  `expected.answer` in the type's own fields ([§ The record](#the-record)).
  Each example's verdict — its caption, its pairing side (`polarity`, which
  the box loop's selection follows too) and its `auto` catalogue line — is
  re-judged from its stored answer under the guided criterion's pass block.

### Refusals

At submit, each a 400 naming the criterion's place (`criteria.N:
options.answer: …`, or `options: …` / `options.aggregate: …`) and ending with
the type's accepted schema — nothing queued:

| What | Reads as |
|---|---|
| The shape | `answer must be null (the 1-10 rating, default bands) or an object; …; got …`; `answer.type must be one of rating, hits, label or value: an llm criterion answers in rating (the default), hits, label or value (GET /answer-types); got 'yesno'`; `a label answer names its kind: answer.kind must be yesno, choice or levels; got …`; a key the type or kind does not take (`answer.labels is not a label yesno field: yesno's labels are fixed (yes, no) — describe them with yes_means / no_means`, `pass_` included — the key is `pass`); `answer.pass must be an object or null; got a list of 1` (phase 3's list); `answer.pass.labels is not a rating pass key`; a value of the wrong JSON type |
| Numbers | `answer.pass.min 11 is out of range: a rating line is a number 1-10`; `answer.pass.marginal_min 8 is above min 7 (the default): MARGINAL starts at marginal_min and PASS at min, so marginal_min <= min (equal = no MARGINAL band); send both`; `answer.pass.min 0 is out of range: a hits count is a whole number 1-1000 (CLASSIFIER_HITS_CAP)` (and `up_to`); a bool or a float where a count goes |
| Per criterion type | `answer.type 'label' is not a text answer (a deterministic search has no label distribution): …` (text; a `value`: *… counts a pattern's matches; it reads no value off the page*); `answer.up_to is the range a model's count must resolve; a text search counts every match exactly — drop it` (text); `options.answer` on `cv` / `detector` (`ANSWER_FIXED_RATING`, above) |
| `pass`, `score` and `up_to` | `criterion 'X': a label choice without pass.labels has no verdict, so it cannot count toward the overall verdict; name the labels that PASS, or set score: false to report the label without a verdict, left out of the overall` (missing, `null` or `{}`, under `score: true`); `… pass.labels is empty, so nothing could PASS …`; `criterion 'X': up_to 2 is under pass.min 3, so its 'up_to or more' bucket would straddle the pass line; raise up_to to pass.min or more, or drop it`; `criterion 'X': up_to reads every count at up_to or more as one bucket, and a mean of bucketed counts cannot be read against pass.min; drop up_to, or aggregate by any, worst / all or sum`; the same beside a guided `options.reference.combine: "mean"` — `… cannot be read against pass.min; drop up_to, or combine the guided calls by any or all` |
| A label | not a string or `{"label", "means"}`; blank; over 100 characters; a control or invisible format character; a meaning over 500 characters; fewer than 2 labels; over 12 000 characters together; a repeated label (by its key); `pass.labels` naming an unknown label, one twice, or every label; more than `CLASSIFIER_ANSWER_MAX_LABELS` |
| Rules | `options: aggregate 'sum' is not a rating rule (scores do not add): a rating answer is …` (and label: *labels do not add*); on cv / detector with their fixed-rating sentence; `options.aggregate: criterion 'X': a choice without pass.labels has no verdict, so no best or worst label to pick; aggregate it by mean (the default), or name the labels that PASS — levels can take any / worst on their order` |
| A value | `answer.pass is not a value field: a value's verdict is whether it was found (PASS, score 10) or not (FAIL, score 1), so it takes no pass block`; `answer.format must be one of text, number or date, or null; got 'csv'`; `answer.debias is not a value field: … (a value read off the page has no list to reverse)`; `options: aggregate 'mean' is not a value rule (values do not average or add): …` (and `sum`) |
| Combinations | any `hint` (`auto` included: `options: hint 'auto' picks a rating's 1-10 rubric, and a hits answer (options.answer) has none; drop hint`) on hits, label or value; `boxes` on hits, choice or levels; an `options.reference.combine` the answer does not take (`mean` on a value, `any` / `all` on a choice without `pass.labels` — [§ How each answer type is guided](#how-each-answer-type-is-guided)); `criterion 'X': mode 'adaptive' escalates when the readout's confidence is under a threshold, and every fitted escalate_below.rating (GET /models) is fitted on the default bands (PASS 7, MARGINAL 4); this criterion's pass block is {"min": 9, "marginal_min": 4} — send options.escalate_below (0-100) for it` (an adaptive rating with a non-default block) |
| The readout (fast / adaptive) | A label the readout could misread (a readout letter beside 11 or more labels, a digit label under digits, a number the codes could take, blank or alike without the model's `fast.strip_markers`), more than 900 labels; a hits count with no `up_to` (or one over 9) on a model without `fast.prefill`: `criterion 'X': its fast readout needs every count exactly (no up_to), more than one digit, so the model writes the number and the readout resolves the digits it did not write, which needs a model with fast.prefill (GET /models: [...]); model 'qwen3.5-4b' has none — send an up_to of 9 or less (counts below it exact, 9 or more one bucket), mode 'reasoned', or one of those models` |

At run time, on that unit alone (`status: "error"`; in adaptive the
readout's own failures escalate instead):

| The unit's `error` | Why |
|---|---|
| `probability cap reached: the number answer (25 labels, over this model's one-token label_cap 19) was not settled — …` | A label number-code readout torn between first digits |
| `probability cap reached: the count was not settled — … (fast.max_unseen_mass 0.02); mode 'adaptive' escalates such a count; mode 'reasoned' states it — use mode 'reasoned' for this criterion` | A hits readout whose unsettled mass holds the cap — each part named with what moves it (unread branches, branches after whitespace, counts past its digits, a one-digit run-past, unlisted digits) |
| `readout incomplete: coverage 0.6 < 0.7 (models.yaml fast.min_coverage; the model wrote '1' — a one-digit answer that runs past its digit is outside coverage) — use mode 'reasoned' for this criterion` | A one-digit hits readout that ran past its digit |
| `model 'X' can no longer read this criterion's answer in one readout (… the submit check's wording …; the registry changed after this job was submitted) — use mode 'reasoned' for this criterion` | `models.yaml` changed between submit and run (`top_logprobs`, `alphabet`, `prefill`) and the readout scheme no longer fits |
| `readout incomplete: …` / `probability cap reached: …` (the letters' wording) | As for the rating ([§ Fast-mode errors](#fast-mode-errors-and-troubleshooting)) |
| `model 'X''s answer could not be parsed after 3 attempts …` | A reasoned answer that named no label, wrote no whole-number count, or wrote no value of its format, three times |
| `readout incomplete: the written value reached its 64-token ceiling …` / `… carried no token probabilities …` (an empty answer with no listed end token included) / `… was empty, but its listed tokens wrote text …` / `… is not a number value — …` (`— use mode 'reasoned' for this criterion`) | A fast value's written answer that could not be read ([§ Values](#values--read-off-the-page)) |

### A request and its result

The Postman items *POST /assess — JSON, label answers* and *— JSON, llm
hits answers* send these (with rating criteria beside them):

```json
{
  "documents": [{"type": "url", "data": "https://files.example.com/bill.pdf"}],
  "model": "muse-glimmer",
  "criteria": [
    {"name": "This document is an electric utility bill",
     "options": {"model": "qwen3.8-solo", "mode": "fast", "aggregate": {"pages": "any"},
                 "answer": {"type": "label", "kind": "yesno",
                            "no_means": "any other document, or a gas or water bill"}}},
    {"name": "Which utility issued this bill?", "score": false,
     "depends_on": "This document is an electric utility bill",
     "options": {"model": "qwen3.8-solo", "mode": "adaptive",
                 "answer": {"type": "label", "kind": "choice", "labels": ["PG&E", "SCE", "SDG&E",
                   {"label": "other", "means": "another utility, or no issuer is shown"}]}}},
    {"name": "How legible is the account number?",
     "options": {"model": "qwen3.8-solo", "mode": "fast",
                 "answer": {"type": "label", "kind": "levels",
                            "levels": ["unreadable", "partly readable", "readable",
                                       {"label": "crisp", "means": "every digit sharp at a glance"}],
                            "pass": {"labels": ["readable", "crisp"]}}}},
    {"name": "How many solar panels are on the roof?",
     "options": {"model": "qwen3.8-solo", "mode": "fast",
                 "answer": {"type": "hits", "pass": {"min": 2}}}}
  ]
}
```

The levels result on a one-page bill:

```json
"How legible is the account number?": {
  "status": "ok", "type": "llm", "method": "llm", "scored": true,
  "score": 10, "verdict": "PASS", "confidence": 88,
  "reason": "Fast readout (no reasoning): 'readable' 0.6000, 'crisp' 0.2800, 'partly readable' 0.1000; P(pass) 0.8800.",
  "detail": {
    "metric": "score", "value": 10, "model": "qwen3.8-solo", "image_sent": true,
    "text_sent": {"chars": 1840, "truncated": false, "budget": 60000, "source": "native"},
    "answer": {
      "type": "label", "kind": "levels", "label": "readable", "index": 2, "confidence": 88,
      "source": "readout", "calibrated": false, "coverage": 1.0, "unseen_bound": 0.0,
      "readout": "letters", "tokens": 1, "stated_defaulted": null
    },
    "unit": {"type": "label", "kind": "levels", "point": "readable",
             "distribution": {"unreadable": 0.02, "partly readable": 0.1, "readable": 0.6, "crisp": 0.28},
             "bands": {"PASS": 0.88, "FAIL": 0.12}},
    "mode": "fast"
  },
  "options_used": {"hint": "auto", "…": "…", "aggregate": {"pages": "worst", "documents": "worst"},
                   "model": "qwen3.8-solo", "mode": "fast",
                   "answer": {"type": "label", "kind": "levels",
                              "levels": [{"label": "unreadable", "means": null},
                                         {"label": "partly readable", "means": null},
                                         {"label": "readable", "means": null},
                                         {"label": "crisp", "means": "every digit sharp at a glance"}],
                              "pass": {"labels": ["readable", "crisp"]}}},
  "…": "…"
}
```

The count over a two-page document, one digit per page (`pass.min` 2 is
under 9 and the model reads one digit, so the one-digit path), added by the
default `sum` — the level's own `detail.unit` is its rule's result, and each
page's unit, with its own distribution, is in `aggregate.units`:

```json
"How many solar panels are on the roof?": {
  "status": "ok", "score": 10, "verdict": "PASS", "confidence": 90,
  "reason": "sum over 2 item count(s): 3 — PASS at 2 or more.",
  "detail": {
    "metric": "score", "value": 10, "model": "qwen3.8-solo", "…": "…",
    "answer": {"type": "hits", "count": 3, "censored": false, "confidence": 90, "source": "readout",
               "calibrated": false, "coverage": 0.98, "unseen_bound": 0.0, "unresolved_mass": 0.0,
               "readout": "digit", "calls": 2, "tokens": null, "stated_defaulted": null},
    "unit": {"type": "hits", "point": 3, "censored": false, "rule": "sum"},
    "mode": "fast",
    "aggregate": {"rule": "sum", "level": "pages", "from": null, "values": {"item 0": 10, "item 1": 1},
                  "units": {
                    "item 0": {"type": "hits", "point": 3, "censored": false,
                               "distribution": [{"lo": 2, "hi": 2, "p": 0.1}, {"lo": 3, "hi": 3, "p": 0.8},
                                                {"lo": 4, "hi": 4, "p": 0.1}],
                               "bands": {"PASS": 1.0, "FAIL": 0.0, "unsettled": 0.0}},
                    "item 1": {"type": "hits", "point": 0, "censored": false,
                               "distribution": [{"lo": 0, "hi": 0, "p": 0.9}, {"lo": 2, "hi": 2, "p": 0.1}],
                               "bands": {"PASS": 0.1, "FAIL": 0.9, "unsettled": 0.0}}}}
  },
  "options_used": {"…": "…", "aggregate": {"pages": "sum", "documents": "sum"},
                   "answer": {"type": "hits", "pass": {"min": 2}, "up_to": null}},
  "…": "…"
}
```

(Page 0 PASSes at 100, page 1 FAILs at 90; the sum's confidence is the lower
one.)

### Measured on the box (2026-11-13)

Synthetic, read-only probes on the two fast entries, run before the default
alphabet and the caps were settled:

| Probe | `qwen3.8-solo` | `qwen3.5-4b` |
|---|---|---|
| All 52 letters (A–Z, a–z) one token each in the readout context | yes | yes |
| Mass on the other-case twin of the intended letter | 0.0028 | 0.025 (over 0.02 — moot: its `label_cap` is 19, so it reads A–S and codes above) |
| 60-label codes, answer 37 | wrote `37` cleanly (no `[`, no space), 0.47 s | `37`, 14 s (CPU) |
| 120-label codes, answer 157 | `157`, 0.79 s | `157`, 27 s |
| Mass on unchosen first digits | 0.0001 | up to 0.0165 |
| Worst prompt (12 000-char numeric text + 20 000-char list) | 16 606 tokens | 16 606 tokens, over its 16 384 slot → the list cap is 12 000 |

So the 52-letter default passes on both entries and neither needs its own
`fast.alphabet`. The twin-case row matters because the readout matches letters
in exact case: from 27 labels up, mass a model puts on the other-case twin of
the letter it means counts as THAT label's probability, inside `coverage`,
where neither `min_coverage` nor the cap sees it. An entry that fails it gets
its own `fast.alphabet` in `models.yaml` (e.g. the 26 capitals: `label_cap`
26, codes above). `qwen3.5-4b`'s unchosen first digits (up to 0.0165) sit
near the 0.02 cap, so its codes readouts will cap more often — send large
lists to it `adaptive` or `reasoned`. These probes checked the mechanics, not
accuracy: how often a yes / no readout agrees with `reasoned` is measured on
the evaluation set by `bin/confidence_calibration.py --answer yesno` (ZT-603
phase 5: the Platt calibration, its threshold and order stability; choice
needs a labelled set of its own), so compare on your own criteria before
moving a production list to `fast`.

### Measured on the box — hits readouts (2026-11-17)

A read-only probe with synthetic pages (0 / 3 / 7 / 9 / 12 / 27 / 104 black
dots for `qwen3.8-solo`; a text list of as many "red dot" items for the
text-only `qwen3.5-4b`), run before `fast.prefill` was set:

| Check | `qwen3.8-solo` (vLLM v0.27.1, top 64) | `qwen3.5-4b` (llama.cpp b10840, top 20) |
|---|---|---|
| One-digit path | 0 / 3 / 7 / 9 exact (p ≥ 0.996); 27 / 104 → `9`; **12 → `1` (p 0.81)** | 0 / 3 right, 7 → `5`, 9 → `7`; 12 / 27 / 104 → `9` |
| Number path, first readout | bare digits ending on `<\|im_end\|>`; 12 → `12` (0.998), 27 → `27`, 104 → `95` | bare digits ending on an empty token; 12 → `10`, 27 → `27`, 104 → `104` |
| Prefill continues | yes (`content` is the continuation) | echoes the prefix in `content` |
| Continuation vs first readout (max \|Δp\| / KL) | 0.016 / 0.0015 | 0.007 / 0.0008 |
| Whole tree (`min_mass` 0.005, `max_calls` 8) | 12: 0 calls; 27: 4 calls (27 0.76, 24 0.12, 28 0.06); 104: 4 calls (95 0.78, 105 0.18); unresolved ≤ 0.013 — settled | 12: 8 calls; 27: 5 calls, unresolved 0.037 — capped |
| Latency | readout and each continuation ~0.27 s | first readouts 2.5-24 s (CPU), continuations ~0.3 s |
| Result | **passed** → `fast.prefill: {}` | **failed** → no `fast.prefill` |

The one-digit row is why an entry with `fast.prefill` always takes the
number path: told "answer one digit; 9 or more → 9", `qwen3.8-solo` answered
`1` for a 12-dot page — the first digit of 12 — which no reader can tell
from a real 1, while its number path read the same page as 12 at 0.998 with
no continuation. These probes checked the mechanics; the counts themselves
(104 dots read as 95) are the model's accuracy, which the evaluation set
measures, not the readout.

## Result shape

Inside `job.result`, `schema_version: 3` — here for a two-page invoice plus a
`.txt` (three items):

```json
{
  "schema_version": 3,
  "documents": [
    {"index": 0, "filename": "invoice.pdf", "kind": "pdf", "pages": 2, "items": [0, 1],
     "warnings": [],
     "document_info": {
       "content_type": "application/pdf", "size_bytes": 5683, "has_image": true,
       "native_text_chars": 640,
       "ocr": {"engine": "rapidocr", "min_native_chars": 20,
               "layers": [{"item": 0, "key": "auto", "mode": "auto", "ran": false, "source": "native",
                           "chars": 445, "confidence": null, "note": null},
                          {"item": 1, "key": "auto", "…": "…"}],
               "document_layers": [{"key": "auto", "source": "native", "chars": 639,
                                    "file": "text.d0.auto.json"}]},
       "llm_text_char_budget": 60000}},
    {"index": 1, "filename": "contract.txt", "kind": "txt", "pages": 1, "items": [2],
     "warnings": [], "document_info": {"…": "…"}}
  ],
  "items": [
    {"item": 0, "document": 0, "page": 0, "filename": "invoice.pdf",
     "overall_score": 5, "overall_verdict": "MARGINAL", "complete": true},
    {"item": 1, "document": 0, "page": 1, "filename": "invoice.pdf",
     "overall_score": 10, "overall_verdict": "PASS", "complete": true},
    {"item": 2, "document": 1, "page": 0, "filename": "contract.txt",
     "overall_score": 10, "overall_verdict": "PASS", "complete": true}
  ],
  "assessment": {
    "overall_score": 9.6667,
    "overall_verdict": "PASS",
    "complete": true,
    "weighted_score_breakdown": {
      "formula": "sum(normalised * weight) / total_weight",
      "total_weight": 3, "weighted_sum": 29,
      "final_score": 9.6667, "partial": false,
      "excluded": {},
      "per_criterion": {"Net 30": {"score": 10, "normalised": 10, "weight": 1.0, "contribution": 10}, "…": "…"}
    },
    "per_criterion_scores": {
      "Net 30": {
        "status": "ok", "type": "text", "key": null, "method": "text", "scored": true,
        "score": 10, "verdict": "PASS", "confidence": 100,
        "reason": "sum over 2 document(s): Found 2x via contains match.",
        "detail": {"metric": "count", "value": 2, "found": true, "count": 2, "…": "…",
                   "unit": {"type": "hits", "point": 2, "censored": false, "rule": "sum"},
                   "aggregate": {"rule": "sum", "level": "documents", "from": null,
                                 "values": {"document 0": 1, "document 1": 1},
                                 "units": {"document 0": {"type": "hits", "point": 1, "censored": false,
                                                          "rule": "sum",
                                                          "units": {"item 0": {"…": "…"}, "item 1": {"…": "…"}}},
                                           "document 1": {"type": "hits", "point": 1, "…": "…"}}}},
        "regions": [{"page": 1, "kind": "box", "source": "pdf-text", "…": "…"}],
        "regions_truncated": false,
        "artifacts": {
          "slug": "net-30-66a1",
          "regions_url": "/jobs/abc123/artifacts/regions.json?criterion=net-30-66a1",
          "items": [{"item": 1, "count": 1, "attempts": [],
                     "layers": {"svg": "/jobs/abc123/artifacts/p1.svg?criterion=net-30-66a1", "…": "…"}}],
          "text": [{"item": 0, "key": "auto", "url": "/jobs/abc123/artifacts/text.p0.auto.json",
                    "source": "native", "chars": 445},
                   {"item": 1, "…": "…"}, {"item": 2, "…": "…"}]
        },
        "localization": null,
        "options_used": {"pattern": "Net 30", "match": "contains", "case_sensitive": false,
                         "fuzzy_threshold": 0.85, "ocr": "auto", "scope": "page",
                         "aggregate": {"pages": "sum", "documents": "sum"},
                         "answer": {"type": "hits", "pass": {"min": 1}, "up_to": null}},
        "error": null,
        "complete": true,
        "aggregate_used": {"pages": "sum", "documents": "sum"},
        "items": [
          {"item": 0, "document": 0, "page": 0, "status": "ok", "score": 1, "verdict": "FAIL",
           "confidence": 100, "reason": "'Net 30' not found in 445 characters of document text (…).",
           "detail": {"found": false, "count": 0, "…": "…"}, "error": null, "regions": 0,
           "text_layer": {"key": "auto", "url": "/jobs/abc123/artifacts/text.p0.auto.json",
                          "source": "native", "chars": 445}},
          {"item": 1, "document": 0, "page": 1, "status": "ok", "score": 10, "verdict": "PASS",
           "…": "…", "regions": 1},
          {"item": 2, "document": 1, "page": 0, "status": "ok", "score": 10, "…": "…"}
        ]
      }
    }
  },
  "verdict": "PASS",
  "page_geometry": [
    {"item": 0, "page": 0, "width": 1240, "height": 1755, "working_scale": 0.5694,
     "pdf_points": [595.2, 842.4]},
    {"item": 1, "page": 1, "width": 1240, "height": 1755, "…": "…"},
    {"item": 2, "page": 2, "width": null, "height": null, "working_scale": null, "pdf_points": null}
  ],
  "detector": {"configured": false, "url_host": null, "calls": 0, "…": "…", "used": false},
  "artifacts": {"files": [ … ], "items": [{"item": 0, "layers": {"svg": "/jobs/abc123/artifacts/p0.svg", "…": "…"}},
                                          {"item": 1, "layers": {"…": "…"}}],
                "zip_url": "/jobs/abc123/artifacts.zip", "…": "…"},
  "usage": {"calls": 4, "errors": 0, "seconds": 38.412,
            "prompt_tokens": 9120, "cached_tokens": null, "completion_tokens": 1870,
            "reasoning_tokens": 1610, "total_tokens": 10990, "models": ["muse-glimmer"],
            "first_call_at": "2026-07-30T15:00:01.204311+00:00",
            "last_call_at": "2026-07-30T15:00:06.880102+00:00",
            "usage_url": "/jobs/abc123/usage"}
}
```

**Top level.**

| Key | Meaning |
|---|---|
| `documents` | One entry per document, in request order: `index`, `filename`, `kind`, `pages`, `items` (its global item indices), `warnings` (how the document was read that is worth knowing but is not an error — today an SVG's external references, not rendered or not fetched and why, see [§ External references in SVG](#external-references-in-svg); `[]` otherwise) and `document_info` — `content_type`, `size_bytes`, `has_image` (any page), `native_text_chars` (all pages), `ocr` (`layers`: one entry per item and text layer, each with its `item`; `document_layers`: the joined text of `scope: "document"` searches), `llm_text_char_budget` |
| `items` | One entry per item: `item`, `document`, `page` (within its document), `filename`, and that item's own `overall_score` / `overall_verdict` / `complete`, from its per-criterion unit results (see [§ Scores per item](#scores-per-item-and-overall)) |
| `assessment` | The overall score, verdict, `complete` and breakdown — weighed over the AGGREGATED criterion results — and `per_criterion_scores` |
| `verdict` | `assessment.overall_verdict` |
| `page_geometry` | One entry per item, each with its `item`; `page` equals `item` (the global index the layers are drawn on). An item with no page image (.txt / .docx) has `width` / `height` / `working_scale` / `pdf_points` `null`; `pdf_points` is also `null` for an image or an SVG page |
| `detector` | What the open-vocabulary detector did for the whole job |
| `artifacts` | The job's files — each [labelled](#file-labels) with `kind`, `format`, `item`, `document`, `criteria`, exactly as the manifest endpoint labels them — and, under `items`, each item's combined layer URLs (items with a page image only) |
| `references` | `null` when the request listed none. Otherwise `{mode: explicit \| auto, requested, pool (auto: the ids fixed at submit; else null), pool_truncated, resolved (the ids used — auto: those some item's selection kept), inherited, criteria: {name: {matched, matched_by: criterion \| key \| name, combine, examples: [{reference_id, criterion, polarity, expected}], skipped: [{reference_id, criterion, why}]}}, selection: [{item, status: ok \| failed \| skipped, matches: [{id, confidence, reason}], dropped, error, reason}], calls (the guided scoring and escalation calls, one per example group's call — a debiased label's two orders and a hits number path's continuations count once; the box loop's guided calls are in `references.json`, not counted here), selection_calls}`. Each example's `polarity` and `expected` are as the criterion is shown them — re-judged at submit under its pass block (a typed answer's `score` with the verdict); `skipped` the matched examples that do not fit it. Under `auto`, `criteria[*].examples` is empty — each item's picks are in `selection` and each unit's `detail.reference`. `matched_by` is the [matching order](#how-a-criterion-finds-its-examples--the-matching-order) rule that applied and `matched` its value (a reference criterion's name, or the key) |
| `request` | `{"criteria": [...], "model": "<id>"}` — `model` is the job's model, resolved (the request's `model`, else the registry default); the criteria exactly as validated (`key`, null when unset; `depends_on`, `weight`, every option as sent; inherited ones when `criteria` was omitted). What `POST /references` `from_job` rebuilds a job's criteria from |
| `usage` | What the job's vision-model requests cost — the `totals` block of [`GET /jobs/{job_id}/usage`](#get-jobsjob_idusage): `calls` (every HTTP request, parse retries included), `errors`, `seconds`, `prompt_tokens` / `cached_tokens` / `completion_tokens` / `reasoning_tokens` / `total_tokens` (`null` when no call reported one), `models`, `first_call_at` / `last_call_at`, and `usage_url` for the per-call rows. `calls: 0` when nothing asked the model (`text` / `cv` criteria only). Added by the queue after the runner returns, so a `reference` job's result carries it too. See [§ Model usage](#model-usage) |

**Every criterion has the same keys**, whatever its type or status. The keys
that existed before describe the AGGREGATED answer:

| Key | Meaning |
|---|---|
| `status` | `ok` \| `error` \| `skipped` — `ok` when at least one unit answered, `error` when none did and one errored, `skipped` when every unit was skipped |
| `type` | The criterion's `type` |
| `key` | The criterion's `key` as sent (stripped), `null` when unset — the reference-matching label ([§ matching order](#how-a-criterion-finds-its-examples--the-matching-order)), echoed so dynamic names can be mapped back. The entry itself stays keyed by `name` |
| `method` | The path that actually answered — for a `cv` criterion with no OpenCV detector, its fallback's (`detector` / `llm`); `null` when skipped by a dependency |
| `scored` | The criterion's `score` flag: whether it counts toward the overall — nothing else |
| `score` / `verdict` / `confidence` | The judgement, `score: false` included; `null` when skipped or errored (`score` / `verdict` also for a label without a verdict) |
| `reason` / `detail` | One or two sentences / structured diagnostics |
| `regions` | Where, in original page pixels — the union over every item, each region's `page` its item; capped at `CLASSIFIER_INLINE_REGIONS_MAX` (`regions_truncated` says so) |
| `artifacts` | Per-criterion links — `items`: per item it found something on, that item's layer URLs filtered to the criterion (rendered on first fetch) and its loop `attempts`; `text`: one link per text layer its units read (each tagged `item`, or `document` for scope `document`); `null` when there is neither geometry nor text |
| `localization` | `llm` criteria: the enforcement loop's record, `{"attempts": [], "accepted_attempt": null, "calls": 0}` when it did not run. With one item it is that item's record verbatim; with several it is merged — every attempt tagged with its `item`, `calls` summed, `accepted_attempt` `null` and `accepted: [{"item", "attempt"}]` listing each accepted box. `null` for the other types. **`references`** — only when the request listed references and the criterion has a guide — is what the loop was shown: always a list, one entry per unit whose loop ran, each `{item, applied, examples: [{reference_id, criterion, polarity, composite}], ask, refine, verify, note}`. `ask` / `refine` / `verify` say whether that step's calls carry examples. `applied: false` means no step did, and `note` says why: the `CLASSIFIER_REFERENCE_BOX_*` knobs are off (the criterion set no `reference.boxes` step on), `options.reference.boxes` turns every step off for this criterion (a service default was on), no example has a region, the guide never applied, or an example failed to load. Merged across items and documents by concatenation. Absent without references, so those results are unchanged |
| `options_used` | Options after defaults and caps, `aggregate` resolved; an `llm` criterion's box-loop settings (`refine`, `verify_partial`, `verify_min_span`, and `reference.boxes` / `.text` when `reference` was sent) as they ran — the criterion's, else the service default ([§ The box loop's options](#the-box-loops-options--per-criterion)); `model`, `mode` and `escalate_below` only when sent; `answer` always on an `llm` and a `text` criterion — the resolved answer, every default filled in ([§ Answers](#answers--optionsanswer)) |
| `error` | Why, when `status` is `error` |
| `complete` | `false` when any of the criterion's units errored — its answer ignores part of what was asked, and the assessment is incomplete too |
| `aggregate_used` | The rules applied, `{"pages", "documents"}`; `"pages": null` plus a `note` for a document-scope `text` criterion |
| `items` | One entry per unit — see below |

**`items` — one entry per unit.** For a page-scope criterion, one per item in
item order; for a `text` criterion with `scope: "document"`, one per document
(`item` and `page` `null`, `items` listing the pages it searched):

| Key | Meaning |
|---|---|
| `item` / `document` / `page` | Where the unit ran — the global item, its document, the page within it |
| `status` / `score` / `verdict` / `confidence` | That unit's own answer (`null` judgement when skipped or errored; `score` / `verdict` also for a label without a verdict) |
| `reason` / `detail` / `error` | That unit's explanation — a skipped unit's reason names the dependency |
| `regions` | A **count** of that unit's regions. The geometry itself is in the criterion's `regions` (by `page`), per item in `artifacts.items`, and complete in `regions.json` — a list here would repeat it once per unit |
| `text_layer` | The link to the text layer that unit read (`text.p{n}.<key>.json`, or `text.d{i}.<key>.json`), or `null` |
| `localization` | `llm` units only: that item's enforcement-loop record (with its one-entry `references` list when the criterion has a guide) |

**A failed criterion fails alone.** A model HTTP error, an answer that could
not be parsed after `MAX_LLM_RETRIES`, a detector outage — each gives that
criterion `status: "error"` with the message in `error`; the job still
completes. If any **scored** criterion errored the assessment is incomplete:
`complete: false`, `overall_score` and `overall_verdict` (and `verdict`)
`null`, and the partial weighted score of what did succeed is still in
`weighted_score_breakdown` with `partial: true`. `complete` is `true`
otherwise — including when nothing was scored at all (every criterion `score:
false`), where the breakdown is `null`.

**Skipped by a dependency:**

```json
"meter value is readable": {
  "status": "skipped", "type": "llm", "method": null, "scored": true,
  "score": null, "verdict": null, "confidence": null,
  "reason": "Skipped - dependency 'has electrical meter' did not pass (verdict: FAIL).",
  "…": "…"
}
```

**Not applicable** (a `cv` criterion on a .txt / .docx) is the same shape with
`method: "cv"` and a reason naming the kind.

---

## Regions and layers

A score says *whether*. A **region** says *where*: a box or polygon in the
page's original pixels, attached to the criterion that found it. **Every job
stores them** — there is no option to turn on — and storing them is strictly
additive: the geometry is read off the results the evaluators already
produced, so a score can never move because of it.

### What can localise, and what cannot

| Criterion | Source | What you get |
|---|---|---|
| `cv` — `has faces` | `cv` | One box per Haar detection |
| `cv` — `has vegetation` / `has sky` / `has water` | `cv` | Simplified contour polygons above a minimum area |
| `cv` — `has text` | `cv` | Adjacent high-density 32×32 blocks merged into boxes — roughly one per paragraph or column |
| `cv` — `sharpness` / `exposure` | — | **Nothing.** A whole-page measurement does not fabricate a full-page box |
| `cv` — a name no OpenCV detector matches, `fallback: detector` | `detector` | Boxes from the [open-vocabulary detector](#the-detector), and the criterion is **scored from them** — no LLM call |
| `detector` — any name | `detector` | The same, by name |
| `text` on an OCR'd layer | `ocr` | The OCR line polygon(s) the match landed on, with the recogniser's confidence as `score`. A hit spanning a line break yields one region per line |
| `text` on a native PDF | `pdf-text` | PyMuPDF rectangles — `search_for` for `contains`/`exact`, word-span reconstruction for `regex`/`fuzzy`. Carries `attrs.pdf_rect` in **points** as well as page pixels |
| `text` on `.txt` / `.docx` | — | Nothing — no geometry exists. The hits are still in `detail.snippets` |
| `llm` with `options.boxes`, hint `presence`/`auto`, scored at least its `pass.min` (7 by default) — or a `yesno` label answered yes | `llm` | A box the model drew and then confirmed by looking at a crop of it, plus **every rejected attempt**. See [The LLM enforcement loop](#the-llm-enforcement-loop) |
| `llm` — anything else | — | Nothing. `localization` is the empty shape |

> **Approximation warning.** PDF `regex`/`fuzzy` rectangles are reconstructed
> from the word boxes covering the match. A phrase PyMuPDF splits differently
> from the text layer (hyphenation, a ligature, a column break mid-phrase) does
> not line up, and the region is omitted rather than guessed at.

### Coordinates

Every region is in **original page pixels** — after EXIF transpose for a photo,
after the raster render for a PDF page. Detectors work on a ≤1000-px working
image and their output is divided by `working_scale` before it is stored, so a
consumer never has to know the working size existed. The frame is the item's
entry in `page_geometry`:

```json
"page_geometry": [{"item": 0, "page": 0, "width": 1240, "height": 1755, "working_scale": 0.5694,
                   "pdf_points": [595.2, 842.4]}, …]
```

`pdf_points` is the page's size in points for a PDF and `null` otherwise.
**`page` is the GLOBAL item index** — a region's `page`, a layer's `p{n}.`
prefix and the frame's `page` all mean item n (document 1's first page in a
request whose document 0 has two pages is `page: 2`). The shared
`common.vision` code is page-aware and needs no notion of documents;
`manifest.json`'s `items` map (and the result's `items`) say which document
and page each n is.

### What a job writes, and what renders on first fetch

| File | When | Notes |
|---|---|---|
| `regions.json` | always | The canonical geometry, keyed by criterion (not a flat list), plus `pages` (one frame per item with an image), `items` (the item map) and what the detector did |
| `manifest.json` | always | What is in the directory, **`items`** (n → `{document, page, filename}`), the criterion → slug map (with each criterion's `text_layers` file names), `page_geometry`, `options.byte_cap`, `dropped`, `notes`, `expires_at` |
| `text.p{n}.<key>.json` | one per item and distinct text layer | The exact text a unit searched on item n — see the next section |
| `text.d{i}.<key>.json` | one per document and setting a `scope: "document"` criterion searched | Document i's pages joined — the exact string that search read |
| `p{n}.base.jpg` | per item with a page image | The un-annotated page, JPEG q85. Every preview of item n is composited from it |
| `p{n}.svg` / `p{n}.layer.png` / `p{n}.preview.jpg` | **on first fetch** | Item n's layer, rendered from regions.json by `regions.artifacts.render_layer`, then cached in the directory |
| `p{n}.<slug>.svg` / `.layer.png` / `.preview.jpg` | **on first fetch** | One criterion's layer on item n, the same way — fetched by name, or as `p{n}.svg?criterion=<slug>` |
| `references.json` | when the request listed `references` | The plan's summary (the result's `references` block), the `auto` `catalogue`, every item's `selection` with the model's raw answer beside the validated one, and `calls` — which example (`reference_id`, `criterion`, `composite`, `polarity`) went into which guided call, each with its `kind`: `scoring` (its `call`, image count, score and error) or the box loop's `box_ask` / `box_refine` / `box_verify` (its `attempt`, image count, `example_images: composite \| crop` and `ok`). One list; filter by `kind`. JSON, so the byte cap never drops it |

A job nobody looks at costs a JSON file, its text layers and a JPEG per page.
The result's `artifacts.items` (and each criterion's `artifacts.items`) lists
the layer URLs per item; they work whether or not the file exists yet.
`artifacts.files` is what is on disk at the time of the result.

### File labels

Every file entry — in the manifest endpoint's `files` and in the result's
`artifacts.files`, which one function (`regions.artifacts.FileLabeler`)
writes, so the two cannot disagree — carries, besides `name`, `bytes`,
`content_type` and `url`:

| Key | Meaning |
|---|---|
| `kind` | `manifest` \| `regions` \| `references` \| `text` \| `layer` \| `base` (`other` for an unrecognised name — no name the service writes produces it) |
| `format` | Only where it adds information: a layer's `svg` \| `png` \| `preview`, a text layer's `json`. Absent otherwise |
| `item` | The global item index the file belongs to; `null` for `manifest.json`, `regions.json` and a document-scope `text.d{i}.*` |
| `document` | The document index — from the manifest's `items` map for an item's file, `i` for `text.d{i}.*`; `null` for the job-wide files |
| `criteria` | The criterion **names** the file belongs to, sorted |

`criteria`, file by file — derived from `regions.json` and the manifest's
maps, never guessed from the name:

| File | `criteria` |
|---|---|
| `manifest.json`, `regions.json`, `references.json` | every criterion in the job |
| `text.p{n}.<key>.json`, `text.d{i}.<key>.json` | every criterion whose units read that layer (the manifest's `criteria[*].text_layers`, the criterion's `artifacts.text` links) |
| `p{n}.svg` / `p{n}.layer.png` / `p{n}.preview.jpg` | every criterion with at least one region on item n (rejected LLM attempts count — they are drawable with `?attempt=`) |
| `p{n}.<slug>.svg` / `.layer.png` / `.preview.jpg` | exactly that criterion |
| `p{n}.base.jpg` | every criterion with at least one region on item n |

```json
{"name": "text.d0.auto.json", "bytes": 1432, "content_type": "application/json",
 "url": "/jobs/abc123/artifacts/text.d0.auto.json",
 "kind": "text", "format": "json", "item": null, "document": 0, "criteria": ["split"]}
```

A document-scope search's layer belongs to the criteria that searched the
joined string; the per-page `text.p{n}` layers it was joined from are
labelled with the page-scope criteria that read them.

### One criterion's files — `?criterion=` on the manifest and the zip

`GET /jobs/{id}/artifacts?criterion=<slug>` (repeatable — the union; the same
slugs and the same **400** for an unknown one as the file endpoint) returns
the manifest scoped to those criteria:

* `files` — only on-disk entries whose `criteria` intersect the requested
  ones (so `manifest.json` and `regions.json` are always there), and
  `total_bytes` their sum;
* `criteria` — only the requested entries of the criterion map;
* `items` — only the items they have regions on or read a text layer for (a
  `text.d{i}` layer counts for every page of document i), same `n →
  {document, page, filename}` shape;
* `layers` — `{"<n>": {"<slug>": {svg, png, preview}}}`: that criterion's
  layer URLs, rendered or not yet (`preview` only when `p{n}.base.jpg`
  exists), on the items where it has **hits** only — the same pages the
  scoped zip renders. A page it searched and found nothing on is in `items`
  (its text file is listed) but has no layer, because there is nothing to
  draw;
* `filter` — `{"criterion": [slugs as sent], "criteria": [names]}`, and
  `zip_url` carries the same query.

For the two-page invoice with `Net 30` found on page 2 only:

```json
{
  "job_id": "abc123",
  "filter": {"criterion": ["net-30-66a1"], "criteria": ["Net 30"]},
  "criteria": {"Net 30": {"slug": "net-30-66a1", "count": 1, "sources": ["pdf-text"],
                          "text_layers": ["text.p0.auto.json", "text.p1.auto.json"]}},
  "items": {"0": {"document": 0, "page": 0, "filename": "invoice.pdf"},
            "1": {"document": 0, "page": 1, "filename": "invoice.pdf"}},
  "files": [
    {"name": "manifest.json", "kind": "manifest", "item": null, "document": null, "criteria": ["Net 30", "split"], "…": "…"},
    {"name": "p1.base.jpg", "kind": "base", "item": 1, "document": 0, "criteria": ["Net 30"], "…": "…"},
    {"name": "regions.json", "kind": "regions", "…": "…"},
    {"name": "text.p0.auto.json", "kind": "text", "format": "json", "item": 0, "document": 0, "criteria": ["Net 30"], "…": "…"},
    {"name": "text.p1.auto.json", "kind": "text", "format": "json", "item": 1, "…": "…"}
  ],
  "layers": {
    "1": {"net-30-66a1": {"svg": "/jobs/abc123/artifacts/p1.svg?criterion=net-30-66a1",
                          "png": "/jobs/abc123/artifacts/p1.layer.png?criterion=net-30-66a1",
                          "preview": "/jobs/abc123/artifacts/p1.preview.jpg?criterion=net-30-66a1"}}
  },
  "zip_url": "/jobs/abc123/artifacts.zip?criterion=net-30-66a1",
  "total_bytes": 81234,
  "page_geometry": ["…"], "options": {"…": "…"}, "dropped": [], "notes": [], "expires_at": "…"
}
```

`page_geometry`, `options`, `dropped`, `notes` and the timestamps are the
whole job's, unchanged.

`GET /jobs/{id}/artifacts.zip?criterion=<slug>` (repeatable, same validation)
streams **only** what belongs to those criteria, each entry `<job_id>/<name>`:

| Entry | What |
|---|---|
| `regions.json` | Reduced to the requested criteria — generated for the zip; the stored file is never rewritten |
| `manifest.json` | The scoped manifest above — generated for the zip |
| `text.*.json` | The text layers those criteria read |
| `p{n}.base.jpg` | The base image of each item they have regions on |
| `p{n}.<slug>.svg` / `.layer.png` / `.preview.jpg` | Each requested criterion's own layers on each item it has regions on, all three formats — **rendered and cached first** if nobody has fetched them (the same render-and-cache path, and names, as `GET …/p{n}.<slug>.svg`); preview only where the base exists |

For the example above: `abc123/manifest.json`, `abc123/regions.json`,
`abc123/text.p0.auto.json`, `abc123/text.p1.auto.json`, `abc123/p1.base.jpg`,
`abc123/p1.net-30-66a1.svg`, `abc123/p1.net-30-66a1.layer.png`,
`abc123/p1.net-30-66a1.preview.jpg`. Combined `p{n}.*` layers are not
included (they draw other criteria too) even when the scoped manifest's
`files` lists one that is on disk. The zip is built from the files as they
are, so a byte-capped directory yields what survived (a PNG the cap drops
straight after rendering is not in it). Without `?criterion=` both endpoints
are unchanged apart from the labels.

### The text a criterion searched

A `text` criterion's verdict is only as good as the text it searched — and on
a scan, that text is OCR output. So every text layer a job produces is stored,
once per item and distinct setting, as `text.p{n}.<key>.json` (n the item):

* **Key** — a short, stable name for the settings that produced the layer:
  `auto`, `always`, `never` (the criterion's `options.ocr`, which
  `options_used.ocr` agrees with). A non-default OCR setting (none exists per
  criterion today; `min_native_chars` and the engine are server-level) would
  add a hash — `auto-1a2b3c4d` — so two settings can never share a file.
* **Shared** — criteria with identical settings use the same layer on each
  page and link the same file; nothing is duplicated.
* **Per item** — a ten-page PDF read under `auto` is ten files,
  `text.p0.auto.json` … `text.p9.auto.json`, each carrying its `item`.
* **Written for every job whose criteria read text** — native text included
  (`source: "native"` for a .txt, .docx or digital PDF), written by the OCR
  memo the moment the layer exists. A job of `cv` criteria only has no text
  layers.

```json
{
  "key": "always",
  "item": 0,
  "settings": {"mode": "always", "min_native_chars": 20, "engine": "rapidocr"},
  "source": "ocr",
  "engine": "rapidocr",
  "chars": 36,
  "confidence": 0.9,
  "text": "NOTICE TO OWNER\nTotal Due $4,850.00",
  "lines": [
    {"text": "NOTICE TO OWNER", "polygon": [[40, 100], [360, 100], [360, 140], [40, 140]], "confidence": 0.95},
    {"text": "Total Due $4,850.00", "polygon": [[40, 200], [520, 200], [520, 240], [40, 240]], "confidence": 0.85}
  ]
}
```

`text` is **byte-for-byte the string `match_text` searched**, so a failed
match can be diagnosed from the file alone. `lines` are the OCR lines with
their polygons in ORIGINAL page pixels, and `text` is exactly their
`"\n".join`; `lines` is empty for native text — a .txt / .docx has no
geometry, and a native PDF's layer is PyMuPDF's reading-order text, whose line
geometry is not recorded here (hits on it are still located, as `pdf-text`
regions; the PDF's own line boxes, which the marks refine numbers, carry no
offsets into `text` and are never written as `lines`). `source: "none"` with
an empty `text` is a real answer: `ocr: never` on a scan.

Each `text` unit links its layer — and so does each `llm` unit, for the
layer its prompt carried — from its `items` entry (`text_layer`), and the
criterion lists them all:

```json
"artifacts": {"text": [{"item": 0, "key": "always", "url": "/jobs/abc123/artifacts/text.p0.always.json",
                        "source": "ocr", "chars": 36}, …]}
```

**The joined text of a document-scope search** is `text.d{i}.<key>.json`:
`scope: "document"`, `document`, `separator` (`" "`), `text` — byte-for-byte
the string searched — and `segments`, one per page with text: `{item, page,
start, end, page_offset, file}`, saying that `text[start:end]` is that page's
layer (its `file`) from character `page_offset` on (the whitespace each page
was stripped of).

The text itself is never inlined in the job result (it can be a whole
contract); the link plus `chars` is enough. `GET
/jobs/{id}/artifacts/text.p{n}.<key>.txt` (and `text.d{i}.<key>.txt`)
returns the same `text` as `text/plain; charset=utf-8`, rendered from the
JSON on each request. The files are in the manifest (whose
`criteria.<name>.text_layers` lists the files each criterion used) and the
zip, are **never dropped by the byte cap**, and go with the job.

### The detector

`ai/detector` is a text-prompted object detector: an image plus free-text
labels in, boxes out ([DETECTOR.md](../detector/DETECTOR.md)). It is what lets
an arbitrary `has X` criterion localise — and be *scored* — without a
vision-LLM call. The classifier reaches it at `DETECTOR_URL`; **empty means
off**, and then a `detector` criterion is refused at submit and a `cv`
criterion's fallback resolves to the llm.

| Classifier knob (default) | What |
|---|---|
| `DETECTOR_URL` (empty) | `http://detector:8000` once `ai/detector` is up — both containers are on `ai_shared`. Empty: a `detector` criterion, or a `cv` one with an explicit `options.fallback: "detector"`, is a 400 at submit |
| `DETECTOR_MIN_SCORE` (0.25) | Used **twice on purpose**: sent as the detector's `threshold`, and the line a detector-scored criterion must clear to PASS from boxes alone (table below). A `detector` criterion's `options.threshold` overrides it. Two separate floors would mean boxes that count as regions but not as evidence |
| `DETECTOR_TIMEOUT_S` (30) | Seconds one `POST /detect` may take. A page on the shared GPU answers in a few hundred ms; the CPU fallback takes a few seconds. Generous for either without letting a wedged service hold a classifier worker |
| `DETECTOR_MAX_LABELS_PER_CALL` (16) | Labels per detector request. The detector embeds each label as its own query, so its cost is linear; a page needing more is split across calls rather than rejected. Keep it at or below the detector's own `DETECTOR_MAX_LABELS` (32) |

| Spelling | What happens |
|---|---|
| `{"name": "has roof vent", "type": "detector"}` | Answered by the detector at `options.threshold`: boxes **and** a score |
| `{"name": "has roof vent", "type": "cv"}` | The same, when no OpenCV detector matches the name and the fallback is `detector` (the default while DETECTOR_URL is set), at `DETECTOR_MIN_SCORE` |

**Scoring from boxes.** A detector-scored criterion comes back with
`method: "detector"`:

| Best box score | Score | Verdict |
|---|---|---|
| ≥ `0.5` | 10 | PASS |
| ≥ the threshold (`DETECTOR_MIN_SCORE`, 0.25) | 7 | PASS — a real finding, but not one to build on |
| nothing above the threshold | 1 | FAIL |

`confidence` is the best box score as a percentage, and `detail` carries
`metric: "best_score"`, `value`, `detector_matches`, `best_score` and
`min_score` — the same keys when nothing was found, with `best_score: 0`. Each region carries
`attrs.detector_score`. **A negative gets no LLM second opinion** — if you want
the model's judgement, give the criterion `"type": "llm"`.

**A failure fails the criterion.** A connection refused, a timeout, a 503
while the model loads: the criterion comes back `status: "error"` with the
client's sentence, and the job is `complete: false`. (There is no silent
fall-through to the LLM any more — a caller who asked for the detector is told
it did not answer.)

**Cost.** One HTTP call per detector unit (criterion × item) on the ≤1000-px working page;
the boxes are rescaled into original page pixels on arrival. What ran is in
the result's top-level `detector` and at the top of `regions.json`
(`model`, `device`, `calls`, `labels`, `detections`, `elapsed_ms`, `errors`).

### The LLM enforcement loop

A box from a vision model is a **claim**, not a measurement. Asked "where are
the solar panels?", a model will answer when there are none, when it cannot
tell, and when the honest answer is "somewhere in the upper half" — and every
one of those is four numbers that look exactly like a correct one. So nothing
here trusts the first answer:

```
attempt 1 ── ask ────── one criterion, the page image its scoring call used —
   │                    with a labelled 0–1000 coordinate grid drawn on it
   │                    (CLASSIFIER_LLM_BBOX_GRIDLINES, lines every
   │                    CLASSIFIER_LLM_BBOX_GRID_STEP units, numbered along
   │                    every edge) — a box as [x1,y1,x2,y2] on that grid
   ├── validate ─────── four finite numbers, x1<x2, y1<y2, inside the grid,
   │                    area between CLASSIFIER_LLM_BBOX_MIN_AREA (0.2%) and
   │                    _MAX_AREA (95%)
   ├── refine ───────── (CLASSIFIER_LLM_BBOX_REFINE) crop the ORIGINAL page
   │                    around the coarse box — _REFINE_ZOOM (2.5) × the box,
   │                    at least _REFINE_MIN_SPAN (20%) of the page — draw
   │                    the grid on the crop, ask again, map the answer back
   │                    into the page frame. An unusable second answer keeps
   │                    the coarse box; both are recorded
   │                    ◄ options.boxes.refine: "marks" (default
   │                    _REFINE_MODE, grid): number the text lines in the
   │                    crop instead of the grid (the PDF's own, else the
   │                    OCR layer's, else OCR of the window), "which
   │                    mark(s)?", the box = their union; the grid pass is
   │                    the fallback
   │                    ◄ options.boxes.mode: "fast": reasoning off — the
   │                    grid refine's JSON box, or the mark number(s)
   │                    written greedily
   ├── verify ───────── crop that box out of the ORIGINAL page (+25% padding,
   │                    CLASSIFIER_LLM_BBOX_CROP_PAD), send the CROP ALONE:
   │                    "is <criterion> visible in this? 1–10". Accept at
   │                    CLASSIFIER_LLM_BBOX_VERIFY_PASS (7)
   │                    ◄ options.boxes.verify_min_span (default
   │                    _VERIFY_MIN_SPAN, 0): grow the crop to a share of
   │                    the page; options.boxes.verify_partial (default
   │                    _VERIFY_PARTIAL, off): also "is it cut off?"
   │                    ◄ options.boxes.mode: "fast": a one-digit readout
   │                    of the crop, accepted when the scores at
   │                    VERIFY_PASS or above hold more probability;
   │                    verify_partial a second, yes / no readout
   └── retry ────────── re-ask with the rejection as feedback, up to the
                        criterion's options.boxes.max_attempts (default and cap
                        CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS, 3) — "same place,
                        larger" for a partial crop (verify_partial)

with references, each step of the criterion's options.reference.boxes
(default its knob, off) puts the criterion's examples FIRST in its call —
same calls, more images:
   ask    ◄── reference.boxes.ask     (CLASSIFIER_REFERENCE_BOX_ASK)
              composites, then the gridded CANDIDATE
   refine ◄── reference.boxes.refine  (CLASSIFIER_REFERENCE_BOX_REFINE)
              region crops, then the zoomed CANDIDATE crop
   verify ◄── reference.boxes.verify  (CLASSIFIER_REFERENCE_BOX_VERIFY)
              region crops, then the CANDIDATE crop

every ◄ is per criterion: the criterion's value, else the service default
(the env var named); all off by default; options.boxes.mode has no env
default (unset = reasoned), and a fast loop is shown examples as a reasoned
one is
```

The verify call is what makes a box mean something: the page is deliberately
*not* shown alongside the crop, because a model that names a plausible region
of a photo it was already told contains the feature is not evidence, while one
that recognises the feature in 300×300 isolated pixels is.

**Why the grid and the second pass.** Measured on the two photographed
utility bills in `unit-tests/classifier/documents/` (80 asks, 8 features, 5
ways of asking), the coordinate contract itself is sound — synthetic markers
come back with slope 0.96–1.03 on both axes at every aspect ratio — but on a
dense real document the model places a text-sized feature with the right x
and a y that is 25–100 grid units off, on a line 30 units tall, so the
verify crop lands on the wood grain above the header. Drawing a labelled
grid on the ask image halved that error; asking a second time on a zoomed
crop of the original with its own grid brought hits on the four "amount due"
lines from 0/8 to 7/8 and the mean y error from 48 units to 2.4. Both are on
by default and both are recorded on the attempt. What the second pass cannot
fix is *identification*: asked for a logo, a model that boxes the heading
naming the same company 90 units lower is precisely placed on the wrong thing.

**Why reference examples in the loop.** Identification is what an example
fixes: an outlined example of the right thing shows the model *which* thing
to box. The verify call has the same blind spot. Shown only the company
heading and asked "is the logo visible?", it can say yes; with the example's
logo crop beside it, it should say no. Verify is also the step most likely to
accept the wrong thing: shown two crops, a model can score resemblance, or
score the reference crop, which always shows the feature. So
`CLASSIFIER_REFERENCE_BOX_VERIFY` goes on only if false accepts do not rise.
What the loop is shown, the selection rules and the cost are in
[§ What the model is shown](#what-the-model-is-shown-and-what-it-costs).
The three knobs are the service defaults and stay OFF; a criterion turns
its own steps on with `options.reference.boxes`
([§ Turning the box-loop options on for a document](#turning-the-box-loop-options-on-for-a-document)).

**Measured (ZT-527, muse-glimmer, November 2026).** Hit = the accepted
box's centre inside a hand-reviewed truth box (any real copy); a "wrong box"
is an accepted box that misses; for an item the page does not have, the
right answer is no box. Every example came from ANOTHER project's page.

* **Two fixture bills, then a same-template pair** (`grounding_truth.json`;
  logo, amount due, account number). Today's loop already found the logo
  every time, so there was nothing to fix. The first guided-verify wording
  ("what X looks like here") scored every correct logo 1 against another
  utility's logo (0 of 20 accepted); reworded to "examples from OTHER
  documents … score whether the CANDIDATE shows it", verify became neutral
  (20 of 20). Composites in the verify matched crops at ~2.5× the tokens,
  so the verify keeps crops.
* **57 real utility bills** from the Operations Assistant deal-review queue
  (the amount-due line and the usage-history chart, truth reviewed by hand,
  `bin/grounding_experiment.py`). On the 7 amount-due pages the loop missed
  more than half the time:

  | Setup | Hit | Wrong box | Calls per run |
  |---|---|---|---|
  | Today (no examples) | 14% | 9% | 8.1 |
  | `reference.boxes` (all three) | 74% | 0% | 4.4 |
  | + `refine: "marks"` | 71% | 3% | 5.5 |
  | + marks, `verify_partial`, `verify_min_span: 0.08` | 80% | 0% | 4.7 |
  | + all four (adds `reference.boxes.text`) | 91% | 0% | 3.9 |

  On the 84 pairs that already passed, the three reference steps together
  made no page worse (amount due 95.6 → 98.9%, wrong boxes 3.3 → 0%);
  VERIFY on its own made 5 pages worse, so the three go on together. Each
  grounding option cost 1–4 points on those passing pages. On 9 bills
  whose only chart is a look-alike (no real usage chart), the right answer
  "not found" went 2% → 44% with references and **93%** with a FAIL
  reference of the look-alike beside the PASS one.
* **End to end through `POST /assess`** (`bin/reference_box_assess.py`:
  stored references, key matching, per-criterion options), on the 57 bills
  (3 repeats) and on a HOLDOUT of 21 bills never used for tuning (5
  repeats), today's loop against the per-document setup below:

  | | Holdout | 57 bills |
  |---|---|---|
  | Amount due: hit | 87.5 → **93.8%** | 83.3 → **95.5%** |
  | Amount due: wrong box | 3.8 → 5.0% | 5.8 → 1.9% |
  | Usage: hit (page has the chart) | 83.3 → 83.3% | 98.3 → 96.6% |
  | Usage: wrong box | 16.7 → **3.3%** | 0 → 0% |
  | Usage: right "not found" (no chart) | 100 → 100% | 50 → **100%** |
  | Usage: box on the look-alike | 9.5 → 1.9% | 15.8 → **0%** |

  The amount due with references but no marks scored 90.0% / 8.8% on the
  holdout: references do the work, and marks do not hurt. Every one of these
  runs sent JPG renders, so marks always had OCR lines; on a digital PDF the
  marks refine now numbers the PDF's own lines (below), measured as PDF vs
  JPG with `bin/reference_box_assess.py --pdf-dir`.

**Defaults.** Every service default stays OFF; a document opts in per
criterion. The measured setup: a one-line text field (the amount due) with
`refine: "marks"` + `reference.boxes` (all three); a chart (the usage
history) with `reference.boxes` (all three, no marks) + a FAIL reference of
each look-alike. `verify_partial`, `verify_min_span` and
`reference.boxes.text` stay off: no consistent gain end to end (it lifted the
hardest pages, 80 → 91%, but cost a little on pages that already worked).
Small sets: read a few points either way as noise; the large moves (wrong
usage boxes, look-alike landings, the hard amount-due pages) held in every
run.

**Placement aids — all off by default** (measured above). A box-loop miss is either
*placement* (the right thing, but the box is a few pixels off or too tight: a
thin text line 15 px off, `$193.33` boxed without its `Amount due` label) or
*identification* (the wrong thing boxed). Reference examples can only help
identification, and placement misses swamp it. Four settings, each a
per-criterion option whose service default is an env var
([§ The box loop's options](#the-box-loops-options--per-criterion)), each
OFF by default and each byte-identical to the loop without it when off:

* **Refine by numbered marks** — `options.boxes.refine: "marks"` (service default
  `CLASSIFIER_LLM_BBOX_REFINE_MODE`, `grid`). Made for text fields (an amount
  due, an account number); a chart or a logo has no text line to mark, or
  only its labels, so leave those on the grid
  ([§ Turning the box-loop options on](#turning-the-box-loop-options-on-for-a-document)).
  After the coarse ask validates, the refine crop (the same
  window, cut from the ORIGINAL page) shows every text line that lies at
  least half inside the window, outlined and numbered on a tab at its left
  end, in reading order (`common.vision.draw_marks_overlay`), instead of the
  grid. The model answers `{"reason": "...", "marks": [n, …]}`, quoting the
  lines first. Several marks are one feature — a label line and its value
  line become one box. The refined box is the union of the chosen lines'
  boxes, so it fits the text exactly. The lines come from the FIRST of three
  tiers that has one inside the window, recorded as `marks_lines`:
  1. **`native`** — a digital PDF's (or an SVG's) own text lines,
     `common.documents` `Page.native_lines`: PyMuPDF's word boxes grouped
     into its lines and split at a column gap (more than twice the line's
     height, so a label and its amount a column apart are two marks, as OCR
     boxes them), in page pixels with `/Rotate` applied. Exact, and no OCR
     at all — whatever `options.ocr` is;
  2. **`ocr`** — the OCR lines of the criterion's own text layer, the one its
     `options.ocr` produced for the scoring call (no second pass of the
     page; a native layer has none);
  3. **`window`** — an OCR pass of the refine window alone, when neither of
     the others reached it: a scanned bill whose 20+ characters of native
     text (a stamped header) kept `ocr: "auto"` from reading the page. Never
     under `ocr: "never"`; under the `CLASSIFIER_OCR_WORKERS` limit; not a
     text layer (no `text.p{n}.*.json`, no `document_info.ocr` entry — the
     attempt's `marks_lines: "window"` is its record). No engine, or an
     engine error, is a grid fallback, never a failed unit.

  Earlier attempts' rejections ride along, under a note
  that their coordinates are on the whole page. With
  `reference.boxes.refine` on, the region crops come first, with a
  marks-worded guard. The marks prompt is the same whichever tier drew the
  lines. **The grid refine runs instead** — one more call — and
  the attempt says why in `marks_fallback` when:
  * no tier has a line inside the window (a logo, a photo, `ocr: "never"`
    on a scan) — the sentence names each tier and what it held, e.g. *"no
    text line lies inside the refine window (native lines: none on the page;
    OCR layer: none in the window; window OCR: off)"*; window OCR is `off`
    under `ocr: "never"`, and `unavailable — no OCR engine, or the pass
    failed` when it could not run;
  * the tier it reached holds more than `CLASSIFIER_LLM_BBOX_MARKS_MAX` (40)
    lines in the window (*"45 native text lines lie inside the refine
    window, over the cap of 40"*) — the next tier is not tried: it reads the
    same text, so it would find as many;
  * the answer is unusable (no answer, no `marks`, not whole numbers, a
    number that was not drawn);
  * the answer is `"marks": null` or `[]` — none of the lines is the feature,
    and a picture can still be boxed on the grid.

  `CLASSIFIER_LLM_BBOX_REFINE=false` turns both refines off. The coordinate
  path: coarse box (page grid) → `refine_window` (page grid) → `window_rect`
  (original pixels, the rect `crop_window` cuts) → `to_crop_px` (the crop's
  pixels after it is fitted to ≤1000 px) for the drawing; the chosen lines'
  union stays in original pixels (`bbox_px`, clamped) and is converted to the
  page grid (`bbox_grid`, `pixels_to_grid`) — so a marks-refined `bbox_grid`
  is derived, not a number the model wrote.
* **"Cut off" verify** — `options.boxes.verify_partial: true` (service default
  `CLASSIFIER_LLM_BBOX_VERIFY_PARTIAL`, `false`). The verify
  answer gains `"partial": true|false`: the crop shows the feature, or part
  of it, but cuts some of it off at an edge. It does not move the score —
  the 1–10 scale and `CLASSIFIER_LLM_BBOX_VERIFY_PASS` mean what they always
  did. When the attempt is rejected AND partial, the retry is told *"the
  crop of your previous box […] showed <criterion> but cut part of it off
  (verify score n); box the same place again, larger, so that all of it is
  inside — its label and every digit"* instead of *"…; look elsewhere"*. No
  extra call in reasoned mode (under `boxes.mode: "fast"` it is one yes / no
  readout per read verify, below). Recorded as `verify_partial`.
* **Minimum verify-crop span** — `options.boxes.verify_min_span`, 0–1 (service
  default `CLASSIFIER_LLM_BBOX_VERIFY_MIN_SPAN`, 0).
  Above 0, the verify crop (after `CLASSIFIER_LLM_BBOX_CROP_PAD`) is grown,
  centred on the box, to at least that fraction of the page on EACH axis,
  and slid back inside the page at an edge. A wide text line is already wider
  than the width floor, so only its height grows, which keeps its label in
  view; a small square feature gets context on both axes, as the refine
  window's minimum does. Only the crop the verify sees grows: the box,
  `bbox_px`, the regions and the reference crops are unchanged, and nothing
  new is recorded.
* **An example's text** — `options.reference.boxes.text: true` (service default
  `CLASSIFIER_REFERENCE_BOX_TEXT`, `false`)
  ([§ What the model is shown](#what-the-model-is-shown-and-what-it-costs)):
  each box-loop example's caption quotes the text inside its region.

The whole-page marks ask (marks instead of the grid on the coarse ask) is not
built: a bill page holds 60–150 OCR lines, and one text line is under the
page-level area floor the ask is validated against.

**`options.boxes.mode: "fast"` — reasoning off** (ZT-603 phase 4). An `llm`
criterion with `"boxes": {"mode": "fast"}` (hint presence or auto) runs the
same loop — ask, validate, refine, verify, retry — on the criterion's OWN
model with its reasoning turned off. That model needs a `fast` block in
`models.yaml` (`GET /criterion-types` → `box_loop.mode.fast_models`; today
`qwen3.8-solo`); on any other it is a 400. Unset is `reasoned` on every
container (there is no env default), and it never follows `options.mode`: a
fast or adaptive score is followed by a reasoned loop unless `boxes.mode`
says fast, and a reasoned score by a fast loop when it does.

| Step | `boxes.mode` reasoned (unset) | `boxes.mode: "fast"` |
|---|---|---|
| ask | the gridded page, a JSON box with a reason; label `bbox/<name>#<n>`, kind `ask` | the same prompt (markers stripped), reasoning off in the body — the entry's own sampling, `response_format`, `max_tokens.box` and the parse retries kept; label `bbox_fast/<name>#<n>`, kind `fast_ask` |
| grid refine | the zoomed crop with its own grid; `refine/<name>#<n>` | the same, reasoning off; `refine_fast/<name>#<n>`, kind `fast_refine` |
| marks refine | JSON `{"reason", "marks"}`; `refine/marks/<name>#<n>` | the mark number(s) only (*"12"*, *"12, 13"*) — greedy, posted once, at most `CLASSIFIER_LLM_BBOX_FAST_MARKS_MAX_TOKENS` (24) tokens; `refine_marks_fast/<name>#<n>`, kind `fast_refine` |
| verify | JSON 1–10 with a reason; `verify/<name>#<n>`; accepted at `verify_score ≥ CLASSIFIER_LLM_BBOX_VERIFY_PASS` | a one-digit readout of the crop (0–9, score = digit + 1); `verify_fast/<name>#<n>`, kind `fast_verify`; accepted by the band rule below |
| `verify_partial` | a `partial` key in the same answer | a second readout of the same crop (encoded once), yes / no in the default yesno label scheme's letters; `verify_partial_fast/<name>#<n>`, kind `fast_verify` |
| validation, the areas, the refine window, the marks tiers and cap, the crop, the retry and its sentences, the attempts cap, the regions | | unchanged |

* **The verify rule.** The readout is rated by the fast rating's own band rule
  (`llm.confidence.rate_readout`) under a two-band block whose both lines are
  `CLASSIFIER_LLM_BBOX_VERIFY_PASS`, built at call time from that one value —
  never the criterion's pass block (the verify judges a location, not the
  criterion). The entry's `fast.calibration.verify` temperature, when fitted
  (`--fit-verify` below), scales the ten digits first, so the band rule reads
  the calibrated masses; unset, the raw readout decides as before, and the
  partial readout is never calibrated. The attempt is accepted when the scores
  at or over the line hold more probability than those under it (a tie
  rejects), and `verify_score` is the likeliest score on the winning side, so
  the acceptance line `verify_score ≥ VERIFY_PASS` is the reasoned one. At the
  default 7: digit 6 (score 7) at 0.32, digit 8 (score 9) at 0.30 and digit 0
  (score 1) at 0.38 — P(score ≥ 7) = 0.62 — is accepted with `verify_score` 7,
  the likeliest of 7–10, though the likeliest digit is 0; digit 9 at 0.35 with
  the rest below digit 6 is rejected, though its likeliest digit is 9.
* **`verify_partial`** adds a yes / no readout after every verify that was READ
  (accepted or rejected); its yes is the label rule (the rounded P(yes) over
  `0.5`). A rejected attempt with a partial yes is retried "same place,
  larger", as in reasoned mode. So a fast attempt makes at most 5 calls: ask,
  marks, the grid fallback, verify, partial.
* **The marks answer** is read as text, first rule wins: no answer →
  `MARKS_NO_ANSWER`'s sentence; cut off at the ceiling (`finish_reason:
  length`) → never parsed (*"12, 13, 1"* would pick a wrong line); empty;
  `0` alone (none of the lines is the feature); a piece that is not a number
  (*"Amount 12"*, *"12-14"*); else the numbers go through the reasoned range
  check (*"mark 45 is not one of the 40 marks shown"*), de-duplicated and
  sorted. Every fallback refines on the (fast) grid, and `marks_fallback`
  describes the answer's SHAPE, never its words (*"the fast marks answer was
  not mark numbers (9 characters, 1 piece(s) that are not a number)"*).
* **Markers.** A marker such as `<|think_on|>` in the criterion's name, or in a
  feedback line that quotes it, would turn thinking back on: every fast
  prompt strips them (`fast.strip_markers`). Labels and logs keep the real
  name.
* **Shown reference examples as the reasoned loop is** (ZT-603 phase 7b):
  the same `options.reference.boxes` steps and defaults, the same examples —
  the guided ask and grid refine with reasoning off, the marks and verify
  readouts with the examples first ([§ What the model is
  shown](#what-the-model-is-shown-and-what-it-costs), "In both box modes").
  A reference may hold fast-located regions (`POST /references`, `from_job`);
  they then guide later loops of either box mode.
* **A readout never fails the unit.** A verify readout that cannot be read
  (coverage under `fast.min_coverage`, no probability on the labels at all —
  which `fast.min_coverage` 0 lets through —, the probability cap, a server
  that refuses `top_logprobs`, a failed request) rejects its attempt as
  "verify score unreadable" — the sentence an unreadable reasoned verify
  gets — and the attempt records why, in the service's words; a refused
  partial leaves `verify_partial` unset (never a "no" read off nothing).
  Counted in `classifier_readout_incomplete_total{kind="fast_verify"}`. The
  score and the verdict never move. If the model has lost its `fast` block
  since submit (the registry changed), the loop is skipped with a WARNING.

What a fast attempt records — each step's own data, never a derived number;
each key absent on a reasoned attempt, so a reasoned record is unchanged:

| Key | When | What |
|---|---|---|
| `mode` | every fast attempt | `"fast"` |
| `verify_readout` | the visibility readout was read, or refused with a readout | `{"distribution": {"1": p, …, "10": p}, "coverage", "unseen_bound"}` — the RAW readout, every score present, keyed as a fast rating's `detail.confidence.distribution`; on an entry with `fast.calibration.verify` also `"calibrated"`: `true` when that temperature rated it, `false` when the readout was refused or held no mass |
| `verify_calibration` | the verify readout was GUIDED (shown reference crops — `options.reference.boxes.verify`) AND rated by the entry's `fast.calibration.verify` | `"unguided"` — the leaf was fitted on UNGUIDED readouts (decision A, as `detail.reference.calibration`); absent for an unguided readout, on an entry without the leaf, and for a refused or massless readout (the partial readout is never calibrated) |
| `verify_partial_readout` | the partial readout was read, or refused with a readout | `{"distribution": {"yes": p, "no": p}, "coverage", "unseen_bound"}` |
| `verify_error` / `verify_partial_error` | that readout was refused, read with no probability on its labels, or its call failed | the service's sentence, never model words: the refusal's summary without the token the model wrote (*readout incomplete: coverage 0.31 < 0.5 (models.yaml fast.min_coverage)*), *readout incomplete: no probability on the labels (coverage 0; models.yaml fast.min_coverage 0.0 let it through)*, or the call error's message |
| `marks_tokens` | a fast marks call answered with logprobs (fallbacks included) | `[{"token", "p"}, …]` — the answer as written, end token included where listed; the model's own words, so the bin tools copy only the `p` list |

`verify_score` is the rated score (1–10) and `verify_partial` the partial's
yes; a fast attempt has no `verify_reason` (a readout writes none).
`classifier_llm_bbox_attempts_total{outcome, mode}` labels each attempt with
its mode.

**Probed on the box (2026-11-18)** — qwen3.8-solo on vLLM 0.27.1, five
synthetic utility bills drawn with OpenCV (no customer data), one request at
a time: GO. The fast ask answered in `content`, parsed and finished `stop`
on 5/5 pages WITH `json_object` and 5/5 without, so the body keeps the
entry's `response_format` (no `fast.json_mode` knob); the reasoned ask
finished 3/3 within `max_tokens.box` (245–351 tokens). Fast marks were 12/12
right in 8- and 30-mark windows, bare numbers, including two-line `12, 13`
answers and `0` for the logo; windows of up to 80 marks (two-digit numbers
— the box runs `CLASSIFIER_LLM_BBOX_MARKS_MAX=80`) were not tested. The
deployed `rate_readout` / `judge_label` agreed with the rules above 20/20.
On these pages fast and reasoned boxed alike (both boxed only the amount
figure on page 2, IoU 0.28 against the full line). Medians: fast ask 1.8 s
(~77 tokens) against 6.0 s reasoned; fast grid refine 1.6 s; fast marks
0.49 s (0.35 s at 8 marks, 0.64 s at 30); fast verify 0.19 s; partial
0.17 s warm, 0.19 s cold — about 2.5–4 s per fast attempt, against about
29 s per attempt on muse-glimmer's reasoned loop (production p50s: ask
12.2 s, refine 11.2 s, verify 6.5 s). One finding for the gate: on a
look-alike crop (`PREVIOUS BALANCE $98.10`) the partial readout read P(yes)
0.593, so that reject would say "same place, larger" instead of "look
elsewhere" (a cut-off crop read 0.95–0.97 yes, the wrong and blank crops
0.02–0.06; effectively one look-alike). `verify_partial` defaults off.

**Measured — `boxes.mode` fast (ZT-603 phase 4).** **Not recommended; not
yet measured.** The gate ([below](#the-box-mode-gate)) compares qwen3.8-solo
fast with qwen3.8-solo reasoned (B vs C — whether fast is no worse than
reasoned on the same model) and today's muse-glimmer loop with qwen3.8-solo
fast end to end (A vs D — whether it is recommended); its numbers go here.
Until then the reasoned loop is the default and the Operations Assistant
sends no `boxes.mode`.

**The grid step.** `CLASSIFIER_LLM_BBOX_GRID_STEP` (100 grid units) spaces the
lines on the ask image and on the refine crop (which gets its own grid in its
own frame); both the drawn overlay (`common.vision.draw_grid_overlay`) and the
prompt sentence that describes it read it, so they cannot drift. Use a divisor
of 1000 (`50`, `100`, `200`, `250`) so the last line lands on the edge; the
floor is `10`. Denser is not automatically better: at `50` on a ≤1000-px page
the edge labels start to overlap each other and the content. Change it, then
re-run `bin/grounding_experiment.py` (below) before trusting the new value.
`CLASSIFIER_LLM_BBOX_GRIDLINES=false` sends the bare image; a caller of
`locate_criterion` without the working page image gets the bare-image ask and
a prompt that does not mention a grid.

**When it runs.** All four have to hold, or the loop costs nothing:

| Condition | Why |
|---|---|
| `options.boxes` (`true`, or an object of the loop's settings) | Off by default — up to 4 extra calls per attempt (an ask, a refine — a marks call that falls back adds the grid refine — and a verify), 5 with `boxes.mode: "fast"` and `verify_partial` |
| hint `presence` or `auto` | "image sharpness" is a property of the whole page; boxing it would be a fabrication — hint `quality` with `options.boxes` is a 400 |
| the criterion's scoring call reached its PASS line — `options.answer.pass.min`, **7** by default | Below it the score is not a PASS for this criterion: the loop never locates a MARGINAL or FAIL, and never leaves a PASS unlocated |
| the document has a page image | `.txt` / `.docx` have no pixel space for a box |

A label `yesno` answer with `boxes: true` gates on its FINAL answer instead —
located where it is yes, whatever `pass` says ([§ Answers](#answers--optionsanswer)).
`GET /document-kinds` → `regions.llm_boxes.presence_gate` states the rule.

**It never changes a score or a verdict.** The loop runs *after* the
criterion's scoring call, reads that call's score to decide whether to run at
all, and only adds keys. A criterion whose every attempt is rejected keeps the
score it had.

**Every attempt comes back**, accepted or not — a rejected box is evidence
about the model, and it is renderable on its own:

```json
"has solar panels": {
  "status": "ok", "method": "llm", "score": 9, "verdict": "PASS", "confidence": 85,
  "regions": [
    {"kind": "box", "points": [[216, 448], [378, 602]], "source": "llm", "score": 9,
     "attrs": {"attempt": 2, "accepted": true, "verify_score": 9, "refined": true}},
    {"kind": "box", "points": [[0, 0], [900, 700]], "source": "llm", "score": null,
     "attrs": {"attempt": 1, "accepted": false,
               "reject": "your previous box [0, 0, 1000, 1000] covered 100% of the image — a full-frame box is not a location; try again, smaller"}}
  ],
  "localization": {
    "attempts": [
      {"attempt": 1, "bbox_grid": [0, 0, 1000, 1000], "bbox_px": [0, 0, 900, 700],
       "valid": false, "accepted": false,
       "reject": "your previous box [0, 0, 1000, 1000] covered 100% of the image — a full-frame box is not a location; try again, smaller"},
      {"attempt": 2, "bbox_grid": [240, 640, 420, 860], "bbox_px": [216, 448, 378, 602],
       "valid": true, "accepted": true, "verify_score": 9,
       "verify_reason": "a roof covered in panels",
       "coarse_bbox_grid": [230, 600, 430, 880], "refine_window_grid": [80, 400, 580, 1000],
       "refined": true}
    ],
    "accepted_attempt": 2,
    "calls": 4
  },
  "artifacts": {
    "slug": "has-solar-panels-9c1e",
    "items": [{
      "item": 0, "count": 2,
      "layers": {"svg": "/jobs/abc123/artifacts/p0.svg?criterion=has-solar-panels-9c1e", "…": "…"},
      "attempts": [
        {"attempt": 1, "accepted": false,
         "svg": "/jobs/abc123/artifacts/p0.svg?criterion=has-solar-panels-9c1e&attempt=1", "…": "…"},
        {"attempt": 2, "accepted": true,
         "svg": "/jobs/abc123/artifacts/p0.svg?criterion=has-solar-panels-9c1e&attempt=2", "…": "…"}
      ]
    }]
  },
  "options_used": {"hint": "presence",
                   "boxes": {"mode": "reasoned", "max_attempts": 3, "refine": "grid",
                             "verify_partial": false, "verify_min_span": 0.0},
                   "ocr": "auto", "aggregate": {"pages": "any", "documents": "all"}},
  "…": "…"
}
```

`accepted_attempt` is `null` when nothing was accepted; `regions` then holds
only rejected boxes and the criterion's score is untouched.

`coarse_bbox_grid`, `refine_window_grid` and `refined` appear on an attempt
whose coarse box validated and so went through the refine pass: `bbox_grid`
is then the refined box when `refined` is `true`, and the coarse box kept
(with a `refine_reject` sentence) when it is `false`.

Behind the opt-in settings above, an attempt adds (each key absent when its
setting is off, so the record is otherwise exactly the one above):

| Key | When | What |
|---|---|---|
| `refine_mode` | `boxes.refine: "marks"` (the criterion's, or its service default) and a refine ran | `marks` when the marks pass produced the box, `grid` when it fell back |
| `marks` | the marks pass produced the box | the chosen mark numbers (1-based, as drawn), sorted — ids only, never the lines' text |
| `marks_shown` | a marks call was made | how many lines were numbered |
| `marks_lines` | a marks call was made | which tier those lines came from: `native` (the PDF / SVG page's own lines), `ocr` (the criterion's OCR text layer) or `window` (an OCR pass of the refine window) |
| `marks_fallback` | `refine_mode: "grid"` | why the grid refine ran (one sentence, naming the tiers tried when none reached the window) |
| `verify_partial` | `boxes.verify_partial: true` (the criterion's, or its service default) and the verify said | the verify's `partial` — the crop cut the feature off |

```json
{"attempt": 1, "bbox_grid": [50.0, 116.7, 412.5, 142.5], "bbox_px": [40, 140, 330, 171],
 "valid": true, "accepted": true, "verify_score": 9, "verify_reason": "Amount due $193.33",
 "verify_partial": false,
 "coarse_bbox_grid": [100, 200, 300, 400], "refine_window_grid": [0, 50, 450, 550],
 "refined": true, "refine_mode": "marks", "marks_shown": 3, "marks_lines": "ocr", "marks": [2, 3]}
```

`attrs.detector_iou` (the IoU against the detector's best box for the same
criterion) is still computed by `llm.boxes.locate_criterion` when it is handed
detector regions — `bin/grounding_experiment.py` does — but an `/assess` job
does not run the detector alongside an `llm` criterion, so it does not
appear in job results.

**Attempts are per item.** Each item's unit runs its own loop, so attempt
numbers restart on every page; the per-item `artifacts.items[].attempts` URLs
are on that item's `p{n}` layer, which is what disambiguates them.

**The combined layer shows the accepted box only.** `p{n}.svg` and any
`?criterion=` render with no explicit `attempt` show the accepted attempt.
`?attempt=n` renders attempt *n* (accepted or not), and `?accepted=false`
renders the rejected ones. `bbox_grid` is what the model literally said;
`bbox_px` is the same box in original page pixels, clamped to the page.

**Rejection wording is the retry's prompt.** Each `reject` is written to be
read by the model on the next attempt. Changing them changes the retry
behaviour, not just the log.

**Cost.** One ask per attempt, plus one refine and one verify per attempt
whose coarse box validated; a marks call that falls back to the grid adds the
grid refine — so at most 4 calls per attempt, `4 × max_attempts` per located
criterion (`2 ×` with `CLASSIFIER_LLM_BBOX_REFINE=false`). Under
`boxes.mode: "fast"` with `verify_partial`, the partial readout is a fifth:
at most 5 per attempt. A reasoned call is capped at the criterion's model's
`max_tokens.box` (muse-glimmer: 1024); a fast marks call at
`CLASSIFIER_LLM_BBOX_FAST_MARKS_MAX_TOKENS`, a fast readout at 1 token. Each
counts against that model's `max_concurrent`. Every call goes to the
criterion's own model (the one it was scored on — under `mode: "adaptive"`
never the escalation model); a text-only model never runs the loop (boxes
are refused at submit). Reference examples add images to these calls, never
calls. Metric:
`classifier_llm_bbox_attempts_total{outcome=accepted|rejected_invalid|rejected_verify|exhausted, mode=reasoned|fast}`.

**Before trusting it on a new model**, run the grounding experiment:

```bash
# On the box (it talks to a models.yaml entry's URL directly — the default
# unless --model names another vision entry)
docker exec classifier uv run --no-sync python bin/grounding_experiment.py
docker exec classifier uv run --no-sync python bin/grounding_experiment.py --model qwen2.5-vl
docker exec classifier uv run --no-sync python bin/grounding_experiment.py \
  --images /data/roof-photos --criteria /data/criteria.json --out /data/grounding.json

# With and without reference examples, scored against the truth boxes (the
# container has no unit-tests/ folder: copy the bills and the truth file in,
# then run once per bill as the reference — never its own candidate)
docker exec classifier mkdir -p /data/grounding
docker cp unit-tests/classifier/documents/utility_bill.jpeg   classifier:/data/grounding/
docker cp unit-tests/classifier/documents/utility_bill_2.jpeg classifier:/data/grounding/
docker cp unit-tests/classifier/documents/grounding_truth.json classifier:/data/grounding/
docker exec classifier uv run --no-sync python bin/grounding_experiment.py --images /data/grounding \
  --truth /data/grounding/grounding_truth.json \
  --reference-image /data/grounding/utility_bill_2.jpeg --out /data/grounding/ref2.json
docker exec classifier uv run --no-sync python bin/grounding_experiment.py --images /data/grounding \
  --truth /data/grounding/grounding_truth.json \
  --reference-image /data/grounding/utility_bill.jpeg --out /data/grounding/ref1.json
```

`--configs` (default `off,ask,refine,verify,all`) names which calls see the
examples; `--repeats` (default 5) repeats each, since the model samples at
temperature 1.0; `--references r…` takes the examples from stored references
instead of a truth-boxed image.

The truth file is, per image, `{"criteria": {name: [[x1, y1, x2, y2], …]},
"decoys": {name: [[x1, y1, x2, y2], …]}, "absent": [name, …]}` in original
upright page pixels (a bare box is a list of one; `decoys` and `absent` are
optional, and `criteria` may be left out when `absent` is given). Every real
copy of a criterion is one of its boxes. The `criteria` and the `absent`
names are asked; `--reference-image` draws each example from the
criterion's first box. A **hit** is the accepted box's centre inside any
copy; IoU and the centre error are against the best-matching copy (highest
IoU, then the closest centre). **Decoys** are never asked. For a miss,
`landed on` names the other criterion or decoy whose box holds the centre,
criteria first: the identification case, a logo asked for and a line of
`text naming the utility` boxed.

**Expected absent.** `absent` lists criteria that are NOT on the page — a
bill without the monthly usage chart, usually with a look-alike graph on it
(mark that as a decoy). Each is asked exactly like a boxed criterion, and
its runs are scored `expected: "absent"` (a boxed pair's are `"present"`):
**correct** when the loop accepted no box (the model answered `bbox: null`,
or every attempt was rejected), **wrong** when it accepted one — and
`landed_on` still names the decoy or criterion the wrong box landed on.
Absent runs never enter the hit rate, false-accept rate, IoU or centre
error: each configuration's summary (overall and per criterion) reports
them in their own `absent` block — `n`, `correct_rate`,
`wrong_accept_rate`, `bbox_null_rate` (how often the model said so itself)
and `landed_on_rates` — and the printed table adds an `absent:` line under
the row. Each record carries `expected` and, on an absent run, `correct`.
A name both absent and boxed (or a decoy) on one page is refused, and a page
where a criterion is absent is never its PASS example
(`--references-from-truth` draws only from boxes).

`--verify-images crop|composite` (default `crop`) sets what a guided verify
is shown in the `verify` and `all` configs. `crop` is the examples' region
crops, as the service does. `composite` is the same composites the ask is
shown, with the composite captions (`llm.boxes.locate_criterion(...,
verify_examples=...)`; the service never passes it). Refine always sees the
crops. The run header and `summary.config` print the choice, and every
record carries it.

The placement aids are flags too — the script has no criteria, so its flags
stand in for the per-criterion options (`options.boxes.refine`,
`options.reference.boxes.text`, `options.boxes.verify_partial`,
`options.boxes.verify_min_span`; `--box-mode` for `options.boxes.mode`,
[below](#the-box-mode-gate)) — each defaulting to the container's own service
default and passed to the loop explicitly: `--refine-mode grid|marks`,
`--reference-text` / `--no-reference-text`, `--verify-partial` /
`--no-verify-partial`, `--verify-min-span F`. In marks mode the script OCRs
each image once (the service's engine) and caches it. The header prints them,
`summary.config` holds them (with `marks_max`), and every record carries
`refine_mode`, `reference_text`, `verify_partial` and `verify_min_span`, plus
`example_text`, what the example captions quoted. With marks, each
configuration's summary adds `marks_refined_rate`: of the attempts that
refined, how many the marks pass refined rather than the grid fallback.

```bash
# The baseline, then marks + an 8% verify floor + the cut-off field (no examples)
docker exec classifier uv run --no-sync python bin/grounding_experiment.py --images /data/grounding \
  --truth /data/grounding/grounding_truth.json --configs off --out /data/grounding/grid.json
docker exec classifier uv run --no-sync python bin/grounding_experiment.py --images /data/grounding \
  --truth /data/grounding/grounding_truth.json --configs off --refine-mode marks \
  --verify-partial --verify-min-span 0.08 --out /data/grounding/marks.json
```

The `--out` JSON records each run's reasons as well as its numbers:

* `attempt_log` is each attempt as `localization.attempts` has it: its box,
  `verify_score`, `verify_reason`, and the `reject` sentence the retry is
  told; a fast attempt's `marks_tokens` is kept as `marks_token_p` (the
  probabilities only, as every bin tool keeps it — the written text is the
  answer's `text`).
* `answers` is every model request in call order: `{kind: ask | refine |
  verify | fast_ask | fast_refine | fast_verify, attempt, request, bbox |
  marks | score | text | token, reason, ok}` — `marks` for a marks refine
  (label `refine/marks/…`), `partial` beside a verify's `score` when it
  answered one, `text` for a fast marks refine (its written content, 80
  characters) and `token` for a fast verify readout (the token written).
  * `attempt` is the loop attempt, taken from the call label; `request` > 1
    is a parse retry.
  * `score` is the model's own number, before clamping.
  * An answer that does not parse keeps its raw content, or the error, cut to
    400 characters, with `ok: false`.
  * The prompt is never stored.
* `reference_image` is the page the examples came from, and `reference_note`
  says why a pair ran unguided.

**A test set of many pages.** Running every page × criterion × config at
once takes hours, so the run is split in two steps, and the examples come
from the set itself:

* `--references-from-truth` (with `--truth`) builds each candidate's example,
  per criterion and repeat, from ONE other page of the truth file that has a
  box for that criterion. It uses the page's first box, built exactly as
  `--reference-image` builds one.
* The example page is never the candidate. With `--groups` (`{"file.jpg":
  group}`), it is also never a page of the candidate's group. A project's
  other pages are likely the same utility's, and the same template is not
  what the run measures.
* The pick is deterministic: the eligible pages are sorted and
  `(crc32(candidate) + repeat) % n` is taken, so the repeats rotate through
  different references. A pair with no eligible page runs unguided, and a
  note says so.
* `--groups-from-selection <selection.json> --write-groups <groups.json>`
  writes the groups (each `pages[].image` → its `links[].project_id`) and
  exits.
* `--subset` (`{"file.jpg": ["criterion", …]}`) asks only those pairs.
* `--write-failures <file>` writes, after a run, the `--subset` of pairs whose
  `off` runs hit in under 50% of their repeats — and of absent pairs whose
  `off` runs were correct (no box) in under 50% of theirs — and prints how
  many.
* `--fail-from-decoys DECOY=CRITERION` (repeatable, with
  `--references-from-truth`) adds a FAIL example of a look-alike after the
  PASS one: the first `DECOY` box of one other page outside the candidate's
  group, captioned *"the outlined thing is NOT <criterion>; do not box it"*
  — the pairing the service sends at three images per prompt. `CRITERION`
  is exact or a case-insensitive substring of exactly one asked criterion
  (boxed or absent). Its effect is read in `landed_on_rates` and, on pages
  without the feature, the `absent` block's `correct_rate`.

```bash
docker exec classifier mkdir -p /data/grounding_ops
docker cp images         classifier:/data/grounding_ops/images
docker cp truth.json     classifier:/data/grounding_ops/truth.json
docker cp selection.json classifier:/data/grounding_ops/selection.json
docker exec classifier uv run --no-sync python bin/grounding_experiment.py \
  --groups-from-selection /data/grounding_ops/selection.json \
  --write-groups /data/grounding_ops/groups.json
# Step 1 — the baseline on everything; writes the pairs it fails
docker exec classifier uv run --no-sync python bin/grounding_experiment.py \
  --images /data/grounding_ops/images --truth /data/grounding_ops/truth.json \
  --configs off --write-failures /data/grounding_ops/failures.json \
  --out /data/grounding_ops/baseline.json
# Step 2 — the guided configs on those pairs only
docker exec classifier uv run --no-sync python bin/grounding_experiment.py \
  --images /data/grounding_ops/images --truth /data/grounding_ops/truth.json \
  --subset /data/grounding_ops/failures.json \
  --references-from-truth --groups /data/grounding_ops/groups.json \
  --configs ask,refine,verify,all --out /data/grounding_ops/guided.json
```

If attempt-1 validity is under ~50%, prefer `detector` criteria as the primary
source and keep `llm` criteria with `options.boxes` for labels the detector
cannot name.

**End to end, through the API — `bin/reference_box_assess.py`.** The
experiment calls `llm.boxes.locate_criterion` directly, with examples it
builds itself, so it skips everything around the loop: stored references,
key matching, `box_selection` (a FAIL example reaches the loop only under a
`presence` reference criterion) and the per-criterion options. This script
measures the same truth file the production way, over HTTP against the
container's own uvicorn (`--base-url`, default `http://127.0.0.1:8000`):

* **References** — one `POST /references` per (truth page, criterion,
  polarity) that can teach something: PASS from the criterion's first truth
  box (score 10), FAIL from the first box of its `--fail-from-decoys` decoy
  (score 1). Each holds ONE scored copy of the locate criterion (same name
  and `--key`, hint `presence`, `boxes: {}`), so key matching hands each
  candidate criterion exactly its own examples. Fully supplied, with a
  generic title and description and the tag `zt527-e2e`: no model call. The
  run refuses to start past `CLASSIFIER_REFERENCE_MAX_COUNT`, waits for
  `ready`, and leaves a `failed` one out.
* **Jobs** — one `/assess` per (candidate page, repeat), every criterion the
  truth asks of it (`absent` ones included) as the production locate
  criterion (`hint: presence`, `score: false`, `boxes: {}` — an overlay's
  `boxes` keys merge into it —, `options.reference` `{}` or the overlay's,
  its `key`, its `--options` overlay), with one PASS and (mapped, at 3 images
  per prompt)
  one FAIL reference per criterion — picked like the experiment's examples:
  outside the candidate's group, rotated across repeats, PASS and FAIL
  independently. `--no-references` is the baseline through the same path.
  `--concurrency` (4) jobs in flight.
* **Scoring** — from the job result only: the accepted attempt against the
  truth exactly as the experiment scores it (hit, `absent` correct,
  `landed_on`), the loop's calls, and from `localization.references` whether
  the PASS and FAIL examples reached the loop. `--out` keeps ids, outcomes,
  the box-loop settings that ran (`options_used.boxes`, the reference steps)
  and what was sent (`box_mode`, `refine`), each criterion's `model_calls`
  per kind, and a fast attempt's readouts — never a reason or a written
  token (`marks_token_p` holds the probabilities only). With marks, each
  criterion's summary adds `marks_refined_rate`, `marks_over_cap` and
  `marks_lines` (how many marks calls numbered `native` / `ocr` / `window`
  lines).
* **PDF vs JPG** — `--pdf-dir DIR`: a candidate page whose `DIR/<stem>.pdf`
  exists (the JPG's name without its extension) is SENT as that one-page
  PDF (`application/pdf`); everything else stays keyed by the JPG name and
  uses the JPG — the truth, `--groups`, `--subset`, and the references,
  which are still made from the JPG pages. Each record says `sent_as: pdf |
  image`. The truth boxes are in the JPG's pixels, so a PDF job whose
  `page_geometry` size differs from the JPG's is `status: "size_mismatch"`,
  scored as neither a hit nor a miss, and counted in the summary
  (`size_mismatch`).
* **Clean-up** — in a `finally` (an error, Ctrl-C): every job (each as soon as
  its record is in `--out`), the references' creation jobs, and every
  reference the run created. `--purge` deletes every reference tagged
  `zt527-e2e` after a run that was killed outright.

The loop runs in the SERVICE, so its env knobs are the container's (`.env`,
`make up classifier`), not the script's. Two configs make the comparison:

```bash
# Baseline — no references, no options
docker exec classifier uv run --no-sync python bin/reference_box_assess.py \
  --images /data/grounding_ops/images --truth /data/grounding_ops/truth.json \
  --groups /data/grounding_ops/groups.json --repeats 5 \
  --key "total the customer owes=amount_due_figure" --key "usage history=usage_history" \
  --no-references --label baseline --out /data/grounding_ops/e2e_baseline.json
# Per-criterion options plus references, a FAIL example of the usage look-alike
docker exec classifier uv run --no-sync python bin/reference_box_assess.py \
  --images /data/grounding_ops/images --truth /data/grounding_ops/truth.json \
  --groups /data/grounding_ops/groups.json --repeats 5 \
  --key "total the customer owes=amount_due_figure" --key "usage history=usage_history" \
  --options 'total the customer owes={"boxes":{"refine":"marks"},"reference":{"boxes":{"ask":true,"refine":true,"verify":true}}}' \
  --options 'usage history={"reference":{"boxes":{"ask":true,"refine":true,"verify":true}}}' \
  --fail-from-decoys "lookalike false usage history=usage history" \
  --label guided --out /data/grounding_ops/e2e_guided.json
```

#### The box-mode gate

`--box-mode`, `--gate` and `--context` (ZT-603 phase 4) measure
`options.boxes.mode: "fast"` against the reasoned loop before it is
recommended. `grounding_experiment.py --box-mode reasoned|fast` (default
reasoned) runs the loop in that mode; `fast` needs a `--model` with a
`fast` block (else the run exits naming the fast-capable entries) and takes
the examples flags and every `--configs` as reasoned does (all five by
default) — its guided calls are the fast loop's guided prompts. Every record carries `box_mode`
(and `summary.config.box_mode`), each call row its `finish`, and `answers`
reads the fast kinds (a fast marks answer's written `text`, a fast verify's
`token`). End to end, `reference_box_assess.py` records carry `box_mode` and
`refine` as SENT (a failed job's too — the criterion's `--options` `boxes`
keys, else reasoned and the service's refine default; a finished record
whose `options_used.boxes` disagrees stops the run), `model_calls` (per call
kind of the criterion: calls, seconds, `finish_reason: length`, failed —
from `GET /jobs/{id}/usage`, read before the job is deleted) and a fast
attempt's keys, with `marks_token_p` (the probabilities only) in place of
`marks_tokens`. A fast run end to end: `--model qwen3.8-solo --no-references
--options '<name>={"boxes":{"mode":"fast"}}'`.

`grounding_experiment.py --gate REASONED[,…] FAST[,…] [--max-rate-loss δ]
[--context FILE[,…]]` reads `--out` files of either tool (one tool per gate)
— a comma list per side, one file per test set, in the same order on both
sides — prints the gate, and exits 0 PASS, 1 FAIL, 2 INCONCLUSIVE. It runs
no model.

* **Cells and pairs.** A cell is (criterion, the refine mode that ran); a
  pair is (set, page, criterion) with runs on both sides (a pair on one side
  only is dropped and counted). An end-to-end run whose `status` is not `ok`
  — a unit error, a failed, cancelled or timed-out job, a missing entry — is
  ERRORED: out of the accuracy rates, counted in the error rate. A loop-only
  run never errors (a failed call is a rejected attempt).
* **The checks**, per cell: **hit** (pages with the feature; higher is
  better), **wrong box** (pages with the feature: accepted and not a hit;
  lower), **right "not found"** (pages without it: nothing accepted;
  higher), **error** (end to end only; lower).
* **The rule** (δ = `--max-rate-loss`, default 0.05 — a decision, not a
  measured value): Δ = fast's pooled run rate − reasoned's over the cell's
  pairs, with one-sided 95% bounds (the 5th and 95th percentiles) from a
  paired bootstrap over the pairs, stratified by set — 10,000 draws from a
  fixed seed, so a re-run prints the same bounds. **PASS** when the bound on
  the worse side is within δ (hit and right "not found": the 5th percentile
  ≥ −δ; wrong box and error: the 95th ≤ +δ); **FAIL** when the bound on the
  better side is past δ — shown worse by more than δ; **INCONCLUSIVE**
  otherwise — the sets cannot tell; **NOT MEASURED** under 10 pairs with runs
  on both sides (printed, never gating). The gate FAILS if any check fails,
  PASSES if every measured check passes, and is INCONCLUSIVE otherwise. Δ
  and its bounds are rounded to 12 decimals first, so a loss of exactly δ
  (2 of 40 runs at δ 0.05) PASSES as the rule says, never FAILS on float
  noise. The constants are `config.py`'s `GROUNDING_GATE_*` (§ Grounding
  experiment).
* **Refused** before any number: a record without `box_mode` (a file from an
  older build — it can only be `--context`), a side holding the other mode,
  one criterion under two refine or box modes in a file, a loop-only record
  whose `config` is not `off`, files of both tools, comma lists of different
  lengths.
* **Printed, never gating:** each cell's pairs worse / better (a pair is good
  in at least half its runs — the `--write-failures` rule) and mean calls;
  per side the model seconds, `finish_reason: length` (n/a for the readout
  kinds `fast`, `resolve` and `fast_verify`: a readout is cut by its
  `max_tokens` on purpose, so it always ends `length`) and failed
  calls per kind, attempt-1 validity, the verify pass rate (accepted of the valid
  attempts), bbox null, where wrong boxes landed, the attempts told a step's
  answer was unusable, the marks fallbacks counted by the sentence they came
  from, the error kinds, and — when any attempt shows the partial check ran
  (`verify_partial`, or a fast partial readout's error or data) — the
  partial-yes rate on rejected attempts and how often a partial-yes
  reject was followed by an accepted attempt in the same run. It prints
  rates, counts, criterion names and file paths: never a record, a page
  name, a token, a filled sentence or model text, so its output can be
  pasted back.
* **`--context FILE[,…]`** prints those files' per-cell rates beside the
  verdict as "context — not gated" (the 2026-11-04 `e2e_guided` runs, which
  have no `box_mode`); a loop-only file's cells are also split by `config`
  (its guided and unguided runs are never pooled).

The comparisons: **B vs C** (qwen3.8-solo reasoned vs fast — loop-only and
end to end, grid and marks) gates the feature; **A vs D** (today's
muse-glimmer loop vs qwen3.8-solo with `mode` fast and `boxes.mode` fast,
end to end, grid) gates recommending it, with A vs C printed beside it and
the guided muse runs as `--context`. The compared qwen runs go back to back
in one off-hours window (qwen3.8-solo's 3 slots are shared with chat, and
load moves errors and timeouts):

```bash
GE=(docker exec classifier uv run --no-sync python bin/grounding_experiment.py
    --images /data/grounding_ops/images --truth /data/grounding_ops/truth.json --repeats 3
    --model qwen3.8-solo --configs off)
"${GE[@]}" --box-mode reasoned --out /data/grounding_ops/p4_ge_B_grid.json
"${GE[@]}" --box-mode fast     --out /data/grounding_ops/p4_ge_C_grid.json
# … the holdout set the same way (--repeats 5), then the verdict:
docker exec classifier uv run --no-sync python bin/grounding_experiment.py --max-rate-loss 0.05 \
  --gate /data/grounding_ops/p4_ge_B_grid.json,/data/grounding_holdout/p4_ge_B_grid.json \
         /data/grounding_ops/p4_ge_C_grid.json,/data/grounding_holdout/p4_ge_C_grid.json
```

#### Calibrating the fast verify — `--fit-verify`

The fast verify accepts a box when P(score ≥ `CLASSIFIER_LLM_BBOX_VERIFY_PASS`)
holds more than the scores under it — read off the raw readout unless the
entry has `fast.calibration.verify` (ZT-603 phase 5). `--fit-verify` fits
that temperature from the gate's own FAST-side files, with no model call:

```bash
docker exec classifier uv run --no-sync python bin/grounding_experiment.py \
  --fit-verify /data/grounding_ops/p4_ge_C_grid.json,/data/grounding_ops/p4_ge_C_marks.json \
               /data/grounding_holdout/p4_ge_C_grid.json,/data/grounding_holdout/p4_ge_C_marks.json \
  --truth-sets /data/grounding_ops/truth.json,/data/grounding_holdout/truth.json
```

* **FIT** then **CHECK**: two comma lists of `--out` files of either tool
  (one tool per side), each side's truth file in `--truth-sets` in that order.
  Fit on the first set's loop-only files (the clean, one-at-a-time
  measurement), check on the holdout's. A reasoned record, a record without
  `box_mode` or a guided loop-only record is refused.
* **Each attempt whose verify was read and rated** is labelled: 1 when its box
  is a HIT (its centre in one of the criterion's truth boxes — the gate's
  rule), 0 for a miss or any box on an absent pair. A refused verify (it is
  rejected whatever the calibration), a `size_mismatch` or errored run, a
  pair the truth does not name and a box-less attempt are left out and
  counted.
* **The fit**: the temperature on the rating's grid (0.25-8, 1.0 included)
  that minimises the log loss of that label under P(score ≥ the line | T) —
  the recorded raw distribution softmaxed at T, then production's band rule.
* **The check** (and the same for FIT): log loss, ECE and Brier raw vs
  calibrated, and the band rule's acceptance — right boxes accepted, wrong
  ones rejected — at both.
* **The block**: `calibration: {verify: {temperature, n, fitted_on,
  ground_truth: zt527}}` (`--ground-truth` names another). It prints counts
  and rates only. The records keep the distribution to 4 decimals, so a digit
  recorded as 0 is read as unseen.
* **Before keeping it**, re-run the gate's fast arms with the leaf set: the
  calibration changes which boxes a fast loop accepts. It stays if the gate is
  no worse than with the raw rule; otherwise the leaf comes out of
  `models.yaml` (no code changes either way). A record written under it says
  so (`verify_readout.calibrated`), and its distribution is still the raw one;
  a GUIDED verify readout it rated adds `verify_calibration: "unguided"` (the
  leaf was fitted on unguided readouts — the gate's are unguided).
* **`qwen3.8-solo` has one**: temperature 3.3636, fitted 2026-11-30 on the
  ZT-527 first set's 563 loop-only fast attempts and checked on the holdout's
  306 (log loss 0.774 → 0.413, ECE 0.156 → 0.116, Brier 0.154 → 0.125 — the
  raw readout is overconfident). Every holdout accept / reject was unchanged,
  so it stayed without a re-run of the gate (the user's call, 2026-11-30).

### The box loop's options — per criterion

The loop is `options.boxes` on an `llm` criterion, and its settings are per
criterion, so a request can turn on what helps one field and leave the next
alone: the marks refine for an amount due, reference examples for a chart,
nothing for a signature. The loop's OWN settings live inside `options.boxes`;
its REFERENCE settings live in `options.reference.boxes` — `options.reference`
is where references hook into each feature — which needs the loop. **Unset,
a setting is the service default** — the env var named below, which ships
off — so a criterion that sets none of them runs the loop exactly as
`boxes: true` always has.

**`options.boxes`** is `true` ≡ `{}` (the loop, every default), or an object
of the keys below (any subset); `false`, `null` or absent is no loop. Any
other value is a type 400 (`"yes"`, `1`). It is refused with hint `quality`
(*options.boxes locates the feature, and hint 'quality' asks how good the page
is, which has no location — use hint 'presence' or 'auto', or drop
options.boxes*), with a hits answer or a `choice` / `levels` label, and it is
an unknown key on `text` / `detector` / `cv` criteria.

| Key | Values | Unset = | What it does | What it costs | Refused (400) when |
|---|---|---|---|---|---|
| `mode` | `"reasoned"` \| `"fast"` | `"reasoned"` — no env default, on every container | How the loop's calls answer. `fast`: reasoning off on the criterion's own model — the ask and the grid refine write the JSON box, the marks refine writes the number(s), the verify (and `verify_partial`) are readouts ([§ The LLM enforcement loop](#the-llm-enforcement-loop)). Never follows `options.mode`; shown reference examples as the reasoned loop is. **Not recommended until measured** (the gate) | No reasoning tokens: about 2.5–4 s per attempt on qwen3.8-solo (probed) against ~29 s on muse-glimmer's reasoned loop; at most 5 calls per attempt with `verify_partial`; each call holds one of qwen3.8-solo's 3 slots, which chat shares | any other value; `fast` on an effective model with no `fast` block (*… fast-capable vision models: ['qwen3.8-solo'] (GET /criterion-types box_loop.mode.fast_models) — set options.model to one, or use boxes.mode 'reasoned'*) |
| `max_attempts` | integer ≥ 1 | `CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS` (3) — also the cap | Loop rounds: each rejection is the next ask's feedback | Each round at most 4 calls (5 under `fast` with `verify_partial`) | over the cap (*max_attempts 9 exceeds this server's cap (CLASSIFIER_LLM_BBOX_MAX_ATTEMPTS=3) …*) |
| `refine` | `"grid"` \| `"marks"` | `CLASSIFIER_LLM_BBOX_REFINE_MODE` (`grid`) | How the refine pass asks. `grid`: the zoomed crop with its own grid, a box on it. `marks`: every text line in the zoomed window outlined and numbered, *"which mark(s)?"*, the refined box the union of the chosen lines — so it fits the text exactly. The lines are a digital PDF's own (exact, no OCR), else the OCR lines of the criterion's own text layer (`options.ocr`), else an OCR pass of the window alone (not under `ocr: "never"`) — recorded as `marks_lines`; falls back to the grid when no tier has a line in the window, the tier it reached holds more than `CLASSIFIER_LLM_BBOX_MARKS_MAX` (40, service-wide) there, or the answer is unusable | No extra call and no extra image: the refine call shows the marked crop instead of the gridded one. A marks answer that falls back to the grid adds that call (at most 4 calls per attempt). No extra OCR pass of the page; an OCR pass of the refine window only when neither the PDF's lines nor the layer's reach it | any other value (`"Marks"` too) |
| `verify_partial` | `true` \| `false` | `CLASSIFIER_LLM_BBOX_VERIFY_PARTIAL` (`false`) | The verify also answers `"partial"`: the crop shows the feature but cuts some of it off. Never moves the score or `CLASSIFIER_LLM_BBOX_VERIFY_PASS`; a REJECTED attempt that was partial is retried with *"box the same place again, larger"* instead of *"look elsewhere"*. Recorded as `verify_partial` on the attempt | Reasoned: nothing — one more field in the verify's answer. Under `mode: "fast"`: one yes / no readout per read verify (the same crop, a cached prompt prefix; ~0.17 s probed) | not a boolean |
| `verify_min_span` | `0`–`1` | `CLASSIFIER_LLM_BBOX_VERIFY_MIN_SPAN` (`0`) | Grows the verify crop, centred on the box and kept inside the page, to at least this share of the page on each axis (after the 25% padding) — a one-line field's crop then keeps its label beside it. Try `0.08`. Only what the verify SEES grows: the box, `bbox_px` and the regions are unchanged | No extra call; a larger verify crop (more image pixels in that one call) | below 0 or above 1; not a number |

**`options.reference.boxes`** — the loop's reference settings, with
`references` on the request (the criterion is then guided —
[§ References](#inheritance-auto-and-optionsreference)):

| Key | Values | Unset = service default | What it does | What it costs | Refused (400) when |
|---|---|---|---|---|---|
| `ask` / `refine` / `verify` | `true` \| `false` each | each step its knob: `CLASSIFIER_REFERENCE_BOX_ASK` / `_REFINE` / `_VERIFY` (all `false`) | Which of the loop's calls are shown the criterion's examples, before the candidate: the ask the composites, refine and verify the region crops. Only examples with a region; a FAIL only when its reference criterion's hint is `presence`; at most one PASS-side and one FAIL. The fix for IDENTIFICATION — the loop boxing a look-alike | No extra calls: each guided call carries 1 + examples images (2 with a PASS, 3 with a PASS and a FAIL — the model's `max_images_per_prompt`), holds its `max_concurrent` slot longer, and a guided ask loses the prefix cache the page's other criteria share | `options.boxes` off (*options.reference.boxes guides the bounding-box loop, which runs only with options.boxes …*); no `references` on the request; a non-boolean; on `cv` (its llm fallback never locates) |
| `text` | `true` \| `false` | `CLASSIFIER_REFERENCE_BOX_TEXT` (`false`) | Each box-loop example's caption also quotes the text inside its region — *"The outlined area reads: "Amount due $193.33"."* — so the model knows the wording to look for. Only matters when a step is on; a region with no legible text (a logo) gets no sentence | No model call: one OCR pass per example per job (under `CLASSIFIER_OCR_WORKERS`), a sentence in each caption | as the steps |

The steps and `text` resolve the same under `boxes.mode: "fast"` as under
reasoned: a fast loop is shown examples wherever a reasoned one is.

**Outside the objects.** A loop setting anywhere but `options.boxes` (the
loop's own) or `options.reference.boxes` (its reference settings) is
pydantic's unknown-key 400 (*criteria.0: options.refine: Extra inputs are not
permitted*), `null` included — as `boxes` is at a criterion's top level, on
the request and on a `text` / `detector` / `cv` criterion. On a `cv` criterion
`options.reference.boxes` is refused by name (its llm fallback never
locates).

**Precedence.** A value the criterion sets wins — `false` and `0` included
(a criterion can turn a step OFF on a service whose default is on). A key it
leaves unset (or sends as `null`) takes the service default, as this
container reads it. A `reference.boxes` step left out of the object keeps its
own default (`{"ask": true}` with `CLASSIFIER_REFERENCE_BOX_REFINE=true` is
ask and refine). The marks cap `CLASSIFIER_LLM_BBOX_MARKS_MAX` is
service-wide, and `CLASSIFIER_LLM_BBOX_REFINE=false` turns the refine pass
off for every criterion, `refine: "marks"` included.

**What the result shows.** `options_used.boxes` is what RAN: the full
resolved object `{mode, max_attempts, refine, verify_partial,
verify_min_span}` whenever the loop is on (`mode` `"reasoned"` when unset),
and `null` when it is off. `options_used.reference` — exactly when the
criterion is guided — carries `boxes`, the full resolved `{ask, refine,
verify, text}` with the loop on (in either box mode), `null` with it off. `request.criteria` keeps
what was SENT, as validated (`boxes: true` comes back as the object, its
unset keys `null`). What the loop was shown is `localization.references`
(`ask` / `refine` / `verify`; with every step off, `applied: false` and a
note — *"options.reference.boxes turns every step off for this criterion"*
when a service default was on — the same in both box modes). `GET /criterion-types` lists the keys (`box_loop.options`,
`box_loop.options_schema`, `reference.options_schema`) and this container's
defaults (`box_loop.service_defaults`, `box_loop.mode`, `reference.defaults`).
**None of them ever changes a score or a verdict** — the loop runs after
scoring.

**Identity.** Every loop setting — `boxes.mode` included, compared resolved
(unset = `"reasoned"`) — is part of a criterion's identity, and so are the
`reference.boxes` settings when `options.reference` is sent: two references
holding one criterion under different settings would run the loop
differently, so inheriting both is a conflict (400, send `criteria`), and a
job's located regions answer only a criterion that asks for the same loop
(`from_job`).

**Compatibility: none kept.** Payloads went to `schema: 6` (`7` since ZT-603
phase 7b; a queued payload of an older schema fails as stale — drain the
queue before deploying), the stored
references holding the old keys cannot be inherited, and an older classifier
answers 400 to an object `boxes` —
[§ Deploying this version](#deploying-this-version).

**Deploy order: the classifier first.** `/assess` refuses an unknown option
key, so a caller that sends an object `boxes` (or `options.reference.boxes`
with `text`) to a container without this build gets
a 400 for every request. Deploy the classifier BEFORE any caller sends them —
the Operations Assistant's locate jobs (ZT-526) included: `make build
classifier && make up classifier`, check `GET /criterion-types` →
`box_loop.mode` is there, then ship the caller. `boxes: true` works on both.

### Turning the box-loop options on for a document

The recipe, per document type (a utility bill, a permit, a proposal):

1. **Locate with the loop.** Each field you want a box for is an `llm`
   criterion with `hint: "presence"` and `boxes: true` (`score: false` when
   you want it left out of the overall verdict). The loop runs only when the scoring call gave the
   field 7 or more.
2. **Save references** of the same document type — another customer's page,
   ideally another utility's — with `POST /references`: each criterion's
   expected answer and its region, the outline the loop learns WHAT to box
   from. Give the reference criteria `hint: "presence"` (a FAIL example is
   only ever shown under it). List their ids in `references` (or use
   `"auto"`).
3. **Pick the options per field:**
   * **A one-line text field** — an amount due, an account number, a due
     date: `boxes: {"refine": "marks"}` (the box becomes the text lines
     the model picks, label and value together, so it fits the text) and
     `reference.boxes` with all three steps (on a page full of numbers,
     the example says WHICH one). That is the measured setup (amount due,
     end to end: 83–88% → 94–96% hit). For a field that is still hard to
     identify, add `reference.boxes.text: true` (the example's own words in
     its caption), `boxes.verify_min_span: 0.08` (the verify crop keeps the
     label beside the number) and `boxes.verify_partial: true` (a crop that
     cut off a digit is retried in the same place, larger): together they lifted the
     hardest pages 80 → 91% but cost 1–4 points on pages that already
     worked, so they stay off unless needed.
   * **A picture** — a usage chart, a logo, a stamp, a signature: leave
     `boxes.refine` on the grid, and turn `reference.boxes` on. Marks numbers OCR
     text LINES; a chart is not one, so the model can only pick its axis
     labels or a nearby line, and in the measurement the marks refine
     slightly hurt a chart criterion. To stop a **look-alike** — another
     bar graph, a temperature chart — being boxed as the usage chart, list
     a FAIL reference of the look-alike beside the PASS one (below).
4. **Check what ran**: `options_used.boxes` and
   `options_used.reference.boxes`, `localization.references` (which
   steps carried examples) and `localization.attempts` (`refine_mode`,
   `marks`, `verify_partial`). The measurements behind this recipe are in
   [§ The LLM enforcement loop](#the-llm-enforcement-loop).

An amount due — the measured setup (marks + the three reference steps):

```json
{
  "documents": [{"type": "base64", "data": "<base64>", "filename": "bill.jpg"}],
  "references": ["r1a2b3c4d5e6f"],
  "criteria": [
    {
      "name": "the amount due on this bill",
      "type": "llm",
      "options": {
        "hint": "presence",
        "boxes": {"refine": "marks"},
        "reference": {
          "boxes": {"ask": true, "refine": true, "verify": true}
        }
      }
    }
  ]
}
```

For a field that is still hard to identify, add `"verify_partial": true`
and `"verify_min_span": 0.08` beside `refine` in `boxes`, and `"text": true`
inside `reference.boxes`.

A usage chart — the measured setup (the three reference steps, no marks)
and a FAIL reference of a look-alike
(`r0f9e8d7c6b5a`) beside the PASS one (`r1a2b3c4d5e6f`):

```json
{
  "documents": [{"type": "base64", "data": "<base64>", "filename": "bill.jpg"}],
  "references": ["r1a2b3c4d5e6f", "r0f9e8d7c6b5a"],
  "criteria": [
    {
      "name": "the monthly energy usage chart",
      "type": "llm",
      "options": {
        "hint": "presence",
        "boxes": true,
        "reference": {
          "boxes": {"ask": true, "refine": true, "verify": true}
        }
      }
    }
  ]
}
```

Both can be one request — each criterion runs the loop its own way.

**How a FAIL reference comes to exist.** A FAIL example is a reference whose
criterion's expected answer is FAIL (score 1–3) and whose region outlines
the thing that is NOT the feature. The usual way to get one is a job that
went wrong: an `/assess` that boxed a temperature graph as the usage chart.
Save that job's page as a reference — its accepted box, on the look-alike,
becomes the region —

```json
{
  "from_job": "0f1e2d3c4b5a",
  "from_job_item": 0,
  "title": "Temperature graph — not the usage chart"
}
```

then, once it is ready, mark the criterion FAIL with
[`PATCH /references/{id}`](#patch-referencesreference_id):

```json
{"answers": {"the monthly energy usage chart": {
  "score": 1, "reason": "a bar graph of average daily temperature, not energy usage"}}}
```

(With a `document` instead, send the criterion and a `regions` box around the
look-alike yourself, then the same PATCH.) The reference criterion's
hint must be **`presence`**: only there does FAIL mean "not there", so the
outline can only be the look-alike. Under `quality` / `auto`, FAIL can mean
"there, but bad" (an illegible signature), and the loop never shows such an
example as "do not box this". Shown, its caption reads *"REFERENCE EXAMPLE —
'the monthly energy usage chart' was FAIL here — the outlined thing is NOT
the monthly energy usage chart; do not box it."*, after the PASS example, in
every step `reference.boxes` turns on — so on a page that has only the
look-alike, "not found" (`bbox: null`) is the answer the examples point to.
A FAIL takes the third image, so it is shown only on a model with
`max_images_per_prompt` ≥ 3.

### Layer formats

| Format | File | Notes |
|---|---|---|
| SVG overlay | `p{n}.svg` | `viewBox` is the original page, so it composites over the page image at any size with no transform. One `<g id="c-<slug>" data-criterion="…" data-source="…">` per criterion, `<rect>`/`<polygon>` with `data-source`/`data-score` and a `<title>` tooltip. Legend embedded |
| Transparent PNG | `p{n}.layer.png` | Exactly the page's pixel size, alpha everywhere except strokes and translucent fills |
| Composited preview | `p{n}.preview.jpg` | `p{n}.base.jpg` with the layer burned in, JPEG q85, with a corner legend |
| Regions JSON | `regions.json` | Always written. Keyed by criterion |

Colour is one stable hue per criterion (hashed from the name); the source
shows in the stroke — solid for `cv`/`detector`/`pdf-text`, dashed for `ocr`,
dotted for `llm`, and heavy solid for `manual`: a region a PERSON supplied (a
reference's `regions`, drawn on its `c.<slug>.jpg` composite). No job produces
a `manual` region; it only appears in a reference's record and composites.

### Tying a criterion to its artifacts

Every criterion gets a **slug**: its name lowercased with non-alphanumerics
collapsed to `-`, plus four hex digits of a hash of the exact name. The slug is
what appears in file names, in SVG group ids, and in the `?criterion=` query
parameter; `manifest.json` carries the slug ↔ name map.

```json
{
  "job_id": "abc123",
  "pages": [{"page": 0, "width": 900, "height": 700, "working_scale": 1.0, "pdf_points": null}],
  "items": {"0": {"document": 0, "page": 0, "filename": "pool.png"}},
  "detector": null,
  "criteria": {
    "has water": {
      "slug": "has-water-4b21", "type": "cv", "sources": ["cv"], "count": 2,
      "regions": [
        {"page": 0, "kind": "polygon", "points": [[90, 518], [430, 518], [430, 651], [90, 651]],
         "label": "has water", "score": 0.0713, "source": "cv",
         "attrs": {"area_px": 44812, "flat": true}}
      ],
      "localization": null,
      "text_layers": []
    }
  }
}
```

Each criterion result carries its own `artifacts` block — `null` when the
criterion found nothing and read no text, so an empty object never implies
URLs that would 404. `items` has one entry per item the criterion found
something on (`item`, `count`, `layers` — one URL per format, filtered to the
criterion on that item's page — and `attempts`, empty for every path but
`llm`).

### Inline vs the directory

| Data | In the artifact directory | Inline in the job result |
|---|---|---|
| Per-criterion regions | `regions.json`, complete | `regions`, capped at `CLASSIFIER_INLINE_REGIONS_MAX` (50), `regions_truncated` |
| Per-criterion links | derived from the manifest | `artifacts` |
| Per-unit results | — | each criterion's `items` (region **counts**, not lists) |
| The text searched | `text.p{n}.<key>.json`, `text.d{i}.<key>.json` | only the links and `chars` (`artifacts.text`, `items[].text_layer`) |
| LLM localization | `regions.json`, per criterion (merged across items) | `localization`, and per unit in `items[].localization` — **not capped**: every attempt, always |
| Page geometry | `manifest.json`, `regions.json` | `page_geometry` (one entry per item) |
| The item map | `manifest.json` / `regions.json` `items` | `items`, `documents[].items` |
| Rendered layers | once fetched | **never** — only URLs |

### Disk and retention

`CLASSIFIER_ARTIFACT_MAX_BYTES` (50 MB) is an allowance **per item**: a job's
directory may hold it × its item count — a 20-page PDF gets 20× a photo's
room (the manifest's `options.byte_cap` shows `per_item`, `items` and
`total`). It is enforced after the job writes its directory and after every
lazily rendered layer is cached. Over it, files are dropped in a fixed order
— PNG layers first, then previews and the `p{n}.base.jpg` copies (without
which a preview cannot be composited: a 404 that says so) — and
`regions.json`, `manifest.json`, the `text.*.json` layers and the SVGs are
never dropped. The manifest's `dropped` list and `artifacts.dropped` say what
went.

A background sweeper runs at startup and every
`CLASSIFIER_ARTIFACT_SWEEP_INTERVAL_S` (600 s). It deletes artifact
directories whose job is gone or expired **and the expired job rows
themselves**. Terminal jobs only. Gauges: `classifier_artifact_bytes`,
`classifier_artifact_dirs`.

`DELETE /jobs/{id}` removes the directory with the row. `DELETE
/jobs/{id}/artifacts` frees the disk but keeps the row and its inline regions.

**Model-usage rows are exempt too.** The sweeper never touches the `llm_calls`
table: a job's usage outlives it, and only `DELETE /jobs/{id}` removes it
([§ Model usage](#model-usage)).

**References are exempt.** They live in their own root,
`CLASSIFIER_REFERENCE_DIR` (`/data/references`, the same volume), which the
sweeper never touches — it deletes any directory whose job row is gone, and a
reference outlives its creation job by design. They have no TTL and no byte
cap; `CLASSIFIER_REFERENCE_MAX_COUNT` bounds them, and they go only through
`DELETE /references/{id}` ([§ References — Retention](#retention)). Gauges:
`classifier_reference_bytes`, `classifier_reference_dirs`.

Hand-testing fixtures with expected geometry per file:
[`unit-tests/classifier/regions/`](../../unit-tests/classifier/regions/).

---

## Endpoints

### `GET /health`

Liveness check.

```bash
curl http://localhost:8005/health
# → {"status": "ok"}
```

---

### `GET /models`

The model registry ([§ Models](#models)): every model a request's `model` or
a criterion's `options.model` may name, in `models.yaml` order. Never a key
value — only whether the entry is `authenticated`.

```bash
curl http://localhost:4001/v1/classifier/models -H "Authorization: Bearer sk-1234"
```

```json
{
  "default": "muse-glimmer",
  "escalation": {"id": "muse-glimmer", "host": "muse-glimmer", "authenticated": false, "available": true},
  "models": [
    {"id": "muse-glimmer",
     "description": "Muse Glimmer 30B on vLLM (…). Vision, 3 images per prompt: …",
     "served_name": "muse-glimmer",
     "endpoint": {"scheme": "http", "host": "muse-glimmer", "port": 8000},
     "authenticated": false, "available": true, "unavailable_reason": null,
     "vision": true, "max_images_per_prompt": 3,
     "supports": {"boxes": true, "references": true, "contrastive_references": true,
                  "text_only_scoring": false, "fast": false},
     "reasoning": {"style": "chat_template_kwargs", "key": "reasoning_strength", "value": "low"},
     "text_char_budget": 60000,
     "max_tokens": {"score": 8192, "box": 1024, "select": 2048, "describe": 1024},
     "timeout_s": 240.0, "max_concurrent": 6, "in_flight": 0,
     "confidence": {"method": "stated", "headline": "calibrated", "calibrated": true},
     "fast": null},
    {"id": "qwen2.5-vl", "…": "…", "fast": null},
    {"id": "qwen3.5-4b", "…": "…",
     "fast": {"top_logprobs": 20, "min_coverage": 0.5, "max_unseen_mass": 0.02,
              "alphabet": "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz", "label_cap": 19,
              "calibrated": {"rating": false, "hits": false,
                             "label": {"yesno": false, "choice": false, "levels": false},
                             "value": false, "verify": false},
              "escalate_below": {"rating": 80, "hits": 80, "label": {"yesno": 80, "choice": 80, "levels": 80},
                                 "value": 80},
              "prefill": null}},
    {"id": "qwen3.8-solo",
     "description": "Qwen3.8-27B (AWQ INT4) on vLLM, one GPU (…) — a vision document model AND a chat model: …",
     "vision": true, "max_images_per_prompt": 3,
     "supports": {"boxes": true, "references": true, "contrastive_references": true,
                  "text_only_scoring": false, "fast": true},
     "reasoning": {"style": "chat_template_kwargs", "key": "reasoning_effort", "value": "low"},
     "max_concurrent": 3, "…": "…",
     "fast": {"top_logprobs": 64, "min_coverage": 0.5, "max_unseen_mass": 0.02,
              "alphabet": "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz", "label_cap": 52,
              "calibrated": {"rating": true, "hits": false,
                             "label": {"yesno": true, "choice": true, "levels": false},
                             "value": false, "verify": true},
              "escalate_below": {"rating": 50, "hits": 80, "label": {"yesno": 80, "choice": 75, "levels": 80},
                                 "value": 80},
              "prefill": {"min_mass": 0.005, "max_calls": 8, "end_tokens": ["<|im_end|>", "<|endoftext|>"]}}}
  ]
}
```

`endpoint.host` is where a request's pages and text go — an external host
means the data leaves the box. `available: false` (with `unavailable_reason`)
is an entry whose API key variable is unset; selecting it is a 400.
`in_flight` is that model's requests in flight right now. `confidence` is how
its llm results' `detail.confidence` is measured (`logprobs` | `sampling` |
`stated`), which number is the top-level `confidence` (`stated` until the
entry is flipped to `calibrated`), and whether a calibration is fitted — never
the points or the request keys ([§ Confidence](#confidence--measured-then-calibrated)).
`supports.fast` says whether `options.mode: "fast"` may run on the entry,
and `fast` is its readout settings — `null` without a `fast` block, else
`{top_logprobs, min_coverage, max_unseen_mass, alphabet, label_cap,
calibrated, escalate_below, prefill}`: `alphabet` the letters a label
answer's labels are read with, `label_cap` = min(its length, `top_logprobs`
− 1) — the most labels a label answer reads with one letter each, above
which its readout writes number codes ([§ Answers](#answers--optionsanswer))
— `calibrated` `{rating, hits, label: {yesno, choice, levels}, value, verify}`, true where a
`fast.calibration` is fitted (`rating`, `label.yesno`, `label.choice` and `verify` on
`qwen3.8-solo` today; `verify` the box loop's fast verify; `value` always
`false` — a value answer's fast confidence is uncalibrated, no leaf yet),
`escalate_below` `{rating, hits, label: {…}, value}`, the threshold in force for each (`80`
unless the entry sets one; a fitted `rating` one holds for the default bands
only), and `prefill` `null` (a fast hits count reads one digit) or
`{min_mass, max_calls, end_tokens}` (it writes the number out and resolves
its unwritten digits by continuation readouts — [§ Models](#models)) — never
the body extras ([§ Fast mode](#fast-mode--a-one-token-readout)). A caller sending fast or
adaptive criteria picks its `options.model` from the entries with
`supports.fast: true` and `available: true`.

`escalation` is `{id, host, authenticated, available}` of the ONE entry an
adaptive criterion escalates to — `CLASSIFIER_ESCALATION_MODEL`, else the
default ([§ Adaptive mode](#adaptive-mode--escalate-when-unsure)). `host` is
where an escalated page and its text go (it may be external);
`available: false` makes every adaptive criterion a 400 at submit until it
is fixed. The `escalation` entry is also in `models`, with its full settings.

---

### `GET /criterion-types`

Every criterion type's options, for THIS container — the schema is generated
from the same pydantic models `/assess` validates against, so it cannot drift.

```bash
curl http://localhost:4001/v1/classifier/criterion-types -H "Authorization: Bearer sk-1234"
```

```json
{
  "shared_fields": {"name": "…", "key": "…", "type": "…", "weight": "…", "depends_on": "…",
                    "score": "…"},
  "types": {
    "llm": {
      "options_schema": {"type": "object", "additionalProperties": false,
                         "properties": {"hint": {"…": "…"},
                                        "boxes": {"anyOf": [{"type": "boolean"},
                                                            {"$ref": "#/$defs/BoxOptions"},
                                                            {"type": "null"}], "…": "…"},
                                        "ocr": {"…": "…"}, "reference": {"…": "…"},
                                        "model": {"…": "…"},
                                        "mode": {"anyOf": [{"enum": ["reasoned", "fast", "adaptive"]},
                                                           {"type": "null"}], "…": "…"},
                                        "escalate_below": {"anyOf": [{"type": "integer", "minimum": 0,
                                                                      "maximum": 100},
                                                                     {"type": "null"}], "…": "…"},
                                        "answer": {"anyOf": [{"oneOf": ["… RatingAnswer, HitsAnswer, and by kind YesNoAnswer, ChoiceAnswer, LevelsAnswer …"],
                                                              "discriminator": {"propertyName": "type", "…": "…"}},
                                                             {"type": "null"}], "…": "…"}}},
      "defaults": {"hint": "auto", "boxes": null, "ocr": "auto",
                   "aggregate": {"pages": "worst", "documents": "worst"},
                   "answer": {"type": "rating", "pass": {"min": 7, "marginal_min": 4}}},
      "caps": {"max_attempts": 3, "answer_labels": 200}
    },
    "text": {"defaults": {"pattern": "<name>", "match": "contains", "case_sensitive": false,
                          "fuzzy_threshold": 0.85, "ocr": "auto", "scope": "page",
                          "aggregate": {"pages": "sum", "documents": "sum"},
                          "answer": {"type": "hits", "pass": {"min": 1}, "up_to": null}},
             "caps": {"pattern_max_chars": 500, "hits_max": 1000}, "…": "…"},
    "cv": {"defaults": {"fallback": "detector", "aggregate": {"pages": "worst", "documents": "worst"}},
           "caps": {}, "…": "…"},
    "…": "every type also carries `result` — see below",
    "detector": {"defaults": {"threshold": 0.25, "aggregate": {"pages": "any", "documents": "all"}},
                 "caps": {}, "…": "…"}
  },
  "aggregate": {
    "levels": {"pages": "…", "documents": "…"},
    "rules": {"any": "the highest member, kept whole — PASS if any member passes. rating: the max score; hits: the max count …",
              "worst": "…", "all": "alias of worst",
              "mean": "rating: the mean of the scores, unrounded, judged against the criterion's pass block; hits: the mean count (may be fractional) …; label: the members' answer probabilities mixed (see label_answers)",
              "sum": "hits only (text and llm): the members' counts added, judged against answer.pass.min — a 400 on rating and label …"},
    "defaults": {"llm (hint presence)": {"pages": "any", "documents": "all"},
                 "llm (hint quality / auto)": {"pages": "worst", "documents": "worst"},
                 "llm (hits)": {"pages": "sum", "documents": "sum"},
                 "llm (label, judged)": {"pages": "worst", "documents": "worst"},
                 "llm (label choice / levels, no pass.labels)": {"pages": "mean", "documents": "mean"},
                 "llm (value)": {"pages": "any", "documents": "any"},
                 "cv": {"…": "…"}, "detector": {"…": "…"}, "text": {"pages": "sum", "documents": "sum"},
                 "text (rating)": {"pages": "any", "documents": "any"}},
    "excluded": "…", "text_scope_document": "…",
    "label_answers": "a label answer (options.answer {type: label}): judged any / worst take the first member that passes / fails, whole — its own probability and confidence; mean mixes …"
  },
  "aggregate_detail": {"rule": "…", "level": "…", "from": "…", "values": "…"},
  "reference": {"options_schema": {"…": "…"},
                "defaults": {"criterion": "<name>", "combine": "any",
                             "boxes": {"ask": false, "refine": false, "verify": false,
                                       "text": false}},
                "guided": "only a criterion with options.reference (true or {} for the defaults, an object for settings); absent or false = not guided — a request listing references with no such criterion is a 400",
                "fits": "a usable reference criterion is an example for a criterion that answers the same type: …",
                "combine": {"rules": {"rating": ["any", "all", "mean"], "hits": ["any", "all", "mean"],
                                      "label": ["any", "all", "mean"], "value": ["any", "all"]},
                            "label_choice_without_pass_labels": ["mean"], "default": "any"},
                "…": "…"},
  "box_loop": {
    "applies_to": "llm criteria with options.boxes (true, or an object of these settings); refused with hint quality, and on cv, whose llm fallback never locates",
    "options": {"boxes.mode": "reasoned | fast — …", "boxes.max_attempts": "…",
                "boxes.refine": "grid | marks — …", "boxes.verify_partial": "…",
                "boxes.verify_min_span": "…", "reference.boxes.ask": "…",
                "reference.boxes.refine": "…", "reference.boxes.verify": "…",
                "reference.boxes.text": "…"},
    "options_schema": {"title": "BoxOptions", "type": "object", "additionalProperties": false,
                       "properties": {"mode": {"…": "…"}, "max_attempts": {"…": "…"},
                                      "refine": {"…": "…"}, "verify_partial": {"…": "…"},
                                      "verify_min_span": {"…": "…"}}},
    "precedence": "the criterion's value, else this container's service default (the env var); …",
    "service_defaults": {"boxes.max_attempts": 3, "boxes.refine": "grid",
                         "boxes.verify_partial": false, "boxes.verify_min_span": 0.0,
                         "reference.boxes": {"ask": false, "refine": false, "verify": false,
                                             "text": false}},
    "mode": {"values": ["reasoned", "fast"], "default": "reasoned",
             "fast_models": ["qwen3.8-solo"],
             "fast": "reasoning off on the criterion's own model: the ask and the grid refine write the reasoned loop's JSON box; …",
             "identity": "part of a criterion's identity, like every box-loop setting (resolved: unset = 'reasoned') — …"},
    "fast_marks_max_tokens": 24,
    "marks_max": 40,
    "score": "never changes a score or a verdict — the loop runs after scoring"
  },
  "model": {"applies_to": "llm criteria, and cv criteria answered by the llm fallback",
            "precedence": "options.model, then the request's `model`, then the registry default",
            "default": "muse-glimmer",
            "models": ["muse-glimmer", "qwen2.5-vl", "qwen3.5-4b", "qwen3.8-solo"],
            "catalog": "GET /models", "identity": "…"},
  "mode": {"applies_to": "llm criteria (a 400 on cv / text / detector, and at the top level of a request or a criterion)",
           "values": ["reasoned", "fast", "adaptive"], "default": "reasoned", "request_level": false,
           "fast_models": ["qwen3.5-4b", "qwen3.8-solo"],
           "fast": "reasoning off, one token: a digit 0-9 read from its probabilities (score = digit + 1); …; with options.reference each readout is shown the reference examples (…); …",
           "adaptive": "the fast readout first; when its confidence is under the threshold, or it could not be read (…), the reasoned scoring call on the escalation model (…) answers instead — …. With options.reference the readout and the escalation's reasoned call are shown the same reference examples (…); …",
           "escalation": {"id": "muse-glimmer", "available": true, "env": "CLASSIFIER_ESCALATION_MODEL",
                          "catalog": "GET /models escalation"},
           "escalate_below": {"minimum": 0, "maximum": 100, "default": 80,
                              "resolution": "options.escalate_below (adaptive only), else the criterion's model's models.yaml fast.escalate_below.<answer type> (…), else the service default"},
           "identity": "options.mode and options.escalate_below are not part of a criterion's identity ('reasoned' equals unset)",
           "box_loop": "the box loop has its own mode, options.boxes.mode (GET /criterion-types box_loop.mode); it never follows options.mode"},
  "answer": {"applies_to": "llm / text criteria; cv / detector are judged in a fixed rating (a 400); null = the criterion type's default (llm rating, text hits)",
             "defaults": {"llm": "rating", "text": "hits", "cv": "rating", "detector": "rating"},
             "types": {"llm": ["rating", "hits", "label"], "text": ["hits", "rating"]},
             "kinds": ["yesno", "choice", "levels"],
             "rules": {"rating": ["any", "worst", "all", "mean"], "hits": ["any", "worst", "all", "mean", "sum"],
                       "label": ["any", "worst", "all", "mean"]},
             "catalog": "GET /answer-types", "max_labels": 200, "hits_max": 1000,
             "identity": "options.answer is part of a criterion's identity in its resolved form (…); equal to the criterion type's null resolution = unset",
             "unit": "detail.unit is the unit the verdict was judged from: … aggregate.units hands every member's unit up unchanged, nested level by level, so a result keeps every unit. …"},
  "detector_configured": true
}
```

Images per prompt is per model (`GET /models`), and
`reference.requires_model` says so (a guided adaptive criterion's escalation
model too). `reference.fits` is the fit rule, and `reference.combine` the
rules each answer type's guided calls combine by
([§ How each answer type is guided](#how-each-answer-type-is-guided)).
`options.model`, `options.mode` and `options.escalate_below` never appear in
a type's `defaults` (each is echoed only when sent); `options.answer` does,
resolved, on `llm` and `text` (it is always echoed there).

Each type also carries **`result`**, the shape of the `detail` it returns:

```json
"result": {
  "metric": "count", "metric_from": "detail",
  "fields": {
    "metric": {"kind": "string", "description": "Name of the headline number", "stable": true},
    "value": {"kind": "number", "description": "The headline number (…)"},
    "pattern": {"kind": "string", "description": "What was searched for", "stable": true},
    "scope": {"kind": "string", "description": "`document` when the pages were searched joined",
              "when": "options.scope is document", "stable": true},
    "aggregate": {"kind": "object", "description": "How several members were combined — see `aggregate_detail`",
                  "when": "the criterion ran on more than one item or document"},
    "…": "…"
  },
  "notes": ["The full text searched is the `text.<key>.json` artifact the result links to."]
}
```

`metric_from` says where the headline number lives: `detail` (the `metric`
names a detail key), `measurements` (a `cv` measurement; its keys per detector
in `GET /cv-detectors`) or `score` (the `llm` score). A field without `when`
is always present; `stable` marks what survives a `mean` aggregate (the first
member's value); `rebuilt` marks a key every aggregate rebuilds from all its
members, under every rule, and keeps under `mean` (every type's `unit`, the
llm `escalations` and a hits, label or value `answer`);
`nullable` marks a value that may be `null` (the llm `value` of a label
without a verdict, the text `fuzzy_threshold` outside `fuzzy` mode). The
llm `hint` and `confidence` carry `when` "the answer is the 1-10 rating
(options.answer unset or rating)", and `answer` "options.answer is hits or
label" — its keys are `GET /answer-types` → `result.answer`; `unit`'s are
`result.unit`.
`kind` is one of `number`, `integer`, `string`, `boolean`, `array`, `object`
(`analysis.result_specs.KINDS`, checked where a field is declared) — the
`detail` schemas in `classifier.schemas.json` are generated from these
declarations.
`aggregate_detail` describes the block every aggregated `detail` gains. See
[§ Result details](#result-details--the-same-shape-on-every-type).

`text.defaults.pattern` shows `<name>` because it defaults to the criterion's
name. `caps.pattern_max_chars` (500) is not a knob: it lives in
`common.documents.textmatch`, which enforces it for every caller;
`caps.hits_max` is `CLASSIFIER_HITS_CAP` (a hits `pass.min`) and the `name` cap
`CLASSIFIER_CRITERION_NAME_MAX_CHARS` (for `llm` criteria the name is the
prompt text, and every name is slugified into artifact file names, so it
bounds both). `cv.defaults.fallback` is `detector` only while DETECTOR_URL is set.
Each type's `defaults.aggregate` is for its default options (an `llm`
criterion's defaults change with its hint — the top-level `aggregate.defaults`
has the whole table).

The top-level `reference` block is `options.reference`
([§ References](#references)): its `options_schema`, `defaults`, `applies_to`,
`match` (the [matching order](#how-a-criterion-finds-its-examples--the-matching-order)
in one sentence: `options.reference.criterion`, else `key`, else `name`, and
a keyed criterion never falls back to its name), `guided` (a criterion is
guided only with `options.reference` — revision 4 of ZT-603 phase 4) and
`caps` (`max_per_request`, `max_per_criterion`). `llm` and `cv`
`options_schema` list `reference`; `text` and `detector` do not. Its
`defaults` are `{criterion, combine, boxes}`, the `boxes` four keys resolved
to this container's service defaults.
`shared_fields.key` describes the criterion's `key`; it is new in this build,
so its presence is how a caller tells the build matches by key.

The top-level **`box_loop`** block is the bounding-box loop's per-criterion
settings ([§ The box loop's options](#the-box-loops-options--per-criterion)):
`applies_to`; `options`, one line per path (`boxes.mode`,
`boxes.max_attempts`, `boxes.refine`, `boxes.verify_partial`,
`boxes.verify_min_span` in an `llm` criterion's `options.boxes` object;
`reference.boxes.ask` / `.refine` / `.verify` / `.text` in its
`options.reference.boxes`); `options_schema`
(`options.boxes`' JSON schema, `BoxOptions`); `precedence` the rule (the
criterion's value, else the service default); `service_defaults` THIS
container's defaults by path (`boxes.max_attempts`, `boxes.refine`,
`boxes.verify_partial`, `boxes.verify_min_span`, and `reference.boxes` `{ask,
refine, verify, text}` — the `CLASSIFIER_LLM_BBOX_*` /
`CLASSIFIER_REFERENCE_BOX_*` env vars, as resolved;
`boxes.mode` has no env default, so it is not there); `mode` —
`options.boxes.mode`: `values` (reasoned | fast), `default` (reasoned),
`fast_models` (where `fast` may run in THIS container: the available vision
entries with a `models.yaml` `fast` block, `Registry.box_fast_ids()`), and
one-sentence `fast` and `identity`; `fast_marks_max_tokens`
(`CLASSIFIER_LLM_BBOX_FAST_MARKS_MAX_TOKENS`); `marks_max` the service-wide
`CLASSIFIER_LLM_BBOX_MARKS_MAX`; and `score`. `box_loop.mode` is how a caller
tells the build takes the `options.boxes` object (deploy the classifier
first). `types.llm.defaults` reads `boxes: null` (the loop off).

The top-level **`mode`** block is `options.mode`
([§ Fast mode](#fast-mode--a-one-token-readout),
[§ Adaptive mode](#adaptive-mode--escalate-when-unsure)): its `values`, its
`default` (`reasoned`), `request_level: false` (per criterion only — a
request-level `mode` is a 400), `fast_models` — the ids `fast` (and
adaptive's readout) may run on in THIS container: the available entries with
a `models.yaml` `fast` block, in file order (those `GET /models` shows with
`supports.fast` and `available` both true) — `escalation` (`{id, available,
env, catalog}`: the entry adaptive escalates to in THIS container, the env
var that names it, and where its host is shown), `escalate_below`
(`{minimum, maximum, default, resolution}`: the threshold's bounds, the
default a `models.yaml` entry falls back to, and how it resolves), and
one-sentence `applies_to`, `fast`, `adaptive` and `identity`, and
`box_loop` — a pointer: the box loop has its own mode, `options.boxes.mode`,
and never follows `options.mode`. Its presence is how a caller tells the
build takes `options.mode`, and `mode.adaptive` that it takes `"adaptive"`
(deploy the classifier first).

The top-level **`answer`** block is `options.answer`
([§ Answers](#answers--optionsanswer)): `applies_to`, `defaults` (each
criterion type's answer type — what `null` means), `types` (the answer types
each criterion type takes, `config.ANSWER_TYPES_BY_CRITERION`), `kinds` (a
label's), `rules` (the aggregate rules each answer type takes), `catalog`
(`GET /answer-types`, where each type's schema, defaults, pass rule, readout
and aggregate rules are), `max_labels` (`CLASSIFIER_ANSWER_MAX_LABELS` on
THIS container — also `types.llm.caps.answer_labels`), `hits_max`
(`CLASSIFIER_HITS_CAP` — also `types.text.caps.hits_max`), `identity` and
`unit` (what `detail.unit` / `aggregate.units` report). `types.llm` and
`types.text` list `answer` in `options_schema` (nested unions on `type`, then
a label's `kind`) and, resolved, in `defaults`. The `aggregate` block's
`defaults` have the hits, label and text-rating rows,
`aggregate.label_answers` says how a label answer aggregates, and
`aggregate.rules` say what each rule does per answer type. Its presence is
how a caller tells the build takes `options.answer` (deploy the classifier
first); `answer.types.text` = `["hits", "rating"]` is the 3b build.

---

### `GET /hints`

Returns every `options.hint` value and the rubric the model is given for it
(`config.HINT_RUBRICS`, verbatim).

```bash
curl http://localhost:4001/v1/classifier/hints -H "Authorization: Bearer sk-1234"
```

```json
{
  "hints": {
    "quality":  {"heading": "...", "rubric": "...", "extra": ""},
    "presence": {"heading": "...", "rubric": "...", "extra": "...evidence-first instruction..."},
    "auto":     {"heading": "...", "rubric": "...", "extra": "..."}
  }
}
```

---

### `GET /answer-types`

Every `options.answer` type — `rating`, `hits`, `label` (with its kinds
`yesno`, `choice`, `levels`) — from the `@answer_spec` declarations in
`llm/answers.py` (one per type, `KindSpec` per label kind), with which
criterion types take each, THIS container's caps, what `detail.unit` and
`detail.answer` hold ([§ Answers](#answers--optionsanswer)). No errors.

```bash
curl http://localhost:4001/v1/classifier/answer-types -H "Authorization: Bearer sk-1234"
```

```json
{
  "criterion_types": {"llm": {"types": ["rating", "hits", "label", "value"], "default": "rating", "settable": true},
                      "text": {"types": ["hits", "rating"], "default": "hits", "settable": true},
                      "cv": {"types": ["rating"], "default": "rating", "settable": false},
                      "detector": {"types": ["rating"], "default": "rating", "settable": false}},
  "applies_to": "llm / text criteria; cv / detector are judged in a fixed rating (a 400); null = the criterion type's default (llm rating, text hits)",
  "caps": {"hits_max": 1000, "min_labels": 2, "max_labels": 200, "fast_max_labels": 900,
           "label_chars": 100, "means_chars": 500, "list_chars": 12000},
  "unit": "detail.unit is the unit the verdict was judged from: its point (…), its own distribution (…) and its bands (…). An aggregate level applies its rule … aggregate.units hands every member's unit up unchanged, nested level by level, so a result keeps every unit. …",
  "result": {"unit": {"rating": {"type": {"kind": "string", "…": "…"}, "point": {"…": "…"},
                                 "distribution": {"…": "…", "when": "a unit (an aggregate level reports its rule's result only)"},
                                 "bands": {"…": "…", "nullable": true, "when": "…"},
                                 "rule": {"…": "…", "when": "an aggregate level"},
                                 "units": {"…": "…", "when": "a level handed up to the next one (an entry of detail.aggregate.units)"}},
                      "hits": {"…": "…"}, "label": {"…": "…"},
                      "value": {"type": {"…": "…"}, "format": {"…": "…"},
                                "value": {"kind": "string_or_number", "…": "…", "nullable": true},
                                "found": {"…": "…"}, "…": "…"}},
             "answer": {"hits": {"type": {"…": "…"}, "count": {"…": "…"}, "censored": {"…": "…"}, "…": "…"},
                        "label": {"type": {"…": "…"}, "kind": {"…": "…"}, "label": {"…": "…"}, "…": "…"},
                        "value": {"type": {"…": "…"}, "format": {"…": "…"}, "value": {"…": "…"},
                                  "written": {"…": "…"}, "found": {"…": "…"}, "…": "…"}}},
  "types": {
    "rating": {"description": "A 1-10 score: an llm criterion's default (options.hint picks the rubric), a text criterion's closeness …",
               "answer_schema": {"title": "RatingAnswer", "…": "…"},
               "accepts": "a rating answer is {\"type\": \"rating\", \"pass\": {\"min\": 1-10, \"marginal_min\": 1-10}} — …",
               "pass_rule": "pass {min, marginal_min}: PASS from min, MARGINAL from marginal_min, FAIL under it (7 / 4 when unset; …",
               "defaults": {"pass": {"min": 7, "marginal_min": 4}},
               "rules": ["any", "worst", "all", "mean"],
               "aggregate": {"llm": {"by_hint": "by options.hint, as today — GET /criterion-types aggregate.defaults"},
                             "text": {"pages": "any", "documents": "any"}},
               "judging": {"pass": "…", "verdict": "the score's band under the criterion's pass block, compared exactly on the unrounded score",
                           "score": "…", "confidence": "…", "score_false": "…"},
               "readout": {"fast": "a digit 0-9 (score = digit + 1); its band probabilities under the criterion's pass block",
                           "reasoned": "…", "paths": {"digits": "…"}},
               "allows": {"hint": "quality | presence | auto (llm; unset = auto) — the one answer that takes one",
                          "boxes": "yes (llm) — the loop runs when the score reaches the criterion's pass.min",
                          "references": "yes, every mode (reasoned, fast, adaptive's readout and escalation): rating examples, …", "score_false": "yes — leaves the overall verdict; its own answer, verdict and unit are reported"},
               "signal_floor": "34 (three bands: the winning band holds at least a third); 50 with no MARGINAL band — …",
               "result": "detail.confidence (llm) and detail.unit"},
    "hits": {"description": "A count: a text criterion's default (its matches) and, on an llm criterion, how many of something the page shows",
             "defaults": {"pass": {"min": 1}}, "rules": ["any", "worst", "all", "mean", "sum"],
             "aggregate": {"llm": {"pages": "sum", "documents": "sum"}, "text": {"pages": "sum", "documents": "sum"}},
             "readout": {"fast": "…", "reasoned": "the scaffold {\"count\": <whole number>, \"confidence\": 0-100, \"reason\"} …",
                         "paths": {"digit": "…", "number": "…"}},
             "allows": {"hint": "no — hint picks a rating's 1-10 rubric, which this answer has none of; any hint (auto included) is a 400",
                        "boxes": "no — a count names no single feature", "…": "…"},
             "…": "…"},
    "label": {"description": "One label of a list, by kind: yesno, choice or levels (an llm criterion)",
              "defaults": {}, "rules": ["any", "worst", "all", "mean"],
              "aggregate": {"llm": {"judged": {"pages": "worst", "documents": "worst"},
                                    "unjudged": {"pages": "mean", "documents": "mean"}}},
              "readout": {"fast": "…", "reasoned": "…", "paths": {"letters": "…", "digits": "…", "codes": "…", "label_cap": "…"}},
              "…": "…",
              "kinds": {"yesno": {"description": "yes or no; yes_means / no_means …", "answer_schema": {"…": "…"},
                                  "accepts": "a label yesno answer is …", "pass_rule": "…",
                                  "defaults": {"pass": {"labels": ["yes"]}}, "readout": {"…": "…"}, "allows": {"…": "…"}},
                        "choice": {"…": "…"}, "levels": {"…": "…"}}},
    "value": {"description": "The value the criterion names, read off the page (an llm criterion; …) — PASS when found",
              "answer_schema": {"title": "ValueAnswer", "…": "…"},
              "accepts": "a value answer is {\"type\": \"value\", \"format\": \"text\" | \"number\" | \"date\"} — …",
              "pass_rule": "no pass block: PASS (score 10) when the value was found, FAIL (score 1) when it is not on the page; never MARGINAL",
              "defaults": {"format": "text"}, "rules": ["any", "worst", "all"],
              "aggregate": {"llm": {"pages": "any", "documents": "any"}},
              "readout": {"fast": "the value written out, greedy, posted once (at most 64 tokens), or an empty answer (the end token alone) when it is not on the page …",
                          "reasoned": "…", "paths": {"written": "…"}},
              "allows": {"hint": "no — hint picks a rating's 1-10 rubric, …", "boxes": "yes — the loop runs where the value was found …",
                         "references": "yes, every mode: examples of a value of the same format, captioned with the value read or 'not on the page'; …", "score_false": "…",
                         "debias": "no — a value has no list to reverse (a 400)"},
              "signal_floor": "none — the signal is the probability of the whole written answer, …",
              "result": "detail.answer and detail.unit"}
  }
}
```

| Key | What it is |
|---|---|
| `criterion_types` | Per criterion type: the answer types it takes (its default first), the default, and whether `options.answer` may be set (`config.ANSWER_TYPES_BY_CRITERION`) |
| `applies_to` | Which criteria take `options.answer` |
| `caps` | THIS container's limits: `hits_max` (`CLASSIFIER_HITS_CAP` — a hits `pass.min` / `up_to`), `min_labels`, `max_labels` (`CLASSIFIER_ANSWER_MAX_LABELS`), `fast_max_labels` (the most labels a fast / adaptive readout can number), `label_chars`, `means_chars`, `list_chars` |
| `unit` | What `detail.unit` / `aggregate.units` report (`config.UNIT_NOTE`; `GET /criterion-types` → `answer.unit` serves it too) |
| `result` | `unit` — `detail.unit`'s keys per answer type (`units.UNIT_DETAIL`); `answer` — `detail.answer`'s keys for `hits`, `label` and `value` (`llm.answers.HITS_DETAIL` / `LABEL_DETAIL` / `VALUE_DETAIL`), each key with its `kind` (`string_or_number` for a value's `value`: a string or a number by its format), `description`, `nullable` and `when` |
| `types.<type>` | One declaration each: `description`, `answer_schema` (its request model's JSON schema), `accepts` (the sentence every refusal of the type ends with — the same text), `pass_rule`, `defaults` (the resolved pass block when unset), `rules` (the aggregate rules it takes), `aggregate` (its default rules per criterion type — the same constants `GET /criterion-types` `aggregate.defaults` reads; rating on llm: `by_hint`), `judging` (`pass`, `verdict`, `score`, `confidence`, `score_false`), `readout` (`fast`, `reasoned`, and `paths`: rating `digits`; hits `digit` / `number`; label `letters` / `digits` / `codes` / `label_cap`), `allows` (`hint`, `boxes`, `references`, `score_false`, `debias` — yesno and choice in mode fast / adaptive only, two readouts), `signal_floor` (the lowest readout confidence the adaptive signal can be) and `result` (where the answer is in a unit's `detail`); `label` adds `kinds` — `yesno`, `choice`, `levels`, each with its own `description`, `answer_schema`, `accepts`, `pass_rule`, `defaults`, `readout` and `allows` |

---

### `GET /cv-detectors`

Returns every registered OpenCV detector: its name aliases, and the shape
of the `detail` it returns — the headline `metric`, every `measurements` key
with its unit and meaning, the `thresholds` and `parameters` keys, the
possible `state` values, and what its regions are. See
[§ Built-in `cv` detector names](#built-in-cv-detector-names) for how a
result uses them.

```bash
curl http://localhost:4001/v1/classifier/cv-detectors -H "Authorization: Bearer sk-1234"
```

```json
{
  "detectors": [
    {
      "function": "check_exposure",
      "names": ["exposure", "is exposed", "proper exposure"],
      "technique": "Mean pixel intensity",
      "metric": "mean_intensity",
      "measurements": {
        "mean_intensity": {"unit": "intensity",
                           "description": "Mean greyscale value of the page, 0 (black) to 255 (white)"}
      },
      "thresholds": {"normal_min": "below this mean the page is underexposed (FAIL)",
                     "normal_max": "above this mean the page is overexposed (FAIL)"},
      "parameters": [],
      "states": {"underexposed": "mean below normal_min",
                 "normal": "mean within normal_min..normal_max (PASS)",
                 "overexposed": "mean above normal_max"},
      "regions": null
    },
    {
      "function": "detect_water",
      "names": ["has pool", "has swimming pool", "has water"],
      "technique": "Blue/teal hue + flat-texture",
      "metric": "water_ratio",
      "measurements": {
        "water_ratio": {"unit": "ratio", "description": "Share of the page in blue blobs that passed the flat-texture test"},
        "rejected_textured_count": {"unit": "count", "description": "Candidates rejected as too textured — a blue car, a shirt"},
        "…": "…"
      },
      "thresholds": {"pass_above": "…", "marginal_from": "…"},
      "parameters": ["hsv_lower", "hsv_upper", "min_contour_area_px", "max_texture_variance"],
      "states": {},
      "regions": "polygons of the qualifying (flat) blobs"
    }
  ],
  "total_names": 20
}
```

| Field | Meaning |
|---|---|
| `metric` | The key a result's `detail.metric` / `detail.value` names — always one of `measurements` |
| `measurements` | Every key the detector's `detail.measurements` carries, each with a `unit` — `ratio` (0-1), `px` (working-image pixels), `count`, `variance` or `intensity` (0-255) — and a `description` |
| `thresholds` | Each `detail.thresholds` key and what it decides |
| `parameters` | The `detail.parameters` keys (config values the detector measured with) |
| `states` | Each possible `detail.state` value and its meaning; `{}` for a detector with no categorical outcome, whose results carry no `state` |
| `regions` | What the detector's regions are, or `null` for a whole-page measurement that never boxes anything |

The declarations live beside each detector (`cv.result.describes`), and a
test runs every detector and fails if its real output uses a key or state
its declaration does not list — so this endpoint describes exactly what
`POST /assess` returns.

---

### `GET /document-kinds`

What this container can accept and do right now: the five kinds (with
`image.formats` the image formats this container can decode, `pdf.pages`
saying every page is an item, and `svg.external_images` the live
[SVG fetch](#external-references-in-svg) setting), the `.doc`, `.svgz` and
video rejections, the accepted inputs, the four `text_match_modes`, the live
OCR status, the limits, and the regions block.

```json
{
  "kinds": [{"kind": "image", "extensions": [".jpg", ".jpeg", ".png", ".heic", ".heif", ".avif"],
             "content_types": ["image/jpeg", "image/png", "image/heic", "image/heif", "image/avif"],
             "pages": "1 — one item", "…": "…",
             "formats": ["jpeg", "png", "heic", "heif", "avif"]},
            {"kind": "pdf", "pages": "any — every page is one item; the request's total items are capped at CLASSIFIER_MAX_ITEMS (counted at submit, without rendering)", "…": "…"},
            {"kind": "svg", "extensions": [".svg"], "content_types": ["image/svg+xml"],
             "pages": "1 — one item", "has_page_images": true, "native_text": true, "…": "…",
             "external_images": {"fetch": false, "max_images": 10, "max_bytes": 5000000,
                                 "timeout_s": 10.0, "accepted": ["image/png", "image/jpeg"],
                                 "redirects": "not followed", "when": "…"}}, "…"],
  "unsupported": [{"kind": "doc", "…": "…"}, {"kind": "svgz", "…": "…"}, {"kind": "video", "…": "…"}],
  "inputs": {"json": ["base64", "url", "text"],
             "json_shape": "documents: [{type, data, filename?}, ...] — or document: {...} for one; not both",
             "multipart": ["file, repeatable", "text, repeatable"]},
  "text_match_modes": {"contains": "…", "exact": "…", "regex": "…", "fuzzy": "…"},
  "ocr": {"engine": "rapidocr", "available": true, "min_native_chars": 20,
          "modes": ["auto", "always", "never"], "default": "auto",
          "set_on": "each llm / text criterion's options.ocr",
          "text_layer_artifact": "text.p<item>.<key>.json per item and distinct setting; text.d<document>.<key>.json for a scope-document text search"},
  "limits": {"max_items": 20, "items": "every page of every document is one item; the cap is inclusive and counted at submit",
             "pdf_render_dpi": 150, "svg_max_render_pixels": 25000000,
             "max_concurrent_jobs": 4,
             "queue_limit": 32, "queue": "jobs waiting or running at once; past it POST /assess and POST /references answer 429 with a Retry-After (null: no limit)",
             "max_units_per_job": 6, "ocr_workers": 4,
             "models": "per model — GET /models (text_char_budget, max_images_per_prompt, max_concurrent, timeout_s)",
             "default_model": {"id": "muse-glimmer", "llm_text_char_budget": 60000,
                               "images_per_llm_prompt": 3, "max_concurrent": 6}},
  "regions": {
    "always_stored": true, "layers": ["png", "preview", "svg"],
    "layers_rendered": "on first fetch, then cached",
    "sources": ["cv", "ocr", "pdf-text", "detector", "llm"],
    "llm_boxes": {"set_on": "each llm criterion's options.boxes", "max_attempts": 3,
                  "verify_pass": 7, "min_area": 0.002, "max_area": 0.95,
                  "presence_gate": "the criterion's answer.pass.min (default 7): the loop locates when the scoring call's score reaches the criterion's PASS line",
                  "grid": 1000.0},
    "detector": {"configured": true, "url_host": "detector:8000", "…": "…"},
    "inline_max_per_criterion": 50, "artifact_dir": "/data/artifacts",
    "artifact_max_bytes_per_item": 50000000, "artifact_ttl_hours": 24, "sweep_interval_seconds": 600.0
  },
  "references": {
    "enabled": true, "images_per_llm_prompt": 3, "contrastive": true,
    "per_model": "GET /models supports.references / contrastive_references",
    "max_count": 500, "max_per_request": 10, "max_per_criterion": 3,
    "auto": true, "auto_pool_max": 20, "auto_min_confidence": 60,
    "applies_to": "llm criteria, and cv criteria answered by the llm fallback",
    "dir": "/data/references", "retention": "kept until DELETE /references/{id} — never swept"
  }
}
```

The text budget, images per prompt and model-call limit are per MODEL now:
`limits.default_model` and `references.enabled` / `images_per_llm_prompt` /
`contrastive` are the DEFAULT model's values, labelled as such — `GET /models`
has every model's. `references.enabled` is false when that model takes one
image per prompt; `contrastive` (a PASS and a FAIL example in one call) needs
3.

`ocr.available` loads the engine to answer honestly — `false` when
`CLASSIFIER_OCR_ENGINE=none` **and** when the engine failed to load.

`limits.queue_limit` is `CLASSIFIER_QUEUE_LIMIT` — `null` when it is 0 (no
limit; the example shows 32, the value recommended for the box). See
[§ Concurrency and durability](#concurrency-and-durability) for what it counts.

---

### `POST /assess`

Submit an assessment job. **Returns** `202 Accepted` —
`{"job_id": "abc123", "phase": "pending"}`; poll `GET /jobs/{job_id}`.
The request is in [§ Request](#request) and the result in
[§ Result shape](#result-shape).

**Multipart:**

```bash
curl http://localhost:4001/v1/classifier/assess \
  -H "Authorization: Bearer sk-1234" \
  -F "file=@notice.pdf" \
  -F "file=@site_photo.jpg" \
  -F 'criteria=[
    {"name":"Notice to Owner", "type":"text","weight":4.0,"options":{"match":"fuzzy"}},
    {"name":"case number",     "type":"text","weight":2.0,"options":{"match":"regex","pattern":"CASE-\\d{5}"}},
    {"name":"signature is present","type":"llm","weight":3.0,"depends_on":"Notice to Owner",
     "options":{"hint":"presence","boxes":true}},
    {"name":"sharpness","type":"cv"}
  ]'
# → {"job_id": "abc123", "phase": "pending"}
```

**JSON, the same request:**

```bash
curl http://localhost:4001/v1/classifier/assess \
  -H "Authorization: Bearer sk-1234" -H "Content-Type: application/json" \
  -d '{"documents": [{"type": "url", "data": "https://example.com/notice.pdf"},
                     {"type": "url", "data": "https://example.com/site_photo.jpg"}],
       "criteria": [{"name": "Notice to Owner", "type": "text", "options": {"match": "fuzzy"}}]}'
```

**One document:** `{"document": {"type": "url", "data": "…"}, "criteria": […]}`
still works — it is a one-item `documents` list.

**Inline text:** `{"type": "text", "data": "…"}` in `documents`, or `-F
"text=…"` (repeatable) alongside or instead of file parts.

**With references:** `"references": ["r1a2b3c4d5e6f"]` (or `-F
'references=["r1a2b3c4d5e6f"]'`) — each criterion they should guide needs
`options.reference` (`true` or `{}`); with none it is a 400; omit `criteria` to
inherit the references' own (each one the model answers gets `options.reference: {}`);
`"references": {"auto": true, "tags": ["houses"]}` lets the service pick
per page. See [§ References](#references).

**Fast criteria:** `{"name": "…", "options": {"model": "qwen3.8-solo",
"mode": "fast"}}` answers that criterion by a one-token readout, reasoning
off — per criterion, on a model with `supports.fast`. See
[§ Fast mode](#fast-mode--a-one-token-readout).

**Check first:** [`POST /assess/validate`](#post-assessvalidate) runs every
check below that needs no document — the same code, the same 400s — without
a job.

**Errors** — all at submit, nothing queued: **400** for every rule in
[§ Validation](#criterioninput), an empty file or `text` field, invalid
base64, a blocked URL, a body that is not a JSON object, both or neither of
`document` / `documents`, no `file` / `text` part at all, `criteria` sent
twice, an unknown form field, an unsupported kind (naming the document),
more than `CLASSIFIER_MAX_ITEMS` items ([§ Items and the cap](#items-and-the-cap)),
and every reference rule ([§ References — Refusals](#refusals-at-submit));
**409** when a listed reference is not ready;
**415** for
a Content-Type that is neither JSON nor multipart; **429** + `Retry-After`
when `CLASSIFIER_QUEUE_LIMIT` jobs are already waiting or running — checked
FIRST, before the body is read (so a malformed request gets its 400 only on
the retry), and again at registration; no job is created, so wait
`Retry-After` seconds and resubmit
([§ Concurrency and durability](#concurrency-and-durability));
**502** when a document URL
cannot be fetched; **500** if the payload could not be persisted. A page image
under `CLASSIFIER_MIN_IMAGE_WIDTH` × `CLASSIFIER_MIN_IMAGE_HEIGHT` (32 × 32 px)
fails the JOB with "Image too small". It is a thumbnail-catcher only — OCR
upscales small pages itself, the vision model takes any size, and the
working-image step only shrinks. It was a hard-coded 100 × 100, which refused a
crop of one text line submitted as its own document (what `regions_report.py
--pipeline utility-bill` does in stage 3).

---

### `POST /assess/validate`

Check a request exactly as `POST /assess` checks it at submit — without its
documents and without a job. It is the dry run a caller makes when it SAVES its
criteria (the Operations Assistant's criteria editor): the classifier's own
verdict on them, so the caller never copies a rule (the fast / adaptive label
readout's letter, digit and code collisions, a hits answer's prefill need, a
reference's fit rule, what each model can do …). It analyses nothing.
**Returns** `200` with what `/assess` would run.

**Request** — `POST /assess`'s JSON body without its documents
(`api.schemas.AssessValidateRequest`): `criteria`, `references`, `model`, each
exactly as [§ Request](#request) describes it — `criteria` omitted means the
four default quality criteria, or with explicit `references` the references'
own ([inherited](#inheritance-auto-and-optionsreference)), as on `/assess`. A
`documents` or `document` key is an unknown key (*Invalid request: documents:
Extra inputs are not permitted*). JSON only: any other Content-Type is a
**415** (*Unsupported Content-Type 'multipart/form-data; …': POST
/assess/validate takes application/json only — /assess's JSON body without its
documents*); none at all is read as JSON, as on `/assess`.

```bash
curl http://localhost:4001/v1/classifier/assess/validate \
  -H "Authorization: Bearer sk-1234" -H "Content-Type: application/json" \
  -d '{"model": "qwen3.8-solo",
       "criteria": [
         {"name": "This document is an electric utility bill",
          "options": {"mode": "fast", "answer": {"type": "label", "kind": "yesno"}}},
         {"name": "How many meters are listed?",
          "options": {"mode": "fast", "answer": {"type": "hits", "up_to": 9}}},
         {"name": "Net 30", "type": "text"}]}'
```

**What it checks** — every submit check that needs no document, through the
same code as `/assess` and in the same order (`api/assess.py`: `_json_object`,
`_validate` — whose rules are `api.schemas.CriteriaRequest`'s, the one base
`AssessRequest` and `AssessValidateRequest` share — `_resolve`,
`_check_detector`):

* the request — a request-level `mode`, the job `model`, the `criteria` list
  (unique names, `depends_on` targets with a verdict, no cycles), every
  criterion's options and caps ([§ `CriterionInput`](#criterioninput),
  [§ Answers](#answers--optionsanswer)), text patterns, and the static
  reference rules (`options.reference` without `references`, `references`
  that guide no criterion, the ids' shape);
* the model rules on each criterion's EFFECTIVE model (`options.model`, else
  `model`, else the registry default): vision for `boxes` and references, a
  `fast` block for `fast` / `adaptive` and for `boxes.mode: "fast"`, the label
  readout scheme and the hits path on that model (`llm.answers.readout_scheme`
  / `hits_scheme`), an available escalation model for `adaptive` (one that
  carries an example when the criterion is guided);
* the references, against the store — an unknown id (400), one not ready
  (409), inherited criteria merged and re-validated, an explicit
  `options.reference.criterion` that no listed reference has or that names one
  that does not fit (400), the per-criterion example cap, the `auto` pool;
* the detector rule — a `detector` criterion, or a `cv` name falling back to
  the detector, while `DETECTOR_URL` is unset.

**What it does NOT check** — anything that needs the documents: the item cap
(`CLASSIFIER_MAX_ITEMS`), each document's kind and page count (an unsupported
kind), a URL fetch (the SSRF guard, a 502), SVG `<image>` links, and a
text-only model (or an adaptive criterion's text-only escalation model) on a
photo with no OCR. A 200 says the criteria, references and models are
accepted; `/assess` may still refuse a given document.

**Cost** — no job, no payload and no queue slot: it never asks the queue
(`check_room` / `admit`), so a full queue does not refuse it (never a 429) and
it never counts toward `CLASSIFIER_QUEUE_LIMIT`; no model call; no network. It
reads the RUNNING container's registry (the deployed `models.yaml`, what
`GET /models` reports) and the reference store (each listed id; `auto` lists
the ready references).

**Returns** `200`:

```json
{
  "model": "qwen3.8-solo",
  "criteria": [
    {"name": "This document is an electric utility bill", "model": "qwen3.8-solo",
     "options_used": {"boxes": null, "ocr": "auto", "aggregate": {"pages": "worst", "documents": "worst"},
                      "mode": "fast",
                      "answer": {"type": "label", "kind": "yesno", "yes_means": null, "no_means": null,
                                 "pass": {"labels": ["yes"]}, "debias": false}},
     "readout": {"kind": "letters", "symbols": ["A", "B"]}},
    {"name": "How many meters are listed?", "model": "qwen3.8-solo",
     "options_used": {"boxes": null, "ocr": "auto", "aggregate": {"pages": "sum", "documents": "sum"},
                      "mode": "fast", "answer": {"type": "hits", "pass": {"min": 1}, "up_to": 9}},
     "readout": {"kind": "number", "cap": 9, "need": 9}},
    {"name": "Net 30", "model": null,
     "options_used": {"pattern": "Net 30", "match": "contains", "case_sensitive": false,
                      "fuzzy_threshold": 0.85, "ocr": "auto", "scope": "page",
                      "aggregate": {"pages": "sum", "documents": "sum"},
                      "answer": {"type": "hits", "pass": {"min": 1}, "up_to": null}},
     "readout": null}
  ],
  "references": null
}
```

* `model` — the request's effective model: its `model`, else the registry
  default (the job result's `request.model`).
* `criteria[]` — every criterion `/assess` would run, in order (the inherited
  ones when `criteria` was omitted): its `name`; `model`, its effective model —
  null when no model answers it (`text`, `detector`, a `cv` name an OpenCV
  detector answers); `options_used`, exactly what the job's result echoes for it
  (`per_criterion_scores[<name>].options_used`: every default filled in, the
  answer resolved); and `readout`, how a `fast` / `adaptive` criterion reads its
  answer on that model — the scheme the run computes with the same functions —
  null for a reasoned criterion (a fast BOX loop included: it is not the
  scoring's readout) and for one no model answers:

| Answer | `readout` | |
|---|---|---|
| rating | `{"kind": "digits", "symbols": ["0", …, "9"]}` | score = digit + 1 |
| label | `{"kind": "letters", "symbols": ["A", "B", …]}` | one symbol per label, in label order — the entry's `fast.alphabet` |
| label, one of them a readout letter (`"A"`) | `{"kind": "digits", "symbols": ["0", "1", …]}` | at most 10 labels |
| label, more than the entry's `label_cap` | `{"kind": "codes", "symbols": ["10", …, "69"], "code_lo": 10, "code_hi": 69}` | 2-3 digit codes |
| hits, an entry without `fast.prefill` | `{"kind": "digit", "cap": 9, "need": 9}` | one digit, 9 = "9 or more" (`up_to` 9 or less) |
| hits, an entry with `fast.prefill` | `{"kind": "number", "cap": 9, "need": 9}` | the number written out; `cap` / `need` = the `up_to`, null = every count exactly |
| value | `{"kind": "written", "max_tokens": 64}` | written out, greedy (`VALUE_FAST_MAX_TOKENS`) |

* `references` — null without `references`; else the plan as the job's result
  `references` block shows it at submit (`analysis.references.JobReferences.summary`):
  `mode` (`explicit` | `auto`), `requested`, `pool` (auto: the ready references
  a page's selection may pick from; null for ids), `pool_truncated`,
  `inherited`, and `criteria` — per criterion with `options.reference`:
  `{matched, matched_by, combine, examples: [{reference_id, criterion, polarity,
  expected}], skipped: [{reference_id, criterion, why}]}`, the examples it would
  be shown — each one's `polarity` and `expected` re-judged under THIS
  criterion's pass block, as the model sees them (a stored 9 under `pass.min`
  10 is MARGINAL; a stored yes under `pass.labels ["no"]` FAIL) — and the
  matched ones that do not fit it, each with why. Under
  `auto` every `examples` is empty: each page's selection picks them at run
  time. What the run adds is not here: `resolved`, `selection`, `calls`,
  `selection_calls`.

**Errors** — byte for byte what `POST /assess` answers for the same criteria,
references and model (`unit-tests/classifier/test_assess_validate.py` holds
the two routes to it over every 400 the tests list): **400**
`{"detail": "Invalid request: …"}` — ONE message, the first rule refused — for
every request rule, and the reference store's 400s (*unknown reference id(s):
[…]*, *criterion 'q': options.reference.criterion …*, an inheritance
conflict, an inherited criterion today's rules refuse, an inherited request
they refuse (*the criteria inherited from the references are not a valid
request: …; send `criteria` explicitly to choose …*), the per-criterion cap,
*references "auto" … needs `criteria`*);
**409** a listed reference not ready (*reference(s) not ready: r… is pending —
poll GET /references/{id} until ready*); and its own: **400** for a body that
is not JSON (*Request body is not valid JSON: …*, `/assess`'s sentence) or not
a JSON object, **415** for a Content-Type that is not JSON. Never a 429, a 502
or a 500.

**At save time** (the Operations Assistant): send the criteria with the
`model` and `references` the saved request will use, and save them only on a
200; show a 400's `detail` as it is (it names the criterion, the rule and the
fix); a 409 means a listed reference is still being built (poll
`GET /references/{id}`). `readout` and `options_used` are what will run: a fast
criterion's `readout` says which symbols its labels get on that model — a label
set the readout cannot name is the 400 here, never a unit error later. Check
again when `models.yaml`, `CLASSIFIER_ESCALATION_MODEL` or a listed reference
changes: the answer is the running container's. Called through LiteLLM's
`/v1/classifier` pass-through (`auth: true`), like every route; the classifier
checks no token.

---

### `POST /references`

Save a worked example. **Returns** `202 Accepted` —
`{"reference_id": "r1a2b3c4d5e6f", "status": "pending", "job_id": "abc123"}`.
The body, the creation job and every refusal are in
[§ References](#references). Like `POST /assess`, a full queue
(`CLASSIFIER_QUEUE_LIMIT`) is a **429** + `Retry-After` before the body is
read, and nothing is created — no reference, no job
([§ Concurrency and durability](#concurrency-and-durability)).

```bash
curl http://localhost:4001/v1/classifier/references \
  -H "Authorization: Bearer sk-1234" \
  -F "file=@house.jpg" \
  -F 'criteria=[{"name":"has a house","type":"llm","options":{"hint":"presence"}}]' \
  -F 'regions={"has a house":[{"box":[120,80,940,700]}]}' \
  -F "title=Brick house, front" -F "tags=houses" -F "tags=exterior"
```

From a reviewed job: `{"from_job": "abc123", "from_job_item": 0}` (JSON). There
is no answer key on POST (a `breakdown` field is a 400): the creation job's
answer is the expected one, and
[`PATCH`](#patch-referencesreference_id) `answers` replaces it.

---

### `GET /references`

Summaries, newest first: `{"references": [...], "total", "limit", "offset"}`.
Each summary is `reference_id`, `status`, `title`, `description`,
`description_source` (`caller` | `model` | null), `tags`, `job_id`, `source`
(`{kind: document | from_job, job_id, item}`), `error`, `created_at`,
`updated_at`, and `criteria` — `[{name, key, type, guides, usable, answer,
verdict, score, region_source}]` (`key` null when unset; `answer` the expected
answer in its type's own fields — a rating's score, a hits count, a label, a
value — or null without one) — never the full record.

| Param | Effect |
|---|---|
| `status` | `pending` \| `ready` \| `failed` (anything else is a 400) |
| `tag` | Only references with this tag (case-insensitive) |
| `limit` / `offset` | Paging; `limit` 1–200, default 50 |

---

### `GET /references/{reference_id}`

The summary plus `record` — the per-criterion record, schema 2 ([§ The
record](#the-record): `input` — the criterion as validated and stored, its
`key` included; `slug`, `guides`, `composite`, `regions` in page pixels,
`region_source`, `expected` — the answer key `{answer, verdict, score, reason,
reason_source, source}` or null —, `observed` — the page's whole result, never
edited —, `usable`), the page (`kind`, `filename`, `page`, `geometry`,
`working`), `source`, the creation `job_id` and `warnings` — and `files`:
`[{name, bytes, content_type, url}]`. `record` is null until the reference is
ready. **404** for an unknown or malformed id.

---

### `GET /references/{reference_id}/files/{name}`

One file: `page.jpg`, `working.jpg`, `c.<slug>.jpg`, `regions.json` or
`record.json`. The name is checked against that grammar BEFORE the disk is
touched — anything else (`manifest.json`, `p0.base.jpg`, a dotted or
traversal name) is a **400**. **404** for an unknown reference or a file that
is not there (every file is written when the reference becomes ready).

---

### `PATCH /references/{reference_id}`

`{"title"?, "description"?, "tags"?, "criteria_keys"?, "answers"?, "regions"?,
"region_units"?}` — the editable fields; an explicit `null` clears a title or
description (a set description becomes `description_source: "caller"`).
Returns the full reference. The last four edit a **ready** reference's record
(a 409 on a pending or failed one); everything is checked before anything is
written, then ONE row update, then the files (the composites, `record.json`,
`regions.json`) — a refused patch writes nothing. The criteria themselves and
the page are fixed; `observed` is never edited.

`criteria_keys` is `{criterion name: key | null}`: it sets (stripped, 1–200
characters) or clears (`null`) each named criterion's `key` — the label keyed
`/assess` criteria find it by
([§ matching order](#how-a-criterion-finds-its-examples--the-matching-order)).
Only `record.criteria[name].input.key` moves (and `record.json` with it); the
answers, regions, composites and page stay byte-identical.

`answers` is `{criterion name: {<its answer field>, "reason"?} | null}` — each
named criterion's new expected answer (the answer key), in the ONE field its
answer type takes, validated against the REFERENCE criterion's own answer:

| Its answer | Send | Validated | Stored `expected.answer` |
|---|---|---|---|
| rating | `{"score": 8}` | 1–10, a decimal allowed (stored on its verdict's side of each line) | `{"type": "rating", "score": 8}` |
| hits | `{"count": 18}` | an integer 0–`CLASSIFIER_HITS_CAP` | `{"type": "hits", "count": 18, "censored": false}` |
| label (yesno / choice / levels) | `{"label": "Utility bill", "reason": "PG&E statement"}` | one of its labels, compared as the answer compares them (`label_key`: case, spacing, brackets and quotes ignored) | `{"type": "label", "kind": "choice", "label": "utility bill"}` — in the criterion's own spelling |
| value | `{"value": "12,345"}` / `{"value": null}` | its format's parser (the one a value answer uses): text kept, number a plain number (`1,200` → 1200), date `YYYY-MM-DD`; `null` = not on the page | `{"type": "value", "format": "number", "value": 12345, "found": true}` |

The verdict and score are DERIVED under the reference criterion's own pass
block, exactly as its evaluator judges (a rating's bands; a hits count against
`pass.min`; a label PASS iff it is a pass label — none for a choice / levels
without `pass.labels`; a value PASS when found); a `verdict` key is a 400.
`reason` (≤ 1000 characters) is optional — it becomes the example's caption;
without it the caption has no "why". The entry becomes `source: "caller"`
(`reason_source: "caller"` with a reason, else null), and `usable` is
recomputed. `null` instead of the object clears the expected answer: the
criterion is then no example (`usable: false`).

```json
{"answers": {"has a house": {"score": 4, "reason": "only a shed"},
             "panel count": {"count": 18},
             "document kind": {"label": "Utility bill"},
             "account number": {"value": "0042-1777-3"},
             "meter reading": {"value": null},
             "a roof": null}}
```

`regions` is `{criterion name: [{"box": …} | {"polygon": …}] | []}` in
`region_units` (`px`, the default — ORIGINAL page pixels — or `grid`, 0–1000;
`region_units` only with `regions`): each named criterion's new outline, as
on POST (`[]` = the whole page). Its `region_source` becomes `caller`
(`whole_page` for `[]`), the regions are drawn with the `manual` stroke, its
composite is drawn again from the stored `working.jpg` and `regions.json` is
rewritten. A job already queued keeps the expected answers its submit resolved,
but reads a composite when it runs — so it may be shown the new one.

```json
{"regions": {"has a house": [{"box": [100, 100, 500, 500]}]}, "region_units": "grid"}
```

**400** for an empty body, any other key (*… the editable fields are title,
description, tags, criteria_keys, answers, regions (with region_units); the
criteria and the page are fixed: a new question is a new reference*), an empty
or `null` `criteria_keys` / `answers` / `regions`, `region_units` without
`regions`, a blank or over-long key, a name that is not one of the reference's
criteria (the known ones listed), keys that would no longer be unique within
the reference (case-insensitive — the two criteria named; swapping two keys in
one patch is fine); an answer with no answer field or two, a `verdict`, an
unknown key, another type's field (*criterion 'X' answers a rating, which takes
{"score": 1-10 (a decimal allowed), "reason"?}; got 'count'*), a score outside
1–10, a count outside 0–`CLASSIFIER_HITS_CAP` or not an integer, a label it
does not have (its labels listed), a value that does not parse as its format,
an empty or over-long reason; a malformed region, one outside the page or grid
coordinates past 1000. **409** for `criteria_keys` / `answers` / `regions` on a
reference that is not `ready` (a pending one has no criteria yet), one whose
stored criterion no longer validates on this container, or (`regions`) whose
`working.jpg` is missing or unreadable. **404** for an unknown id. Through
LiteLLM this needs `PATCH` in the `/v1/classifier` pass-through's `methods`
(`ai/litellm/litellm_config.yaml`).

---

### `DELETE /references/{reference_id}`

Delete the row and its directory. **204**; **404** when unknown; **409** while
a queued or running job reads it — its own creation job while it is
`pending`, or an `/assess` listing it (`metadata.references`, which holds the
explicit ids or the `auto` pool) — naming the jobs.

| Param | Effect |
|---|---|
| `force=true` | Delete anyway; the jobs that read it fail their guided units on the missing reference |

---

### `GET /jobs/{job_id}/artifacts`

The manifest: `files[]` (what is on disk now — name, bytes, content type,
url, and the [labels](#file-labels) `kind`, `format`, `item`, `document`,
`criteria`), `items` (item n → `{document, page, filename}`), the criterion
map (`slug`, `count`, `sources`, `text_layers`), `page_geometry`, `options`
(which layers can be rendered, and `byte_cap`: `per_item` × `items` =
`total`), `dropped`, `notes`, `total_bytes`, `expires_at`, `zip_url`.

| Param | Effect |
|---|---|
| `criterion=<slug>` (repeatable) | Scope to those criteria (the union): `files`, `criteria`, `items` cut down, plus `layers` and `filter` — see [§ One criterion's files](#one-criterions-files--criterion-on-the-manifest-and-the-zip) |

```bash
curl http://localhost:8005/jobs/abc123/artifacts | jq '[.files[] | {name, kind, item, criteria}]'
curl "http://localhost:8005/jobs/abc123/artifacts?criterion=net-30-66a1" | jq '{filter, items, layers}'
```

**404** when the job is unknown or has not written its directory yet (still
queued, running, or failed before it got that far). **410** when its result
says it *did* have artifacts but the directory is gone — swept past the TTL,
or explicitly deleted. **400** for an unknown slug.

---

### `GET /jobs/{job_id}/artifacts/{name}`

Stream one file with its content type (`application/json`, `image/svg+xml`,
`image/png`, `image/jpeg`, `text/plain; charset=utf-8`). `name` is validated
against a strict pattern — no path traversal, no listing the volume.

* A file on disk is streamed as-is.
* A **layer not rendered yet** — `p{n}.svg`, `p{n}.layer.png`,
  `p{n}.preview.jpg`, or `p{n}.<slug>.<suffix>` for one criterion, n the item
  — is rendered from `regions.json` now and cached into the directory.
* `text.p{n}.<key>.txt` / `text.d{i}.<key>.txt` returns the matching
  `.json`'s `text` as plain text.
* With any filter, `regions.json` or a combined `p{n}.*` layer is re-rendered
  for that subset by the same renderer:

| Param | Effect |
|---|---|
| `criterion=<slug>` (repeatable) | Only that criterion's / those criteria's regions |
| `source=cv,ocr,pdf-text,llm,detector` | Only regions from those sources |
| `attempt=<n>` | LLM criteria only: the box from [enforcement-loop](#the-llm-enforcement-loop) attempt *n*, accepted or not |
| `accepted=true` \| `false` | LLM criteria only. `true` — the default whenever no `attempt` is given — keeps the accepted attempt; `false` keeps the rejected ones |

```bash
curl http://localhost:8005/jobs/abc123/artifacts/p0.svg -o p0.svg                       # rendered now
curl http://localhost:8005/jobs/abc123/artifacts/p1.preview.jpg -o p1.jpg               # item 1
curl "http://localhost:8005/jobs/abc123/artifacts/p0.svg?criterion=has-water-4b21" -o w.svg
curl "http://localhost:8005/jobs/abc123/artifacts/regions.json?criterion=has-water-4b21" | jq .
curl http://localhost:8005/jobs/abc123/artifacts/text.p0.auto.json | jq '{item, source, chars}'
curl http://localhost:8005/jobs/abc123/artifacts/text.p0.auto.txt
curl http://localhost:8005/jobs/abc123/artifacts/text.d0.auto.txt                       # scope: document
```

Only the plain single-criterion view is cached (as `p{n}.<slug>.<suffix>`) — a
source or attempt filter is a different subset, and caching it under that
name would serve it back to the next caller who asked for the plain one.

Errors: **400** for an unsafe name, an unknown slug, or a filter on a file
that is not `regions.json` / a combined layer; **404** for an unknown or
unfinished job, a missing file that is not a layer, a layer on an item with
no page image (or no such item), or a preview whose base image the byte cap
dropped; **410** when
the directory was swept or deleted.

---

### `GET /jobs/{job_id}/artifacts.zip`

Every file currently in the directory as one zip, built on the fly and
streamed, each entry `<job_id>/<name>`. Layers that were never fetched are
not in it — fetch them first.

| Param | Effect |
|---|---|
| `criterion=<slug>` (repeatable) | Only what belongs to those criteria: a reduced `regions.json` and the scoped `manifest.json` (both generated for the zip), their text layers, the base images of the items they have regions on, and each criterion's `p{n}.<slug>.*` layers there in all three formats, rendered and cached first when needed — see [§ One criterion's files](#one-criterions-files--criterion-on-the-manifest-and-the-zip) |

```bash
curl http://localhost:8005/jobs/abc123/artifacts.zip -o layers.zip && unzip -l layers.zip
curl "http://localhost:8005/jobs/abc123/artifacts.zip?criterion=net-30-66a1" -o net30.zip
```

**404** / **410** as for the manifest; **400** for an unknown slug.

---

### `DELETE /jobs/{job_id}/artifacts`

Remove the artifact directory but keep the job row and its result — the inline
regions survive. Returns **204**; **404** when the job is unknown or has no
directory. Afterwards the other artifact endpoints answer **410**.

---

### `GET /jobs/{job_id}/usage`

Every model request the job made, in the order they were made, with the
totals, per kind / outcome / criterion / model ([§ Model usage](#model-usage)
has what each field means).

```bash
curl http://localhost:8005/jobs/abc123/usage | jq '{totals, by_kind}'
curl http://localhost:8005/jobs/abc123/usage | jq '.calls[] | {label, criterion, item, seconds, prompt_tokens, completion_tokens}'
```

```json
{
  "job_id": "abc123",
  "job_present": true,
  "job_type": "assess",
  "totals": {"calls": 4, "errors": 0, "seconds": 38.412, "prompt_tokens": 9120,
             "cached_tokens": null, "completion_tokens": 1870, "reasoning_tokens": 1610,
             "total_tokens": 10990, "models": ["muse-glimmer"],
             "first_call_at": "2026-07-30T15:00:01.204311+00:00",
             "last_call_at": "2026-07-30T15:00:06.880102+00:00"},
  "by_kind": {"ask": {"calls": 1, "…": "…"}, "score": {"calls": 2, "…": "…"},
              "verify": {"calls": 1, "…": "…"}},
  "by_outcome": {"ok": {"calls": 4, "…": "…"}},
  "by_criterion": [{"criterion": "has a house", "calls": 3, "errors": 0, "seconds": 29.1, "…": "…"},
                   {"criterion": "has a roof", "calls": 1, "…": "…"}],
  "by_model": [{"model": "muse-glimmer", "calls": 4, "errors": 0, "…": "…"}],
  "calls": [
    {"id": 812, "job_id": "abc123", "job_type": "assess", "request_id": "req-xyz",
     "started_at": "2026-07-30T15:00:01.204311+00:00", "label": "score/has a house",
     "kind": "score", "criterion": "has a house", "item": 0, "document": 0, "attempt": 1,
     "model_id": "muse-glimmer",
     "model_requested": "muse-glimmer", "model_reported": "muse-glimmer",
     "api_url": "http://muse-glimmer:8000/v1/chat/completions", "max_tokens": 8192,
     "outcome": "ok", "http_status": null, "error": null, "finish_reason": "stop",
     "seconds": 14.87, "prompt_tokens": 2310, "cached_tokens": null,
     "completion_tokens": 512, "reasoning_tokens": 455, "total_tokens": 2822,
     "usage": {"prompt_tokens": 2310, "completion_tokens": 512, "total_tokens": 2822,
               "completion_tokens_details": {"reasoning_tokens": 455}}},
    {"…": "…"}
  ]
}
```

Every block in `by_kind`, `by_outcome`, `by_criterion` and `by_model` has the
same keys as `totals` (without `models` / `first_call_at` / `last_call_at`).
`by_criterion` is a list because the calls that belong to no criterion — the
per-item selection, a reference's description — are grouped under
`"criterion": null`; `by_model` (by registry id, `model_id`) is a list for the
same reason — rows written before the model registry have no id. `result.usage` on the job is `totals` plus `usage_url`.

**200** for a job that has not called the model (yet, or at all) — zero
`calls`. **200 with `job_present: false`** once the job has expired: the
usage rows outlive it. **404** only when there is neither a job row nor any
usage row — an unknown id, or a job removed with `DELETE /jobs/{job_id}`.

---

### `GET /usage`

Model usage across jobs: the totals (plus `jobs`, the distinct jobs counted),
by call kind, by model, and by UTC day. Includes the calls of jobs that have since
expired.

| Param | Effect |
|---|---|
| `since` | Inclusive lower bound on a call's `started_at` — an ISO date (`2026-10-01`, its midnight UTC) or datetime (`2026-10-01T08:00:00Z`; no offset means UTC) |
| `until` | Exclusive upper bound, same forms — `since=2026-10-01&until=2026-10-02` is one UTC day |
| `job_type` | Only calls made by jobs of this type: `assess` \| `reference` |
| `model` | Only calls addressed to this registry id (`GET /models`). Not checked against the registry — a model removed from `models.yaml` still has its rows |

```bash
curl "http://localhost:8005/usage?since=2026-10-01&job_type=assess" | jq '{totals, by_day}'
```

```json
{
  "filter": {"since": "2026-10-01T00:00:00.000000+00:00", "until": null, "job_type": "assess",
             "model": null},
  "totals": {"calls": 1240, "errors": 3, "seconds": 9841.2, "prompt_tokens": 2810400,
             "cached_tokens": null, "completion_tokens": 561200, "reasoning_tokens": 488100,
             "total_tokens": 3371600, "models": ["muse-glimmer"], "jobs": 212},
  "by_kind": {"score": {"calls": 880, "…": "…"}, "ask": {"…": "…"}, "…": "…"},
  "by_model": [{"model": "muse-glimmer", "calls": 1240, "…": "…"}],
  "by_day": [{"day": "2026-10-01", "calls": 190, "…": "…"}, {"day": "2026-10-02", "…": "…"}]
}
```

**400** for a `since` / `until` that is not an ISO date or datetime, or a
`since` that is not before `until`.

---

### `GET /jobs/{job_id}`

Poll for the status and result of a submitted job — once, or **long-polled**
with `wait`.

| Param | Effect |
|---|---|
| `wait` | Seconds to hold the request until the job's `phase` is `completed`, `failed` or `cancelled` (default `0` — answer at once). A finite number ≥ 0; above **60** it is clamped to 60, not refused (`-1`, `nan`, `inf` are a **422**) |

```bash
curl http://localhost:4001/v1/classifier/jobs/abc123 -H "Authorization: Bearer sk-1234"

# Long-poll: answers the moment the job ends, or after 30 s with it still running
curl "http://localhost:4001/v1/classifier/jobs/abc123?wait=30" -H "Authorization: Bearer sk-1234"
```

**The long-poll.** With `wait`, the service re-reads the job row every 0.5 s
(a primary-key read in classifier-db, holding no connection between reads)
until its phase is terminal or the wait is used up, then answers exactly as
without it — the same body, the same 200; read `phase` to know which. A job
deleted mid-wait is a **404**; a client that hangs up ends the wait. Why it
exists: through LiteLLM's `/v1/classifier` pass-through every poll is one
logged, metered request (LiteLLM Enterprise counts successful gateway
requests), and a client polling every second or two made ~20 per job — 94%
of all successful gateway calls in October 2026. Long-polled, a job costs one
or two. The 60 s cap (`JOB_WAIT_MAX_S` in `config.py`, a constant, not an env
var) sits under the tightest timeout in front of the service: Cloudflare's
~100 s origin response limit (a `524`) on `api.zeoenergy.com`; the edge's
`listen classifier` and LiteLLM's pass-through both allow 600 s. A held
request shows up as a slow `GET /jobs/{job_id}` in the HTTP latency metrics —
that is the wait, not the database.

**Client pattern.** Send `wait=min(30, time left)` in a loop until the phase
is terminal or your own deadline passes. Round the wait UP, never down to 0
while time is left: `wait=0` is answered at once, so a loop asking it near
its deadline spins; every other non-terminal answer comes back only after
its whole wait, so the loop needs no sleep. Keep the client's read timeout
above the wait (the repo's pollers: `regions_report.py`'s 120 s,
`bin/reference_box_assess.py`'s 300 s). Both long-poll
(`regions_report.poll`, also behind `plan_set_report.py`;
`reference_box_assess.wait_for_job`, one waiter thread per job in flight). Route-policy's classifier client still
polls on its own short interval — it talks to the service directly, not
through LiteLLM.

```json
{
  "job_id": "abc123",
  "phase": "completed",
  "created_at": "2026-07-30T15:00:00+00:00",
  "updated_at": "2026-07-30T15:00:07+00:00",
  "elapsed_seconds": 7.0,
  "metadata": {
    "type": "assess", "request_id": "req-xyz",
    "progress": {"state": "done", "percent": 100.0, "stage": "artifacts",
                 "stage_title": "Writing artifacts", "label": "done", "index": 0,
                 "length": 0, "attempt": 1, "seq": 23,
                 "updated_at": "2026-07-30T15:00:07+00:00", "stages": ["…"]}
  },
  "result": {"schema_version": 3, "…": "…"},
  "error": null
}
```

`metadata.progress` is the job's progress snapshot — `state` `queued` →
`running` → `done` | `failed` | `cancelled`, and `percent` — see
[§ Progress](#progress). While the job runs it is the field to watch; the
history is at `GET /jobs/{job_id}/progress`.

`phase` values: `staging` → `pending` → `processing` → `completed` | `failed`,
or `cancelled` from any of the first three (see § Async job pattern and
[`POST /jobs/{job_id}/cancel`](#post-jobsjob_idcancel); a cancelled job has
no `result` and no `error`). A model outage does **not** fail the job — it fails
the criterion and the job completes with `complete: false`. `failed` means the
job itself could not run: a thumbnail-sized page image, an undecodable file,
a job type this container does not run, or a stale payload (not `schema: 7`
— resubmit it), each with a message saying so.

---

### `GET /jobs/{job_id}/progress`

The progress snapshot plus a page of the job's checkpoint history
([§ Progress](#progress)).

| Param | Effect |
|---|---|
| `after` | Only events with `seq` greater than this (default 0 — from the start). Pass the previous page's `next_after` to page on |
| `limit` | Events per page, default 200, clamped to 1–1000 |
| `attempt` | Which run's history — default the latest; `0` is the `queued` event written at submit |

```bash
curl http://localhost:4001/v1/classifier/jobs/abc123/progress -H "Authorization: Bearer sk-1234" \
  | jq '{phase, percent: .progress.percent, events: [.events[] | {seq, stage, index, length, percent, label}]}'
```

```json
{
  "job_id": "abc123",
  "phase": "processing",
  "progress": {"state": "running", "percent": 17.1, "stage": "units", "…": "…"},
  "attempt": 1,
  "events": [
    {"seq": 1, "at": "2026-10-09T15:00:00.104511+00:00", "stage": null, "label": "started",
     "index": 0, "length": 0, "percent": 0.0, "state": "running"},
    {"seq": 2, "at": "2026-10-09T15:00:00.981200+00:00", "stage": "load", "label": "page.png",
     "index": 1, "length": 1, "percent": 10.0, "state": "running"},
    {"seq": 3, "at": "2026-10-09T15:00:04.511204+00:00", "stage": "units", "label": "has a roof: scored",
     "index": 1, "length": 12, "percent": 17.1, "state": "running"}
  ],
  "next_after": 3
}
```

`progress` is the same object as `GET /jobs/{job_id}`'s `metadata.progress`
(`null` for a job that never ran under a gauge). `events` are oldest first;
`next_after` is the last `seq` returned (`after` when the page is empty).
**404** when the job is unknown — including after `DELETE /jobs/{job_id}` or
the TTL sweeper, which take the history with the row.

---

### `GET /jobs`

List the 20 most recently updated jobs of every phase, newest first
(`common.jobs.router`, `PostgresRegistry.list_all`). It takes no query
parameters — a `?phase=` or `?limit=` is ignored.

```bash
curl "http://localhost:4001/v1/classifier/jobs" -H "Authorization: Bearer sk-1234"
```

So count open jobs (a drain before a payload-schema change) in the `jobs` table
itself, not with this list nor the `classifier_jobs_open` gauge (a snapshot
taken at each submit, cancel, start and refusal, never when a job finishes, so
it keeps the last submit's count). No rows means no job is staging, pending or
processing:

```bash
docker exec classifier-db psql -U classifier -c "SELECT phase, count(*) FROM jobs WHERE phase IN ('staging', 'pending', 'processing') GROUP BY phase"
# or through Trino (trino_reader, read-only):
docker exec trino-coordinator trino --execute "SELECT phase, count(*) FROM postgres_classifier.public.jobs WHERE phase IN ('staging', 'pending', 'processing') GROUP BY phase"
```

---

### `POST /jobs/{job_id}/cancel`

Stop a job: its `phase` turns `cancelled` **at once**, and a running job's
analysis stops within about a second. No body.

```bash
curl -X POST http://localhost:4001/v1/classifier/jobs/abc123/cancel -H "Authorization: Bearer sk-1234"
```

```json
{"job_id": "abc123", "cancelled": true, "was_phase": "processing"}
```

| Status | When |
|---|---|
| **200** | Cancelled. `was_phase` is the phase it was in: `staging`, `pending` or `processing` |
| **404** | No such job (`no active job '<id>'`) — never submitted, deleted, or expired by the TTL sweeper |
| **409** | It had already ended: `cannot cancel '<id>': already_completed` (or `already_failed`, `already_cancelled`). The job is untouched — its result stays |

**What happens.** The phase flip is one transaction that reads the row
`FOR UPDATE`, so a job that finishes at the same moment is either completed
(and the cancel is a 409) or cancelled (and its result is never stored) —
never both. Then:

- **`staging` / `pending`** — no worker has it. It is never claimed, and the
  request itself cleans up: the queued payload is deleted and the progress
  snapshot turns `cancelled`.
- **`processing`** — each worker re-reads its running job's row every
  `CANCEL_CHECK_INTERVAL_S` (1 s, a `config.py` constant). Seeing
  `cancelled`, it cancels the job's runner: every in-flight model request is
  dropped (the model server sees the client disconnect) and the job's worker,
  model and OCR slots are free for the next job. Its terminal writes are
  guarded too, so a runner that finishes in that second cannot store a
  result over the cancel. Once the runner has stopped, the payload is
  deleted and the progress snapshot turns `cancelled`
  ([§ Progress](#progress)) — so `metadata.progress.state` is the field that
  says the work has actually stopped.

`GET /jobs/{job_id}?wait=` treats `cancelled` as terminal and answers at
once. The cancelled job keeps no `result` and no `error`. **What is kept:**
its model-usage rows (the calls it made before it stopped, at
[`GET /jobs/{job_id}/usage`](#get-jobsjob_idusage)) and whatever partial
artifact directory it wrote, swept with the row after `JOB_TTL_HOURS` like
any finished job's. **A reference creation job** (`POST /references`) fails
its reference: `status: "failed"`, `error: "creation job <id> was
cancelled"`, its files removed (a reference that was already `ready` stays
ready). Counted in `classifier_jobs_total{status="cancelled"}`.

**Cancel, then DELETE** to remove it and everything it left (route-policy's
classifier client does exactly that for a job it gave up on). A DELETE on its
own also stops a running job — see below.

---

### `DELETE /jobs/{job_id}`

Delete a job record, **its artifact directory** (text layers included), **its
model-usage rows** (`llm_calls`) **and its progress history** (`job_progress`,
by `ON DELETE CASCADE`). Returns `204 No Content`; **404** when
the job is unknown. Both removals are wired in as
`common.jobs.router.build_router`'s `on_delete` hook, so a deleted row can
never leave files that nothing points at. The hook runs before the row check:
a DELETE on a job the TTL sweeper already removed still deletes its usage
rows (the one thing the sweeper leaves behind) and then answers 404.

**A running job is stopped**, as by a cancel: its worker sees the row gone
within about a second (`CANCEL_CHECK_INTERVAL_S`) and cancels the runner.
What the runner wrote between the hook and that moment — usage rows from
calls that just finished, an artifact directory — is removed again once it
has stopped, so the DELETE leaves nothing behind.

---

## Verdict thresholds

The default bands (`config.DEFAULT_RATING_PASS`):

| Score | Verdict |
|---|---|
| 7–10 | PASS |
| 4 to under 7 | MARGINAL |
| under 4 | FAIL |

They are per criterion now: a rating's `options.answer.pass` sets its own
PASS line (`min`) and MARGINAL line (`marginal_min`), decimals allowed —
equal lines leave no MARGINAL band — and every verdict of that criterion is
read against them, on the unrounded score
([§ Answers](#answers--optionsanswer)). The defaults stay fixed for `cv` and
`detector` criteria and for the overall verdict (each criterion's score is
normalised onto them first —
[§ Scores per item, and overall](#scores-per-item-and-overall)). A hits or
label answer scores only 10 (PASS) or 1 (FAIL), never MARGINAL — but a text
hits near miss keeps the rubric's 4-6 MARGINAL
([§ `text` criteria](#text-criteria)).

A unit that was not evaluated has `status: "skipped"` and a `null` verdict;
one that failed has `status: "error"`. Neither counts toward its criterion's
aggregate or the weighted score (an error makes the criterion and the
assessment incomplete).

---

## Hand-testing fixtures

[`unit-tests/classifier/documents/`](../../unit-tests/classifier/documents/)
holds one generated fixture per document kind and failure mode — a native PDF,
a scanned PDF, a `.txt`, a `.docx`, a well and a badly photographed letter,
the well-photographed one again as an iPhone portrait HEIC
(`photo_of_letter.heic`: stored sideways, rotated by its container and its
EXIF tag, so it comes out upright only if the rotation is applied once), a
legacy `.doc`, and a two-page PDF whose sentence over the page break shows
`options.scope: "document"` — each with the criteria to send and the result
to expect, plus curl examples. The
Postman collection's **Documents** folder mirrors it.

[`unit-tests/classifier/regions/`](../../unit-tests/classifier/regions/) does
the same for regions: a synthetic scene with sky, vegetation and a pool in
known places, a two-column text page, and the document fixtures referenced (not
copied) for the `ocr` and `pdf-text` overlays — with the expected geometry per
file, curl examples for all four artifact endpoints, and a list of things that
should never happen. Mirrored by the collection's **Regions** and **Artifacts**
folders; **Documents + regions** re-sends the document fixtures with criteria
chosen for their geometry.

### Running the fixtures as a suite

[`unit-tests/classifier/regions_report.py`](../../unit-tests/classifier/regions_report.py)
executes the collection's folders end to end — submit, poll, download the
geometry and the text layers, fetch the layers (which renders them) — then
**re-draws every region from `regions.json` onto the original fixture** with
`common.vision.annotate`, one picture per item (each item's regions on its
own page image), and puts each next to the service's own `p{n}.preview.jpg`. It writes a self-contained `index.html` (with a link to the
text each text criterion searched), a machine-readable `summary.json`, and
exits non-zero when an expectation in
[`regions_expected.json`](../../unit-tests/classifier/regions_expected.json)
does not hold.

```bash
uv run --package classifier python unit-tests/classifier/regions_report.py
uv run --package classifier python unit-tests/classifier/regions_report.py --local
```

`--local` mounts this app in-process with `TestClient` on a throwaway `/data`
and a throwaway Postgres database (created on `TEST_POSTGRES_DSN`, dropped
after the run), so everything but the vision model is verifiable with no
container and no GPU. Setup, how to read the report, and how to add a case:
[`unit-tests/classifier/REGIONS_REPORT.md`](../../unit-tests/classifier/REGIONS_REPORT.md).

The unit tests (`unit-tests/classifier/test_*.py`) script the model at
`llm.client._send` / `call_model` / `call_model_json` and never touch the
network. Everything that runs the app's lifespan or touches the jobs,
references or usage tables needs Postgres: with `TEST_POSTGRES_DSN` set the
session creates one `classifier_test_<pid>_<hex>` database and drops it at the
end; without it those tests skip (marker `postgres` / fixture
`need_postgres`, see `unit-tests/classifier/conftest.py`).

### Running the unit tests

```bash
UV_LINK_MODE=copy uv run --no-sync --with pytest --package classifier \
  python -m pytest unit-tests/classifier -q -p no:cacheprovider
TEST_POSTGRES_DSN=postgresql://postgres@localhost:55439/postgres \
  UV_LINK_MODE=copy uv run --no-sync --with pytest --package classifier \
  python -m pytest unit-tests/classifier -q -p no:cacheprovider
```

- **Without `TEST_POSTGRES_DSN` about a third of the suite skips** — a run
  like that has not passed. The DSN is an admin connection on a scratch
  server; each session creates and drops its own `classifier_test_*`
  database. On Windows, a scratch server from the EDB binaries zip:
  `initdb -U postgres --auth=trust`, then `pg_ctl -o "-p 55439" start`.
- **`unit-tests/classifier` and `unit-tests/detector` run in separate pytest
  processes**: both ship a top-level `config.py`, and the classifier's
  conftest puts `ai/classifier` on `sys.path`.
- Use `--no-sync`: `uv sync --package classifier` prunes the shared workspace
  venv to the classifier's dependencies.

<!-- api-schemas:begin -->
## Request and response schemas

Every endpoint's request and response JSON Schemas: [`API_SCHEMAS.md`](API_SCHEMAS.md), generated from [`classifier.schemas.json`](classifier.schemas.json) by `scripts/api_schemas.py render`.
<!-- api-schemas:end -->
