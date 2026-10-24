"""camera_look: guarda le telecamere di casa (Home Assistant) e risponde a una
domanda sull'immagine ("dove sono i cani?"). Autorizzato dal proprietario il 07/10.

Come funziona:
- snapshot via HA `GET /api/camera_proxy/<entity_id>` (token HA delle
  impostazioni), ridotto a ~896 px JPEG da `vision.from_bytes`;
- le immagini NON tornano come testo dello strumento: vanno in
  `ctx.images`, e l'orchestratore le aggiunge al turno come contenuto
  multimodale subito dopo i risultati degli strumenti (stesso turno, stesso
  modello con mmproj). In cronologia restano solo come testo;
- telecamera in modalita' privacy -> non si scarica nulla e lo si dice;
  immagine nera/uniforme -> lo si dice, invece di lasciar indovinare il
  modello;
- mai su disco, mai nei log: nei log solo telecamera, byte, ms;
- il segretario non lo riceve mai (non e' nei suoi strumenti) e, se per
  errore lo chiamasse, lo handler rifiuta comunque;
- credenziali di CHI AGISCE (SPEC §31.3): il token Home Assistant del suo
  modulo collegato, quindi vede solo le telecamere che il suo utente HA puo'
  vedere; senza connettore -> "collega il tuo account", nulla viene scaricato.
  Il token globale (`HA_TOKEN`) vale solo per l'utente primario e, con quello,
  resta la regola di #119: solo proprietari e il gruppo della coppia.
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
# Sotto queste soglie (luminanza media e deviazione su 0-255) l'immagine e'
# nera o uniforme: privacy, obiettivo coperto o stream non partito.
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
    """L'immagine e' nera o di un colore solo? Senza Pillow non si sa: False."""
    if _PIL is None:
        return False
    try:
        im = _PIL.open(io.BytesIO(raw)).convert("L")
        im.thumbnail((64, 64))
        st = _Stat.Stat(im)
        mean, dev = st.mean[0], st.stddev[0]
    except Exception:  # noqa: BLE001 — se non si decodifica ci pensa from_bytes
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
        return "camera_look: non disponibile in questa conversazione."
    try:
        c = await ha_creds(ctx)
        if not c.own and not _visible(ctx.principal):
            report(err="role.denied")
            return "camera_look: non disponibile in questa conversazione."
        return await _look(ctx, c, args)
    except NotLinked as e:
        report(err="home.not_linked")
        return str(e)


async def _look(ctx: ToolContext, c: HaCreds, args: Dict[str, Any]) -> str:
    question = (args.get("question") or "").strip()[:300] or "Che cosa si vede?"
    report(source="home-assistant:camera")
    states = await _states(c)
    areas = await _areas(c)
    cams = camera_status(states)
    if not cams:
        report(results=0)
        return "Nessuna telecamera in Home Assistant."
    chosen = _pick(cams, args.get("camera") or "", areas)
    if not chosen:
        return ("Nessuna telecamera corrisponde a '" + str(args.get("camera")) + "'. Disponibili: "
                + ", ".join(_label(c, areas) for c, _ in cams) + ".")
    chosen = chosen[:MAX_CAMERAS]

    lines: List[str] = []
    to_fetch = []
    for cam, priv in chosen:
        lab = _label(cam, areas)
        if priv is not None and priv.get("state") == "on":
            lines.append(f"- {lab}: la telecamera è in modalità privacy, nessuna immagine.")
        elif cam.get("state") in ("unavailable", "unknown"):
            lines.append(f"- {lab}: telecamera non disponibile, nessuna immagine.")
        else:
            to_fetch.append((cam, lab))
    got = await asyncio.gather(*(_snapshot(c, cam["entity_id"]) for cam, _ in to_fetch))
    images: List[Tuple[str, vision.TurnImage]] = []
    for (cam, lab), (raw, why) in zip(to_fetch, got):
        t0 = time.perf_counter()
        if raw is None:
            lines.append(f"- {lab}: {why}, nessuna immagine.")
            continue
        if _blank(raw):
            lines.append(f"- {lab}: immagine nera o vuota (privacy, obiettivo coperto o buio): "
                         "non si vede nulla.")
            continue
        try:
            img = vision.from_bytes(raw, None, "camera", t0)
        except ApiError as e:
            lines.append(f"- {lab}: immagine non valida ({e.code}), nessuna immagine.")
            continue
        img.source = "ha_camera"
        log.info("camera_look: %s %d byte %.0f ms", cam["entity_id"], img.nbytes, img.ms)
        images.append((lab, img))
        lines.append(f"- {lab}: immagine {len(images)} allegata.")
    report(results=len(images))
    ctx.images.extend(images)
    head = f"Telecamere guardate per «{question}»:\n" + "\n".join(lines)
    if images:
        return head + ("\nLe immagini sono nel messaggio seguente. Rispondi guardando SOLO quelle; "
                       "per le telecamere senza immagine dillo esplicitamente, non indovinare.")
    return head + "\nNessuna immagine disponibile: dillo all'utente, non indovinare cosa c'è."


register(ServerTool(
    "camera_look",
    "Guarda le telecamere di casa adesso e risponde a una domanda su ciò che si vede "
    "(es. 'dove sono i cani?'). camera: stanza o nome (vuoto = tutte, max 4). "
    "Se una telecamera è in modalità privacy lo dice, non indovina.",
    {"type": "object", "properties": {
        "camera": {"type": "string", "description": "stanza o nome della telecamera; vuoto = tutte"},
        "question": {"type": "string", "description": "cosa cercare nell'immagine"}},
     "required": ["question"]},
    _camera_look, timeout_s=20.0, source="home-assistant", allow=_offered, feature="home"))
