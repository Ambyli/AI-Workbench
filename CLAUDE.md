# Zeo AI workbench

A uv workspace monorepo, mostly **AI infrastructure** for one Ubuntu box (`zeo@192.168.5.240`): Docker Compose stacks under `ai/` (LiteLLM, vLLM / llama.cpp, Open WebUI, route-policy, classifier, sandbox, Trino, Supabase, …) and the shared library `shared/common/`; plus `widget/`, the Windows tray "Claude Usage Observer". Containers run on the box: edit here, the operator runs `make up` there.

## Repo map

| Path | What |
|---|---|
| `ai/<stack>/` | One compose stack each: `docker-compose.<stack>.yml` + its guide (`<STACK>.md`, the classifier's `API.md`) + its Postman collection and `*.schemas.json` ([§ Postman collections](#postman-collections)). Topology, ports and the flow diagram: [`ai/AI_INFRA.md`](ai/AI_INFRA.md). |
| `ai/jinja/` | Chat templates bind-mounted into several model servers. |
| `shared/common/` | The `common` package every Python project imports ([§ Shared Python code](#shared-python-code-sharedcommon)). |
| `scripts/deploy.py` | What `make up` runs ([§ Deploys](#deploys-make-up)). |
| `scripts/api_schemas.py` | Renders the endpoint schemas into the Postman collections and each endpoint doc's generated `*_SCHEMAS.md` ([§ Postman collections](#postman-collections)). |
| `scripts/check_sizes.py` | Advisory size report: Python source over 500 / 800 lines ([§ Testing](#testing)). |
| `scripts/check_sql.py` | Advisory SQL report: SQL statements outside a `queries.py` module and `common.postgres` ([§ Testing](#testing)). |
| `scripts/repo_files.py` | The git-visible Python files and the test-file rule `check_sizes.py` and `check_sql.py` share. |
| `unit-tests/<service>/`, `shared/common/tests/` | Tests ([§ Testing](#testing)). |
| `widget/` | The tray widget (`claude_observer`); the root `config.json` is the widget's. |
| `.env.example` | Every variable with its comment; 1:1 with the local `.env`, which differs only in values ([§ Env vars](#env-vars-and-the-port-registry)). The box's copy is its own `.env`. |
| `Makefile` | `make up|build|logs|exec|network <stack> [service]`; `STACKS` order matters (`signals` before `route-policy`, `edge` last). |

## Subfolder CLAUDE.md files

Loaded only when you work in that folder; each holds its stack's rules, traps and env vars (one line each, pointing at its guide):

`ai/` + `route-policy`, `litellm`, `classifier`, `detector`, `signals`, `llama`, `vllm`, `edge`, `oauth2-proxy`, `cloudflared`, `openwebui`, `open-terminal`, `n8n`, `kokoro`, `madlad`, `sandbox`, `trino`, `supabase`, `roofix`, `interceptor`; `shared/common/`; `widget/`.

## Cross-folder rules

Each is also written into every subfolder CLAUDE.md it touches. Change all sides together.

- **Route invariants — two copies.** `ai/route-policy/route_policy/engine/invariants.py` (service) and `ai/litellm/hooks/routing/invariants.py` (hook, allowed routes = the four chain aliases) must agree; `unit-tests/litellm/test_hook_invariants.py` loads both by path and runs the same cases. Keep `enforce` / `fail_safe_route` / `PRIVATE_ROUTE` stable.
- **`/decide` / `/observe` contract.** Shared by `ai/litellm/hooks/routing/policy_client.py` and route-policy; key sets pinned by `unit-tests/route-policy/test_pipeline.py` / `test_api.py`. Both idempotent on the hook-made `decision_id`. New request fields are optional so route-policy deploys before LiteLLM.
- **`local-private` is where every failure ends.** It has no Claude deployment and no `fallbacks` / `context_window_fallbacks` entry — never add one. Every `auto` turn the engine did not route (timeout, error, `apply: false`, client off) goes there; the invariants never move a requested `local-private`; a turn pin never moves a turn off privacy; the overflow hook never empties it. Customer data never reaches Claude.
- **Open WebUI feeds routing.** `OPENWEBUI_ENABLE_FORWARD_USER_INFO_HEADERS=true` + patch `0005` (`X-OpenWebUI-Message-Id`) give the hook the chat / message ids the turn pin keys on; patch `0004`'s nudge arrives as an extra user message under the same message id; background-task detection reads Open WebUI's default task prompts; set Admin → Interface → Task Model to a non-`auto` model (`local-private`).
- **Timeout ladder.** Open WebUI `OPENWEBUI_AIOHTTP_CLIENT_TIMEOUT` 900 > chain deployments' per-read 240 (local) / 300 (Claude); the edge's `listen litellm` 900 s. `unit-tests/litellm/test_timeouts.py` enforces the order.
- **Local vLLM slots.** `muse-glimmer` `--max-num-seqs 8` (`ai/vllm`) vs the classifier's `max_concurrent: 6` (`ai/classifier/models.yaml`) leaves 2 for chat (all 8 busy → the overflow hook spills chat to Claude). `qwen3.8-solo` `--max-num-seqs 3` = its classifier entry `max_concurrent: 3`, shared with chat (the classifier holding all 3 → a chat turn queues and the overflow hook spills it to the chain's next order). `EDGE_LITELLM_MAX_CONCURRENT_PER_KEY` (8) ≥ 3 + 2.
- **Context windows.** LiteLLM `model_info.max_input_tokens` = vLLM `--max-model-len` − the deployment's `max_tokens` (`qwen3.8-solo` 131072 → 114688, 98304 on `local-code`; `muse-glimmer` 262144 → 245760, 229376 on `local-code`). Change both sides; a vLLM tag bump must keep `POST /tokenize` working (the overflow hook's context fit).
- **Image limit per prompt.** A classifier entry's `max_images_per_prompt` ≤ its vLLM server's limit: `muse-glimmer`'s `--limit-mm-per-prompt '{"image": 3}'` = its `max_images_per_prompt: 3` in `ai/classifier/models.yaml`; `qwen3.8-solo` sets no flag, so its entry's 3 ≤ vLLM's default 999.
- **Fast readout logprobs.** `qwen3.8-solo`'s `--max-logprobs 64` (`ai/vllm`) = its classifier entry's `fast.top_logprobs: 64` (`ai/classifier/models.yaml`), so the entry's one-token `label_cap` is 52 (min(52 letters, 64 − 1)); past it a fast label answer (`options.answer`) writes number codes. Change both together — the server first when raising, the entry first when lowering. Over the server's ceiling every fast readout errors ("the server refused top_logprobs K"); a readout whose missing labels could hold `fast.max_unseen_mass` errors as the probability cap.
- **`qwen3.5-4b` sizing.** llama.cpp `-c 32768 --parallel 2 --n-predict 512` = classifier entry `max_concurrent: 2`, `max_tokens.score: 512`; route-policy's `history.max_chars` ≤ the entry's `text_char_budget` (12000) and `ROUTE_POLICY_ANALYSIS_CONCURRENCY` (2) = `max_concurrent`.
- **CPU core split** (32 vCPUs). 0–15 `qwen3.5-4b` (`LLAMA_QWEN35_4B_THREADS=16` + `LLAMA_QWEN35_4B_EXTRA_ARGS="--cpu-range 0-15"`, set together), 24–31 `signals` (`SIGNALS_CPUSET`), 16–23 the rest; `glm5.3-flash` needs a range outside both. Smaller host: empty `SIGNALS_CPUSET`, lower both.
- **GPU sharing and driver floor.** `detector` shares GPU 2 with `qwen3.8-solo` (`--gpu-memory-utilization 0.90`). CUDA 13 builds (`LLAMA_UNSLOTH_VARIANT=cuda13-portable`, the detector's torch wheel) need an R580+ driver.
- **`common` inside LiteLLM.** `common.conversation` is bind-mounted into the container (which does not install `common`), so it stays stdlib-only; a new `common.<x>` import in `ai/litellm/hooks/` needs its own mount line. Route-policy routes through `common.conversation` / `keywordmatch` / `pii` / `net` / `signals` — a change there changes routing (`render_transcript` changes stored verdict keys).
- **Signals contract.** `common.signals` is both the sidecar's wire format and route-policy's client — change together. A model change in `ai/signals/models.yaml` needs a new route-policy ruleset version for every evaluator pinning that model id (until bound they abstain with `model mismatch`).
- **Classifier as route-policy's model runner.** The `llm_classifier` uses the classifier's `POST /assess`, `GET /models`, `GET /jobs/{id}`, `POST /jobs/{id}/cancel`, `DELETE /jobs/{id}` (it cancels an unfinished job, then always deletes); it submits only to a `models.yaml` entry that is `authenticated: false`, `available: true` and resolves to private addresses. It sends no `options.mode`; sending `adaptive` would let a page escalate to `CLASSIFIER_ESCALATION_MODEL` (may be external), so the guard would also have to check `GET /models` `escalation`. A classifier API change breaks `route_policy/analysis/`. Route jobs share the classifier's FIFO with document jobs; a full queue (`CLASSIFIER_QUEUE_LIMIT`) answers 429, which route-policy records as `unavailable`.
- **LiteLLM pass-throughs carry the auth.** `/v1/classifier`, `/detector`, `/madlad`, `/interceptor`, `/roofix`, `/sandbox`, `/route-policy` in `litellm_config.yaml` each keep `auth: true` — those services check no token.
- **Trino reads other stacks' Postgres.** `classifier-db`, `route-policy-db`, `supabase-db` each get a read-only `trino_reader` role from their db-init script on the FIRST start of an empty volume; its password goes in `.env` and `trino-coordinator`'s `environment:`, the catalog in `ai/trino/catalogs/`. `litellm_db`, `roofix-db`, `sandbox-db` log in with their stack's own `*_DB_USER` (rotating it needs `make up trino trino-coordinator`); `litellm_db` / `sandbox-db` via `host.docker.internal` + the published port (unpublishing `PORT_SANDBOX_DB` severs `postgres_sandbox`, by design).
- **Paths under `chat.zeoenergy.com`.** `OAUTH2_PROXY_UPSTREAMS` (`oauth2-proxy-openwebui`) routes by longest prefix, path unchanged: `/sandboxes/` (↔ `SANDBOX_PROXY_URL`), `/rustfs/` (fixed by RustFS), `/edge/` (status page), everything else Open WebUI. Change both sides. The tunnel's `chat` rule targets `oauth2-proxy-openwebui:4180`; the service keeps the network alias `oauth2-proxy` only until that rule is repointed (`ai/oauth2-proxy/OAUTH2_PROXY.md § Renaming / cutover`).
- **A UI that cannot run under a path prefix gets its own hostname and its own oauth2-proxy.** oauth2-proxy matches upstreams by path only, never by Host, so each hostname is one instance, named `oauth2-proxy-<service>` — never the bare service name, which would shadow the real service's DNS name on `ai_shared` (`unit-tests/deploy` checks no name has two owners). Superset is the one today: `SUPERSET_PUBLIC_HOST` (`superset.zeoenergy.com`) = the Cloudflare tunnel public hostname → `http://oauth2-proxy-superset:4180` = the Google OAuth client's redirect URI `https://<host>/oauth2/callback` = a host in the Cloudflare cache-bypass rule; Superset's `PROXY_FIX_CONFIG` counts the proxies on that path (`x_for` 2, `x_proto` 1). Change all of them together.
- **n8n is not exposed.** No host port, no `OAUTH2_PROXY_UPSTREAMS` entry, no oauth2-proxy instance of its own, no tunnel hostname — only `ai_shared` reaches `n8n:5678`. Its subpath mode is broken upstream (n8n-io/n8n#19635), so exposing it means its own hostname at root, with its own oauth2-proxy instance and tunnel rule, and `N8N_HOST` / `N8N_PATH` / `N8N_EDITOR_BASE_URL` / `N8N_WEBHOOK_URL` / `N8N_PROXY_HOPS` set to match (`ai/n8n/N8N.md § Exposing it later`).
- **Superset trusts a header.** `X-Forwarded-Email` (`SUPERSET_REMOTE_USER_HEADER`), which `oauth2-proxy-superset` sets after deleting the client's copies (underscore spellings too); Flask-AppBuilder reads it from the WSGI environ key `HTTP_X_FORWARDED_EMAIL` (`AUTH_REMOTE_USER_ENV_VAR`). Never trust `X-Auth-Request-*`: oauth2-proxy only puts them on responses and does not strip them from requests. The edge's `listen superset` deletes the identity headers and every underscore-named header (gunicorn files `X_Forwarded_Email` under the same key); `oauth2-proxy-superset` reaches `superset:8088` directly and must never go through the edge. A new `SUPERSET_REMOTE_USER_HEADER` needs a new `del-header`. Same posture for Open WebUI's trusted headers: it binds `127.0.0.1:8007` only.
- **Open Terminal ↔ Open WebUI.** `OPEN_TERMINAL_API_KEY` is used by both compose files (interpolated into `TERMINAL_SERVER_CONNECTIONS`); `open-terminal` sits on `terminal_net` with `openwebui` only (`make network`), never `ai_shared`.
- **`docker.sock` only in `sandbox-runner`.** It is the audit boundary (`ai/sandbox/runner/spawner.py`). Never mount it elsewhere — not in `open-terminal`, not via Supabase's Vector / logs override.
- **`api.zeoenergy.com` is split-horizon.** Public DNS: the cloudflared tunnel → `litellm:4000`; LAN: the router's override → the edge on 443 with `edge-certs`' Let's Encrypt cert. Never add an `A` record in Cloudflare. `CLOUDFLARE_DNS_API_TOKEN` (edge-certs) ≠ `CLOUDFLARE_TUNNEL_TOKEN`.
- **`cdp_interceptor` traps** (`widget`, `ai/interceptor`): `interceptor.js` is injected verbatim (never reformat) and read once per process; `shared/common/CLAUDE.md`.
- **Smaller couplings.** Classifier `DETECTOR_MAX_LABELS_PER_CALL` ≤ detector `DETECTOR_MAX_LABELS`; roofix captures through the interceptor's `roofix` profile; n8n's AI nodes default to `http://litellm:4000/v1` + `DEFAULT_LITELLM_MASTER_KEY`; the sandbox's edit contract is `common.textops`.
- **Swap-class services publish through the edge** — next section.
- **Deploy order across stacks.** `make up edge` before the first `make up` of a newly fronted or renamed service; `signals` before `route-policy`; `route-policy` before `litellm` when the contract grows; `make up trino trino-coordinator` after a catalog env change; `docker restart prometheus` after a new scrape job (`ai/litellm/prometheus.yml`); `docker restart classifier` after a `models.yaml` edit. Staged upgrades: the `§ Upgrading …` sections of `ai/route-policy/ROUTE_POLICY.md`.

## Deploys (`make up`)

`make up <stack> [service...]` runs [`scripts/deploy.py`](scripts/deploy.py). Guide: [`ai/edge/EDGE.md § How make up deploys`](ai/edge/EDGE.md#how-make-up-deploys).

- **swap** (`com.zeo.deploy: swap`): a new `<name>-<hash>` copy starts beside the old one and must turn healthy (and UP in the edge) before the old one stops (`stop_grace_period`). `<hash>` covers the compose config hash, the image ID **and every bind-mounted file inside the repo** — editing `ai/litellm/litellm_config.yaml` or `ai/litellm/hooks/**` then `make up litellm` deploys with no downtime. A failed wait removes the new copy; the old one keeps serving.
- **oneshot** (`restart` `no` / unset): `up -d --no-deps`, `docker wait`; non-zero stops the deploy.
- **recreate** — the default: plain `up -d --no-deps` (`recreate (downtime): <reason>`). Each has a YAML comment saying why.

Rules:
- **A swap service never gets `container_name` or `ports:`** (two copies run at once). Publish its port through `ai/edge`: a `listen <service-key>` section in `ai/edge/haproxy.cfg` + a `ports:` line in `ai/edge/docker-compose.edge.yml`, reusing its `PORT_*` variable. It needs a healthcheck and a `stop_grace_period` covering its longest request. `deploy.py` falls back to recreate (saying why) for `container_name`, `ports:`, a GPU, no healthcheck, `scale > 1`, `network_mode: host|container:|service:`, `pull_policy: always|build`.
- **New services are recreate by default.** Leave them unlabelled unless two copies can safely run at once.
- **Address services by service name, never container name**; swap services: `make exec|logs <stack> <svc>`.
- **A fronted swap checks the edge first** and refuses when the running edge lacks its backend (run `make up edge`) unless `FORCE=1`. The edge also fronts three recreate-class APIs (`classifier`, `sandbox-runner`, `detector`) so a restart answers `503` + `Retry-After`.
- `edge` is last in `STACKS`; editing `ai/edge/haproxy.cfg` then `make up edge` is a validated (`haproxy -c`), hitless `USR2` reload; a new edge `ports:` entry or an `EDGE_*` change recreates it (seconds of LAN downtime). Edge-specific rules: `ai/edge/CLAUDE.md`.
- Switches: `RECREATE=1`, `DRY_RUN=1`, `FORCE=1` (only the literal `1`). `uv run --no-sync pytest unit-tests/deploy -q` enforces all of the above.

## Env vars and the PORT REGISTRY

- `.env.example` documents every variable; a new one goes there (with its comment), into the compose `environment:` as `${VAR:-default}` (or `${VAR:?…}` when required), and onto its stack's CLAUDE.md list. A literal `$` in `.env` is `$$`. `openwebui`, `n8n`, `supabase` compose files are pure `${…}` templates — edit `.env`. A changed `.env` value needs `make up <stack>`, not a restart.
- **`.env.example` and the local `.env` are 1:1.** Same variables, same order and sections, same comments, line for line; only the values differ. Any variable or comment added, removed, renamed or moved in one is changed in the other in the same change. `.env.example` keeps placeholders or defaults, and a value from `.env` is never copied into it (`.env` holds secrets; it is gitignored, so it is edited in place and never printed). A new variable goes into `.env` with its `.env.example` default. The box's own `.env` is a separate copy; tell the user what to add there.
- Host ports live in the `PORT REGISTRY` block at the top of `.env` as `PORT_*`; never hard-code one in a compose file. Postgres group: `5432` litellm_db, `5433` roofix-db, `5435` n8n-db, `5436` hive-metastore-db, `5437` superset-db, `5438` supabase-db, `5439` classifier-db, `5440` sandbox-db, `5441` route-policy-db (`5434` is a host Postgres on the box). Next free HTTP ports: `8026`, then `8029`. A new port also goes into `ai/AI_INFRA.md § Ports at a glance`.
- Wiring tests check that a stack's variables are listed in its own CLAUDE.md (`unit-tests/deploy/test_deploy.py` → `ai/edge/CLAUDE.md`, `unit-tests/route-policy/test_wiring.py` → `ai/route-policy/CLAUDE.md`, which also checks route-policy's row in the Postman table below).

## Shared Python code (`shared/common`)

Any Python package or module a second project could plausibly want within six months — scraping / CDP / browser helpers, MCP or model clients, env + logging boilerplate, cross-cutting utilities — MUST live in `shared/common/`, not in the project dir that first needs it. Project-specific business logic stays put; the test is reusability, not size. Consumers import it through the uv workspace (`common = { workspace = true }`). New capability: `shared/common/src/common/<name>/`, public API in its `__init__.py`, tests in `shared/common/tests/`; consumers need no pyproject change unless a new external dep appears. Full descriptions: [`shared/common/CLAUDE.md`](shared/common/CLAUDE.md).

`apidocs` (Postman collections and endpoint JSON Schemas: walk, render, generate, validate; stdlib, `jsonschema` in its extra) · `cdp_interceptor` (Chrome CDP capture) · `chat` (reading an OpenAI-compatible chat completion: token counts, the JSON content, dropping logprobs, a `top_logprobs` refusal; stdlib) · `conversation` (reading chat histories; stdlib, mounted into LiteLLM) · `correlation` (a request's correlation id across log lines: its `ContextVar` and log filter; stdlib) · `detector` (the `ai/detector` service's client: a page's labels in chunks to `POST /detect`, boxes back as `vision` regions; httpx and OpenCV in its extra) · `documents` (load / OCR / text-match documents) · `env` (`.env` loader, `env_flag`, `env_int` / `env_float`: a malformed numeric knob fails at startup) · `exactness` (a number as the exact `Fraction` it was written as; stdlib) · `jobs` (job registries, Postgres work queue, progress) · `keywordmatch` (Go-RE2 keyword rules) · `logging_setup` · `logprobs` (a JSON integer field's, a one-token answer's, a written number code's or a written number's distribution from token logprobs — the number reader's branch tree resolves unwritten digits by continuation readouts —, or a written answer's per-token probabilities; stdlib) · `net` (SSRF guard, `fetch_url`, locality check, a dotted-host check, a FastAPI error's `detail`) · `phrasing` (`or_list` / `plural` for caller-facing sentences; stdlib) · `pii` (pattern PII finder) · `postgres` (a quoted DSN, the asyncpg pool owner usable from any event loop, DDL under an advisory lock, `TIMESTAMPTZ` ↔ ISO; asyncpg in its extra) · `processed_store` (Gmail dedup) · `signals` (signals sidecar wire + client) · `textops` (Claude-Code-style file edits) · `trino` (`TrinoClient`, SELECT-only by default) · `validation` (a pydantic `ValidationError` as one sentence per problem; stdlib) · `vision` (regions, layers, `ArtifactStore`, `codec` image encoders, OpenCV in its `vision` extra).

Constants: the classifier keeps every tunable, default, threshold and caller-facing wording in its `config.py`, never in the module that reads it (the rule and what stays beside its code: `ai/classifier/CLAUDE.md` § Rules, "Constants live in `config.py`"); a `common` module never imports a service's `config.py` — it keeps its own default and takes a parameter the service fills from there.

## Result shapes declared beside the producer

Every structured result a service returns has a shape declared next to its producer (a decorator), registered under the key consumers look it up by, served by an endpoint, and checked by a test that runs the real producer (failing on an undeclared key, a missing required key or a wrong value). Adding a producer or a key updates its declaration in the same change. Today: the classifier's `@describes` / `@result_spec` / `@answer_spec` (each answer type, with `HITS_DETAIL` / `LABEL_DETAIL` for `detail.answer` and `units.detail.UNIT_DETAIL` for `detail.unit`, served by `GET /answer-types`; `ai/classifier/CLAUDE.md`) and route-policy's `@declares(OutputSpec)` (`ai/route-policy/CLAUDE.md`). The `detail` sub-schemas in `route-policy.schemas.json` (each vote's, from `OutputSpec`) and `classifier.schemas.json` (each criterion type's, from `ResultSpec`, `answer_detail`, from `HITS_DETAIL` / `LABEL_DETAIL`, `unit_detail`, from `UNIT_DETAIL`, and each OpenCV detector's `measurements`, from `DetectorSpec`) are generated from these declarations (§ Postman collections), so a declaration change regenerates them.

## `ai/AI_INFRA.md` stays in sync

When a `docker-compose.*.yml` under `ai/` is added, renamed or removed, or its services / ports / cross-service dependencies change, update [`ai/AI_INFRA.md`](ai/AI_INFRA.md) in the same change — the single source of truth for how the stacks fit: the **Compose files** row (compose file + README, create one if missing), the Mermaid **Flow diagram** node plus an edge per runtime dependency, **Ports at a glance**, and the "Reading the diagram" bullets if it joins the public path (Cloudflare → oauth2-proxy → …).

## Postman collections

Every `ai/` service with an HTTP API ships a Postman v2.1 collection beside its docs, modelled on sandbox-runner's (collection-level bearer auth on a `virtual master key` variable, a base-URL variable, one `item` per endpoint with a real body, an `MCP` subfolder for JSON-RPC), and a JSON Schema for every endpoint's request and response bodies (below).

| Service | Collection | Endpoints doc (same folder) |
|---|---|---|
| sandbox-runner | `ai/sandbox/sandbox-runner.postman_collection.json` | `ENDPOINTS.md` |
| interceptor | `ai/interceptor/interceptor.postman_collection.json` | `INTERCEPTOR.md` |
| classifier | `ai/classifier/classifier.postman_collection.json` | `API.md` |
| detector | `ai/detector/detector.postman_collection.json` | `DETECTOR.md` |
| roofix bridge | `ai/roofix/roofix.postman_collection.json` | `ROOFIX.md` |
| kokoro (TTS) | `ai/kokoro/kokoro.postman_collection.json` | `KOKORO.md` |
| madlad (translate) | `ai/madlad/madlad.postman_collection.json` | `MADLAD.md` |
| litellm proxy | `ai/litellm/litellm.postman_collection.json` | `LITELLM.md`, `LITELLM_MCP.md` |
| vllm (per model) | `ai/vllm/vllm.postman_collection.json` | `VLLM.md` |
| llama-server | `ai/llama/llama.postman_collection.json` | `LLAMA.md` |
| searxng | `ai/searxng/searxng.postman_collection.json` | `SEARXNG.md` |
| open-terminal | `ai/open-terminal/open-terminal.postman_collection.json` | `OPEN_TERMINAL.md` |
| supabase | `ai/supabase/supabase.postman_collection.json` | `SUPABASE.md` |
| route-policy | `ai/route-policy/route-policy.postman_collection.json` | `ROUTE_POLICY.md` |
| signals | `ai/signals/signals.postman_collection.json` | `SIGNALS.md` |

Open WebUI is omitted on purpose (a UI; its traffic is LiteLLM's).

**Request and response schemas.**

- **The file:** every endpoint in a collection (method + path; each MCP tool, keyed `MCP <tool>`, and each other JSON-RPC method) has an entry in `<collection-stem>.schemas.json` beside it. An entry holds a JSON Schema (draft 2020-12) for its request body when it takes one, and one per response status with a body: the success status, plus each error whose body is more than `{"detail": "<str>"}` (the generic error bodies are named once, in the collection's `info.description`). A non-JSON response names its content type, and SSE gets a schema per `data:` payload. A status that answers more than one content type (JSON, or `text/event-stream` when the request streams) lists one body per content type, as a `request` may. Format: `common.apidocs.schemas`.
- **Our services' schemas** are exhaustive and closed (`additionalProperties: false`).
- **Upstream servers' schemas** (vLLM, llama.cpp, LiteLLM, SearXNG, Supabase, Open Terminal) cover the fields this stack uses, are open, and carry a `$comment` naming the upstream spec and image tag. An image-tag bump re-checks them.
- **Generated entries:** entries whose `$comment` says `generated from …` come from the code (Pydantic models, route-policy's `OutputSpec`, the classifier's `ResultSpec` / `DetectorSpec`, FastMCP tool signatures). They are rewritten by the service's `test_api_schemas.py` run with `API_SCHEMAS_UPDATE=1`; never hand-edit one.
- **The displayed copies:** `uv run --no-sync python scripts/api_schemas.py render` copies every entry into the description of its endpoint's first Postman item (a final `#### Schemas` section; sibling items point to it) and into `<doc-stem>_SCHEMAS.md`, a generated file beside the endpoint doc (`ROUTE_POLICY.md` → `ROUTE_POLICY_SCHEMAS.md`; one `##` section per endpoint), which the doc links to from a generated `## Request and response schemas` block between `<!-- api-schemas:begin -->` / `<!-- api-schemas:end -->`. Each schema is shown with its `$ref`s inlined — unless that would exceed `INLINE_LIMIT` (64 KiB, `common.apidocs.render`; today only the classifier's two job responses): such a block keeps its `$ref`s plus a `Uses:` line naming every definition it reaches, and each of those definitions is shown once per service, in a final `## Definitions` section of the `*_SCHEMAS.md` (`### <name>`, anchored `def-<name>`, which `Uses:` links to) and a final `#### Schema definitions` section of the collection's `info.description`. Never edit any of these copies.

**Keep them in sync with the code.** An endpoint added, renamed or removed, or a change to its request / response shape, path or query params, auth or headers, updates its collection in the SAME change:
1. Add / update / remove the `item` (or its `MCP` subfolder); `url.path`, `method`, `header`, `body.raw` match the code exactly (valid JSON for the current Pydantic model), and update the endpoint's entry in `<collection-stem>.schemas.json`, then run `scripts/api_schemas.py render`.
2. **Path parameters use `:name`, never `{{name}}`**, in both `url.raw` and `url.path`, with a `url.variable` entry per parameter (`{"key", "value": "", "description"}`) and a matching top-level collection `variable` as the default. The leading host variable (`{{litellm}}`, `{{kokoro}}`, …) is the only `{{…}}` allowed in `url.raw`; headers, bodies, query values and auth may use `{{…}}`.
3. The `description` says what it does, returns and which errors it can give, naming its doc section.
4. A new variable gets a top-level `variable` with a `description`; a routing change updates the base-URL variable and `info.description`'s auth note.
5. A new HTTP service gets `{service}.postman_collection.json` and `{service}.schemas.json` beside its docs, and a row above.

The `*.md` endpoint doc, the collection and the schemas file must agree; when they don't, the code is authoritative and all are corrected.

**Tests.**

- `unit-tests/apidocs/` checks every collection against its schemas file:
  - an entry for every endpoint and none extra;
  - valid draft-2020-12 schemas, and in our services `additionalProperties` stated on every object;
  - every request body in the collection validates (items in an entry's `invalid_examples` must fail);
  - the rendered copies are current, and the collection is in the canonical JSON form (`scripts/api_schemas.py normalise`).
- Each service's `test_api_schemas.py`:
  - checks its generated entries are current;
  - validates real responses from its in-process harness against the schemas.

## Testing

- Layout: `unit-tests/<service>/` per service and `shared/common/tests/`; `unit-tests/apidocs` (every collection against its schemas, § Postman collections) runs in its own process like the rest. No `make test`; one shared workspace `.venv`.
- Run each suite in **its own pytest process** (`unit-tests/classifier` and `unit-tests/detector` both ship a top-level `config.py`): `UV_LINK_MODE=copy uv run --no-sync python -m pytest unit-tests/<suite> -q -p no:cacheprovider`; the classifier / detector suites add `--with pytest --package classifier|detector`. Per-suite commands: each stack's guide and CLAUDE.md.
- Postgres-backed tests (classifier, route-policy, `common.jobs`, `common.postgres`) **skip** without `TEST_POSTGRES_DSN` — an admin DSN on which each session creates and drops its own database. A run that skipped them has not passed.
- Never `uv sync --package X` (it prunes the shared venv); use `--no-sync`. `UV_LINK_MODE=copy` fixes hardlink errors.
- File size (advisory, never blocks): `uv run --no-sync python scripts/check_sizes.py [--tests] [<path>...]` lists Python source over 500 lines (consider splitting) and over 800 (split it into a same-name package by responsibility, not into halves); it always exits 0.
- SQL placement (advisory, never blocks): `uv run --no-sync python scripts/check_sql.py [--tests] [<path>...]` (default `ai/classifier`) lists every SQL statement (a string that opens with `SELECT`, `INSERT INTO`, `UPDATE … SET`, `DELETE FROM`, DDL, …) written outside a file named `queries.py` and `common.postgres`; it always exits 0. The classifier's rule is stricter: a store's SQL — statements, filter predicates, grouping columns — lives in its own package's `queries.py` (`usage/queries.py` today; `references/store.py`'s statements, which it still reports, move in the restructure), and a fragment is the reviewer's to catch.
- The widget has no tests; verify by running it.
