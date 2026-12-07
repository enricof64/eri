# SPDX-License-Identifier: AGPL-3.0-only
"""Archive state shared between WhatsApp and ERI Chat, both ways. All names are fictional."""
import asyncio

import pytest

from assist import wa_archive
from assist.history import service as history

CHAT = "33600000001@s.whatsapp.net"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    monkeypatch.setenv("WA_ARCHIVE_STORE", str(tmp_path / "wa.json"))


def _conv(chat=CHAT):
    return history.store().create_conversation("erin", "whatsapp", title="Alice", title_source="channel",
                                               meta={"chat": chat, "role": "owner"})


def test_a_chat_archived_on_the_phone_archives_its_conversations_and_an_echo_changes_nothing():
    c = _conv()
    assert wa_archive.from_whatsapp(CHAT, True, "erin") == 1
    assert history.store().get_conversation(c["id"])["archived"] == 1
    assert history.store().get_user_state(c["id"], "erin")["archived"] == 1
    assert wa_archive.from_whatsapp(CHAT, True, "erin") == 0          # the echo
    assert wa_archive.from_whatsapp(CHAT, False, "erin") == 1
    assert history.store().get_conversation(c["id"])["archived"] == 0


def test_a_conversation_started_in_an_archived_chat_begins_archived():
    wa_archive.from_whatsapp(CHAT, True, "erin")
    assert wa_archive.inherits_archive(CHAT) and not wa_archive.inherits_archive("other@s.whatsapp.net")
    c = _conv()
    wa_archive.start_archived(c["id"], CHAT)
    assert history.store().get_conversation(c["id"])["archived"] == 1


def test_archiving_in_eri_chat_archives_the_phone_once(monkeypatch):
    from assist.channels import whatsapp
    sent = []

    class Bridge:
        async def archive(self, chat, archived):
            sent.append((chat, archived))

    class Ch:
        bridge = Bridge()
    monkeypatch.setattr(whatsapp, "CHANNEL", Ch())
    c = _conv()
    assert run(wa_archive.to_whatsapp(c, True)) is True
    assert sent == [(CHAT, True)]
    assert run(wa_archive.to_whatsapp(c, True)) is False             # nothing new: the phone is not touched again
    assert run(wa_archive.to_whatsapp({"channel": "app", "meta": {}}, True)) is False
    # the phone's own echo (it resyncs after our patch) does nothing either
    assert wa_archive.from_whatsapp(CHAT, True, "erin") == 0
