# SPDX-License-Identifier: MPL-2.0
"""scripts/demo-reviewer.py against an in-memory fake of brain-api, the RAG and brain-assist (no network)."""
from __future__ import annotations

import hashlib
import importlib.util
import re
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
_s = importlib.util.spec_from_file_location("demo_reviewer", ROOT / "scripts" / "demo-reviewer.py")
dr = importlib.util.module_from_spec(_s)
_s.loader.exec_module(dr)


class Fake:
    def __init__(self):
        self.users, self.tok, self.mem, self.docs, self.tasks, self.notes, self.chats = {}, {}, {}, [], [], [], []
        self.n = 0
        self.family, self.fdocs = {}, []
        self.service_calls = []

    def call(self, method, base, path, body=None, token=None, timeout=0, service=False):
        if path.startswith("/v1/app-login/"):
            assert service, "the service routes must be called without the admin header"
        u = urlparse(path)
        p, qs = unquote(u.path), {k: v[0] for k, v in parse_qs(u.query).items()}
        if base == "assist":
            assert token and token.startswith("sbmcp_")
            if p == "/v1/notes" and method == "GET":
                return 200, {"notes": [{"id": n} for n in self.notes]}
            if p.startswith("/v1/notes/"):
                self.notes.remove(p.rsplit("/", 1)[1])
                return 204, None
            if p == "/v1/history/conversations" and method == "GET":
                return 200, {"conversations": [{"id": c} for c in self.chats]}
            if p.startswith("/v1/history/conversations/"):
                self.chats.remove(p.rsplit("/", 1)[1])
                return 200, {}
        if base == "rag":
            if p == "/v1/sources":
                if qs.get("user_id") == "demo-family":
                    return 200, {"sources": [{"doc_id": d, "source": src} for d, src in self.fdocs]}
                return 200, {"sources": [{"doc_id": d, "source": "demo"} for d in self.docs]}
            doc = p[len("/v1/source/"):]
            if qs.get("user_id") == "demo-family":
                self.fdocs = [x for x in self.fdocs if x[0] != doc]
            else:
                self.docs.remove(doc)
            return 200, {}
        if p == "/v1/users/" and method == "GET":
            return 200, {"results": list(self.users.values())}
        if p == "/v1/users/":
            self.users[body["user_id"]] = dict(body, active=True)
            return 200, {}
        if re.fullmatch(r"/v1/users/[^/]+", p):
            self.users[p.rsplit("/", 1)[1]].update(body)
            return 200, {}
        if p == "/v1/app-login/mint":
            assert body["user_id"] == "demo-reviewer" and body["name"].startswith("app-demo-reviewer-")
            if any(t["name"] == body["name"] for t in self.tok.values()):
                return 409, "taken"
            self.n += 1
            tok = f"sbmcp_{self.n:048d}"
            self.tok[hashlib.sha256(tok.encode()).hexdigest()] = {"id": self.n, "name": body["name"], "expires_at": "2027-01-23T00:00:00",
                                                                   "days": body["expires_days"]}
            return 200, {"token": tok, "id": self.n, "name": body["name"], "expires_at": "2027-01-23T00:00:00"}
        if p == "/v1/app-login/revoke":
            self.tok.pop(body["token_hash"], None)
            return 200, {}
        if p.startswith("/v1/mcp-tokens/owned/"):
            return 200, {"tokens": list(self.tok.values())}
        if method == "DELETE" and p.startswith("/v1/mcp-tokens/"):
            tid = int(p.rsplit("/", 1)[1])
            self.tok = {h: t for h, t in self.tok.items() if t["id"] != tid}
            return 200, {}
        if p == "/v1/memories/":
            if qs.get("user_id") == "demo-family":
                return 200, {"results": [{"id": i, "metadata": {"tags": t}} for i, t in self.family.items()]}
            return 200, {"results": [{"id": i} for i in self.mem]}
        if p.startswith("/v1/memories/"):
            self.mem.pop(p.rsplit("/", 1)[1], None)
            self.family.pop(p.rsplit("/", 1)[1], None)
            return 200, {}
        if p == "/v1/tasks/":
            return 200, {"tasks": [{"id": t} for t in self.tasks]}
        if p.startswith("/v1/tasks/"):
            self.tasks.remove(p.rsplit("/", 1)[1])
            return 200, {}
        return 404, "no route"


def run(f, *argv):
    return dr.main(list(argv), api=f)


def test_create_makes_a_marked_member_and_prints_credentials_once(capsys):
    f = Fake()
    assert run(f, "create", "--server", "https://demo.example", "--days", "30") == 0
    out = capsys.readouterr()
    u = f.users["demo-reviewer"]
    assert u["emails"] == ["demo-reviewer@eri-demo.example"] and u["memberships"] == ["demo-family"] and u["kind"] == "human"
    tok = re.search(r"Token\s+: (sbmcp_\w+)", out.out).group(1)
    assert "https://demo.example" in out.out and "not an administrator" in out.out
    assert tok not in out.err, "the token goes to standard output only (the file), never to the log stream"
    assert len(f.tok) == 1 and next(iter(f.tok.values()))["days"] == 30
    assert run(f, "create") == 4, "a second create refuses: rotate replaces it"


def test_days_are_capped():
    f = Fake()
    run(f, "create", "--days", "9999")
    assert next(iter(f.tok.values()))["days"] == dr.MAX_DAYS


def test_rotate_replaces_the_token(capsys):
    f = Fake()
    run(f, "create")
    first = next(iter(f.tok))
    capsys.readouterr()
    assert run(f, "rotate") == 0
    assert first not in f.tok and len(f.tok) == 1


def test_a_foreign_account_is_never_touched(capsys):
    f = Fake()
    f.users["demo-reviewer"] = {"user_id": "demo-reviewer", "emails": ["someone@example.com"], "active": True, "memberships": []}
    assert run(f, "create") == 3 and run(f, "wipe") == 3
    assert f.users["demo-reviewer"]["memberships"] == [] and not f.tok
    capsys.readouterr()


def test_wipe_removes_everything_the_reviewer_holds_and_keeps_account_and_token():
    f = Fake()
    run(f, "create")
    f.mem = {"m1": 1, "m2": 2}
    f.docs, f.tasks, f.notes, f.chats = ["demo/reviewer/a", "mine"], ["t1"], ["n1", "n2"], ["c1"]
    assert run(f, "wipe") == 0
    assert not (f.mem or f.docs or f.tasks or f.notes or f.chats)
    assert f.users["demo-reviewer"]["active"] and [t["name"] for t in f.tok.values()] == ["app-demo-reviewer-review"], \
        "only the review token is left: the temporary one is revoked"


def test_revoke_and_status(capsys):
    f = Fake()
    run(f, "create")
    capsys.readouterr()
    assert run(f, "status") == 0 and "app-demo-reviewer-review" in capsys.readouterr().out
    assert run(f, "revoke") == 0 and not f.tok


def test_it_can_only_name_the_reviewer():
    src = (ROOT / "scripts" / "demo-reviewer.py").read_text(encoding="utf-8")
    assert src.count('"user_id": REVIEWER') >= 2 and 'user_id": "demo-admin' not in src
    assert "print(token" not in src and "logging" not in src


def test_seeder_gives_the_reviewer_a_twin_only_when_it_exists():
    import datetime as dt
    sp = importlib.util.spec_from_file_location("dw", ROOT / "scripts" / "demo_world.py")
    dw = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(dw)
    a = dt.date(2026, 12, 24)
    plain, twin = dw.build_world(a), dw.build_world(a, with_reviewer=True)
    assert "demo-reviewer" not in str(plain) and plain["people"] == ["demo-alice", "demo-bob"]
    assert twin["people"][-1] == "demo-reviewer"
    owners = {t["owner"] for t in twin["tasks"]}
    assert "demo-reviewer" in owners
    assert len({e["uid"] for e in twin["calendar"]}) == len(twin["calendar"]), "event uids stay unique"
    assert len({p["key"] for p in twin["contacts"]["people"]}) == len(twin["contacts"]["people"])
    assert twin["mail"]["demo-reviewer"] != twin["mail"]["demo-alice"] and twin["files"]["spaces"]["demo-reviewer"]
    assert dw.world_digest(dw.build_world(a)) == dw.world_digest(plain), "the base world is not changed by the option"


def test_wipe_also_removes_what_a_reviewer_wrote_in_the_family_scope_but_not_the_seeded_rows():
    f = Fake()
    run(f, "create")
    f.family = {"seeded": ["demo-seed", "routine"], "typed-by-reviewer": ["note"], "untagged": []}
    f.fdocs = [("demo/family/house-rules-and-contacts", "demo"), ("uploaded.pdf", "chat-upload")]
    assert run(f, "wipe") == 0
    assert list(f.family) == ["seeded"] and f.fdocs == [("demo/family/house-rules-and-contacts", "demo")]
