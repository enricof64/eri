# SPDX-License-Identifier: AGPL-3.0-only
"""Server copy of the phone SMS (SPEC §360.7): isolation between people, idempotence, search, erasure,
no text in logs. SQL runs on SQLite through a thin placeholder adapter; the fixtures are synthetic."""
from __future__ import annotations

import logging
import sqlite3

import pytest

from conftest import CALLERS, patch_server
from mem0api import phone_sms

SCHEMA = """CREATE TABLE brain_phone_sms (user_id text NOT NULL, msg_id text NOT NULL, conv_key text NOT NULL,
 address text NOT NULL, direction text NOT NULL, body text NOT NULL, ts_ms integer NOT NULL, is_mms integer NOT NULL DEFAULT 0,
 received_at integer NOT NULL, PRIMARY KEY (user_id, msg_id))"""

T0 = 1_700_000_000_000


class _Cur:
    def __init__(self, c):
        self.c = c

    def execute(self, sql, args=()):
        self.c.execute(sql.replace("%s", "?"), tuple(args))

    def fetchall(self):
        return self.c.fetchall()

    def fetchone(self):
        return self.c.fetchone()

    @property
    def rowcount(self):
        return self.c.rowcount

    def close(self):
        pass


class _Conn:
    def __init__(self, db):
        self.db = db

    def cursor(self):
        return _Cur(self.db.cursor())

    def commit(self):
        self.db.commit()

    def close(self):
        pass


@pytest.fixture
def db(monkeypatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.execute(SCHEMA)
    monkeypatch.setattr(phone_sms, "get_store", lambda: phone_sms.PhoneSmsStore(lambda: _Conn(conn)))
    return conn


def msg(key="612345678", body="hello", ts=T0, direction="in", **kw):
    return {"key": key, "address": "+33612345678", "direction": direction, "body": body, "ts_ms": ts, **kw}


def post(client, who, messages, user_id=""):
    return client.post("/v1/phone-sms/batch", json={"user_id": user_id, "messages": messages}, headers=CALLERS[who])


def test_batch_is_idempotent_and_dedupes_the_same_message(client, db):
    batch = [msg(), msg(body="a  b", ts=T0 + 1000), msg(body="a b", ts=T0 + 1500)]  # last two: same text, same second
    r = post(client, "bob-token", batch).json()
    assert r == {"received": 3, "stored": 3, "inserted": 2}
    assert post(client, "bob-token", batch).json()["inserted"] == 0  # a resumed batch changes nothing
    assert client.get("/v1/phone-sms/status", headers=CALLERS["bob-token"]).json()["count"] == 2


def test_two_identical_texts_in_different_seconds_are_two_messages(client, db):
    assert post(client, "bob-token", [msg(body="ok", ts=T0), msg(body="ok", ts=T0 + 30_000)]).json()["inserted"] == 2


def test_direction_is_part_of_the_identity(client, db):
    assert post(client, "bob-token", [msg(body="ok"), msg(body="ok", direction="out")]).json()["inserted"] == 2


def test_people_never_see_each_other(client, db):
    post(client, "bob-token", [msg(body="bob private")])
    post(client, "alice-token", [msg(body="alice private", key="699999999")])
    bob = client.get("/v1/phone-sms/conversations", headers=CALLERS["bob-token"]).json()["conversations"]
    assert [c["key"] for c in bob] == ["612345678"]
    # bob cannot read, write, search or erase alice's copy by naming her
    for method, url in (("get", "/v1/phone-sms/conversations?user_id=alice"), ("get", "/v1/phone-sms/search?q=private&user_id=alice"),
                        ("get", "/v1/phone-sms/conversations/699999999/messages?user_id=alice"),
                        ("delete", "/v1/phone-sms/conversations/699999999?user_id=alice"), ("delete", "/v1/phone-sms?user_id=alice")):
        assert getattr(client, method)(url, headers=CALLERS["bob-token"]).status_code == 403, url
    assert post(client, "bob-token", [msg()], user_id="alice").status_code == 403
    alice = client.get("/v1/phone-sms/search?q=private", headers=CALLERS["alice-token"]).json()["results"]
    assert [r["body"] for r in alice] == ["alice private"]


def test_the_signed_in_person_is_who_counts_not_the_service_token(client, db):
    # the dashboard sends the service token with the signed-in e-mail: bob only ever gets bob's copy
    post(client, "oidc-bob", [msg(body="from bob")])
    assert client.get("/v1/phone-sms/conversations", headers=CALLERS["oidc-bob"]).json()["conversations"][0]["last_body"] == "from bob"
    assert client.get("/v1/phone-sms/conversations", headers=CALLERS["oidc-alice"]).json()["conversations"] == []


def test_shared_scopes_are_refused(client, db):
    assert post(client, "alice-token", [msg()], user_id="family").status_code == 400


def test_unauthenticated_is_refused(client, db):
    assert client.get("/v1/phone-sms/conversations").status_code == 401


def test_thread_search_and_conversation_list(client, db):
    post(client, "bob-token", [msg(body="first", ts=T0), msg(body="second 100%", ts=T0 + 5000, direction="out"), msg(key="a:LA POSTE", body="colis", ts=T0 + 9000)])
    convs = client.get("/v1/phone-sms/conversations", headers=CALLERS["bob-token"]).json()["conversations"]
    assert [c["key"] for c in convs] == ["a:LA POSTE", "612345678"] and convs[1]["count"] == 2
    thread = client.get("/v1/phone-sms/conversations/612345678/messages", headers=CALLERS["bob-token"]).json()["messages"]
    assert [m["body"] for m in thread] == ["first", "second 100%"]  # oldest first
    assert [m["body"] for m in client.get("/v1/phone-sms/search?q=100%25", headers=CALLERS["bob-token"]).json()["results"]] == ["second 100%"]
    # a key with a space/colon (alphanumeric sender id) round-trips
    assert client.get("/v1/phone-sms/conversations/a:LA POSTE/messages", headers=CALLERS["bob-token"]).json()["messages"][0]["body"] == "colis"


def test_erasure_of_a_conversation_and_of_everything(client, db):
    post(client, "bob-token", [msg(), msg(key="699999999", body="x")])
    post(client, "alice-token", [msg(body="alice")])
    assert client.delete("/v1/phone-sms/conversations/699999999", headers=CALLERS["bob-token"]).json()["deleted"] == 1
    assert client.delete("/v1/phone-sms", headers=CALLERS["bob-token"]).json()["deleted"] == 1
    assert client.get("/v1/phone-sms/status", headers=CALLERS["bob-token"]).json()["count"] == 0
    assert client.get("/v1/phone-sms/status", headers=CALLERS["alice-token"]).json()["count"] == 1


def test_retention_trims_old_rows_of_that_person_only(client, db, monkeypatch):
    monkeypatch.setenv("PHONE_SMS_RETENTION_DAYS", "30")
    now = phone_sms._now_ms()
    post(client, "alice-token", [msg(body="alice old", ts=now - 90 * 86_400_000)])  # trimmed on alice's own next batch only
    post(client, "bob-token", [msg(body="old", ts=now - 90 * 86_400_000), msg(body="recent", ts=now - 1000)])
    assert [m["body"] for m in client.get("/v1/phone-sms/search?q=old", headers=CALLERS["bob-token"]).json()["results"]] == []
    assert client.get("/v1/phone-sms/status", headers=CALLERS["bob-token"]).json()["count"] == 1


def test_validation(client, db):
    assert post(client, "bob-token", [msg(direction="sideways")]).status_code == 422
    assert post(client, "bob-token", [msg(body="  ")]).json() == {"received": 1, "stored": 0, "inserted": 0}
    assert post(client, "bob-token", [msg() for _ in range(201)]).status_code == 422


def test_no_message_text_in_logs_or_errors(client, db, caplog, capsys, monkeypatch):
    secret = "zebra-secret-text-123"
    caplog.set_level(logging.DEBUG)
    post(client, "bob-token", [msg(body=secret)])
    client.get("/v1/phone-sms/search?q=zebra", headers=CALLERS["bob-token"])
    # a failing database must answer a generic error that carries no text either
    monkeypatch.setattr(phone_sms, "get_store", lambda: (_ for _ in ()).throw(RuntimeError(secret)))
    r = post(client, "bob-token", [msg(body=secret)])
    assert r.status_code == 500 and secret not in r.text
    out = capsys.readouterr()
    assert secret not in caplog.text and secret not in out.out + out.err
