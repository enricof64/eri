# SPDX-License-Identifier: MPL-2.0
"""scripts/demo_world.py (the pure generator) and the module seeders of scripts/demo-seed.py (tasks, contacts, calendar,
notes, chats, mail) against an in-memory fake of the routes. No network, no database, no clock: the anchor day is pinned."""
from __future__ import annotations

import datetime as dt
import importlib.util
import mailbox
import re
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from test_demo_seed import Fake, run

ROOT = Path(__file__).resolve().parent.parent
ANCHOR = dt.date(2026, 12, 24)
_spec = importlib.util.spec_from_file_location("demo_world", ROOT / "scripts" / "demo_world.py")
dw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dw)
_spec2 = importlib.util.spec_from_file_location("demo_seed2", ROOT / "scripts" / "demo-seed.py")
ds = importlib.util.module_from_spec(_spec2)
_spec2.loader.exec_module(ds)


@pytest.fixture(scope="module")
def world():
    return dw.build_world(ANCHOR)


# ── the generator ───────────────────────────────────────────────────────────

def test_world_is_deterministic_and_anchored(world):
    assert dw.world_digest(dw.build_world(ANCHOR)) == dw.world_digest(world)
    assert dw.world_digest(dw.build_world(ANCHOR + dt.timedelta(days=1))) != dw.world_digest(world)
    assert dw.world_digest(dw.build_world(ANCHOR, seed=1)) != dw.world_digest(world)


def _all_text(world) -> str:
    parts = []

    def walk(x):
        if isinstance(x, bytes):
            try:
                parts.append(x.decode("utf-8"))
            except UnicodeDecodeError:
                pass
        elif isinstance(x, dict):
            [walk(v) for v in x.values()]
        elif isinstance(x, (list, tuple)):
            [walk(v) for v in x]
        elif isinstance(x, str):
            parts.append(x)
    walk(world)
    return "\n".join(parts)


def test_nothing_real_in_the_world(world):
    text = _all_text(world)
    emails = {e.rstrip(".") for e in re.findall(r"[\w.+-]+@[\w.-]+\.[a-z]+", text)}
    assert emails
    assert all(re.search(r"(@example\.(org|test|com)|\.example(\.org|\.com|\.test)?|@eri-demo\.example)$", e) for e in emails), \
        sorted(e for e in emails if not re.search(r"example", e))
    phones = set(re.findall(r"\+\d[\d ]{6,}", text))
    assert phones and all(p.startswith("+1 555 01") for p in phones), phones
    assert not re.search(r"\b[A-Z]{2}\d{2}\s?[A-Z0-9]{4}\s?\d{4}", text), "an IBAN-looking string"
    assert not re.search(r"https?://(?!example\.)", text), "a real host"


def test_every_module_has_believable_volume(world):
    assert len(world["tasks"]) >= 20 and {t["owner"] for t in world["tasks"]} == {"demo-alice", "demo-bob", "demo-family"}
    assert any(dt.date.fromisoformat(t["due"]) < ANCHOR for t in world["tasks"]), "an overdue task for the demo"
    assert len(world["notes"]) >= 10 and len(world["chats"]) >= 6
    c = world["contacts"]
    assert len(c["people"]) >= 10 and len(c["activities"]) >= len(c["people"]) and len(c["reminders"]) == len(c["people"])
    assert len({p["key"] for p in c["people"]}) == len(c["people"])
    births = [e for e in world["calendar"] if e["summary"].startswith("Birthday:")]
    assert len(births) == len(c["people"]) and all(e["all_day"] and e["rrule"] == "FREQ=YEARLY" for e in births)
    assert all(dt.date.fromisoformat(r["initial_date"]) >= ANCHOR for r in c["reminders"])
    assert len({e["uid"] for e in world["calendar"]}) == len(world["calendar"])
    assert sum(1 for e in world["calendar"] if e.get("rrule", "").startswith("FREQ=WEEKLY")) == 2
    assert any(dt.date.fromisoformat(e["start"][:10]) < ANCHOR for e in world["calendar"])


def test_mail_is_a_real_mbox_with_invitations_and_attachments(world, tmp_path):
    box = world["mail"]["demo-alice"]
    path = tmp_path / "a.mbox"
    path.write_bytes(box)
    mb = mailbox.mbox(str(path))
    msgs = list(mb)
    assert len(msgs) == 200 and len(list(mailbox.mbox(str(_w(tmp_path, world["mail"]["demo-bob"]))))) == 120
    ids = [m["Message-ID"] for m in msgs]
    assert len(set(ids)) == 200
    kinds = {p.get_content_type() for m in msgs for p in m.walk()}
    assert {"text/calendar", "image/png", "text/plain"} <= kinds
    assert sum(1 for m in msgs if m["Subject"].startswith("Invitation:")) >= 15
    assert dw.mbox_attachments(box) >= 40


def _w(tmp, data):
    p = tmp / "b.mbox"
    p.write_bytes(data)
    return p


def test_files_have_documents_images_a_shared_folder_and_a_public_link(world):
    f = world["files"]
    assert set(f["spaces"]) == {"demo-alice", "demo-bob", "demo-family"}
    names = [p for files in f["spaces"].values() for p in files]
    assert any(n.endswith(".png") for n in names) and any(n.endswith(".md") for n in names) and any(n.endswith(".csv") for n in names)
    for files in f["spaces"].values():
        for p, data in files.items():
            assert ".." not in p and not p.startswith("/") and isinstance(data, bytes)
            if p.endswith(".png"):
                assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert f["shares"] and f["shares"][0]["role"] == "editor"
    assert f["public_links"] and f["public_links"][0]["days"] <= 14


def test_finance_has_18_months_roles_recurring_reserves_and_a_forecast(world):
    fin = world["finance"]
    roles = {a["tipo"] for a in fin["accounts"]}
    assert roles == {"personale", "cointestato"}
    assert any(len(a["titolari"]) == 2 for a in fin["accounts"])
    first = dt.date.fromisoformat(fin["first"])
    assert (ANCHOR.year - first.year) * 12 + ANCHOR.month - first.month == 18
    cur = fin["csv"]["alice-current"].splitlines()
    dates = [r.split(",")[0] for r in cur[1:]]
    assert dates[0] < "2025-07" and dates[-1] <= ANCHOR.isoformat() and len(cur) > 80
    assert sum("PAYSLIP" in r for r in cur) >= 18, "a payslip-like income every month"
    assert fin["recurring"] and fin["reserves"] and fin["forecast"]["monthly_net_income"] > 0
    assert all(isinstance(a["balance"], float) for a in fin["accounts"])


def test_phone_and_threads_exist_for_the_export(world):
    p = world["phone"]
    assert {c["direction"] for c in p["calls"]} == {"in", "out", "missed"} and len(p["threads"]) >= 3


# ── the seeders, against a fake of the routes ───────────────────────────────

class ModFake(Fake):
    """Fake + tasks, crm, calendar, device tokens and the brain-assist routes the module seeders use."""

    def __init__(self, backends=("tasks", "crm", "calendar", "assist")):
        super().__init__()
        self.b = set(backends)
        self.tasks, self.contacts, self.cnotes, self.acts, self.rems, self.events = [], [], [], [], [], {}
        self.notes, self.convs, self.turns, self.jobs, self.imported = [], [], [], {}, []
        self.minted, self.revoked, self.n = 0, 0, 0
        self.tokuser, self.boxes = {}, set()

    def call(self, method, base, path, body=None, timeout=0, token=None, raw=None, service=False):
        if path.startswith("/v1/app-login/"):
            assert service, "the service-only routes must be called without the admin header"
        self.calls.append((method, base, path))
        u = urlparse(path)
        p, qs = unquote(u.path), {k: v[0] for k, v in parse_qs(u.query).items()}
        if base == "assist":
            return self._assist(method, p, qs, body, token, raw) if "assist" in self.b else (404, "no")
        if base == "mem0":
            r = self._brainapi(method, p, qs, body)
            if r is not None:
                return r
        return super().call(method, base, path, body, timeout)

    def _brainapi(self, method, p, qs, body):
        if p == "/v1/app-login/mint":
            self.minted += 1
            tok = f"sbmcp_{self.minted:040d}"
            self.tokuser[tok] = body["user_id"]
            return (200, {"token": tok, "name": body["name"]}) if "assist" in self.b else (404, "no")
        if p == "/v1/app-login/revoke":
            self.revoked += 1
            return 200, {}
        if p.startswith("/v1/tasks"):
            if "tasks" not in self.b:
                return 503, "no"
            if method == "GET":
                return 200, {"configured": True, "tasks": [t for t in self.tasks if t["user"] == qs["user_id"]]}
            if method == "POST":
                self.n += 1
                self.tasks.append({"id": f"t{self.n:05d}", "user": body["user_id"], "title": body["title"]})
                return 201, {}
            if method == "DELETE":
                self.tasks = [t for t in self.tasks if t["id"] != p.rsplit("/", 1)[1]]
                return 200, {}
        if p.startswith("/v1/crm"):
            if "crm" not in self.b:
                return 503, "no"
            if p == "/v1/crm/contacts" and method == "GET":
                return 200, {"contacts": [c for c in self.contacts if c["user"] == qs["user_id"]]}
            if p == "/v1/crm/contacts":
                self.n += 1
                self.contacts.append({"id": self.n, "user": body["user_id"], "first_name": body["first_name"], "last_name": body["last_name"]})
                return 200, {"id": self.n}
            bucket = {"/v1/crm/notes": self.cnotes, "/v1/crm/activities": self.acts, "/v1/crm/reminders": self.rems}[p]
            bucket.append(body)
            return 200, {}
        if p.startswith("/v1/calendar/events"):
            if "calendar" not in self.b:
                return 503, "no"
            if method == "POST":
                if body["uid"] in self.events:
                    return 409, "uid exists"
                self.events[body["uid"]] = body
                return 200, {}
            if method == "DELETE":
                self.events.pop(p.rsplit("/", 1)[1], None)
                return 200, {}
        return None

    def _assist(self, method, p, qs, body, token, raw):
        assert token and token.startswith("sbmcp_"), "assist routes act as the person"
        if p == "/v1/notes":
            if method == "GET":
                return 200, {"notes": [{"id": i, "title": n["title"]} for i, n in enumerate(self.notes)]}
            self.notes.append(body)
            return 201, {}
        if p == "/v1/history/conversations" and method == "GET":
            return 200, {"results": [{"id": c["id"], "title": c["title"]} for c in self.convs], "next_before": None}
        if p == "/v1/history/conversations":
            self.convs.append({"id": f"c{len(self.convs)}", "title": body["title"]})
            return 201, {"id": self.convs[-1]["id"]}
        if p.endswith("/offline-turns"):
            self.turns.extend(body["messages"])
            return 200, {}
        if p == "/v1/mail/mailboxes":
            return 200, {"mailboxes": [{"id": "file-x", "kind": "file"}] if self.tokuser[token] in self.boxes else []}
        if p == "/v1/mail/import" and method == "GET":
            return 200, {"enabled": True, "limits": {"chunk_bytes": 262144}, "imports": []}
        if p == "/v1/mail/import/uploads" and method == "POST":
            jid = f"u{len(self.jobs)}"
            self.jobs[jid] = {"size": body["size"], "got": bytearray(), "phase": "uploading"}
            return 200, {"id": jid}
        m = re.fullmatch(r"/v1/mail/import/uploads/(\w+)(/\w+)?", p)
        if m:
            job, tail = self.jobs[m.group(1)], m.group(2)
            if tail == "/chunk":
                assert int(qs["offset"]) == len(job["got"]) and len(raw) <= 262144
                job["got"] += raw
                return 200, {}
            if tail == "/plan":
                assert len(job["got"]) == job["size"]
                job["phase"] = "planned"
                return 200, {}
            if tail == "/start":
                assert body["confirm_token"] == "ct"
                job["phase"] = "done"
                self.imported.append(bytes(job["got"]))
                self.boxes.add(self.tokuser[token])
                return 200, {}
            return 200, {"phase": job["phase"], "confirm_token": "ct"}
        return 404, "no route"


def test_all_modules_seed_and_a_second_run_adds_nothing():
    f = ModFake()
    assert run(f, "seed", "--modules", "all", "--anchor", ANCHOR.isoformat()) == 0
    n = (len(f.tasks), len(f.contacts), len(f.cnotes), len(f.acts), len(f.rems), len(f.events), len(f.notes), len(f.convs), len(f.turns), len(f.imported))
    assert n[0] >= 20 and n[1] >= 10 and n[2] == n[1] and n[3] >= n[1] and n[4] == n[1] and n[5] >= 30
    assert n[6] >= 10 and n[7] >= 6 and n[8] >= 12 and n[9] == 2
    assert len(f.imported[0]) > 100_000
    assert f.minted == f.revoked and f.minted > 0, "every seeding token is revoked"
    assert run(f, "seed", "--modules", "all", "--anchor", ANCHOR.isoformat()) == 0
    n2 = (len(f.tasks), len(f.contacts), len(f.cnotes), len(f.acts), len(f.rems), len(f.events), len(f.notes), len(f.convs), len(f.turns))
    assert n2 == n[:9], "idempotent"
    assert len(f.imported) == 2, "a person who has a mail archive is not imported again (a second import would add a second archive)"


def test_a_missing_backend_is_a_skip_not_a_failure(capsys):
    f = ModFake(backends=("tasks",))
    assert run(f, "seed", "--modules", "all", "--anchor", ANCHOR.isoformat()) == 0
    out = capsys.readouterr().out
    assert "contacts: skipped" in out and "calendar: skipped" in out and "mail: skipped" in out and "tasks: " in out
    assert f.tasks and not f.contacts and not f.events


def test_modules_flag_and_export(tmp_path, capsys):
    f = ModFake()
    assert run(f, "seed", "--modules", "tasks", "--export-dir", str(tmp_path), "--anchor", ANCHOR.isoformat()) == 0
    assert f.tasks and not f.events and not f.notes
    assert (tmp_path / "finance" / "joint.csv").exists() and (tmp_path / "phone" / "phone.json").exists()
    assert list((tmp_path / "files" / "demo-alice").rglob("*.png"))
    with pytest.raises(SystemExit):
        run(f, "seed", "--modules", "nonsense")
    capsys.readouterr()


def test_dry_run_touches_no_module():
    f = ModFake()
    assert run(f, "seed", "--modules", "all", "--dry-run") == 0
    assert not [c for c in f.calls if c[0] != "GET"]


def test_reset_removes_module_rows_before_deactivating():
    f = ModFake()
    run(f, "seed", "--modules", "all", "--anchor", ANCHOR.isoformat())
    assert run(f, "reset", "--modules", "all") == 0
    assert not f.tasks and not f.events
    assert all(f.users[i]["active"] is False for i in ds.DEMO_IDS)


# ── the loaders that run in other containers ────────────────────────────────

def test_files_loader_writes_a_tree_once(tmp_path):
    sp = importlib.util.spec_from_file_location("demo_seed_files", ROOT / "scripts" / "demo-seed-files.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    n, changed = m.write_tree(str(tmp_path), ANCHOR)
    assert n == changed >= 25 and (tmp_path / "shares.json").exists()
    assert (tmp_path / "demo-family" / "Shared" / "Holiday" / "cottage-photo.png").read_bytes().startswith(b"\x89PNG")
    assert m.write_tree(str(tmp_path), ANCHOR) == (n, 0), "idempotent: nothing rewritten"


def test_finance_loader_only_names_demo_people_and_parses():
    import ast
    src = (ROOT / "scripts" / "demo-seed-finance.py").read_text(encoding="utf-8")
    ast.parse(src)
    assert "startswith(\"demo-\")" in src and "import_statement" in src and "add_manual_account" in src
    w = dw.build_world(ANCHOR)["finance"]
    assert all(a["person"].startswith("demo-") for a in w["accounts"])


def test_installer_puts_the_generator_in_front_of_the_seeder():
    assert "demo_world.py" in (ROOT / "install" / "demo.sh").read_text(encoding="utf-8")
    assert "__main__" not in (ROOT / "scripts" / "demo_world.py").read_text(encoding="utf-8"), \
        "the generator is concatenated with the seeder: it must not run on its own"


def test_the_review_account_gets_a_twin_when_it_exists_and_is_ours():
    f = ModFake()
    f.users["demo-reviewer"] = {"user_id": "demo-reviewer", "kind": "human", "active": True, "memberships": ["demo-family"],
                                "emails": ["demo-reviewer@eri-demo.example"]}
    assert run(f, "seed", "--modules", "all", "--anchor", ANCHOR.isoformat()) == 0
    assert any(t["user"] == "demo-reviewer" for t in f.tasks) and any(c["user"] == "demo-reviewer" for c in f.contacts)
    assert any(d["user_id"] == "demo-reviewer" for d in f.docs) and any(m["user_id"] == "demo-reviewer" for m in f.mem.values())
    g = ModFake()
    g.users["demo-reviewer"] = {"user_id": "demo-reviewer", "kind": "human", "active": True, "emails": ["x@example.com"]}
    assert run(g, "seed", "--modules", "all", "--anchor", ANCHOR.isoformat()) == 0
    assert not any(t["user"] == "demo-reviewer" for t in g.tasks), "a foreign account of that name gets nothing"


def test_the_default_seeds_the_brain_only_so_the_installer_demo_stays_removable():
    f = ModFake()
    assert run(f, "seed", "--anchor", ANCHOR.isoformat()) == 0
    assert f.docs and not (f.tasks or f.contacts or f.events or f.notes or f.convs or f.imported)
    assert not any(c[2].startswith(("/v1/tasks", "/v1/crm", "/v1/calendar", "/v1/mail")) for c in f.calls)


def test_finance_history_does_not_change_when_the_window_slides():
    a = dw.build_world(ANCHOR)["finance"]["csv"]
    b = dw.build_world(ANCHOR + dt.timedelta(days=45))["finance"]["csv"]
    for key in a:
        lo = min(r.split(",")[0] for r in b[key].splitlines()[1:])
        old = [r for r in a[key].splitlines()[1:] if lo <= r.split(",")[0] < "2026-12-01"]
        assert old and all(r in b[key] for r in old), key


def test_a_second_seed_is_not_refused_because_the_review_account_now_holds_data():
    f = ModFake()
    f.users["demo-reviewer"] = {"user_id": "demo-reviewer", "kind": "human", "active": True, "memberships": ["demo-family"],
                                "emails": ["demo-reviewer@eri-demo.example"]}
    assert run(f, "seed", "--modules", "all", "--anchor", ANCHOR.isoformat()) == 0
    assert any(m["user_id"] == "demo-reviewer" for m in f.mem.values())
    assert run(f, "seed", "--modules", "all", "--anchor", ANCHOR.isoformat()) == 0, "the nightly seed must not stop on the review account's own rows"
