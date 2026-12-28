# SPDX-License-Identifier: MPL-2.0
"""`notify(app_fallback=False)`: an app with no registration gets nothing, and Second Brain is NOT used instead."""
import asyncio

from assist import notify, push


def test_app_fallback_flag_reaches_send_push(monkeypatch):
    seen = []

    async def fake_send_push(user, payload, **kw):
        seen.append(kw)
        return {"sent": 0, "failed": 0, "results": [], "app": kw.get("app")}
    monkeypatch.setattr(push, "send_push", fake_send_push)
    asyncio.run(notify._send_push("erin", {"title": "t", "body": "b"}, "mail", None, False))
    asyncio.run(notify._send_push("erin", {"title": "t", "body": "b"}, "mail"))
    assert seen[0]["fallback"] is False and seen[0]["app"] == "mail"
    assert seen[1]["fallback"] is True                                                    # the default is unchanged
