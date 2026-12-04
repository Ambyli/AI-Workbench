"""common.apidocs — Postman collections and their endpoint JSON Schemas.

Built on small in-memory collections and schemas files in ``tmp_path``
(laid out like ``ai/<stack>/``); the repo's real collections are
``unit-tests/apidocs``'s.
"""

from __future__ import annotations

import json
import pathlib
import re
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Dict, Optional

import pytest

from common.apidocs import generate, postman, render, schemas
from common.apidocs.schemas import SchemaFileError

# ---------------------------------------------------------------------------
# Fixture builders
# ---------------------------------------------------------------------------


def _item(name: str, method: str, path: str, *, body: Any = None, description: str = "",
          host: str = "{{base}}", query: str = "") -> Dict[str, Any]:
    segments = [s for s in path.strip("/").split("/") if s]
    req: Dict[str, Any] = {"method": method, "header": [],
                           "url": {"raw": f"{host}{path}{query}", "host": [host], "path": segments}}
    if body is not None:
        req["header"] = [{"key": "Content-Type", "value": "application/json"}]
        req["body"] = {"mode": "raw", "raw": body if isinstance(body, str) else json.dumps(body),
                       "options": {"raw": {"language": "json"}}}
    if description:
        req["description"] = description
    return {"name": name, "request": req, "response": []}


def _collection(*items: Dict[str, Any], variables: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    return {"info": {"name": "t", "description": "A test collection.",
                     "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
            "variable": [{"key": k, "value": v} for k, v in (variables or {"base": "http://x"}).items()],
            "item": list(items)}


def _rpc(method: str, params: Any = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        out["params"] = params
    return out


OBJ = {"type": "object", "additionalProperties": False}


def _service(root: pathlib.Path, stem: str, collection: Dict[str, Any], endpoints: Dict[str, Any], *,
             defs: Optional[Dict[str, Any]] = None, doc: Optional[str] = None, newline: str = "\n") -> pathlib.Path:
    """Write ai/<stem>/<stem>.postman_collection.json + .schemas.json; return the schemas path."""
    folder = root / "ai" / stem
    folder.mkdir(parents=True, exist_ok=True)
    postman.write_text(folder / f"{stem}.postman_collection.json", postman.dumps(collection, newline))
    data: Dict[str, Any] = {"$comment": "test", "service": stem}
    if doc:
        data["doc"] = doc
    if defs:
        data["$defs"] = defs
    data["endpoints"] = endpoints
    path = folder / f"{stem}.schemas.json"
    schemas.dump_schemas(data, path)
    return path


# ---------------------------------------------------------------------------
# postman
# ---------------------------------------------------------------------------


def test_dumps_is_canonical_and_keeps_the_newline_style(tmp_path):
    doc = {"b": "é — ✓", "a": [1, {"x": None}]}
    assert postman.dumps(doc) == json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    assert postman.dumps(doc, "\r\n").count("\r\n") == postman.dumps(doc).count("\n")
    path = tmp_path / "c.json"
    path.write_bytes(b'{"b":"\\u00e9 \\u2014 \\u2713","a":[1,{"x":null}]}\r\n')
    assert postman.dump(json.loads(path.read_text("utf-8")), path) is True
    written = path.read_bytes()
    assert b"\r\n" in written and written.replace(b"\r\n", b"").count(b"\n") == 0
    assert "é — ✓" in written.decode("utf-8")
    assert postman.dump(json.loads(written.decode("utf-8")), path) is False      # already canonical
    with pytest.raises(ValueError):
        postman.dumps(doc, "\r")


def test_requests_walk_folders_in_order_with_labels():
    collection = _collection(
        _item("health", "GET", "/health"),
        {"name": "MCP", "item": [_item("list", "POST", "/mcp/", body=_rpc("tools/list")),
                                 {"name": "deep", "item": [_item("call", "POST", "/mcp/", body=_rpc("ping"))]}]},
    )
    found = list(postman.requests(collection))
    assert [r.label for r in found] == ["health", "MCP / list", "MCP / deep / call"]
    assert [r.method for r in found] == ["GET", "POST", "POST"]


@pytest.mark.parametrize("item, key", [
    (_item("a", "get", "/v1/x/:id/items", query="?limit=1"), "GET /v1/x/:id/items"),
    (_item("b", "POST", "/v1/x/run", body={"a": 1}), "POST /v1/x/run"),
    (_item("c", "POST", "/v1/x/mcp/", body=_rpc("tools/call", {"name": "create", "arguments": {}})), "MCP create"),
    (_item("d", "POST", "/v1/x/mcp/", body=_rpc("initialize", {"protocolVersion": "2025-06-18"})),
     "MCP initialize"),
    (_item("e", "POST", "/v1/x/mcp/", body=_rpc("tools/list")), "MCP tools/list"),
    (_item("f", "POST", "/mcp/", body='{"jsonrpc": "2.0", "id": {{n}}, "method": "tools/call", '
                                      '"params": {"name": "{{tool}}x"}}'), "MCP {{tool}}x"),
    ({"name": "g", "request": "http://host:8000/health?verbose=1"}, "GET /health"),
    ({"name": "h", "request": {"method": "DELETE", "url": "{{base}}/jobs/:id"}}, "DELETE /jobs/:id"),
])
def test_endpoint_key(item, key):
    assert postman.endpoint_key(item) == key


def test_the_host_is_not_part_of_the_key():
    a = _item("a", "POST", "/v1/audio/speech", body={"x": 1}, host="{{kokoro}}")
    b = _item("b", "POST", "/v1/audio/speech", body={"x": 1}, host="{{litellm}}")
    assert postman.endpoint_key(a) == postman.endpoint_key(b) == "POST /v1/audio/speech"


def test_resolve():
    values = {"virtual master key": "sk-1", "id": "42"}
    assert postman.resolve("{{virtual master key}}/{{id}}", values) == "sk-1/42"
    assert postman.resolve("{{$guid}}", {}) == postman.DYNAMIC_VARIABLES["$guid"]
    with pytest.raises(KeyError, match="nope"):
        postman.resolve("{{nope}}", values)
    assert postman.resolve("{{nope}}", values, strict=False) == "{{nope}}"
    # JSX inside a body's source code is not a variable, strict or not.
    jsx = "style={{padding: '2rem', fontFamily: 'system-ui'}}"
    assert postman.resolve(jsx, values) == jsx


def test_variables_skip_disabled_and_stringify():
    collection = _collection()
    collection["variable"] = [{"key": "a", "value": "x"}, {"key": "b", "value": 3},
                              {"key": "c", "value": "y", "disabled": True}]
    assert postman.variables(collection) == {"a": "x", "b": "3"}


def test_body_raw_json_text_and_forms():
    raw = _item("a", "POST", "/x", body='{"id": "{{id}}", "n": {{n}}}')
    parsed = postman.body(postman.Request(raw), {"id": "abc", "n": "3"})
    assert (parsed.content_type, parsed.value) == ("application/json", {"id": "abc", "n": 3})
    assert postman.body(postman.Request(_item("b", "GET", "/x"))) is None
    text = {"name": "t", "request": {"method": "POST", "url": "{{base}}/t",
                                     "body": {"mode": "raw", "raw": "hello {{who}}"}}}
    assert postman.body(text, {"who": "you"}) == postman.Body("text/plain", "hello you")
    form = {"name": "f", "request": {"method": "POST", "url": "{{base}}/f", "body": {"mode": "formdata", "formdata": [
        {"key": "file", "type": "file", "src": "docs/a.pdf"},
        {"key": "file", "type": "file", "src": ["b.png", "c.png"]},
        {"key": "model", "type": "text", "value": "{{m}}"},
        {"key": "off", "type": "text", "value": "x", "disabled": True},
    ]}}}
    parsed = postman.body(form, {"m": "qwen"})
    assert parsed.content_type == "multipart/form-data"
    assert parsed.value == {"file": ["docs/a.pdf", "b.png c.png"], "model": "qwen"}
    encoded = {"name": "u", "request": {"method": "POST", "url": "{{base}}/u",
                                        "body": {"mode": "urlencoded", "urlencoded": [{"key": "q", "value": "1"}]}}}
    assert postman.body(encoded) == postman.Body("application/x-www-form-urlencoded", {"q": "1"})
    with pytest.raises(ValueError):
        postman.body(_item("bad", "POST", "/x", body='{"a": '))


def test_mcp_instance():
    call = _item("c", "POST", "/mcp/", body=_rpc("tools/call", {"name": "run", "arguments": {"code": "{{c}}"}}))
    assert postman.mcp_instance(call, {"c": "print(1)"}) == {"code": "print(1)"}
    bare = _item("c", "POST", "/mcp/", body=_rpc("tools/call", {"name": "list_jobs"}))
    assert postman.mcp_instance(bare) == {}
    assert postman.mcp_instance(_item("l", "POST", "/mcp/", body=_rpc("tools/list"))) is None
    init = _item("i", "POST", "/mcp/", body=_rpc("initialize", {"protocolVersion": "1"}))
    assert postman.mcp_instance(init) == {"protocolVersion": "1"}


def test_descriptions_in_both_forms():
    plain: Dict[str, Any] = {}
    postman.set_description(plain, "a")
    assert plain == {"description": "a"} and postman.get_description(plain) == "a"
    rich = {"description": {"content": "x", "type": "text/markdown"}}
    postman.set_description(rich, "b")
    assert rich["description"] == {"content": "b", "type": "text/markdown"}


# ---------------------------------------------------------------------------
# schemas: structure, same_as, standalone
# ---------------------------------------------------------------------------


def _endpoints_ok() -> Dict[str, Any]:
    return {
        "GET /health": {"responses": {"200": {"content_type": "application/json",
                                              "schema": {"$ref": "#/$defs/status"}}}},
        "POST /run": {"request": {"content_type": "application/json",
                                  "schema": {**OBJ, "required": ["code"], "properties": {"code": {"type": "string"}}}},
                      "responses": {"200": {"content_type": "application/json", "schema": OBJ},
                                    "204": {"description": "nothing to run"},
                                    "503": {"content_type": "text/plain"}},
                      "invalid_examples": ["run (bad)"]},
        "MCP run": {"arguments": {**OBJ, "properties": {}}, "result": OBJ},
    }


DEFS = {"status": {**OBJ, "required": ["status"], "properties": {"status": {"const": "ok"}}}}


def test_load_schemas_reads_entries_and_bodies(tmp_path):
    path = _service(tmp_path, "svc", _collection(), _endpoints_ok(), defs=DEFS)
    sf = schemas.load_schemas(path)
    assert sf.service == "svc" and list(sf.endpoints) == ["GET /health", "POST /run", "MCP run"]
    assert sf.collection_path.name == "svc.postman_collection.json"
    run = sf.endpoints["POST /run"]
    assert [b.content_type for b in run.requests()] == ["application/json"]
    assert run.request_for("application/json") is not None and run.request_for("text/plain") is None
    responses = run.responses()
    assert responses["204"].content_type is None and responses["503"].schema is None
    assert run.invalid_examples == ("run (bad)",)
    assert sf.endpoints["MCP run"].is_mcp
    labels = [label for label, _ in sf.schemas()]
    assert labels == ["$defs/status", "GET /health response 200", "POST /run request application/json",
                      "POST /run response 200", "MCP run arguments", "MCP run result"]


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d.update(service="other"), "`service` must be 'svc'"),
    (lambda d: d.update(extra=1), "unknown top-level keys"),
    (lambda d: d["endpoints"]["GET /health"].update(oops=1), "unknown keys"),
    (lambda d: d["endpoints"]["GET /health"]["responses"].update({"2xx": {}}), "3-digit"),
    (lambda d: d["endpoints"]["GET /health"]["responses"].update({"201": {"content_type": "application/json"}}),
     "needs a `schema`"),
    (lambda d: d["endpoints"]["POST /run"]["request"].pop("content_type"), "needs `content_type`"),
    (lambda d: d["endpoints"]["MCP run"].pop("result"), "needs `result`"),
    (lambda d: d["endpoints"].update({"health": {"responses": {"200": {}}}}), "'<METHOD> /<path>'"),
    (lambda d: d["endpoints"]["GET /health"].update(responses={}), "non-empty"),
    (lambda d: d["endpoints"]["GET /health"]["responses"].update({"200": []}), "must not be empty"),
    (lambda d: d["endpoints"]["GET /health"]["responses"].update(
        {"200": [{"content_type": "application/json", "schema": OBJ}, {"description": "nothing"}]}),
     "every body names its `content_type`"),
    (lambda d: d["endpoints"]["GET /health"]["responses"].update(
        {"200": [{"content_type": "text/plain"}, {"content_type": "text/plain"}]}), "appears twice"),
    (lambda d: d["endpoints"]["POST /run"].update(
        request=[{"content_type": "application/json", "schema": OBJ}, {"content_type": "application/json",
                                                                       "schema": OBJ}]), "appears twice"),
    (lambda d: d["endpoints"]["GET /health"]["responses"].update(
        {"200": [{"content_type": "application/json"}, {"content_type": "text/event-stream"}]}),
     "needs a `schema`"),
])
def test_load_schemas_refuses_a_bad_structure(tmp_path, mutate, message):
    path = _service(tmp_path, "svc", _collection(), _endpoints_ok(), defs=DEFS)
    data = json.loads(path.read_text("utf-8"))
    mutate(data)
    schemas.dump_schemas(data, path)
    with pytest.raises(SchemaFileError, match=message):
        schemas.load_schemas(path)


CHUNK = {**OBJ, "required": ["delta"], "properties": {"delta": {"type": "string"}}}


def _streaming_endpoints() -> Dict[str, Any]:
    endpoints = _endpoints_ok()
    endpoints["POST /chat"] = {
        "request": {"content_type": "application/json", "schema": {**OBJ, "properties": {"stream": {"type": "boolean"}}}},
        "responses": {
            "200": [{"content_type": "application/json", "description": "the whole answer",
                     "schema": {"$ref": "#/$defs/status"}},
                    {"content_type": "text/event-stream", "description": "each `data:` payload",
                     "schema": CHUNK}],
            "204": {"description": "no body"},
        },
    }
    return endpoints


def test_a_status_may_list_one_body_per_content_type(tmp_path):
    path = _service(tmp_path, "svc", _collection(), _streaming_endpoints(), defs=DEFS)
    chat = schemas.load_schemas(path).endpoints["POST /chat"]
    # responses() keeps its one-body-per-status shape: the first of a list.
    assert chat.responses()["200"].content_type == "application/json"
    assert [b.content_type for b in chat.response_bodies("200")] == ["application/json", "text/event-stream"]
    assert chat.response_bodies("404") == []
    assert chat.response_for("200", "text/event-stream").schema == CHUNK
    assert chat.response_for("200", "text/plain") is None and chat.response_for("204", "text/plain") is None
    assert [(s, b.content_type) for s, b in chat.all_responses()] == [
        ("200", "application/json"), ("200", "text/event-stream"), ("204", None)]
    labels = [label for label, _ in chat.schemas()]
    assert labels == ["request application/json", "response 200 application/json", "response 200 text/event-stream"]
    assert chat.standalone(chat.response_for("200", "application/json").schema)["$defs"] == DEFS
    text = render.endpoint_markdown(chat)
    json_at = text.index("Response `200` (`application/json`) — the whole answer:")
    sse_at = text.index("Response `200` (`text/event-stream`) — each `data:` payload:")
    assert json_at < sse_at < text.index("Response `204`: no body.")
    assert text[sse_at:].split("```json\n", 1)[1].startswith("{\n  \"type\": \"object\"")


def test_a_no_body_response_says_no_body_once():
    line = render._line
    assert line("Response `204`", schemas.Body(None, None, "no body")) == "Response `204`: no body."
    assert line("Response `204`", schemas.Body(None, None, "No body.")) == "Response `204`: no body."
    assert line("Response `200`", schemas.Body(None, None, "no body: the engine is up")) == \
        "Response `200`: no body — the engine is up."
    assert line("Response `204`", schemas.Body(None, None, "nothing to run")) == \
        "Response `204`: no body — nothing to run."
    assert line("Response `204`", schemas.Body(None, None, "nobody home")) == "Response `204`: no body — nobody home."
    assert line("Response `200`", schemas.Body("text/plain", None, "no body yet")) == \
        "Response `200` (`text/plain`) — no body yet."


def test_same_as_within_and_across_files(tmp_path):
    _service(tmp_path, "base", _collection(), _endpoints_ok(), defs=DEFS)
    path = _service(tmp_path, "proxy", _collection(), {
        "GET /v1/base/health": {"same_as": "base: GET /health"},
        "GET /again": {"same_as": "GET /v1/base/health"},
    })
    sf = schemas.load_schemas(path)
    borrowed = sf.endpoints["GET /v1/base/health"]
    assert borrowed.same_as == "base: GET /health" and borrowed.source == "base: GET /health"
    assert "status" in borrowed.defs            # the target file's $defs travel with it
    again = sf.endpoints["GET /again"]
    assert again.source == "base: GET /health"
    (label, schema), = list(borrowed.schemas())
    assert schema["$defs"] == DEFS
    assert list(sf.schemas()) == []           # borrowed schemas are checked in their own file


def test_same_as_errors(tmp_path):
    path = _service(tmp_path, "loop", _collection(), {"GET /a": {"same_as": "GET /b"},
                                                     "GET /b": {"same_as": "GET /a"}})
    with pytest.raises(SchemaFileError, match="cycle"):
        schemas.load_schemas(path)
    path = _service(tmp_path, "lost", _collection(), {"GET /a": {"same_as": "nowhere: GET /a"}})
    with pytest.raises(SchemaFileError, match="0 files named nowhere"):
        schemas.load_schemas(path)
    path = _service(tmp_path, "gone", _collection(), {"GET /a": {"same_as": "GET /missing"}})
    with pytest.raises(SchemaFileError, match="no such entry"):
        schemas.load_schemas(path)


def test_standalone_flattens_what_it_reaches():
    defs = {"a": {"$ref": "#/$defs/b"}, "b": {"type": "string"}, "unused": {"type": "null"},
            "gen": {"type": "object", "additionalProperties": False,
                    "properties": {"x": {"$ref": "#/$defs/Inner"}},
                    "$defs": {"Inner": {"type": "integer"}}}}
    out = schemas.standalone({"properties": {"p": {"$ref": "#/$defs/a"}, "q": {"$ref": "#/$defs/gen"}}}, defs)
    assert set(out["$defs"]) == {"a", "b", "gen", "Inner"}
    assert "$defs" not in out["$defs"]["gen"]
    own = schemas.standalone({"$defs": {"x": {"type": "string"}}, "$ref": "#/$defs/x"}, {"x": {"type": "number"}})
    assert own["$defs"] == {"x": {"type": "string"}}                       # its own definition wins
    with pytest.raises(SchemaFileError, match="names no definition"):
        schemas.standalone({"$ref": "#/$defs/missing"}, defs)
    with pytest.raises(SchemaFileError, match="unsupported"):
        schemas.standalone({"$ref": "other.json#/x"}, defs)
    clash = {"g1": {"$defs": {"I": {"type": "string"}}}, "g2": {"$defs": {"I": {"type": "number"}}}}
    with pytest.raises(SchemaFileError, match="defined twice"):
        schemas.standalone({"allOf": [{"$ref": "#/$defs/g1"}, {"$ref": "#/$defs/g2"}]}, clash)


def test_walk_never_treats_a_property_name_as_a_keyword():
    schema = {"type": "object", "title": "T", "properties": {"title": {"type": "string", "title": "Title"},
                                                             "type": {"enum": ["object"]}},
              "anyOf": [{"type": "object", "properties": {}}], "enum": [{"type": "object"}]}
    paths = [p for p, _ in schemas.walk(schema)]
    assert ("properties", "title") in paths and ("anyOf", 0) in paths
    assert not any(p and p[0] == "enum" for p in paths)
    assert schemas.open_objects(schema) == ["/", "/anyOf/0"]


# ---------------------------------------------------------------------------
# schemas: check_schema / validate (jsonschema)
# ---------------------------------------------------------------------------


def test_check_schema():
    assert schemas.check_schema({"type": "object", "additionalProperties": False}) == []
    assert schemas.check_schema({"type": "frobnicate"})
    assert schemas.check_schema({"$ref": "#/$defs/x"}) == ["$ref '#/$defs/x' does not resolve inside the schema"]


SECRET = "my SSN is 523-45-6789"


def test_validate_reports_paths_and_rules_never_values():
    schema = {"type": "object", "additionalProperties": False, "required": ["id", "messages"],
              "properties": {"id": {"type": "string", "format": "uuid"},
                             "messages": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                                     "properties": {"content": {"type": "integer"}}}},
                             "route": {"anyOf": [{"enum": ["a", "b"]}, {"type": "null"}]}}}
    errors = schemas.validate(schema, {"id": SECRET, "messages": [{"content": SECRET, SECRET[:6]: 1}],
                                       "route": SECRET})
    text = "\n".join(errors)
    assert "523-45-6789" not in text
    assert "$.id: is not a valid uuid" in errors
    assert "$.messages[0].content: is string, expected \"integer\"" in errors
    assert "$.messages[0]: has undeclared properties: 'my SSN'" in errors
    assert any(e.startswith("$.route: matches no anyOf branch (closest:") for e in errors)
    assert schemas.validate(schema, {"id": "6f0e8c1e-8f7e-4c55-9a39-0f3f7ab5d001", "messages": []}) == []
    assert schemas.validate(schema, {"messages": []}) == ["$: missing required 'id'"]
    composed = {"type": "object", "allOf": [{"properties": {"a": {}}}], "unevaluatedProperties": False}
    assert schemas.validate(composed, {"a": SECRET, "b": SECRET}) == ["$: has undeclared properties: 'b'"]


def test_json_path():
    assert schemas.json_path(["votes", 0, "detail", "a-b"]) == '$.votes[0].detail["a-b"]'


# ---------------------------------------------------------------------------
# render
# ---------------------------------------------------------------------------


def test_display_schema_inlines_refs_and_drops_title_keywords_only():
    schema = {"title": "Root", "type": "object", "properties": {
        "title": {"type": "string", "title": "Title"},
        "child": {"$ref": "#/$defs/Child", "description": "the child"},
        "tree": {"$ref": "#/$defs/Node"}},
        "$defs": {"Child": {"title": "Child", "type": "integer", "description": "an int"},
                  "Node": {"type": "object", "properties": {"kids": {"type": "array", "items": {"$ref": "#/$defs/Node"}}}}}}
    out = render.display_schema(schema)
    assert "title" not in out and out["properties"]["title"] == {"type": "string"}
    assert out["properties"]["child"] == {"type": "integer", "description": "the child"}
    # A recursive definition stays a reference, kept once under $defs.
    assert out["properties"]["tree"]["properties"]["kids"]["items"] == {"$ref": "#/$defs/Node"}
    assert set(out["$defs"]) == {"Node"}


def test_format_json_keeps_flat_values_on_one_line():
    value = {"type": "object", "required": ["id", "version"],
             "properties": {"id": {"type": "string"}, "tags": {"type": ["string", "null"], "enum": ["a", None]},
                            "long": {"description": "x" * 120}, "empty": {}}}
    text = render.format_json(value)
    assert json.loads(text) == value
    assert text.splitlines() == [
        "{",
        '  "type": "object",',
        '  "required": ["id", "version"],',
        '  "properties": {',
        '    "id": {"type": "string"},',
        '    "tags": {"type": ["string", "null"], "enum": ["a", null]},',
        '    "long": {',
        f'      "description": "{"x" * 120}"',
        "    },",
        '    "empty": {}',
        "  }",
        "}",
    ]
    assert render.format_json([]) == "[]" and render.format_json("é") == '"é"'


def _collection_for_render() -> Dict[str, Any]:
    return _collection(
        _item("health", "GET", "/health", description="Liveness."),
        _item("run (ok)", "POST", "/run", body={"code": "1"}, description="Run code.\n\nMore prose."),
        _item("run (bad)", "POST", "/run", body={"nope": 1}),
        _item("unlisted", "GET", "/other", description="Untouched."),
        {"name": "MCP", "item": [_item("run tool", "POST", "/mcp/", body=_rpc("tools/call", {"name": "run",
                                                                                          "arguments": {}}))]},
    )


def test_apply_to_collection_is_idempotent_and_touches_only_the_section(tmp_path):
    path = _service(tmp_path, "svc", _collection_for_render(), _endpoints_ok(), defs=DEFS)
    sf = schemas.load_schemas(path)
    collection = _collection_for_render()
    assert render.apply_to_collection(collection, sf) == 4
    reqs = {r.label: postman.get_description(r.request) for r in postman.requests(collection)}
    assert reqs["health"].startswith("Liveness.\n\n#### Schemas\n\nResponse `200` (`application/json`):\n\n```json")
    assert '"const": "ok"' in reqs["health"]
    first = reqs["run (ok)"]
    assert first.startswith("Run code.\n\nMore prose.\n\n#### Schemas\n\nRequest body (`application/json`):")
    assert "Response `204`: no body — nothing to run." in first and "Response `503` (`text/plain`)." in first
    assert reqs["run (bad)"] == "#### Schemas\n\nSee *run (ok)*, the first request of this endpoint."
    assert reqs["unlisted"] == "Untouched."
    assert "Arguments (`params.arguments` of `tools/call`):" in reqs["MCP / run tool"]
    assert "Result (`result.structuredContent`):" in reqs["MCP / run tool"]
    again = json.loads(json.dumps(collection))
    assert render.apply_to_collection(again, sf) == 0 and again == collection
    # An entry that goes away takes its section with it, and nothing else.
    data = json.loads(path.read_text("utf-8"))
    del data["endpoints"]["GET /health"]
    schemas.dump_schemas(data, path)
    assert render.apply_to_collection(collection, schemas.load_schemas(path)) == 1
    assert postman.get_description(next(postman.requests(collection)).request) == "Liveness."


def test_schemas_markdown_is_the_whole_sibling_file(tmp_path):
    path = _service(tmp_path, "svc", _collection(), _endpoints_ok(), defs=DEFS, doc="SVC.md")
    sf = schemas.load_schemas(path)
    assert sf.schemas_doc_path == path.parent / "SVC_SCHEMAS.md"
    text = render.schemas_markdown(sf)
    assert text.startswith("# svc request and response schemas\n\nGenerated from [`svc.schemas.json`]")
    assert "never this one" in text and "Each endpoint's prose: [`SVC.md`](SVC.md)." in text
    assert [line for line in text.splitlines() if line.startswith("## ")] == [
        "## `GET /health`", "## `POST /run`", "## `MCP run`"]
    assert text.endswith("```\n") and "\r" not in text
    assert schemas.load_schemas(_service(tmp_path, "nodoc", _collection(), _endpoints_ok(),
                                         defs=DEFS)).schemas_doc_path is None


def test_apply_to_markdown_writes_only_a_link_block(tmp_path):
    path = _service(tmp_path, "svc", _collection(), _endpoints_ok(), defs=DEFS, doc="SVC.md")
    sf = schemas.load_schemas(path)
    doc = "# Svc\r\n\r\nProse.\r\n"
    once = render.apply_to_markdown(doc, sf)
    assert once == ("# Svc\r\n\r\nProse.\r\n\r\n<!-- api-schemas:begin -->\r\n## Request and response schemas\r\n\r\n"
                    "Every endpoint's request and response JSON Schemas: [`SVC_SCHEMAS.md`](SVC_SCHEMAS.md), "
                    "generated from [`svc.schemas.json`](svc.schemas.json) by `scripts/api_schemas.py render`.\r\n"
                    "<!-- api-schemas:end -->\r\n")
    assert render.apply_to_markdown(once, sf) == once
    # A doc that held the old appendix: only what is between the markers changes.
    edited = once.replace("Prose.", "Prose, edited.").replace("render`.", "render`.\r\n\r\n### `GET /old`") + \
        "\r\nAfter.\r\n"
    replaced = render.apply_to_markdown(edited, sf)
    assert replaced == once.replace("Prose.", "Prose, edited.") + "\r\nAfter.\r\n"
    with pytest.raises(ValueError):
        render.apply_to_markdown("<!-- api-schemas:end -->\n<!-- api-schemas:begin -->\n", sf)
    with pytest.raises(ValueError, match="names no `doc`"):
        render.link_block(schemas.load_schemas(_service(tmp_path, "nodoc", _collection(), _endpoints_ok())))


def test_render_service_check_then_write(tmp_path):
    path = _service(tmp_path, "svc", _collection_for_render(), _endpoints_ok(), defs=DEFS, doc="SVC.md",
                    newline="\r\n")
    folder = path.parent
    (folder / "SVC.md").write_bytes(b"# Svc\r\n")
    collection_path = folder / "svc.postman_collection.json"
    before = collection_path.read_bytes()
    stale = render.render_service(path, check=True)
    assert sorted(p.name for p in stale) == ["SVC.md", "SVC_SCHEMAS.md", "svc.postman_collection.json"]
    assert collection_path.read_bytes() == before and not (folder / "SVC_SCHEMAS.md").exists()   # check writes nothing
    assert len(render.render_service(path)) == 3
    assert render.render_service(path, check=True) == []
    written = collection_path.read_bytes()
    assert b"\r\n" in written and written.replace(b"\r\n", b"").count(b"\n") == 0
    sibling = (folder / "SVC_SCHEMAS.md").read_bytes()
    assert sibling.startswith(b"# svc request and response schemas\r\n")              # the doc's newline style
    assert sibling.replace(b"\r\n", b"").count(b"\n") == 0
    assert b"## Request and response schemas" in (folder / "SVC.md").read_bytes()
    # Each copy going stale on its own is reported, and only it.
    (folder / "SVC_SCHEMAS.md").write_bytes(sibling.replace(b"## `POST /run`", b"## `POST /ran`"))
    assert [p.name for p in render.render_service(path, check=True)] == ["SVC_SCHEMAS.md"]
    (folder / "SVC_SCHEMAS.md").unlink()
    assert [p.name for p in render.render_service(path, check=True)] == ["SVC_SCHEMAS.md"]
    render.render_service(path)
    (folder / "SVC.md").write_bytes((folder / "SVC.md").read_bytes().replace(b"SVC_SCHEMAS.md)", b"X.md)"))
    assert [p.name for p in render.render_service(path, check=True)] == ["SVC.md"]


# -- blocks too large to inline -------------------------------------------------------------------

# `outer` -> `big` -> `leaf` (ten times): inlining repeats `leaf`, so a block
# reaching `big` is large inlined and small with its $refs; `small` is tiny.
BIG_DEFS = {
    "outer": {**OBJ, "title": "Outer", "properties": {"big": {"$ref": "#/$defs/big"}, "also": {"$ref": "#/$defs/leaf"}}},
    "big": {**OBJ, "properties": {f"p{i}": {"$ref": "#/$defs/leaf"} for i in range(10)}},
    "leaf": {"type": "string", "title": "Leaf", "description": "x" * 200},
    "small": {"type": "integer"},
}
BIG_LIMIT = 1000


def _big_endpoints() -> Dict[str, Any]:
    def ok(ref: str) -> Dict[str, Any]:
        return {"responses": {"200": {"content_type": "application/json", "schema": {"$ref": f"#/$defs/{ref}"}}}}
    return {"GET /a": ok("outer"), "GET /b": ok("big"), "GET /c": ok("small")}


def _big_collection() -> Dict[str, Any]:
    collection = _collection(_item("a", "GET", "/a", description="A."), _item("b", "GET", "/b"),
                             _item("c", "GET", "/c"))
    collection["info"]["description"] = "A test collection.\n\n**Error bodies.** The generic ones."
    return collection


def test_a_block_over_the_limit_keeps_its_refs(monkeypatch):
    schema = schemas.standalone({"$ref": "#/$defs/outer"}, BIG_DEFS)
    inlined = render.format_json(render.display_schema(schema))
    size = len(inlined.encode("utf-8"))
    assert size > BIG_LIMIT
    monkeypatch.setattr(render, "INLINE_LIMIT", size)               # at the limit: inlined, as before
    assert render.shown(schema) == render.Shown(inlined)
    assert render.schema_block(schema) == f"```json\n{inlined}\n```"
    monkeypatch.setattr(render, "INLINE_LIMIT", size - 1)           # one byte over: $refs kept
    view = render.shown(schema)
    assert view.text == '{"$ref": "#/$defs/outer"}'
    assert view.uses == ("outer", "big", "leaf")                    # breadth first, transitively, each once
    assert set(view.defs) == {"outer", "big", "leaf"} and "small" not in view.defs
    assert render.display_definition(view.defs["outer"]) == {
        **OBJ, "properties": {"big": {"$ref": "#/$defs/big"}, "also": {"$ref": "#/$defs/leaf"}}}   # no title
    md = render.schema_block(schema)
    assert md.startswith('```json\n{"$ref": "#/$defs/outer"}\n```\n\nUses: [`outer`](#def-outer), '
                         '[`big`](#def-big), [`leaf`](#def-leaf) — too large to show inlined')
    assert md.endswith("each definition is shown once under [Definitions](#definitions).")
    pm = render.schema_block(schema, postman_copy=True)
    assert "Uses: `outer`, `big`, `leaf` — " in pm and "(#def-" not in pm
    assert pm.endswith("under *Schema definitions* at the end of the collection's description.")


def test_definitions_section_lists_each_reached_definition_once(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "INLINE_LIMIT", BIG_LIMIT)
    path = _service(tmp_path, "svc", _big_collection(), _big_endpoints(), defs=BIG_DEFS, doc="SVC.md")
    sf = schemas.load_schemas(path)
    assert list(render.definitions(sf)) == ["big", "leaf", "outer"]  # `small`: only an inlined block uses it
    text = render.schemas_markdown(sf)
    headings = [line for line in text.splitlines() if line.startswith("#")]
    assert headings[-5:] == ["## `GET /c`", "## Definitions", '### <a id="def-big"></a>`big`',
                             '### <a id="def-leaf"></a>`leaf`', '### <a id="def-outer"></a>`outer`']
    endpoints, definitions = text.split("\n## Definitions\n")
    assert endpoints.count("Uses: ") == 2 and "[`outer`]" not in endpoints.split("## `GET /b`")[1]
    assert '"type": "integer"' in endpoints.split("## `GET /c`")[1]                 # under the limit: inlined
    assert definitions.count('"description": "' + "x" * 200) == 1                    # `leaf` once, in its own block
    assert '"title"' not in text
    links = set(re.findall(r"\]\(#(def-[^)]+)\)", text))
    anchors = set(re.findall(r'<a id="(def-[^"]+)"></a>', text))
    assert links == anchors == {"def-outer", "def-big", "def-leaf"}
    monkeypatch.setattr(render, "INLINE_LIMIT", 64 * 1024)
    assert "## Definitions" not in render.schemas_markdown(sf)                       # none over: no section


def test_postman_definitions_section_is_idempotent_and_keeps_the_note(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "INLINE_LIMIT", BIG_LIMIT)
    sf = schemas.load_schemas(_service(tmp_path, "svc", _big_collection(), _big_endpoints(), defs=BIG_DEFS))
    collection = _big_collection()
    note = postman.get_description(collection["info"])
    assert render.apply_to_collection(collection, sf) == 4          # three items + info.description
    info = postman.get_description(collection["info"])
    assert info.startswith(note + "\n\n#### Schema definitions\n\nGenerated from `svc.schemas.json`")
    assert [line for line in info.splitlines() if line.startswith("##### ")] == [
        "##### `big`", "##### `leaf`", "##### `outer`"]
    first = postman.get_description(next(postman.requests(collection)).request)
    assert first.startswith("A.\n\n#### Schemas\n\nResponse `200` (`application/json`):\n\n"
                            '```json\n{"$ref": "#/$defs/outer"}\n```\n\nUses: `outer`, `big`, `leaf` — ')
    again = json.loads(json.dumps(collection))
    assert render.apply_to_collection(again, sf) == 0 and again == collection
    # Nothing over the limit any more: the section goes, the note stays as it was.
    monkeypatch.setattr(render, "INLINE_LIMIT", 64 * 1024)
    assert render.apply_to_collection(collection, sf) == 3
    assert postman.get_description(collection["info"]) == note
    assert "Uses:" not in json.dumps(collection)
    # The {"content": ...} form of a description is kept.
    monkeypatch.setattr(render, "INLINE_LIMIT", BIG_LIMIT)
    rich = _big_collection()
    rich["info"]["description"] = {"content": note, "type": "text/markdown"}
    render.apply_to_collection(rich, sf)
    assert rich["info"]["description"]["type"] == "text/markdown"
    assert rich["info"]["description"]["content"] == info


def test_render_check_catches_a_stale_or_missing_definitions_section(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "INLINE_LIMIT", BIG_LIMIT)
    path = _service(tmp_path, "svc", _big_collection(), _big_endpoints(), defs=BIG_DEFS, doc="SVC.md")
    folder = path.parent
    (folder / "SVC.md").write_text("# Svc\n", encoding="utf-8")
    render.render_service(path)
    assert render.render_service(path, check=True) == []
    sibling, collection_path = folder / "SVC_SCHEMAS.md", folder / "svc.postman_collection.json"
    good_md, good_collection = sibling.read_bytes(), collection_path.read_bytes()
    for broken in (good_md.split(b"\n## Definitions\n")[0] + b"\n",                 # missing
                   good_md.replace(b'"x', b'"y', 1)):                                # stale
        sibling.write_bytes(broken)
        assert [p.name for p in render.render_service(path, check=True)] == ["SVC_SCHEMAS.md"]
    sibling.write_bytes(good_md)
    data = json.loads(good_collection)
    note = postman.get_description(data["info"])
    for broken in (render.strip_section(note, render.POSTMAN_DEFINITIONS_HEADING),   # missing
                   note.replace("##### `leaf`", "##### `leaves`")):                  # stale
        data["info"]["description"] = broken
        collection_path.write_text(postman.dumps(data), encoding="utf-8")
        assert [p.name for p in render.render_service(path, check=True)] == ["svc.postman_collection.json"]
    # A definition reached by nothing over the limit any more: both sections go stale.
    collection_path.write_bytes(good_collection)
    monkeypatch.setattr(render, "INLINE_LIMIT", 64 * 1024)
    assert sorted(p.name for p in render.render_service(path, check=True)) == [
        "SVC_SCHEMAS.md", "svc.postman_collection.json"]


def test_definitions_refuse_one_name_for_two_shapes(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "INLINE_LIMIT", BIG_LIMIT)
    endpoints = _big_endpoints()
    # A generated schema's own $defs may reuse a name the file defines differently.
    endpoints["GET /c"]["responses"]["200"]["schema"] = {
        "$ref": "#/$defs/big", "$defs": {"big": BIG_DEFS["big"],
                                         "leaf": {"type": "string", "description": "y" * 200}}}
    sf = schemas.load_schemas(_service(tmp_path, "svc", _big_collection(), endpoints, defs=BIG_DEFS))
    with pytest.raises(ValueError, match="definition 'leaf' differs between GET /a response 200 and "
                                         "GET /c response 200; rename one"):
        render.definitions(sf)


# ---------------------------------------------------------------------------
# generate
# ---------------------------------------------------------------------------


def test_from_pydantic_states_additional_properties_per_mode():
    from pydantic import BaseModel, ConfigDict

    class Inner(BaseModel):
        model_config = ConfigDict(extra="forbid")
        n: int

    class Outer(BaseModel):
        name: str
        inner: Inner
        extra: Dict[str, Any] = {}

    request = generate.from_pydantic(Outer)
    assert request["$comment"] == f"generated from {Outer.__module__}.{Outer.__qualname__} — do not edit"
    assert request["additionalProperties"] is True                       # extra="ignore": accepted on input
    assert request["$defs"]["Inner"]["additionalProperties"] is False
    assert request["properties"]["extra"]["additionalProperties"] is True
    response = generate.from_pydantic(Outer, mode="serialization", source="pkg.Outer")
    assert response["$comment"] == "generated from pkg.Outer — do not edit"
    assert response["additionalProperties"] is False                     # never emitted on output
    assert schemas.open_objects(request) == [] and schemas.open_objects(response) == []
    assert schemas.check_schema(request) == []
    with pytest.raises(ValueError):
        generate.from_pydantic(Outer, mode="both")


@dataclass(frozen=True)
class _Field:
    description: str
    kind: str
    nullable: bool = False
    when: Optional[str] = None


@dataclass(frozen=True)
class _Spec:
    type: str
    summary: str
    fields: Dict[str, _Field] = field(default_factory=dict)


def test_from_output_spec():
    spec = _Spec("tool_calls", "Tool calls of the exchange.", {
        "called": _Field("Tool names called", "array"),
        "matched": _Field("The first match; null when none", "string", nullable=True),
        "extra": _Field("Context", "object", when="a tool was called"),
    })
    out = generate.from_output_spec(spec, source="pkg.ToolCalls.output")
    assert out["$comment"] == "generated from pkg.ToolCalls.output — do not edit"
    assert out["description"] == "Tool calls of the exchange." and out["additionalProperties"] is False
    assert out["required"] == ["called", "matched"]
    assert out["properties"]["matched"] == {"type": ["string", "null"], "description": "The first match; null when none"}
    assert out["properties"]["extra"] == {"type": "object", "additionalProperties": True,
                                          "description": "Context (present only when a tool was called)"}
    assert schemas.validate(out, {"called": [], "matched": None}) == []
    assert schemas.validate(out, {"called": [], "matched": 3, "x": 1}) == [
        "$.matched: is integer, expected [\"string\", \"null\"]", "$: has undeclared properties: 'x'"]
    with pytest.raises(ValueError, match="unknown kind"):
        generate.field_schema(_Field("x", "list"))


def test_a_string_or_number_kind_is_either_type():
    """A value read as a string or as a number (the classifier's ``detail.answer.value``): the two
    JSON types, plus null when nullable — never a nested list."""
    plain = generate.field_schema(_Field("The value", "string_or_number"))
    assert plain == {"type": ["string", "number"], "description": "The value"}
    nullable = generate.field_schema(_Field("The value", "string_or_number", nullable=True))
    assert nullable == {"type": ["string", "number", "null"], "description": "The value"}
    out = generate.fields_object({"value": _Field("The value", "string_or_number", nullable=True)})
    assert schemas.check_schema(out) == []
    for ok in ("12 Main St", 7.6, 1200, None):
        assert schemas.validate(out, {"value": ok}) == [], ok
    assert schemas.validate(out, {"value": True}) != [] and schemas.validate(out, {"value": []}) != []
    # The table is not shared state: a caller changing one schema's list never changes another's.
    plain["type"].append("boolean")
    assert generate.field_schema(_Field("x", "string_or_number"))["type"] == ["string", "number"]


def test_from_result_and_detector_specs():
    result = SimpleNamespace(type="text", fields={"metric": _Field("Name", "string"), "value": _Field("N", "number")})
    out = generate.from_result_spec(result, source="analysis.text_eval")
    assert out["required"] == ["metric", "value"] and out["description"] == "`detail` of a `text` criterion"
    detector = SimpleNamespace(technique="Laplacian", measurements={
        "variance": SimpleNamespace(unit="variance", description="Laplacian variance")})
    out = generate.from_detector_spec(detector, source="cv.quality.blur")
    assert out["properties"]["variance"] == {"type": "number", "description": "Laplacian variance (unit: variance)"}
    assert "required" not in out and out["additionalProperties"] is False


@dataclass(frozen=True)
class _RefField(_Field):
    ref: Optional[str] = None


def test_a_field_with_a_ref_points_at_its_generated_definition():
    """A nested object declared field by field (the classifier's
    ``detail.answer``): ``ref`` names the ``$defs`` entry, nullable or not;
    a spec without the attribute keeps the open object."""
    answer_detail = generate.fields_object({"label": _Field("The answer", "string"),
                                            "p": _Field("P(pass)", "number", nullable=True)})
    plain = generate.field_schema(_RefField("The typed answer", "object", ref="answer_detail"))
    assert plain == {"$ref": "#/$defs/answer_detail", "description": "The typed answer"}
    when = generate.field_schema(_RefField("The typed answer", "object", when="typed", ref="answer_detail"))
    assert when == {"$ref": "#/$defs/answer_detail", "description": "The typed answer (present only when typed)"}
    nullable = generate.field_schema(_RefField("", "object", nullable=True, ref="answer_detail"))
    assert nullable == {"anyOf": [{"$ref": "#/$defs/answer_detail"}, {"type": "null"}]}
    assert generate.field_schema(_RefField("x", "object")) == generate.field_schema(_Field("x", "object"))
    with pytest.raises(ValueError, match="unknown kind"):
        generate.field_schema(_RefField("x", "dict", ref="answer_detail"))

    detail = generate.fields_object({"answer": _RefField("The typed answer", "object", when="typed",
                                                         ref="answer_detail"),
                                     "maybe": _RefField("Or null", "object", nullable=True, ref="answer_detail")})
    assert detail["required"] == ["maybe"]
    schema = schemas.standalone(detail, {"answer_detail": answer_detail})
    assert schemas.check_schema(schema) == []
    assert schemas.validate(schema, {"answer": {"label": "yes", "p": 0.9}, "maybe": None}) == []
    assert schemas.validate(schema, {"maybe": {"label": "no", "p": None}}) == []
    assert schemas.validate(schema, {"answer": {"label": "yes", "p": 0.9, "x": 1}, "maybe": None}) == [
        "$.answer: has undeclared properties: 'x'"]
    assert schemas.validate(schema, {"answer": None, "maybe": None}) != []


def test_by_discriminator_checks_each_case():
    defs = {"a": {"type": "object", "additionalProperties": False, "required": ["x"],
                  "properties": {"x": {"type": "integer"}}},
            "b": {"type": "object", "additionalProperties": False, "properties": {}}}
    dispatch = generate.by_discriminator("type", "detail", {"a": "#/$defs/a", "b": "#/$defs/b"}, source="pkg.registry")
    vote = {"type": "object", "additionalProperties": False, "required": ["type", "detail"],
            "properties": {"type": {"type": "string"}, "detail": {"type": "object", "additionalProperties": True}},
            "allOf": [{"$ref": "#/$defs/dispatch"}]}
    schema = schemas.standalone(vote, {**defs, "dispatch": dispatch})
    assert schemas.check_schema(schema) == []
    assert schemas.validate(schema, {"type": "a", "detail": {"x": 1}}) == []
    assert schemas.validate(schema, {"type": "b", "detail": {}}) == []
    assert schemas.validate(schema, {"type": "b", "detail": {"x": 1}}) == ["$.detail: has undeclared properties: 'x'"]
    assert schemas.validate(schema, {"type": "a", "detail": {}}) == ["$.detail: missing required 'x'"]
    assert schemas.validate(schema, {"type": "c", "detail": {}}) == ['$.type: is not one of ["a", "b"]']


def test_union_on_checks_each_case_against_the_whole_object():
    defs = {"hits": {"type": "object", "additionalProperties": False, "required": ["type", "count"],
                     "properties": {"type": {"const": "hits"}, "count": {"type": "integer"}}},
            "label": {"type": "object", "additionalProperties": False, "required": ["type", "kind"],
                      "properties": {"type": {"const": "label"}, "kind": {"type": "string"}}}}
    union = generate.union_on("type", {"hits": "#/$defs/hits", "label": "#/$defs/label"},
                              source="pkg.units", description="one unit")
    assert union["$comment"] == "generated from pkg.units — do not edit" and union["description"] == "one unit"
    assert generate.is_generated(union)
    # Stated open at its own level (schemas.open_objects): each case closes the object.
    assert union["additionalProperties"] is True and schemas.open_objects(union) == []
    schema = schemas.standalone({"$ref": "#/$defs/union"}, {**defs, "union": union})
    assert schemas.check_schema(schema) == []
    assert schemas.validate(schema, {"type": "hits", "count": 3}) == []
    assert schemas.validate(schema, {"type": "label", "kind": "yesno"}) == []
    assert schemas.validate(schema, {"type": "hits", "kind": "yesno"}) != []      # the hits case's keys
    assert schemas.validate(schema, {"type": "label", "count": 3}) != []
    assert schemas.validate(schema, {"type": "rating"}) == ['$.type: is not one of ["hits", "label"]']
    assert schemas.validate(schema, {"count": 3}) == ["$: missing required 'type'"]
    assert schemas.validate(schema, [1]) != []


def test_from_mcp_tools():
    tools = [SimpleNamespace(name="run", inputSchema={"type": "object", "properties": {"code": {"type": "string"}},
                                                      "required": ["code"]})]
    out = generate.from_mcp_tools(tools, source="runner.sandbox_mcp.mcp")
    assert out["run"]["$comment"] == "generated from runner.sandbox_mcp.mcp:run — do not edit"
    assert out["run"]["additionalProperties"] is True and tools[0].inputSchema.get("additionalProperties") is None


def test_from_mcp_tools_takes_fastmcp_tools():
    """FastMCP 3's list_tools() lists its own Tool objects: no `inputSchema`,
    the wire schema behind `to_mcp_tool()` (or `parameters`)."""
    closed = {"type": "object", "additionalProperties": False, "properties": {"x": {"type": "string"}}}
    wire = SimpleNamespace(name="a", to_mcp_tool=lambda: SimpleNamespace(inputSchema=closed))
    bare = SimpleNamespace(name="b", parameters={"type": "object", "properties": {}})
    out = generate.from_mcp_tools([wire, bare], source="svc.mcp")
    assert out["a"] == {"$comment": "generated from svc.mcp:a — do not edit", **closed}
    assert out["b"]["additionalProperties"] is True
    with pytest.raises(TypeError, match="no input schema"):
        generate.from_mcp_tools([SimpleNamespace(name="c")], source="svc.mcp")


def test_apply_generated_writes_reports_and_prunes():
    document: Dict[str, Any] = {"$defs": {"old": {"$comment": "generated from gone — do not edit"},
                                          "hand": {"type": "string"}},
                                "endpoints": {"POST /x": {"request": {"content_type": "application/json"},
                                                          "responses": {"200": {}}}}}
    request = {"$comment": "generated from pkg.Req — do not edit", "type": "object"}
    generated = {("endpoints", "POST /x", "request", "schema"): request,
                 ("$defs", "new"): {"$comment": "generated from pkg.New — do not edit"}}
    changed = generate.apply_generated(document, generated)
    assert changed == ["endpoints / POST /x / request / schema", "$defs / new", "$defs / old (removed)"]
    assert document["endpoints"]["POST /x"]["request"] == {"content_type": "application/json", "schema": request}
    assert set(document["$defs"]) == {"hand", "new"}
    assert generate.apply_generated(document, generated) == []
    assert generate.generated_paths(document) == [("$defs", "new"), ("endpoints", "POST /x", "request", "schema")]
