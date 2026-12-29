# SPDX-License-Identifier: MPL-2.0
"""The assistant's own mailbox in ERI Mail: readable by its owner, never writable (SPEC §941.5F). The mail server is a fake himalaya."""
import pytest

from assist import himalaya, mailboxes
from assist.mailclient import service as V
from assist.mailclient.adapters.himalaya_agent import HimalayaReadAdapter, _fid
from conftest import bearer

AG = himalaya.Account(name="assistant", email="assistant@example.com", source="legacy", owner="erin")
FOLDERS = ["INBOX", "Sent Items", "Drafts"]
MAIL = {"INBOX": {"7": ("Anna", "anna@example.org", "Quarterly question", "Hello assistant, a question.\n"),
                  "8": ("Bo", "bo@example.org", "Second", "Another one.\n")},
        "Sent Items": {"3": ("Assistant", "assistant@example.com", "Re: Quarterly question", "Here is my answer.\n")}}


@pytest.fixture
def world(client, fake, monkeypatch, tmp_path):
    fake.users = [{"user_id": "erin", "display_name": "Erin", "kind": "human"}]
    fake.add_token("sbmcp_erin", "erin", ["erin"], name="app-erin-phone")
    monkeypatch.setenv("MAIL_CLIENT_ENABLED", "1")
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("MAIL_TRIAGE_DIR", str(tmp_path / "triage"))
    monkeypatch.setattr(himalaya, "is_autoreply", lambda acc: acc.name == AG.name)
    calls = []

    async def run(args, **kw):
        calls.append(tuple(args))
        sub = tuple(args[:2])
        folder = args[args.index("--folder") + 1] if "--folder" in args else ""
        if sub == ("folder", "list"):
            return [{"name": n} for n in FOLDERS]
        if sub == ("envelope", "list"):
            return [{"id": uid, "flags": ["Seen"] if uid == "8" else [], "subject": m[2], "from": {"name": m[0], "addr": m[1]},
                     "date": "2026-12-27 10:00+00:00", "has_attachment": False} for uid, m in MAIL.get(folder, {}).items()]
        if sub == ("message", "read"):
            m = MAIL.get(folder, {}).get(args[-1])
            if m is None:
                return ""
            return f"From: {m[0]} <{m[1]}>\nSubject: {m[2]}\nDate: Sun, 27 Dec 2026 10:00:00 +0000\n\n{m[3]}"
        raise AssertionError(args)
    monkeypatch.setattr(himalaya, "run", run)

    async def for_user(u, **_kw):
        return [AG] if u == "erin" else []

    async def rows(user):
        return {}
    monkeypatch.setattr(mailboxes, "for_user", for_user)
    monkeypatch.setattr(mailboxes, "_connector_rows", rows)
    V.reset()
    yield calls
    V.reset()


def get(client, path, tok="sbmcp_erin"):
    return client.get("/v1/mail" + path, headers=bearer(tok))


def test_the_assistant_mailbox_opens_read_only_and_lists_threads_and_text(client, world):
    box = {m["id"]: m for m in get(client, "/mailboxes").json()["mailboxes"]}["assistant"]
    assert box["owner_kind"] == "agent" and box["unread"] == 1 and box["mode"] == "live"
    assert box["write"]["available"] is False and box["send"]["available"] is False and box["copy_modes"] == ["live"]
    f = get(client, "/mailboxes/assistant/folders").json()["containers"]
    assert [c["name"] for c in f][:2] == ["INBOX", "Sent Items"]
    items = get(client, "/mailboxes/assistant/messages").json()["items"]
    assert {i["subject"] for i in items} == {"Quarterly question", "Second"}
    mid = next(i["id"] for i in items if i["subject"] == "Quarterly question")
    t = get(client, f"/mailboxes/assistant/threads/{mid}").json()
    assert "a question" in t["messages"][0]["text"]
    assert "answer" in get(client, f"/mailboxes/assistant/messages/h.{_fid('Sent Items')}.3").json()["text"]
    sent = get(client, "/mailboxes/assistant/messages?container=Sent%20Items").json()["items"]
    assert [i["subject"] for i in sent] == ["Re: Quarterly question"]


def test_only_the_verbs_that_read_ever_reach_the_server_and_a_read_never_marks_seen(client, world):
    get(client, "/mailboxes")
    get(client, "/mailboxes/assistant/messages")
    get(client, "/mailboxes/assistant/messages/h." + _fid("INBOX") + ".7")
    assert {c[:2] for c in world} <= {("folder", "list"), ("envelope", "list"), ("message", "read")}
    assert all("--preview" in c for c in world if c[:2] == ("message", "read"))


def test_an_unlisted_folder_or_a_forged_id_is_not_found(client, world):
    assert get(client, "/mailboxes/assistant/messages?container=Secret").status_code == 404
    assert get(client, "/mailboxes/assistant/messages/h.deadbeef.7").status_code == 404
    assert get(client, "/mailboxes/assistant/messages/h." + _fid("INBOX") + ".999").status_code == 404


def test_it_is_not_supported_so_it_is_never_stored_synced_written_or_sent_from(client, world):
    box = V.Box("erin", AG, {})
    assert box.agent_readable and not box.supported
    assert V.mode_of(box)[0] == "live" and V.writer_for(box) is None
    r = client.post("/v1/mail/mailboxes/assistant/actions", headers={**bearer("sbmcp_erin"), "Idempotency-Key": "k1"},
                    json={"ops": [{"op": "trash", "ids": ["h." + _fid("INBOX") + ".7"]}]})
    assert r.status_code >= 400 and not any(c[:2] in (("message", "move"), ("message", "send")) for c in world)


def test_search_and_raw_say_unsupported_not_a_server_error(client, world):
    r = get(client, "/mailboxes/assistant/messages?q=hello")
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.unsupported"


def test_the_adapter_has_no_write_verb():
    import ast
    import inspect
    from assist.mailclient.adapters import himalaya_agent as m
    strings = {n.value for n in ast.walk(ast.parse(inspect.getsource(m))) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert not strings & {"send", "save", "move", "delete", "flag"}


READ_PATHS = {"/v1/mail/mailboxes/{mailbox}/folders", "/v1/mail/mailboxes/{mailbox}/messages", "/v1/mail/mailboxes/{mailbox}/threads/{tid}",
              "/v1/mail/mailboxes/{mailbox}/messages/{mid}", "/v1/mail/mailboxes/{mailbox}/messages/{mid}/html",
              "/v1/mail/mailboxes/{mailbox}/threads/{tid}/agent-audit", "/v1/mail/mailboxes/{mailbox}/messages/{mid}/agent-audit",
              "/v1/mail/mailboxes/{mailbox}/agent-audit"}


def test_every_other_route_of_a_mailbox_still_refuses_the_assistant_mailbox(client, world):
    """Only the five routes that READ open it. Every other route naming a mailbox (write, send, copy, rules, filing, unsubscribe, AI...) is
    walked with the assistant mailbox and must answer no 2xx and must not reach the mail server at all."""
    import re
    from assist.main import app
    walked = 0
    for path, ops in app.openapi()["paths"].items():
        if not path.startswith("/v1/mail/") or "{mailbox}" not in path or path in READ_PATHS:
            continue
        url = re.sub(r"\{[a-z_]+\}", "x1", path.replace("{mailbox}", "assistant"))
        for method in sorted(m.upper() for m in ops if m.upper() in ("GET", "POST", "PUT", "PATCH", "DELETE")):
            world.clear()
            resp = client.request(method, url, headers={**bearer("sbmcp_erin"), "Idempotency-Key": "k1"}, json={})
            assert resp.status_code >= 400, (method, path, resp.status_code)
            assert not world, (method, path, world)
            walked += 1
    assert walked > 20
