# SPDX-License-Identifier: MPL-2.0
"""The mail AI section of the daily brief (M6 4/4): off by default, counts only, nothing from the mail in the text. Invented mail only."""
from types import SimpleNamespace

from assist.agenda import brief
from assist.mailclient import service as V
from assist.mailclient.ai import brief as MB, vault
import test_mail_ai_draft as _D
from test_mail_ai_draft import run

world = _D.world


def test_off_by_default(world, monkeypatch):
    monkeypatch.delenv("MAIL_AI_BRIEF", raising=False)
    assert run(MB.facts("u1")) is None


def test_counts_only(world, monkeypatch):
    monkeypatch.setenv("MAIL_AI_BRIEF", "1")

    async def boxes(uid):
        return [SimpleNamespace(id="work")]

    monkeypatch.setattr(V, "boxes_of", boxes)
    vault.put("u1", "work", "extract", "t1", {"version": "v", "proposals": [
        {"id": "d1", "kind": "date", "title": "SECRET dinner with Alice", "status": "proposed"},
        {"id": "t2", "kind": "task", "title": "x", "status": "dismissed"}]})
    f = run(MB.facts("u1"))
    assert f == {"needs_reply": 0, "extract": 1}
    text = brief.render_full({"posta_ai": f}, "Brief")
    assert "1 proposte" in text and "SECRET" not in text and "Alice" not in text


def test_a_mailbox_with_ai_off_adds_nothing(world, monkeypatch):
    monkeypatch.setenv("MAIL_AI_BRIEF", "1")
    vault.put("u1", "work", "extract", "t1", {"version": "v", "proposals": [{"id": "d1", "status": "proposed"}]})
    vault.set_prefs("u1", "work", {"enabled": False})
    assert MB.counts_for("u1", "work") == {"needs_reply": 0, "extract": 0}
