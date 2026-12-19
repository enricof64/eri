# SPDX-License-Identifier: MPL-2.0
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
- `watch_seconds` (incident 2026-11-12): "sono tranquilli i cani?" got
  "non li vedo" from ONE snapshot of the bedroom camera; ~80s later, after
  the owner insisted, a second one-shot snapshot clearly showed both dogs.
  Same camera, different bytes both times (fresh fetch, not a stale frame) —
  the dogs had simply moved into frame between the two instants. Instead of
  one instant, the model can ask for a short BURST of sequential frames of
  the SAME camera spread over a few seconds and reason across all of them.
  Opt-in and scoped to ONE camera on purpose: a multi-camera sweep ("guarda
  tutte le telecamere") must not multiply frames x cameras x vision cost.
- Shallow default look (incident 2026-11-12 bis, same night, different bug):
  a plain "Dove sono i cani e cosa stanno facendo?" got "non li vedo" on a
  bedroom snapshot pulled server-side and inspected directly afterwards —
  both dogs plainly visible, not camouflaged or out of frame (so NOT the
  `watch_seconds` case above: nothing had moved, the delivered frame already
  showed them). Seconds later, a more insistent follow-up on a near-identical
  scene ("Guarda meglio, c'è un cane sul letto? E uno nel corridoio?") got a
  correct, DETAILED answer (exact postures) — specific enough that it isn't
  the model merely agreeing with a leading question, it genuinely looked
  harder. Two causes, both fixed here: (1) the instruction text never asked
  for a careful, whole-frame pass before giving up, only "don't guess" about
  MISSING images — tightened in `_look()`'s returned text below; (2) that
  instruction, and the question itself, lived in the `tool`-role message,
  textually separate from the pixels (llama.cpp puts images only in `user`
  messages — see `_tool_images_message` in orchestrator.py), while the
  images' own caption was just a bare list of camera labels with no
  question at all. A human follow-up lands right next to the pixels, in the
  very next message; the model's own first pass didn't get that advantage.
  `ctx.image_hint` (`ToolContext`, tools/__init__.py) closes that gap: it
  rides along in the SAME message as the images, not just the tool result
  before them.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import http, vision
from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, register, report
from .home import (HaCreds, NotLinked, _areas, _h, _hay, _name, _score, _states, _tokens,
                   camera_status, full_home, ha_creds)

log = logging.getLogger("brain-assist.camera")

# Incident 2026-11-12 bis (see module docstring): the old text only told the
# model not to GUESS about cameras it had no image for; it never told it to
# look hard at the ones it DID get before giving up. Scoped on purpose to
# images that exist — it must not touch the "no image, say so" honesty rule
# above it — and anchored to the question itself rather than a generic
# "always look carefully", so it doesn't just make every answer more verbose.
# Ends with an explicit honest exit: a push to look harder can as easily turn
# a false "non li vedo" into a false "c'è un cane" if it has no off-ramp.
CAREFUL_LOOK_HINT = (
    "For the camera(s) that DO have an image: before concluding that what the "
    "question asks about isn't there, scan the WHOLE frame — not just the "
    "center or the most obvious area. Small, partly visible or off-to-the-side "
    "subjects (an animal near an edge, in a doorway, half under a blanket) are "
    "easy to miss at a glance, so take that deliberate second look now, in "
    "this same answer. If it still isn't visible after that, say so plainly "
    "— describe only what you actually see."
)

MAX_CAMERAS = 4
# Below these thresholds (average luminance and deviation on 0-255) the image is
# black or uniform: privacy, lens covered or stream not started.
DARK_MEAN = 12.0
FLAT_STDDEV = 4.0

# Tool-level timeout (passed to `register` below): bumped from the old 20s to
# give a `watch_seconds` burst (up to BURST_WINDOW_MAX_S, default 10s of real
# sleeping between frames) room to finish inside the budget `orchestrator.py`
# enforces with `asyncio.wait_for`. A plain look (no burst) still finishes in
# a fraction of a second, so raising the ceiling only helps the slow case.
TIMEOUT_S = 25.0
# Safety margin subtracted from the remaining time when sizing a burst's own
# budget (see `_burst_snapshots`): leaves room for the vision processing and
# response building that happens after the last frame is fetched.
BURST_SAFETY_MARGIN_S = 3.0

# `asyncio.sleep` through a module-level name so tests can monkeypatch just
# the spacing between burst frames without touching the real event loop.
_sleep = asyncio.sleep


def _burst_frames() -> int:
    """How many sequential frames a burst takes. Env-tunable like the other
    per-tool knobs in this package (`kiwix.py` KIWIX_TIMEOUT_S, `python_tool.py`
    PYTHON_TOOL_TIMEOUT_S): CAMERA_BURST_FRAMES. Read at call time (not cached
    at import) so tests can change it per-case. Capped at MAX_CAMERAS: that's
    the most images this file has ever put in one multi-image vision call."""
    try:
        n = int(float(os.getenv("CAMERA_BURST_FRAMES", "4") or 4))
    except (TypeError, ValueError):
        n = 4
    return max(2, min(MAX_CAMERAS, n))


def _burst_window_bounds() -> Tuple[float, float]:
    """(min, max) seconds a requested `watch_seconds` gets clamped into.
    CAMERA_BURST_WINDOW_MIN_S / CAMERA_BURST_WINDOW_MAX_S, default 3-10s —
    the range the owner asked for ("5/10 secondi")."""
    try:
        lo = float(os.getenv("CAMERA_BURST_WINDOW_MIN_S", "3") or 3)
    except (TypeError, ValueError):
        lo = 3.0
    try:
        hi = float(os.getenv("CAMERA_BURST_WINDOW_MAX_S", "10") or 10)
    except (TypeError, ValueError):
        hi = 10.0
    lo = max(1.0, lo)
    return lo, max(lo, hi)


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


def _burst_request(raw: Any, n_to_fetch: int) -> Tuple[Optional[float], Optional[str]]:
    """Decides whether `watch_seconds` turns into a burst. Burst only when
    EXACTLY ONE camera needs fetching (after privacy/unavailable filtering):
    that's what keeps a multi-camera sweep from multiplying BURST_FRAMES per
    camera. Returns (window seconds or None, a note for the reply if the
    request was present but ignored)."""
    if raw in (None, "", 0, "0", 0.0):
        return None, None
    try:
        requested = float(raw)
    except (TypeError, ValueError):
        return None, None
    if requested <= 0 or n_to_fetch == 0:
        return None, None
    if n_to_fetch > 1:
        return None, ("(watch_seconds ignored: it watches one camera at a time — set camera= "
                      "to pick which one; took a single snapshot of each instead.)")
    lo, hi = _burst_window_bounds()
    return max(lo, min(requested, hi)), None


async def _burst_snapshots(c: HaCreds, eid: str, window_s: float, budget_s: float
                           ) -> List[Tuple[Optional[bytes], str, float]]:
    """Sequential (never gathered) snapshots of the SAME camera spread over
    `window_s`: the real-time spacing between captures is the whole point
    (incident 2026-11-12 — a single instant missed the dogs, who had simply
    moved into frame by the time of a second one-shot look ~80s later).
    camera_proxy itself is cheap (measured ~30-40ms), so the cost here is the
    deliberate waiting, not the HTTP calls.

    Fails soft: stops at the first frame that doesn't come back (no point
    sleeping through more retries against a camera that's already down), and
    never sleeps past `budget_s` — the time left before the tool's own
    timeout would fire and discard every frame gathered so far."""
    frames = _burst_frames()
    spacing = window_s / (frames - 1) if frames > 1 else 0.0
    deadline = time.monotonic() + max(0.0, budget_s)
    out: List[Tuple[Optional[bytes], str, float]] = []
    for i in range(frames):
        if i:
            if time.monotonic() + spacing > deadline:
                break
            await _sleep(spacing)
        raw, why = await _snapshot(c, eid)
        out.append((raw, why, i * spacing))
        if raw is None:
            break
    return out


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
    t_start = time.monotonic()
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

    burst_s, burst_note = _burst_request(args.get("watch_seconds"), len(to_fetch))

    images: List[Tuple[str, vision.TurnImage]] = []
    burst_lab: Optional[str] = None
    if burst_s is not None:
        cam, lab = to_fetch[0]
        burst_lab = lab
        budget_s = TIMEOUT_S - (time.monotonic() - t_start) - BURST_SAFETY_MARGIN_S
        frames = await _burst_snapshots(c, cam["entity_id"], burst_s, budget_s)
        n_ok = 0
        last_why = "no image"
        for raw, why, offset in frames:
            t0 = time.perf_counter()
            if raw is None:
                last_why = why
                continue
            if _blank(raw):
                last_why = "black or empty image"
                continue
            try:
                img = vision.from_bytes(raw, None, "camera", t0)
            except ApiError as e:
                last_why = f"invalid image ({e.code})"
                continue
            img.source = "ha_camera"
            log.info("camera_look: %s burst t+%.1fs %d byte %.0f ms",
                      cam["entity_id"], offset, img.nbytes, img.ms)
            images.append((f"{lab} t+{offset:.1f}s", img))
            n_ok += 1
        if n_ok == 0:
            lines.append(f"- {lab}: {last_why} in all {len(frames)} burst frames, no image.")
        else:
            extra = f" (last issue: {last_why})" if n_ok < len(frames) else ""
            lines.append(f"- {lab}: {n_ok}/{len(frames)} usable, sequential frames over "
                        f"~{burst_s:.0f}s attached{extra}.")
    else:
        got = await asyncio.gather(*(_snapshot(c, cam["entity_id"]) for cam, _ in to_fetch))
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
    body = "\n".join(lines)
    if burst_note:
        body += "\n" + burst_note
    head = f"Cameras watched for «{question}»:\n" + body
    if images:
        tail = ("\nThe images are in the next message. Answer looking ONLY at those; "
               "for cameras without image say so explicitly, don't guess. " + CAREFUL_LOOK_HINT)
        if burst_lab is not None:
            tail += (f" {burst_lab}'s images in that message are SEQUENTIAL FRAMES of that "
                    "SAME camera a few seconds apart (not different cameras): look across all "
                    "of them for movement or activity, and don't conclude something isn't there "
                    "just because a single one of the frames doesn't show it.")
        # Incident 2026-11-12 bis: the question above lives in THIS message
        # (tool-role, text only — llama.cpp takes images only in `user`
        # messages). `image_hint` rides along in the SAME message as the
        # actual pixels instead, which is what made the owner's own more
        # insistent follow-up work better than the model's first pass.
        # Appended, not overwritten (see the field's own doc comment): two
        # camera_look calls landing in the same step must not make one of
        # them lose its question from the caption next to its own images.
        new_hint = f"Answering «{question}»: {CAREFUL_LOOK_HINT}"
        ctx.image_hint = f"{ctx.image_hint} {new_hint}" if ctx.image_hint else new_hint
        return head + tail
    return head + "\nNo images available: tell the user, don't guess what's there."


register(ServerTool(
    "camera_look",
    "Watch home cameras now and answer a question about what's visible (e.g. 'where are the dogs?'). camera: room or name (empty = all, max 4). If a camera is in privacy mode it says so, doesn't guess. Add watch_seconds (e.g. 6) to watch ONE camera over a few seconds instead of a single instant, when the question is about movement/activity or something that might just be out of frame for a moment — only works when camera= picks exactly one camera.",
    {"type": "object", "properties": {
        "camera": {"type": "string", "description": "room or name of camera; empty = all"},
        "question": {"type": "string", "description": "what to look for in the image"},
        "watch_seconds": {"type": "number",
            "description": ("watch ONE camera for about this many seconds (3-10, clamped) "
                            "instead of a single instant, taking a few sequential frames "
                            "spread over that window instead of one. Use it for questions "
                            "about movement, activity, or whether something is there right "
                            "now that could momentarily be out of frame (e.g. a pet moving "
                            "around) — NOT for a plain one-shot check. Requires camera= to "
                            "name exactly one camera; ignored for a broad multi-camera look.")}},
     "required": ["question"]},
    _camera_look, timeout_s=TIMEOUT_S, source="home-assistant", allow=_offered, feature="home",
    ability="home cameras", idempotency="natural"))
