"""Unified retrieval across every layer (/v1/ask) and the streamed answer (/v1/ask/answer)."""

import asyncio
import httpx
import json
import os
import re
import time
import traceback
# La normalizzazione dei punteggi per scope vive in brain_core perché lì è
# collaudabile senza tirare su FastAPI, mem0 e Postgres: è la parte di /v1/ask
# che ha sbagliato in silenzio più a lungo (vedi retrieval/test_fusion.py).
from brain_core.retrieval import (
    aggregate_notice,
    calendar_sources,
    calendar_window,
    coarse_rank,
    content_key,
    content_terms,
    events_to_items,
    normalise_by_scope,
    rerank_informative,
    rrf_score,
    window_iso,
)
from brain_core.scopes import labels as _labels
from datetime import datetime, timedelta, timezone
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from typing import Any, Dict, List
from fastapi import APIRouter
from .config import MONICA_URL, RAG_API, SIYUAN_OWNER, SIYUAN_URL, _REST_H, _siyuan_headers
from .store import memory
from . import agent_notes as _agent_notes
from . import provenance as _prov
from .memory_review import on_access as _conflict_check
from .identity import _clamp_users, merge_scopes, norm_user, registry
from .llm import llm_conf
from .calendar import _cal_local_tz, _cal_only, _caldav_creds_for, _calendar_events
from .tasks import _assist_internal_token, _may_see_tasks, _own_tasks, _task_due_day
from .crm import _monica_headers, _monica_token_for
from .feeds import _eur, _wealthfolio_cookie, _wealthfolio_password_for, _wealthfolio_url_for
from .graph import (
    _graph_related,
    _kuzu,
    _load_aliases,
    _rows,
    _siyuan_doc_owners,
    _siyuan_notebook_owner_map,
)

router = APIRouter()

_MARK_RE = re.compile(r"</?mark[^>]*>", re.I)

def _strip_marks(text: str) -> str:
    """Toglie l'evidenziazione HTML che SiYuan mette dentro il testo trovato.

    Solo i tag <mark>: qualunque altro markup resterebbe, ed è giusto così —
    questa non è una sanificazione HTML e non deve sembrarlo. Se un giorno
    arrivasse altro markup da quella sorgente, il posto della sanificazione è
    l'ingresso, non qui.
    """
    return _MARK_RE.sub("", text)

class AskRequest(BaseModel):
    query: str = Field(min_length=1, max_length=8_000)
    user_id: str = Field(default="", max_length=80)
    limit: int = Field(default=12, ge=1, le=50)
    include_shared: bool = True

# Profondità di fetch del layer documenti, PER SCOPE. Era 10, e non era gratis:
# ogni risultato chiesto in più a eri-rag-api costa ~250 ms, perché il
# cross-encoder bge-reranker-v2-m3 gira su CPU e il suo costo è lineare nei
# documenti da riordinare. Misurato su una CPU desktop, 12 documenti da 800 caratteri:
# 1 doc 0,30 s · 2 doc 0,55 s · 4 doc 1,02 s · 8 doc 2,19 s · 12 doc 3,44 s;
# e end-to-end su /v1/search per uno scope personale: limit=2 0,59 s · limit=6
# 1,52 s · limit=10 2,38 s. Nel top-12 finale il layer documenti non ha mai
# piazzato oltre il proprio rango 1 su nessuna delle query di prova, quindi i
# ranghi 7-10 si pagavano ~0,9 s a query per non essere mai mostrati.
ASK_RAG_LIMIT = 6

# Cross-encoder sul layer memorie. Stessi nomi di env di eri-rag-api, così
# chi cambia reranker lo cambia in un posto solo; il default punta al servizio
# che c'è sulla rete (nessuna RERANK_* è impostata su mem0-api oggi).
ASK_RERANK_URL = os.getenv("RERANK_URL", "http://sb-reranker:7997").rstrip("/")
ASK_RERANK_PATH = os.getenv("RERANK_PATH", "/rerank")
ASK_RERANK_MODEL = os.getenv("RERANK_MODEL", "reranker")
# Interruttore di sicurezza: la funzionalità è attiva per scelta di prodotto, ma
# se il reranker degrada si spegne con una env invece che con un rollback.
ASK_RERANK_MEMORIES = os.getenv("ASK_RERANK_MEMORIES", "1") not in ("0", "false", "no")
# 12 candidati: il costo del cross-encoder è lineare nei token e le memorie sono
# frasi corte, quindi qui 12 costano 0,4-1,0 s misurati contro i 3,4 s che
# costano 12 chunk di documento da 800 caratteri.
ASK_RERANK_MEM_TOPN = int(os.getenv("ASK_RERANK_MEM_TOPN", "12"))
# K standard dell'RRF. Misurato sui due criteri di accettazione: K=10 non basta
# (Zeplug resta terzo sulla query del mutuo), K=20 e K=60 passano entrambi, e si
# tiene 60 per non stare sul filo.
ASK_RERANK_K = float(os.getenv("ASK_RERANK_K", "60"))

async def _timed(timings: Dict[str, float], name: str, coro) -> None:
    """Ogni layer resta isolato: un connettore giù non deve far cadere la
    query. Ma l'eccezione viene STAMPATA, non ingoiata — i `except: pass`
    muti di prima sono il motivo per cui durante questa diagnosi il layer
    grafo risultava rotto (lock Kuzu) senza che nulla lo segnalasse."""
    t0 = time.perf_counter()
    try:
        await coro
    except Exception:
        print(f"ask_brain: layer '{name}' failed:\n" + traceback.format_exc())
    timings[name] = round(time.perf_counter() - t0, 3)

async def _collect_mem0(query: str, layers: Dict[str, List[Dict]], uid: str) -> None:
    # Si chiede piu' del necessario perche' i due filtri qui sotto tolgono
    # righe: con `limit=15` netto, quindici memorie ritirate producevano
    # zero risultati utili.
    res = await asyncio.to_thread(memory.search, query, filters={"user_id": uid}, limit=30)
    for m in res.get("results", []):
        meta = m.get("metadata") or {}
        tags = meta.get("tags") or []
        # Le memorie ritirate non sono risposte: sono la storia di una
        # risposta. /v1/memories/search/ le filtra dal 27/07, questa rotta
        # no — e questa e' quella che usa `ask_brain`, cioe' l'entry point
        # principale degli assistenti. Alla domanda "quando sono nato"
        # rispondeva con cinque fatti ritirati su sei.
        if "superseded" in tags or "archived" in tags:
            continue
        if _agent_notes.memory_is_note(m):      # SPEC §422: an agent's scratchpad is never an answer
            continue
        layer = meta.get("type") if meta.get("type") in ("journal", "coding_session") else "memory"
        # salta journal infra-daily (rumore di monitoraggio)
        if layer == "journal" and "infra-daily" in (meta.get("tags") or []):
            continue
        # Le tracce di supersessione sono contabilita', non fatti: dicono
        # "X e' stato sostituito da Y", e affiorando in cima alla ricerca
        # occupano i posti di Y. Sono generate a ogni riscrittura, quindi
        # crescono da sole.
        if "supersession" in tags or "full-consolidation" in tags:
            continue
        item = {
            "layer": layer, "id": m.get("id"), "user_id": uid,
            "text": m.get("memory", ""), "score": m.get("score"),
            "date": (meta.get("date") or m.get("updated_at") or m.get("created_at") or "")[:10],
            "meta": {k: meta.get(k) for k in
                     ("tags", "category", "project", "title", "source", "doc_id") if meta.get(k)},
        }
        if layer == "memory":
            # SPEC §166: where the fact comes from, for the client's label
            item["provenance"] = _prov.of(m)
        layers[layer].append(item)

async def _collect_rag(query: str, layers: Dict[str, List[Dict]], users: List[str], user: str) -> None:
    """UNA chiamata per tutti gli scope, non una per scope.

    Il layer documenti è l'unico che paga un cross-encoder su CPU, e lo
    pagava due volte (2,52 s per lo scope personale + 0,66 s per quello
    condiviso = 3,18 s,
    il 96% dell'intera latenza dell'endpoint). Non era nemmeno un problema
    di serializzazione: lanciare le due in parallelo misurava 3,11 s contro
    3,18 s, perché il reranker si accoda comunque. Il modo di pagarlo una
    volta sola è chiederne uno solo.

    E soprattutto: due liste separate non erano fondibili. Il `score` che
    torna da /v1/search è la cosine per gli hit vettoriali ma `rrf*60`
    (0,90-0,98) per quelli solo-lessicali, quindi riordinare per `score`
    promuoveva gli hit FTS di un'altra scala e buttava via l'ordinamento
    del reranker — 2,4 s di CPU spesi e poi scartati. Con un solo ranking
    l'ordine di ARRIVO è quello del reranker, ed è quello che teniamo.
    """
    async with httpx.AsyncClient(timeout=60, headers=_REST_H) as c:
        r = await c.post(f"{RAG_API}/v1/search",
                         json={"query": query, "user_ids": users,
                               "limit": ASK_RAG_LIMIT})
        r.raise_for_status()
        hits = r.json().get("results", [])
    for pos, h in enumerate(hits):
        layers["document"].append({
            "layer": "document", "id": str(h.get("doc_id", "")),
            "user_id": h.get("user_id") or user,
            "text": h.get("text", ""), "score": h.get("score"), "date": "",
            # l'ordine del reranker, reso esplicito perché la fusione
            # ordina per `_norm` e `score` qui non è una scala sola
            "_norm": 1.0 / (1 + pos),
            "meta": {"title": h.get("title"), "source": h.get("source"),
                     "doc_id": h.get("doc_id"),
                     # SPEC §153.3: where the hit is, so a cited source opens there
                     # (§156: the PDF pages of the chunk, `page` = page_start)
                     **{k: h[k] for k in ("chunk_index", "page", "page_start", "page_end")
                        if isinstance(h.get(k), int) and not isinstance(h.get(k), bool)}},
        })

async def _collect_knowledge(query: str, layers: Dict[str, List[Dict]], users: List[str]) -> None:
    # SiYuan e' UN'istanza con i taccuini di tutti: il layer mostra solo i
    # blocchi dei taccuini il cui proprietario e' fra gli scope leggibili
    # da chi chiede (audit 2026-10-11, finding 8 — prima tutto era
    # `family`, cioe' le note private di Alice arrivavano a Bob). Il
    # filtro e' DOPO la ricerca, quindi si chiede di piu' e si taglia a 8.
    nb_map = await asyncio.to_thread(_siyuan_notebook_owner_map)
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(f"{SIYUAN_URL}/api/search/fullTextSearchBlock",
            json={"query": query, "method": 0, "pageSize": 24, "page": 1},
            headers=_siyuan_headers())
        r.raise_for_status()
        for blk in r.json().get("data", {}).get("blocks", []) or []:
            nb_owner = _labels.visible_notebook(blk.get("box") or "", users,
                                                nb_map, SIYUAN_OWNER)
            if not nb_owner:
                continue
            if len(layers["knowledge"]) >= 8:
                break
            # fullTextSearchBlock lascia 'updated' vuoto: il timestamp vero
            # sta in ial.updated; fallback sul prefisso timestamp dell'id
            raw_upd = (blk.get("updated")
                       or (blk.get("ial") or {}).get("updated")
                       or (blk.get("id") or "")[:14])
            blk_date = ""
            try:
                if len(raw_upd) >= 8 and raw_upd[:8].isdigit():
                    blk_date = f"{raw_upd[0:4]}-{raw_upd[4:6]}-{raw_upd[6:8]}"
            except Exception:
                blk_date = ""
            layers["knowledge"].append({
                "layer": "knowledge",
                "id": blk.get("rootID") or blk.get("id"),
                "user_id": nb_owner,
                # `content` di SiYuan arriva con l'evidenziazione della ricerca
                # già dentro: <mark>backup</mark> <mark>restic</mark>. Otto layer
                # su nove restituiscono testo semplice, e questo no — un
                # consumatore non ha modo di sapere quale sta leggendo. Chi
                # scappa correttamente l'HTML mostra i tag alla lettera; chi non
                # lo scappa inietta il markup di SiYuan.
                #
                # Decide l'MCP: `ask_brain` dà questi testi in pasto a un
                # modello, e dei tag di evidenziazione lì sono rumore che il
                # modello può ripetere. Quindi il contratto diventa uniforme:
                # `text` è testo. La dashboard evidenzia per conto suo, e la
                # scheda Wiki continua ad avere i marcatori perché interroga
                # SiYuan direttamente, non da qui.
                "text": _strip_marks(blk.get("content") or "")[:500], "score": 1.0,
                "date": blk_date,
                "meta": {"title": blk.get("hPath") or blk.get("box")},
            })


# tasks: open tasks of the person's OWN store (brain-assist, SPEC §36.11)
# with lexical overlap to the query, so a natural question like «cosa devo
# fare per la casa» surfaces to-dos alongside notes.
async def _collect_tasks(query: str, layers: Dict[str, List[Dict]], user: str) -> None:
    if not _may_see_tasks(user):
        return
    qwords = {w for w in re.findall(r"\w+", query.lower()) if len(w) > 2}
    tasks = await _own_tasks(user, "false", timeout=10)
    for t in tasks or []:
        title = (t.get("title") or "").strip()
        notes = (t.get("notes") or "").strip()
        text = (title + (" — " + notes if notes else "")).strip()
        if not text:
            continue
        overlap = len({w for w in re.findall(r"\w+", text.lower())} & qwords)
        if overlap == 0:
            continue
        layers["task"].append({
            "layer": "task", "id": f"task-{t.get('id')}", "user_id": user,
            "text": text, "score": float(overlap), "date": _task_due_day(t),
            "meta": {"title": title, "source": "tasks", "list": t.get("list") or "",
                     "priority": t.get("priority"), "list_id": t.get("list_id")},
        })

# crm (Monica): people/relationships. Server-side query narrows contacts,
# lexical overlap on name+description ranks them within the layer.
# Monica accounts are personal: only query the CRM belonging to the
# requesting user's profile (shared and agent scopes have none).
async def _collect_crm(query: str, layers: Dict[str, List[Dict]], user: str) -> None:
    qwords = {w for w in re.findall(r"\w+", query.lower()) if len(w) > 2}
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.get(f"{MONICA_URL}/api/contacts",
                        params={"query": query, "limit": 8},
                        headers=_monica_headers(user))
        r.raise_for_status()
        for x in (r.json().get("data", []) or []):
            name = (x.get("complete_name") or "").strip()
            desc = (x.get("description") or "").strip()
            text = (name + (" — " + desc if desc else "")).strip()
            if not text:
                continue
            overlap = len({w for w in re.findall(r"\w+", text.lower())} & qwords)
            # Lo stesso cancello che il layer task applica venti righe sopra,
            # e che qui mancava. La ricerca di Monica va in OR sui token: su
            # una domanda in lingua naturale restituisce comunque 8 contatti
            # con overlap ZERO — misurato su «quando ho firmato il mutuo e a
            # che tasso?»: Anna Bianchi, Sofia Marchi, Elena Fabbri,
            # Rossi Quadri Snc, Maria Neri Con…, Luca Verdi, tutti a
            # overlap 0. Senza filtro entravano tutti con score 0.5, e siccome
            # il layer è piccolo si prendevano i ranghi 0-7, cioè TRE posti
            # del top-12 di OGNI query, sopra la memoria sul mutuo. Con il
            # cancello il contatto entra solo se la query lo nomina davvero
            # (su «Anna» l'overlap è 1 e le quattro Anna passano).
            if overlap == 0:
                continue
            layers["crm"].append({
                "layer": "crm", "id": f"contact-{x.get('id')}", "user_id": user,
                "text": text, "score": float(overlap) + 0.5,
                "date": (x.get("updated_at") or "")[:10],
                "meta": {"title": name, "source": "monica",
                         "contact_id": x.get("id")},
            })

# finance (Wealthfolio): patrimonio, conti e movimenti recenti. Come il
# CRM Monica, i dati finanziari sono personali: il layer si attiva solo
# per il profilo alice (_wealthfolio_password_for è vuoto per gli altri).
# Leggero: login (in cache) + 2 GET; movimenti solo se la query li evoca.
async def _collect_finance(query: str, layers: Dict[str, List[Dict]], user: str) -> None:
    qwords = {w for w in re.findall(r"\w+", query.lower()) if len(w) > 2}
    _FIN_TERMS = {"patrimonio", "portafoglio", "soldi", "conto", "conti",
                  "investimenti", "investimento", "finanze", "finanza",
                  "risparmi", "risparmio", "borsa", "etf", "azioni",
                  "netto", "valore", "banca", "liquidità", "wealthfolio",
                  "worth", "portfolio", "spese", "spesa", "speso",
                  "movimenti", "transazioni", "uscite", "entrate", "dividendi"}
    if qwords & _FIN_TERMS:
        async with httpx.AsyncClient(timeout=15) as c:
            hdr = {"Cookie": await _wealthfolio_cookie(c, user)}
            wf_url = _wealthfolio_url_for(user)
            ra = await c.get(f"{wf_url}/api/v1/accounts", headers=hdr)
            rv = await c.get(f"{wf_url}/api/v1/valuations/latest", headers=hdr)
            ra.raise_for_status(); rv.raise_for_status()
            accounts = {a["id"]: a for a in ra.json()}
            vals = rv.json() or []
            total = sum(float(v.get("totalValueBase") or 0) for v in vals)
            as_of = max((v.get("valuationDate") or "" for v in vals), default="")
            per_acct = sorted(
                (((accounts.get(v["accountId"]) or {}).get("name") or v["accountId"],
                  float(v.get("totalValueBase") or 0)) for v in vals),
                key=lambda x: -abs(x[1]))
            top = "; ".join(f"{n}: €{_eur(val)}" for n, val in per_acct[:6])
            layers["finance"].append({
                "layer": "finance", "id": "wealth-networth-latest", "user_id": user,
                "text": (f"Patrimonio netto totale (Wealthfolio, al {as_of}): "
                         f"€{_eur(total)}. Conti principali — {top}"),
                "score": 10.0, "date": as_of,
                "meta": {"title": "Patrimonio netto", "source": "wealthfolio"}})
            # conti che matchano lessicalmente la query
            for v in vals:
                a = accounts.get(v["accountId"]) or {}
                name = (a.get("name") or "").strip()
                overlap = len({w for w in re.findall(r"\w+", name.lower())} & qwords)
                if overlap == 0:
                    continue
                layers["finance"].append({
                    "layer": "finance", "id": f"wealth-acct-{v['accountId']}",
                    "user_id": user,
                    "text": (f"Conto {name}"
                             + (f" ({a.get('group')})" if a.get("group") else "")
                             + f": valore €{_eur(float(v.get('totalValueBase') or 0))}"
                             + f" al {v.get('valuationDate')}"),
                    "score": 5.0 + overlap, "date": v.get("valuationDate") or "",
                    "meta": {"title": name, "source": "wealthfolio"}})
            # movimenti recenti (ultimi 45 giorni) con overlap lessicale
            if qwords & {"spese", "spesa", "speso", "movimenti", "transazioni",
                         "uscite", "entrate", "dividendi", "pagato", "comprato"}:
                d_from = (datetime.now(timezone.utc) - timedelta(days=45)).date().isoformat()
                rx = await c.post(f"{wf_url}/api/v1/activities/search",
                                  json={"page": 1, "pageSize": 50, "dateFrom": d_from},
                                  headers=hdr)
                rx.raise_for_status()
                acts = (rx.json() or {}).get("data", []) or []
                scored = []
                for t in acts:
                    blob = " ".join(str(t.get(k) or "") for k in
                                    ("comment", "assetName", "assetSymbol", "accountName"))
                    ov = len({w for w in re.findall(r"\w+", blob.lower())} & qwords)
                    if ov > 0:
                        scored.append((ov, t))
                scored.sort(key=lambda x: -x[0])
                for ov, t in scored[:5]:
                    desc = (t.get("comment") or t.get("assetName")
                            or t.get("assetSymbol") or t.get("activityType") or "")
                    layers["finance"].append({
                        "layer": "finance", "id": f"wealth-act-{t.get('id')}",
                        "user_id": user,
                        "text": (f"Movimento {t.get('activityType')} del "
                                 f"{(t.get('date') or '')[:10]} su {t.get('accountName')}: "
                                 f"€{_eur(float(t.get('amount') or 0))} — {desc[:120]}"),
                        "score": float(ov), "date": (t.get("date") or "")[:10],
                        "meta": {"title": f"Movimento {t.get('activityType')}",
                                 "source": "wealthfolio"}})

# calendar (Nextcloud CalDAV): eventi nell'INTERVALLO nominato dalla
# domanda. È l'unico layer che non fa una ricerca per similarità, ed è
# deliberato.
#
# Il difetto che lo motiva: alla domanda «appuntamenti in calendario
# questa settimana» /v1/ask restituiva vecchi PDF con «calendar» nel
# titolo e ZERO eventi, pur avendone centinaia indicizzati con
# `source='calendar'`. Non è un problema di taratura: una
# domanda per intervallo di date non è una domanda di similarità. «questa
# settimana» non assomiglia al testo di nessun evento, mentre assomiglia
# moltissimo a un documento che si chiama "calendario" — il retrieval
# semantico stava facendo esattamente il suo mestiere, sulla domanda
# sbagliata.
#
# Perché CalDAV in diretta e non i chunk già nel RAG, che sarebbe la
# correzione apparentemente più economica. Tre fatti, tutti verificati in
# Postgres o sull'endpoint:
#  1. il payload di `jarvis_rag` non ha nessun campo data (chiavi presenti:
#     text, title, doc_id, source, tags, category, file_type, chunk_index,
#     content_hash, status, user_id, pipeline_version, part_*): la data
#     esiste solo DENTRO il testo. Filtrare per intervallo richiederebbe
#     aggiungere il campo, reindicizzare, e aggiungere un parametro di range
#     a /v1/search di eri-rag-api — tre servizi toccati;
#  2. e anche a quel punto non basterebbe finché il corpus non è stato
#     reindicizzato: le ricorrenze annuali erano salvate col DTSTART della
#     PRIMA occorrenza (un compleanno archiviato con l'anno di nascita come
#     data), e un filtro sulla settimana corrente su quel dato non le
#     troverebbe mai. Da quando l'ingest espande le ricorrenze lato server (PR #7), quindi il difetto
#     si esaurirà da sé — ma solo per gli eventi già ripassati. CalDAV
#     interrogato con `expand=True` è corretto subito, per tutti;
#  3. l'ingest gira una volta a notte all'01:00: alla domanda «cosa ho
#     oggi» il RAG risponde con una fotografia vecchia fino a 24 ore, e un
#     appuntamento preso stamattina non c'è.
#
# Costo: una chiamata CalDAV misurata fra 0,76 e 1,14 s su cinque giri,
# dentro un fan-out che per il layer documenti dura già 1,47 s (il
# cross-encoder su CPU). Essendo in parallelo agli altri, la latenza
# dell'endpoint non cambia.
#
# Risultato end-to-end sulla domanda di partenza, riproducendo la fusione
# con i dati veri: i primi quattro dei dodici risultati diventano gli
# appuntamenti dei giorni intorno a oggi, e i due PDF del 2018 escono dalla
# lista. Prima gli eventi in risposta erano zero.
#
# Di CHI è il calendario. Dal 2026-09-03 (PR #8) le connessioni CalDAV sono
# per-utente, quindi la domanda «quale agenda» ha la stessa risposta di
# «quali memorie»: `users`, cioè il richiedente più gli scope condivisi che
# può leggere (o solo sé stesso con include_shared=false). Non una variabile
# d'ambiente: ancorare il layer a CALDAV_OWNER dava il caso muto descritto
# nella PR #8 — Bob vedeva l'agenda di `family` e mai la propria, con il
# gate verde mentre rispondeva coi dati di qualcun altro. Nessun errore,
# nessun log: solo la risposta sbagliata.
async def _collect_calendar(cal_win: Dict[str, Any], cal_raw: List[Dict[str, Any]], owner: str, creds: tuple, win) -> None:
    d0, d1 = window_iso(win.start, win.end, _cal_local_tz())
    # `_calendar_events` è sync (python-caldav lo è): fuori dal loop.
    r = await asyncio.to_thread(_calendar_events, start=d0, end=d1, creds=creds,
                                only=_cal_only(owner))
    # Un calendario irraggiungibile non deve passare per «non hai niente
    # questa settimana»: è una risposta sbagliata data con sicurezza, e
    # `_calendar_events` raccoglie gli errori per calendario invece di
    # sollevarli, quindi senza queste due righe sparirebbero.
    if r.get("calendar_errors"):
        errs = [f"{owner}: {e}" for e in r["calendar_errors"]]
        print(f"ask_brain calendar: {errs}")
        cal_win.setdefault("errors", []).extend(errs)
    # `owner` sull'evento, non sull'item: gli eventi di tutti gli scope
    # confluiscono in una lista sola e `events_to_items` gira UNA volta, per
    # due ragioni misurabili. Il tetto di otto eventi è del layer, non
    # dell'utente — costruendo gli item per utente, due agende ne
    # produrrebbero sedici e il calendario si prenderebbe tutti e dodici i
    # posti della risposta. E lo stesso appuntamento presente sia
    # sull'agenda personale sia su quella di famiglia va deduplicato fra
    # utenti, non dentro ciascuno: lo stesso appuntamento copiato in due
    # calendari compare due volte con UID diversi.
    for ev in r.get("events", []):
        cal_raw.append({**ev, "owner": owner})

async def _fan_out(query: str, user: str, users: List[str], layers: Dict[str, List[Dict]],
                 timings: Dict[str, float]) -> Dict[str, Any]:
    """Phase 1: launch every connector in parallel into `layers`; returns the calendar window."""
    cal_win: Dict[str, Any] = {}
    cal_raw: List[Dict[str, Any]] = []

    # I connettori sono indipendenti fra loro: si lanciano tutti insieme e la
    # latenza diventa il massimo invece della somma. I gate (`if TOKEN`) restano
    # dove erano — un connettore non configurato non deve nemmeno partire.
    jobs = [_timed(timings, f"mem0:{uid}", _collect_mem0(query, layers, uid)) for uid in users]
    jobs.append(_timed(timings, "document", _collect_rag(query, layers, users, user)))
    jobs.append(_timed(timings, "knowledge", _collect_knowledge(query, layers, users)))
    if _assist_internal_token() and _may_see_tasks(user):
        jobs.append(_timed(timings, "task", _collect_tasks(query, layers, user)))
    if _monica_token_for(user):
        jobs.append(_timed(timings, "crm", _collect_crm(query, layers, user)))
    if _wealthfolio_password_for(user):
        jobs.append(_timed(timings, "finance", _collect_finance(query, layers, user)))
    # Un giro di calendario per ogni scope leggibile che ne ha uno configurato.
    # Le credenziali si deduplicano: se due scope risolvono alla stessa agenda
    # (l'utente storico e `family` sulle stesse NC_*), interrogarla due volte
    # costerebbe una seconda chiamata CalDAV da ~1 s per gli stessi eventi.
    # Vince il primo in `users`, che è sempre il richiedente.
    _win = calendar_window(query)
    # Su una finestra retrospettiva la finestra da sola non è la domanda: «quando
    # ho visto Bob l'ultima volta» cerca un soggetto, non un elenco. Senza
    # questi termini il layer immetterebbe nella fusione gli otto eventi più
    # recenti a prescindere da Bob — la stessa risposta sicura di sé che il
    # 02/09 rispondeva con tre RDV futuri, solo voltata all'indietro.
    _cal_terms = content_terms(query) if (_win is not None and _win.retrospective) else []
    if _win is not None:
        _cal_sources = calendar_sources(users, _caldav_creds_for)
        for _owner, _creds in _cal_sources:
            jobs.append(_timed(timings, f"calendar:{_owner}", _collect_calendar(cal_win, cal_raw, _owner, _creds, _win)))
        # La finestra si dichiara solo se qualcuno la sta davvero interrogando:
        # senza nemmeno un calendario configurato, esporla farebbe dire all'MCP
        # «controllato il calendario, nessun evento» a un brain che il
        # calendario non ce l'ha.
        if _cal_sources:
            cal_win.update({"start": _win.start.isoformat(), "end": _win.end.isoformat(),
                            "label": _win.label, "explicit": _win.explicit,
                            "users": [o for o, _ in _cal_sources]})
            # `retrospective` e `terms` non sono ornamento: senza, «nessun evento
            # in quel range» e «nessun evento che nomini Bob in quel range»
            # arrivano al modello come la stessa frase, e la seconda diventa la
            # prima — cioè si torna ad affermare con sicurezza una cosa non
            # verificata. È la stessa ragione per cui `explicit` è già qui.
            if _win.retrospective:
                cal_win["retrospective"] = True
            if _cal_terms:
                cal_win["terms"] = list(_cal_terms)
    _t_wall = time.perf_counter()
    await asyncio.gather(*jobs)
    if cal_raw:
        layers["calendar"] = events_to_items(cal_raw, user, match_terms=_cal_terms)
    timings["_fanout_wall"] = round(time.perf_counter() - _t_wall, 3)
    return cal_win

async def _collect_graph(query: str, layers: Dict[str, List[Dict]], users: List[str], user: str,
                         timings: Dict[str, float]) -> None:
    """Phase 2: graph layer, outside the fan-out on purpose (Kuzu holds an exclusive lock)."""
    # graph layer: entities named in the query → their typed relations (Kuzu, ~free)
    # Resta FUORI dal fan-out di proposito: Kuzu prende un lock esclusivo sul
    # file del grafo, e comunque costa 0,06 s misurati — parallelizzarlo non
    # comprerebbe niente e introdurrebbe contesa su una risorsa non condivisibile.
    _t_graph = time.perf_counter()
    try:
        c_kuzu = _kuzu(user)
        if c_kuzu:
            q_low = " " + query.lower() + " "
            # match canonical names AND their aliases ("maria" → node "Maria Rossi")
            name_map = {}   # searchable name (lower) → canonical node name
            for nm, in _rows(c_kuzu.execute(
                    "MATCH (n:Entity) RETURN n.name ORDER BY n.cnt DESC LIMIT 400")):
                name_map.setdefault(nm.lower(), nm)
            try:
                for alias, canonical in _load_aliases().items():
                    if canonical.lower() in name_map:
                        name_map.setdefault(alias.lower(), canonical)
            except Exception:
                pass
            found = []
            for key, canonical in name_map.items():
                if (f" {key} " in q_low or (len(key) > 3 and key in q_low)) and canonical not in found:
                    found.append(canonical)
                if len(found) >= 2:
                    break
            layers["graph"] = []
            for ename in found:
                for n2, typ, rel, w in _rows(c_kuzu.execute(
                        "MATCH (a:Entity {name:$n})-[r:RELATES]-(b:Entity) "
                        "RETURN b.name, b.type, r.relation, r.weight "
                        "ORDER BY r.weight DESC LIMIT 5", {"n": ename})):
                    layers["graph"].append({
                        "layer": "graph", "id": f"graph-{ename}-{n2}", "user_id": user,
                        "text": f"{ename} —[{rel}]— {n2} ({typ})",
                        "score": float(w), "date": "",
                        "meta": {"title": ename, "source": "knowledge-graph"}})
            # graph boost (Part 3): pull the documents/memories actually linked to
            # the named entity and inject them with a high in-layer score, so a
            # question about a known entity surfaces its connected wiki notes even
            # when pure vector similarity would have missed them.
            seen_docs = {d["id"] for d in layers["knowledge"]}
            linked = []
            for ename in found:
                try:
                    rel = _graph_related(ename, limit=6)
                except Exception:
                    continue
                linked.extend((ename, d) for d in rel.get("related_documents", []))
            # Stesso filtro per taccuino del layer `knowledge`: il grafo puo'
            # essere stato costruito prima della correzione e contenere note di
            # altri. Un documento di cui non si sa il taccuino non passa.
            doc_owner = _siyuan_doc_owners([d.get("doc_id") or "" for _, d in linked], users)
            for ename, d in linked:
                did = d.get("doc_id") or ""
                if not did or did in seen_docs or did not in doc_owner:
                    continue
                seen_docs.add(did)
                layers["knowledge"].append({
                    "layer": "knowledge", "id": did, "user_id": doc_owner[did],
                    "text": f"{d['name']} (nota wiki collegata a {ename})",
                    # sits above lexical wiki hits (score 1.0) — it's a
                    # structural match on the asked entity
                    "score": 2.0 + d.get("score", 0), "date": "",
                    "meta": {"title": d["name"], "source": "knowledge-graph-linked",
                             "entity": ename}})
    except Exception:
        print("ask_brain graph layer failed:\n" + traceback.format_exc())
        layers.setdefault("graph", [])
    timings["graph"] = round(time.perf_counter() - _t_graph, 3)

async def _rerank_memories(query: str, layers: Dict[str, List[Dict]], timings: Dict[str, float]) -> None:
    """Phase 3: cross-encoder rank fused into the memory layer (in place)."""
    # ── cross-encoder sul layer memorie ─────────────────────────────────────
    #
    # Perché serve: normalise_by_scope garantisce a ogni scope un `_norm` di
    # esattamente 1.0 per il proprio migliore, quindi il miglior vicino
    # vettoriale dello scope personale si prende un posto in cima QUALUNQUE sia
    # la sua qualità assoluta — è l'immagine speculare del difetto corretto per
    # lo scope condiviso. E le 901 memorie personali sono in gran parte auto-distillate
    # da fatture, ricche di frasi generiche («payment deadline is the 13th of
    # each month») che sono vettori hub, vicini a qualsiasi domanda su date,
    # pagamenti o tassi. Nessuna soglia assoluta le separa: sulla query del
    # mutuo quella frase ha la cosine più alta di TUTTO il brain (0.5901).
    # Il cross-encoder invece la manda ottava su dodici.
    #
    # Come: si FONDONO i due ranghi, non si sostituisce l'ordine. Sostituirlo
    # regredirebbe «chi è <persona>» (il reranker mette un dettaglio marginale
    # sopra la frase che dichiara la relazione), e sommare i punteggi è impossibile
    # perché stanno su scale diverse — lo stesso errore che rendeva il layer
    # documenti insensibile al proprio reranker. Il rango del reranker entra
    # sgrossato a terzili: vedi coarse_rank per i numeri che lo motivano.
    if ASK_RERANK_MEMORIES and len(layers["memory"]) > 1:
        _t_rr = time.perf_counter()
        timings["rerank:memory"] = 0.0
        try:
            # L'ordine corrente, con gli stessi criteri (e la stessa deduplica)
            # che userebbe la fusione: è il rango A, e va calcolato qui perché
            # dopo la fusione non è più ricostruibile.
            _cur = sorted(layers["memory"], key=lambda x: (
                -(x.get("_norm") if x.get("_norm") is not None else (x.get("score") or 0)),
                -(x.get("score") or 0), x.get("user_id") or "", str(x.get("id") or "")))
            _cand, _seen = [], set()
            for _it in _cur:
                _ck = content_key(_it["text"])
                if _it.get("id") in _seen or (_ck and _ck in _seen):
                    continue
                if _it.get("id"):
                    _seen.add(_it["id"])
                if _ck:
                    _seen.add(_ck)
                _cand.append(_it)
            _head = _cand[:ASK_RERANK_MEM_TOPN]
            async with httpx.AsyncClient(timeout=30) as c:
                _r = await c.post(f"{ASK_RERANK_URL}{ASK_RERANK_PATH}", json={
                    "model": ASK_RERANK_MODEL, "query": query,
                    "documents": [i["text"][:800] for i in _head], "top_n": len(_head)})
                _r.raise_for_status()
                _res = _r.json().get("results", [])
            _scores = [x.get("relevance_score") or 0.0 for x in _res]
            if rerank_informative(_scores):
                # ordinamento del reranker, con spareggio sull'indice: due
                # punteggi identici non devono dipendere dall'ordine di ritorno
                _by_rr = sorted(_res, key=lambda x: (-(x.get("relevance_score") or 0.0),
                                                     x.get("index", 0)))
                _rank_b = {o.get("index"): p for p, o in enumerate(_by_rr)}
                _n = len(_head)
                _fused = sorted(
                    range(_n),
                    key=lambda i: (-rrf_score(i + 1, coarse_rank(_rank_b.get(i, _n - 1), _n),
                                              ASK_RERANK_K), i))
                _order = [_head[i] for i in _fused] + _cand[ASK_RERANK_MEM_TOPN:]
                # `_norm` strettamente decrescente: la fusione più sotto ordina
                # per `_norm` e così riproduce esattamente quest'ordine, senza
                # una seconda strada che si può disallineare da questa.
                for _p, _it in enumerate(_order):
                    _it["_norm"] = 1.0 / (1 + _p)
                layers["memory"] = _order
                timings["rerank:gate"] = 1
            else:
                # opinione priva di informazione: si lascia l'ordine corrente
                timings["rerank:gate"] = 0
        except Exception:
            print("ask_brain memory rerank failed:\n" + traceback.format_exc())
        timings["rerank:memory"] = round(time.perf_counter() - _t_rr, 3)

def _fuse_layers(layers: Dict[str, List[Dict]]) -> List[Dict]:
    """Phase 4: per-layer deterministic sort, dedup, prior x recency, global sort. Pure."""
    # graph fires only when the query literally names an entity — a high prior
    # is safe: at most ~10 compact relation facts about explicitly asked things
    # `calendar` ha il prior più alto di tutti, e può permetterselo per lo stesso
    # motivo del grafo: si accende solo quando la domanda nomina un intervallo di
    # date o l'agenda, e in quel caso un evento in quell'intervallo è un
    # riscontro ESATTO, non una somiglianza. Con K=20 il suo primo item vale
    # 1.10/21 × 1.5 (moltiplicatore di recency, massimo perché l'evento è di
    # oggi o futuro) = 0.0786 contro lo 0.0595 del primo documento: su «cosa ho
    # questa settimana» l'appuntamento vero passa davanti al PDF del 2018, che è
    # esattamente il comportamento che mancava. Il tetto di otto eventi
    # (MAX_EVENTS) impedisce che si prenda tutta la risposta.
    PRIORS = {"memory": 1.0, "document": 1.0, "journal": 0.85, "coding_session": 0.7, "knowledge": 1.0, "task": 1.0, "crm": 0.9, "finance": 0.85, "graph": 1.05, "calendar": 1.1}
    K = 20
    now = datetime.now(timezone.utc)
    merged: List[Dict] = []
    for layer, items in layers.items():
        # Ordinamento DETERMINISTICO. Il solo `_norm` non basta: normalise_by_scope
        # porta il primo di ogni scope esattamente a 1.0, quindi in cima al layer
        # c'è sempre un pareggio fra scope. Con la raccolta in parallelo l'ordine
        # di append varia fra una richiesta e l'altra, e un sort stabile su un
        # pareggio conserva quell'ordine: misurato in produzione, due giri
        # identici della stessa query si scambiavano il primo risultato. I
        # criteri di spareggio sono il punteggio grezzo, poi lo scope, poi l'id —
        # arbitrari ma fissi, che è tutto quello che serve.
        items.sort(key=lambda x: (
            -(x.get("_norm") if x.get("_norm") is not None else (x.get("score") or 0)),
            -(x.get("score") or 0),
            x.get("user_id") or "",
            str(x.get("id") or ""),
        ))
        seen, rank = set(), 0
        for it in items:
            # Due chiavi, non una in alternativa all'altra. Prima era
            # `id or text[:60]`, e siccome per le memorie l'`id` c'è SEMPRE (è un
            # UUID mem0) il ripiego sul testo non entrava mai in funzione: di
            # deduplica di contenuto non ce n'era. Misurato su «quando è nata
            # <persona>»: le prime tre memorie erano tre volte la stessa frase
            # 'Nato il <data>' con tre UUID diversi. Ora si scarta se si è già visto
            # l'identificatore OPPURE la stessa frase normalizzata.
            ckey = content_key(it["text"])
            if it.get("id") in seen or (ckey and ckey in seen):
                continue
            if it.get("id"):
                seen.add(it["id"])
            if ckey:
                seen.add(ckey)
            s = PRIORS[layer] / (K + rank + 1)
            if layer == "memory" and it.get("provenance"):
                s *= _prov.weight(it["provenance"])     # SPEC §166
            # recency multiplier ×1.0–1.5; undated items (documents) get the
            # neutral midpoint so they aren't structurally outranked
            mult = 1.25
            if it["date"]:
                try:
                    age = max(0, (now - datetime.fromisoformat(it["date"] + "T00:00:00+00:00")).days)
                    mult = 1 + 0.5 * (0.5 ** (age / 180))
                except (ValueError, TypeError): pass
            s *= mult
            it["rank_score"] = round(s, 6)
            merged.append(it)
            rank += 1
    merged.sort(key=lambda x: x["rank_score"], reverse=True)
    # `_norm` è un dettaglio della fusione, non un campo del contratto
    for it in merged:
        it.pop("_norm", None)
    return merged

@router.post("/v1/ask")
async def ask_brain(req: AskRequest):
    """Unified retrieval: one query fanned out across memories, journal,
    coding sessions (mem0), documents (RAG), SiYuan knowledge, open tasks
    (the person's own store, via brain-assist), Monica CRM contacts, Wealthfolio finance and the live CalDAV
    calendar, merged with rank fusion. Scores live on different scales per
    layer, so fusion is rank-based with layer priors, plus a recency multiplier
    on dated items.

    Otto layer su nove rispondono per SOMIGLIANZA; `calendar` no, risponde per
    intervallo di date, e questo è il punto — vedi `_collect_calendar` per
    perché una domanda come «cosa ho questa settimana» non è risolvibile con
    l'embedding, e cosa restituiva prima che quel layer esistesse.

    I layer vengono raccolti in PARALLELO. Non perché il grosso del tempo sia
    attesa — misurato, non lo è: dei 3,3 s di partenza 3,18 s erano le due
    chiamate a eri-rag-api, ed è lavoro CPU vero (il reranker), tanto che
    lanciarle insieme non guadagnava nulla (3,11 s in parallelo contro 3,18 s
    in sequenza: il cross-encoder si accoda comunque). Il parallelismo serve
    per un'altra ragione, più solida: in sequenza la latenza dell'endpoint è
    la SOMMA dei connettori, quindi un solo connettore lento o al timeout la
    paga per intero ogni query; in parallelo è il massimo, non la somma.

    La risposta espone `timings` (secondi per layer). La diagnosi dei 5,7 s è
    stata fatta a mano una volta; senza questo campo va rifatta a mano ogni
    volta che qualcuno dice che /v1/ask è lento.
    """
    user = norm_user(req.user_id)
    users = _clamp_users(merge_scopes(user)) if req.include_shared else [user]
    layers: Dict[str, List[Dict]] = {"memory": [], "journal": [], "coding_session": [], "document": [], "knowledge": [], "task": [], "crm": [], "finance": [], "graph": [], "calendar": []}
    timings: Dict[str, float] = {}

    cal_win = await _fan_out(req.query, user, users, layers, timings)
    await _collect_graph(req.query, layers, users, user, timings)

    # I layer mem0 sono gli unici in cui una stessa lista mescola i punteggi di
    # ricerche diverse (una per scope): vanno normalizzati prima di ordinarli, o
    # vince chi ha il corpus più grosso (vedi _normalise_by_scope). I documenti
    # ora arrivano da una query sola e portano già il loro `_norm` dall'ordine
    # del reranker; gli altri layer hanno una sorgente sola e il punteggio
    # grezzo è confrontabile con sé stesso.
    for _lay in ("memory", "journal", "coding_session"):
        normalise_by_scope(layers[_lay])

    await _rerank_memories(req.query, layers, timings)

    # SPEC §166: memories and documents retrieved together — numbers that
    # disagree are flagged now (deterministic; ambiguous pairs go to the
    # low-priority LLM lane). On access only, never a sweep.
    if layers["memory"] and layers["document"]:
        _t_cf = time.perf_counter()
        _conflict_check(layers["memory"][:8], layers["document"])
        timings["conflicts"] = round(time.perf_counter() - _t_cf, 3)

    merged = _fuse_layers(layers)
    out = {"query": req.query, "user_id": user, "results": merged[:req.limit],
           "timings": timings}
    # La finestra riconosciuta è la sola cosa che distingue «non hai niente
    # questa settimana» da «non ho capito che stavi chiedendo della settimana».
    # Senza esporla, quella diagnosi va rifatta a mano ogni volta.
    if cal_win:
        out["calendar_window"] = cal_win
    # SPEC §121: a count, a total or «all of them» is not a relevance search.
    # The hits stay (they may still help), the notice says they are partial —
    # for every client, the MCP connector of an external assistant included.
    notice = aggregate_notice(req.query, req.limit)
    if notice:
        out["notice"] = notice
    return out

# ── /v1/ask/answer — sintesi in streaming sopra i risultati di /v1/ask ───────
#
# `/v1/ask` è retrieval puro: fonde i ranking di sette layer e restituisce i
# passaggi. Questo endpoint aggiunge il pezzo che mancava — una risposta scritta
# *sui risultati mostrati*, con i riferimenti alle fonti — e la manda a token a
# token, perché la sintesi di dodici passaggi con un 31B in locale prende
# secondi e una card che resta bianca per cinque secondi viene letta come rotta.
#
# Il contratto è: le fonti arrivano PRIME e complete, la sintesi dopo. Così se
# l'LLM è giù, lento o produce un vuoto, l'interfaccia ha già tutto per mostrare
# «N risultati» con le chip di provenienza — cioè il ripiego che il piano
# descrive (§8.4), servito dallo stesso endpoint invece che da un ramo di codice
# separato che nessuno prova mai.

ANSWER_SYSTEM = (
    "You answer questions using ONLY the numbered excerpts from the user's "
    "personal knowledge base that follow. Rules:\n"
    "- Cite the excerpts you use as [1], [2], … matching their numbers.\n"
    "- If the excerpts do not contain the answer, say so plainly in one "
    "sentence. Do not fill the gap from general knowledge.\n"
    "- Never invent a figure, a date or a name that is not in an excerpt.\n"
    "- Answer in the language of the question.\n"
    "- Be brief: three sentences unless the question needs more.\n"
    # Senza questa riga il modello non sa a chi sta parlando e produce risposte
    # con la condizionale — misurato: «<B> è la partner di <A>. Se tu sei <A>,
    # allora è la tua partner; altrimenti non risultano riferimenti».
    # Il chiamante l'identità la ha, ed è l'unico che la ha.
    "- The excerpts are {who}'s own knowledge base and the question comes from "
    "{who}. Address them in the second person; never hedge about who they are."
)

class AskAnswerRequest(AskRequest):
    # Più basso del `limit` di /v1/ask di proposito: qui i passaggi finiscono in
    # un prompt, e oltre la dozzina il modello inizia a citare il meno
    # pertinente per il gusto di usarlo. Il retrieval resta a `limit`.
    synth_limit: int = Field(default=8, ge=1, le=20)

def _sse(event: dict) -> bytes:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode()

@router.post("/v1/ask/answer")
async def ask_answer(req: AskAnswerRequest):
    """Come /v1/ask, ma seguito da una sintesi in streaming (SSE).

    Eventi, nell'ordine: `sources` (una volta, con i risultati e il tempo di
    retrieval), zero o più `thinking`, zero o più `delta`, e esattamente un
    `done` oppure un `error`. Chi consuma può ignorare tutto tranne `sources` e
    avere già un'interfaccia utile.
    """
    t0 = time.monotonic()
    retrieval = await ask_brain(req)
    results = retrieval["results"]
    took_ms = int((time.monotonic() - t0) * 1000)

    async def stream():
        yield _sse({"type": "sources", "query": req.query,
                    "user_id": retrieval["user_id"],
                    "results": results, "took_ms": took_ms})

        # In pratica raro: la ricerca vettoriale restituisce i vicini più
        # prossimi anche a una query priva di senso, quindi `results` è quasi
        # sempre pieno — a volte di roba irrilevante, che è un problema di
        # retrieval e non di questo endpoint. Il ramo resta perché l'alternativa
        # è mandare un prompt senza estratti, e a quel punto il modello
        # risponderebbe a memoria: esattamente ciò che il prompt vieta.
        if not results:
            yield _sse({"type": "done", "answer": "", "reason": "no_results",
                        "took_ms": took_ms})
            return

        base, key, model = llm_conf()
        if not base or not model:
            yield _sse({"type": "error", "reason": "llm_unconfigured",
                        "message": "No generative model configured"})
            return

        who = (((registry().get("users") or {}).get(retrieval["user_id"]) or {})
               .get("display_name") or retrieval["user_id"].capitalize())
        system = ANSWER_SYSTEM.replace("{who}", who)

        excerpts = []
        for i, r in enumerate(results[:req.synth_limit], 1):
            label = (r.get("meta") or {}).get("title") or r["layer"]
            excerpts.append(f"[{i}] ({label}) {r['text'][:1200]}")
        prompt = f"Question: {req.query}\n\nExcerpts:\n" + "\n\n".join(excerpts)

        answer = []
        thinking = False
        try:
            # Il timeout è per-chunk (`read`), non totale: un timeout totale
            # taglierebbe una risposta lunga a metà proprio quando il modello
            # sta funzionando. `connect` corto perché LiteLLM è nella stessa
            # rete Docker: se non risponde subito, non risponderà.
            timeout = httpx.Timeout(connect=5.0, read=120.0, write=10.0, pool=5.0)
            async with httpx.AsyncClient(timeout=timeout) as c:
                async with c.stream(
                    "POST", f"{base}/chat/completions",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"model": model, "stream": True, "temperature": 0.2,
                          # Generoso di proposito. Gemma 4 31B è un modello di
                          # ragionamento: emette `reasoning_content` prima di
                          # `content`, e i due condividono il budget. Con un
                          # max_tokens stretto il ragionamento se lo mangia
                          # tutto e `content` esce VUOTO — nessun errore, solo
                          # una risposta che non c'è. È la stessa trappola
                          # documentata per Qwopus in CLAUDE.md.
                          "max_tokens": 2000,
                          "messages": [{"role": "system", "content": system},
                                       {"role": "user", "content": prompt}]},
                ) as resp:
                    if resp.status_code != 200:
                        body = (await resp.aread()).decode(errors="replace")[:300]
                        yield _sse({"type": "error", "reason": "llm_http",
                                    "message": f"{resp.status_code}: {body}"})
                        return
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if payload == "[DONE]":
                            break
                        try:
                            delta = json.loads(payload)["choices"][0]["delta"]
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue
                        # `reasoning_content` NON si concatena alla risposta:
                        # è il monologo del modello e mostrarlo come risposta è
                        # il modo più rapido di rendere inutile la card. Diventa
                        # invece lo stato "pensa" dell'interfaccia, che è
                        # informazione vera: sta lavorando, non è bloccato.
                        if delta.get("reasoning_content") and not thinking:
                            thinking = True
                            yield _sse({"type": "thinking"})
                        chunk = delta.get("content")
                        if chunk:
                            answer.append(chunk)
                            yield _sse({"type": "delta", "text": chunk})
        except (httpx.HTTPError, asyncio.TimeoutError) as e:
            yield _sse({"type": "error", "reason": "llm_unreachable",
                        "message": f"{type(e).__name__}: {e}"})
            return

        text = "".join(answer).strip()
        if not text:
            # Distinto da `no_results`: qui le fonti ci sono e il modello ha
            # risposto, ma di risposta non è arrivato nulla — quasi sempre tutto
            # budget speso in ragionamento. Dirlo esplicitamente evita che
            # l'interfaccia mostri una card vuota indistinguibile da un successo.
            yield _sse({"type": "error", "reason": "empty_answer",
                        "message": "Model produced no content (reasoning only)"})
            return
        yield _sse({"type": "done", "answer": text, "took_ms": took_ms})

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-store",
        # nginx bufferizza per default e un proxy che bufferizza annulla lo
        # streaming: la risposta arriverebbe tutta insieme alla fine. La
        # location dedicata in mem0-dashboard/nginx.conf ha già
        # `proxy_buffering off`, questo header è la cintura per ogni altro
        # proxy davanti (è la convenzione che nginx stesso rispetta).
        "X-Accel-Buffering": "no",
    })
