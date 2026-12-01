# SPDX-License-Identifier: AGPL-3.0-only
"""Archivio delle notifiche: notify() scrive sempre, l'app legge solo le proprie."""
import asyncio
import json
import time

import httpx
import pytest

from conftest import bearer
from assist import inbox, notify, push

EP = "https://ntfy.example.com/upErin1?up=1"


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("NOTIFY_INBOX_STORE", str(tmp_path / "notifications.sqlite"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    monkeypatch.delenv("NTFY_INTERNAL_BASE", raising=False)
    push.reset()
    inbox.reset()
    notify.reset_stats()
    notify.set_whatsapp_sender(None)
    yield
    push.reset()


def _register(tmp_path, user="erin"):
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": user, "device_id": "pixel9", "instance": "", "endpoint": EP,
         "updated": 1, "created": 1, "failures": 0}]}))


def _tokens(fake):
    fake.add_token("sbmcp_tok_e", "erin", ["erin", "family"])
    fake.add_token("sbmcp_tok_c", "cleo", ["cleo", "family"])


def run(coro):
    return asyncio.run(coro)


def test_delivered_notification_is_archived_with_full_body_and_id_in_push(fake, tmp_path):
    _register(tmp_path)
    seen = []
    fake.routes["POST ntfy.example.com/upErin1"] = lambda r: (seen.append(r), httpx.Response(200))[1]
    long_body = "Buongiorno. " + "agenda " * 400          # ~2800 caratteri: il push lo taglia
    res = run(notify.notify("erin", {"title": "Buongiorno", "body": long_body,
                                       "deep_link": "brain://today"},
                            category="briefing", source="job:briefing"))
    assert res.delivered and res.notification_id
    pushed = json.loads(seen[0].content)
    assert pushed["notification_id"] == res.notification_id
    assert len(pushed["body"]) <= 1000
    row = inbox.public(inbox.get(res.notification_id))
    assert row["body"] == long_body.strip()                # INTERO nell'archivio
    assert row["status"] == "delivered" and row["channels"]["push"]["ok"] is True
    assert (row["category"], row["source"], row["deep_link"]) == ("briefing", "job:briefing",
                                                                  "brain://today")
    assert row["read"] is False


def test_undelivered_notification_is_still_archived(fake):
    res = run(notify.notify("erin", {"title": "Allarme", "body": "porta aperta"},
                            category="alert", source="push:push-erin"))
    assert not res.delivered and res.notification_id
    row = inbox.public(inbox.get(res.notification_id))
    assert row["status"] == "undelivered" and "no push registration" in row["error"]
    assert row["channels"]["push"]["ok"] is False


def test_archive_failure_does_not_block_delivery(fake, tmp_path, monkeypatch):
    _register(tmp_path)
    fake.routes["POST ntfy.example.com/upErin1"] = lambda r: httpx.Response(200)
    monkeypatch.setenv("NOTIFY_INBOX_STORE", "/proc/nonexistent/x.sqlite")
    res = run(notify.notify("erin", {"title": "x", "body": "y"}))
    assert res.delivered and res.notification_id is None


def test_api_lists_only_own_notifications_paginated_and_filtered(client, fake):
    _tokens(fake)
    base = time.time() - 100
    ids = [inbox.record("erin", "briefing" if i % 2 else "job", f"n{i}", "b", None, "t",
                        created_at=base + i) for i in range(5)]
    inbox.record("cleo", "job", "di Cleo", "b", None, "t")
    r = client.get("/v1/app/notifications?limit=2", headers=bearer("sbmcp_tok_e")).json()
    assert [x["title"] for x in r["results"]] == ["n4", "n3"] and r["unread"] == 5
    r2 = client.get(f"/v1/app/notifications?limit=2&before={r['next_before']}",
                    headers=bearer("sbmcp_tok_e")).json()
    assert [x["title"] for x in r2["results"]] == ["n2", "n1"]
    r3 = client.get(f"/v1/app/notifications?before={r2['next_before']}",
                    headers=bearer("sbmcp_tok_e")).json()
    assert [x["title"] for x in r3["results"]] == ["n0"] and r3["next_before"] is None
    cat = client.get("/v1/app/notifications?category=briefing", headers=bearer("sbmcp_tok_e")).json()
    assert {x["title"] for x in cat["results"]} == {"n1", "n3"}
    assert client.get("/v1/app/notifications?category=boh",
                      headers=bearer("sbmcp_tok_e")).status_code == 422
    # Cleo non vede, non legge e non cancella quelle di Erin (404, non 403)
    assert [x["title"] for x in client.get("/v1/app/notifications",
                                           headers=bearer("sbmcp_tok_c")).json()["results"]] == ["di Cleo"]
    assert client.post(f"/v1/app/notifications/{ids[0]}/read",
                       headers=bearer("sbmcp_tok_c")).status_code == 404
    assert client.delete(f"/v1/app/notifications/{ids[0]}",
                         headers=bearer("sbmcp_tok_c")).status_code == 404
    assert client.get("/v1/app/notifications").status_code == 401


def test_api_read_unread_read_all_delete(client, fake):
    _tokens(fake)
    a = inbox.record("erin", "job", "a", "b", None, "t")
    b = inbox.record("erin", "reminder", "b", "b", None, "t")
    inbox.record("cleo", "job", "c", "b", None, "t")
    h = bearer("sbmcp_tok_e")
    assert client.get("/v1/app/notifications/unread-count", headers=h).json() == {"unread": 2}
    r = client.post(f"/v1/app/notifications/{a}/read", headers=h).json()
    assert r["notification"]["read"] is True and r["unread"] == 1
    unread = client.get("/v1/app/notifications?unread=true", headers=h).json()["results"]
    assert [x["id"] for x in unread] == [b]
    assert client.post("/v1/app/notifications/read-all", headers=h).json()["marked"] == 1
    assert client.get("/v1/app/notifications/unread-count", headers=h).json() == {"unread": 0}
    # read-all non tocca le notifiche degli altri
    assert client.get("/v1/app/notifications/unread-count",
                      headers=bearer("sbmcp_tok_c")).json() == {"unread": 1}
    assert client.delete(f"/v1/app/notifications/{a}", headers=h).json()["deleted"] == a
    assert client.delete(f"/v1/app/notifications/{a}", headers=h).status_code == 404
    assert [x["id"] for x in client.get("/v1/app/notifications", headers=h).json()["results"]] == [b]


def test_retention_purges_old_notifications(fake, monkeypatch):
    monkeypatch.setenv("NOTIFY_INBOX_RETENTION_DAYS", "90")
    now = time.time()
    old = inbox.record("erin", "job", "vecchia", "b", None, "t", created_at=now - 91 * 86400)
    new = inbox.record("erin", "job", "nuova", "b", None, "t", created_at=now - 89 * 86400)
    assert inbox.purge(now) == 1
    assert inbox.get(old) is None and inbox.get(new) is not None


def test_non_brain_deep_link_is_dropped():
    nid = inbox.record("erin", "job", "x", "y", "https://evil.example", "t")
    assert inbox.get(nid)["deep_link"] is None


def test_source_defaults_to_server_and_payload_can_carry_it(fake):
    a = run(notify.notify("erin", {"title": "t", "body": "b"}))
    b = run(notify.notify("erin", {"title": "t", "body": "b", "source": "script"}))
    assert inbox.get(a.notification_id)["source"] == "server"
    assert inbox.get(b.notification_id)["source"] == "script"
