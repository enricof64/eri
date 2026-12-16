# SPDX-License-Identifier: MPL-2.0
"""The nightly memory jobs and the work spaces (SPEC §60).

Each job runs for real against a fake eri-brain-api over HTTP (and a fake LLM)
that ENFORCES the space rule of eri-brain-api (§50.3): a request naming a work
scope without that space's ``X-Brain-Space`` is refused, and so is a request
carrying the header that names anything else. The checks:

* the work scope is processed (its memories read, its results written);
* every request about it carries its space, no personal request carries one;
* nothing of the space reaches the owner's personal journal, the host's
  notifications or the job's printed output, and no LLM prompt mixes the
  space's memories with personal ones;
* without work spaces (or with an older eri-brain-api) the jobs do exactly what
  they did before.
Fictional people and texts only.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import threading
import urllib.request
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "scripts", ROOT / "packages"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import _spaces  # noqa: E402

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC = "w-7k2m9q4z"
P_CANARY, W_CANARY = "CANARYPERSONAL", "CANARYWORK"
YESTERDAY = (date.today() - timedelta(days=1)).isoformat()


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class World:
    def __init__(self, with_spaces: bool = True):
        self.with_spaces = with_spaces
        self.requests = []          # (method, path, query, body, headers)
        self.refused = []
        self.prompts = []
        self.mem_owner = {}         # memory id -> scope
        self.patched = []
        self.deleted = []
        for scope, canary in (("alice", P_CANARY), (SC, W_CANARY)):
            for i in range(25):
                self.mem_owner[f"{scope}-m{i}"] = scope
        canaries = {"alice": P_CANARY, SC: W_CANARY}
        self.memories = {scope: [{"id": mid, "memory": f"fatto {i} {canaries[scope]}",
                                  "created_at": "2025-01-01T00:00:00+00:00",
                                  "metadata": {"category": "work" if scope == SC else "personal"}}
                                 for i, mid in enumerate(m for m, s in self.mem_owner.items()
                                                         if s == scope)]
                         for scope in ("alice", SC)}

    # what eri-brain-api says about a request (§50.3)
    def check(self, method, path, query, body, headers):
        named = set()
        for src in (query, body if isinstance(body, dict) else {}):
            if src.get("user_id"):
                named.add(src["user_id"] if isinstance(src["user_id"], str) else src["user_id"][0])
        if path.startswith("/v1/memories/") and path.count("/") >= 3 and path.split("/")[3]:
            mid = path.split("/")[3]
            if mid in self.mem_owner:
                named.add(self.mem_owner[mid])
        space = headers.get("X-Brain-Space") or headers.get("x-brain-space")
        work = SC in named
        if work and space != WS:
            return False
        if space and (named - {SC} or (not named and not path.startswith("/v1/memories/"))):
            return False
        return True


@pytest.fixture
def world(monkeypatch):
    w = World()
    monkeypatch.setenv("BRAIN_ENV_FILE", "/nonexistent")
    monkeypatch.setenv("LITELLM_KEY", "test-llm-key")
    monkeypatch.setenv("LLM_BASE_URL", "http://llm.example.test/v1")
    monkeypatch.setenv("LLM_MODEL", "test-model")

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            try:
                return json.loads(raw) if raw else None
            except ValueError:
                return None

        def _send(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _handle(self, method):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            body = self._body()
            hdrs = dict(self.headers.items())
            if u.path == "/llm":
                prompt = body["messages"][0]["content"]
                w.prompts.append(prompt)
                return self._send(200, {"choices": [{"message": {"content": _llm_answer(prompt)}}]})
            w.requests.append((method, u.path, q, body, hdrs))
            if not w.check(method, u.path, q, body, hdrs):
                w.refused.append((method, u.path, q))
                return self._send(403, {"detail": "space rule"})
            if u.path == "/v1/users/":
                return self._send(200, {"results": [
                    {"user_id": "alice", "kind": "human", "display_name": "Alice"},
                    {"user_id": "family", "kind": "shared", "display_name": "Famiglia"}]})
            if u.path == "/v1/internal/space-scopes":
                if not w.with_spaces:
                    return self._send(404, {"detail": "not found"})
                return self._send(200, {"scopes": [{"space_id": WS, "scope_id": SC,
                                                    "agent_scope": SC + "-agents",
                                                    "name": "Lavoro"}]})
            if u.path == "/v1/journal/" and method == "GET":
                user = q.get("user_id")
                canary = {"alice": P_CANARY, SC: W_CANARY}.get(user)
                return self._send(200, {"results": [{"id": f"j-{user}", "memory": f"oggi {canary}",
                                                     "metadata": {"tags": []}}] if canary else []})
            if u.path == "/v1/sessions/":
                return self._send(200, {"results": []})
            if u.path == "/v1/memories/" and method == "GET":
                return self._send(200, {"results": w.memories.get(q.get("user_id"), [])})
            if u.path == "/v1/memories/summary-input" and method == "GET":
                rows = [{"id": m["id"], "memory": m["memory"], "category": m["metadata"]["category"], "kind": "stated", "confirmed": False}
                        for m in w.memories.get(q.get("user_id"), [])]
                return self._send(200, {"results": rows, "left_out": {"unconfirmed_document_sensitive": 0, "conflict": 0, "empty": 0}})
            if u.path == "/v1/memories/hierarchy" and method == "GET":
                return self._send(200, {"results": []})
            if u.path == "/v1/memories/hierarchy" and method == "POST":
                return self._send(200, {"action": "create", "id": "h1", "copies": 0, "retire": 0})
            if u.path == "/v1/memories/" and method == "POST":
                text = body["messages"][0]["content"]
                return self._send(200, {"results": [{"event": "ADD", "memory": text}]})
            if u.path.startswith("/v1/memories/") and method == "PATCH":
                w.patched.append(u.path.split("/")[3])
                return self._send(200, {})
            if u.path.startswith("/v1/memories/") and method == "DELETE":
                w.deleted.append(u.path.split("/")[3])
                return self._send(200, {})
            if u.path == "/v1/journal/" and method == "POST":
                return self._send(200, {"id": "j"})
            return self._send(404, {"detail": "not mocked " + u.path})

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_PATCH(self):
            self._handle("PATCH")

        def do_DELETE(self):
            self._handle("DELETE")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    w.base = f"http://127.0.0.1:{srv.server_address[1]}"
    w.notified = []
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: w.notified.append(args))
    yield w
    srv.shutdown()
    urllib.request.install_opener(None)


def _llm_answer(prompt: str) -> str:
    canary = W_CANARY if W_CANARY in prompt else P_CANARY
    if "near-duplicates" in prompt:
        ids = [line[1:9] for line in prompt.splitlines() if line.startswith("[")]
        return json.dumps({"duplicate": True, "keep": ids[0], "supersede": ids[1:], "reason": canary})
    if "Report ONLY real problems" in prompt:
        return f"DUPLICATE: two facts {canary}"
    if "older than" in prompt:
        return "NONE"
    if '"insights"' in prompt or "insights for a dashboard" in prompt:
        return json.dumps({"insights": [{"i": [0, 1], "type": "suggestion", "subject": "merge_facts",
                                         "text": f"unisci {canary}"}]})
    if "Summarise" in prompt:
        return json.dumps([{"summary": f"giornata {canary}", "mood": "ok", "themes": []}])
    if "scenario summary" in prompt or "Profile:" in prompt:
        return f"sintesi {canary}"
    return json.dumps([{"fact": f"fatto durevole {canary}", "category": "work", "tags": []}])


def _run(w, mod, monkeypatch, entry="main"):
    monkeypatch.setattr(mod, "ERI_BRAIN_API_URL", w.base)
    if hasattr(mod, "LLM_URL"):
        monkeypatch.setattr(mod, "LLM_URL", w.base + "/llm")
    urllib.request.install_opener(urllib.request.build_opener(mod._BrainAuth))
    getattr(mod, entry)()


def _assert_space_rules(w, capsys=None):
    assert not w.refused, w.refused
    for method, path, q, body, h in w.requests:
        names = {q.get("user_id"), (body or {}).get("user_id") if isinstance(body, dict) else None}
        space = h.get("X-Brain-Space")
        if "alice" in names or "family" in names:
            assert space is None, (method, path)
    for p in w.prompts:                       # never the two worlds in one prompt
        assert not (P_CANARY in p and W_CANARY in p), p[:200]


def _personal_out(w):
    """Everything that reached the owner or the host: owner journal posts and
    notifications."""
    posts = [b for m, p, q, b, h in w.requests
             if m == "POST" and p == "/v1/journal/" and (b or {}).get("user_id") == "alice"]
    return json.dumps(posts) + json.dumps(w.notified)


def _work_writes(w, path):
    return [(b, h) for m, p, q, b, h in w.requests
            if m == "POST" and p == path and (b or {}).get("user_id") == SC]


# ── consolidate.py ────────────────────────────────────────────────────────────

def test_consolidate_runs_the_space_inside_it(world, monkeypatch, capsys):
    mod = _load("consolidate_t", "consolidate.py")
    _run(world, mod, monkeypatch)
    _assert_space_rules(world)
    facts = _work_writes(world, "/v1/memories/")
    assert facts and all(h.get("X-Brain-Space") == WS for _b, h in facts)
    assert all(W_CANARY in b["messages"][0]["content"] for b, _h in facts)
    report = _work_writes(world, "/v1/journal/")
    assert report and "Consolidation" in report[0][0]["text"] and W_CANARY in report[0][0]["text"]
    assert W_CANARY not in _personal_out(world) and SC not in _personal_out(world)
    assert P_CANARY in _personal_out(world)                 # the personal report is still there
    assert any("shared work memory of the work space 'Lavoro'" in p for p in world.prompts)
    # no narrative day digest for a work space
    assert not [b for b, _h in report if "journal-digest" in (b.get("tags") or [])]
    assert W_CANARY not in capsys.readouterr().out


def test_consolidate_without_spaces_is_unchanged(world, monkeypatch):
    world.with_spaces = False
    mod = _load("consolidate_t2", "consolidate.py")
    _run(world, mod, monkeypatch)
    assert not world.refused
    assert not [r for r in world.requests if r[4].get("X-Brain-Space")]
    assert not [r for r in world.requests if SC in json.dumps([r[2], r[3]])]
    assert not any(W_CANARY in p for p in world.prompts)


def test_dry_run_prints_no_work_content(world, monkeypatch, capsys):
    mod = _load("consolidate_t3", "consolidate.py")
    monkeypatch.setattr(mod, "DRY_RUN", True)
    _run(world, mod, monkeypatch)
    out = capsys.readouterr().out
    assert P_CANARY in out and W_CANARY not in out and "[contenuto dello spazio di lavoro]" in out


# ── hierarchy.py ──────────────────────────────────────────────────────────────

def test_hierarchy_builds_the_space_profile_inside_it(world, monkeypatch, capsys):
    mod = _load("hierarchy_t", "hierarchy.py")
    _run(world, mod, monkeypatch)
    _assert_space_rules(world)
    layers = _work_writes(world, "/v1/memories/hierarchy")
    assert {"l2", "l3"} <= {b.get("level") for b, _h in layers}
    assert all(b.get("derived_from", {}).get("by_kind") for b, _h in layers)          # every summary says what it was built from
    assert all(h.get("X-Brain-Space") == WS for _b, h in layers)
    assert any("profile of the work space 'Lavoro'" in p for p in world.prompts)
    assert W_CANARY not in capsys.readouterr().out


# ── memory-hygiene.py ─────────────────────────────────────────────────────────

def test_hygiene_report_stays_in_the_space(world, monkeypatch, capsys):
    mod = _load("hygiene_t", "memory-hygiene.py")
    _run(world, mod, monkeypatch)
    _assert_space_rules(world)
    rep = _work_writes(world, "/v1/journal/")
    assert rep and rep[0][1].get("X-Brain-Space") == WS and W_CANARY in rep[0][0]["text"]
    assert W_CANARY not in json.dumps(world.notified)            # host notifications: personal only
    assert any(P_CANARY in json.dumps(n) for n in world.notified)
    assert W_CANARY not in capsys.readouterr().out


# ── full-consolidation.py ─────────────────────────────────────────────────────

def test_full_consolidation_trail_in_the_space(world, monkeypatch, capsys):
    mod = _load("fullcons_t", "full-consolidation.py")
    marked = []

    def fetch(user):
        canary = {"alice": P_CANARY, SC: W_CANARY}.get(user)
        if not canary:
            return {}
        return {f"{user[:2]}{i}aaaaaa-x": {"id": f"{user[:2]}{i}aaaaaa-x", "text": f"f {canary}",
                                            "valid_from": "", "category": ""} for i in range(2)}
    monkeypatch.setattr(mod, "fetch_memories", fetch)
    monkeypatch.setattr(mod, "candidate_pairs", lambda user, ids: [(ids[0], ids[1], 0.99)])
    monkeypatch.setattr(mod, "mark_superseded", lambda loser, keep, mems: marked.append(loser))
    _run(world, mod, monkeypatch)
    _assert_space_rules(world)
    assert len(marked) == 2                                         # one per scope
    trail = _work_writes(world, "/v1/journal/")
    assert trail and trail[0][1].get("X-Brain-Space") == WS
    assert W_CANARY not in _personal_out(world) and SC not in _personal_out(world)
    assert W_CANARY not in capsys.readouterr().out


# ── insights.py ───────────────────────────────────────────────────────────────

def test_insights_for_the_space_are_the_spaces(world, monkeypatch, capsys):
    mod = _load("insights_t", "insights.py")
    rows = []
    monkeypatch.setattr(mod, "ENABLED", True)
    monkeypatch.setattr(mod, "DRY_RUN", False)
    monkeypatch.setattr(mod, "ensure_schema", lambda: None)
    monkeypatch.setattr(mod, "persist", lambda user, ins: rows.append((user, ins)))
    _run(world, mod, monkeypatch)
    _assert_space_rules(world)
    by = {u: ins for u, ins in rows}
    assert set(by) == {"alice", SC}
    assert all(i["user_id"] == SC for i in by[SC])                 # written for the space's scope
    assert all(e.startswith(SC) for i in by[SC] for e in i["evidence_ids"])
    assert any("work memory store of 'Lavoro'" in p for p in world.prompts)
    assert W_CANARY not in capsys.readouterr().out


# ── _spaces ───────────────────────────────────────────────────────────────────

def test_acting_in_always_closes():
    _spaces._STATE["map"] = {SC: {"space_id": WS, "name": "Lavoro", "agent_scope": ""}}
    with pytest.raises(RuntimeError):
        with _spaces.acting_in(SC):
            assert _spaces.header() == {"X-Brain-Space": WS}
            raise RuntimeError("boom")
    assert _spaces.header() == {}
    with _spaces.acting_in("alice"):
        assert _spaces.header() == {}
    assert _spaces.redact("alice", "x") == "x" and _spaces.redact(SC, "x") != "x"


def test_load_ignores_malformed_rows(world, monkeypatch):
    urllib.request.install_opener(None)
    got = _spaces.load(world.base)
    assert got == {SC: {"space_id": WS, "name": "Lavoro", "agent_scope": SC + "-agents"}}
    world.with_spaces = False
    assert _spaces.load(world.base) == {} and _spaces.work_users() == []
