# SPDX-License-Identifier: MPL-2.0
"""Gmail organising writes (SPEC §941.2.4, §941.7): star, labels, archive, read/unread through `users.messages.modify`, with the
kill switch, dry-run, ids-only audit, backoff, partial batches, no-op undo and agent proposals. A stateful fake Gmail over
`httpx.MockTransport`; invented ids and labels only; nothing leaves the process."""
import asyncio
import json
import re

import httpx
import pytest

from assist import gmail_api, gmail_errors, gmail_token
from assist.mailclient import backend as B, settings as cfg, store as S
from assist.mailclient.write import actions as W, propose as P
from assist.mailclient.write.gmail import GmailWriter
from test_mail_store import env, env_  # noqa: F401 - the store fixture (key file, directory), used through usefixtures

pytestmark = pytest.mark.usefixtures("env")


def run(c):
    return asyncio.run(c)


class FakeGmail:
    """labelIds per message; scripted answers consumed before the normal one; every request recorded; only modify|trash|untrash exist."""

    def __init__(self, **msgs):
        self.labels = {k: set(v) for k, v in msgs.items()}
        self.script = []
        self.log = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        m = re.match(r"^/gmail/v1/users/me/messages/([A-Za-z0-9_-]+)/(modify|trash|untrash)$", req.url.path)
        assert m and req.method == "POST", f"unexpected request {req.method} {req.url.path}"
        mid, verb = m.groups()
        body = json.loads(req.content or b"{}")
        self.log.append((mid, verb, body))
        if self.script:
            status, payload, headers = self.script.pop(0)
            return httpx.Response(status, json=payload, headers=headers)
        if mid not in self.labels:
            return httpx.Response(404, json={})
        ls = self.labels[mid]
        if verb == "modify":
            ls |= set(body.get("addLabelIds") or [])
            ls -= set(body.get("removeLabelIds") or [])
        elif verb == "trash":
            ls.add("TRASH")
            ls.discard("INBOX")
        else:
            ls.discard("TRASH")
        return httpx.Response(200, json={"id": mid})


@pytest.fixture
def gm(monkeypatch):
    fake = FakeGmail(a1={"INBOX", "UNREAD"}, a2={"INBOX", "STARRED"}, a3={"INBOX"})
    delays = []

    async def tok(user, account, fresh=False, use="read"):
        return "tok"

    async def nap(s):
        delays.append(s)
    monkeypatch.setattr(gmail_token, "fetch_token", tok)
    monkeypatch.setattr(gmail_api, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake)))
    monkeypatch.setattr(gmail_api, "_sleep", nap)
    monkeypatch.setattr(gmail_api, "_jitter", lambda s: s)
    fake.delays = delays
    return fake


class Be:
    async def folders(self):
        return [B.Folder(id="INBOX", name="Inbox", role="inbox", kind="label"), B.Folder(id="STARRED", name="Starred", role="starred", kind="label"),
                B.Folder(id="TRASH", name="Trash", role="trash", kind="label"), B.Folder(id="SPAM", name="Spam", role="spam", kind="label")]


def open_(monkeypatch, on=True, released=True):
    if released:
        monkeypatch.setenv("MAIL_CLIENT_WRITES", "1")
    else:
        monkeypatch.delenv("MAIL_CLIENT_WRITES", raising=False)
    monkeypatch.setattr(cfg, "get", lambda user, mailbox: {"write_enabled": on})
    return GmailWriter("erin", "acc1")


def store_with(*ids):
    st = S.MailStore("erin", "gm")
    for i in ids:
        st.upsert(env_(i=f"g:{i}", containers=["INBOX"] + (["STARRED"] if i == "a2" else []), seen=i != "a1", flagged=i == "a2"))
    return st


def op(name, *ids, target=None):
    return {"op": name, "message_ids": [f"g:{i}" for i in ids], "target": target}


def apply(w, st, ops, **kw):
    return run(W.apply("erin", "gm", w, Be(), st, ops, **kw))


# ── the switches ───────────────────────────────────────────────────────────────

def test_off_by_default_and_the_kill_switch_stops_every_write(gm, monkeypatch):
    st = store_with("a1")
    for released, on, code in ((False, True, "mail.write_disabled"), (True, False, "mail.write_off")):
        w = open_(monkeypatch, on=on, released=released)
        with pytest.raises(W.WriteError) as e:
            apply(w, st, [op("star", "a1")])
        assert e.value.code == code
    assert gm.log == []
    w = open_(monkeypatch)
    assert apply(w, st, [op("star", "a1")])["applied"] == ["g:a1"]
    monkeypatch.setenv("MAIL_CLIENT_WRITES", "0")                                   # the operator pulls the switch
    with pytest.raises(W.WriteError) as e:
        apply(w, st, [op("unstar", "a1")])
    assert e.value.code == "mail.write_disabled" and len(gm.log) == 1


# ── what each operation does, provider and store in step ───────────────────────

def test_star_labels_archive_read_unread_mirror_provider_and_store(gm, monkeypatch):
    w, st = open_(monkeypatch), store_with("a1", "a2", "a3")
    r = apply(w, st, [op("star", "a1"), op("read", "a1"), op("archive", "a3"), op("label_add", "a3", target="Label_9"),
                      op("unstar", "a2"), op("unread", "a2")])
    assert r["failed"] == [] and sorted(set(r["applied"])) == ["g:a1", "g:a2", "g:a3"]
    assert gm.labels["a1"] == {"INBOX", "STARRED"} and gm.labels["a2"] == {"INBOX", "UNREAD"} and gm.labels["a3"] == {"Label_9"}
    i1, i2, i3 = st.get("g:a1"), st.get("g:a2"), st.get("g:a3")
    assert "flagged" in i1["flags"] and "seen" in i1["flags"] and "STARRED" in i1["containers"]    # both Gmail forms of a star agree
    assert "flagged" not in i2["flags"] and "STARRED" not in i2["containers"] and "seen" not in i2["flags"]
    assert "INBOX" not in i3["containers"] and "Label_9" in i3["containers"]
    assert {v for _m, v, _b in gm.log} == {"modify"}


def test_system_labels_only_change_through_their_named_operations(gm, monkeypatch):
    w, st = open_(monkeypatch), store_with("a1")
    for t in ("INBOX", "TRASH", "SPAM", "STARRED", "UNREAD", "CATEGORY_SOCIAL"):
        r = apply(w, st, [op("label_add", "a1", target=t)])
        assert r["applied"] == [] and r["failed"] == [{"id": "g:a1", "code": "mail.bad_target"}]
    with pytest.raises(W.WriteError) as e:
        apply(w, st, [op("label_add", "a1", target="bad label!")])
    assert e.value.code == "mail.bad_target"
    assert gm.log == [] and gm.labels["a1"] == {"INBOX", "UNREAD"}


# ── dry-run ─────────────────────────────────────────────────────────────────────

def test_dry_run_plans_and_changes_nothing(gm, monkeypatch):
    w, st = open_(monkeypatch), store_with("a1")
    before = (st.get("g:a1"), st.get_state("version", "0"), st.meta.execute("SELECT COUNT(*) FROM undo").fetchone()[0],
              st.meta.execute("SELECT COUNT(*) FROM action_audit").fetchone()[0])
    r = apply(w, st, [op("star", "a1"), op("archive", "a1"), op("label_add", "a1", target="INBOX")], dry_run=True)
    assert r["dry_run"] and r["applied"] == [] and r["undo_id"] is None
    assert r["plan"][0]["provider"] == {"verb": "modify", "add": ["STARRED"], "remove": []}
    assert r["plan"][1]["provider"]["remove"] == ["INBOX"] and r["plan"][2]["refused"] == "mail.bad_target"
    assert gm.log == []
    assert before == (st.get("g:a1"), st.get_state("version", "0"), st.meta.execute("SELECT COUNT(*) FROM undo").fetchone()[0],
                      st.meta.execute("SELECT COUNT(*) FROM action_audit").fetchone()[0])
    off = open_(monkeypatch, on=False)
    with pytest.raises(W.WriteError):                                              # a dry run does not get around the switches
        apply(off, st, [op("star", "a1")], dry_run=True)


# ── audit: ids and codes only ──────────────────────────────────────────────────

def test_the_audit_holds_ids_and_codes_never_content(gm, monkeypatch):
    w, st = open_(monkeypatch), store_with("a1")
    apply(w, st, [op("star", "a1"), op("read", "zz")], actor="rule:r7")
    rows = st.audit_tail()
    assert {(r["op"], r["mid"], r["actor"], r["outcome"]) for r in rows} == {("star", "g:a1", "rule:r7", "applied"),
                                                                              ("read", "g:zz", "rule:r7", "mail.not_found")}
    blob = json.dumps(rows)
    assert "QUASAR" not in blob and "example.com" not in blob and "NEBULA" not in blob     # no subject, address or snippet


# ── backoff and partial batches ─────────────────────────────────────────────────

def rate(reason="rateLimitExceeded", status=403, headers=None):
    return (status, {"error": {"errors": [{"reason": reason}], "status": "RESOURCE_EXHAUSTED"}}, headers or {})


def test_a_throttle_is_retried_with_retry_after_then_succeeds(gm, monkeypatch):
    w, st = open_(monkeypatch), store_with("a1")
    gm.script = [rate(headers={"Retry-After": "7"}), rate("userRateLimitExceeded"), (429, {}, {})]
    r = apply(w, st, [op("star", "a1")])
    assert r["applied"] == ["g:a1"] and len(gm.log) == 4
    assert gm.delays[0] == 7 and gm.delays[1:] == [2.0, 4.0]


def test_a_throttle_that_does_not_clear_keeps_what_was_accepted_and_stops(gm, monkeypatch):
    w, st = open_(monkeypatch), store_with("a1", "a2", "a3")
    gm.script = [(200, {"id": "a1"}, {})] + [rate()] * gmail_api.MAX_ATTEMPTS
    r = apply(w, st, [op("read", "a1", "a2", "a3")])
    assert r["applied"] == ["g:a1"] and r["failed"] == [{"id": "g:a2", "code": "mail.rate_limited"}, {"id": "g:a3", "code": "mail.rate_limited"}]
    assert len(gm.log) == 1 + gmail_api.MAX_ATTEMPTS                                  # a3 was never tried
    assert "seen" in st.get("g:a1")["flags"] and r["undo_id"]                         # the accepted one is mirrored and undoable
    assert st.audit_tail()[0]["outcome"] in ("applied", "mail.rate_limited")


def test_scope_refused_after_some_success_is_partial_not_lost(gm, monkeypatch):
    w, st = open_(monkeypatch), store_with("a1", "a2", "a3")
    gm.script = [(200, {"id": "a1"}, {}), (403, {"error": {"errors": [{"reason": "insufficientPermissions"}]}}, {})]
    r = apply(w, st, [op("star", "a1", "a2", "a3")])
    assert r["applied"] == ["g:a1"] and [f["code"] for f in r["failed"]] == ["mail.scope_needed"] * 2
    assert "flagged" in st.get("g:a1")["flags"] and r["undo_id"] and len(gm.log) == 2


def test_refused_before_anything_changes_is_an_error_and_audited(gm, monkeypatch):
    w, st = open_(monkeypatch), store_with("a1")
    gm.script = [(403, {"error": {"errors": [{"reason": "insufficientPermissions"}]}}, {})]
    with pytest.raises(W.WriteError) as e:
        apply(w, st, [op("star", "a1")])
    assert e.value.code == "mail.scope_needed" and "flagged" not in st.get("g:a1")["flags"]
    assert st.audit_tail()[0]["outcome"] == "mail.scope_needed"


# ── idempotency and undo ────────────────────────────────────────────────────────

def test_repeating_an_operation_is_harmless_and_its_undo_leaves_the_persons_own_state(gm, monkeypatch):
    w, st = open_(monkeypatch), store_with("a1", "a2")
    r = apply(w, st, [op("star", "a2")])                                              # a2 was already starred by the person
    assert r["applied"] == ["g:a2"] and r["undo_id"] is None and gm.labels["a2"] == {"INBOX", "STARRED"}
    r1 = apply(w, st, [op("star", "a1")])
    r2 = apply(w, st, [op("star", "a1")])                                             # same call again: Gmail state identical
    assert gm.labels["a1"] == {"INBOX", "UNREAD", "STARRED"} and r1["undo_id"] and r2["undo_id"] is None
    out = run(W.undo("erin", "gm", w, Be(), st, r1["undo_id"]))
    assert out["applied"] == ["g:a1"] and "STARRED" not in gm.labels["a1"] and "flagged" not in st.get("g:a1")["flags"]
    with pytest.raises(W.WriteError) as e:
        run(W.undo("erin", "gm", w, Be(), st, r1["undo_id"]))
    assert e.value.code == "mail.undo_done"


# ── agents only propose ─────────────────────────────────────────────────────────

class Approvals:
    def __init__(self):
        self.created = []

    async def create_custom(self, p, channel, session_id, kind, verb, arg, label, payload, title, body, source, **kw):
        self.created.append({"kind": kind, "payload": payload, "label": label, "body": body, "owner": p.user_id})
        return {"status": "created", "row": {"id": "ap1"}}


@pytest.fixture
def proposing(gm, monkeypatch):
    from assist.mailclient import service as V
    w, st = open_(monkeypatch), store_with("a1", "a2")
    box = type("Box", (), {"user": "erin", "id": "gm"})()
    ap = Approvals()

    async def box_of(user, mailbox):
        return box if (user, mailbox) == ("erin", "gm") else None
    monkeypatch.setattr(V, "box_of", box_of)
    monkeypatch.setattr(V, "writer_for", lambda b: w)
    monkeypatch.setattr(V, "backend_for", lambda b: Be())
    monkeypatch.setattr(V, "_open_store", lambda b: st)
    monkeypatch.setattr(P.approvals, "create_custom", ap.create_custom)
    return ap, st, w


def test_an_agent_proposal_changes_nothing_until_a_person_approves(proposing, gm, monkeypatch):
    ap, st, w = proposing
    res = run(P.propose("erin", "gm", [op("archive", "a1")], agent="helper"))
    assert res["status"] == "created" and gm.log == [] and "INBOX" in st.get("g:a1")["containers"]
    row = ap.created[0]
    assert row["kind"] == "mail_organise" and json.dumps(row["payload"]).count("g:a1") == 1 and "subject" not in json.dumps(row["payload"]).lower()
    row_in = {"id": "ap1", "owner": "erin", "label": row["label"], "payload": json.dumps(row["payload"])}
    ok, title, _b = run(P.execute_approved(row_in))
    assert ok and title.startswith("Done") and "INBOX" not in gm.labels["a1"]
    assert st.audit_tail()[0]["actor"] == "approval:ap1"
    n = len(gm.log)
    ok2, title2, _ = run(P.execute_approved(row_in))                                  # a re-sent decision: nothing is repeated
    assert ok2 and title2.startswith("Already") and len(gm.log) == n


def test_a_proposal_is_refused_up_front_when_writes_are_off_and_rechecked_at_approval(proposing, gm, monkeypatch):
    ap, st, w = proposing
    res = run(P.propose("erin", "gm", [op("star", "a1")]))
    pl = ap.created[0]["payload"]
    monkeypatch.setenv("MAIL_CLIENT_WRITES", "0")                                      # switched off between proposal and approval
    ok, _t, body = run(P.execute_approved({"id": "ap2", "owner": "erin", "label": "x", "payload": json.dumps(pl)}))
    assert not ok and "mail.write_disabled" in body and gm.log == []
    assert run(P.propose("erin", "gm", [op("star", "a1")]))["code"] == "mail.write_disabled" and len(ap.created) == 1
    monkeypatch.setenv("MAIL_CLIENT_WRITES", "1")
    other = {"id": "ap3", "owner": "chiara", "label": "x", "payload": json.dumps(pl)}  # an approval of someone else's mailbox
    assert run(P.execute_approved(other))[0] is False and gm.log == []
