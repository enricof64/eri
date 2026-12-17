# SPDX-License-Identifier: MPL-2.0
"""ERI Health — OpenAPI tool server: wearables, labs, medicines, knowledge, triage.

ERI Chat connects it as an OpenAPI tool server (agent-only): every operation
becomes a tool `oapi__health__<operationId>` offered only to «ERI Health».
Same conventions as chef-agent and finance-agent:
- GET = reading, arithmetic or knowledge: runs at once. POST = a write into
  the caller's own encrypted health records, in ONE call. The confirmation is
  brain-assist's approval card (the owner sees the frozen arguments and says
  yes on the phone): these operations are plain POSTs, never named or described
  like a «preview», so they always ask unless the owner trusts them — which for
  health data they should not. There is no confirmation code: a code returned
  to the model could be read and replayed by the same model in the same turn.
- Answers are compact Italian text with markdown tables, never raw JSON.

Who acts: the person talking to ERI (identity.py, broker identity). Their
wearable data comes from THEIR «wearables» connector (Open Wearables) and,
for WHOOP recovery/strain, from THEIR noop_sync database mapped by the
operator (noop.py). Their labs, medicines and health card live in a
per-person encrypted file (store.py). Nobody can read anybody else's: there is
no parameter naming a person anywhere in this API.

Privacy: no access log (uvicorn --no-access-log: symptoms travel in query
strings), no personal data in our own logs, nothing personal in the knowledge
base. What leaves this service goes only to the caller's ERI turn.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, timedelta
from typing import Any, AsyncIterator, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from . import identity, interazioni, labs, metrics, noop, sapere, store, triage
from .identity import Caller
from .wearables import OpenWearables, WearablesError

log = logging.getLogger("health-agent")
MAX_CHARS = 3800

app = FastAPI(title="ERI Health", version="1.0.0",
              description="ERI's health assistant: wearable data, blood tests, medicines and supplements, interactions, health manual, symptom triage.",
              docs_url=None, redoc_url=None)


def _tz() -> ZoneInfo:
    try:
        return ZoneInfo(os.environ.get("TZ") or "Europe/Paris")
    except Exception:  # noqa: BLE001
        return ZoneInfo("Europe/Paris")


def oggi() -> date:
    fixed = os.environ.get("HEALTH_TODAY", "").strip()       # tests / reproducible demos
    if fixed:
        return date.fromisoformat(fixed)
    return datetime.now(_tz()).date()


def _text(s: str) -> PlainTextResponse:
    s = (s or "").strip()
    if len(s) > MAX_CHARS:
        s = s[:MAX_CHARS - 60].rstrip() + "\n… (tagliato: chiedi un periodo o un esame alla volta)"
    return PlainTextResponse(s)


@app.exception_handler(WearablesError)
async def _ow_error(_: Request, e: WearablesError):
    status = e.status if 400 <= e.status < 600 else 502
    return JSONResponse({"detail": e.message}, status_code=status)


@app.exception_handler(store.StoreUnavailable)
async def _store_error(_: Request, e: store.StoreUnavailable):
    return JSONResponse({"detail": str(e)}, status_code=503)


from . import addon as _addon  # noqa: E402  the add-on manifest, /.well-known/eri-addon.json (SPEC «Add-on manifest»)
app.include_router(_addon.router)


@app.get("/health", include_in_schema=False)
async def health() -> Dict[str, str]:
    return {"ok": "yes"}


# ── dependencies ─────────────────────────────────────────────────────────────

async def persona(request: Request) -> Caller:
    """The caller (service key + broker identity): EVERY operation."""
    return identity.identify(request)


def archivio(who: Caller = Depends(persona)) -> store.UserStore:
    """The caller's OWN encrypted records (503 without the master key)."""
    return store.open_store(who.user)


def archivio_facoltativo(who: Caller = Depends(persona)) -> Optional[store.UserStore]:
    """The caller's store, or None without the master key (interactions and
    triage work without it)."""
    try:
        return store.open_store(who.user)
    except store.StoreUnavailable:
        return None


class Fonti:
    def __init__(self, user: str, ow: Optional[OpenWearables], has_noop: bool):
        self.user, self.ow, self.has_noop = user, ow, has_noop


def default_ow_factory(base: str, token: str, user_id: str) -> OpenWearables:
    return OpenWearables(base, token, user_id)


async def indossabili(request: Request, who: Caller = Depends(persona)) -> AsyncIterator[Fonti]:
    """The caller's wearable sources: their Open Wearables (connector) and/or
    their noop_sync database (operator map). 401 when they have neither."""
    cfg = who.wearables()
    ow = None
    if cfg is not None:
        if cfg["url"] not in identity.allowed_wearables():
            raise HTTPException(400, "l'URL Open Wearables del connettore non è fra quelli autorizzati sul server "
                                     "(WEARABLES_URL / WEARABLES_ALLOWED_URLS)")
        factory: Callable[[str, str, str], OpenWearables] = (getattr(request.app.state, "ow_factory", None)
                                                            or default_ow_factory)
        ow = factory(cfg["url"], cfg["token"], cfg["user_id"])
    has_noop = noop.db_for(who.user) is not None
    if ow is None and not has_noop:
        raise HTTPException(401, f"nessun dato dai dispositivi indossabili per {who.user}: collega Open Wearables "
                                 "in Impostazioni → Moduli collegati → Open Wearables (URL, API key, ID utente)")
    try:
        yield Fonti(who.user, ow, has_noop)
    finally:
        if ow is not None:
            await ow.aclose()


# ── wearables ────────────────────────────────────────────────────────────────

async def _days(f: Fonti, start: date, end: date, workouts: bool = False):
    s, e = start.isoformat(), (end + timedelta(days=1)).isoformat()
    sleep = recovery = activity = scores = wk = []
    if f.ow is not None:
        sleep = await f.ow.summaries("sleep", s, e)
        recovery = await f.ow.summaries("recovery", s, e)
        activity = await f.ow.summaries("activity", s, e)
        scores = (await f.ow.scores("recovery", s, e)) + (await f.ow.scores("strain", s, e))
        if workouts:
            wk = await f.ow.workouts(s, e)
    nd = noop.daily(f.user, start.isoformat(), end.isoformat()) if f.has_noop else {}
    return metrics.merge(sleep, recovery, activity, scores, nd), wk


W = dict(dependencies=[Depends(persona)], response_class=PlainTextResponse)


@app.get("/salute/stato", operation_id="stato_salute", **W,
         summary="Health status from wearables (WHOOP/NOOP via Open Wearables): sleep, HRV, resting HR, recovery, strain, SpO₂, breathing, steps, workouts in the period, compared with YOUR own norm of the previous 28 days, with the anomalous days")
async def stato_salute(giorni: int = Query(7, ge=1, le=30, description="last N days (today included)"),
                       f: Fonti = Depends(indossabili)):
    today = oggi()
    start, _, bs, _ = metrics.period(today, giorni)
    days, wk = await _days(f, date.fromisoformat(bs), today, workouts=True)
    return _text(metrics.report(days, today, giorni, wk))


@app.get("/salute/andamento", operation_id="andamento", **W,
         summary="Trend over time (weekly averages and direction) of one or more metrics: sleep, efficiency, deep, rem, hrv, fc (resting HR), recovery, strain, spo2, respiro (breathing), temperatura, passi (steps), calorie")
async def andamento(metriche: str = Query("", description="comma-separated, e.g. 'hrv, fc, sonno'; empty = the main ones"),
                    giorni: int = Query(90, ge=14, le=365), f: Fonti = Depends(indossabili)):
    today = oggi()
    ms = []
    for m in metriche.split(","):
        k = metrics.ALIASES.get(m.strip().lower(), m.strip().lower())
        if k in metrics.METRICS and k not in ms:
            ms.append(k)
    days, _ = await _days(f, today - timedelta(days=giorni - 1), today)
    return _text(metrics.trend_report(days, today, giorni, ms))


@app.get("/salute/allenamenti", operation_id="allenamenti", **W,
         summary="Workouts recorded by the wristband: type, duration, average/maximum HR, calories, distance")
async def allenamenti(giorni: int = Query(30, ge=1, le=180), f: Fonti = Depends(indossabili)):
    today = oggi()
    start = today - timedelta(days=giorni - 1)
    if f.ow is None:
        return _text("Gli allenamenti arrivano da Open Wearables: collega il connettore «wearables».")
    wk = await f.ow.workouts(start.isoformat(), (today + timedelta(days=1)).isoformat())
    return _text(metrics.workouts_report(wk, start.isoformat(), today.isoformat()))


# ── writes ───────────────────────────────────────────────────────────────────

def _gate(body: BaseModel) -> Optional[str]:
    """None: write. `conferma=false` is the legacy dry run of the old two-step
    prompts (a stale agent preset): nothing is saved, and the answer says to call
    again WITHOUT it. No code is ever issued (V3-H2)."""
    if getattr(body, "conferma", None) is False:
        return ("\nANTEPRIMA (conferma=false): NIENTE È STATO SALVATO. Per salvare richiama la stessa operazione "
                "con gli stessi dati, SENZA conferma: la conferma dell'utente è la richiesta di approvazione di ERI.")
    return None


# ── profile (health card) ────────────────────────────────────────────────────

PROFILO_ID = "profilo"


def _profilo(st: store.UserStore) -> Dict[str, Any]:
    return st.get("scheda", PROFILO_ID) or {"sesso": "", "anno_nascita": None, "allergie": [], "condizioni": [],
                                              "note": []}


class SchedaIn(BaseModel):
    campo: str = Field(..., description="allergie | condizioni | note | sesso | anno_nascita")
    azione: str = Field("aggiungi", description="aggiungi | rimuovi | imposta")
    valori: List[str] = Field(default_factory=list, description="e.g. ['penicillina'], ['M'], ['1990']")
    conferma: Optional[bool] = Field(None, description="legacy, leave it out; false = dry run, saves nothing")


P = dict(dependencies=[Depends(persona)], response_class=PlainTextResponse)


def _fmt_profilo(p: Dict[str, Any]) -> str:
    out = ["# Scheda salute"]
    if p.get("sesso"):
        out.append(f"Sesso (per gli intervalli di riferimento): {p['sesso']}")
    if p.get("anno_nascita"):
        out.append(f"Anno di nascita: {p['anno_nascita']} (≈ {oggi().year - int(p['anno_nascita'])} anni)")
    for k, lab in (("allergie", "Allergie/intolleranze"), ("condizioni", "Condizioni/diagnosi"), ("note", "Note")):
        out.append(f"{lab}: " + ("; ".join(p.get(k) or []) or "—"))
    return "\n".join(out)


@app.get("/scheda", operation_id="scheda_salute", **P,
         summary="The person's health card: sex and year of birth (for the reference ranges), allergies, known conditions, notes")
async def scheda_salute(st: store.UserStore = Depends(archivio)):
    return _text(_fmt_profilo(_profilo(st)))


@app.post("/scheda/aggiorna", operation_id="aggiorna_scheda_salute", **P,
          summary="Update the health card (only things said by the person). Saves at once: the user confirms on the ERI approval card")
async def aggiorna_scheda_salute(body: SchedaIn, who: Caller = Depends(persona),
                                 st: store.UserStore = Depends(archivio)):
    p = _profilo(st)
    campo, azione = body.campo.strip().lower(), body.azione.strip().lower()
    vals = [str(v).strip()[:120] for v in body.valori if str(v).strip()][:20]
    if campo in ("allergie", "condizioni", "note"):
        cur = list(p.get(campo) or [])
        if azione == "rimuovi":
            low = {v.lower() for v in vals}
            new = [x for x in cur if x.lower() not in low]
        elif azione == "imposta":
            new = vals
        else:
            new = cur + [v for v in vals if v.lower() not in {x.lower() for x in cur}]
        p[campo] = new
    elif campo == "sesso":
        s = (vals[0] if vals else "").upper()[:1]
        if s not in ("M", "F", ""):
            raise HTTPException(422, "sesso: M o F")
        p["sesso"] = s
    elif campo == "anno_nascita":
        try:
            y = int(vals[0]) if vals else None
        except ValueError:
            y = None
        if y is not None and not (1900 <= y <= oggi().year):
            raise HTTPException(422, "anno di nascita non valido")
        p["anno_nascita"] = y
    else:
        raise HTTPException(422, "campo: allergie | condizioni | note | sesso | anno_nascita")
    foot = _gate(body)
    if foot:
        return _text(_fmt_profilo(p) + "\n" + foot)
    st.put("scheda", PROFILO_ID, p)
    return _text("Scheda aggiornata.\n" + _fmt_profilo(p))


# ── labs ─────────────────────────────────────────────────────────────────────

class RisultatoIn(BaseModel):
    nome: str = Field(..., description="as written on the report, e.g. 'Colesterolo HDL', 'Ferritina', 'TSH'")
    valore: Any = Field(..., description="number (dot or comma) or text: '5,2', '<0,5', 'negativo'")
    unita: str = Field("", description="as on the report: mg/dL, mmol/L, g/L, µIU/mL, 10^9/L…")
    rif_min: Optional[Any] = Field(None, description="laboratory lower limit, if any")
    rif_max: Optional[Any] = Field(None, description="laboratory upper limit, if any")
    rif_testo: str = Field("", description="the range as written, e.g. '3,5 - 5,1' or '< 200'")
    nota: str = ""


class EsamiIn(BaseModel):
    data: str = Field(..., description="date of the sample YYYY-MM-DD")
    laboratorio: str = ""
    risultati: List[RisultatoIn] = Field(..., description="ALL the rows of the report, values copied exactly")
    conferma: Optional[bool] = Field(None, description="legacy, leave it out; false = dry run, saves nothing")


def _esami(st: store.UserStore) -> List[Dict[str, Any]]:
    rows = [dict(d, id=rid) for rid, d in st.list("esame")]
    rows.sort(key=lambda r: (r.get("data") or "", r.get("analita") or ""))
    return rows


@app.post("/esami/registra", operation_id="registra_esami", **P,
          summary="Save the results of a lab report (photo or PDF read by you) in the encrypted PERSONAL folder: analyte, value, unit, laboratory range, date, laboratory. Normalises the units and flags out-of-range values. Saves at once: the user confirms on the ERI approval card")
async def registra_esami(body: EsamiIn, who: Caller = Depends(persona), st: store.UserStore = Depends(archivio)):
    try:
        d = date.fromisoformat(body.data.strip()[:10])
    except ValueError:
        raise HTTPException(422, "data: YYYY-MM-DD (la data del prelievo sul referto)") from None
    if d > oggi():
        raise HTTPException(422, "la data del prelievo è nel futuro: ricontrollala sul referto")
    if not body.risultati or len(body.risultati) > 120:
        raise HTTPException(422, "da 1 a 120 risultati per referto")
    sesso = _profilo(st).get("sesso") or ""
    recs = [labs.normalizza(r.model_dump(), d.isoformat(), body.laboratorio.strip(), sesso) for r in body.risultati]
    existing = {(e["analita"], e["data"], e.get("valore_std"), e.get("testo")) for e in _esami(st)}
    dup = [r for r in recs if (r["analita"], r["data"], r.get("valore_std"), r.get("testo")) in existing]
    new = [r for r in recs if r not in dup]
    out = [f"# Referto del {d.isoformat()}" + (f" — {body.laboratorio.strip()}" if body.laboratorio.strip() else ""),
           "", "| Esame | Valore | Riferimento | Esito |", "|---|---|---|---|"]
    out += [labs.riga(r) for r in recs]
    fuori = [r for r in recs if r["flag"] in ("H", "L")]
    if fuori:
        out.append("\nFuori dall'intervallo: " + ", ".join(f"{labs.label(r['analita'])} {labs.FLAG_TXT[r['flag']]}"
                                                           for r in fuori))
    conv = [f"{r['nome']}: {r['conversione']}" for r in recs if r.get("conversione")]
    if conv:
        out.append("Unità: " + "; ".join(conv))
    unk = [r["nome"] for r in recs if not r["in_catalogo"]]
    if unk:
        out.append("Non in catalogo (salvati come scritti, senza intervalli indicativi): " + ", ".join(unk))
    if any(r.get("rif_indicativo") for r in recs):
        out.append("«indicativo» = il referto non riportava l'intervallo: uso un intervallo tipico per adulti.")
    if dup:
        out.append(f"Già presenti, non li salvo di nuovo: {len(dup)}.")
    foot = _gate(body)
    if foot:
        return _text("\n".join(out) + "\n" + foot)
    for r in new:
        st.add("esame", r)
    return _text(f"Salvati {len(new)} risultati del {d.isoformat()} nella tua cartella personale (cifrata).\n"
                 + "\n".join(out))


@app.get("/esami", operation_id="esami", **P,
         summary="History of the person's OWN tests: the latest value of each analyte with outcome and trend, or the full series of one analyte (e.g. ferritin, LDL, TSH, vitamin D), in uniform units")
async def esami(analita: str = Query("", description="name of the test; empty = overview of the latest values"),
                solo_fuori_norma: bool = Query(False), st: store.UserStore = Depends(archivio)):
    rows = _esami(st)
    if not rows:
        return _text("Nessun esame salvato. Mandami la foto o il PDF del referto e li registro.")
    if analita.strip():
        a = labs.trova(analita)
        key = a.key if a else "x:" + labs.fold(analita)[:40]
        serie = [r for r in rows if r["analita"] == key]
        if not serie and not a:
            f = labs.fold(analita)
            serie = [r for r in rows if f in labs.fold(r.get("nome") or "")]
        if not serie:
            return _text(f"Nessun risultato salvato per «{analita}».")
        out = [f"# {labs.label(serie[0]['analita'])}: {len(serie)} valori", "",
               "| Data | Valore | Riferimento | Esito | Laboratorio |", "|---|---|---|---|---|"]
        for r in serie:
            v = labs.riga(r).split("|")
            out.append(f"| {r['data']} |{v[2]}|{v[3]}|{v[4]}| {r.get('laboratorio') or '—'} |")
        t = labs.trend(serie)
        if t:
            out.append(f"\nTendenza: {t}")
        if a and a.nota:
            out.append(f"Nota: {a.nota}")
        return _text("\n".join(out))
    by: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        by.setdefault(r["analita"], []).append(r)
    last_date = max(r["data"] for r in rows)
    out = [f"# I tuoi esami: {len(by)} analiti, {len({r['data'] for r in rows})} prelievi, ultimo il {last_date}",
           "", "| Esame | Ultimo valore | Riferimento | Esito | Data | Tendenza |", "|---|---|---|---|---|---|"]
    groups: Dict[str, List[str]] = {}
    for k in by:
        a = labs.BY_KEY.get(k)
        groups.setdefault(a.gruppo if a else "altro", []).append(k)
    n = 0
    for g in sorted(groups):
        for k in sorted(groups[g], key=labs.label):
            serie = by[k]
            last = serie[-1]
            if solo_fuori_norma and last["flag"] not in ("H", "L"):
                continue
            v = labs.riga(last).split("|")
            out.append(f"|{v[1]}|{v[2]}|{v[3]}|{v[4]}| {last['data']} | {labs.trend(serie) or '—'} |")
            n += 1
    if solo_fuori_norma and n == 0:
        out.append("| (nessun valore fuori norma nell'ultimo dato di ogni esame) | | | | | |")
    out.append("\nPer la serie completa di un esame: esami(analita=…).")
    return _text("\n".join(out))


class EliminaIn(BaseModel):
    data: str = Field("", description="delete the whole report of this date YYYY-MM-DD")
    analita: str = Field("", description="with date: only this test")
    conferma: Optional[bool] = Field(None, description="legacy, leave it out; false = dry run, saves nothing")


@app.post("/esami/elimina", operation_id="elimina_esami", **P,
          summary="Delete results saved by mistake (a whole report by date, or one test of that date). Saves at once: the user confirms on the ERI approval card")
async def elimina_esami(body: EliminaIn, who: Caller = Depends(persona), st: store.UserStore = Depends(archivio)):
    if not body.data.strip():
        raise HTTPException(422, "serve la data del referto")
    rows = [r for r in _esami(st) if r["data"] == body.data.strip()[:10]]
    if body.analita.strip():
        a = labs.trova(body.analita)
        key = a.key if a else "x:" + labs.fold(body.analita)[:40]
        rows = [r for r in rows if r["analita"] == key]
    if not rows:
        return _text("Nessun risultato corrisponde: niente da eliminare.")
    desc = "\n".join(labs.riga(r) for r in rows)
    foot = _gate(body)
    if foot:
        return _text(f"Da eliminare ({len(rows)}):\n{desc}\n{foot}")
    n = st.delete("esame", [r["id"] for r in rows])
    return _text(f"Eliminati {n} risultati del {body.data.strip()[:10]}.")


# ── medicines and supplements ────────────────────────────────────────────────

class VoceFarmaco(BaseModel):
    nome: str = Field(..., description="as the person calls it, e.g. 'Eutirox 75', 'Magnesio bisglicinato'")
    tipo: str = Field("", description="farmaco (medicine) | integratore (supplement); empty = I infer it")
    dose: str = Field("", description="e.g. '75 mcg', '1 compressa da 1 g', '2000 UI'")
    frequenza: str = Field("", description="e.g. '1 al mattino a digiuno', '2 volte al giorno'")
    motivo: str = ""
    prescritto: bool = Field(False, description="true if prescribed by a doctor")
    dal: str = Field("", description="YYYY-MM-DD, empty = today")
    nota: str = ""


class FarmaciIn(BaseModel):
    azione: str = Field("aggiungi", description="aggiungi (add) | rimuovi (remove = stopped today)")
    voci: List[VoceFarmaco]
    conferma: Optional[bool] = Field(None, description="legacy, leave it out; false = dry run, saves nothing")


def _farmaci(st: store.UserStore, tutti: bool = False) -> List[Dict[str, Any]]:
    rows = [dict(d, id=rid) for rid, d in st.list("farmaco")]
    return [r for r in rows if tutti or r.get("attivo", True)]


def _fmt_farmaco(r: Dict[str, Any]) -> str:
    bits = [f"**{r['nome']}**"]
    if r.get("principio_attivo") and labs.fold(r["principio_attivo"]) not in labs.fold(r["nome"]):
        bits.append(f"({r['principio_attivo']})")
    bits.append("integratore" if r.get("tipo") == "integratore" else
                ("farmaco su prescrizione" if r.get("prescritto") else "farmaco"))
    for k in ("dose", "frequenza"):
        if r.get(k):
            bits.append(r[k])
    if r.get("motivo"):
        bits.append(f"per: {r['motivo']}")
    when = f"dal {r['dal']}" if r.get("dal") else ""
    if not r.get("attivo", True):
        when += f" al {r.get('al') or '?'}"
    return "- " + " · ".join(bits) + (f" · {when}" if when else "")


@app.get("/farmaci", operation_id="farmaci_e_integratori", **P,
         summary="The medicines and supplements the person takes now (and, with storico=true, those stopped)")
async def farmaci_e_integratori(storico: bool = Query(False), st: store.UserStore = Depends(archivio)):
    rows = _farmaci(st, tutti=storico)
    if not rows:
        return _text("Nessun farmaco o integratore registrato. Dimmi cosa prendi (nome, dose, quando) e lo salvo.")
    att = [r for r in rows if r.get("attivo", True)]
    old = [r for r in rows if not r.get("attivo", True)]
    out = [f"# Farmaci e integratori attuali ({len(att)})"] + [_fmt_farmaco(r) for r in att]
    if old:
        out += ["", "## Smessi"] + [_fmt_farmaco(r) for r in old]
    out.append("\nPer controllare le interazioni: interazioni().")
    return _text("\n".join(out))


@app.post("/farmaci/aggiorna", operation_id="aggiorna_farmaci_e_integratori", **P,
          summary="Add or remove medicines/supplements on the person's list (never change prescribed doses). Saves at once: the user confirms on the ERI approval card")
async def aggiorna_farmaci_e_integratori(body: FarmaciIn, who: Caller = Depends(persona),
                                         st: store.UserStore = Depends(archivio)):
    azione = body.azione.strip().lower()
    if azione not in ("aggiungi", "rimuovi") or not body.voci or len(body.voci) > 30:
        raise HTTPException(422, "azione aggiungi|rimuovi e da 1 a 30 voci")
    cur = _farmaci(st)
    today = oggi().isoformat()
    lines, todo_add, todo_stop = [], [], []
    for v in body.voci:
        s = interazioni.risolvi(v.nome)
        if azione == "aggiungi":
            tipo = v.tipo.strip().lower() or ("integratore" if s is not None and s.key in
                                                {x.key for x in interazioni.INTEGRATORI} else "farmaco")
            rec = {"nome": v.nome.strip()[:80], "tipo": "integratore" if tipo.startswith("integr") else "farmaco",
                   "principio_attivo": s.nome if s else "", "chiave": s.key if s else "",
                   "dose": v.dose.strip()[:60], "frequenza": v.frequenza.strip()[:80], "motivo": v.motivo.strip()[:80],
                   "prescritto": bool(v.prescritto), "dal": (v.dal.strip()[:10] or today), "nota": v.nota.strip()[:200],
                   "attivo": True}
            if any(labs.fold(r["nome"]) == labs.fold(rec["nome"]) and (r.get("dose") or "") == rec["dose"]
                   for r in cur):
                lines.append(f"= «{rec['nome']}» è già nella lista (stessa dose): non lo aggiungo di nuovo")
                continue
            todo_add.append(rec)
            lines.append("+ " + _fmt_farmaco(rec)[2:])
        else:
            f = labs.fold(v.nome)
            hit = [r for r in cur if labs.fold(r["nome"]) == f or (s is not None and r.get("chiave") == s.key)]
            if not hit:
                lines.append(f"? «{v.nome}» non è nella lista attuale")
            for r in hit:
                todo_stop.append(r)
                lines.append("− " + _fmt_farmaco(r)[2:] + f" (smesso il {today})")
    foot = _gate(body)
    if foot:
        return _text("Modifiche alla lista:\n" + "\n".join(lines) + "\n" + foot)
    for rec in todo_add:
        st.add("farmaco", rec)
    for r in todo_stop:
        rid = r.pop("id")
        r.update(attivo=False, al=today)
        st.put("farmaco", rid, r)
    res, avvisi, _ = interazioni.controlla([r["nome"] for r in _farmaci(st)])
    tail = ""
    if res:
        tail = (f"\nAttenzione: {len(res)} possibili interazioni nella lista aggiornata "
                f"({sum(1 for e in res if e.gravita == 'alta')} importanti): chiama interazioni() per i dettagli.")
    return _text("Lista aggiornata:\n" + "\n".join(lines) + tail)


@app.get("/farmaci/interazioni", operation_id="interazioni", **P,
         summary="Check the interactions between the person's medicines/supplements (and those in 'anche', e.g. a supplement they want to start): table curated from public sources (NIH ODS, NCCIH, FDA) + US label (openFDA)")
async def interazioni_op(anche: str = Query("", description="other names separated by commas, e.g. 'magnesio, iperico'"),
                         usa_lista: bool = Query(True, description="include the person's saved list"),
                         st: Optional[store.UserStore] = Depends(archivio_facoltativo)):
    nomi: List[str] = []
    if usa_lista and st is not None:
        nomi += [r["nome"] for r in _farmaci(st)]
    nomi += [x.strip() for x in anche.split(",") if x.strip()][:15]
    nomi = list(dict.fromkeys(nomi))
    if not nomi:
        return _text("Nessun farmaco o integratore da controllare: indicali in 'anche' o salvali nella lista.")
    res, avvisi, unk = interazioni.controlla(nomi)
    out = [f"# Interazioni fra: {', '.join(nomi)}"]
    if res:
        out += ["", "| Gravità | Fra | Cosa succede | Cosa fare | Fonte |", "|---|---|---|---|---|"]
        for e in res[:20]:
            g = {"alta": "🔴 alta", "moderata": "🟠 moderata", "bassa": "🟡 bassa"}.get(e.gravita, e.gravita)
            out.append(f"| {g} | {e.a} + {e.b} | {e.effetto} | {e.consiglio} | {e.fonte} |")
    else:
        out.append("\nNessuna interazione nota nella tabella curata (non significa che non ce ne siano).")
    if avvisi:
        out += ["", "Avvisi sui singoli prodotti:"] + [f"- {a}" for a in avvisi]
    # openFDA: the US label of each medicine, searched for the other items
    items = {n: interazioni.risolvi(n) for n in nomi}
    farm = [(n, s) for n, s in items.items() if s is not None and s.key in {x.key for x in interazioni.FARMACI}]
    extra: List[str] = []
    for n, s in farm[:4]:
        text = await interazioni.label_interactions(s.en[0])
        if not text:
            continue
        for m, o in items.items():
            if m == n or o is None:
                continue
            for sn in interazioni.snippets(text, o.en, n=1):
                extra.append(f"- {n} (foglietto USA) su {m}: «{sn}»")
    if extra:
        out += ["", "Dal foglietto illustrativo USA (openFDA, pubblico dominio, in inglese):"] + extra[:6]
    if unk:
        out.append(f"\nNon riconosciuti (controllali sul foglietto o col farmacista): {', '.join(unk)}")
    out.append("\nNon modificare né sospendere farmaci prescritti senza il medico; per dubbi chiedi al farmacista.")
    return _text("\n".join(out))


# ── knowledge and triage ─────────────────────────────────────────────────────

@app.get("/triage", operation_id="sintomi_triage", **P,
         summary="Symptom triage: red flags (112/15, emergency room, doctor today), common causes to discuss with the doctor, useful questions and what to do meanwhile. Cautious, not a diagnosis")
async def sintomi_triage(sintomi: str = Query(..., min_length=3, description="the symptoms in the person's own words"),
                         eta: Optional[int] = Query(None, ge=0, le=120, description="years"),
                         giorni: Optional[float] = Query(None, ge=0, le=3650, description="for how many days"),
                         febbre: Optional[float] = Query(None, ge=30, le=45, description="maximum temperature °C"),
                         gravidanza: bool = Query(False),
                         paese: str = Query("FR", description="FR or IT: emergency numbers"),
                         st: Optional[store.UserStore] = Depends(archivio_facoltativo)):
    cond = ""
    if st is not None:
        p = _profilo(st)
        cond = " ".join(p.get("condizioni") or [])
        if eta is None and p.get("anno_nascita"):
            eta = oggi().year - int(p["anno_nascita"])
    e = triage.valuta(sintomi, eta=eta, giorni=giorni, febbre=febbre, gravidanza=gravidanza, condizioni=cond)
    return _text(triage.formatta(e, paese))


app.include_router(sapere.router, dependencies=[Depends(persona)])


# ── a lean OpenAPI document ──────────────────────────────────────────────────

def _strip(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: _strip(v) for k, v in node.items() if k != "title" or not isinstance(v, str)}
    if isinstance(node, list):
        return [_strip(x) for x in node]
    return node


def _depends_on(dep: Any, target: Callable[..., Any]) -> bool:
    return any(d.call is target or _depends_on(d, target) for d in dep.dependencies)


def connector_optional_ops() -> set:
    """operationIds that do NOT need the caller's «wearables» connector: every
    route whose dependency tree lacks `indossabili`. Derived, never listed."""
    # FastAPI >= 0.13x no longer copies included routes into app.routes
    routes = [r for r in list(app.routes) + list(sapere.router.routes) if isinstance(r, APIRoute)]
    return {r.operation_id for r in routes
            if r.include_in_schema and r.operation_id and not _depends_on(r.dependant, indossabili)}


CONNECTOR_OPTIONAL = {"connector": "optional"}
DECLARATION = {"connectors": ["wearables"]}


def lean_openapi() -> Dict[str, Any]:
    if app.openapi_schema:
        return app.openapi_schema
    doc = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
    optional = connector_optional_ops()
    for item in doc.get("paths", {}).values():
        for op in item.values():
            if isinstance(op, dict):
                op.get("responses", {}).pop("422", None)
                if op.get("operationId") in optional:
                    op["x-second-brain"] = dict(CONNECTOR_OPTIONAL)
    comps = doc.get("components", {}).get("schemas", {})
    for k in ("HTTPValidationError", "ValidationError"):
        comps.pop(k, None)
    info = doc["info"]
    doc = _strip(doc)
    doc["info"] = info
    doc["x-second-brain"] = dict(DECLARATION)
    app.openapi_schema = doc
    return doc


app.openapi = lean_openapi  # type: ignore[method-assign]


def reset_caches() -> None:
    identity.reset()
    app.openapi_schema = None
