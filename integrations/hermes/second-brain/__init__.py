# SPDX-License-Identifier: MPL-2.0
"""Memory provider Second Brain per Hermes.

Adattatore fra gli hook dell'ABC MemoryProvider e il Second Brain. La logica sta
nei moduli accanto: qui dentro solo cablaggio e la disciplina degli errori.

REGOLA: nessuna eccezione esce da un hook. Girano nel ciclo dei turni di Hermes,
quindi un'eccezione non catturata rompe la conversazione, non solo la memoria.

Nessun valore legato a un'installazione: indirizzo, token, scope, modello di
distillazione e cartella dei dati arrivano tutti dalla configurazione (env o
`$HERMES_HOME/.env`, vedi envfile.py e il README).
"""
import datetime
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

try:  # dentro Hermes
    from agent.memory_provider import MemoryProvider
except Exception:  # nei test unitari
    class MemoryProvider(object):  # type: ignore
        pass

from .client import BrainClient
from .context import build_prompt_block, format_location, format_recall, is_noise
from .distill import extract_facts, pick_content
from .envfile import default_home
from .envfile import get as cfg
from .identity import Scope, load_mapping, resolve
from .spool import Spool

logger = logging.getLogger(__name__)

SOUL_CATEGORY = "soul"

# Questi tre sono i VALORI DI DEFAULT delle manopole d'attesa. Ognuno e'
# sovrascrivibile dal `.env`, e la lettura passa da `cfg()` in `initialize()` —
# NON da `os.environ` qui a import time.
#
# PERCHE' (correzione 2026-08-01): Hermes non esporta il `.env` in `os.environ`
# — e' lo stesso buco che ha fatto nascere `envfile.py`, verificato leggendo
# `/proc/<pid>/environ` del gateway, dove il token non compare. Lette
# da `os.environ` queste tre manopole erano quindi INSCRIVIBILI: metterle nel
# `.env` non aveva alcun effetto e non produceva alcun avviso. Difetto armato ma
# non innescato, perche' oggi nessuna delle tre e' impostata.
#
# /v1/ask misurato in produzione su 7 query reali: 1,10 / 1,32 / 1,45 / 2,34 /
# 2,35 / 2,60 / 3,25 s (include il cross-encoder sul layer memorie, +0,5/+1,0 s).
# Alcune sforano i 3s, quindi il ripiego "procedi senza" e' un percorso CALDO,
# non un caso limite. Mitigazione strutturale: queue_prefetch parte DOPO il turno
# precedente, quindi normalmente il risultato e' pronto molto prima che serva —
# l'attesa morde solo al primo turno. Configurabile per poter misurare.
PREFETCH_WAIT_SECS = 5.0
BLOCK_WAIT_SECS = 2.0
# Budget della sola chiamata alla posizione. Stretto di proposito: gira in
# parallelo alle liste di memorie dentro _compute_block, quindi normalmente non
# aggiunge NIENTE al tempo di avvio (la lista da limit=1000 di uno scope grande ne dura
# molto di piu'); se pero' eri-brain-api impiantasse, questo e' il tetto oltre il quale
# il blocco parte senza la riga invece di far aspettare il primo turno.
LOCATION_TIMEOUT_SECS = 2.5
DISTILL_MAX_TOKENS = 3072


def _secondi(nome: str, default: float, hermes_home: Optional[str] = None) -> float:
    """Legge una manopola d'attesa dalla configurazione vera (env + .env).

    Un valore illeggibile non deve spegnere il provider: si tiene il default e si
    lascia detto perche', altrimenti un refuso nel `.env` diventerebbe l'ennesimo
    guasto muto — esattamente quello che questa correzione elimina.
    """
    grezzo = cfg(nome, "", hermes_home=hermes_home).strip()
    if not grezzo:
        return default
    try:
        return float(grezzo)
    except ValueError:
        logger.warning("second-brain: %s=%r non e' un numero, resta %.1fs",
                       nome, grezzo, default)
        return default


# File di traccia: None = spento (default). Lo accende SECOND_BRAIN_TRACE=1 in
# initialize(), dentro la cartella dei dati del plugin.
_TRACE_FILE: Optional[Path] = None


def _trace(msg: str) -> None:
    """Traccia su file gli eventi di ciclo di vita, se accesa.

    PERCHE': il root logger del gateway e' a WARNING, quindi i logger.info di un
    plugin sono invisibili e un provider che non viene mai invocato e'
    indistinguibile da uno che funziona in silenzio. Questo file da' la verita'
    a terra, indipendente dalla configurazione di logging. Spenta di default
    perche' contiene identificativi di piattaforma e `chat_id`.
    """
    f = _TRACE_FILE
    if f is None:
        return
    try:
        if f.exists() and f.stat().st_size > 1_000_000:
            f.write_text("")   # tetto: 1 MB
        with f.open("a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (datetime.datetime.now().isoformat(timespec="seconds"), msg))
    except Exception:
        pass


def _guard(default=None):
    """Decoratore: nessuna eccezione esce dagli hook."""
    def deco(fn):
        def wrapper(self, *a, **kw):
            try:
                return fn(self, *a, **kw)
            except Exception:
                logger.warning("second-brain: %s fallito", fn.__name__, exc_info=True)
                return default
        wrapper.__name__ = fn.__name__
        return wrapper
    return deco


class SecondBrainMemoryProvider(MemoryProvider):
    def __init__(self):
        self._client: Optional[BrainClient] = None
        self._mapping: Dict[str, Any] = {}   # caricata in initialize()
        self._complete = None
        self._scope: Scope = Scope((), None, True, False)
        self._session_id = ""
        self._spool: Optional[Spool] = None
        # `ask()` restituisce una LISTA di risultati, non prosa: vedi client.ask
        self._prefetched: List[dict] = []
        self._prefetch_query: str = ""
        self._prefetch_done = threading.Event()
        # il blocco di prompt e' statico per sessione: si calcola UNA volta in
        # background e si serve dalla cache. Motivo: il primo token di Hermes
        # arriva dopo ~7,9s misurati, e system_prompt_block() sta sul percorso
        # di assemblaggio del prompt — non deve aggiungere round-trip HTTP.
        self._block = ""
        self._block_ready = threading.Event()
        self._location = ""     # riga gia' formattata, "" = nessuna posizione
        self._soul_scope = ""   # scope agente con le memorie `soul`, "" = nessuno
        # attese: i default valgono finche' initialize() non legge il .env, cosi'
        # anche un provider costruito e non inizializzato ha budget sensati
        self._prefetch_wait = PREFETCH_WAIT_SECS
        self._block_wait = BLOCK_WAIT_SECS
        self._location_timeout = LOCATION_TIMEOUT_SECS

    # -- identita' del provider -------------------------------------------
    @property
    def name(self) -> str:
        return "second-brain"

    def is_available(self) -> bool:
        # niente rete qui (contratto di Hermes): solo configurazione presente
        return bool(self._client or (cfg("SECOND_BRAIN_URL")
                                     and cfg("SECOND_BRAIN_TOKEN")))

    def unavailable_reason(self) -> str:
        return ("set SECOND_BRAIN_URL and SECOND_BRAIN_TOKEN in the environment "
                "or in $HERMES_HOME/.env")

    def get_tool_schemas(self) -> List[Dict[str, Any]]:
        # nessun tool nativo: l'MCP del Second Brain resta la memoria volontaria
        return []

    # -- ciclo di vita -----------------------------------------------------
    def initialize(self, session_id: str, **kwargs) -> None:
        global _TRACE_FILE
        self._session_id = session_id
        home_cfg = kwargs.get("hermes_home") or default_home()
        if not self._mapping:
            self._mapping = load_mapping(cfg("SECOND_BRAIN_SCOPE_MAP",
                                             hermes_home=home_cfg))
        if self._client is None:
            self._client = BrainClient(
                cfg("SECOND_BRAIN_URL", hermes_home=home_cfg),
                cfg("SECOND_BRAIN_TOKEN", hermes_home=home_cfg),
            )
        if self._complete is None:
            self._complete = self._llm_complete
        self._prefetch_wait = _secondi("SECOND_BRAIN_PREFETCH_WAIT",
                                       PREFETCH_WAIT_SECS, home_cfg)
        self._block_wait = _secondi("SECOND_BRAIN_BLOCK_WAIT",
                                    BLOCK_WAIT_SECS, home_cfg)
        self._location_timeout = _secondi("SECOND_BRAIN_LOCATION_TIMEOUT",
                                          LOCATION_TIMEOUT_SECS, home_cfg)
        self._soul_scope = cfg("SECOND_BRAIN_SOUL_SCOPE", hermes_home=home_cfg).strip()
        # I dati del runtime (lo spool con le conversazioni GREZZE, la traccia)
        # stanno in una cartella di dati, NON accanto ai sorgenti del plugin: chi
        # installa con un link simbolico al repository non deve ritrovarseli in
        # un `git add`.
        dati = Path(cfg("SECOND_BRAIN_DATA_DIR", hermes_home=home_cfg)
                    or Path(home_cfg) / "second-brain")
        self._spool = Spool(dati / "spool.jsonl")
        if cfg("SECOND_BRAIN_TRACE", hermes_home=home_cfg).strip() in ("1", "true", "yes"):
            try:
                dati.mkdir(parents=True, exist_ok=True)
                _TRACE_FILE = dati / "trace.log"
            except Exception:
                _TRACE_FILE = None
        self._scope = resolve(kwargs.get("user_id"),
                              kwargs.get("agent_context", "primary"),
                              self._mapping,
                              platform=kwargs.get("platform"),
                              chat_id=kwargs.get("chat_id"))
        logger.info("second-brain: platform=%s scope read=%s write=%s soul_write=%s",
                    kwargs.get("platform"), self._scope.read_users,
                    self._scope.write_user, self._scope.soul_write)
        _trace("initialize session=%s platform=%s chat_id=%s mappa=%d scope_read=%s write=%s"
               % (session_id, kwargs.get("platform"), kwargs.get("chat_id"),
                  len(self._mapping), self._scope.read_users, self._scope.write_user))
        # il blocco di prompt si calcola subito, fuori dal percorso caldo
        self._block_ready.clear()
        threading.Thread(target=self._compute_block, daemon=True).start()
        # riprende il lavoro lasciato in sospeso da una sessione precedente
        threading.Thread(target=self._flush_spool, daemon=True).start()

    def _llm_complete(self, prompt: str) -> str:
        """Chiamata a LiteLLM per la distillazione. Gestisce i reasoning model.

        Qualunque endpoint OpenAI-compatibile (LiteLLM, vLLM, Ollama, ...).
        Endpoint e modello arrivano SEMPRE dalla configurazione: senza
        SECOND_BRAIN_LLM_URL e SECOND_BRAIN_LLM_MODEL la distillazione e'
        disattivata e non si scrive nulla.
        """
        url = cfg("SECOND_BRAIN_LLM_URL").rstrip("/")
        model = cfg("SECOND_BRAIN_LLM_MODEL").strip()
        if not url or not model:
            logger.info("second-brain: SECOND_BRAIN_LLM_URL/_MODEL non "
                        "configurate, distillazione disattivata")
            return ""
        import requests  # solo qui: a distillazione spenta non serve
        # max_tokens generoso NON per avidita' ma perche' il modello e' un
        # reasoning model: consuma il budget in reasoning_content e con un tetto
        # basso `content` esce VUOTO. Misurato: a 1024 il content e' 0 caratteri.
        try:
            max_tokens = int(cfg("SECOND_BRAIN_LLM_MAX_TOKENS") or DISTILL_MAX_TOKENS)
        except ValueError:
            max_tokens = DISTILL_MAX_TOKENS
        body = {"model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
                "max_tokens": max_tokens}
        headers = {"Content-Type": "application/json"}
        key = cfg("SECOND_BRAIN_LLM_API_KEY")
        if key:
            headers["Authorization"] = "Bearer " + key
        r = requests.post(url + "/chat/completions", json=body,
                          headers=headers, timeout=180)
        r.raise_for_status()
        return pick_content(r.json()["choices"][0]["message"])

    # -- lettura -----------------------------------------------------------
    def _location_user(self) -> str:
        """Di CHI possiamo mettere la posizione in questo blocco, se di nessuno "".

        La posizione e' il dato piu' sensibile che questo plugin tocca: dice dove
        si trova fisicamente una persona, adesso. Percio' non si deduce: compare
        solo se la voce della mappa per questa identita' la concede con
        `location_user`, e quel profilo e' fra i suoi `read_users` (vedi
        identity.resolve). Identita' sconosciuta, gruppo senza concessione,
        piattaforma senza mittente: nessuna posizione.
        """
        return self._scope.location_user or ""

    def _fetch_location(self) -> None:
        """Prende la posizione e la formatta. Non solleva mai: al peggio "".

        Sta in un thread suo dentro _compute_block e non in serie, perche' il
        blocco e' gia' il percorso lento della sessione e la posizione non deve
        allungarlo: cosi' costa il massimo fra le due attese, non la somma.
        """
        try:
            u = self._location_user()
            if not u:
                return
            loc = self._client.current_location(u, timeout=self._location_timeout)
            self._location = format_location(loc, u)
        except Exception:
            # qualunque guasto degrada a "niente riga posizione", mai a un blocco
            # mancante: senza posizione il blocco resta utile, senza blocco no
            logger.info("second-brain: posizione non inclusa nel blocco",
                        exc_info=True)
            self._location = ""

    def _compute_block(self) -> None:
        """Calcola il blocco di prompt. Girato in un thread da initialize()."""
        self._location = ""
        posizione = threading.Thread(target=self._fetch_location, daemon=True)
        posizione.start()
        try:
            soul = []
            if self._scope.soul_read and self._soul_scope:
                soul = self._client.list_memories(
                    self._soul_scope, category=SOUL_CATEGORY, limit=15)
            # Preferire il [Persona] CURATO alle "10 piu' recenti": recente non
            # vuol dire importante. Il brain mantiene per ogni scope un riassunto
            # L3 che inizia con "[Persona", ed e' incomparabilmente meglio di dieci
            # memorie casuali su integratori e pancake mix (misurato sul campo).
            persona: List[dict] = []
            for u in self._scope.read_users:
                # limit ampio: su uno scope da 778 memorie il [Persona] NON e' fra
                # le 100 piu' recenti, e si ripiegava sulla trivia. Costa una
                # chiamata grossa, ma gira una volta per sessione in background.
                recenti = self._client.list_memories(u, limit=1000)
                curato = [m for m in recenti
                          if str(m.get("memory") or m.get("text") or "").startswith("[Persona")]
                persona.extend(curato[:1] if curato else recenti[:6])
        except Exception:
            logger.warning("second-brain: memorie non caricate per il blocco",
                           exc_info=True)
            soul, persona = [], []
        # `join` con tetto: se il thread della posizione e' ancora appeso si tira
        # dritto e il blocco esce senza quella riga. Il thread e' demone, quindi
        # una richiesta appesa non trattiene il processo.
        posizione.join(self._location_timeout)
        try:
            self._block = build_prompt_block(soul, persona,
                                             location=self._location)
        except Exception:
            logger.warning("second-brain: blocco di prompt non calcolato",
                           exc_info=True)
            self._block = ""
        finally:
            self._block_ready.set()

    @_guard(default="")
    def system_prompt_block(self) -> str:
        """Serve la cache. Non fa I/O: sta sul percorso di assemblaggio del
        prompt, dove ogni round-trip si somma agli ~8s di primo token.

        Se il calcolo non e' ancora pronto attende al massimo _block_wait e
        poi restituisce stringa vuota: meglio un turno senza contesto che un
        turno lento. Dal secondo turno la cache c'e' sempre.
        """
        self._block_ready.wait(self._block_wait)
        _trace("system_prompt_block -> %d char (posizione: %s)"
               % (len(self._block), "si" if self._location else "no"))
        return self._block

    @_guard(default="")
    def prefetch(self, query: str, *, session_id: str = "") -> str:
        """Consuma il risultato preparato dal turno precedente.

        Il log del ripiego non e' decorativo: e' il modo per sapere quanto spesso
        scatta davvero e decidere se alzare il budget o spegnere il rerank con
        ASK_RERANK_MEMORIES=0 su eri-brain-api.
        """
        # 2026-08-18 — Il preparato serve solo se riguarda QUESTA domanda.
        # Prima si consumava sempre il risultato messo in coda dal turno
        # precedente: al primo turno non c'era nulla (e su WhatsApp molti scambi
        # sono un turno solo, quindi sempre a freddo) e dal secondo in poi il
        # contesto era quello della domanda PRECEDENTE. Misurato nei log: 113
        # "turno senza contesto", 56 dei quali in conversazioni vere.
        # Ora: se il preparato non corrisponde, si interroga il Brain adesso.
        # Costa ~2,7s a caldo (misurato) su una risposta che con reasoning xhigh
        # ne dura decine: si paga poco e si ottiene il contesto GIUSTO.
        attuale = (query or "").strip()
        atteso = getattr(self, "_prefetch_query", "")
        if attuale and attuale != atteso:
            _trace("prefetch: preparato per un'altra domanda, ricalcolo ora")
            self.queue_prefetch(attuale, session_id=session_id)
        if not self._prefetch_done.wait(self._prefetch_wait):
            logger.info("second-brain: prefetch oltre %ss, turno senza contesto",
                        self._prefetch_wait)
            return ""
        out = self._prefetched
        self._prefetched = []
        self._prefetch_done.clear()
        testo = format_recall(out)
        # gli scartati si contano a parte per poter MISURARE quanto rumore arriva
        # ancora dal brain: se un giorno tornano a zero, il filtro a valle si puo'
        # togliere sapendo perche', invece che per impressione
        scartati = sum(1 for h in out if is_noise(h))
        _trace("prefetch -> %d hit (%d scartati come rumore), %d char"
               % (len(out), scartati, len(testo)))
        return testo

    @_guard()
    def queue_prefetch(self, query: str, *, session_id: str = "") -> None:
        """Prepara in background il recall per il turno SUCCESSIVO."""
        if not self._scope.read_users or not query.strip():
            return
        self._prefetch_done.clear()
        self._prefetch_query = query.strip()
        user = self._scope.read_users[0]

        def worker():
            try:
                self._prefetched = self._client.ask(query, user)
            except Exception:
                self._prefetched = []
            finally:
                self._prefetch_done.set()

        threading.Thread(target=worker, daemon=True).start()

    # -- scrittura ---------------------------------------------------------
    def _write_fact(self, text: str, user_id: str, category: str,
                    fact_key: str) -> None:
        payload = {"text": text, "user_id": user_id, "category": category,
                   "fact_key": fact_key}
        try:
            self._client.add_memory(**payload)
        except Exception:
            logger.info("second-brain: scrittura in spool")
            if self._spool:
                self._spool.append({"kind": "memory", **payload})

    @_guard()
    def _flush_spool(self) -> None:
        """Drena la coda. Due tipi di voce, entrambi idempotenti grazie a fact_key.

        `memory`          -> un fatto gia' distillato, da riscrivere
        `pending_session` -> una conversazione grezza da distillare E scrivere.
                             Esiste perche' la distillazione costa ~15s e non puo'
                             stare dentro on_session_end (vedi la sua docstring).
        """
        if not self._spool:
            return

        def send(entry):
            # `.get` e NON `.pop`: vedi la docstring di Spool.drain. Togliere qui
            # `kind` significava restituire allo spool una voce mutilata quando la
            # scrittura falliva, e da li' la coda non ripartiva piu'.
            kind = entry.get("kind", "memory")
            if kind == "memory":
                self._client.add_memory(**{k: v for k, v in entry.items()
                                           if k != "kind"})
            elif kind == "pending_session":
                self._process_session(entry["messages"], entry["user_id"],
                                      entry.get("session_id", ""))

        def bloccata(entry, tentativi, exc):
            # PERCHE': prima si tracciava solo `if n:`, cioe' proprio nel caso
            # interessante — coda ferma, n=0 — non si scriveva NIENTE. Un guasto
            # perpetuo e muto e' indistinguibile da una coda vuota. Qui la traccia
            # esce quando la coda NON drena, che e' quando serve leggerla.
            _trace("spool BLOCCATO: voce kind=%s ferma da %d tentativi (%s: %s)"
                   % (entry.get("kind", "<SENZA kind>"), tentativi,
                      type(exc).__name__, exc))

        n = self._spool.drain(send, on_stuck=bloccata)
        if n:
            _trace("spool drenato: %d voci" % n)

    def _process_session(self, messages: List[Dict[str, Any]], user_id: str,
                         session_id: str) -> None:
        """Distilla e scrive. Lento (~15s): gira SEMPRE fuori dagli hook."""
        fatti = extract_facts(messages, self._complete)
        _trace("distillati %d fatti per sessione %s" % (len(fatti), session_id))
        for f in fatti:
            self._client.add_memory(f.text, user_id, f.category, f.fact_key)
        self._client.save_session(session_id, self._render_log(messages),
                                  user_id, session_type="hermes_chat")
        _trace("scritti %d fatti + log per %s" % (len(fatti), session_id))

    @_guard(default="")
    def on_pre_compress(self, messages: List[Dict[str, Any]]) -> str:
        """Salva i fatti prima che il contesto venga scartato, e li restituisce
        cosi' il compressore li preserva anche nel riassunto."""
        _trace("on_pre_compress %d messaggi, write_user=%s"
               % (len(messages), self._scope.write_user))
        if not self._scope.write_user:
            return ""
        facts = extract_facts(messages, self._complete)
        if not facts:
            return ""
        for f in facts:
            self._write_fact(f.text, self._scope.write_user, f.category, f.fact_key)
        return "Durable facts extracted and saved:\n" + "\n".join(
            "- " + f.text for f in facts)

    @_guard()
    def on_session_end(self, messages: List[Dict[str, Any]]) -> None:
        """Persiste la conversazione e RITORNA SUBITO.

        PERCHE' (misurato 2026-07-30, e' costato una prova fallita): questo hook
        gira nel ThreadPoolExecutor a singolo worker dei confini di sessione
        (`MemoryManager.commit_session_boundary_async`). La distillazione costa
        ~15s di chiamata LLM: tenendola qui dentro, alla chiusura dell'executor
        il lavoro veniva abbandonato a metà **senza eccezione e senza log** —
        la traccia si fermava su "fatti distillati" e nel brain non arrivava nulla.

        Ora: si scrive la conversazione grezza nello spool (istantaneo, su disco
        locale) e si lascia a un thread demone il lavoro lento. Se il processo
        muore prima che finisca, la voce resta nello spool e viene ripresa al
        prossimo `initialize()`. Nessuna perdita.
        """
        _trace("on_session_end %d messaggi, write_user=%s"
               % (len(messages), self._scope.write_user))
        if not self._scope.write_user:
            return
        if self._spool:
            self._spool.append({
                "kind": "pending_session",
                "messages": messages,
                "user_id": self._scope.write_user,
                "session_id": self._session_id,
            })
        threading.Thread(target=self._flush_spool, daemon=True).start()

    @staticmethod
    def _render_log(messages: List[Dict[str, Any]], max_chars: int = 20000) -> str:
        righe = []
        for m in messages:
            role = m.get("role")
            if role not in ("user", "assistant"):
                continue
            testo = m.get("content")
            if isinstance(testo, str) and testo.strip():
                righe.append("**%s:** %s" % (role, testo.strip()))
        return "\n\n".join(righe)[-max_chars:]

    @_guard()
    def on_delegation(self, task: str, result: str, *,
                      child_session_id: str = "", **kwargs) -> None:
        if not self._scope.write_user or not result.strip():
            return
        self._write_fact(
            "Delegation: %s → %s" % (task.strip()[:200], result.strip()[:600]),
            self._scope.write_user, "coding",
            "delegation:" + (child_session_id or self._session_id),
        )

    @_guard()
    def shutdown(self) -> None:
        self._flush_spool()


def register(ctx) -> None:
    """Punto d'ingresso esplicito per il loader dei plugin di Hermes.

    Il loader troverebbe comunque la sottoclasse di MemoryProvider qui sopra;
    `register` rende la scelta esplicita e non dipende da quel ripiego."""
    ctx.register_memory_provider(SecondBrainMemoryProvider())
