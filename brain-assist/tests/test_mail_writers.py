# SPDX-License-Identifier: MPL-2.0
"""The provider writers of ERI Mail (SPEC §941.7, §941.2.4): Gmail labels/trash over `httpx.MockTransport` and IMAP flags/move on a
recording fake. Only the endpoints and commands the writers are allowed to use; nothing that sends, drafts, deletes for good or
touches settings."""
import asyncio
import json

import httpx
import pytest

from assist import gmail_api, gmail_token
from assist.mailclient import backend as B
from assist.mailclient.adapters.imap import ImapAdapter, ImapConfig
from assist.mailclient.write.gmail import GmailWriter
from assist.mailclient.write.imap import ImapWriter
from _mailfakes import FakeImap, make_eml


def run(c):
    return asyncio.run(c)


def gmail_writer(monkeypatch, status=200, reason=None):
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path.replace("/gmail/v1/users/me", ""), json.loads(req.content or b"{}")))
        if status != 200:
            body = {"error": {"errors": [{"reason": reason}]}} if reason else {}
            return httpx.Response(status, json=body)
        return httpx.Response(200, json={"id": "x"})

    async def tok(user, account, fresh=False, use="read"):
        uses.append(use)
        return "tok"
    uses = []
    monkeypatch.setattr(gmail_token, "fetch_token", tok)
    monkeypatch.setattr(gmail_api, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    w = GmailWriter("erin", "acc1")
    w.token_uses = uses
    return w, seen


def test_gmail_writer_asks_for_the_modify_token_never_the_read_one(monkeypatch):
    w, _seen = gmail_writer(monkeypatch)
    run(w.apply([{"op": "read", "ids": ["g:a1"]}]))
    assert w.token_uses == ["modify"]


def test_a_write_token_the_server_will_not_mint_is_scope_needed_and_nothing_is_sent(monkeypatch):
    from assist import gmail_errors
    w, seen = gmail_writer(monkeypatch)

    async def refused(user, account, fresh=False, use="read"):
        raise gmail_errors.ScopeMissing("not released")
    monkeypatch.setattr(gmail_token, "fetch_token", refused)
    with pytest.raises(B.MailError) as e:
        run(w.apply([{"op": "archive", "ids": ["g:a1"]}]))
    assert e.value.code == "mail.scope_needed" and seen == []


def test_gmail_labels_and_trash_use_only_modify_trash_untrash(monkeypatch):
    w, seen = gmail_writer(monkeypatch)
    ops = [{"op": "read", "ids": ["g:a1"], "target": None}, {"op": "archive", "ids": ["g:a1"]}, {"op": "star", "ids": ["g:a2"]},
           {"op": "move", "ids": ["g:a2"], "target": "Label_7"}, {"op": "trash", "ids": ["g:a3"]}, {"op": "restore", "ids": ["g:a3"]},
           {"op": "label_remove", "ids": ["g:a4"], "target": "Label_7"}, {"op": "spam", "ids": ["g:a5"]}]
    r = run(w.apply(ops))
    assert r["applied"] == ["g:a1", "g:a1", "g:a2", "g:a2", "g:a3", "g:a3", "g:a4", "g:a5"] and r["failed"] == []
    assert {m for m, _p, _b in seen} == {"POST"}
    assert {p.rsplit("/", 1)[1] for _m, p, _b in seen} == {"modify", "trash", "untrash"}
    by = {(p, json.dumps(b, sort_keys=True)) for _m, p, b in seen}
    assert ("/messages/a1/modify", json.dumps({"addLabelIds": [], "removeLabelIds": ["UNREAD"]}, sort_keys=True)) in by
    assert ("/messages/a2/modify", json.dumps({"addLabelIds": ["Label_7"], "removeLabelIds": ["INBOX"]}, sort_keys=True)) in by
    assert ("/messages/a5/modify", json.dumps({"addLabelIds": ["SPAM"], "removeLabelIds": ["INBOX"]}, sort_keys=True)) in by


def test_gmail_missing_scope_is_a_stable_code_and_stops_the_batch(monkeypatch):
    w, seen = gmail_writer(monkeypatch, 403, "insufficientPermissions")
    with pytest.raises(B.MailError) as e:
        run(w.apply([{"op": "read", "ids": ["g:a1", "g:a2"]}]))
    assert e.value.code == "mail.scope_needed" and len(seen) == 1


def test_gmail_bad_ids_and_unknown_ops_never_reach_the_network(monkeypatch):
    w, seen = gmail_writer(monkeypatch)
    r = run(w.apply([{"op": "read", "ids": ["x:1", "g:../../send"]}]))
    assert r["applied"] == [] and len(r["failed"]) == 2 and seen == []
    r = run(w.apply([{"op": "send", "ids": ["g:a1"]}]))
    assert r["applied"] == [] and seen == []


class FakeImapRW(FakeImap):
    """Adds the write commands a writer may use, and records each (the base class fails on an unknown UID verb)."""

    def __init__(self, folders, caps=b"IMAP4rev1 UIDPLUS MOVE"):
        super().__init__(folders)
        self.caps = caps
        self.uidlog = []

    def capability(self):
        return "OK", [self.caps]

    def list(self, *a):
        out = []
        for name, f in self.folders.items():
            out.append(f'({" ".join(f["flags"])}) "/" "{name}"'.encode())
        return "OK", out

    def uid(self, cmd, *args):
        c = cmd.upper()
        if c in ("STORE", "MOVE", "COPY", "EXPUNGE"):
            self.log.append("UID " + c)
            self.uidlog.append((c, args))
            f = self.folders[self.selected]
            uid = int(args[0])
            if c == "STORE":
                sign, flags = args[1][0], args[2].strip("()").split()
                _raw, cur = f["msgs"][uid]
                for fl in flags:
                    if sign == "+" and fl not in cur:
                        cur.append(fl)
                    if sign == "-" and fl in cur:
                        cur.remove(fl)
                return "OK", [None]
            if c in ("MOVE", "COPY"):
                dest = args[1].strip('"')
                raw, fl = f["msgs"][uid] if c == "COPY" else f["msgs"].pop(uid)
                nu = max(self.folders[dest]["msgs"] or [0]) + 1
                self.folders[dest]["msgs"][nu] = (raw, list(fl))
                self.untagged_responses = {"OK": [f"[COPYUID {self.folders[dest]['uv']} {uid} {nu}] done".encode()]}
                return "OK", [None]
            if c == "EXPUNGE":
                f["msgs"].pop(uid, None)
                return "OK", [None]
        return super().uid(cmd, *args)


def imap_writer(caps=b"IMAP4rev1 UIDPLUS MOVE"):
    fake = FakeImapRW({"INBOX": {"uv": 7, "flags": [], "msgs": {}}, "Archive": {"uv": 9, "flags": ["\\Archive"], "msgs": {}},
                       "Trash": {"uv": 11, "flags": ["\\Trash"], "msgs": {}}}, caps)
    fake.add("INBOX", 1, make_eml(subject="One", msgid="<one@example.test>"), flags=())
    fake.add("INBOX", 2, make_eml(subject="Two", msgid="<two@example.test>"), flags=("\\Seen",))
    ad = ImapAdapter(ImapConfig("imap.example.test", login="x", password="y"), connect=lambda cfg: fake)
    from assist.mailclient.adapters.imap import _fh
    return ImapWriter(ad), fake, lambda folder, uv, uid: f"i:{_fh(folder)}.{uv}.{uid}"


def test_imap_flags_and_move_with_the_commands_they_are_allowed_to_use():
    w, fake, mid = imap_writer()
    r = run(w.apply([{"op": "read", "ids": [mid("INBOX", 7, 1)]}, {"op": "unread", "ids": [mid("INBOX", 7, 2)]},
                     {"op": "star", "ids": [mid("INBOX", 7, 1)]}, {"op": "archive", "ids": [mid("INBOX", 7, 2)]}]))
    assert len(r["applied"]) == 4 and r["failed"] == []
    assert fake.folders["INBOX"]["msgs"][1][1] == ["\\Seen", "\\Flagged"] and 2 not in fake.folders["INBOX"]["msgs"]
    assert r["moved"][mid("INBOX", 7, 2)] == mid("Archive", 9, 1)                        # COPYUID: the new id, so undo can find it
    assert {c for c, _a in fake.uidlog} <= {"STORE", "MOVE"}
    assert "APPEND" not in fake.log and "EXPUNGE" not in fake.log and "DELETE" not in fake.log


def test_imap_without_move_copies_flags_deleted_and_expunges_only_that_uid():
    w, fake, mid = imap_writer(caps=b"IMAP4rev1 UIDPLUS")
    r = run(w.apply([{"op": "trash", "ids": [mid("INBOX", 7, 1)]}]))
    assert r["applied"] == [mid("INBOX", 7, 1)] and 1 in fake.folders["Trash"]["msgs"]
    assert [c for c, _a in fake.uidlog] == ["COPY", "STORE", "EXPUNGE"] and fake.uidlog[-1][1] == ("1",)
    assert 1 not in fake.folders["INBOX"]["msgs"]


def test_imap_renumbered_folder_unknown_role_and_bad_keyword_are_failures_not_writes():
    w, fake, mid = imap_writer()
    r = run(w.apply([{"op": "read", "ids": [mid("INBOX", 99, 1)]}, {"op": "spam", "ids": [mid("INBOX", 7, 1)]},
                     {"op": "label_add", "ids": [mid("INBOX", 7, 1)], "target": "bad label\\"}]))
    assert r["applied"] == [] and {f["code"] for f in r["failed"]} == {"mail.not_found", "mail.no_folder", "mail.bad_target"}
    assert fake.folders["INBOX"]["msgs"][1][1] == []
