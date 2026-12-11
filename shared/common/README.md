# common

Shared Python utilities for Zeo services. Consumed via uv workspace by every Python project in this repo.

## Modules

| Module | Purpose |
|---|---|
| `common.cdp_interceptor` | Site-agnostic Chrome DevTools Protocol interceptor. Launches Chrome (Windows) or Playwright chromium (Linux/mac), injects a fetch/XHR interceptor, streams captured JSON response bodies to callbacks. See **[src/common/cdp_interceptor/README.md](src/common/cdp_interceptor/README.md)** for CLI usage, Python API, and profile management. |
| `common.chat` | Reading an OpenAI-compatible chat completion (`completion`, its names also exported from the package): `count` (a non-negative int token count, else None), `usage_counts(data)` (`{prompt, cached, completion, reasoning}` from `usage`, vLLM's `*_tokens_details` included), `parse_content(data, index=0)` (the JSON object in a choice's `message.content`), `drop_logprobs(data)` and `refused_top_logprobs(exc)` (vLLM's refusal of a `top_logprobs` over `--max-logprobs`). Stdlib only. Used by `classifier`. |
| `common.correlation` | A request's correlation id across log lines (`context`, its names also exported from the package): `request_id_var` (a `ContextVar`, `"-"` outside a request) and `RequestIDFilter` (stamps it on every log record as `request_id`). Stdlib only. Used by `classifier`. |
| `common.detector` | The client of the open-vocabulary detector service, `ai/detector` (`client`, its names also exported from the package): `detect_page(url, working_image, labels, geometry, *, min_score, timeout_s, max_labels_per_call, stats=None, transport=None)` — the page image to `POST {url}/detect` with the labels in chunks, every box at or above `min_score` back as a `common.vision.Region` in ORIGINAL page pixels; `DetectorStats` (`as_dict(url)`), `DetectorUnavailable` (every failure, one caller-facing sentence about a job) and `url_host(url)` (the URL's `host[:port]`, credentials dropped). Reads no setting. httpx and OpenCV at call time (the `detector` extra). Used by `classifier`. |
| `common.documents` | Load JPEG/PNG/HEIC/HEIF/AVIF/PDF/SVG/TXT/DOCX into one page-oriented shape (`Document` → `Page`s carrying an image, a text layer, or both), detect the kind by magic bytes (the HEIF family by its `ftyp` brands — `image_format`; `ensure_image_support` registers pillow-heif's opener and names a missing decoder), fill missing text with OCR (`RapidOCREngine`, or any object matching the `OCREngine` protocol), and search it (`match_text`: contains / exact / regex / fuzzy). Needs the `documents` extra; `detect` and `textmatch` are pure stdlib. Used by `classifier` (and `detector`, for HEIC/AVIF decode support). See **[src/common/documents/\_\_init\_\_.py](src/common/documents/__init__.py)** for the API tour. |
| `common.env` | `load_env()` — walk-up `.env` loader; `env_flag(name, default)` — a boolean knob (`1` / `true` / `yes` / `on`, any case, trimmed, is True; `default` is the text used when unset); `env_int` / `env_float(name, default, *, minimum, maximum)` — a numeric knob, bounded, a malformed value a `ValueError` (at import: a startup failure). |
| `common.exactness` | `exact(x)` — a number as the exact `Fraction` it was written as (an int / Fraction as is, a float through its shortest decimal, so 7.4 is 37/5; a bool or a non-number is a `ValueError`). Stdlib only. Used by `classifier`. |
| `common.logging_setup` | `setup_logging(name, log_dir, debug)` — file + console handlers with sensible defaults. |
| `common.net` | `validate_url(url, blocked_networks=None)` — the SSRF guard for a caller-supplied URL. Resolves the hostname and refuses the fetch when **any** resolved address falls in a private, loopback, or link-local range (`DEFAULT_BLOCKED_NETWORKS`), raising `BlockedURLError`. On `ai_shared` a URL input is a request to proxy into the private network, so the rule lives here once rather than drifting between services. Deliberately framework-free — it raises, it does not return an `HTTPException` — so each consumer maps the refusal to its own error shape. Also `dotted_host(host)` (an IP literal or a dotted name — no lookup) and `error_detail(response)` (a FastAPI error body's `detail` as a message suffix). Stdlib only. Used by `classifier` and `detector`. |
| `common.phrasing` | `or_list(items)` ("a, b or c") and `plural((singular, plural), count)` for caller-facing sentences. Stdlib only. Used by `classifier`. |
| `common.postgres` | What every asyncpg-backed store repeats (`dsn`, `pool`, `row`, their names also exported from the package): `build_dsn(...)` (a quoted `postgresql://` DSN), `Database` (one asyncpg pool on its own loop, a one-off connection on any other; its size, close timeout and not-configured sentence are parameters), `DatabaseNotConfigured`, `create_schema(conn, lock_name, ddl)` (DDL under an advisory lock), `iso_utc` / `utc_datetime` (a `TIMESTAMPTZ` to / from ISO 8601 UTC). `dsn` / `row` stdlib; `pool` imports asyncpg at call time (the `postgres` extra). Used by `classifier` and `common.jobs.progress_postgres`. |
| `common.validation` | A pydantic `ValidationError` as one `<location>: <message>` sentence per problem, joined with `; `: `format_errors(exc, prefix="")`, `validation_message(exc)` (a request's 400 body) and `format_errors_raw(exc)` (every location segment kept). Stdlib only (pydantic only a type). Used by `classifier`. |
| `common.vision` | Regions and the layers you draw them on. `Region` / `PageGeometry` fix one coordinate contract (regions are always in ORIGINAL page pixels) and `geometry.*` converts between the ≤1000-px working image, the page, PDF points, and the 0–1000 grid a vision model answers on; `slugify_criterion` turns a criterion name into a stable file/id/query handle; `render_svg` / `render_png_layer` / `render_preview` draw the three layer formats; `ArtifactStore` keeps one directory per job (write/list/open/delete/zip, a manifest, a byte cap with a defined drop order, and a TTL sweep that prunes job rows too); `encode_image_to_base64` / `encode_png` / `encode_jpeg` (`codec`) encode a BGR array for a model message or an upload. Stdlib only, except the raster renderers (Pillow) and `codec` (OpenCV, the `vision` extra), each imported at call time. Used by `classifier`. See **[src/common/vision/\_\_init\_\_.py](src/common/vision/__init__.py)** for the API tour. |

## Adding a capability

Any package or module that could plausibly be reused across projects belongs here — not in the project directory that first needs it. See `CLAUDE.md § Shared Python code` for the policy.

1. Create the subpackage under `src/common/<name>/`.
2. Expose the public API from its `__init__.py`.
3. Add tests under `tests/`.
4. If a new external dep is needed, add it to `pyproject.toml`. Consuming projects don't need pyproject changes.

## Local install

Handled by the workspace — from the repo root:

```bash
uv sync
```

Every workspace member gets `common` installed editable.
