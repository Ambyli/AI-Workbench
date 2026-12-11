# `models`

The model registry, models.yaml: its schema (each block beside its keys: models.confidence for confidence:, models._fast for fast:, the entry and the file), the load checks, Registry / get_registry / use_registry (models.registry), ModelSpec (an entry ready to call, its reasoning line included), check_model_id and model_id_field. Which model a unit runs on is models.registry.model_for; the system prompt that carries a reasoning line is prompt.frame._system_prompt.

## Modules

| Module | What it holds |
|---|---|
| `_base.py` (internal to the package) | The strict base model of the YAML, the request-body keys the body builders own (refused in extra_body) and refuse_reserved (every block's reserved-key refusal). |
| `_fast.py` (internal to the package) | The fast: block — FastConfig, PrefillConfig, the calibration leaves (FastCalibration, PlattCalibration, LabelCalibration, FastCalibrations) and the escalation thresholds (EscalateBelow, FastThresholds, LabelThresholds). |
| `_schema.py` (internal to the package) | The rest of an entry and the file: ModelEntry, RegistryFile, ReasoningConfig, MaxTokens, the id / env-name grammars, TOKEN_KINDS. |
| `confidence.py` | The confidence: block — ConfidenceConfig and its LogprobsConfig / SamplingConfig / CalibrationConfig leaves, SIGNALS_BY_METHOD, CONFIDENCE_METHODS. |
| `registry.py` | Loading and holding the registry: parse_registry / load_registry (the load checks), Registry (resolve, fast_ids, escalation, …), get_registry / use_registry, startup_check, DEFAULT_PATH, the default entry (spec_or_default), which entry a unit runs on (model_for), a request's model-id field (model_id_field) and check_model_id (known AND available); the plain-http key check asks common.net.locality.dotted_host. |
| `runtime.py` | ModelSpec — one entry ready to call: its request bodies (body, fast_body, prefill_body), limits, capabilities (require_fast: the no-fast-block refusal) and its reasoning line (reasoning_line, which prompt.frame._system_prompt appends); BODY_BUDGET_KIND. |
| `settings.py` | Every models.yaml default and bound: the confidence: block's (CONFIDENCE_*), the fast: block's (FAST_DEFAULT_*, FAST_MIN_*, FAST_PREFILL_*, FAST_DEFAULT_RESOLVE_*, FAST_VERIFY_CALIBRATION), the escalation thresholds (ESCALATE_BELOW_MIN / _MAX, FAST_DEFAULT_ESCALATE_BELOW) and ESCALATION_MODEL_ENV. |

## Environment variables

- CLASSIFIER_ESCALATION_MODEL (read by parse_registry from the env mapping it is given, never at import)

## Rules

- models.yaml is the model config, not env vars; validated at startup (unknown keys refused) — the full load-check list
- Keys never live in the YAML (api_key_env names a var also listed in the compose environment)
- Muse Glimmer reasoning rides as chat_template_kwargs; load refuses system_line on Muse (the line itself is appended by prompt.frame._system_prompt)
- max_images_per_prompt never exceeds the server's image limit
- DEFAULT_PATH = models.yaml in the service root (models/registry.py is one directory below it)
- Which model a unit runs on: options.model -> the job's model -> the registry default (models.registry.model_for — the evaluator and the submit-side checks)

## From llm/models.py

The model registry: ``models.yaml`` → the models a job may select.

Every vision-model (or text-model) request the classifier makes is addressed
to ONE registry entry — its URL, key, timeout, concurrency limit, token
budgets, reasoning setting and request-body extras all come from it. The
registry is a checked-in YAML file (``ai/classifier/models.yaml``,
bind-mounted read-only over the same path in the container), validated here:

    load_registry()   read + validate a file → ``Registry``. Raises
                      ``RegistryError`` for anything that must stop the
                      container: invalid YAML, an unknown key, an unknown
                      ``default``, an ``api_key_env`` on a plain-``http://``
                      URL to a dotted host, a reasoning key set twice, a
                      "Reasoning strength" system line on Muse Glimmer, an
                      unavailable default, a ``CLASSIFIER_ESCALATION_MODEL``
                      that names no entry.
    get_registry()    the process-wide registry, loaded on first use from
                      ``DEFAULT_PATH``. Every caller looks it up at CALL time,
                      so ``use_registry()`` (tests) swaps it everywhere.
    startup_check()   what ``main``'s lifespan runs first: load (so a bad file
                      fails startup with its reason), log the entries (the
                      ``[default]`` and the ``[escalation]`` marked), and WARN
                      when the escalation model is unavailable.
    Registry          the entries by id, the default, the ``escalation``
                      model, ``resolve(id)``, ``check_selectable(id)`` (the
                      400 messages), ``fast_ids()`` (where ``mode: "fast"``
                      may run), ``prefill_ids()`` (where a hits readout may
                      write the number — ``fast.prefill``) and ``public()``
                      (the GET /models payload — never a key).
    ModelSpec         one loaded entry: everything a prompt builder and the
                      transport need (``body()``; ``fast_body()`` for a
                      readout; ``prefill_body()`` for a hits readout's
                      continuation), plus its own ``ConcurrencyLimit``.

**Keys never live in the YAML.** An entry names an environment variable
(``api_key_env``); its value is read once, at load, into the spec's request
headers and nowhere else — ``public()`` reports only whether the entry is
authenticated. A named variable that is unset or empty does not stop the
container: the entry loads with ``available: false`` and a reason, and a
request that selects it is refused at submit. Only an unavailable DEFAULT is
fatal, because every request without a ``model`` would fail.

**Confidence is configuration too.** Each entry's ``confidence:`` block
(``ConfidenceConfig``) says how a scoring call's confidence is MEASURED —
``logprobs`` (the score token's distribution), ``sampling`` (n answers) or
``stated`` (the model's own number; the default, safe on any provider) — and
whether the headline ``confidence`` is that stated number or a fitted
calibration. No code branches on a model's name: every provider difference
(the request keys, where the response keeps the entries, how its tokenizer
writes numbers, how many samples) is a knob with a default. Load refuses a
``headline: calibrated`` without points, a calibration ``signal`` the method
cannot produce, a reserved body key in ``logprobs.request`` /
``sampling.extra_body``, and ``sampling`` via ``n_param`` with ``n`` above
``max_concurrent`` (one such call holds n slots). The defaults and the bounds
of ``sampling.n`` are ``models.settings``. See
``llm.confidence``.

**Fast is configuration too.** An entry's optional ``fast:`` block
(``FastConfig``) says it can answer with reasoning OFF and ONE generated
token whose probabilities are the answer (``options.mode: "fast"``):
the ``chat_template_kwargs`` that turn reasoning off, the body extras
(default ``{temperature: 0}``), ``top_logprobs`` (≥ 11, never above the
server's ``--max-logprobs``), ``min_coverage`` / ``max_unseen_mass`` (when a
readout is believed — ``inference.reading.call_readout``), ``strip_markers`` (caller
text that would turn thinking back on), a ``calibration`` and an
``escalate_below`` keyed by answer type, then a label's kind — ``{rating,
hits, label: {yesno, choice, levels}}``, ``escalate_below`` also ``value`` (a value
answer's written readout has no calibration leaf yet) (ZT-603 phase 3b; 0-100: an
``options.mode: "adaptive"`` criterion escalates when its readout's
confidence is under it; every leaf left out is filled with the default at
load) — and ``prefill`` (null = none): whether a hits readout may write the
number out and resolve the digit branches it did not write by prefilled
continuations (``extra_body``, ``min_mass``, ``max_calls``, ``end_tokens``;
set per entry only after the box probe passed for it). Readers ask through
``FastConfig.calibration_for`` / ``escalate_below_for`` / ``calibrated``,
never by indexing. ``ModelSpec.fast_body`` builds the request,
``ModelSpec.prefill_body`` a continuation. No block = fast and adaptive are
a 400 on that entry; nothing branches on a model name. Load refuses a
reserved key in ``fast.extra_body`` (as in ``confidence.logprobs.request``,
plus ``logprobs`` / ``top_logprobs``, and the two prefill keys any
``extra_body`` refuses), ``top_logprobs`` under 11, a ``max_unseen_mass`` of
0 (it would cap every readout), an unknown calibration or escalate_below
key, a threshold outside 0-100, and a ``prefill`` whose ``min_mass`` is not
under ``max_unseen_mass``. The defaults, that floor (11) and the bounds are
``models.settings``.

**The escalation model.** ``CLASSIFIER_ESCALATION_MODEL`` names the ONE entry
an adaptive criterion escalates to (its reasoned scoring call); unset is the
default. It is read by :func:`parse_registry` from the env mapping it is
given (the same one the keys come from), decided on static facts only — an
id that is not an entry stops the container, and nothing resolves a host at
load. It may be an external entry (Claude): the operator designates it, and
``GET /models`` reports it as ``escalation: {id, host, authenticated,
available}``. Unavailable (its key unset), ``startup_check`` warns and
adaptive is a 400 at submit.

Process flow position: infrastructure — the package imports no classifier
module outside itself but ``service.log``, ``vocabulary.taxonomy`` and
``scoring.settings`` (``models.settings`` holds the ``confidence:`` and
``fast:`` blocks' defaults), so ``database.connection``'s pool size can ask
it for the total concurrency without an import cycle.
