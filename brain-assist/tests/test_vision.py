# SPDX-License-Identifier: AGPL-3.0-only
"""P3 "Occhi": immagini del turno (WS `screenshot`, multipart `image`/`screenshot`),
testo dello schermo, potatura della cronologia, prompt di sistema stabile."""
import base64
import io
import json

import pytest

from assist import orchestrator, vision
from conftest import bearer
from test_ws import _hello, _open, _until_done

PIL = pytest.importorskip("PIL.Image")


def _png(w=64, h=48, color=(200, 30, 30)) -> bytes:
    buf = io.BytesIO()
    PIL.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def _tok(fake):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    return bearer("sbmcp_e")


def _turn_reqs(fake):
    """Le chiamate del turno (in streaming), non il prewarm dell'hello."""
    return [r for r in fake.llm_requests if r.get("stream")]


def _image_parts(msg):
    c = msg["content"]
    return [p for p in c if p.get("type") == "image_url"] if isinstance(c, list) else []


# ── vision.py ────────────────────────────────────────────────────────────────
def test_small_png_passes_untouched():
    raw = _png()
    img = vision.from_b64(_b64(raw), "image/png", "screen")
    assert img.mime == "image/png" and img.b64 == _b64(raw) and not img.resized
    assert (img.width, img.height) == (64, 48) and img.nbytes == len(raw)
    assert img.data_url().startswith("data:image/png;base64,")


def test_large_image_downscaled_to_896_jpeg():
    img = vision.from_bytes(_png(1080, 2400), "image/png", "screen")
    assert img.resized and img.mime == "image/jpeg"
    assert max(img.width, img.height) == 896
    assert base64.b64decode(img.b64)[:3] == b"\xff\xd8\xff"


def test_without_pillow_image_passes_as_is(monkeypatch):
    monkeypatch.setattr(vision, "_PIL", None)
    raw = _png(1080, 2400)
    img = vision.from_bytes(raw, "image/png", "camera")
    assert not img.resized and img.mime == "image/png" and img.width is None
    assert img.source == "camera"


@pytest.mark.parametrize("data,mime,code", [
    (_b64(b"x" * 100), "image/png", "image.invalid"),          # non e' un'immagine
    ("@@@not-base64@@@", "image/jpeg", "image.invalid"),
    ("", "image/jpeg", "image.empty"),
    (_b64(b"\x89PNG\r\n\x1a\n"), "image/gif", "image.unsupported"),
    ("A" * (4 * 1024 * 1024 + 100), "image/jpeg", "image.too_large"),
])
def test_invalid_images_rejected(data, mime, code):
    with pytest.raises(vision.ApiError) as e:
        vision.from_b64(data, mime, "screen")
    assert e.value.code == code


def test_bytes_over_3mb_rejected():
    raw = b"\xff\xd8\xff" + b"\x00" * (3 * 1024 * 1024)
    with pytest.raises(vision.ApiError) as e:
        vision.from_bytes(raw, "image/jpeg", "screen")
    assert e.value.code == "image.too_large" and e.value.status_code == 413


def test_labels():
    img = vision.from_bytes(_png(), None, "screen")
    assert vision.label(img, "Chrome") == "(Immagine: lo schermo del telefono adesso, app Chrome)"
    img.source = "camera"
    assert vision.label(img) == "(Immagine: la fotocamera del telefono adesso)"
    img.source = "gallery"
    assert vision.label(img) == "(Immagine allegata dall'utente)"
    assert vision.norm_source("boh") == "screen"


# ── WebSocket ────────────────────────────────────────────────────────────────
def test_ws_screenshot_then_text_sends_image_to_llm(client, fake):
    raw = _png()
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        ws.send_text(json.dumps({"type": "context", "foreground_app": "Chrome",
                                 "screen_text": "Titolo dell'articolo"}))
        ws.send_text(json.dumps({"type": "screenshot", "turn_id": "t1", "mime": "image/png",
                                 "data_b64": _b64(raw), "source": "screen"}))
        fake.llm_reply("Parla di gatti.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1",
                                 "text": "di cosa parla questa pagina?"}))
        msgs, _ = _until_done(ws)
    done = msgs[-1]
    assert done["type"] == "done"
    assert "image_ms" in done["timings"] and done["timings"]["image"]["source"] == "screen"
    user = _turn_reqs(fake)[-1]["messages"][-1]
    assert user["role"] == "user" and isinstance(user["content"], list)
    text = user["content"][0]["text"]
    assert "(Immagine: lo schermo del telefono adesso, app Chrome)" in text
    assert "Titolo dell'articolo" in text and text.endswith("di cosa parla questa pagina?")
    assert _image_parts(user)[0]["image_url"]["url"] == "data:image/png;base64," + _b64(raw)


def test_ws_screenshot_then_voice_turn(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        ws.send_text(json.dumps({"type": "screenshot", "turn_id": "v1", "mime": "image/jpeg",
                                 "data_b64": _b64(_png()), "source": "camera"}))
        fake.stt_text = "che cos'è questo?"
        fake.llm_reply("Una mela.")
        ws.send_text(json.dumps({"type": "audio_start", "turn_id": "v1"}))
        ws.send_bytes(b"\x00\x00" * 1600)
        ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
        msgs, _ = _until_done(ws)
    assert msgs[-1]["type"] == "done" and msgs[-1]["timings"]["stt"] is not None
    user = _turn_reqs(fake)[-1]["messages"][-1]
    assert "(Immagine: la fotocamera del telefono adesso)" in user["content"][0]["text"]
    # il PNG dichiarato JPEG va al modello come PNG (si crede ai byte)
    assert _image_parts(user)[0]["image_url"]["url"].startswith("data:image/png;base64,")


def test_ws_invalid_screenshot_gives_structured_error(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        ws.send_text(json.dumps({"type": "screenshot", "turn_id": "t1", "mime": "image/gif",
                                 "data_b64": _b64(_png())}))
        d = json.loads(ws.receive_text())
        assert d == {"type": "error", "turn_id": "t1", "code": "image.unsupported",
                     "message": d["message"]}
        ws.send_text(json.dumps({"type": "screenshot", "turn_id": "t1", "mime": "image/jpeg",
                                 "data_b64": "A" * (4 * 1024 * 1024 + 100)}))
        assert json.loads(ws.receive_text())["code"] == "image.too_large"
        # il turno successivo parte senza immagine
        fake.llm_reply("ok")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "ciao"}))
        _until_done(ws)
    assert isinstance(_turn_reqs(fake)[-1]["messages"][-1]["content"], str)


def test_ws_screenshot_of_other_turn_is_dropped(client, fake):
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        ws.send_text(json.dumps({"type": "screenshot", "turn_id": "old", "mime": "image/png",
                                 "data_b64": _b64(_png())}))
        fake.llm_reply("ok")
        ws.send_text(json.dumps({"type": "text", "turn_id": "new", "text": "ciao"}))
        _until_done(ws)
    assert isinstance(_turn_reqs(fake)[-1]["messages"][-1]["content"], str)


# ── REST multipart ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("field", ["image", "screenshot"])
def test_rest_multipart_image_and_alias(client, fake, field):
    h = _tok(fake)
    fake.llm_reply("Vedo un quadrato rosso.")
    r = client.post("/v1/assist", headers=h,
                    data={"text": "cosa vedi?", "source": "gallery"},
                    files={field: ("x.png", _png(), "image/png")})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["text"] == "Vedo un quadrato rosso." and d["timings"]["image"]["source"] == "gallery"
    user = fake.llm_requests[-1]["messages"][-1]
    assert "(Immagine allegata dall'utente)" in user["content"][0]["text"]
    assert len(_image_parts(user)) == 1


def test_rest_multipart_image_without_text_and_octet_stream(client, fake):
    h = _tok(fake)
    fake.llm_reply("Una schermata.")
    r = client.post("/v1/assist", headers=h,
                    data={"context": json.dumps({"foreground_app": "Gmail"})},
                    files={"image": ("x.bin", _png(), "application/octet-stream")})
    assert r.status_code == 200, r.text
    text = fake.llm_requests[-1]["messages"][-1]["content"][0]["text"]
    assert "app Gmail" in text and orchestrator.DEFAULT_IMAGE_QUESTION in text


def test_rest_multipart_invalid_image_422(client, fake):
    h = _tok(fake)
    r = client.post("/v1/assist", headers=h, data={"text": "x"},
                    files={"image": ("x.png", b"not an image", "image/png")})
    assert r.status_code == 422 and r.json()["error"]["code"] == "image.invalid"
    assert fake.llm_requests == []


def test_rest_json_empty_text_still_422(client, fake):
    h = _tok(fake)
    r = client.post("/v1/assist", headers=h, json={"text": ""})
    assert r.status_code == 422


# ── cronologia ───────────────────────────────────────────────────────────────
def test_history_keeps_image_one_more_turn_then_placeholder(client, fake):
    h = _tok(fake)
    fake.llm_reply("Un articolo sui gatti.")
    sid = client.post("/v1/assist", headers=h, data={"text": "di cosa parla?"},
                      files={"image": ("x.png", _png(), "image/png")}).json()["session_id"]
    # turno 2 ("e quello a destra?"): l'immagine del turno 1 c'e' ancora
    fake.llm_reply("Una pubblicità.")
    client.post("/v1/assist", headers=h, json={"session_id": sid, "text": "e quello a destra?"})
    msgs = fake.llm_requests[-1]["messages"]
    assert sum(len(_image_parts(m)) for m in msgs) == 1
    first_user = [m for m in msgs if m["role"] == "user"][0]
    assert _image_parts(first_user) and "_image_source" not in first_user
    # turno 3: diventa segnaposto testuale
    fake.llm_reply("Prego.")
    client.post("/v1/assist", headers=h, json={"session_id": sid, "text": "grazie"})
    msgs = fake.llm_requests[-1]["messages"]
    assert sum(len(_image_parts(m)) for m in msgs) == 0
    first_user = [m for m in msgs if m["role"] == "user"][0]
    assert first_user["content"].startswith("[immagine: screen] (Immagine: lo schermo")
    assert first_user["content"].endswith("di cosa parla?")
    # nella sessione in memoria non resta piu' nessun byte dell'immagine
    sess = orchestrator.SESSIONS[sid]
    assert "base64" not in json.dumps(sess.history)


def test_new_image_replaces_previous_one_immediately(client, fake):
    """Videochiamata a turni: un'immagine per turno, mai due nel prompt."""
    h = _tok(fake)
    fake.llm_reply("Una pianta.")
    sid = client.post("/v1/assist", headers=h, data={"text": "cos'e'?"},
                      files={"image": ("x.png", _png(), "image/png")}).json()["session_id"]
    fake.llm_reply("Un vaso.")
    client.post("/v1/assist", headers=h, data={"session_id": sid, "text": "e questo?"},
                files={"image": ("y.png", _png(), "image/png")})
    msgs = fake.llm_requests[-1]["messages"]
    assert sum(len(_image_parts(m)) for m in msgs) == 1
    assert _image_parts(msgs[-1])
    first_user = [m for m in msgs if m["role"] == "user"][0]
    assert first_user["content"].startswith("[immagine: screen]")


def test_system_prompt_and_tools_identical_with_and_without_screen_text(client, fake):
    h = _tok(fake)
    fake.llm_reply("a")
    client.post("/v1/assist", headers=h, json={"text": "ciao"})
    fake.llm_reply("b")
    client.post("/v1/assist", headers=h, json={"text": "ciao", "context": {
        "screen_text": "SEGRETO-SCHERMO " * 300, "foreground_app": "Chrome"}})
    fake.llm_reply("c")
    client.post("/v1/assist", headers=h, data={"text": "ciao"},
                files={"image": ("x.png", _png(), "image/png")})
    a, b, c = fake.llm_requests[-3:]
    assert a["messages"][0] == b["messages"][0] == c["messages"][0]
    assert json.dumps(a["tools"]) == json.dumps(b["tools"]) == json.dumps(c["tools"])
    assert "SEGRETO-SCHERMO" not in b["messages"][0]["content"]
    user_b = b["messages"][-1]["content"]
    assert "SEGRETO-SCHERMO" in user_b
    # tagliato a ~4.000 caratteri
    assert user_b.count("SEGRETO-SCHERMO") < 300 and len(user_b) < 4600
