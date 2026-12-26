# SPDX-License-Identifier: MPL-2.0
"""The JMAP writer (`Email/set`: flags, moves, labels): against the in-repo JMAP server on loopback. Synthetic mail."""
import asyncio

import pytest

from assist.mailclient import backend as B
from assist.mailclient.adapters.jmap import JmapAdapter, JmapConfig
from assist.mailclient.write.jmap import JmapWriter
from _jmapfake import FakeJmap, TOKEN
from _mailfakes import make_eml


@pytest.fixture
def fake():
    f = FakeJmap().start()
    f.add("e1", make_eml(subject="One", msgid="<1@example.com>"))
    f.add("e2", make_eml(subject="Two", msgid="<2@example.com>"))
    yield f
    f.stop()


def writer(f, token=TOKEN):
    return JmapWriter(JmapAdapter(JmapConfig(f.url + "/.well-known/jmap", token, allow_http=True)))


def run(w, ops):
    return asyncio.run(w.apply(ops))


def op(name, ids, target=None):
    return {"op": name, "ids": ids, "target": target}


def test_flags_are_keywords(fake):
    w = writer(fake)
    r = run(w, [op("read", ["j:e1"]), op("star", ["j:e1", "j:e2"])])
    assert r["applied"] == ["j:e1", "j:e1", "j:e2"] or set(r["applied"]) == {"j:e1", "j:e2"}
    assert r["failed"] == [] and r["moved"] == {}
    assert fake.emails["e1"]["keywords"] == {"$seen": True, "$flagged": True}
    run(w, [op("unread", ["j:e1"]), op("unstar", ["j:e1"])])
    assert fake.emails["e1"]["keywords"] == {}
    assert fake.emails["e2"]["keywords"] == {"$flagged": True}


def test_moves_replace_the_mailbox_set_by_role_and_by_id(fake):
    w = writer(fake)
    run(w, [op("trash", ["j:e1"])])
    assert fake.emails["e1"]["mailboxIds"] == {"Trash": True}
    run(w, [op("restore", ["j:e1"])])
    assert fake.emails["e1"]["mailboxIds"] == {"INBOX": True}
    run(w, [op("spam", ["j:e2"])])
    assert fake.emails["e2"]["mailboxIds"] == {"Junk": True}
    run(w, [op("move", ["j:e2"], "Sent")])
    assert fake.emails["e2"]["mailboxIds"] == {"Sent": True}


def test_a_role_the_account_lacks_and_a_foreign_target_fail_without_a_request(fake):
    w = writer(fake)
    n = fake.calls.count("Email/set")
    r = run(w, [op("archive", ["j:e1"]), op("move", ["j:e1"], "NoSuchBox")])
    assert r["applied"] == [] and [f["code"] for f in r["failed"]] == ["mail.no_folder", "mail.bad_target"]
    assert fake.calls.count("Email/set") == n
    assert fake.emails["e1"]["mailboxIds"] == {"INBOX": True}


def test_labels_are_plain_keywords_never_system_ones(fake):
    w = writer(fake)
    run(w, [op("label_add", ["j:e1"], "project-x")])
    assert fake.emails["e1"]["keywords"] == {"project-x": True}
    r = run(w, [op("label_add", ["j:e1"], "$seen"), op("label_add", ["j:e1"], "bad label")])
    assert [f["code"] for f in r["failed"]] == ["mail.bad_target", "mail.bad_target"]
    run(w, [op("label_remove", ["j:e1"], "project-x")])
    assert fake.emails["e1"]["keywords"] == {}


def test_unknown_and_malformed_ids_are_reported_per_message(fake):
    w = writer(fake)
    r = run(w, [op("read", ["j:e1", "j:nope", "x:e2", "j:../etc"])])
    assert r["applied"] == ["j:e1"]
    assert {f["id"]: f["code"] for f in r["failed"]} == {"j:nope": "mail.not_found", "x:e2": "mail.not_found", "j:../etc": "mail.not_found"}


def test_a_refused_token_is_needs_reauth_and_only_email_set_is_ever_sent(fake):
    with pytest.raises(B.MailError) as e:
        run(writer(fake, token="wrong"), [op("read", ["j:e1"])])
    assert e.value.code == "mail.needs_reauth"
    w = writer(fake)
    run(w, [op("read", ["j:e1"]), op("trash", ["j:e2"])])
    assert set(fake.calls) <= {"Mailbox/get", "Email/set"}
