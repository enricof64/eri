# SPDX-License-Identifier: AGPL-3.0-only
"""Follow-ups of OpenUI cards (#354): frozen at store time, the only thing a
card can send back; numbered replies on WhatsApp.

Fictional people only (Erin, from test_channels)."""
import json
import time

import httpx
import pytest

from test_channels import ERIN, msg, run
from test_channels import wa as _wa  # noqa: F401  (the `wa` fixture)
from test_openui_whatsapp import png

from assist import openui, prompt_blocks
from assist.artifacts import render
from assist.channels import whatsapp

PROG = """root = Card([head, fu])
head = CardHeader("Spese di ottobre")
fu = FollowUpBlock([f1, f2])
f1 = FollowUpItem("Confronta con settembre")
f2 = FollowUpItem("Dove posso   risparmiare?")"""
FU = ["Confronta con settembre", "Dove posso risparmiare?"]


def test_parse_freezes_the_followups():
    prog, extras = openui.parse(PROG)
    assert prog == PROG and extras == {"followups": FU}
    assert openui.parse('root = Card([h])\nh = CardHeader("x")')[1] == {}


@pytest.mark.parametrize("src,msg_", [
    ('root = Card([b])\nb = FollowUpBlock([FollowUpItem(t)])\nt = "x"', "text itself"),
    ('root = Card([b])\nb = FollowUpBlock([FollowUpItem("' + "x" * 121 + '")])', "1-120"),
    ('root = Card([b])\nb = FollowUpBlock([' + ", ".join(['FollowUpItem("a%d")' % i for i in range(5)]) + '])',
     "at most 4"),
    ('root = Card([b])\nb = FollowUpBlock([FollowUpItem("x", "y")])', "1-1 arguments"),
])
def test_bad_followups_are_rejected(src, msg_):
    with pytest.raises(openui.Invalid) as e:
        openui.parse(src)
    assert msg_ in str(e.value)


def test_spec_mentions_followups_within_budget():
    spec = prompt_blocks.text("openui-v1")
    assert "\nFollowUpBlock(" in spec and "\nFollowUpItem(" in spec
    assert len(spec) < 5000
    openui.parse(spec.split("EXAMPLE\n", 1)[1])                       # the example is valid


def test_followups_reach_the_page_and_its_only_way_out():
    content = json.dumps({"openui": PROG, "testo": "t", "followups": FU})
    doc, nonce = render.document({"type": "ui", "title": "t"}, {"type": "ui", "title": "t", "content": content})
    assert '"followups": ["Confronta con settembre", "Dove posso risparmiare?"]' in doc
    assert "eri:'card/1',type:'followup'" in doc and "__eri/card?m=" in doc
    # sent only if the text is one of the frozen follow-ups, never with a context
    assert "if(c===undefined){if((d.followups||[]).indexOf(t)>=0)" in doc
    assert openui.followups("not json") == [] and openui.followups(json.dumps({"followups": "x"})) == []


@pytest.fixture
def ch(_wa, fake, monkeypatch):  # noqa: F811  (the imported fixture, by name)
    monkeypatch.setenv("OPENUI_ENABLED", "1")
    monkeypatch.setenv("OPENUI_WHATSAPP", "1")
    monkeypatch.setenv("OPENUI_RENDER_URL", "http://render:3000")
    _wa.images = []
    fake.routes["POST render/forms/chromium/screenshot/html"] = lambda r: httpx.Response(200, content=png())
    fake.routes["POST wa/send-image"] = lambda r: (_wa.images.append(json.loads(r.content)),
                                                   httpx.Response(200, json={"id": "M3"}))[1]
    return _wa


def card_turn(fake):
    fake.llm_reply("", tool_calls=[("mostra_ui", {"openui": PROG, "testo": "Hai speso 1.284 euro.",
                                                  "titolo": "Spese"})])
    fake.llm_reply("Ecco le spese.")


def last_user(fake):
    return fake.llm_requests[-1]["messages"][-1]["content"]


def test_whatsapp_numbers_the_followups_and_maps_a_bare_number(ch, fake):
    card_turn(fake)
    run(ch.handle(msg(ERIN, ERIN, "spese?")))
    (img,) = ch.images
    assert img["caption"] == ("Ecco le spese.\n\nRispondi 1 per «Confronta con settembre», "
                              "2 per «Dove posso risparmiare?».")
    fake.llm_reply("Ecco qualche idea.")
    run(ch.handle(msg(ERIN, ERIN, " 2 ")))
    assert "Dove posso risparmiare?" in last_user(fake)
    # used once: a second «2» is just «2»
    fake.llm_reply("Due cosa?")
    run(ch.handle(msg(ERIN, ERIN, "2")))
    assert "Dove posso risparmiare?" not in last_user(fake)


def test_a_number_maps_only_right_after_the_card(ch, fake, monkeypatch):
    card_turn(fake)
    run(ch.handle(msg(ERIN, ERIN, "spese?")))
    fake.llm_reply("Ok.")
    run(ch.handle(msg(ERIN, ERIN, "grazie")))                         # another message forgets them
    fake.llm_reply("?")
    run(ch.handle(msg(ERIN, ERIN, "1")))
    assert "Confronta con settembre" not in last_user(fake)
    card_turn(fake)
    run(ch.handle(msg(ERIN, ERIN, "spese?")))
    real = time.time
    monkeypatch.setattr(whatsapp.time, "time", lambda: real() + whatsapp.CHOICE_TTL_S + 1)
    fake.llm_reply("?")
    run(ch.handle(msg(ERIN, ERIN, "1")))                              # too late
    assert "Confronta con settembre" not in last_user(fake)


def test_out_of_range_number_and_text_fallback(ch, fake):
    fake.routes["POST render/forms/chromium/screenshot/html"] = lambda r: httpx.Response(503)
    card_turn(fake)
    run(ch.handle(msg(ERIN, ERIN, "spese?")))
    assert ch.fake_bridge.sent[-1]["text"].endswith("2 per «Dove posso risparmiare?».")
    fake.llm_reply("?")
    run(ch.handle(msg(ERIN, ERIN, "3")))
    assert last_user(fake).rstrip().endswith("3")
