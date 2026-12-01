# SPDX-License-Identifier: AGPL-3.0-only
"""OpenAPI tool servers (SPEC §19.7): an HTTP API described by an OpenAPI
document, like the "tool servers" of Open WebUI.

Every operation of the document becomes one tool, in the same shape as an MCP
tool (`name`, `description`, `inputSchema`, `annotations`) plus the call plan
(`openapi`: method, path, where each argument goes). The registry then treats
it exactly like an MCP tool: same sanitising, same ordering, same policy, same
phone approval for write tools.

- tool name: the `operationId` (or `<method>_<path>` without one);
- arguments: the path/query/header parameters and the JSON request body as one
  flat object; a body that is not an object, or whose fields collide with a
  parameter, goes under a single `body` argument;
- risk default: GET/HEAD = read (`readOnlyHint`), every other method = write,
  except a propose/preview step of a two-step action (`registry.is_preview`);
- local `$ref`s (`#/components/...`, `#/definitions/...`) are inlined with a
  depth cap, cycles become an empty schema;
- the base URL typed by the owner is authoritative: the document's `servers`
  are ignored (they could point anywhere, and the SSRF guard vets one origin).

Every request goes through `netguard` (SSRF guard, pinned address, no
redirects) and is size-capped like MCP responses.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlencode, urljoin

from . import netguard, userconn
from .protocol import Endpoint, McpError, _Budget, _read, _send

METHODS = ("get", "head", "post", "put", "patch", "delete")
READ_METHODS = ("get", "head")
PARAM_IN = ("path", "query", "header")
HEADER_RX = re.compile(r"^[A-Za-z0-9-]{1,64}$")
RESERVED_HEADERS = {"host", "content-length", "content-type", "accept", "connection", "authorization",
                    "transfer-encoding", "te", "upgrade", "cookie", "proxy-authorization",
                    # the caller's identity and connector credentials (SPEC §30.6): set by
                    # brain-assist only, never by the model
                    *userconn.RESERVED}
NAME_BAD = re.compile(r"[^A-Za-z0-9_]+")
MAX_REF_DEPTH = 8
MAX_LEVELS = 40
MAX_OPS = 200


def default_spec_url(base: str) -> str:
    return base.rstrip("/") + "/openapi.json"


def spec_url_of(base: str, spec_url: Optional[str]) -> str:
    """Absolute spec URL: empty = `<base>/openapi.json`; a relative path is
    resolved against the base URL."""
    s = (spec_url or "").strip()
    if not s:
        return default_spec_url(base)
    if s.lower().startswith(("http://", "https://")):
        return s
    return urljoin(base.rstrip("/") + "/", s.lstrip("/"))


# ── document → tools ────────────────────────────────────────────────────────

def _pointer(doc: Dict[str, Any], ref: str) -> Any:
    if not ref.startswith("#/"):
        return None
    node: Any = doc
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def resolve(doc: Dict[str, Any], node: Any, level: int = 0, seen: Tuple[str, ...] = ()) -> Any:
    """Inline local `$ref`s. Bounded: at most MAX_REF_DEPTH nested refs and
    MAX_LEVELS levels; a cycle or an external/unknown ref becomes {}."""
    if not isinstance(node, (dict, list)):
        return node
    if level > MAX_LEVELS:
        return {}
    if isinstance(node, list):
        return [resolve(doc, x, level + 1, seen) for x in node[:100]]
    ref = node.get("$ref")
    if isinstance(ref, str):
        if ref in seen or len(seen) >= MAX_REF_DEPTH:
            return {}
        target = _pointer(doc, ref)
        if not isinstance(target, dict):
            return {}
        merged = {**target, **{k: v for k, v in node.items() if k != "$ref"}}
        return resolve(doc, merged, level, seen + (ref,))
    return {k: resolve(doc, v, level + 1, seen) for k, v in node.items()}


def _op_name(op: Dict[str, Any], method: str, path: str) -> str:
    raw = str(op.get("operationId") or "").strip()
    if not raw:
        raw = f"{method}_{path}"
    name = NAME_BAD.sub("_", raw).strip("_")[:100]
    return name or method


def _describe(op: Dict[str, Any]) -> str:
    summary = str(op.get("summary") or "").strip()
    desc = str(op.get("description") or "").strip()
    if summary and desc and not desc.startswith(summary):
        return f"{summary}. {desc}" if not summary.endswith((".", "!", "?")) else f"{summary} {desc}"
    return summary or desc


def _json_body(doc: Dict[str, Any], op: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], bool, bool]:
    """(body schema, required, unsupported). OpenAPI 3 `requestBody` with a
    JSON media type; Swagger 2 `in: body` parameter."""
    rb = resolve(doc, op.get("requestBody")) if op.get("requestBody") is not None else None
    if isinstance(rb, dict):
        content = rb.get("content") or {}
        required = bool(rb.get("required"))
        for mt, val in content.items():
            if str(mt).split(";")[0].strip().lower() in ("application/json", "*/*") or \
                    str(mt).lower().endswith("+json"):
                schema = (val or {}).get("schema") if isinstance(val, dict) else None
                return (schema if isinstance(schema, dict) else {}), required, False
        return None, required, bool(content)
    for prm in op.get("parameters") or []:
        prm = resolve(doc, prm)
        if isinstance(prm, dict) and prm.get("in") == "body":
            schema = prm.get("schema")
            return (schema if isinstance(schema, dict) else {}), bool(prm.get("required")), False
    return None, False, False


def _param_schema(prm: Dict[str, Any]) -> Dict[str, Any]:
    if isinstance(prm.get("schema"), dict):
        schema = dict(prm["schema"])
    else:                                  # Swagger 2: type on the parameter itself
        schema = {k: prm[k] for k in ("type", "items", "enum", "default", "format") if k in prm}
    if prm.get("description") and not schema.get("description"):
        schema["description"] = prm["description"]
    return schema


def operations(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Tools (MCP-shaped, plus the `openapi` call plan) of an OpenAPI document,
    in document order. Operations that cannot be called (non-JSON body that is
    required, unsupported parameter locations that are required) are skipped."""
    if not isinstance(doc, dict) or not isinstance(doc.get("paths"), dict):
        raise McpError("openapi.spec", "not an OpenAPI document (no `paths`)")
    if not (str(doc.get("openapi") or "").startswith("3") or str(doc.get("swagger") or "").startswith("2")):
        raise McpError("openapi.spec", "unsupported document: OpenAPI 3.x or Swagger 2.0 only")
    out: List[Dict[str, Any]] = []
    used: Dict[str, int] = {}
    for path, item in doc["paths"].items():
        if not isinstance(path, str) or not path.startswith("/"):
            continue
        item = resolve(doc, item) if isinstance(item, dict) else {}
        shared = item.get("parameters") if isinstance(item.get("parameters"), list) else []
        for method in METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            tool = _tool(doc, op, method, path, shared)
            if tool is None:
                continue
            n = used.get(tool["name"], 0) + 1
            used[tool["name"]] = n
            if n > 1:
                tool["name"] = f"{tool['name']}_{n}"
            out.append(tool)
            if len(out) >= MAX_OPS:
                return out
    return out


def _tool(doc: Dict[str, Any], op: Dict[str, Any], method: str, path: str,
          shared: List[Any]) -> Optional[Dict[str, Any]]:
    params: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for prm in list(shared) + list(op.get("parameters") or []):
        prm = resolve(doc, prm)
        if isinstance(prm, dict) and prm.get("name") and prm.get("in"):
            params[(str(prm["in"]), str(prm["name"]))] = prm      # operation level wins
    props: Dict[str, Any] = {}
    required: List[str] = []
    plan_params: List[Dict[str, str]] = []
    for (where, name), prm in params.items():
        if where == "body":
            continue
        bad_header = where == "header" and (not HEADER_RX.match(name) or name.lower() in RESERVED_HEADERS)
        if where not in PARAM_IN or bad_header:
            if prm.get("required") or where == "path":
                return None                 # cannot be sent: the operation is not callable
            continue
        props[name] = _param_schema(prm)
        if prm.get("required") or where == "path":
            required.append(name)
        plan_params.append({"name": name, "in": where})
    body, body_required, unsupported = _json_body(doc, op)
    if unsupported and body_required:
        return None
    body_mode, body_keys = None, []
    if body is not None:
        bprops = body.get("properties") if isinstance(body.get("properties"), dict) else None
        if body.get("type") in (None, "object") and bprops is not None \
                and not set(bprops) & set(props) and "body" not in props:
            body_mode, body_keys = "merge", list(bprops)
            props.update(bprops)
            if body_required or body.get("required"):
                required += [k for k in body.get("required") or [] if k in bprops]
        else:
            body_mode = "wrap"
            props["body"] = body
            if body_required:
                required.append("body")
    schema: Dict[str, Any] = {"type": "object", "properties": props}
    if required:
        schema["required"] = list(dict.fromkeys(required))
    read = method in READ_METHODS
    out = {"name": _op_name(op, method, path), "title": str(op.get("summary") or "")[:80],
           "description": _describe(op), "inputSchema": schema,
           "annotations": {"readOnlyHint": read, "destructiveHint": method == "delete"},
           "openapi": {"method": method.upper(), "path": path, "params": plan_params,
                       "body": body_mode, "body_keys": body_keys[:100],
                       "body_required": bool(body_required)}}
    # Per-operation broker declaration (SPEC §32.7), e.g. {"connector": "optional"}:
    # read by registry.clean_tool, which keeps only the known values.
    if isinstance(op.get("x-second-brain"), dict):
        out["x-second-brain"] = op["x-second-brain"]
    return out


def clean_plan(raw: Any) -> Dict[str, Any]:
    """The stored call plan, re-validated (it came from a remote document)."""
    raw = raw if isinstance(raw, dict) else {}
    method = str(raw.get("method") or "GET").upper()
    if method.lower() not in METHODS:
        method = "GET"
    path = str(raw.get("path") or "/")[:1024]
    if not path.startswith("/"):
        path = "/" + path
    params = []
    for x in (raw.get("params") or [])[:60]:
        if isinstance(x, dict) and x.get("in") in PARAM_IN and isinstance(x.get("name"), str):
            params.append({"name": x["name"][:128], "in": x["in"]})
    body = raw.get("body") if raw.get("body") in ("merge", "wrap") else None
    keys = [str(k)[:128] for k in (raw.get("body_keys") or [])[:100] if isinstance(k, str)]
    return {"method": method, "path": path, "params": params, "body": body, "body_keys": keys,
            "body_required": bool(raw.get("body_required"))}


# ── network ─────────────────────────────────────────────────────────────────

def _scalar(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


async def _request(method: str, url: str, headers: Dict[str, str], body: Any,
                   timeout: float) -> Tuple[int, str, bytes]:
    try:
        target = await netguard.vet(url)
    except netguard.BlockedURL as e:
        raise McpError("mcp.blocked", str(e))
    hdrs = {"Accept": "application/json, text/plain;q=0.9, */*;q=0.5", **headers}
    if body is not None:
        hdrs["Content-Type"] = "application/json"
    resp = await _send(method, target, hdrs, body, timeout)
    try:
        if 300 <= resp.status_code < 400:
            raise McpError(f"openapi.http_{resp.status_code}", "redirects are not followed")
        data = await _read(resp, _Budget())
    finally:
        await resp.aclose()
    return resp.status_code, resp.headers.get("content-type", ""), data


def _origin(url: str):
    try:
        return netguard.parse(url)
    except netguard.BlockedURL:
        return None


async def list_tools(ep: Endpoint, spec_url: Optional[str]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Fetch and convert the OpenAPI document. The auth header is sent to the
    document URL only when it has the same origin as the base URL."""
    url = spec_url_of(ep.url, spec_url)
    headers = ep.headers if _origin(url) == _origin(ep.url) else {}

    async def go():
        status, _ctype, data = await _request("GET", url, headers, None, ep.timeout_s)
        if status in (401, 403):
            raise McpError(f"openapi.http_{status}", "authentication refused by the server")
        if status >= 400:
            raise McpError(f"openapi.http_{status}", data[:200].decode("utf-8", "replace").strip()
                           or "the OpenAPI document could not be fetched")
        try:
            doc = json.loads(data)
        except ValueError:
            raise McpError("openapi.spec", "the OpenAPI document is not JSON")
        return doc
    try:
        doc = await asyncio.wait_for(go(), timeout=ep.timeout_s * 2 + 5)
    except asyncio.TimeoutError:
        raise McpError("mcp.timeout", "the server did not answer in time")
    tools = operations(doc)
    info = doc.get("info") if isinstance(doc.get("info"), dict) else {}
    return tools, {"transport": "openapi",
                   "protocol_version": str(doc.get("openapi") or doc.get("swagger") or "")[:20],
                   "server_info": {"name": info.get("title"), "version": info.get("version"),
                                   "x-second-brain": doc.get("x-second-brain")}}


def build_request(base: str, plan: Dict[str, Any], args: Dict[str, Any]) -> Tuple[str, Dict[str, str], Any]:
    """(url, extra headers, JSON body or None) for one call. Raises McpError
    on a missing path parameter or an unsafe path value."""
    path = plan["path"]
    query: List[Tuple[str, str]] = []
    headers: Dict[str, str] = {}
    for prm in plan["params"]:
        name, where = prm["name"], prm["in"]
        v = args.get(name)
        if where == "path":
            if v is None or str(v) == "":
                raise McpError("openapi.args", f"missing path parameter {name!r}")
            sv = _scalar(v)
            if sv in (".", ".."):
                raise McpError("openapi.args", f"invalid value for path parameter {name!r}")
            path = path.replace("{" + name + "}", quote(sv, safe=""))
        elif v is None:
            continue
        elif where == "query":
            items = v if isinstance(v, list) else [v]
            query += [(name, _scalar(x)) for x in items[:50]]
        elif where == "header":
            headers[name] = re.sub(r"[\r\n]", " ", _scalar(v))[:1024]
    if "{" in path:
        raise McpError("openapi.args", "the operation path has unresolved parameters")
    url = base.rstrip("/") + path
    if query:
        url += ("&" if "?" in url else "?") + urlencode(query)
    body: Any = None
    if plan["body"] == "merge":
        body = {k: args[k] for k in plan["body_keys"] if k in args}
        if not body and not plan["body_required"]:
            body = None
    elif plan["body"] == "wrap":
        body = args.get("body")
    return url, headers, body


async def call_tool(ep: Endpoint, plan: Dict[str, Any], args: Dict[str, Any],
                    forced: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Run one operation; the answer in the MCP `tools/call` result shape.
    `forced`: headers set by brain-assist (the caller's identity/credentials,
    `userconn`); they win over the stored auth header and the arguments."""
    url, extra, body = build_request(ep.url, plan, args or {})
    mapped = (userconn.token_header_for(ep.url) or "").lower()     # SPEC §640
    extra = {k: v for k, v in extra.items() if k.lower() not in userconn.RESERVED and k.lower() != mapped}
    if _origin(url) != _origin(ep.url):           # cannot happen, but never leak the secret
        raise McpError("mcp.blocked", "the operation URL left the server's origin")
    try:
        status, ctype, data = await asyncio.wait_for(
            _request(plan["method"], url, userconn.overlay({**extra, **ep.headers}, forced), body, ep.timeout_s),
            timeout=ep.timeout_s * 2 + 5)
    except asyncio.TimeoutError:
        raise McpError("mcp.timeout", "the server did not answer in time")
    if status in (401, 403):
        raise McpError(f"openapi.http_{status}", "authentication refused by the server")
    text = data.decode("utf-8", "replace")
    if "json" in ctype.lower():
        try:
            text = json.dumps(json.loads(data), ensure_ascii=False, separators=(",", ":"))
        except ValueError:
            pass
    if status >= 400:
        return {"content": [{"type": "text", "text": f"HTTP {status}: {text[:1500]}"}], "isError": True}
    return {"content": [{"type": "text", "text": text}], "isError": False}
