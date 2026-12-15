#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Google accounts store (SPEC: Google calendar mirror) against REAL Postgres.

    DSN=postgresql://user:pw@host:port/rehearsal python eri-brain-api/tests/pg_google_check.py

Applies migrations 0015-0017 itself when the tables are absent (twice: idempotent), refuses to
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
from brain_api import google_store as gst  # noqa: E402

DSN = os.environ["DSN"]
gst.CONNECT = lambda: psycopg2.connect(DSN)


def must(cond, what):
    if not cond:
        print("FAIL:", what)
        sys.exit(1)
    print("ok:", what)


c = gst.get_pg_conn()
must(c.get_dsn_parameters()["dbname"] == "rehearsal", "database is the rehearsal copy")
sql = (ROOT / "packages/brain_core/db/migrations/0015_google_connect.sql").read_text() + \
    (ROOT / "packages/brain_core/db/migrations/0016_google_sync_state.sql").read_text() + \
    (ROOT / "packages/brain_core/db/migrations/0017_google_twoway.sql").read_text()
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

# ── sync worker SQL ──
from brain_api import google_ics as gics  # noqa: E402

with psycopg2.connect(DSN) as c0, c0.cursor() as cur:
    cur.execute("UPDATE brain_google_accounts SET needs_reauth=false WHERE id=%s", (aid,))
row = gst.claim_next(600)
must(row is not None and row["account_id"] == aid and row["gcal_id"] in ("p", "h"), "claim_next leases a due calendar")
row2 = gst.claim_next(600)
must(row2 is not None and row2["gcal_id"] != row["gcal_id"], "second claim gets the other one (SKIP LOCKED / lease)")
must(gst.claim_next(600) is None, "nothing else due while leased")
ev1 = {"id": "e1", "status": "confirmed"}
ev2 = {"id": "r1", "status": "confirmed", "recurrence": ["RRULE:FREQ=DAILY"]}
exc = {"id": "r1_x", "status": "confirmed", "recurringEventId": "r1"}
d = gst.apply_events(aid, "p", [ev1, ev2, exc], True, gics.series_id_of)
must(d == {"e1", "r1"}, "full apply returns dirty series")
must(len(gst.series_events(aid, "p", "r1")) == 2 and gst.count_series_events(aid, "p") == 2, "series grouping")
d = gst.apply_events(aid, "p", [{"id": "e1", "status": "cancelled"},
                                {"id": "r1_x", "status": "cancelled", "recurringEventId": "r1"}], False, gics.series_id_of)
must(gst.all_series(aid, "p") == {"r1"} and len(gst.series_events(aid, "p", "r1")) == 2, "cancelled single deleted, cancelled instance kept")
gst.upsert_pushed(aid, "p", "r1", "g-1.ics", "", "h1")
gst.set_etags(aid, "p", {"g-1.ics": "etag9"})
must(gst.pushed_map(aid, "p")["r1"] == {"filename": "g-1.ics", "etag": "etag9", "hash": "h1"}, "pushed + etag")
gst.set_nc_slug(row if row["gcal_id"] == "p" else row2, "google-" + aid + "-deadbeef")
gst.finish_calendar(row if row["gcal_id"] == "p" else row2, error="", delay_s=900, sync_token="st1", event_count=1,
                    ok=True, reconcile="now", applied_name="Google – P")
cp = {x["id"]: x for x in gst.calendars_of("bob", aid)}["p"]
must(cp["last_error"] == "" and cp["event_count"] == 1 and cp["mirrored"] and cp["last_sync"] and not cp["sync_requested"], "finish ok")
gst.finish_calendar(row2 if row["gcal_id"] == "p" else row, error="google.forbidden", delay_s=60)
must(not gst.claim_next(600), "scheduled in the future, not due")
gst.delete_pushed(aid, "p")
must(gst.pushed_map(aid, "p") == {}, "clear pushed")
gst.delete_calendar_rows(row if row["gcal_id"] == "p" else row2)
with psycopg2.connect(DSN) as c3, c3.cursor() as cur:
    cur.execute("SELECT count(*) FROM brain_google_events WHERE account_id=%s AND gcal_id='p'", (aid,))
    must(cur.fetchone()[0] == 0, "calendar delete cascades to events")
# a needs-reauth account's calendars are skipped, a `removing` one is served
with psycopg2.connect(DSN) as c4, c4.cursor() as cur:
    cur.execute("UPDATE brain_google_calendars SET next_sync=now() - interval '1 minute', lease_until=NULL WHERE account_id=%s", (aid,))
    cur.execute("UPDATE brain_google_accounts SET needs_reauth=true WHERE id=%s", (aid,))
must(gst.claim_next(600) is None, "needs_reauth account skipped")
with psycopg2.connect(DSN) as c5, c5.cursor() as cur:
    cur.execute("UPDATE brain_google_calendars SET removing=true WHERE account_id=%s", (aid,))
must(gst.claim_next(600) is not None, "removal served although the account needs reauth")
with psycopg2.connect(DSN) as c6, c6.cursor() as cur:
    cur.execute("UPDATE brain_google_calendars SET removing=false, lease_until=NULL WHERE account_id=%s", (aid,))
    cur.execute("UPDATE brain_google_accounts SET needs_reauth=false WHERE id=%s", (aid,))

# reconnect reschedules the parked calendars; unnotified accounts are listed
gst.merge_calendars("bob", aid, [{"id": "q", "summary": "Q", "access_role": "owner", "primary": True}])
with psycopg2.connect(DSN) as c7, c7.cursor() as cur:
    cur.execute("UPDATE brain_google_calendars SET last_error='google.needs_reauth', fail_count=3, "
                "next_sync=now() + interval '1 hour' WHERE account_id=%s AND gcal_id='q'", (aid,))
    cur.execute("UPDATE brain_google_accounts SET needs_reauth=true, reauth_notified=false WHERE id=%s", (aid,))
must(("bob", aid) in gst.unnotified_reauth(), "unnotified_reauth lists it")
gst.upsert_account("bob", aid, "sub1", gst.sealed_for("bob", aid, {"refresh_token": "1//rt", "email_secret": "b@x.example.test"}, ring), "openid", ["calendar_mirror"])
cq = {x["id"]: x for x in gst.calendars_of("bob", aid)}["q"]
must(cq["last_error"] == "" and gst.account("bob", aid)["needs_reauth"] is False, "reconnect clears the park")
must(gst.claim_next(600) is not None, "reconnected calendar is due now")
gst.delete_calendar_rows({"user_id": "bob", "account_id": aid, "gcal_id": "q"})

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

# ── two-way: pair state, identity map, conflict log, feature scopes (migration 0017) ──
gst.merge_calendars("bob", aid, [{"id": "w", "summary": "W", "access_role": "owner", "primary": False, "tz": "Europe/Rome"}])
gst.select_calendar("bob", aid, "w", True, None)


def cw():
    return {x["id"]: x for x in gst.calendars_of("bob", aid)}["w"]


must(cw()["sync_mode"] == "readonly" and not cw()["write_enabled"], "a pair starts as a one-way mirror")
must(not gst.pair_mode("alice", aid, "w", "twoway") and cw()["sync_mode"] == "readonly", "pair mode is scoped by person")
must(gst.pair_mode("bob", aid, "w", "twoway") and cw()["sync_mode"] == "twoway" and cw()["dry_run"]
     and cw()["write_enabled"], "twoway starts as a dry run")
gst.upsert_account("bob", aid, "sub1", gst.sealed_for("bob", aid, {"refresh_token": "1//rt", "email_secret": "b@x.example.test"}, ring2),
                   "openid", ["calendar_mirror", "calendar_twoway"], {"calendar_twoway": "https://www.googleapis.com/auth/calendar"})
must(gst.feature_scopes(aid).get("calendar_twoway") == "https://www.googleapis.com/auth/calendar", "granted scope set recorded per feature")
must(not gst.disable_feature("alice", aid, "calendar_twoway") and "calendar_twoway" in gst.features_of(aid), "kill switch is scoped by person")
got = None
for _ in range(6):
    r = gst.claim_next(600)
    if r and r["gcal_id"] == "w":
        got = r
        break
must(got and got["sync_mode"] == "twoway" and got["cal_role"] == "owner" and got["cal_tz"] == "Europe/Rome"
     and got["dry_run"] and got["write_enabled"] and not got["approve_once"], "claim carries the pair state")
link = {"series_id": "s1", "filename": "a.ics", "uid": "u1", "origin": "eri", "g_etag": '"1"', "g_updated": "t",
        "nc_etag": "e1", "base_hash": "h", "base": {"summary": "x", "_extra": {"a": 1}}, "last_dir": "n2g",
        "flip_count": 1, "fail_count": 0, "quarantined": False}
gst.put_link(aid, "w", link)
gst.put_link(aid, "w", dict(link, nc_etag="e2", base={"summary": "y"}, fail_count=2, quarantined=True))
lk = gst.links_of(aid, "w")
must(list(lk) == ["s1"] and lk["s1"]["nc_etag"] == "e2" and lk["s1"]["base"] == {"summary": "y"} and lk["s1"]["quarantined"]
     and lk["s1"]["fail_count"] == 2, "identity map upsert + jsonb round trip")
gst.set_link_etags(aid, "w", {"a.ics": "e3"})
must(gst.links_of(aid, "w")["s1"]["nc_etag"] == "e3", "set_link_etags")
gst.add_conflicts(aid, "w", [(f"s{i}", "conflict_google_won") for i in range(55)])
must(len(gst.conflicts_of("bob", aid, "w")) == gst.CONFLICT_KEEP, "conflict log trimmed to the newest 50")
must(gst.conflicts_of("alice", aid, "w") == [], "conflict log is scoped by person")
must(gst.conflict_counts("bob", aid) == {"w": gst.CONFLICT_KEEP} and gst.conflict_counts("alice", aid) == {}, "conflict counts, scoped")
gst.set_feature_scopes(aid, "openid email")
must(gst.feature_scopes(aid)["calendar_twoway"] == "openid email", "every enabled feature records what Google grants now")
gst.set_pair(got, last_plan={"create_g": 2, "update_g": 0}, review_state="needs_review", approve_once=False)
must(cw()["last_plan"] == {"create_g": 2, "update_g": 0} and cw()["review_state"] == "needs_review", "set_pair writes jsonb")
try:
    gst.set_pair(got, summary="nope")
    must(False, "set_pair refuses a column that is not pair state")
except ValueError:
    must(True, "set_pair refuses a column that is not pair state")
gst.set_pair(got, last_plan={"delete_n": 2, "delete_g": 1, "create_n": 9})
must(not gst.apply_pair("alice", aid, "w") and gst.apply_pair("bob", aid, "w") and not cw()["dry_run"], "apply is scoped and ends the dry run")
must(cw()["last_plan"]["approved_deletes"] == 3 and cw()["last_plan"]["create_n"] == 9, "apply binds the approval to the deletions shown")
gst.pair_mode("bob", aid, "w", "readonly")
must(gst.pair_mode("bob", aid, "w", "twoway") and cw()["dry_run"] and cw()["last_plan"] == {} and cw()["write_enabled"],
     "switching writing back on starts a new preview")
must(not gst.disable_twoway("alice", aid) and "calendar_twoway" in gst.features_of(aid), "stop-changes is scoped by person")
must(gst.disable_twoway("bob", aid) and "calendar_twoway" not in gst.features_of(aid) and cw()["dry_run"]
     and cw()["last_plan"] == {} and cw()["sync_mode"] == "twoway",
     "stop-changes: feature off, every two-way pair back behind a new preview, old plan dropped")
gst.apply_pair("bob", aid, "w")
must(gst.pair_mode("bob", aid, "w", "readonly") and not cw()["write_enabled"] and cw()["sync_mode"] == "twoway",
     "read-only on a two-way pair only switches writes off")
gst.apply_events(aid, "w", [{"id": "x1", "status": "confirmed"}, {"id": "x2", "status": "confirmed"}], True, gics.series_id_of)
must(set(gst.events_by_series(aid, "w")) == {"x1", "x2"}, "events_by_series")
gst.drop_series(aid, "w", "x1")
must(set(gst.events_by_series(aid, "w")) == {"x2"}, "drop_series")
gst.delete_link(aid, "w")
must(gst.links_of(aid, "w") == {}, "delete_link clears the map")
gst.delete_calendar_rows({"user_id": "bob", "account_id": aid, "gcal_id": "w"})
with psycopg2.connect(DSN) as c8, c8.cursor() as cur:
    cur.execute("SELECT (SELECT count(*) FROM brain_google_links WHERE account_id=%s) + "
                "(SELECT count(*) FROM brain_google_conflicts WHERE account_id=%s)", (aid, aid))
    must(cur.fetchone()[0] == 0, "calendar delete cascades to links and conflicts")

gst.delete_calendar_rows({"user_id": "bob", "account_id": aid, "gcal_id": "h"})
gst.merge_calendars("bob", aid, [{"id": "h", "summary": "H", "access_role": "reader", "primary": False}])
gst.delete_account("bob", aid, keep_mirrors=False)
must(gst.account("bob", aid) is None, "account gone")
with psycopg2.connect(DSN) as c2, c2.cursor() as cur:
    cur.execute("SELECT count(*) FROM brain_google_calendars WHERE account_id=%s AND removing", (aid,))
    must(cur.fetchone()[0] >= 1, "mirrors flagged for removal survive the account")
# «Read my Gmail» (SPEC §824): a feature row like any other; the mail list and the per-person kill switch
must(gst.mail_accounts() == [], "no mailbox before the feature")
aid = gst.new_account_id()
gst.upsert_account("bob", aid, "sub-mail", gst.sealed_for("bob", aid, {"refresh_token": "1//m"}, ring), "openid", ["calendar_mirror", "gmail_readonly"])
must([x["id"] for x in gst.mail_accounts()] == [aid], "mail list holds the account with the feature on")
must(not gst.disable_feature("alice", aid, "gmail_readonly"), "stop-mail is scoped by person")
must(gst.disable_feature("bob", aid, "gmail_readonly") and gst.mail_accounts() == [], "stop-mail drops the mailbox")
must(gst.features_of(aid) == ["calendar_mirror"], "calendar feature untouched by stop-mail")
print("ALL OK")
