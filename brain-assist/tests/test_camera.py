"""camera_look (07/10): snapshot dalle telecamere di HA passato al modello come
immagine nello stesso turno. Privacy e immagini nere dette esplicitamente,
niente su disco o nei log, mai al segretario."""
import asyncio
import io
import json
import logging
import random

import httpx
import pytest

try:  # in CI Pillow non c'e': i test che ne dipendono si saltano, gli altri girano
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

from assist import orchestrator
from assist.auth import Principal
from assist.channels import identity
from assist.router import route
from assist.tools import REGISTRY, ToolContext
from conftest import bearer
from test_home import S

P = Principal("erin", ("erin", "family"), "t", "erin+family")
SECRETARY = Principal("secretary", (), "channel:secretary", "")


needs_pil = pytest.mark.skipif(Image is None, reason="Pillow assente")


def _jpeg(w=1600, h=1200, black=False) -> bytes:
    if Image is None:          # senza Pillow basta l'intestazione JPEG
        return b"\xff\xd8\xff\xe0" + bytes(range(256)) * 8
    if black:
        im = Image.new("RGB", (w, h), (0, 0, 0))
    else:
        rnd = random.Random(7)
        im = Image.new("RGB", (64, 48))
        im.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(64 * 48)])
        im = im.resize((w, h))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return buf.getvalue()


STATES = [
    S("camera.cam_kitchen_hd_stream_direct", "idle", "Cam_Kitchen HD Stream (Direct)"),
    S("switch.cam_kitchen_privacy", "off", "Cam_Kitchen Privacy"),
    S("camera.cam_bedroom_hd_stream_direct", "idle", "Cam_Bedroom HD Stream (Direct)"),
    S("switch.cam_bedroom_privacy", "on", "Cam_Bedroom Privacy"),
    S("camera.cam_garage_hd_stream_direct", "idle", "Camera Garage Cam_Garage HD Stream (Direct)"),
    S("switch.cam_garage_privacy", "off", "Camera Garage Cam_Garage Privacy"),
    S("camera.cam_hallway_hd_stream_direct", "idle", "Cam_Hallway HD Stream (Direct)"),
    S("switch.cam_hallway_privacy", "off", "Cam_Hallway Privacy"),
    S("camera.cam_attic_hd_stream_direct", "idle", "Cam_Attic HD Stream (Direct)"),
    # il campanello resta fuori anche qui
    S("camera.doorbell_high_resolution_channel", "recording", "Doorbell High resolution channel"),
    S("switch.doorbell_privacy_mode", "off", "Doorbell Privacy mode"),
    S("alarm_control_panel.casa", "armed_away", "Allarme casa"),
    S("switch.kitchen_cam_kitchen_telecamera_cucina_attiva", "off", "Cam_Kitchen Telecamera Cucina attiva"),
]
AREAS = ("camera.cam_kitchen_hd_stream_direct\tKitchen\n"
         "camera.cam_bedroom_hd_stream_direct\tBedroom\n"
         "camera.cam_garage_hd_stream_direct\tGarage\n")


def _mock(fake, states=STATES):
    fake.routes["GET ha/api/states"] = lambda req: httpx.Response(200, json=states)
    fake.routes["POST ha/api/template"] = lambda req: httpx.Response(200, text=AREAS)
    for cam in ("kitchen", "hallway", "attic"):
        fake.routes[f"GET ha/api/camera_proxy/camera.cam_{cam}_hd_stream_direct"] = (
            lambda req: httpx.Response(200, content=_jpeg(), headers={"content-type": "image/jpeg"}))
    fake.routes["GET ha/api/camera_proxy/camera.cam_garage_hd_stream_direct"] = (
        lambda req: httpx.Response(200, content=_jpeg(black=True), headers={"content-type": "image/jpeg"}))


def _proxied(fake):
    return [c.url.path.rsplit("/", 1)[-1] for c in fake.calls if "/camera_proxy/" in c.url.path]


def run(args, principal=P, channel=None):
    ctx = ToolContext(principal=principal, channel=channel or {})
    out = asyncio.run(REGISTRY["camera_look"].handler(ctx, args))
    return out, ctx


def test_one_camera_snapshot_downscaled_into_ctx(fake):
    _mock(fake)
    out, ctx = run({"camera": "cucina", "question": "c'è qualcuno?"})
    assert "Kitchen (Cam_Kitchen): immagine 1 allegata" in out
    assert _proxied(fake) == ["camera.cam_kitchen_hd_stream_direct"]
    assert fake.calls[-1].headers["authorization"] == "Bearer hatok"
    (label, img), = ctx.images
    assert label == "Kitchen (Cam_Kitchen)"
    assert img.mime == "image/jpeg"
    if Image is not None:
        assert max(img.width, img.height) <= 896 and img.resized


def test_privacy_mode_said_explicitly_and_not_fetched(fake):
    _mock(fake)
    out, ctx = run({"camera": "camera da letto", "question": "c'è qualcuno?"})
    assert "Bedroom (Cam_Bedroom): la telecamera è in modalità privacy, nessuna immagine." in out
    assert "non indovinare" in out
    assert ctx.images == [] and _proxied(fake) == []


@needs_pil
def test_black_image_said_explicitly(fake):
    _mock(fake)
    out, ctx = run({"camera": "garage", "question": "c'è qualcuno?"})
    assert "Garage" in out and "immagine nera o vuota" in out
    assert ctx.images == []


def test_all_cameras_capped_at_four_without_doorbell(fake):
    _mock(fake)
    out, ctx = run({"question": "c'è qualcuno?"})
    assert "Doorbell" not in out and "doorbell" not in " ".join(_proxied(fake))
    assert out.count("\n- ") == 4                               # tetto: 4 telecamere
    assert "modalità privacy" in out
    if Image is not None:
        assert "immagine nera" in out
        assert len(ctx.images) == 2                             # cucina + hallway


def test_ha_error_reported(fake):
    _mock(fake)
    fake.routes["GET ha/api/camera_proxy/camera.cam_kitchen_hd_stream_direct"] = (
        lambda req: httpx.Response(500))
    out, ctx = run({"camera": "kitchen", "question": "x"})
    assert "non disponibile (HTTP 500)" in out and ctx.images == []


def test_secretary_refused_even_if_called(fake):
    _mock(fake)
    for p, ch in ((SECRETARY, {}), (P, {"role": "secretary"})):
        out, ctx = run({"question": "c'è qualcuno?"}, p, ch)
        assert "non disponibile" in out and ctx.images == []
    assert not [c for c in fake.calls if c.url.host == "ha"]


def test_offered_by_role():
    assert "camera_look" not in identity.profile_for("secretary").tools
    assert "camera_look" not in identity.profile_for("secretary", share_availability=True).tools
    assert "camera_look" in identity.profile_for("couple_group").tools
    assert identity.profile_for("owner").tools is None and identity.profile_for("partner").tools is None
    assert "camera" in route("Dove sono i cani?").groups
    assert "camera" in route("Le telecamere sono attive?").groups
    assert "home" in route("L'allarme è inserito?").groups


def test_secretary_turn_cannot_run_camera_look(fake):
    _mock(fake)
    fake.llm_reply("", [("camera_look", {"question": "c'è qualcuno?"})])
    fake.llm_reply("Non posso.")
    sess = orchestrator.get_session(SECRETARY, None)
    asyncio.run(orchestrator.start_turn(SECRETARY, sess, "fammi vedere casa",
                                        allowed_tools=identity.SECRETARY_TOOLS,
                                        prompt_variant="secretary", channel={"role": "secretary"}))
    names = [t["function"]["name"] for t in fake.llm_requests[0].get("tools") or []]
    assert "camera_look" not in names
    assert not [c for c in fake.calls if c.url.host == "ha"]
    tool_out = [m["content"] for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"]
    assert all("non disponibile" in t for t in tool_out)


def test_turn_passes_image_as_multimodal_and_nothing_persists(client, fake, caplog):
    caplog.set_level(logging.DEBUG)
    _mock(fake)
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    h = bearer("sbmcp_e")
    fake.llm_reply("", [("camera_look", {"camera": "cucina", "question": "c'è qualcuno?"})])
    fake.llm_reply("Non c'è nessuno in cucina.")
    d = client.post("/v1/assist", json={"text": "Dove sono i cani?"}, headers=h).json()
    assert d["text"] == "Non c'è nessuno in cucina."
    msgs = fake.llm_requests[1]["messages"]
    i_tool = max(i for i, m in enumerate(msgs) if m["role"] == "tool")
    img_msg = msgs[i_tool + 1]
    assert img_msg["role"] == "user" and "_tool_images" not in img_msg
    parts = img_msg["content"]
    assert parts[0]["type"] == "text" and "Kitchen (Cam_Kitchen)" in parts[0]["text"]
    assert parts[1]["type"] == "image_url"
    b64 = parts[1]["image_url"]["url"]
    assert b64.startswith("data:image/jpeg;base64,")
    payload = b64.split(",", 1)[1]
    # niente immagine in cronologia, nei tempi, nei log
    sess = orchestrator.SESSIONS[d["session_id"]]
    hist = json.dumps(sess.history)
    assert "data:image" not in hist and "image_url" not in hist
    assert "data:image" not in json.dumps(d["timings"])
    assert d["timings"]["tool_images"][0]["bytes"] > 0
    assert payload[:40] not in caplog.text and "data:image" not in caplog.text
    # turno successivo: l'immagine non viene rimandata
    fake.llm_reply("Prego.")
    client.post("/v1/assist", json={"text": "grazie", "session_id": d["session_id"]}, headers=h)
    assert "image_url" not in json.dumps(fake.llm_requests[-1]["messages"])


def test_no_disk_writes(fake, monkeypatch):
    import builtins
    _mock(fake)
    real_open = builtins.open
    writes = []

    def spy(file, mode="r", *a, **k):
        if any(c in mode for c in "wax+"):
            writes.append(file)
        return real_open(file, mode, *a, **k)

    monkeypatch.setattr(builtins, "open", spy)
    out, ctx = run({"question": "c'è qualcuno?"})
    assert ctx.images and writes == []
