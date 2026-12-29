# SPDX-License-Identifier: MPL-2.0
"""The assistant's mailbox is shown under the assistant's name and its alias address (SPEC §941.5F); a change of the mailbox set is an event."""
import asyncio
import json

import pytest

from assist import himalaya, mailboxes
from assist.mailclient import events, service as V
from conftest import bearer

AG = himalaya.Account(name="assistant", email="assistant@example.com", source="legacy", owner="erin")
OTHER = himalaya.Account(name="reports", email="reports@example.com", source="legacy", owner="erin")


@pytest.fixture
def world(client, fake, monkeypatch, tmp_path):
    fake.users = [{"user_id": "erin", "display_name": "Erin", "kind": "human"}]
    fake.add_token("sbmcp_erin", "erin", ["erin"], name="app-erin-phone")
    monkeypatch.setenv("MAIL_CLIENT_ENABLED", "1")
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("MAIL_AUTOREPLY_ACCOUNT", "assistant")
    monkeypatch.setenv("MAIL_AUTOREPLY_ACCOUNTS", "assistant,reports")
    monkeypatch.setenv("MAIL_AUTOREPLY_ALIASES", "nova@example.org, nova.team@example.org")
    from assist import config
    monkeypatch.setattr(config, "assistant_name", lambda person=None: "Nova")
    boxes = [AG, OTHER]

    async def for_user(u, **_kw):
        return list(boxes) if u == "erin" else []

    async def rows(user):
        return {}

    async def down(self, *a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(mailboxes, "for_user", for_user)
    monkeypatch.setattr(mailboxes, "_connector_rows", rows)
    monkeypatch.setattr(V, "agent_unread", lambda box: asyncio.sleep(0, None))
    V.reset()
    yield boxes
    V.reset()


def listing(client):
    return {m["id"]: m for m in client.get("/v1/mail/mailboxes", headers=bearer("sbmcp_erin")).json()["mailboxes"]}


def test_the_assistant_mailbox_carries_its_name_and_alias_from_config_not_from_the_app(client, world):
    box = listing(client)["assistant"]
    assert box["owner_kind"] == "agent" and box["label"] == "Nova" and box["address"] == "assistant@example.com"
    assert box["identity"] == {"name": "Nova", "address": "assistant@example.com", "aliases": ["nova@example.org", "nova.team@example.org"],
                               "primary": "assistant@example.com"}


def test_another_agent_mailbox_is_left_as_it_is(client, world):
    box = listing(client)["reports"]
    assert "identity" not in box and box["address"] == "reports@example.com"


def test_no_alias_and_the_default_name_changes_nothing(client, world, monkeypatch):
    from assist import config
    monkeypatch.setattr(config, "assistant_name", lambda person=None: "ERI")
    monkeypatch.delenv("MAIL_AUTOREPLY_ALIASES")
    box = listing(client)["assistant"]
    assert "identity" not in box and box["address"] == "assistant@example.com"


def test_a_new_alias_on_the_server_shows_without_an_app_update(client, world, monkeypatch):
    monkeypatch.setenv("MAIL_AUTOREPLY_ALIASES", "luna@example.org")
    box = listing(client)["assistant"]
    assert box["address"] == "assistant@example.com" and box["identity"]["aliases"] == ["luna@example.org"]


def _frames(sigs):
    it = iter(sigs)

    async def signature():
        return next(it)

    async def stores():
        return {}

    async def gone():
        return False

    async def nosleep(_s):
        return None

    async def collect():
        return [c async for c in events.stream("erin", stores, None, gone=gone, sleep=nosleep, max_polls=len(sigs), signature=signature)]
    return asyncio.run(collect())


def test_the_stream_says_mailboxes_changed_once_per_change_with_a_count_only():
    out = _frames([(2, "a"), (2, "a"), (3, "b"), (3, "b"), (2, "c")])
    ev = [c for c in out if "mailboxes_changed" in c]
    assert [json.loads(c.split("data: ")[1].split("\n")[0])["n"] for c in ev] == [3, 2]
    assert all(set(json.loads(c.split("data: ")[1].split("\n")[0])) == {"n", "at"} for c in ev)


def test_the_first_look_is_a_baseline_not_an_event():
    assert not [c for c in _frames([(2, "a"), (2, "a")]) if "mailboxes_changed" in c]


def test_the_per_person_table_is_the_source_of_the_name_and_a_foreign_assistant_is_not_shown(client, world, monkeypatch):
    import json
    table = {"assistants": [{"person": "erin", "name": "Vesper", "account": "assistant", "aliases": ["vesper@example.org"]}]}
    monkeypatch.setenv("MAIL_ASSISTANTS", json.dumps(table))
    box = listing(client)["assistant"]
    assert box["label"] == "Vesper" and box["address"] == "assistant@example.com" and box["identity"]["primary"] == "assistant@example.com" and box["identity"]["aliases"] == ["vesper@example.org"]
    table["assistants"][0]["person"] = "someone-else"
    monkeypatch.setenv("MAIL_ASSISTANTS", json.dumps(table))
    assert "identity" not in listing(client)["assistant"]
