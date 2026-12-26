# SPDX-License-Identifier: MPL-2.0
"""SPEC §235: undo log, phase 0. Records, never undoes; counts only; never content.
Fictional data only."""
import asyncio
import json
import os
import re
import stat
import time

import pytest

from assist import orchestrator, undo_log
from assist.finance import cashflow_tools as finance_cashflow_tools, entity_tools as finance_entity_tools
from assist.filing import custodian as filing_custodian
from assist.auth import Principal
from assist.tools import REGISTRY, ServerTool, ToolContext, kiwix, mail, mail_attach, nextcloud, ops, ops_azione, report, valhalla, share
from conftest import bearer

CANARY = "ZXCANARYQ"


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    monkeypatch.setenv("UNDO_LOG_STORE", str(tmp_path / "undo_log.sqlite"))
    monkeypatch.delenv("UNDO_LOG", raising=False)
    return tmp_path / "undo_log.sqlite"


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("UNDO_LOG", "1")


def _ctx(user="alice", scope="t:1"):
    p = Principal(user_id=user, scopes=(user,), token_name="app", declared_scope=user)
    return ToolContext(principal=p, idem_scope=scope, turn_id=scope, user_text="do it")


def _call(ctx, name, args, cid="c1"):
    return asyncio.run(orchestrator._exec_tool(
        ctx, {"id": cid, "function": {"name": name, "arguments": json.dumps(args)}}))


@pytest.fixture
def fx(monkeypatch):
    state = {"mode": "ok"}

    async def handler(ctx, args):
        m = state["mode"]
        if m == "raise":
            raise RuntimeError(f"boom {CANARY}-exc")
        if m == "draft":
            ctx.confirm = {"id": "d1", "tool": "task_add", "text": "draft"}
            return "DRAFT"
        if m == "card":
            ctx.mail_card = {"id": "mc_" + "0" * 32, "state": "draft"}
            return "CARD PREPARED, NOT SENT"
        if m == "asked":
            report(no_undo=True)
            return "an approval card is shown; nothing executed"
        if m == "refuse":
            return "Not created: missing title"
        report(source=CANARY + "-src", detail=CANARY + "-detail", results=3)
        return f"created {CANARY}-result"
    params = {"type": "object", "properties": {"title": {"type": "string"}, "id": {"type": "string"},
                                               "entity_id": {"type": "string"}, "action": {"type": "string"}}}
    monkeypatch.setitem(REGISTRY, "task_add", ServerTool("task_add", "t", params, handler, idempotency="key"))
    monkeypatch.setitem(REGISTRY, "task_update", ServerTool("task_update", "t", params, handler, idempotency="natural"))
    monkeypatch.setitem(REGISTRY, "home_control", ServerTool("home_control", "t", params, handler, idempotency="key"))
    monkeypatch.setitem(REGISTRY, "task_list", ServerTool("task_list", "t", params, handler, idempotency="natural"))
    monkeypatch.setitem(REGISTRY, "mail_send", ServerTool("mail_send", "t", params, handler, idempotency="key"))
    return state


def _rows(path):
    import sqlite3
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in c.execute("SELECT * FROM undo_log ORDER BY id")]
    finally:
        c.close()


# ── declarations (structural) ───────────────────────────────────────────────

@pytest.fixture(scope="module")
def full_registry():
    before = dict(REGISTRY)
    mail.register_all()
    mail_attach.register_all()
    share.register_all()
    assert nextcloud.TOOLS
    ops.register_all()
    ops_azione.register_all()
    finance_entity_tools.register_all()               # SPEC 926.4: registered only with FINANCE_ENTITIES_ENABLED
    filing_custodian.register_tools()                 # SPEC §999.9b: registered only with FILING_CUSTODIAN
    from assist import urgent_call
    urgent_call.register_tools()                      # registered only with URGENT_CALL_ENABLED
    finance_cashflow_tools.register_all()             # CF12: registered only with FINANCE_CASHFLOW_AGENT_ENABLED
    for t in (kiwix.CERCA, kiwix.LEGGI, valhalla.PERCORSO, valhalla.ISOCRONA):
        REGISTRY.setdefault(t.name, t)
    yield REGISTRY
    REGISTRY.clear()
    REGISTRY.update(before)


def test_every_registered_tool_has_a_reversibility_declaration(full_registry):
    missing = sorted(set(full_registry) - set(undo_log.REVERSIBILITY))
    assert not missing, (f"{missing}: add them to undo_log.REVERSIBILITY (SPEC §235): reversible / "
                         "compensable / irreversible, or NO_EFFECT if read-only")
    stale = sorted(set(undo_log.REVERSIBILITY) - set(full_registry))
    assert not stale, f"declared but no longer registered: {stale}"


def test_classes_are_valid_and_the_effectful_idempotency_tools_are_not_read_only(full_registry):
    for n, r in undo_log.REVERSIBILITY.items():
        assert r.cls in undo_log.ALL_CLASSES, n
    for n, t in full_registry.items():
        if t.idempotency == "key":
            assert undo_log.REVERSIBILITY[n].cls != undo_log.NONE, f"{n} is guarded as an effect but logged as none"
    # tools declared `natural` or `none` for idempotency that DO write
    for n in ("task_update", "calendar_move", "camera_privacy", "whatsapp_trust", "ticket_update",
              "terapia_annulla", "browser_click", "browser_type", "browser_select", "browser_login", "browser_point"):
        assert undo_log.REVERSIBILITY[n].cls != undo_log.NONE, n


def test_every_phone_action_is_classified():
    from assist.agents.service import DEVICE_TOOLS
    assert not [n for n in list(DEVICE_TOOLS) + ["current_location"] if n not in undo_log.DEVICE]
    assert all(c in undo_log.ALL_CLASSES for c in undo_log.DEVICE.values())


def test_summary_of_the_classes_is_stable(full_registry):
    n = {c: 0 for c in undo_log.ALL_CLASSES}
    for r in undo_log.REVERSIBILITY.values():
        n[r.cls] += 1
    assert n[undo_log.REVERSIBLE] >= 10 and n[undo_log.COMPENSABLE] >= 10 and n[undo_log.IRREVERSIBLE] >= 9


# ── recording ───────────────────────────────────────────────────────────────

def test_flag_off_by_default_writes_nothing_and_creates_no_file(fx, _store):
    assert not undo_log.enabled()
    _call(_ctx(), "task_add", {"title": "x"})
    assert not _store.exists()


def test_records_class_status_person_key_and_nothing_else(on, fx, _store):
    _call(_ctx(), "task_add", {"title": "Buy milk"})
    _call(_ctx(), "task_list", {})                       # read-only: no row
    r = _rows(_store)
    assert len(r) == 1
    assert (r[0]["tool"], r[0]["cls"], r[0]["status"], r[0]["person"]) == ("task_add", "reversible", "done", "alice")
    assert re.fullmatch(r"[0-9a-f]{64}", r[0]["idem_key"])
    assert abs(r[0]["ts"] - time.time()) < 60 and r[0]["expires"] > r[0]["ts"] + 29 * 86400


def test_statuses_failed_refused_and_draft(on, fx, _store):
    fx["mode"] = "raise"
    _call(_ctx(scope="t:a"), "task_add", {"title": "a"})
    fx["mode"] = "refuse"
    _call(_ctx(scope="t:b"), "task_add", {"title": "b"})
    fx["mode"] = "draft"
    _call(_ctx(scope="t:c"), "task_add", {"title": "c"})        # a draft is not an effect
    assert [(r["status"]) for r in _rows(_store)] == ["unknown", "refused"]


def test_an_unguarded_tool_still_gets_a_row_and_a_replay_does_not(on, fx, _store):
    _call(_ctx(), "task_update", {"id": "T-1", "title": "x"})   # idempotency=natural but it writes
    _call(_ctx(), "task_add", {"title": "same"})
    _call(_ctx(), "task_add", {"title": "same"})                # replayed: the effect did not run again
    assert [r["tool"] for r in _rows(_store)] == ["task_update", "task_add"]


def test_inverse_is_a_name_with_ids_only(on, fx, _store):
    _call(_ctx(), "home_control", {"entity_id": "light.kitchen", "action": "turn_on", "value": 50})
    _call(_ctx(), "task_update", {"id": "tk_8f3a21", "title": f"{CANARY} free text"})
    _call(_ctx(), "task_update", {"id": f"not an id {CANARY}"})
    _call(_ctx(), "mail_send", {"title": "x"})
    for i, bare in enumerate(("Latte", "bob@example.org", "light", "Marco")):     # id-shaped content must not pass
        _call(_ctx(scope=f"t:b{i}"), "task_update", {"id": bare})
        _call(_ctx(scope=f"t:c{i}"), "home_control", {"entity_id": bare, "action": "toggle"})
        _call(_ctx(scope=f"t:d{i}"), "ticket_update", {"key": bare})
    r = _rows(_store)
    assert all(json.loads(x["inverse_args"] or "{}").get("id") not in ("Latte", "Marco") for x in r)
    assert not any(b in (x["inverse_args"] or "") for x in r for b in ("Latte", "Marco", "bob@", "\"light\""))
    assert (r[0]["inverse"], json.loads(r[0]["inverse_args"])) == (
        "home_control", {"entity_id": "light.kitchen", "action": "turn_off"})
    assert (r[1]["inverse"], json.loads(r[1]["inverse_args"])) == ("task_update", {"id": "tk_8f3a21"})
    assert r[2]["inverse_args"] == ""                  # an id that is not an id is dropped
    assert (r[3]["cls"], r[3]["inverse"]) == ("irreversible", "")


def test_mcp_tool_is_unknown_unless_read_only(on, fx, _store):
    async def h(ctx, args):
        return "ok"
    ctx = _ctx()
    ctx.extra_tools = {"mcp__n__w": ServerTool("mcp__n__w", "w", {"type": "object", "properties": {}}, h, idempotency="key"),
                       "mcp__n__r": ServerTool("mcp__n__r", "r", {"type": "object", "properties": {}}, h,
                                               idempotency="natural", read_only=True)}
    _call(ctx, "mcp__n__w", {})
    _call(ctx, "mcp__n__r", {})
    r = _rows(_store)
    assert [(x["tool"], x["cls"]) for x in r] == [("mcp__n__w", "unknown")]


def test_per_action_predicates():
    assert undo_log.classify("timer", {"action": "list"})[0] == undo_log.NONE
    assert undo_log.classify("timer", {"action": "start"})[0] == undo_log.REVERSIBLE
    assert undo_log.classify("whatsapp_trust", {"action": "list"})[0] == undo_log.NONE
    assert undo_log.classify("brand_new_tool", {})[0] == undo_log.UNKNOWN


# ── privacy: the canary ─────────────────────────────────────────────────────

def test_no_content_is_ever_stored(on, fx, _store):
    big = {"title": f"{CANARY}-title", "id": f"{CANARY} with spaces", "entity_id": f"{CANARY} ent",
           "action": f"{CANARY}-act", "body": f"{CANARY}-body", "subject": f"{CANARY}-subj",
           "notes": f"{CANARY}-note", "name": f"{CANARY}-name"}
    for i, mode in enumerate(("ok", "raise", "refuse")):
        fx["mode"] = mode
        for tool in ("task_add", "task_update", "home_control", "mail_send"):
            _call(_ctx(scope=f"t:{i}"), tool, big)
    from assist import undo_log as u
    c = u._db()
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.close()
    blob = b"".join(open(os.path.join(os.path.dirname(_store), f), "rb").read()
                    for f in os.listdir(os.path.dirname(_store)) if f.startswith("undo_log.sqlite"))
    assert CANARY.encode() not in blob
    assert b"task_add" in blob and b"alice" in blob            # positive control: the file is really read
    assert len(_rows(_store)) >= 8


def test_store_mode_is_0600_and_secure_delete(on, fx, _store):
    _call(_ctx(), "task_add", {"title": "x"})
    assert stat.S_IMODE(os.stat(_store).st_mode) == 0o600
    c = undo_log._db()
    try:
        assert c.execute("PRAGMA secure_delete").fetchone()[0] in (1, 2)
    finally:
        c.close()


def test_a_broken_store_never_fails_the_tool(on, fx, monkeypatch, tmp_path):
    (tmp_path / "afile").write_text("x")
    monkeypatch.setenv("UNDO_LOG_STORE", str(tmp_path / "afile" / "x.sqlite"))   # a directory that is a file
    out = _call(_ctx(), "task_add", {"title": "x"})
    assert out[3] is True


# ── retention and measurement ───────────────────────────────────────────────

def test_purge_removes_only_expired(on, fx, _store, monkeypatch):
    now = time.time()
    undo_log.insert("alice", "", "task_add", "reversible", "done", now=now - 40 * 86400)
    undo_log.insert("alice", "", "task_add", "reversible", "done", now=now)
    assert undo_log.purge() == 1
    assert len(_rows(_store)) == 1
    monkeypatch.setenv("UNDO_LOG_RETENTION_D", "1")
    undo_log.insert("alice", "", "task_add", "reversible", "done", now=now - 2 * 86400)
    assert undo_log.purge() == 1


def test_stats_counts_per_class_and_scopes_by_person(on, _store):
    for _ in range(3):
        undo_log.insert("alice", "", "home_control", "compensable", "done")
    undo_log.insert("alice", "", "mail_send", "irreversible", "done")
    undo_log.insert("alice", "", "task_add", "reversible", "refused")      # did nothing: not counted
    undo_log.insert("bob", "", "task_add", "reversible", "done")
    undo_log.insert("bob", "", "mcp__x", "unknown", "done")
    allp = undo_log.stats(None)
    assert allp["total"] == 6 and allp["by_class"]["compensable"] == 3
    assert allp["share"]["compensable"] == 0.5 and allp["by_tool"]["home_control"]["calls"] == 3
    assert allp["by_status"]["refused"] == 1
    mine = undo_log.stats("bob")
    assert mine["total"] == 2 and "home_control" not in mine["by_tool"]
    assert "home_control" in undo_log.render(allp)
    assert undo_log.stats("alice", days=7, now=time.time() + 30 * 86400)["total"] == 0


def test_stats_endpoint_owner_sees_all_a_person_is_refused(on, client, fake, monkeypatch):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    fake.add_token("sbmcp_svc", "all", ["all"], name="integration")
    monkeypatch.setenv("OPS_OWNERS", "alice")
    undo_log.insert("alice", "", "task_add", "reversible", "done")
    undo_log.insert("bob", "", "mail_send", "irreversible", "done")
    undo_log.insert("bob", "", "mail_send", "irreversible", "done")
    # the conftest test tokens are sbmcp_<user>
    a = client.get("/v1/app/undo-log/stats", headers=bearer("sbmcp_alice"))
    only = client.get("/v1/app/undo-log/stats?person=bob", headers=bearer("sbmcp_alice"))
    assert only.json()["total"] == 2
    b = client.get("/v1/app/undo-log/stats", headers=bearer("sbmcp_bob"))
    svc = client.get("/v1/app/undo-log/stats", headers=bearer("sbmcp_svc"))
    assert svc.status_code == 403
    assert a.status_code == 200 and a.json()["total"] == 3
    assert b.status_code == 403             # a person is not the owner: no read of the log


def test_a_prepared_email_card_is_not_an_effect(on, fx, _store):
    """SPEC §263: `mail_send` from a person's mailbox only stores a card: no undo-log row, and the
    idempotency claim is released (the person may ask for another card)."""
    fx["mode"] = "card"
    ctx = _ctx()
    _call(ctx, "mail_send", {"title": "x"})
    def rows():
        import sqlite3
        try:
            return _rows(_store)
        except sqlite3.OperationalError:       # never created: nothing was recorded
            return []
    assert ctx.mail_card and rows() == []
    ctx2 = _ctx()
    _call(ctx2, "mail_send", {"title": "x"})
    assert ctx2.mail_card and rows() == []


def test_a_call_that_only_asked_for_an_approval_is_not_an_effect(on, fx, _store):
    """SPEC §312: the effect of an approved MCP write is recorded when it RUNS
    (`record_approved`), not when the call that asked for the approval returns."""
    fx["mode"] = "asked"
    _call(_ctx(), "task_add", {"title": "x"})
    import os
    assert not os.path.exists(_store) or _rows(_store) == []
    fx["mode"] = "ok"
    _call(_ctx(), "task_add", {"title": "y"}, cid="c2")
    assert len(_rows(_store)) == 1
