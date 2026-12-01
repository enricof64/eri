# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §36.6: task_list / task_add / task_update on the caller's own store,
and the brief's tasks. Legacy (primary user on the single Vikunja account)
keeps the pre-§36 code: see test_agenda.py::test_task_update_keeps_title,
test_assist.py, test_steps.py. Fictional users; fake Nextcloud."""
import asyncio
from datetime import date, timedelta

import httpx

from conftest import bearer

from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext, close_report, open_report

from test_tasks_caldav import dav  # noqa: F401  (fixture)


def _ctx(user):
    return ToolContext(principal=Principal(user_id=user, scopes=(user,), token_name="t",
                                           declared_scope=user), user_text="", turn_id="t1")


def run(tool, user, args):
    return asyncio.run(REGISTRY[tool].handler(_ctx(user), args))


def test_add_list_update(dav):  # noqa: F811
    out = run("task_add", "alice", {"title": "Pagare bolletta", "due_date": "2026-10-16", "time": "18:00",
                                    "list": "casa", "priority": "alta", "labels": ["bollette"],
                                    "repeat": "FREQ=MONTHLY", "reminder_min": 30})
    assert out.startswith("Task creato: [") and "!alta" in out and "#bollette" in out and "↻" in out
    stored = next(iter(dav.cal("alice", "casa").objects.values()))[1]
    assert "TRIGGER;RELATED=END:-PT30M" in stored and "PRIORITY:1" in stored
    ref = out.split("[", 1)[1].split("]", 1)[0]

    listing = run("task_list", "alice", {})
    assert f"[{ref}] Pagare bolletta (scade 16/10 18:00)" in listing and "Comprare il latte" in listing
    assert run("task_list", "alice", {"list": "Casa"}).count("\n") == 1
    assert "Nessuna lista" in run("task_list", "alice", {"list": "Garage"})
    assert "Comprare il latte" in run("task_list", "alice", {"query": "latte"})

    sub = run("task_add", "alice", {"title": "Controllare importo", "parent": ref})
    assert "(sottotask)" in sub and "· Casa" in sub

    done = run("task_update", "alice", {"id": ref, "done": True})
    assert done.startswith("Fatto: «Pagare bolletta» si ripete, prossima scadenza (scade 16/")
    assert "18:00)" in done
    moved = run("task_update", "alice", {"id": ref, "due_date": "2026-11-20", "priority": "bassa"})
    assert "scade 20/11 18:00" not in moved and "20/11" in moved
    assert "non trovato" in run("task_update", "alice", {"id": "zzzzzz", "done": True})
    assert "Cosa cambio" in run("task_update", "alice", {"id": ref})


def test_couple_group_uses_the_actual_sender_not_the_shared_account(dav):  # noqa: F811
    """A couple_group's principal is the SHARED token (`team`, no connector of
    its own — see check_role_scope: it must carry no individual human scope).
    Before the fix, `_tasks_ctx` read `ctx.principal.user_id` directly, so
    every task_add from this channel resolved to `team` and failed
    `tasks.not_linked` even though the real sender (alice) has her own
    Nextcloud linked — exactly the bug found live (user=family, 2026-11-10)."""
    ctx = ToolContext(
        principal=Principal(user_id="team", scopes=("team",), token_name="t", declared_scope="team"),
        channel={"role": "couple_group", "sender_user": "alice"},
        user_text="", turn_id="t1")
    out = asyncio.run(REGISTRY["task_add"].handler(ctx, {"title": "Lista regali", "list": "Casa"}))
    assert out.startswith("Task creato: [")
    assert any("Lista regali" in v[1] for v in dav.cal("alice", "casa").objects.values())  # alice's own store


def test_couple_group_falls_back_to_the_token_when_sender_is_not_a_person(dav):  # noqa: F811
    """`caller.acting_user` itself falls back to the principal when the
    channel's sender isn't a registered human (or there's no channel at
    all) — unchanged behaviour for every call this fix doesn't touch."""
    ctx = ToolContext(
        principal=Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice"),
        user_text="", turn_id="t1")
    out = asyncio.run(REGISTRY["task_add"].handler(ctx, {"title": "Pane"}))
    assert out.startswith("Task creato: [")


def test_not_linked_is_a_sentence(dav):  # noqa: F811
    for tool, args in (("task_list", {}), ("task_add", {"title": "x"}), ("task_update", {"id": "a"})):
        rep, token = open_report()
        try:
            out = run(tool, "carol", args)
        finally:
            close_report(token)
        assert "No task store is linked" in out and "no drafts" in out
        # #377: a failure in the tool log (ok=false), not a silent ok=true
        assert rep.get("err") == "tasks.not_linked", tool


def test_brief_uses_own_tasks(client, fake, dav, monkeypatch):  # noqa: F811
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    run("task_add", "alice", {"title": "Rinnovare passaporto", "due_date": yesterday})
    fake.routes["GET mem0/v1/today"] = lambda req: httpx.Response(200, json={
        "date": date.today().isoformat(), "user_id": "alice", "events": [],
        "tasks": {"overdue": [], "due_soon": [], "open_count": 0}, "birthdays": [], "reminders": []})
    fake.llm_reply("ok")
    r = client.post("/v1/agenda/brief", headers=bearer("sbmcp_alice"), json={})
    assert r.status_code == 200, r.text
    assert "Rinnovare passaporto" in r.json()["full"]
