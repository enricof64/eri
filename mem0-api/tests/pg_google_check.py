#!/usr/bin/env python3
"""Google accounts store (SPEC: Google calendar mirror) against REAL Postgres.

    DSN=postgresql://user:pw@host:port/rehearsal python mem0-api/tests/pg_google_check.py

Applies migration 0015 itself when the tables are absent (twice: idempotent), refuses to
run unless the database is called `rehearsal`. Fictional data only."""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
for p in (HERE.parent, ROOT / "packages"):
    sys.path.insert(0, str(p))

import psycopg2  # noqa: E402

from brain_core import connector_crypto as cc  # noqa: E402
from mem0api import google_store as gst  # noqa: E402

DSN = os.environ["DSN"]
gst.CONNECT = lambda: psycopg2.connect(DSN)


def must(cond, what):
    if not cond:
        print("FAIL:", what)
        sys.exit(1)
    print("ok:", what)


c = gst.get_pg_conn()
must(c.get_dsn_parameters()["dbname"] == "rehearsal", "database is the rehearsal copy")
sql = (ROOT / "packages/brain_core/db/migrations/0015_google_connect.sql").read_text()
with c, c.cursor() as cur:
    cur.execute(sql)
    cur.execute(sql)
    # a rehearsal copy has these; a bare scratch database needs them for crypto migrate
    cur.execute("CREATE TABLE IF NOT EXISTS brain_user_services (user_id text, service text, config jsonb, "
                "PRIMARY KEY (user_id, service))")
    cur.execute("CREATE TABLE IF NOT EXISTS brain_service_config (service text PRIMARY KEY, config jsonb)")
c.close()
ring = cc.parse_keyring("k1:" + base64.urlsafe_b64encode(b"\x05" * 32).decode())

st = "gg1.abc"
must(gst.put_state("bob", st, "ver", "calendar_mirror", ""), "put state")
must(gst.take_state("alice", st) is None, "other person cannot take it")
t = gst.take_state("bob", st)
must(t and t["verifier"] == "ver", "owner takes it")
must(gst.take_state("bob", st) is None, "single use")
for i in range(gst.MAX_PENDING_STATES):
    must(gst.put_state("bob", f"gg1.{i}", "v", "calendar_mirror", ""), f"pending {i}")
must(not gst.put_state("bob", "gg1.over", "v", "calendar_mirror", ""), "pending cap")

aid = gst.new_account_id()
sealed = gst.sealed_for("bob", aid, {"refresh_token": "1//rt", "email_secret": "b@x.example"}, ring)
gst.upsert_account("bob", aid, "sub1", sealed, "openid", ["calendar_mirror"])
a = gst.account("bob", aid)
must(a and gst.open_secrets(a, ring)["refresh_token"] == "1//rt", "sealed round trip through jsonb")
must(gst.account("alice", aid) is None, "scoped by person")
# another person cannot overwrite the row through the upsert
gst.upsert_account("alice", aid, "sub1", gst.sealed_for("alice", aid, {"refresh_token": "evil"}, ring), "x", [])
must(gst.open_secrets(gst.account("bob", aid), ring)["refresh_token"] == "1//rt", "upsert cannot hijack another person's id")
must(gst.features_of(aid) == ["calendar_mirror"], "features")

gst.merge_calendars("bob", aid, [{"id": "p", "summary": "P", "access_role": "owner", "primary": True},
                                 {"id": "h", "summary": "Holidays", "access_role": "reader", "primary": False}])
cals = {x["id"]: x for x in gst.calendars_of("bob", aid)}
must(cals["p"]["selected"] and not cals["h"]["selected"], "primary only by default")
gst.select_calendar("bob", aid, "h", True, "Feste")
gst.merge_calendars("bob", aid, [{"id": "h", "summary": "Holidays 2", "access_role": "reader", "primary": False}])
must({x["id"]: x for x in gst.calendars_of("bob", aid)}["h"]["selected"], "re-merge keeps the choice")
must(not gst.select_calendar("alice", aid, "h", False, None), "other person cannot select")
must(gst.request_sync("bob", aid) == 2 and gst.request_sync("alice", aid) == 0, "request sync scoped")
must(gst.set_reauth("bob", aid, "invalid_grant") is True and gst.set_reauth("bob", aid, "invalid_grant") is False,
     "reauth flagged once")

# rotation / migrate cover the accounts table
rep = cc.migrate(c := psycopg2.connect(DSN), ring, commit=False)
must(rep.rows >= 1 and rep.plaintext_left == 0 and rep.unreadable == 0, "crypto migrate sees sealed google row")
ring2 = cc.parse_keyring("k2:" + base64.urlsafe_b64encode(b"\x06" * 32).decode() + "\n"
                         "k1:" + base64.urlsafe_b64encode(b"\x05" * 32).decode())
rep = cc.migrate(c, ring2, commit=True, rotate=True)
must(rep.rotated == 2, "rotate re-seals refresh_token and email_secret")
c.close()
must(gst.open_secrets(gst.account("bob", aid), ring2)["refresh_token"] == "1//rt", "readable after rotation")

must(not gst.sub_in_use("sub1", aid) and gst.sub_in_use("sub1", "other"), "sub_in_use")
gst.delete_account("bob", aid, keep_mirrors=False)
must(gst.account("bob", aid) is None, "account gone")
with psycopg2.connect(DSN) as c2, c2.cursor() as cur:
    cur.execute("SELECT count(*) FROM brain_google_calendars WHERE account_id=%s AND removing", (aid,))
    must(cur.fetchone()[0] == 2, "mirrors flagged for removal survive the account")
print("ALL OK")
