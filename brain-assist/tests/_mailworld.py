# SPDX-License-Identifier: MPL-2.0
"""Test world for the unified inbox (ERI Mail M2a): real per-mailbox stores in a temp dir, the service's mailbox lookup replaced.
Invented data at example.test only."""
import base64
import os
import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from assist.mailclient import backend as B
from assist.mailclient import service as V
from assist.mailclient import store as S

T0 = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)


def keyfile(tmp_path):
    p = tmp_path / "key"
    p.write_text(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(p, 0o600)
    return str(p)


def set_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", keyfile(tmp_path))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))


def iso(minutes: int) -> str:
    return (T0 + timedelta(minutes=minutes)).isoformat()


def env_(i, *, minutes=0, thread="", frm="Ann <ann@example.test>", to=("owner@example.test",), subject="Hello", snippet="", seen=True,
         flagged=False, containers=("INBOX",), mid=None, irt="", refs=(), att=False, list_id=""):
    name, _, addr = frm.partition(" <")
    return B.Envelope(id=i, thread_id=thread, from_name=name if addr else "", from_addr=(addr.rstrip(">") if addr else frm), to=list(to),
                      subject=subject, snippet=snippet, date=iso(minutes), seen=seen, flagged=flagged, containers=list(containers),
                      message_id=mid if mid is not None else f"<{i.replace(':', '-')}@example.test>", in_reply_to=irt, references=list(refs),
                      has_attachment=att, size=1000, list_id=list_id)


class World:
    """People -> mailboxes -> stores. `boxes_of(user)` and friends answer from here."""

    def __init__(self, monkeypatch, tmp_path, layout):
        set_env(monkeypatch, tmp_path)
        self.stores, self.boxes = {}, {}
        for user, mbs in layout.items():
            self.boxes[user] = []
            for mid, addr in mbs:
                box = SimpleNamespace(user=user, id=mid, label=mid.upper(), address=addr, provider="imap", is_agent=False, supported=True,
                                      search_index=True, kind="personal")
                self.boxes[user].append(box)
                self.stores[(user, mid)] = S.MailStore(user, mid, own=[addr])

        async def boxes_of(user):
            return list(self.boxes.get(user, []))
        monkeypatch.setattr(V, "boxes_of", boxes_of)
        monkeypatch.setattr(V, "mode_of", lambda box: ("index", None))
        monkeypatch.setattr(V, "store_for", lambda box: self.stores[(box.user, box.id)])
        monkeypatch.setattr(S, "exists", lambda person, mailbox, base=None: (person, mailbox) in self.stores)

    def st(self, user, mid):
        return self.stores[(user, mid)]

    def close(self):
        for s in self.stores.values():
            s.close()
