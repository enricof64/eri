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


def test_apps_that_own_their_notifications_never_fall_back(monkeypatch):
    from assist import notify_owner
    monkeypatch.delenv("NOTIFY_NO_FALLBACK_APPS", raising=False)
    monkeypatch.delenv("NOTIFY_OWNERSHIP", raising=False)
    assert notify_owner.no_fallback("mail") and notify_owner.no_fallback("tasks")
    assert not notify_owner.no_fallback("chat") and not notify_owner.no_fallback("brain") and not notify_owner.no_fallback(None)
    monkeypatch.setenv("NOTIFY_NO_FALLBACK_APPS", "mail,tasks,chat")        # the owner opts ERI Chat in
    assert notify_owner.no_fallback("chat")
    monkeypatch.setenv("NOTIFY_NO_FALLBACK_APPS", "")                       # the owner can switch the policy off
    assert not notify_owner.no_fallback("mail")
    monkeypatch.setenv("NOTIFY_NO_FALLBACK_APPS", "chat")
    monkeypatch.setenv("NOTIFY_OWNERSHIP", "legacy")                        # the old ownership model keeps the old behaviour
    assert not notify_owner.no_fallback("chat")


def test_notify_uses_the_apps_policy_when_the_caller_says_nothing(monkeypatch):
    seen = []

    async def fake_send_push(user, payload, **kw):
        seen.append((kw.get("app"), kw.get("fallback")))
        return {"sent": 0, "failed": 0, "results": [], "app": kw.get("app")}
    monkeypatch.setattr(push, "send_push", fake_send_push)
    monkeypatch.setenv("NOTIFY_NO_FALLBACK_APPS", "mail,tasks,chat")
    monkeypatch.delenv("NOTIFY_OWNERSHIP", raising=False)
    for app, i in (("chat", 1), ("brain", 2), ("notes", 3)):
        asyncio.run(notify.notify("erin", {"title": "t", "body": f"b{i}", "type": "system"}, channel="push", category="message",
                                  source="test:policy", app=app, fallback=False, immediate=True))
    assert seen == [("chat", False), ("brain", True), ("notes", True)]

def test_a_checkin_never_falls_back_to_second_brain(monkeypatch):
    """ERI Task owns check-ins: with no ERI Task registration nothing goes to ERI Brain."""
    from assist import checkins
    seen = {}

    class _Res:
        delivered = True

    async def fake_notify(user, payload, **kw):
        seen.update(kw)
        return _Res()
    monkeypatch.setattr(notify, "notify", fake_notify)
    out = asyncio.run(checkins._deliver(checkins.Route("push", "erin", "e***"), {"id": "ck1"}, "Take the pill"))
    assert out["ok"] is True
    assert seen["app"] == "tasks" and seen["app_fallback"] is False
