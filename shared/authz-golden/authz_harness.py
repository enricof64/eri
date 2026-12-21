# SPDX-License-Identifier: MPL-2.0
"""Runs ONE golden case against the Python implementation (data-plane plan §7.1).

Used twice: by `gen.py` to write the expected answers, and by the replay tests
(`packages/brain_core/auth/test_authz_golden.py`, `eri-rag-api/test_authz_golden.py`) to prove the
committed answers are still what the code does. A second implementation (Rust `eri-authz`) reads the
same `registries.json` + `*.jsonl` and must give the same `out` / `error`.

A case is plain JSON. `fn` picks the runner:

    resolve_headers   headers + config + registry name -> Actor, or {status, code}      (ActorResolver)
    actor_rules       resolve_headers, then allows/can_write/ensure_* for a list of user ids
    from_env          env dict -> AuthConfig fields                                      (AuthConfig.from_env)
    check / is_sensitive / service_kind / gate   «configura come» hard limits            (impersonation, deps)
    needed / allows   what a capability-narrowed token may call                          (capabilities)
    frontdoor         one HTTP request through `shared/rest_auth.install()`              (REST_AUTH_MODE, RO token...)

Nothing here changes behaviour: it only calls the production functions with injected inputs.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
for _p in (ROOT / "packages", ROOT / "shared"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from brain_core.auth import capabilities, deps, impersonation, tokens  # noqa: E402
from brain_core.auth.actor import (Actor, ActorResolver, AuthConfig, HTTPException,  # noqa: E402
                                   VIA_IMPERSONATION)

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
DEFAULT_PRIMARY = "owner"


# ── the resolver ───────────────────────────────────────────────────────────────

#: The config most cases start from (the trusted-proxy deployment, spaces on): for tests that build a resolver by hand.
BASE_CFG_FOR_TESTS = {"admin_token": "admin-token-example", "rest_token": "service-token-example",  # gitleaks:allow
                      "trust_identity_header": True, "proxy_secret": "", "allow_unsigned_identity": True,
                      "allow_anonymous": False, "spaces_enabled": True, "service_token_names": ["internal-services"],
                      "lan_narrow": True}


def make_config(d: dict) -> AuthConfig:
    d = dict(d)
    if "service_token_names" in d:
        d["service_token_names"] = tuple(d["service_token_names"])
    return AuthConfig(**d)


def config_out(cfg: AuthConfig) -> dict:
    return {k: (list(v) if isinstance(v, tuple) else v) for k, v in cfg.__dict__.items()}


def make_imp_verifier(sessions: dict):
    """The session store, as a function: a session answers only to the administrator who opened it."""
    def verify(token, admin):
        s = sessions.get(token)
        if s is None:
            return None
        if s.get("raises"):
            raise RuntimeError("session store down")
        if s["admin"] != admin:
            return None
        return {"target": s["target"], "session_id": s.get("session_id", "")}
    return verify


def make_resolver(world: dict, case: dict, cls=ActorResolver):
    reg = world["registries"][case.get("registry", "base")]
    cfg = make_config(case["config"])
    rows = world["token_rows"]

    def verifier(token):
        return tokens.verdict(rows.get(token), reg, spaces_enabled=cfg.spaces_enabled,
                              default_primary=DEFAULT_PRIMARY, now=NOW)
    mode = case.get("verifier")
    if mode == "none":
        verifier = None
    elif mode in ("raises", "http429"):
        def verifier(token):
            raise HTTPException(429, "busy") if mode == "http429" else RuntimeError("verifier down")
    return cls(lambda: reg, cfg, mcp_verifier=verifier, imp_verifier=make_imp_verifier(world["imp_sessions"]))


def actor_out(act: Actor) -> dict:
    sp = act.space
    return {"user_id": act.user_id, "is_admin": act.is_admin, "via": act.via, "email": act.email,
            "scopes": list(act.scopes),
            "write_scopes": None if act.write_scopes is None else list(act.write_scopes),
            "space": None if sp is None else sp.as_dict(),
            "space_slugs": None if sp is None or sp.project_slugs is None else sorted(sp.project_slugs),
            "deny": sorted(act.deny), "bound_space": act.bound_space, "bound_project": act.bound_project,
            "capabilities": None if act.capabilities is None else sorted(act.capabilities),
            "service": act.service, "impersonator": act.impersonator, "imp_session": act.imp_session}


def err_out(e: HTTPException) -> dict:
    return {"status": getattr(e, "status_code", None), "code": (getattr(e, "headers", None) or {}).get("X-Error-Code")}


def _resolve(res, case):
    try:
        return {"out": actor_out(res.resolve_headers(case["headers"], case.get("path", "/v1/search")))}
    except HTTPException as e:
        return {"error": err_out(e)}


def _rules(act: Actor, uids) -> dict:
    out = {"ensure_admin": _try(act.ensure_admin)}
    for u in uids:
        out[u] = {"allows": act.allows(u), "can_write": act.can_write(u),
                  "ensure_scope": _try(lambda: act.ensure_scope(u)),
                  "ensure_write": _try(lambda: act.ensure_write(u)),
                  "ensure_self_or_admin": _try(lambda: act.ensure_self_or_admin(u))}
    return out


def _try(fn):
    try:
        fn()
        return "ok"
    except HTTPException as e:
        return err_out(e)


# ── the front door (shared/rest_auth.py) ─────────────────────────────────────────

class _Cur:
    def __init__(self, conn): self.conn = conn
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, sql, params): self.h = params[0]
    def fetchone(self):
        row = self.conn.db.get(self.h)
        return None if row is None else (row[0], row[1])


class _Conn:
    def __init__(self, db): self.db = db
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def cursor(self): return _Cur(self)
    def rollback(self): pass
    def close(self): pass


def _raw_headers(items):
    out = []
    for it in items:
        name, value = it[0], it[1]
        enc = it[2] if len(it) > 2 else "utf-8"
        out.append((name.lower().encode("latin-1"), value.encode(enc)))
    return out


async def _asgi(app, method, target, headers, client_host):
    path, _, qs = target.partition("?")
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "path": path,
             "raw_path": path.encode(), "query_string": qs.encode(), "headers": headers,
             "client": (client_host, 5000), "server": ("testserver", 80), "scheme": "http", "root_path": ""}
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(m):
        sent.append(m)
    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], {k.decode(): v.decode() for k, v in start["headers"]}, body


_PUBLIC = {"brain": ("/v1/about", "/v1/mcp-tokens/verify", "/health/deep", "/metrics"), "rag": ("/v1/about",)}
_ENV_KEYS = ("BRAIN_REST_TOKEN", "BRAIN_REST_TOKEN_RO", "ERI_API_DOCS")


def run_frontdoor(world: dict, case: dict) -> dict:
    import rest_auth
    from fastapi import FastAPI

    saved_env = {k: os.environ.get(k) for k in _ENV_KEYS}
    saved = (rest_auth.MODE, rest_auth.CACHE_TTL, rest_auth.NEG_TTL, rest_auth._fail_window)
    try:
        for k in _ENV_KEYS:
            os.environ.pop(k, None)
        os.environ.update(case.get("env") or {})
        rest_auth.MODE, rest_auth.CACHE_TTL, rest_auth.NEG_TTL = case["mode"], 60.0, 15.0
        rest_auth._cache.clear(); rest_auth._neg_cache.clear(); rest_auth._caps.clear()
        rest_auth._fail_window = rest_auth.FailureWindow(case.get("fail_limit", 60))
        rest_auth._ro_cache = ("", "")
        db = {hashlib.sha256(t.encode()).hexdigest(): row for t, row in world["front_db"].items()}
        if case.get("db_error"):
            def factory():
                raise RuntimeError("database down")
        else:
            def factory():
                return _Conn(db)
        app = FastAPI()
        rest_auth.install(app, factory, public_paths=_PUBLIC[case.get("service", "brain")])

        @app.api_route("/{p:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
        async def _any(p: str):
            return {"reached": True, "scope": rest_auth.current_scope()}

        async def go():
            for t in case.get("prelude", []):        # unknown tokens that fill the per-peer failure window
                await _asgi(app, "GET", "/v1/memories/", _raw_headers([["authorization", f"Bearer {t}"]]), "203.0.113.9")
            return await _asgi(app, case["method"], case["path"], _raw_headers(case.get("headers", [])), "203.0.113.9")
        status, hdrs, body = asyncio.run(go())
        try:
            j = json.loads(body or b"{}")
        except ValueError:
            j = {}
        return {"out": {"status": status, "code": hdrs.get("x-error-code"),
                        "reached": bool(j.get("reached")), "scope": j.get("scope")}}
    finally:
        rest_auth.MODE, rest_auth.CACHE_TTL, rest_auth.NEG_TTL, rest_auth._fail_window = saved
        rest_auth._cache.clear(); rest_auth._neg_cache.clear(); rest_auth._caps.clear()
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# ── dispatch ──────────────────────────────────────────────────────────────────────

def run_case(world: dict, case: dict, resolver_cls=ActorResolver) -> dict:
    """The answer of the implementation for `case`: {"out": ...} or {"error": {...}}."""
    import logging
    from brain_core.auth import actor as actor_mod
    prev = logging.root.manager.disable
    prev_user = actor_mod._DEFAULT_USER
    logging.disable(logging.CRITICAL)           # the code under test logs warnings on every refusal
    actor_mod._DEFAULT_USER = DEFAULT_PRIMARY   # read from BRAIN_DEFAULT_USER at import: pinned, so the vectors do not depend on it
    try:
        return _run_case(world, case, resolver_cls)
    finally:
        logging.disable(prev)
        actor_mod._DEFAULT_USER = prev_user


def _run_case(world, case, resolver_cls):
    fn = case["fn"]
    if fn == "resolve_headers":
        return _resolve(make_resolver(world, case, resolver_cls), case)
    if fn == "actor_rules":
        res = make_resolver(world, case, resolver_cls)
        try:
            act = res.resolve_headers(case["headers"], case.get("path", "/v1/search"))
        except HTTPException as e:
            return {"error": err_out(e)}
        return {"out": _rules(act, case["uids"])}
    if fn == "from_env":
        return {"out": config_out(AuthConfig.from_env(case["env"]))}
    if fn == "check":
        return {"out": impersonation.check(case["method"], case["path"], case["target"])}
    if fn == "is_sensitive":
        return {"out": impersonation.is_sensitive(case["method"], case["path"])}
    if fn == "service_kind":
        return {"out": impersonation.service_kind(case["key"])}
    if fn == "gate":
        act = Actor(user_id=case["target"], via=VIA_IMPERSONATION, impersonator="alice", imp_session="s")
        try:
            deps._check_impersonation(act, case["method"], case["path"])
            return {"out": None}
        except HTTPException as e:
            return {"error": err_out(e)}
    if fn == "needed":
        return {"out": capabilities.needed(case["method"], case["path"])}
    if fn == "allows":
        caps = None if case["caps"] is None else frozenset(case["caps"])
        return {"out": capabilities.allows(caps, case["method"], case["path"])}
    if fn == "frontdoor":
        return run_frontdoor(world, case)
    raise ValueError(f"unknown fn {fn!r}")


def load_world(directory: Path = HERE) -> dict:
    return json.loads((directory / "registries.json").read_text(encoding="utf-8"))


def load_cases(directory: Path = HERE):
    """{file name: [case...]} for every matrix file (not the two legacy ones)."""
    out = {}
    for name in MATRIX_FILES:
        out[name] = [json.loads(x) for x in (directory / name).read_text(encoding="utf-8").splitlines() if x]
    return out


MATRIX_FILES = ("credentials.jsonl", "impersonation.jsonl", "members.jsonl", "frontdoor.jsonl")
