# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M0 over HTTP: the archive status route (counts, dates, pace; never text), the search answer's `coverage`, and the
whole-archive search through the store. Providers are fakes; invented mail at example.test."""
import pytest

from assist.mailclient import manage
from test_mail_client_routes import IM, get, settle  # noqa: F401
from test_mail_client_routes import env  # noqa: F401
from test_mail_client_slices import fb, post, wait_job  # noqa: F401

pytestmark = pytest.mark.usefixtures("env")


def test_the_archive_route_has_counts_and_dates_and_never_text(client, fb):  # noqa: F811
    jid = post(client, f"/mailboxes/{IM.name}/backfill", {"rate_per_s": 50, "start": True}).json()["job_id"]
    wait_job(client, IM.name, jid)
    r = get(client, f"/mailboxes/{IM.name}/archive")
    assert r.status_code == 200
    d = r.json()
    assert d["archive"]["messages"] == 13 and d["archive"]["fts_missing"] == 0 and d["search"] == {"index": True, "in_step": True}
    assert d["coverage"]["complete"] is True and d["job"]["state"] == "done" and d["job"]["percent"] == 100
    assert d["job"]["units_spent_est"] is None                       # an IMAP mailbox has no Gmail quota
    text = r.text
    for secret in ("Invented subject", "example.test", "example.org", "Anna"):
        assert secret not in text


def test_the_archive_route_is_person_only(client, fb):  # noqa: F811
    assert client.get(f"/v1/mail/mailboxes/{IM.name}/archive").status_code in (401, 403)


def test_a_search_says_how_much_of_the_mailbox_it_covered(client, fb):  # noqa: F811
    jid = post(client, f"/mailboxes/{IM.name}/backfill", {"rate_per_s": 50, "start": True}).json()["job_id"]
    wait_job(client, IM.name, jid)
    get(client, f"/mailboxes/{IM.name}/messages")                    # the first open fills the Inbox (sync) in the background
    settle(client, IM.name)
    r = get(client, f"/mailboxes/{IM.name}/messages", params={"q": "invented"}).json()
    assert r["source"] == "store" and r["coverage"]["complete"] is True and r["coverage"]["stored"] == 13
    assert len(r["items"]) >= 1


def test_units_estimate_is_listing_plus_one_read_per_message_and_raw_reads_for_a_full_copy():
    assert manage.units_spent(0, 0, False) == 0
    assert manage.units_spent(100, 0, False) == 2 * 5 + 100 * 20                       # two listing pages, 100 metadata reads
    assert manage.units_spent(100, 0, True) == 2 * 5 + 100 * 20 + 100 * 60
    assert manage.units_spent(0, 100, True) == 2 * 5 + 100 * 20                       # skipped ones were listed, never fetched raw
    # the pace the runbook recommends stays under Google's per-user limit
    assert 4 * 60 * manage.UNITS_GET_METADATA <= manage.UNITS_PER_MIN_PER_USER
    assert 1.5 * 60 * manage.UNITS_GET_RAW <= manage.UNITS_PER_MIN_PER_USER
    assert 10 * 60 * manage.UNITS_GET_METADATA > manage.UNITS_PER_MIN_PER_USER        # the old default of 10/s did not


def test_the_reindex_route_refills_a_dropped_index_and_says_counts_only(client, fb):  # noqa: F811
    jid = post(client, f"/mailboxes/{IM.name}/backfill", {"rate_per_s": 50, "start": True}).json()["job_id"]
    wait_job(client, IM.name, jid)
    r = post(client, f"/mailboxes/{IM.name}/reindex", {})
    assert r.status_code == 200 and r.json()["search"] == {"index": True, "in_step": True} and r.json()["added"] == 0
    assert client.post(f"/v1/mail/mailboxes/{IM.name}/reindex").status_code in (401, 403)
