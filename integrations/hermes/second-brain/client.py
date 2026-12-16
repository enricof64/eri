# SPDX-License-Identifier: MPL-2.0
"""Unico punto che parla HTTP con eri-brain-api.

Se un endpoint del brain cambia, si tocca solo questo file. Il circuit breaker
si apre sui guasti di trasporto/5xx, NON sui 4xx: un 404 e' una nostra richiesta
sbagliata, non un brain giu', e non deve zittire il provider per due minuti.

Endpoint usati (tutti di eri-brain-api, nessuno legacy): GET/POST /v1/memories/,
POST /v1/ask, GET /v1/location/current, POST /v1/sessions/.
"""
import logging
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

BREAKER_THRESHOLD = 5
BREAKER_COOLDOWN_SECS = 120

# Firma di provenienza su TUTTO cio' che questo plugin scrive nel brain: e' cio'
# che permette di contare a posteriori cosa ha prodotto il provider e di
# distinguerlo dagli altri scrittori (MCP, ingest, dashboard).
SOURCE_UI = "hermes"

# La scrittura del log di sessione e' l'unica chiamata che manda un payload
# grande (fino a 20.000 caratteri) e ha un costo che cresce con la taglia: vedi
# la misura nella docstring di save_session.
SESSION_WRITE_TIMEOUT_SECS = 60.0


class CircuitOpen(RuntimeError):
    """Il breaker e' aperto: non si tenta nemmeno la chiamata."""


class BrainClient:
    def __init__(self, base_url: str, token: str, timeout: float = 10.0, session=None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._headers = {"Authorization": "Bearer " + token,
                         "Content-Type": "application/json"}
        if session is None:
            import requests
            session = requests.Session()
        self._session = session
        self._failures = 0
        self._opened_at = 0.0

    # -- breaker ----------------------------------------------------------
    def _breaker_open(self) -> bool:
        if self._failures < BREAKER_THRESHOLD:
            return False
        if time.time() - self._opened_at > BREAKER_COOLDOWN_SECS:
            self._failures = 0
            return False
        return True

    def _ok(self) -> None:
        self._failures = 0

    def _ko(self) -> None:
        self._failures += 1
        if self._failures == BREAKER_THRESHOLD:
            self._opened_at = time.time()
            logger.warning("second-brain: breaker aperto per %ss", BREAKER_COOLDOWN_SECS)

    # -- trasporto --------------------------------------------------------
    def _call(self, method: str, path: str, timeout: Optional[float] = None, **kw) -> Any:
        if self._breaker_open():
            raise CircuitOpen("brain non raggiungibile, breaker aperto")
        try:
            resp = self._session.request(
                method, self.base_url + path,
                headers=self._headers, timeout=timeout or self.timeout, **kw
            )
        except Exception:
            self._ko()
            raise
        if 500 <= resp.status_code < 600:
            self._ko()
            raise RuntimeError("brain %s su %s" % (resp.status_code, path))
        if not resp.ok:
            # errore nostro: non conta per il breaker
            raise RuntimeError("brain %s su %s" % (resp.status_code, path))
        self._ok()
        return resp.json()

    @staticmethod
    def _as_list(payload: Any) -> List[dict]:
        if isinstance(payload, list):
            return payload
        for k in ("results", "memories", "items"):
            v = payload.get(k) if isinstance(payload, dict) else None
            if isinstance(v, list):
                return v
        return []

    # -- API ---------------------------------------------------------------
    # quante memorie chiedere al server quando si filtra per categoria: vedi sotto
    CATEGORY_FETCH_LIMIT = 500

    def list_memories(self, user_id: str, category: Optional[str] = None,
                      limit: int = 50) -> List[dict]:
        """Elenca le memorie di uno scope, eventualmente filtrate per categoria.

        CORREZIONE 2026-07-30 (difetto trovato seminando il soul): il server
        applica `limit` **PRIMA** del filtro `category`. Misurato su uno scope
        agente (160 memorie, 4 con category=soul):
            limit=15 -> 0 soul     limit=20 -> 3 soul     limit=500 -> 4 soul
        Quindi la chiamata originale con `limit=15` restituiva ZERO memorie soul e
        il soul non sarebbe MAI comparso nel prompt: guasto totale e silenzioso.

        Rimedio: quando si filtra per categoria si chiede un lotto ampio al server
        e si taglia a `limit` in locale, dopo il filtro.
        """
        richiesto = self.CATEGORY_FETCH_LIMIT if category else limit
        params: Dict[str, Any] = {"user_id": user_id, "limit": richiesto}
        if category:
            params["category"] = category
        out = self._as_list(self._call("GET", "/v1/memories/", params=params))
        return out[:limit] if category else out

    def add_memory(self, text: str, user_id: str, category: Optional[str] = None,
                   fact_key: Optional[str] = None,
                   tags: Optional[List[str]] = None) -> dict:
        """Scrive una memoria.

        CORREZIONE 2026-07-30 (contratto verificato sull'API reale, lo schema
        `AddRequest`): il campo richiesto e' **`messages`** (array in formato
        mem0), NON `text`. E **`fact_key` non esiste al primo livello**: va in
        `metadata`, come confermato dall'endpoint /v1/memories/fact-keys che
        elenca chiavi tipo `salary_gross_annual`. La versione precedente inviava
        `{"text": ..., "fact_key": ...}` e veniva rifiutata: ogni scrittura
        finiva nello spool e nessun fatto arrivava nel brain.

        `infer: False` e' deliberato: il fatto e' GIA' distillato da distill.py,
        e lasciare che mem0 rifaccia l'estrazione col suo LLM lo riscriverebbe,
        perdendo la formulazione scelta e potenzialmente il fact_key.

        `source_ui` (aggiunto 2026-08-01): va SEMPRE, anche senza fact_key. Prima
        lo mandava solo `save_session`, quindi i fatti distillati da questo plugin
        finivano indistinguibili dalle centinaia di memorie senza provenienza gia'
        nel brain — e non c'era modo di rispondere alla domanda piu' ovvia,
        "quanto sta effettivamente producendo il provider?". Sta in `metadata`
        come `fact_key`, perche' il primo livello dello schema non lo prevede.
        """
        body: Dict[str, Any] = {
            "messages": [{"role": "user", "content": text}],
            "user_id": user_id,
            "infer": False,
            "metadata": {"source_ui": SOURCE_UI},
        }
        if category:
            body["category"] = category
        if tags:
            body["tags"] = tags
        if fact_key:
            body["metadata"]["fact_key"] = fact_key
        return self._call("POST", "/v1/memories/", json=body)

    def ask(self, query: str, user_id: str) -> List[dict]:
        """Recupero unificato multi-layer. Restituisce i risultati GREZZI.

        CORREZIONE 2026-07-30 (difetto trovato provando contro il brain reale):
        /v1/ask NON restituisce prosa. La forma verificata e'
          {"query": ..., "user_id": ..., "results": [...], "timings": {...}}
        e ogni elemento di `results` ha layer/text/score/rank_score/date/user_id.
        La versione precedente cercava un campo "answer" inesistente e quindi
        restituiva SEMPRE stringa vuota, in silenzio: il prefetch non avrebbe mai
        funzionato. La prosa la produce /v1/ask/answer (SSE), che non usiamo:
        e' piu' lento e misura error: empty_answer ~1 volta su 3.

        La formattazione sta in context.py: qui si restituiscono dati.
        """
        payload = self._call("POST", "/v1/ask", json={"query": query, "user_id": user_id})
        if not isinstance(payload, dict):
            return []
        # `timings` e' in SECONDI (verificato: _fanout_wall 1.532, rerank:memory
        # 0.406). Loggarlo e' il modo per tarare il budget del prefetch su dati
        # reali invece che a intuito.
        wall = (payload.get("timings") or {}).get("_fanout_wall")
        if wall is not None:
            try:
                logger.info("second-brain: /v1/ask fanout %.2fs", float(wall))
            except (TypeError, ValueError):
                pass
        results = payload.get("results")
        return results if isinstance(results, list) else []

    def current_location(self, user_id: str,
                         timeout: float = 2.0) -> Optional[dict]:
        """Ultimo punto GPS noto di uno scope. `None` quando non c'e' nulla da dire.

        Restituisce None invece di sollevare perche' per questo dato "assente" e'
        un esito NORMALE, non un guasto: chi non ha un token Dawarich (il server
        risponde 404 `no Dawarich token for '...'`, non un 503) non avra' mai
        una posizione, e
        un'eccezione a ogni sessione riempirebbe i log di rumore. Il chiamante non
        deve distinguere fra "niente token", "nessun punto" e "Dawarich giu'":
        in tutti e tre i casi la risposta e' la stessa, nessuna riga nel prompt.

        Il timeout e' volutamente molto piu' stretto dei 10s di default: questa
        chiamata sta dentro il calcolo del blocco di sessione, che ha gia' il suo
        budget d'attesa (BLOCK_WAIT_SECS), e una posizione non vale un turno lento.
        """
        try:
            payload = self._call("GET", "/v1/location/current",
                                 params={"user_id": user_id}, timeout=timeout)
        except Exception as e:
            logger.info("second-brain: posizione non disponibile per %s (%s)",
                        user_id, e)
            return None
        if not isinstance(payload, dict) or not payload.get("found"):
            return None
        return payload

    def save_session(self, session_id: str, summary: str, user_id: str,
                     session_type: str = "hermes_chat") -> dict:
        """Registra il log di una conversazione. Sempre POST, mai update.

        CORREZIONE 2026-07-30 (contratto verificato): lo schema `SessionRequest`
        richiede **`project`** e **`summary`**, e **non esiste un campo `type`**.
        Il tipo si esprime col `project` e coi `tags`, che il brain salva in
        `metadata` — verificato su un record reale:
        `metadata: {project: '<progetto>', tags: ['coding'], source_ui: '...'}`.
        Un `project` distinto e' cio' che tiene queste sessioni fuori da
        `recall_coding_sessions`, che Claude Code interroga a ogni avvio.

        Perche' NON c'e' un upsert: `PATCH /v1/sessions/{id}` esiste ma il suo
        body e' `SessionPatch(project)` e la descrizione e' "Update Session
        Project" — **rietichetta il progetto, non aggiorna il riassunto**, e
        vuole l'id interno del brain, non il nostro session_id (misurato: 404).
        Il disegno originale "POST poi PATCH" non e' supportato. E non serve:
        `on_session_end` scatta ai confini di sessione, una volta sola. Quindi
        una sola POST, e via la complessita' del tracciamento.

        TIMEOUT DEDICATO (2026-08-01, misurato: e' la causa reale per cui la coda
        si e' bloccata due volte oggi). Il costo di questa POST cresce ripido con
        la lunghezza del riassunto, che qui e' un log di conversazione clippato a
        20.000 caratteri — cioe' il caso NORMALE per una chat WhatsApp lunga:
            summary  2.000 char -> 0,2 s
            summary 10.000 char -> 0,7 s
            summary 20.000 char -> 10,7 s
        Col timeout generale di 10 s la sessione piena sforava SEMPRE. E il modo
        in cui sforava e' il peggiore: eri-brain-api la scrive comunque (impiega 10,7 s
        e risponde 200), ma noi abbiamo gia' mollato, quindi la voce torna in coda
        e al giro dopo si riscrive la stessa sessione. Non un guasto raro: un
        guasto sistematico per ogni conversazione lunga, con duplicati al seguito.
        60 s da' margine abbondante; questa chiamata gira in un thread demone
        fuori dagli hook, quindi non fa aspettare nessuno.
        """
        body: Dict[str, Any] = {
            "project": session_type,      # es. "hermes_chat"
            "summary": summary,
            "user_id": user_id,
            "tags": [session_type],
            "source_ui": SOURCE_UI,
            "session_id": session_id,
            # campo dichiarato da SessionRequest (eri-brain-api): dice "conversazione,
            # non sessione di codice" direttamente, senza dedurlo da `project`
            "session_type": session_type,
        }
        return self._call("POST", "/v1/sessions/", json=body,
                          timeout=SESSION_WRITE_TIMEOUT_SECS)
