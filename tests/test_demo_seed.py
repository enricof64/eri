# SPDX-License-Identifier: MPL-2.0
"""scripts/demo-seed.py against an in-memory fake of eri-brain-api and eri-rag-api (no network, no database).

Checks (SPEC 831): synthetic data only (reserved ranges, example domains), per-person isolation of the documents,
idempotent seeding, refusal on an install that holds other people's data (and --force-demo lifting only that),
refusal to touch a `demo-*` account that is not ours, and a reset that removes only demo rows."""
from __future__ import annotations

import importlib.util
import subprocess
import re
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("demo_seed", ROOT / "scripts" / "demo-seed.py")
ds = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ds)


class Fake:
    """Just enough of the two services: users, memories (per user), documents (per user)."""

    def __init__(self):
        self.users = {}      # id -> record
        self.mem = {}        # id -> {id, user_id, memory, metadata}
        self.docs = []       # {user_id, source, doc_id, title, text}
        self.calls = []
        self._n = 0

    # the Api surface
    def call(self, method, base, path, body=None, timeout=0):
        self.calls.append((method, base, path))
        u = urlparse(path)
        qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        p = unquote(u.path)
        if base == "mem0":
            return self._mem0(method, p, qs, body)
        return self._rag(method, p, qs, body)

    def _mem0(self, method, p, qs, body):
        if p == "/v1/users/" and method == "GET":
            return 200, {"results": list(self.users.values())}
        if p == "/v1/users/" and method == "POST":
            self.users[body["user_id"]] = {"user_id": body["user_id"], "kind": body["kind"], "active": True,
                                           "emails": body["emails"], "memberships": body["memberships"]}
            return 200, {"status": "created"}
        m = re.fullmatch(r"/v1/users/([^/]+)", p)
        if m and method == "PATCH":
            self.users[m.group(1)].update({k: v for k, v in body.items() if k in ("active", "memberships")})
            return 200, {}
        if m and method == "DELETE":
            self.users[m.group(1)]["active"] = False
            return 200, {}
        if p == "/v1/memories/" and method == "GET":
            return 200, {"results": [x for x in self.mem.values() if x["user_id"] == qs["user_id"]]}
        if p == "/v1/memories/" and method == "POST":
            return self._add(body["user_id"], body["messages"][0]["content"], body.get("tags") or [])
        if p == "/v1/journal/" and method == "POST":
            return self._add(body["user_id"], f"[{body['date']}] {body['text']}", body.get("tags") or [])
        m = re.fullmatch(r"/v1/memories/([^/]+)", p)
        if m and method == "DELETE":
            self.mem.pop(m.group(1), None)
            return 200, {}
        return 404, "no route"

    def _add(self, uid, text, tags):
        if uid not in self.users or not self.users[uid]["active"]:
            return 422, "unknown user"
        self._n += 1
        self.mem[f"m{self._n}"] = {"id": f"m{self._n}", "user_id": uid, "memory": text, "metadata": {"tags": tags}}
        return 200, {"results": [{"id": f"m{self._n}"}]}

    def _rag(self, method, p, qs, body):
        if p == "/v1/ingest":
            self.docs = [d for d in self.docs if not (d["user_id"] == body["user_id"] and d["doc_id"] == body["doc_id"])]
            self.docs.append({"user_id": body["user_id"], "source": body["source"], "doc_id": body["doc_id"],
                              "title": body["title"], "text": body["text"]})
            return 200, {"stored": 1, "status": "stored"}
        if p == "/v1/sources":
            rows = [d for d in self.docs if d["user_id"] == qs["user_id"] and qs.get("source", d["source"]) == d["source"]]
            return 200, {"sources": [{"source": d["source"], "title": d["title"], "doc_id": d["doc_id"]} for d in rows]}
        if p == "/v1/search":
            words = set(re.findall(r"[a-z]+", body["query"].lower()))
            hits = [d for d in self.docs if d["user_id"] in body["user_ids"]
                    and len(words & set(re.findall(r"[a-z]+", (d["title"] + d["text"]).lower()))) >= 3]
            return 200, {"results": [{"title": d["title"], "text": d["text"]} for d in hits]}
        m = re.fullmatch(r"/v1/source/(.+)", p)
        if m and method == "DELETE":
            before = len(self.docs)
            self.docs = [d for d in self.docs if not (d["doc_id"] == m.group(1) and d["user_id"] == qs["user_id"]
                                                      and d["source"] == qs["source"])]
            return 200, {"deleted": before - len(self.docs)}
        return 404, "no route"


def run(fake, *argv):
    return ds.main(list(argv), api=fake)


# ── the data itself ─────────────────────────────────────────────────────────

def test_corpus_is_synthetic_and_in_reserved_ranges():
    text = "\n".join(t for _u, _i, _t, t in ds.DOCS) + "\n".join(m[1] for m in ds.MEMORIES)
    emails = {e.rstrip(".") for e in re.findall(r"[\w.+-]+@[\w.-]+", text)}
    assert emails and all(re.search(r"\.example(\.com)?$", e) for e in emails), emails
    phones = re.findall(r"\+\d[\d ]{6,}", text)
    assert phones and all(p.startswith("+1 555 01") for p in phones), phones
    assert not re.search(r"\b[A-Z]{2}\d{2}\s?[A-Z0-9]{4}", text), "an IBAN-looking string"
    assert not re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text), "an IP address"
    assert not re.search(r"\b(birthday|born|compleanno)\b", text, re.I)
    assert len(ds.DOCS) == 10
    assert {d[0] for d in ds.DOCS} == set(ds.DEMO_IDS)
    ids = [d[1] for d in ds.DOCS]
    assert len(set(ids)) == len(ids)


def test_corpus_uses_the_benchmark_world():
    """One fictional world: the names in the demo memories are the ones of the benchmark corpus."""
    bench = (ROOT / "eri-brain-api" / "tests" / "bench" / "corpus.py").read_text(encoding="utf-8")
    for name in ("Lindenmoor", "Nordwick Labs", "Voltara", "Quarzo Systems", "Marenzo", "Aerolux", "Cinevela", "Lake Verdana"):
        assert name in bench, name
    mems = " ".join(m[1] for m in ds.MEMORIES)
    assert "Lindenmoor" in mems and "Voltara" in mems and "Aerolux" in mems


# ── seeding ─────────────────────────────────────────────────────────────────

def test_seed_on_a_fresh_install_and_isolation():
    f = Fake()
    f.users["owner"] = {"user_id": "owner", "kind": "human", "active": True, "emails": ["owner@example.com"]}
    f.mem["x"] = {"id": "x", "user_id": "owner", "memory": "Install check 1", "metadata": {"tags": ["install-check"]}}
    assert run(f, "seed") == 0
    assert {u for u in f.users} == {"owner", *ds.DEMO_IDS}
    assert f.users["demo-alice"]["memberships"] == ["demo-family"] and f.users["demo-bob"]["memberships"] == ["demo-family"]
    assert all(ds.is_marked_user(f.users[i]) for i in ds.DEMO_IDS)
    assert len(f.docs) == 10 and {d["source"] for d in f.docs} == {"demo"}
    assert all(d["doc_id"].startswith("demo/") for d in f.docs)
    # isolation: each document sits in exactly one scope, Alice's contract is not Bob's
    alice_docs = {d["doc_id"] for d in f.docs if d["user_id"] == "demo-alice"}
    bob_docs = {d["doc_id"] for d in f.docs if d["user_id"] == "demo-bob"}
    assert "demo/alice/boiler-maintenance-contract" in alice_docs and not alice_docs & bob_docs
    # the owner's own account was not touched
    assert not [m for m in f.mem.values() if m["user_id"] == "owner" and "demo-seed" in m["metadata"]["tags"]]
    assert all("demo-seed" in m["metadata"]["tags"] for m in f.mem.values() if m["user_id"] in ds.DEMO_IDS)
    assert not any(c[0] in ("POST", "PATCH", "DELETE") and "owner" in c[2] for c in f.calls)


def test_seed_is_idempotent():
    f = Fake()
    assert run(f, "seed") == 0
    first = (len(f.docs), len(f.mem), len(f.users))
    assert run(f, "seed") == 0
    assert (len(f.docs), len(f.mem), len(f.users)) == first


def test_dry_run_changes_nothing():
    f = Fake()
    assert run(f, "seed", "--dry-run") == 0
    assert not f.users and not f.docs and not f.mem
    assert not [c for c in f.calls if c[0] != "GET"]


# ── the refusals ────────────────────────────────────────────────────────────

def _install_with_real_data(kind):
    f = Fake()
    f.users["someone"] = {"user_id": "someone", "kind": "human", "active": True, "emails": ["s@example.com"]}
    if kind == "docs":
        f.docs.append({"user_id": "someone", "source": "paperless", "doc_id": "7", "title": "t", "text": "x"})
    else:
        f.mem["r"] = {"id": "r", "user_id": "someone", "memory": "a real fact", "metadata": {"tags": []}}
    return f


@pytest.mark.parametrize("kind", ["docs", "memory"])
def test_refuses_an_install_with_other_peoples_data(kind, capsys):
    f = _install_with_real_data(kind)
    assert run(f, "seed") == 2
    out = capsys.readouterr().out
    assert "--force-demo" in out and "someone" not in out        # counts, never ids
    assert not [c for c in f.calls if c[0] != "GET"], "nothing may be written"


def test_force_demo_only_touches_demo_accounts():
    f = _install_with_real_data("docs")
    assert run(f, "seed", "--force-demo") == 0
    assert [d for d in f.docs if d["user_id"] == "someone"] == [{"user_id": "someone", "source": "paperless",
                                                                 "doc_id": "7", "title": "t", "text": "x"}]
    for method, _b, path in f.calls:
        if method != "GET":
            assert "someone" not in path
    assert run(f, "reset") == 0
    assert any(d["user_id"] == "someone" for d in f.docs)


def test_a_demo_id_that_is_not_ours_is_never_touched_even_forced(capsys):
    f = Fake()
    f.users["demo-alice"] = {"user_id": "demo-alice", "kind": "human", "active": True, "emails": ["a@example.com"]}
    f.mem["z"] = {"id": "z", "user_id": "demo-alice", "memory": "mine", "metadata": {"tags": []}}
    assert run(f, "seed", "--force-demo") == 3
    assert run(f, "reset") == 3
    assert "z" in f.mem and f.users["demo-alice"]["active"]
    assert not [c for c in f.calls if c[0] != "GET"]
    capsys.readouterr()


def test_an_unmarked_row_inside_a_demo_account_stops_everything():
    f = Fake()
    assert run(f, "seed") == 0
    f.mem["u"] = {"id": "u", "user_id": "demo-bob", "memory": "typed by a person", "metadata": {"tags": []}}
    before = len(f.calls)
    assert run(f, "reset") == 3
    assert "u" in f.mem and not [c for c in f.calls[before:] if c[0] != "GET"]


# ── reset ───────────────────────────────────────────────────────────────────

def test_reset_removes_only_demo_rows_and_can_be_reseeded():
    f = _install_with_real_data("memory")
    run(f, "seed", "--force-demo")
    assert run(f, "reset") == 0
    assert not [d for d in f.docs]
    assert [m["id"] for m in f.mem.values()] == ["r"]
    assert all(f.users[i]["active"] is False for i in ds.DEMO_IDS)
    assert f.users["someone"]["active"]
    assert run(f, "seed", "--force-demo") == 0              # re-activates and refills
    assert all(f.users[i]["active"] for i in ds.DEMO_IDS) and len(f.docs) == 10


def test_reset_on_nothing_is_a_no_op(capsys):
    f = Fake()
    assert run(f, "reset") == 0
    assert "nothing to remove" in capsys.readouterr().out
    assert not [c for c in f.calls if c[0] != "GET"]


def test_status_counts(capsys):
    f = Fake()
    run(f, "seed")
    capsys.readouterr()
    assert run(f, "status") == 0
    assert "3 of 3" in capsys.readouterr().out


def test_no_secret_in_error_lines(monkeypatch):
    monkeypatch.setenv("BRAIN_REST_TOKEN", "tok-" + "z" * 20)
    assert "z" * 20 not in ds.clean("failed with tok-" + "z" * 20)


# ── the installer side ──────────────────────────────────────────────────────

def _demo_sh(compose_body: str, cmd: str = "demo_run seed") -> "subprocess.CompletedProcess":
    script = (f'ROOT="{ROOT}"; warn() {{ echo "WARN $*"; }}; say() {{ echo "SAY $*"; }}\n'
              f"compose() {{ {compose_body}; }}\n. \"$ROOT/install/demo.sh\"\n{cmd}; echo \"rc=$?\"")
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)


def test_install_help_lists_the_demo_flags():
    out = subprocess.run(["bash", str(ROOT / "install.sh"), "--help"], capture_output=True, text=True, timeout=30).stdout
    for flag in ("--demo ", "--force-demo", "--demo-reset"):
        assert flag in out


def test_demo_sh_pipes_the_seeder_into_the_container_and_maps_exit_codes():
    # the stub `compose exec -T eri-brain-api python - seed` reads the script from stdin like the real one
    ok = _demo_sh('if [ "$4" = true ]; then return 0; fi; wc -c >/dev/null; echo "ARGS $*" >&2; return 0')
    assert "rc=0" in ok.stdout and "python - seed" in ok.stderr
    refused = _demo_sh('if [ "$4" = true ]; then return 0; fi; cat >/dev/null; return 2')
    assert "rc=2" in refused.stdout and "already holds real data" in refused.stdout
    notours = _demo_sh('if [ "$4" = true ]; then return 0; fi; cat >/dev/null; return 3')
    assert "rc=3" in notours.stdout and "not ours" in notours.stdout
    down = _demo_sh("return 1")
    assert "rc=1" in down.stdout and "not running" in down.stdout


def test_demo_sh_passes_extra_flags():
    r = _demo_sh('if [ "$4" = true ]; then return 0; fi; cat >/dev/null; echo "ARGS $*" >&2', "demo_run seed --force-demo")
    assert "python - seed --force-demo" in r.stderr


def test_ask_shows_sources_for_each_person_and_nothing_across_scopes(capsys):
    f = Fake()
    run(f, "seed")
    capsys.readouterr()
    assert run(f, "ask", "alice", "boiler", "maintenance", "contract", "cancellation") == 0
    assert "Boiler maintenance contract" in capsys.readouterr().out
    assert run(f, "ask", "bob", "boiler", "maintenance", "contract", "cancellation") == 0
    out = capsys.readouterr().out
    assert "Boiler maintenance contract" not in out and "nothing found" in out
    assert run(f, "ask", "carol", "x") == 2 and run(f, "ask", "alice") == 2
    assert not [c for c in f.calls if c[0] not in ("GET", "POST")]


def test_a_store_nobody_has_written_to_yet_is_empty_not_an_error():
    class Fresh(Fake):
        def _mem0(self, method, p, qs, body):
            if p == "/v1/memories/" and method == "GET" and not self.mem:
                return 500, {"detail": "internal server error"}      # what a fresh demo stack answers to the first list
            return super()._mem0(method, p, qs, body)
    f = Fresh()
    f.users["demo-admin"] = {"user_id": "demo-admin", "kind": "human", "active": True, "emails": ["a@example.com"]}
    assert run(f, "seed") == 0 and f.mem
