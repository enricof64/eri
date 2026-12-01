# SPDX-License-Identifier: AGPL-3.0-only
"""OpenUI cards on WhatsApp (#354): the card as a PNG drawn by the renderer
(Gotenberg's Chromium, faked here as host `render`), the short answer as its
caption, plain text whenever the image cannot be made.

Fictional people only (Erin, from test_channels)."""
import json
import struct
import zlib

import httpx
import pytest

from test_channels import ERIN, _tool_names, msg, run
from test_channels import wa as _wa  # noqa: F401  (the `wa` fixture)

from assist import openui, openui_png
from assist.artifacts import render

PROG = """root = Card([head, kpis])
head = CardHeader("Spese di ottobre", "Conto corrente")
kpis = OverviewCardBlock([k1, k2])
k1 = OverviewCardItem("tot", Text("text", "Totale"), MetricIndicatorInline("€ 1.284"))
k2 = OverviewCardItem("spesa", Text("text", "Spesa"), MetricIndicatorInline("€ 412"))"""
TESTO = "A ottobre hai speso 1.284 euro, 412 di spesa."


def png(w=840, h=1200):
    raw = b"".join(b"\x00" + b"\xff" * (w * 3) for _ in range(2))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


@pytest.fixture
def ch(_wa):  # noqa: F811  (the imported fixture, by name)
    return _wa


@pytest.fixture
def on(monkeypatch, fake):
    monkeypatch.setenv("OPENUI_ENABLED", "1")
    monkeypatch.setenv("OPENUI_WHATSAPP", "1")
    monkeypatch.setenv("OPENUI_RENDER_URL", "http://render:3000")
    seen = {"images": [], "renders": []}

    def send_image(r):
        seen["images"].append(json.loads(r.content))
        return httpx.Response(200, json={"id": "M3"})
    fake.routes["POST wa/send-image"] = send_image
    return seen


def renderer(fake, seen, fn):
    def h(r):
        seen["renders"].append(r.content)
        return fn(r)
    fake.routes["POST render/forms/chromium/screenshot/html"] = h


def card_turn(fake, reply="Ecco le spese di ottobre."):
    fake.llm_reply("", tool_calls=[("mostra_ui", {})])
    fake.llm_reply("", tool_calls=[("mostra_ui", {"openui": PROG, "testo": TESTO, "titolo": "Spese"})])
    fake.llm_reply(reply)


def test_offered_on_whatsapp_only_with_the_renderer(monkeypatch):
    monkeypatch.setenv("OPENUI_ENABLED", "1")
    monkeypatch.delenv("OPENUI_WHATSAPP", raising=False)
    monkeypatch.setenv("CONVERT_URL", "http://gotenberg:3000")
    assert openui.offer(["a"], "whatsapp") == ["a"]
    monkeypatch.setenv("OPENUI_WHATSAPP", "1")
    assert openui.offer(["a"], "whatsapp") == ["a", "mostra_ui"]
    assert openui_png.base_url() == "http://gotenberg:3000"          # CONVERT_URL as default
    monkeypatch.setenv("OPENUI_ENABLED", "0")
    assert openui.offer(["a"], "whatsapp") == ["a"]
    assert openui.offer(["a"], "assist") == ["a"]


def test_card_goes_out_as_an_image_with_the_reply_as_caption(ch, fake, on):
    renderer(fake, on, lambda r: httpx.Response(200, content=png()))
    card_turn(fake)
    out = run(ch.handle(msg(ERIN, ERIN, "quanto ho speso a ottobre?")))
    assert out == "Ecco le spese di ottobre."
    assert "mostra_ui" in _tool_names(fake.llm_requests[0])
    assert ch.fake_bridge.sent == []                                   # no text message
    (img,) = on["images"]
    assert img["chat"] == ERIN and img["caption"] == "Ecco le spese di ottobre."
    import base64
    assert openui_png.png_size(base64.b64decode(img["image_b64"])) == (840, 1200)
    # the SAME sandboxed viewer page, light, laid out for the image
    body = on["renders"][0].decode("utf-8", "replace")
    assert "connect-src &#x27;none&#x27;" in body and "html{zoom:2}" in body and 'data-theme="light"' in body
    assert 'name="waitForExpression"' in body and "__eriReady" in body
    assert ch.stats["cards"] == 1


@pytest.mark.parametrize("fail", [
    lambda r: httpx.Response(500, text="chromium crashed"),
    lambda r: httpx.Response(200, content=b"<html>not a png</html>"),
    lambda r: httpx.Response(200, content=png(h=openui_png.MAX_HEIGHT + 1)),
    lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("slow")),
])
def test_any_renderer_failure_falls_back_to_text(ch, fake, on, fail):
    renderer(fake, on, fail)
    card_turn(fake)
    out = run(ch.handle(msg(ERIN, ERIN, "spese?")))
    assert on["images"] == []
    assert ch.fake_bridge.sent == [{"chat": ERIN, "text": f"Ecco le spese di ottobre.\n\n{TESTO}"}]
    assert out.endswith(TESTO) and ch.stats["cards_as_text"] == 1


def test_bridge_without_images_falls_back_to_text(ch, fake, on):
    renderer(fake, on, lambda r: httpx.Response(200, content=png()))
    fake.routes["POST wa/send-image"] = lambda r: httpx.Response(404, text="404 page not found")
    card_turn(fake, reply="Ecco.")
    run(ch.handle(msg(ERIN, ERIN, "spese?")))
    assert ch.fake_bridge.sent == [{"chat": ERIN, "text": f"Ecco.\n\n{TESTO}"}]


def test_timeout_is_bounded(monkeypatch):
    monkeypatch.setenv("OPENUI_PNG_TIMEOUT_S", "120")
    assert openui_png.timeout_s() == 30.0
    monkeypatch.setenv("OPENUI_PNG_TIMEOUT_S", "x")
    assert openui_png.timeout_s() == 8.0


def test_kpi_cards_fit_a_phone_and_the_page_says_when_it_is_drawn():
    content = json.dumps({"openui": PROG, "testo": TESTO})
    doc, _ = render.document({"type": "ui", "title": "t"}, {"type": "ui", "title": "t", "content": content})
    # mobile bug: width:100% + padding pushed the KPI cards past the right edge
    assert "#root .openui-overview-card{box-sizing:border-box;min-width:0}" in doc
    assert "window.__eriReady=true" in doc and "html{zoom:2}" not in doc
