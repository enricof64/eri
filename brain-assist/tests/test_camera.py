# SPDX-License-Identifier: AGPL-3.0-only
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
from assist.tools import camera as camera_mod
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
    assert "Kitchen (Cam_Kitchen): image 1 attached" in out
    assert _proxied(fake) == ["camera.cam_kitchen_hd_stream_direct"]
    assert fake.calls[-1].headers["authorization"] == "Bearer hatok"
    (label, img), = ctx.images
    assert label == "Kitchen (Cam_Kitchen)"
    assert img.mime == "image/jpeg"
    if Image is not None:
        assert max(img.width, img.height) <= 896 and img.resized


def test_look_carefully_hint_present_for_normal_single_camera_look(fake):
    """Incident 2026-11-12 bis: a plain look must default to a careful,
    whole-frame pass, not just an open-ended 'don't guess'. Picks a phrase
    the burst addendum does NOT contain, so it can't be confused with that."""
    _mock(fake)
    out, ctx = run({"camera": "cucina", "question": "dove sono i cani?"})
    assert "scan the WHOLE frame" in out
    assert ctx.images  # there IS an image: the hint must be scoped to this case
    # rides along in the image message itself (not just the earlier tool text)
    assert ctx.image_hint is not None
    assert "dove sono i cani?" in ctx.image_hint
    assert "scan the WHOLE frame" in ctx.image_hint


def test_careful_hint_does_not_alter_missing_camera_honesty(fake):
    """Regression guard: strengthening the 'look harder' instruction must not
    touch the existing 'don't guess for cameras without an image' honesty
    rule, verbatim, exactly as it read before this change."""
    _mock(fake)
    out, ctx = run({"camera": "cucina", "question": "dove sono i cani?"})
    assert ("for cameras without image say so explicitly, don't guess. "
            in out)


def test_privacy_mode_said_explicitly_and_not_fetched(fake):
    _mock(fake)
    out, ctx = run({"camera": "camera da letto", "question": "c'è qualcuno?"})
    assert "Bedroom (Cam_Bedroom): camera is in privacy mode, no image." in out
    assert out.endswith("No images available: tell the user, don't guess what's there.")
    # no images at all here: the careful-look push must not leak into this
    # branch and invite guessing where none is warranted
    assert "scan the WHOLE frame" not in out
    assert ctx.images == [] and ctx.image_hint is None and _proxied(fake) == []


def test_careful_hint_present_alongside_missing_camera_note(fake):
    """Mixed case: one camera has an image, another doesn't (same call). Both
    the honesty line for the missing one and the careful-look push for the
    one that DID deliver an image must be present together."""
    _mock(fake)
    out, ctx = run({"question": "dove sono i cani?"})  # kitchen (image) + bedroom (privacy)
    assert "Bedroom (Cam_Bedroom): camera is in privacy mode, no image." in out
    assert "for cameras without image say so explicitly, don't guess. " in out
    assert "scan the WHOLE frame" in out
    assert any(lab.startswith("Kitchen") for lab, _ in ctx.images)


@needs_pil
def test_black_image_said_explicitly(fake):
    _mock(fake)
    out, ctx = run({"camera": "garage", "question": "c'è qualcuno?"})
    assert "Garage" in out and "black or empty image" in out
    assert ctx.images == []


def test_all_cameras_capped_at_four_without_doorbell(fake):
    _mock(fake)
    out, ctx = run({"question": "c'è qualcuno?"})
    assert "Doorbell" not in out and "doorbell" not in " ".join(_proxied(fake))
    assert out.count("\n- ") == 4                               # tetto: 4 telecamere
    assert "privacy mode" in out
    if Image is not None:
        assert "black or empty image" in out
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
        assert "not available" in out and ctx.images == []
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
    assert all("not available" in t for t in tool_out)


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
    # incident 2026-11-12 bis: the question (and the careful-look push) must
    # ride in THIS message, right next to the actual pixels — not only in an
    # earlier, separate tool-role text message the model may weight less.
    assert "c'è qualcuno?" in parts[0]["text"]
    assert "scan the WHOLE frame" in parts[0]["text"]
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


@pytest.fixture
def no_sleep(monkeypatch):
    """Burst frames are spaced with real `asyncio.sleep` in production; tests
    stub `camera._sleep` so a 6-10s window doesn't actually make the suite
    wait, and record the spacing the handler asked for."""
    sleeps = []

    async def recorder(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(camera_mod, "_sleep", recorder)
    return sleeps


def _counting_route(responses):
    """Returns a route callable that replays `responses` in order (an HTTP
    `Response`-shaped tuple or exception-raising callable), one per call,
    sticking to the last entry once exhausted."""
    calls = {"n": 0}

    def run(req):
        i = min(calls["n"], len(responses) - 1)
        calls["n"] += 1
        resp = responses[i]
        return resp(req) if callable(resp) else resp

    return run


def test_burst_takes_sequential_frames_of_one_camera(fake, no_sleep):
    _mock(fake)
    out, ctx = run({"camera": "cucina", "question": "ci sono i cani?", "watch_seconds": 6})
    kitchen_calls = [c for c in _proxied(fake) if c == "camera.cam_kitchen_hd_stream_direct"]
    frames = camera_mod._burst_frames()                      # 4 by default
    assert len(kitchen_calls) == frames
    spacing = 6 / (frames - 1)
    assert no_sleep == [spacing] * (frames - 1)              # real-time spacing, not gathered
    assert len(ctx.images) == frames
    labels = [lab for lab, _ in ctx.images]
    assert labels == [f"Kitchen (Cam_Kitchen) t+{i * spacing:.1f}s" for i in range(frames)]
    assert f"{frames}/{frames} usable, sequential frames over ~6s attached." in out
    assert "SEQUENTIAL FRAMES of that SAME camera" in out


def test_watch_seconds_ignored_for_multi_camera_sweep(fake, no_sleep):
    _mock(fake)
    out, ctx = run({"question": "c'è qualcuno?", "watch_seconds": 6})
    assert no_sleep == []                                     # no burst spacing at all
    # exactly one proxy call per camera that needed fetching (kitchen, garage, hallway):
    # watch_seconds must not multiply BURST_FRAMES across a multi-camera look
    assert len(_proxied(fake)) == 3
    assert "watch_seconds ignored" in out
    if Image is not None:
        assert len(ctx.images) == 2                          # same as the no-burst baseline


def test_watch_seconds_clamped_to_configured_max(fake, no_sleep):
    _mock(fake)
    run({"camera": "cucina", "question": "x", "watch_seconds": 9999})
    frames = camera_mod._burst_frames()
    _, hi = camera_mod._burst_window_bounds()
    assert no_sleep == [hi / (frames - 1)] * (frames - 1)


def test_burst_stops_at_first_unreachable_frame(fake, no_sleep):
    _mock(fake)
    fake.routes["GET ha/api/camera_proxy/camera.cam_kitchen_hd_stream_direct"] = _counting_route(
        [lambda req: httpx.Response(200, content=_jpeg(), headers={"content-type": "image/jpeg"}),
         lambda req: httpx.Response(500)])
    out, ctx = run({"camera": "cucina", "question": "x", "watch_seconds": 6})
    kitchen_calls = [c for c in _proxied(fake) if c == "camera.cam_kitchen_hd_stream_direct"]
    assert len(kitchen_calls) == 2                            # stopped, didn't retry a dead camera
    assert no_sleep == [6 / (camera_mod._burst_frames() - 1)]   # slept once, before the 2nd try
    assert len(ctx.images) == 1
    assert "1/2 usable" in out and "last issue: non disponibile (HTTP 500)" in out


@needs_pil
def test_burst_skips_blank_frame_but_keeps_going(fake, no_sleep):
    _mock(fake)
    fake.routes["GET ha/api/camera_proxy/camera.cam_kitchen_hd_stream_direct"] = _counting_route(
        [lambda req: httpx.Response(200, content=_jpeg(), headers={"content-type": "image/jpeg"}),
         lambda req: httpx.Response(200, content=_jpeg(black=True), headers={"content-type": "image/jpeg"}),
         lambda req: httpx.Response(200, content=_jpeg(), headers={"content-type": "image/jpeg"}),
         lambda req: httpx.Response(200, content=_jpeg(), headers={"content-type": "image/jpeg"})])
    out, ctx = run({"camera": "cucina", "question": "x", "watch_seconds": 6})
    frames = camera_mod._burst_frames()
    kitchen_calls = [c for c in _proxied(fake) if c == "camera.cam_kitchen_hd_stream_direct"]
    assert len(kitchen_calls) == frames                       # a blank frame doesn't stop the burst
    assert len(ctx.images) == frames - 1                      # just the blank one is dropped
    assert f"{frames - 1}/{frames} usable" in out and "last issue: black or empty image" in out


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
