"""camera_look: watches home cameras (Home Assistant) and answers a
question about the image ("where are the dogs?"). Authorized by owner on 07/10.

How it works:
- snapshot via HA `GET /api/camera_proxy/<entity_id>` (HA token from
  settings), reduced to ~896 px JPEG by `vision.from_bytes`;
- images do NOT return as tool text: go in
  `ctx.images`, and orchestrator adds them to turn as multimodal content
  right after tool results (same turn, same model with mmproj). In history
  they remain only as text;
- camera in privacy mode -> download nothing and say so;
  black/uniform image -> say so, instead of letting the model guess;
- never on disk, never in logs: in logs only camera, bytes, ms;
- secretary never gets it (not in their tools) and if they call it by
  mistake, handler refuses anyway;
- credentials of WHO ACTS (SPEC §31.3): the Home Assistant token of their
  connected module, so they see only cameras their HA user can see;
  without connector -> "link your account", nothing is downloaded.
  The global token (`HA_TOKEN`) is only for the primary user and with that,
  rule #119 still applies: owners and the couple's group only.
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import http, vision
from ..errors import ApiError
from . import ServerTool, ToolContext, register, report
from .home import (HaCreds, NotLinked, _areas, _h, _hay, _name, _score, _states, _tokens,
                   camera_status, full_home, ha_creds)

log = logging.getLogger("brain-assist.camera")

MAX_CAMERAS = 4
# Below these thresholds (average luminance and deviation on 0-255) the image is
# black or uniform: privacy, lens covered or stream not started.
DARK_MEAN = 12.0
FLAT_STDDEV = 4.0

try:
    from PIL import Image as _PIL, ImageStat as _Stat
except Exception:  # noqa: BLE001
    _PIL = _Stat = None


def _label(cam: dict, areas: Dict[str, str]) -> str:
    room = areas.get(cam["entity_id"])
    name = re.sub(r"\s*(HD|SD) Stream.*$", "", _name(cam)).strip() or cam["entity_id"]
    return f"{room} ({name})" if room and room.lower() != name.lower() else name


def _blank(raw: bytes) -> bool:
    """Is the image black or a single color? Without Pillow we don't know: False."""
    if _PIL is None:
        return False
    try:
        im = _PIL.open(io.BytesIO(raw)).convert("L")
        im.thumbnail((64, 64))
        st = _Stat.Stat(im)
        mean, dev = st.mean[0], st.stddev[0]
    except Exception:  # noqa: BLE001 — if it doesn't decode, from_bytes will handle it
        return False
    return dev < FLAT_STDDEV or (mean < DARK_MEAN and dev < FLAT_STDDEV * 2)


async def _snapshot(c: HaCreds, eid: str) -> Tuple[Optional[bytes], str]:
    try:
        r = await http.client().get(f"{c.url}/api/camera_proxy/{eid}",
                                    headers=_h(c), timeout=8)
    except Exception as e:  # noqa: BLE001
        return None, f"non raggiungibile ({type(e).__name__})"
    if r.status_code >= 400:
        return None, f"non disponibile (HTTP {r.status_code})"
    return r.content, ""


def _pick(cams: List[Tuple[dict, Optional[dict]]], query: str,
          areas: Dict[str, str]) -> List[Tuple[dict, Optional[dict]]]:
    q = (query or "").strip()
    if not q:
        return cams
    exact = [(c, p) for c, p in cams if c["entity_id"] == q]
    if exact:
        return exact
    toks = [t for t in _tokens(q) if not re.match(r"^(?:telecamer|videocamer|cam$)", t)]
    if not toks:
        return cams
    scored = [(_score(toks, _hay(c, areas.get(c["entity_id"], ""))), c, p) for c, p in cams]
    best = max((s for s, _, _ in scored), default=0)
    return [(c, p) for s, c, p in scored if s and s == best]


def _visible(p) -> bool:
    """With the GLOBAL Home Assistant token (primary user's fallback, SPEC
    §31.3): owners (HOME_OWNERS), `all` tokens, and a shared group's own
    principal (the couple's WhatsApp group: both members read the answer).
    Not another person, nor a shared conversation started by one (finding 25).
    With a person's own token Home Assistant decides which cameras they see."""
    if p is None:
        return False
    if full_home(p):
        return True
    from .. import brain
    users = brain._REG.get("users") or {}
    return not p.speaker and (users.get(p.user_id) or {}).get("kind") == "shared"


def _denied_role(ctx: ToolContext) -> bool:
    p = ctx.principal
    if (ctx.channel or {}).get("role") == "secretary":
        return True
    return p is None or (not p.unrestricted and not p.scopes)


def _offered(p) -> bool:
    """Offered to every profile: whether a camera is visible is decided by the
    person's own Home Assistant account (or by `_visible` with the global token)."""
    return p is not None


async def _camera_look(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if _denied_role(ctx):
        report(err="role.denied")
        return "camera_look: not available in this conversation."
    try:
        c = await ha_creds(ctx)
        if not c.own and not _visible(ctx.principal):
            report(err="role.denied")
            return "camera_look: not available in this conversation."
        return await _look(ctx, c, args)
    except NotLinked as e:
        report(err="home.not_linked")
        return str(e)


async def _look(ctx: ToolContext, c: HaCreds, args: Dict[str, Any]) -> str:
    question = (args.get("question") or "").strip()[:300] or "What is visible?"
    report(source="home-assistant:camera")
    states = await _states(c)
    areas = await _areas(c)
    cams = camera_status(states)
    if not cams:
        report(results=0)
        return "No cameras in Home Assistant."
    chosen = _pick(cams, args.get("camera") or "", areas)
    if not chosen:
        return ("No camera matches '" + str(args.get("camera")) + "'. Available: "
                + ", ".join(_label(c, areas) for c, _ in cams) + ".")
    chosen = chosen[:MAX_CAMERAS]

    lines: List[str] = []
    to_fetch = []
    for cam, priv in chosen:
        lab = _label(cam, areas)
        if priv is not None and priv.get("state") == "on":
            lines.append(f"- {lab}: camera is in privacy mode, no image.")
        elif cam.get("state") in ("unavailable", "unknown"):
            lines.append(f"- {lab}: camera unavailable, no image.")
        else:
            to_fetch.append((cam, lab))
    got = await asyncio.gather(*(_snapshot(c, cam["entity_id"]) for cam, _ in to_fetch))
    images: List[Tuple[str, vision.TurnImage]] = []
    for (cam, lab), (raw, why) in zip(to_fetch, got):
        t0 = time.perf_counter()
        if raw is None:
            lines.append(f"- {lab}: {why}, no image.")
            continue
        if _blank(raw):
            lines.append(f"- {lab}: black or empty image (privacy, lens covered or dark): "
                         "nothing visible.")
            continue
        try:
            img = vision.from_bytes(raw, None, "camera", t0)
        except ApiError as e:
            lines.append(f"- {lab}: invalid image ({e.code}), no image.")
            continue
        img.source = "ha_camera"
        log.info("camera_look: %s %d byte %.0f ms", cam["entity_id"], img.nbytes, img.ms)
        images.append((lab, img))
        lines.append(f"- {lab}: image {len(images)} attached.")
    report(results=len(images))
    ctx.images.extend(images)
    head = f"Cameras watched for «{question}»:\n" + "\n".join(lines)
    if images:
        return head + ("\nThe images are in the next message. Answer looking ONLY at those; "
                       "for cameras without image say so explicitly, don't guess.")
    return head + "\nNo images available: tell the user, don't guess what's there."


register(ServerTool(
    "camera_look",
    "Watch home cameras now and answer a question about what's visible (e.g. 'where are the dogs?'). camera: room or name (empty = all, max 4). If a camera is in privacy mode it says so, doesn't guess.",
    {"type": "object", "properties": {
        "camera": {"type": "string", "description": "room or name of camera; empty = all"},
        "question": {"type": "string", "description": "what to look for in the image"}},
     "required": ["question"]},
    _camera_look, timeout_s=20.0, source="home-assistant", allow=_offered, feature="home",
    ability="home cameras"))
