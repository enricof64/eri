import contextvars
import os, asyncio, logging, re, json, base64, io, tempfile, zipfile, tarfile, email, hashlib, mimetypes, glob, socket
from email import policy as email_policy
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, unquote, quote
import httpx
import pages as page_map  # SPEC §156
from apscheduler.schedulers.asyncio import AsyncIOScheduler
# Catalogo dei connettori, un file per servizio sotto packages/brain_core/.
# Il ripiego sul modulo storico serve solo finché ogni installazione non ha il
# nuovo albero montato.
import sys
sys.path.insert(0, "/app/packages")
from brain_core.facts import classes as fact_classes, policy as fact_policy
from brain_core.connectors import registry as conn_catalog
from brain_core.connectors.caldav import (collection_url, collections_home,
                                          creds_for as caldav_creds_for,
                                          parse_collections)
from brain_core.scopes.labels import (QUARANTINE, calendar_label, nc_folder_rules_apply,
                                      paperless_owner, parse_list, parse_user_map)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ingest")

RAG_API         = os.getenv("RAG_API_URL",           "http://eri-rag-api:8771")
MEM0_API        = os.getenv("MEM0_API_URL",          "http://mem0-api:8050")
# Healthchecks ping URL (pull model: cycle liveness shows up in the 09:00 digest)
HC_PING_URL     = os.getenv("HC_PING_URL",           "")
# OCR via ocr-proxy: single place that owns prompt, bbox/preamble cleanup, temp 0
OCR_PROXY_URL   = os.getenv("OCR_PROXY_URL",         "http://ocr-proxy:8091")
OCR_METADATA = contextvars.ContextVar("ocr_metadata", default={})
# SPEC §156: the pages of the PDF just extracted, [(1-based number, text), …]
# in the order they were joined. Empty for anything that is not a PDF.
PDF_PAGES = contextvars.ContextVar("pdf_pages", default=[])
# SPEC §156: Paperless indexes its own `content`; the pages come from its
# archived PDF, downloaded once per new or changed document. 0 turns it off.
PDF_PAGE_NUMBERS = os.getenv("PDF_PAGE_NUMBERS", "1") not in ("0", "false", "no", "")
PAPERLESS_PDF_MAX_BYTES = int(os.getenv("PAPERLESS_PDF_MAX_MB", "60")) * 1024 * 1024
# Internal service token for the brain REST APIs (REST_AUTH_MODE)
_REST_H = ({"Authorization": f"Bearer {os.getenv('BRAIN_REST_TOKEN', '')}"}
           if os.getenv("BRAIN_REST_TOKEN") else {})
LLM_BASE_URL    = os.getenv("LLM_BASE_URL",          "http://llama-cpp:8080/v1")
LLM_MODEL       = os.getenv("LLM_MODEL",             "gemma-4-26b")
VISION_URL      = os.getenv("VISION_URL",            "http://llama-cpp:8082/v1")
OCR_URL         = os.getenv("OCR_URL",               VISION_URL)
OCR_MODEL       = os.getenv("OCR_MODEL",             LLM_MODEL)
LLM_API_KEY     = os.getenv("LLM_API_KEY",           "dummy")
SPEACHES_URL    = os.getenv("SPEACHES_URL",          "http://lc-speaches:8000")
ASR_MODEL       = os.getenv("ASR_MODEL",             "deepdml/faster-whisper-large-v3-turbo-ct2")
PAPERLESS_URL   = os.getenv("PAPERLESS_URL",          "")
PAPERLESS_TOKEN = os.getenv("PAPERLESS_TOKEN",        "")
NC_URL          = os.getenv("NEXTCLOUD_URL",          "")
NC_USER         = os.getenv("NEXTCLOUD_USER",         "")
NC_PASS         = os.getenv("NEXTCLOUD_PASSWORD",     "")
NC_PATH         = os.getenv("NEXTCLOUD_INGEST_PATH",  "/")
AFFINE_TOKEN    = os.getenv("AFFINE_TOKEN",           "")
AFFINE_WS       = os.getenv("AFFINE_WORKSPACE_ID",    "")
AFFINE_MCP_URL  = os.getenv("AFFINE_MCP_URL",         "")
AFFINE_URL      = os.getenv("AFFINE_URL",             "")
HINOTES_URL     = os.getenv("HINOTES_URL",            "")
HINOTES_EMAIL   = os.getenv("HINOTES_EMAIL",          "")
HINOTES_PASSWORD= os.getenv("HINOTES_PASSWORD",       "")
# Ripiego dei proprietari delle sorgenti: l'utente primario dell'installazione
# (BRAIN_DEFAULT_USER), "owner" se non e' impostato. Mai un nome nel sorgente.
_DEFAULT_OWNER  = (os.getenv("BRAIN_DEFAULT_USER") or "owner").strip().lower()
HINOTES_OWNER   = (os.getenv("HINOTES_OWNER") or _DEFAULT_OWNER).strip().lower()
SIYUAN_URL      = os.getenv("SIYUAN_URL",             "")
SIYUAN_TOKEN    = os.getenv("SIYUAN_TOKEN",           "")
# Owner of an UNMAPPED SiYuan notebook. The primary user, not the shared scope:
# a notebook nobody mapped is private until an admin maps it to `family` in the
# dashboard (audit 2026-10-11, finding 13 — it used to default to `family`).
SIYUAN_OWNER    = (os.getenv("SIYUAN_OWNER") or os.getenv("INGEST_USER") or _DEFAULT_OWNER).strip().lower()
MONICA_URL      = os.getenv("MONICA_URL",             "")
MONICA_TOKEN    = os.getenv("MONICA_TOKEN",           "")
MONICA_OWNER    = (os.getenv("MONICA_OWNER") or _DEFAULT_OWNER).strip().lower()
# Time-anchored personal context sources (place / photos / health / calendar).
DAWARICH_URL    = os.getenv("DAWARICH_URL",           "")   # http://192.0.2.10:3750 (plain http)
DAWARICH_TOKEN  = os.getenv("DAWARICH_TOKEN",         "")   # API key from Dawarich UI
DAWARICH_OWNER  = (os.getenv("DAWARICH_OWNER") or _DEFAULT_OWNER).strip().lower()
DAWARICH_DAYS   = int(os.getenv("DAWARICH_DAYS",      "60"))
# Dawarich forces APPLICATION_PROTOCOL=https + Rails host-authorization: we hit
# plain http but must spoof the allowed Host and mark the proxy scheme as https.
DAWARICH_HOST   = os.getenv("DAWARICH_HOST",          "")
IMMICH_URL      = os.getenv("IMMICH_URL",             "")   # http://192.0.2.10:2283
_IMMICH_SELF_NAMES = {n.strip().lower() for n in
                      os.getenv("IMMICH_SELF_NAMES", "").split(",") if n.strip()}
IMMICH_TOKEN    = os.getenv("IMMICH_API_KEY",         "")
IMMICH_OWNER    = (os.getenv("IMMICH_OWNER") or _DEFAULT_OWNER).strip().lower()
IMMICH_DAYS     = int(os.getenv("IMMICH_DAYS",        "45"))
WEARABLES_URL   = os.getenv("WEARABLES_URL",          "")   # http://192.0.2.10:8010
WEARABLES_TOKEN = os.getenv("WEARABLES_TOKEN",        "")   # API key (Authorization: Bearer)
WEARABLES_USER_ID = os.getenv("WEARABLES_USER_ID",   "")   # open-wearables user id
WEARABLES_OWNER = (os.getenv("WEARABLES_OWNER") or _DEFAULT_OWNER).strip().lower()
WEARABLES_DAYS  = int(os.getenv("WEARABLES_DAYS",     "21"))
# Whose calendar the legacy NEXTCLOUD_* credentials are. The primary user, not
# `family` (audit 2026-10-11, finding 9: all the events of the admin account
# were served to every family member). Collections that really are shared are
# listed in CALDAV_FAMILY_CALENDARS (display name or URI segment, comma
# separated, empty by default) and only those are indexed as BRAIN_SHARED_SCOPE.
CALDAV_OWNER    = (os.getenv("CALDAV_OWNER") or os.getenv("INGEST_USER") or _DEFAULT_OWNER).strip().lower()
CALDAV_FAMILY_CALENDARS = parse_list(os.getenv("CALDAV_FAMILY_CALENDARS", ""))
CALDAV_DAYS_BACK= int(os.getenv("CALDAV_DAYS_BACK",   "45"))
# 400 e non 90. Espandendo le ricorrenze (vedi ingest_calendar) una ricorrenza
# annuale entra nel RAG solo se una sua occorrenza cade nella finestra: con 90
# giorni un compleanno di marzo sarebbe assente da giugno a dicembre. 366
# garantisce almeno un'occorrenza per ogni FREQ=YEARLY anche negli anni
# bisestili; i 34 giorni in piu' sono margine, il ciclo gira una volta al
# giorno e deve reggere qualche notte fallita di fila.
# Costo misurato su un calendario reale con una decina di collezioni:
# fwd=90 -> 73 occorrenze, fwd=180 -> 111, fwd=366 -> 177, fwd=400 -> 185,
# fwd=730 -> 311. Il REPORT resta a 0.7 s in tutti i casi: il costo e' il
# numero di documenti embeddati, non la chiamata.
CALDAV_DAYS_FWD = int(os.getenv("CALDAV_DAYS_FORWARD","400"))
DIGEST_DAYS     = int(os.getenv("DIGEST_DAYS",        "60"))
# Daily sources are mutable mainly near the present. Do a rolling window each
# cycle and reconcile full history periodically.
INCREMENTAL_SYNC_DAYS = int(os.getenv("INCREMENTAL_SYNC_DAYS", "7"))
FULL_RESCAN_DAYS = int(os.getenv("FULL_RESCAN_DAYS", "7"))
INGEST_USER     = (os.getenv("INGEST_USER") or _DEFAULT_OWNER).strip().lower()
MARKDOWN_DIR    = os.getenv("MARKDOWN_DIR", "/data/markdown")
RAG_PIPELINE_VERSION = os.getenv("RAG_PIPELINE_VERSION", "v1")
PLACEHOLDERS    = {"changeme", ""}
#: Sotto quanti caratteri un testo non e' un documento. UNA soglia, in un posto
#: solo, perche' fino al 2026-09-03 ce n'erano tre sullo stesso percorso e non
#: erano d'accordo: `ingest_calendar` accettava da 20, `write_markdown` scriveva
#: da 40, `rag_ingest` indicizzava da 40.
#:
#: Il risultato non e' quello che sembra. Un evento fra 20 e 39 caratteri non
#: veniva "riembeddato ogni notte": non entrava nel RAG **per niente**, perche'
#: `rag_ingest` restituiva False prima di accodarlo e nessuno guarda quel False.
#: Finiva pero' in `live_ids`, quindi non risultava nemmeno mancante. Ogni notte
#: lo stesso evento veniva ricalcolato, riproposto e riscartato. Correggere il
#: solo `write_markdown` non avrebbe chiuso il ciclo: `md_exists` sarebbe
#: diventato vero, ma `is_known_unchanged` no, perche' il documento nel RAG non
#: c'e'. Il guardiano vero era `rag_ingest`.
#:
#: Su un calendario tipico una quota non piccola delle occorrenze sta fra 20
#: e 39 caratteri (nessuna sotto 20), mentre nel RAG la lunghezza minima dei
#: documenti `source='calendar'` risultava 41: non erano duplicati sprecati,
#: erano assenti. Per esempio "Event: SEMINARIO / Date: 2026-01-10" (33
#: caratteri), un compleanno o "Alice Ferie" — cioe' esattamente le domande
#: che si fanno a un'agenda.
#:
#: Perche' 20 e non 40. Alzare il calendario a 40 avrebbe allineato le soglie
#: buttando via quegli eventi in silenzio, che e' il difetto, non la cura. Un
#: evento e' un record strutturato: "Event: Riunione / Date: 2026-01-12" sono 32
#: caratteri ed e' un documento completo. I 40 di `rag_ingest` servivano a
#: scartare le estrazioni di testo fallite (PDF vuoti, OCR muto), ma quella
#: difesa non se ne va: siyuan, monica e hinotes hanno gia' un `< 40` LOCALE
#: prima di chiamare, e nextcloud scarta i file sotto 500 byte. Abbassare il
#: pavimento comune non allenta nessuno di quei percorsi.
#:
#: Regola che ne segue: un connettore puo' essere piu' severo di cosi', mai piu'
#: permissivo. Chi accetta sotto questa soglia produce documenti che spariscono.
MIN_DOC_CHARS   = 20
MAX_CHARS       = 60000
# Tetto di UNA richiesta di ingest. Un documento piu' lungo non viene ne'
# troncato ne' scartato: viene spezzato in parti che restano lo stesso
# documento (stesso doc_id, campi part_index/part_total). Il valore non e'
# arbitrario: il modello Pydantic di eri-rag-api rifiuta oltre 2M caratteri
# con 422, e `_rag_post` stacca a 180 s mentre l'embedding costa ~38 s ogni 2M
# caratteri — 400k lascia un fattore 5 sul primo limite e ~20 sul secondo, e
# soprattutto rende ogni parte un job piccolo e ritentabile da solo invece di
# un unico blocco da 20 MB che o passa tutto o si perde tutto.
RAG_PART_MAX_CHARS = int(os.getenv("RAG_PART_MAX_CHARS", "400000"))
# Weekly memory distillation never truncates a document: a candidate larger than
# this safety ceiling is deferred/skipped rather than inventing facts from a prefix.
DISTILL_FULL_DOC_MAX_CHARS = int(os.getenv("DISTILL_FULL_DOC_MAX_CHARS", "350000"))
DISTILL_VERSION = os.getenv("DISTILL_VERSION", "v5-fact-classes")
# Distillazione: modello e tetto ai documenti per esecuzione.
# DISTILL_MODEL esiste perché l'estrazione fatti a documento intero rende molto
# di più su gemma-4-26B-A4B (MoE, ~4B attivi): misurato 3.6s contro 10.9s a
# documento. Ma il 26B sta in un gruppo exclusive, quindi SCARICA gemma per
# tutta la passata — va usato in una finestra dedicata, non come default.
# DISTILL_MAX_DOCS serve a fare un pilota su pochi documenti e ispezionare la
# resa prima di lasciar correre la coda intera. 0 = nessun limite.
DISTILL_MODEL = os.getenv("DISTILL_MODEL", "") or LLM_MODEL
DISTILL_MAX_DOCS = int(os.getenv("DISTILL_MAX_DOCS", "0"))
# Suffissi che tradiscono una chiave-ombrello, cioè un TEMA travestito da fatto
# a valore singolo. Vedi il commento al punto d'uso in run_weekly_distill().
UMBRELLA_KEY = re.compile(r"(_terms|_details|_info|_conditions|_clauses|_data|_settings)$")

def _siyuan_date(v) -> str:
    """SiYuan usa YYYYMMDDHHMMSS -> '2026-07-28'.

    E' la data di ultima modifica della pagina wiki. Per una pagina che descrive
    un fatto stabile ("il forno di casa e' un Bosch HBG634") non e' la data in cui
    il fatto e' diventato vero, ma e' l'unica evidenza temporale disponibile ed e'
    comunque meglio del timestamp di ingest. Vale solo come ripiego: se il testo
    contiene una data propria, quella vince.
    """
    v = str(v or "").strip()
    if len(v) < 8 or not v[:8].isdigit():
        return ""
    try:
        return datetime.strptime(v[:8], "%Y%m%d").date().isoformat()
    except ValueError:
        return ""


def _http_date_to_iso(v: str) -> str:
    """WebDAV restituisce RFC 1123: 'Mon, 26 Jul 2026 20:12:16 GMT' -> '2026-07-26'.

    Non e' la data in cui il fatto e' diventato vero, e' la data dell'ULTIMA MODIFICA
    del file: un documento del 2016 caricato ieri riportera' ieri. E' comunque
    strettamente meglio del timestamp di ingest, che non porta nessuna informazione,
    e viene usata solo come ripiego quando il testo non contiene una data propria.
    """
    v = (v or "").strip()
    if not v:
        return ""
    for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%a, %d %b %Y %H:%M:%S GMT"):
        try:
            return datetime.strptime(v, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _iso_day(v) -> str:
    """'YYYY-MM-DD' from an ISO date or date-time, or '' if unusable.

    Mirrors eri-rag-api's `normalize_doc_date` (same 1900-2100 sanity window)
    so mem0-ingest never SENDS a `doc_date` the server would 422 on — it is
    cheaper and safer to drop a bad value here than to let the server reject
    the whole ingest request for a date field nobody asked for. Never invents
    a date: anything it cannot parse comes back empty, same as absent.
    """
    if v is None:
        return ""
    s = str(v).strip()
    if not s:
        return ""
    try:
        from datetime import date as _date
        d = _date.fromisoformat(s[:10])
    except ValueError:
        return ""
    if not 1900 <= d.year <= 2100:
        return ""
    return d.isoformat()


def _doc_date(source_date) -> str:
    """Normalise a document's own date to YYYY-MM-DD, or '' if unusable.

    Fallback for valid_from when the document states no date for the fact itself.
    It is weaker evidence than the document's content — a payslip scanned late
    dates the memory to the scan-era, not the pay period — but it is strictly
    better than the ingestion timestamp, which carries no information at all.
    """
    if not source_date:
        return ""
    s = str(source_date).strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if not m:
        return ""
    try:
        datetime.strptime(m.group(0), "%Y-%m-%d")
    except ValueError:
        return ""
    return m.group(0)

# ── Owner routing: which user a document belongs to ────────────────────────
# Nextcloud: by top-level folder. Paperless: by tag name. AFFiNE: by workspace.
# Unmatched documents default to INGEST_USER (the primary user).
NC_USER_RULES       = os.getenv("NC_USER_RULES", "family=Family,Famiglia,Shared")   # e.g. "alice=Alice;family=Family"
PAPERLESS_TAG_USERS = os.getenv("PAPERLESS_TAG_USERS", "family=family,famiglia")   # e.g. "alice=alice;family=family"
# Formato: utente=valore1,valore2 — lo stesso delle due righe qui sopra e di
# .env.example, perché tutte e tre passano da `_parse_rules`. L'esempio che
# stava qui era invertito (`workspace=utente`): chi lo avesse copiato avrebbe
# ottenuto una mappa che non corrisponde mai, e ogni documento AFFiNE sarebbe
# finito in silenzio all'utente predefinito. Vedi test_ingest.py,
# `test_le_tre_regole_hanno_lo_stesso_formato`.
AFFINE_WS_OWNERS    = os.getenv("AFFINE_WS_OWNERS", "")   # e.g. "alice=<workspace-id>;family=<workspace-id>"
SHARED_SCOPE = os.getenv("BRAIN_SHARED_SCOPE", "family")
# Registro irraggiungibile: il primario e lo scope condiviso, mai nomi cablati.
_ALL_USERS_FALLBACK = list(dict.fromkeys([INGEST_USER, SHARED_SCOPE]))
_users_cache = {"exp": 0.0, "users": _ALL_USERS_FALLBACK}

def all_users() -> list:
    """Active non-agent users from the registry (cached 10 min, env-free)."""
    import time as _t
    if _t.time() < _users_cache["exp"]:
        return _users_cache["users"]
    try:
        r = httpx.get(f"{MEM0_API}/v1/users/?active=true", headers=_REST_H, timeout=15)
        rows = r.json().get("results", [])
        users = [u["user_id"] for u in rows if u.get("kind") in ("human", "shared")]
        if users:
            _users_cache.update({"exp": _t.time() + 600, "users": users})
    except Exception as e:
        log.warning(f"user registry fetch failed, using fallback: {e}")
        _users_cache["exp"] = _t.time() + 60
    return _users_cache["users"]

# ── Connessioni: registro utenti davanti, variabili d'ambiente dietro ───────
# mem0-api risolve la precedenza e restituisce le credenziali in chiaro sulla
# rotta interna. Un connettore per-utente gira una volta per ogni persona che lo
# ha configurato; se nessuno lo ha fatto, mem0-api espone comunque la vecchia
# configurazione da ambiente attribuita all'utente primario, quindi
# un'installazione esistente si comporta esattamente come prima.
_conn_cache: dict = {}
CONN_CACHE_TTL = int(os.getenv("CONN_CACHE_TTL", "300"))

def _fetch_connections(service: str) -> dict:
    import time as _t
    hit = _conn_cache.get(service)
    if hit and _t.time() < hit[0]:
        return hit[1]
    try:
        r = httpx.get(f"{MEM0_API}/v1/internal/connections/{service}",
                      headers=_REST_H, timeout=15)
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        log.warning(f"connections({service}) non disponibili: {e}")
        data = _conn_cache.get(service, (0, {}))[1]      # meglio il vecchio che niente
    _conn_cache[service] = (_t.time() + CONN_CACHE_TTL, data)
    return data

# Il ripiego sull'ambiente va fatto **anche qui**, non solo in mem0-api: molte
# credenziali (Immich, Wearables, HiNotes, Paperless…) sono definite solo nel
# compose di mem0-ingest, quindi mem0-api non le vede e da solo restituirebbe
# una configurazione vuota — spegnendo in silenzio connettori funzionanti.
_ENV_OWNER = {"dawarich": "DAWARICH_OWNER", "immich": "IMMICH_OWNER",
              "wearables": "WEARABLES_OWNER", "hinotes": "HINOTES_OWNER",
              "monica": "MONICA_OWNER", "caldav": "CALDAV_OWNER"}

def _env_config(service: str) -> dict:
    env_map = (conn_catalog.CONNECTORS.get(service) or {}).get("env") or {}
    return {k: conn_catalog.getenv(var) for k, var in env_map.items() if conn_catalog.getenv(var)}

def _env_owner(service: str) -> str:
    return os.getenv(_ENV_OWNER.get(service, ""), "").strip().lower() or INGEST_USER

def connections(service: str) -> list:
    """[(user_id, config)] per un connettore per-utente, ordinato per utente.

    Il registro vince campo per campo; ciò che manca arriva dall'ambiente. Se
    nessuno ha configurato nulla dalla UI, resta esattamente il comportamento
    storico: un solo giro, per l'utente indicato da <SERVIZIO>_OWNER."""
    users = dict(_fetch_connections(service).get("users") or {})
    env = _env_config(service)
    if env:
        owner = _env_owner(service)
        merged = {**env, **{k: v for k, v in (users.get(owner) or {}).items() if v not in ("", None)}}
        users[owner] = merged
    return sorted(users.items())

def shared_config(service: str) -> dict:
    """Configurazione di un connettore a istanza unica: registro, poi ambiente."""
    cfg = _fetch_connections(service).get("config") or {}
    return {**_env_config(service), **{k: v for k, v in cfg.items() if v not in ("", None)}}

def cfg_int(cfg: dict, key: str, default: int) -> int:
    try:
        return int(str(cfg.get(key, "")).strip() or default)
    except (TypeError, ValueError):
        return default

def _parse_rules(spec: str) -> list:
    """'user=A,B;user2=C' → [(user, [a, b]), (user2, [c])] (lowercased keys)."""
    rules = []
    for part in spec.split(";"):
        if "=" not in part:
            continue
        user, vals = part.split("=", 1)
        keys = [v.strip().lower() for v in vals.split(",") if v.strip()]
        if user.strip() and keys:
            rules.append((user.strip().lower(), keys))
    return rules

NC_RULES        = _parse_rules(NC_USER_RULES)
PAPERLESS_RULES = _parse_rules(PAPERLESS_TAG_USERS)
AFFINE_OWNERS   = {k: u for u, ks in _parse_rules(AFFINE_WS_OWNERS) for k in ks}

# Folder rules only on Nextcloud accounts flagged as shared (audit 2026-10-11,
# finding 15): brain users listed here, or connections with `shared_account`.
NC_SHARED_ACCOUNTS = parse_list(os.getenv("NC_SHARED_ACCOUNTS", ""))
# Paperless routes by the document's OWNER field (finding 15), tags override.
# PAPERLESS_USER_MAP: brain_user=paperless_username[,...]; the API token's own
# Paperless account is implicitly the primary user (INGEST_USER).
# PAPERLESS_UNOWNED_USER: documents with no owner (visible to everyone in
# Paperless) — default the primary user, as before.
# PAPERLESS_UNMATCHED: an owner we cannot map — "quarantine" (default: not
# indexed, any previous copy removed) or a brain user.
PAPERLESS_USER_MAP = parse_user_map(os.getenv("PAPERLESS_USER_MAP", ""))
PAPERLESS_UNOWNED_USER = (os.getenv("PAPERLESS_UNOWNED_USER") or INGEST_USER).strip().lower()
_pl_unmatched = (os.getenv("PAPERLESS_UNMATCHED") or "quarantine").strip().lower()
PAPERLESS_UNMATCHED = QUARANTINE if _pl_unmatched == "quarantine" else _pl_unmatched
# Bumped whenever the routing rules change meaning: the next Paperless run is a
# full scan, so documents that did not change in Paperless are re-routed too.
PAPERLESS_ROUTING_VERSION = "owner-v1"

def user_for_nc(href: str, default: str = "", apply_rules: bool = True) -> str:
    """Owner from the file's top-level folder under the WebDAV root.

    Con un account per persona il proprietario è semplicemente chi possiede
    l'account; le regole per cartella valgono SOLO su un account condiviso di
    famiglia (`apply_rules`, vedi `nc_folder_rules_apply`), dove ciascuno ha la
    propria cartella. Su un account personale una cartella «Bob» è del
    titolare dell'account, non di Bob."""
    if apply_rules:
        m = re.search(r'/files/[^/]+/(.*)$', href)
        rel = (m.group(1) if m else href).lstrip('/')
        top = rel.split('/')[0].lower() if '/' in rel else ""
        for user, folders in NC_RULES:
            if top in folders:
                return user
    return default or INGEST_USER

def paperless_route(tag_names: list, owner_username: str = "",
                    token_username: str = "") -> tuple:
    """(brain user | QUARANTINE, reason). See brain_core.scopes.labels.paperless_owner."""
    return paperless_owner(tag_names, owner_username, tag_rules=PAPERLESS_RULES,
                           user_map=PAPERLESS_USER_MAP, token_username=token_username,
                           token_user=INGEST_USER, unowned_user=PAPERLESS_UNOWNED_USER,
                           unmatched_user=PAPERLESS_UNMATCHED)

def user_for_paperless(tag_names: list, owner_username: str = "",
                       token_username: str = "") -> str:
    """Brain user for a Paperless document; QUARANTINE ("") = do not index."""
    return paperless_route(tag_names, owner_username, token_username)[0]

def user_for_affine(ws_id: str) -> str:
    return AFFINE_OWNERS.get(ws_id, INGEST_USER)

AUDIO_EXTS      = ('.mp3', '.m4a', '.wav', '.mpa', '.mpa4')
VIDEO_EXTS      = ('.mp4', '.mov')
MEDIA_EXTS      = AUDIO_EXTS + VIDEO_EXTS
MEDIA_MAX_SECONDS = int(os.getenv("MEDIA_MAX_SECONDS", "1800"))
VIDEO_FRAME_COUNT = int(os.getenv("VIDEO_FRAME_COUNT", "6"))
VIDEO_FRAME_INTERVAL_SECONDS = int(os.getenv("VIDEO_FRAME_INTERVAL_SECONDS", "30"))
MEDIA_TRANSCRIBE_TIMEOUT = int(os.getenv("MEDIA_TRANSCRIBE_TIMEOUT", "900"))

# PDF hybrid extraction
PDF_VISION_PROMPT     = "Free OCR."
PDF_VISION_MAX_PAGES  = 10
PDF_CHARS_PER_PAGE    = 100

# Image OCR
IMAGE_OCR_PROMPT = "Free OCR."

VIDEO_FRAME_PROMPT = (
    "These are sampled frames from a video. Extract any visible text and "
    "summarize the important visual content, people, places, events, and "
    "objects. Return concise notes only."
)

# All extensions handled by ingest_nextcloud
SUPPORTED_EXTS = (
    '.md', '.txt', '.csv', '.json', '.yaml', '.yml',
    '.pdf',
    '.docx', '.xlsx', '.xls', '.pptx', '.doc',
    '.html', '.htm', '.rtf', '.xml',
    '.ipynb', '.epub', '.eml', '.msg',
    '.pages', '.numbers', '.key',
    '.jpg', '.jpeg', '.png', '.webp', '.tiff',
    '.mp3', '.m4a', '.wav', '.mpa', '.mpa4', '.mp4', '.mov',
    # TOLTI '.zip' e '.tar' (e con loro .tar.gz/.tgz, vedi _is_supported). Un
    # archivio non e' un documento: e' un contenitore, e l'ingest lo apriva
    # indicizzando OGNI file dentro. Lo zip di un'applicazione, un pacchetto di
    # temi web o il backup di un sito valgono da soli decine di migliaia di
    # chunk di licenze, JSON di diagnostica e sorgenti, tutta roba che diluisce le
    # ricerche semantiche senza rispondere a nessuna domanda. Chi vuole il
    # contenuto di un archivio lo estrae: allora i file entrano per conto loro.
)

# Tetto di dimensione per l'ingest.
#
# Perche' due soglie e non una. I formati TABULARI esplodono in chunk in modo
# lineare con i byte, e un dataset non e' un documento personale: un solo CSV
# di dati pubblici scaricato per curiosita' puo' valere centinaia di migliaia
# di chunk, un terzo del RAG. Un PDF invece puo'
# legittimamente pesare parecchio — una scansione di 200 pagine e' un documento
# vero — quindi merita un tetto molto piu' alto.
#
# Senza questo, il 57% del corpus era spazzatura e ogni ricerca semantica
# competeva con recensioni di film e note di licenza di Chromium.
DATA_EXTS      = ('.csv', '.json', '.xml', '.yaml', '.yml', '.html', '.htm', '.txt')
MAX_DATA_MB    = int(os.getenv("INGEST_MAX_DATA_MB", "10"))
MAX_DOC_MB     = int(os.getenv("INGEST_MAX_DOC_MB", "150"))


# TLS towards Paperless / Nextcloud / HiNotes (code review 2026-10-23): verified
# by default. INGEST_TLS_VERIFY=0 turns it off (a self-signed certificate on a
# trusted LAN); a file path uses that CA bundle instead of the system one.
def _tls_verify(raw: str):
    v = (raw or "").strip()
    if v.lower() in ("0", "false", "no", "off"):
        return False
    if v.lower() in ("", "1", "true", "yes", "on"):
        return True
    return v


TLS_VERIFY = _tls_verify(os.getenv("INGEST_TLS_VERIFY", ""))


def _max_bytes_for(name: str) -> int:
    return (MAX_DATA_MB if _file_ext(name) in DATA_EXTS else MAX_DOC_MB) * 1024 * 1024


_skipped_big: list = []   # (nome, byte) dei file scartati nel giro corrente

# Cartelle escluse dall'indicizzazione.
#
# Il tetto di dimensione e il divieto sugli archivi non bastano: in un archivio
# personale la spazzatura tende a essere CONCENTRATA in poche cartelle (una
# cartella di download mai riordinati, esercizi o manuali scaricati, temi e
# siti web, applicazioni macOS scompattate), e molti dei file dentro sono
# piccoli presi uno per uno. Poche cartelle cosi' possono valere una frazione
# enorme dell'intero RAG.
#
# Il confronto e' su path minuscolo e URL-decodificato, cosi' "download%20to%20sort"
# e "Download To Sort" si equivalgono. Sottostringa e non prefisso: la cartella
# puo' stare a qualsiasi profondita'. Le cartelle specifiche di un'installazione
# si aggiungono con INGEST_EXCLUDED_PATHS (separate da virgole; il valore
# sostituisce l'elenco di default, quindi va ripetuto anche quello). Un elenco
# di pattern va validato sui percorsi REALI, non su come uno immagina che si
# chiamino: un refuso nel nome di una cartella basta a tenerla dentro.
EXCLUDED_PATHS = tuple(
    p.strip().lower() for p in os.getenv(
        "INGEST_EXCLUDED_PATHS",
        ".app/contents/,/wp-content/,/public_html/,"
        "/node_modules/,/.git/,/venv/,/__pycache__/"
    ).split(",") if p.strip()
)


def _is_excluded_path(href: str) -> bool:
    p = unquote(href).lower()
    if not p.endswith('/'):
        p += '/'
    return any(x in p for x in EXCLUDED_PATHS)


# Esclusione per TAG di Nextcloud.
#
# EXCLUDED_PATHS funziona ma e' una lista che vive qui dentro: per togliere una
# cartella dall'indicizzazione bisogna toccare la configurazione del server. Il
# tag ribalta il controllo — si assegna dal client Nextcloud, su qualunque
# cartella, senza passare da qui. Il caso tipico: il backup di un sito web
# finito in Nextcloud, migliaia di file quasi tutti spazzatura (miniature,
# package.json di plugin, License.txt), che poi tengono le GPU occupate per ore
# durante il distill settimanale.
#
# Il tag NON si eredita in Nextcloud, ma qui non serve che lo faccia: il walk e'
# top-down e pota la cartella prima di scendervi, quindi taggare la radice
# esclude di fatto tutto il sottoalbero.
EXCLUDED_TAGS = tuple(
    t.strip().lower() for t in os.getenv("INGEST_EXCLUDED_TAGS", "nobrain").split(",")
    if t.strip()
)

_tagged_out: list = []    # percorsi potati dal tag nel giro corrente


def _has_excluded_tag(block: str) -> bool:
    """True se la risposta PROPFIND porta uno dei tag di esclusione.

    Si guarda SOLO dentro <nc:system-tags> con stato 200. Un propstat 404 per
    `oc:system-tags` compare comunque nella risposta e non significa nulla.
    """
    if not EXCLUDED_TAGS:
        return False
    m = re.search(r'<[^:]*:system-tags>(.*?)</[^:]*:system-tags>', block, re.DOTALL)
    if not m:
        return False
    nomi = [n.strip().lower()
            for n in re.findall(r'<[^:]*:system-tag[^>]*>([^<]*)</[^:]*:system-tag>', m.group(1))]
    return any(n in EXCLUDED_TAGS for n in nomi)


def _is_too_big(name: str, size) -> bool:
    """True se il file va saltato per dimensione. size None = sconosciuta, si passa."""
    try:
        size = int(size)
    except (TypeError, ValueError):
        return False
    return size > _max_bytes_for(name)

# Lightweight auto-tagging at ingest time. One cheap LLM classification per doc
# (title + first ~500 chars) → {category, tags}. Uses the same LLM client as the
# rest of the file; the model can be overridden (e.g. eri-gemma-12b via
# LiteLLM) with AUTOTAG_* env vars. Failures never block the ingest.
AUTOTAG_ENABLED   = os.getenv("AUTOTAG_ENABLED", "1").strip() not in ("0", "false", "no", "")
AUTOTAG_BASE_URL  = os.getenv("AUTOTAG_BASE_URL", LLM_BASE_URL)
AUTOTAG_MODEL     = os.getenv("AUTOTAG_MODEL",    LLM_MODEL)
AUTOTAG_API_KEY   = os.getenv("AUTOTAG_API_KEY",  LLM_API_KEY)
AUTOTAG_CATEGORIES = ("personal", "finance", "health", "homelab",
                      "work", "travel", "coding")

AUTOTAG_PROMPT = """You are a document classifier. Read the title and the beginning of a document and classify it.

Return ONLY a JSON object of the form:
{{"category": "<one of: personal|finance|health|homelab|work|travel|coding>", "tags": ["tag1", "tag2", "tag3"]}}

Rules:
- category MUST be exactly one of the allowed values.
- tags: 2-5 short lowercase keyword tags (single words or short phrases), no duplicates.
- Return the JSON object only, no other text.

Title: {title}

Document (excerpt):
{excerpt}

JSON object only:"""


async def auto_tag(text: str, title: str) -> tuple[list, str]:
    """Return (tags, category) for a document via one cheap LLM call.
    On any failure or unparsable output, returns ([], "") — the caller must
    treat empty results as 'no tagging' and proceed with the ingest anyway."""
    if not AUTOTAG_ENABLED:
        return [], ""
    excerpt = (text or "").strip()[:500]
    if len(excerpt) < 20:
        return [], ""
    prompt = AUTOTAG_PROMPT.format(title=(title or "")[:200], excerpt=excerpt)
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(f"{AUTOTAG_BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {AUTOTAG_API_KEY}"},
                json={
                    "model": AUTOTAG_MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    # keep headroom for reasoning models (content may be null otherwise)
                    "max_tokens": 2000,
                    "temperature": 0.0,
                    # Assigning a category from a 500-char excerpt is classification,
                    # not deliberation. llama-server runs --reasoning auto, which turns
                    # thinking ON regardless of the model template's own default, so
                    # without this gemma spent 351 tokens reasoning about an electricity
                    # bill. Measured 2026-07-28, identical call: 6.74s with thinking,
                    # 0.61s without — 11x, and it also removes the empty-content risk
                    # that auto_tag() can only handle by giving up on the document.
                    "chat_template_kwargs": {"enable_thinking": False},
                })
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            content = (msg.get("content") or msg.get("reasoning_content") or "").strip()
            if not content:
                log.warning(f"auto_tag empty LLM response for '{title}'")
                return [], ""
            content = re.sub(r'```json\s*|\s*```', '', content).strip()
            match = re.search(r'\{.*\}', content, re.DOTALL)
            if not match:
                log.warning(f"auto_tag no JSON object for '{title}'")
                return [], ""
            obj = json.loads(match.group())
            cat = str(obj.get("category") or "").strip().lower()
            if cat not in AUTOTAG_CATEGORIES:
                cat = ""
            raw_tags = obj.get("tags") or []
            tags = []
            if isinstance(raw_tags, list):
                seen = set()
                for t in raw_tags:
                    if not isinstance(t, str):
                        continue
                    t = t.strip().lower()
                    if t and t not in seen and len(t) <= 40:
                        seen.add(t)
                        tags.append(t)
                tags = tags[:5]
            return tags, cat
    except json.JSONDecodeError as e:
        log.warning(f"auto_tag JSON parse failed for '{title}': {e}")
        return [], ""
    except Exception as e:
        log.warning(f"auto_tag failed for '{title}': {e}")
        return [], ""


DISTILL_PROMPT = """You are a personal memory assistant. Read the following document and extract ONLY facts that are personally important for {user} to remember long-term.

Focus on: financial commitments (loans, insurance, subscriptions), legal obligations, important dates/deadlines, key relationships (people and organizations), personal assets, recurring payments.

Skip: generic information, boilerplate text, instructions, marketing content.

Return a JSON array of strings, each being one important fact. Max 5 facts. If nothing is personally important, return [].
Example: ["{user} has a mortgage with Banque Exemple for property at 12 rue des Lilas", "Monthly payment is 900€ until 2040"]

Document:
{text}

JSON array only, no other text:"""


# ── Helpers ────────────────────────────────────────────────────────────────

def is_configured(*values):
    return all(v and v not in PLACEHOLDERS for v in values)

def _md5(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()

# Caratteri che Postgres non riesce a far entrare in `jsonb`, e quelli che non
# hanno alcun senso dentro un documento indicizzato.
#
# Il byte NUL e' l'UNICO carattere Unicode che `jsonb` non sa rappresentare:
# `json.dumps` lo serializza correttamente come la sequenza `\u0000`, la stringa JSON e'
# valida, ma il cast a `jsonb` lo rifiuta con `unsupported Unicode escape
# sequence`. Insieme a lui tolgo le sole surrogate spaiate (U+D800..U+DFFF), che
# arrivano dai decode con `errors='surrogateescape'`/`ignore` su file mal
# codificati e che `jsonb` rifiuta esattamente allo stesso modo.
#
# Il caso tipico: alcuni PDF (materiale di corsi, libri scansionati) contengono
# NUL nel testo estratto da pymupdf. L'INSERT in `ingest_jobs` falliva a ogni
# ciclo, e falliva
# PRIMA che la riga del job esistesse: quindi il backoff `attempts >= 8 ->
# failed` non entrava mai in gioco, `ingest_jobs` mostrava 0 failed e 0 queued,
# `ingest_source_status.nextcloud` diceva `complete` con `last_error` vuoto e
# Healthchecks restava verde. Riprova infinita, nessun documento indicizzato,
# nessuna traccia visibile: perdita di dati silenziosa.
#
# Perche' NON tolgo di piu': la tentazione sarebbe passare tutto in ASCII o
# togliere ogni carattere "strano". Sarebbe una corruzione del corpus — accenti,
# ideogrammi, simboli matematici e emoji sono testo legittimo e `jsonb` li
# rappresenta senza problemi, quindi restano. Mi limito ai controlli C0, che in
# un documento non veicolano informazione, e conservo `\t`, `\n`, `\r` perche'
# sono la struttura del testo. `\x0b` e `\x0c` (form feed, il salto pagina che
# alcuni estrattori PDF emettono davvero) non li cancello: li converto in `\n`,
# perche' li' un'interruzione di riga c'e' e buttarla via incollerebbe la fine di
# una pagina all'inizio della successiva, creando frasi inesistenti nei chunk.
_JSONB_HOSTILE_RE = re.compile(r"[\x00-\x08\x0e-\x1f\x7f\ud800-\udfff]")

def scrub_text(value: str, where: str = "") -> str:
    """Rende una stringa rappresentabile in `jsonb` senza impoverirne il contenuto.

    Va chiamata sul testo *preparato*, non attorno all'INSERT: un try/except sulla
    INSERT nasconderebbe il documento invece di salvarlo, ed e' esattamente il
    modo in cui questo difetto e' rimasto invisibile per due cicli.
    """
    if not isinstance(value, str) or not value:
        return value
    cleaned = _JSONB_HOSTILE_RE.sub("", value.replace("\x0b", "\n").replace("\x0c", "\n"))
    if len(cleaned) != len(value) and where:
        # Non e' un errore, ma va detto: un documento che perde caratteri qui e'
        # lo stesso che prima non entrava affatto in coda.
        log.info(f"scrub: '{where}' — rimossi {len(value) - len(cleaned)} caratteri di controllo non rappresentabili in jsonb")
    return cleaned

def scrub_json(value):
    """Stessa bonifica, applicata in profondita' a un payload gia' costruito.

    Serve per i rami dove il testo non e' l'unico campo che arriva dall'esterno
    (titoli presi dal nome file, metadati OCR): basta un NUL in una qualsiasi
    foglia del JSON per far fallire l'intero INSERT.
    """
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {scrub_text(k) if isinstance(k, str) else k: scrub_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub_json(v) for v in value]
    return value

def _file_ext(name: str) -> str:
    """Return the canonical extension, handling .tar.gz as a unit."""
    n = name.lower()
    if n.endswith('.tar.gz'): return '.tar.gz'
    if n.endswith('.tgz'):    return '.tgz'
    return os.path.splitext(n)[1]

def _is_supported(name: str) -> bool:
    # 2026-09-02: caduto il ramo `e in ('.tar.gz', '.tgz')`. Gli archivi non
    # sono piu' supportati — vedi il commento su SUPPORTED_EXTS. `_file_ext`
    # continua a riconoscere .tar.gz come unita' perche' serve altrove, ma qui
    # non passa piu'.
    return _file_ext(name) in SUPPORTED_EXTS

def _is_media(name: str) -> bool:
    return _file_ext(name) in MEDIA_EXTS

def _guess_mime(name: str, fallback: str = "application/octet-stream") -> str:
    return mimetypes.guess_type(name)[0] or fallback


# ── Markdown mirror ────────────────────────────────────────────────────────
# Every ingested document is also written as a .md file with YAML frontmatter
# under MARKDOWN_DIR/<source>/, so the whole knowledge base stays readable and
# greppable outside the vector DB.

def _safe_name(s: str) -> str:
    return re.sub(r'[^\w\-. ]', '_', s or '').strip()[:150] or "untitled"

def md_path(source: str, title: str, doc_id: str, user: str = "") -> str:
    # the primary user keeps the original markdown/<source>/ layout; others get
    # their own markdown/<user>/<source>/ subtree
    user = user or INGEST_USER
    base = os.path.join(MARKDOWN_DIR, source) if user == INGEST_USER \
        else os.path.join(MARKDOWN_DIR, user, source)
    # Title changes must not change the mirror identity: they otherwise look
    # like missing files and cause unnecessary RAG writes.
    return os.path.join(base, f"{_md5(str(doc_id))[:16]}.md")

def _legacy_md_paths(source: str, doc_id: str, user: str = "") -> list[str]:
    user = user or INGEST_USER
    base = os.path.join(MARKDOWN_DIR, source) if user == INGEST_USER else os.path.join(MARKDOWN_DIR, user, source)
    return glob.glob(os.path.join(base, f"*--{_md5(str(doc_id))[:8]}.md"))

def md_find_path(source: str, doc_id: str, user: str = "") -> str:
    canonical = md_path(source, "", doc_id, user)
    if os.path.exists(canonical):
        return canonical
    legacy = _legacy_md_paths(source, doc_id, user)
    return legacy[0] if legacy else ""

def md_exists(source: str, title: str, doc_id: str, user: str = "") -> bool:
    return bool(md_find_path(source, doc_id, user))

def write_markdown(text: str, source: str, title: str, doc_id: str,
                   content_hash: str, file_type: str = "text", user: str = ""):
    # `MIN_DOC_CHARS` e non 40: lo specchio Markdown deve accettare tutto cio'
    # che il RAG accetta, altrimenti `md_exists` resta falso per sempre su quei
    # documenti e il ciclo li rilavora ogni notte senza mai concludere nulla.
    if not text or len(text.strip()) < MIN_DOC_CHARS:
        return
    user = user or INGEST_USER
    try:
        path = md_path(source, title, doc_id, user)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fm = ("---\n"
              f"title: {json.dumps(title)}\n"
              f"source: {source}\n"
              f"doc_id: {json.dumps(str(doc_id))}\n"
              f"file_type: {file_type}\n"
              f"user: {user}\n"
              f"content_hash: {content_hash}\n"
              f"exported: {datetime.now().isoformat()}\n"
              "---\n\n")
        with open(path, "w", encoding="utf-8") as f:
            f.write(fm + text.strip() + "\n")
        # One-way migration from the old title-based filenames.
        for old in _legacy_md_paths(source, doc_id, user):
            if old != path:
                os.unlink(old)
    except Exception as e:
        log.warning(f"markdown export failed '{title}': {e}")

def delete_markdown(source: str, doc_id: str, user: str = ""):
    """`user` vuoto = tutti gli alberi, che e' il comportamento storico e resta
    giusto per i connettori a proprietario unico.

    Per un connettore PER-UTENTE va passato. Lo stesso doc_id puo' esistere
    sotto due proprietari (stesso UID CalDAV su un calendario condiviso): la
    potatura del giro di una persona cancellerebbe anche lo specchio dell'altra.
    Il RAG non ha il problema, perche' `rag_delete_known_owners` filtra gia' per
    proprietario; qui il carattere jolly su `MARKDOWN_DIR/*/` lo introduce.
    Il danno si ripara da solo al ciclo dopo (`md_exists` fallisce e il
    documento viene riscritto), ma nel frattempo lo specchio Markdown — che e'
    la copia leggibile del corpus — ha un buco che nessuno segnala."""
    try:
        short = _md5(str(doc_id))[:8]
        canonical = _md5(str(doc_id))[:16] + ".md"
        if user:
            base = (os.path.join(MARKDOWN_DIR, source) if user == INGEST_USER
                    else os.path.join(MARKDOWN_DIR, user, source))
            patterns = (os.path.join(base, canonical),
                        os.path.join(base, f"*--{short}.md"))
        else:
            patterns = (os.path.join(MARKDOWN_DIR, source, canonical),
                        os.path.join(MARKDOWN_DIR, "*", source, canonical),
                        os.path.join(MARKDOWN_DIR, source, f"*--{short}.md"),
                        os.path.join(MARKDOWN_DIR, "*", source, f"*--{short}.md"))
        for pattern in patterns:
            for p in glob.glob(pattern):
                os.unlink(p)
    except Exception as e:
        log.warning(f"markdown delete failed '{doc_id}': {e}")


# ── Ingest state (change detection) ────────────────────────────────────────
# Remote version markers (WebDAV etag, AFFiNE updatedAt) persisted in the
# markdown volume. Lets us skip downloading/reading files that haven't changed
# since the last cycle, and stop retrying extractions that permanently fail.

STATE_FILE = os.path.join(MARKDOWN_DIR, ".ingest-state.json")
# L'heartbeat vive accanto allo stato, non in /tmp.
#
# PERCHE' (misurato 2026-08-01): /tmp sta nel layer effimero del container e
# sparisce a ogni ricreazione, mentre main() rischedula il ciclo successivo a
# last_success_at + 6h — che sopravvive, perche' STATE_FILE e' su bind-mount.
# Le due cose insieme fanno si' che dopo un redeploy il container resti
# `unhealthy` fino al ciclo successivo: misurate fino a 5h15m di rosso
# garantito, ogni volta. Con lo stack ridistribuito piu' volte in un giorno,
# l'healthcheck aveva smesso di essere un segnale ed era diventato rumore.
#
# Scartata l'alternativa "ripiegare sul file di stato": .ingest-state.json e'
# scritto anche sul ramo di fallimento, quindi il controllo direbbe "un ciclo
# e' finito" invece di "un ciclo e' riuscito" — cioe' un controllo che smette
# di controllare restando verde, che e' il difetto che stiamo evitando.
HEARTBEAT_FILE = os.path.join(MARKDOWN_DIR, ".ingest-heartbeat")

def load_state() -> dict:
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_state(state: dict):
    try:
        os.makedirs(MARKDOWN_DIR, exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, STATE_FILE)
    except Exception as e:
        log.warning(f"save_state failed: {e}")

def rolling_sync_window(source: str, full_days: int) -> tuple[int, bool]:
    """Small rolling scan most cycles; full reconciliation on a schedule."""
    sync = load_state().get("_sync", {}) or {}
    last = (sync.get(source) or {}).get("full_scan_at")
    if not last and ":" in source:
        # I connettori per-utente sono passati da "immich" a "immich:<utente>".
        # Senza ereditare il vecchio watermark la prima esecuzione dopo
        # l'aggiornamento sembra una prima esecuzione assoluta e fa una
        # scansione completa fuori programma, che pota tutto ciò che sta oltre
        # la finestra mobile. Ereditarlo mantiene il calendario originale.
        last = (sync.get(source.split(":", 1)[0]) or {}).get("full_scan_at")
    full = True
    if last:
        try:
            then = datetime.fromisoformat(last)
            if then.tzinfo is not None:
                then = then.astimezone().replace(tzinfo=None)
            full = datetime.now() - then >= timedelta(days=FULL_RESCAN_DAYS)
        except (TypeError, ValueError):
            pass
    return (full_days if full else min(full_days, INCREMENTAL_SYNC_DAYS), full)

def mark_full_scan(source: str):
    state = load_state()
    state.setdefault("_sync", {}).setdefault(source, {})["full_scan_at"] = datetime.now().isoformat()
    save_state(state)

def stale_in_window(known: dict, live_ids: set, prefix: str, start_day: str, full: bool) -> set:
    stale = set(known) - live_ids
    if full:
        return stale
    return {doc_id for doc_id in stale if doc_id.startswith(prefix) and doc_id[len(prefix):] >= start_day}


# ── Core async helpers ─────────────────────────────────────────────────────

async def _rag_post(path: str, **kwargs) -> httpx.Response:
    async with httpx.AsyncClient(timeout=180, headers=_REST_H) as c:
        r = await c.post(f"{RAG_API}{path}", **kwargs)
        r.raise_for_status()
        return r

# Documenti che il giro in corso NON e' riuscito ad accodare, con il motivo.
# Vive per la durata di una singola sorgente: `_run_source` lo azzera prima di
# lanciarla e lo legge subito dopo per pubblicare uno stato che si veda.
_enqueue_failures: list[tuple[str, str]] = []
# Sorgenti che il ciclo corrente ha completato lasciando indietro dei documenti.
_degraded_sources: list[str] = []

def _enqueue_failure_summary() -> str:
    if not _enqueue_failures:
        return ""
    head = "; ".join(f"{doc_id}: {reason}" for doc_id, reason in _enqueue_failures[:3])
    extra = f" (+{len(_enqueue_failures) - 3} altri)" if len(_enqueue_failures) > 3 else ""
    return f"{len(_enqueue_failures)} documenti non accodati — {head}{extra}"[:500]

def split_for_ingest(text: str, limit: int = 0) -> list[str]:
    return [text[a:b] for a, b in split_spans(text, limit)]

def split_spans(text: str, limit: int = 0) -> list[tuple[int, int]]:
    """Spezza un testo troppo lungo per una singola richiesta di ingest.

    Il taglio cerca un confine di paragrafo, poi di riga, poi di frase, e solo
    come ultima risorsa taglia a meta' parola: un libro tagliato in mezzo a un
    periodo produce due chunk di bordo senza senso, e quelli finiscono negli
    embedding come tutti gli altri.

    Nessuna sovrapposizione fra parti: la sovrapposizione di 100 caratteri la
    mette gia' il chunker di eri-rag-api dentro ogni parte, e replicarla qui
    duplicherebbe testo indicizzato. Si perde una sola giuntura per parte.
    """
    limit = limit or RAG_PART_MAX_CHARS
    if len(text) <= limit:
        return [(0, len(text))]
    parts, start, n = [], 0, len(text)
    while start < n:
        end = min(start + limit, n)
        if end < n:
            window = text[start:end]
            cut = window.rfind("\n\n")
            if cut < limit // 2:
                cut = window.rfind("\n")
            if cut < limit // 2:
                cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
            if cut >= limit // 2:
                end = start + cut + 1
        parts.append((start, end))
        start = end
    return [(a, b) for a, b in parts if text[a:b].strip()]

async def rag_ingest(text: str, source: str, title: str,
                     doc_id: str = "", file_type: str = "text",
                     content_hash: str = "", user: str = "", ocr_metadata: dict | None = None,
                     doc_date: str = "", meta: dict | None = None,
                     pages: list | None = None) -> bool:
    """Persist work first; the queue worker performs the expensive embedding.

    `doc_date` (SPEC §119) is the document's OWN date, as the source knows
    it — not the ingest timestamp. It is normalised to YYYY-MM-DD here with
    `_iso_day`, so a caller can pass through whatever the source gave it
    (an ISO date-time, an already-short date, garbage) without risking a 422
    from eri-rag-api: anything `_iso_day` cannot make sense of is dropped,
    never invented. `meta` (correspondent/document_type) is scrubbed the same
    way as tags/category — an LLM or an upstream API can return anything, and
    it all lands in the same jsonb payload.

    `pages` (SPEC §156): the PDF's [(number, text), …]. Each part then carries
    `page_starts` ([[offset in the part, page], …]) and eri-rag-api stores
    `page_start`/`page_end` on every chunk. It changes neither the text nor the
    content_hash: an unchanged document is not re-embedded for it."""
    # Punto unico di passaggio: ogni connettore accoda da qui, quindi bonificare
    # qui vale per tutti. Correggere il solo Nextcloud avrebbe lasciato la
    # trappola armata per Paperless, AFFiNE, HiNotes, gli allegati email e gli
    # archivi — sorgenti che estraggono testo dagli stessi tipi di file.
    where = f"{source}/{doc_id or title}"
    text = scrub_text(text, where).strip()
    title = scrub_text(title)
    doc_id = scrub_text(doc_id)
    if ocr_metadata:
        ocr_metadata = scrub_json(ocr_metadata)
    if not text or len(text) < MIN_DOC_CHARS:
        # Il rifiuto era MUTO: `False` qui dentro e' indistinguibile da «gia'
        # aggiornato» per tutti i chiamanti, che lo usano solo per contare. Una
        # riga di log e' la differenza fra un documento assente e un documento
        # assente di cui si sa il perche'.
        log.debug(f"skip {where}: {len(text)} caratteri < {MIN_DOC_CHARS}")
        return False
    tags, category = await auto_tag(text, title)
    priority = 20 if source in {"calendar", "digest", "monica", "wearables"} else (200 if file_type in {"mp4", "mov", "mkv", "avi", "audio", "video"} else 100)
    payload = {"text": text, "source": source, "title": title, "doc_id": doc_id,
               "file_type": file_type, "user_id": user or INGEST_USER,
               "content_hash": content_hash, "pipeline_version": RAG_PIPELINE_VERSION,
               "priority": priority}
    # tags e category arrivano da un LLM: passano dalla stessa bonifica, un
    # modello puo' restituire qualunque cosa e finisce nello stesso jsonb.
    if tags: payload["tags"] = scrub_json(tags)
    if category: payload["category"] = scrub_text(category)
    if ocr_metadata: payload["ocr_metadata"] = ocr_metadata
    day = _iso_day(doc_date)
    if day: payload["doc_date"] = day
    if meta:
        # Same whitelist as eri-rag-api's `normalize_meta`: only these two
        # keys, only non-empty strings. Filtering here too means a stray
        # field from an upstream API never even leaves this process.
        scrubbed = scrub_json(meta)
        clean_meta = {k: scrub_text(str(scrubbed[k])) for k in ("correspondent", "document_type")
                     if isinstance(scrubbed.get(k), str) and scrubbed[k].strip()}
        if clean_meta: payload["meta"] = clean_meta

    # Un libro universitario non entra in una richiesta sola: il modello di
    # eri-rag-api si ferma a 2M caratteri e rispondeva 422 `string_too_long`,
    # cioe' il documento intero veniva rifiutato e il giro proseguiva: libri
    # interi sparivano cosi' da Nextcloud, tutti in silenzio.
    # Le parti conservano lo stesso doc_id (vedi il commento in IngestRequest
    # lato RAG): il suffisso nel doc_id avrebbe fatto cancellare le parti 2..N
    # dallo spazzino degli obsoleti al giro successivo.
    starts: list = []
    if pages:
        try:
            starts = page_map.page_starts(text, [(int(n), scrub_text(str(t or ""))) for n, t in pages])
        except Exception as e:  # pages are a bonus: never lose the document for them
            log.warning(f"pages: '{where}' non mappate ({e})")
    spans = split_spans(text)
    parts = [text[a:b] for a, b in spans]
    if len(parts) > 1:
        log.info(f"RAG: '{title}' e' lungo {len(text)} caratteri → {len(parts)} parti "
                 f"(tetto {RAG_PART_MAX_CHARS})")
    queued = False
    for i, part_text in enumerate(parts):
        part_payload = dict(payload, text=part_text, part_index=i, part_total=len(parts))
        if starts:
            ps = page_map.slice_starts(starts, *spans[i])
            if ps:
                part_payload["page_starts"] = ps
        if await _enqueue_rag_part(part_payload, source, doc_id, title, user, i, len(parts)):
            queued = True
    return queued

async def _enqueue_rag_part(payload: dict, source: str, doc_id: str, title: str,
                            user: str, part_index: int, part_total: int) -> bool:
    """Accoda una parte. Ritorna True se ha creato lavoro nuovo."""
    part = f" [parte {part_index + 1}/{part_total}]" if part_total > 1 else ""
    for attempt, delay in enumerate((2, 8, 30), start=1):
        try:
            result = (await _rag_post("/v1/jobs/ingest", json=payload)).json()
            # A completed identical job needs no new work; queued/running work is durable.
            return result.get("status") not in {"succeeded", "already_indexed"}
        except httpx.HTTPStatusError as e:
            # Un 4xx e' deterministico: ritentarlo tre volte con 40 s di attese
            # non lo fa passare, ritarda soltanto le sorgenti che vengono dopo.
            # E il corpo della risposta va stampato: `raise_for_status` lo
            # butta via, ed e' li' che FastAPI scrive QUALE campo ha rifiutato.
            # Senza, un 422 dice solo "Unprocessable Entity" — la ragione per
            # cui e' servita mezza giornata per capire che erano i caratteri.
            if 400 <= e.response.status_code < 500 and e.response.status_code != 429:
                detail = " ".join(e.response.text.split())[:300]
                log.error(f"RAG queue enqueue RIFIUTATO source={source} doc_id='{doc_id}' "
                          f"title='{title}'{part} user={user or INGEST_USER}: "
                          f"HTTP {e.response.status_code} {detail}")
                _enqueue_failures.append((doc_id or title,
                                          f"HTTP {e.response.status_code} {detail}"[:200]))
                return False
            if attempt == 3:
                log.error(f"RAG queue enqueue FAILED source={source} doc_id='{doc_id}' "
                          f"title='{title}'{part} user={user or INGEST_USER}: {e}")
                _enqueue_failures.append((doc_id or title, " ".join(str(e).split())[:200]))
                return False
            await asyncio.sleep(delay)
        except Exception as e:
            if attempt == 3:
                # Un accodamento che fallisce muore PRIMA che la riga del job
                # esista, quindi nessun contatore di `ingest_jobs` lo vedra' mai:
                # se non lo registriamo qui, il documento sparisce senza lasciare
                # traccia e viene ritentato per sempre a ogni ciclo. Livello
                # `error` (non `warning`) e doc_id in chiaro perche' questo e'
                # esattamente il documento che non verra' indicizzato.
                log.error(f"RAG queue enqueue FAILED source={source} doc_id='{doc_id}' title='{title}'{part} user={user or INGEST_USER}: {e}")
                # Il motivo va su una riga sola: finisce in `last_error`, che la
                # dashboard e /v1/today mostrano troncato a 300 caratteri.
                _enqueue_failures.append((doc_id or title, " ".join(str(e).split())[:200]))
                return False
            await asyncio.sleep(delay)
    return False

async def queue_worker():
    """Single durable worker. A lease makes abandoned work retry after restart."""
    worker_id = f"ingest-{os.getenv('HOSTNAME', 'local')}-{os.getpid()}"
    while True:
        try:
            response = await _rag_post("/v1/jobs/claim", json={"worker_id": worker_id, "lease_seconds": 900})
            job = response.json().get("job")
            if not job:
                await asyncio.sleep(int(os.getenv("RAG_QUEUE_POLL_SECONDS", "15")))
                continue
            job_id, kind, payload = str(job["id"]), job.get("kind"), job.get("payload") or {}
            if kind != "rag_ingest":
                raise RuntimeError(f"unsupported queue job kind {kind}")
            try:
                r = await _rag_post("/v1/ingest", json=payload)
                await _rag_post(f"/v1/jobs/{job_id}/complete", json={"success": True})
                log.info(f"RAG queue: job {job_id[:8]} {r.json().get('status', 'done')}")
            except Exception as e:
                log.warning(f"RAG queue: job {job_id[:8]} failed: {e}")
                try:
                    await _rag_post(f"/v1/jobs/{job_id}/complete", json={"success": False, "error": str(e)[:1000]})
                except Exception as complete_error:
                    log.error(f"RAG queue: cannot record failure {job_id[:8]}: {complete_error}")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning(f"RAG queue worker error: {e}")
            await asyncio.sleep(10)

async def rag_fetch_known(source: str, only_user: str = "") -> dict:
    """Return {doc_id: {user_id: content_hash}} for one source.

    Keeping every owner prevents one user's document from masking another's
    document with the same external ID.

    `only_user` restringe la vista a un solo proprietario, ed è obbligatorio per
    i connettori per-utente: quelli girano una volta per persona e il risultato
    finisce in `stale_in_window()`, che considera obsoleto tutto ciò che è noto
    ma non è stato appena visto. Senza il filtro, il giro di un utente
    dichiarerebbe obsoleti i documenti di tutti gli altri e li cancellerebbe.
    """
    known: dict = {}
    try:
        async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
            for uid in ([only_user] if only_user else all_users()):
                r = await c.get(f"{RAG_API}/v1/sources",
                                params={"user_id": uid, "source": source})
                r.raise_for_status()
                for item in r.json().get("sources", []):
                    known.setdefault(item["doc_id"], {})[uid] = f"{item.get('content_hash', '')}\0{item.get('pipeline_version', 'v1')}"
    except Exception as e:
        log.warning(f"rag_fetch_known failed for '{source}': {e}")
    return known

def is_known_unchanged(known: dict, doc_id: str, h: str, owner: str) -> bool:
    return known.get(doc_id, {}).get(owner) == f"{h}\0{RAG_PIPELINE_VERSION}"

async def purge_distilled(source: str, doc_id: str, user: str) -> int:
    """Delete the memories distilled from one document for one (former) owner.

    The RAG copy of a document that changes owner was always removed; the facts
    the weekly distiller extracted from it were not (audit 2026-10-11, finding
    26): a payslip re-routed from `family` to `alice` left its salary facts in
    `family`, readable by everyone in it. mem0-api deletes them on the internal
    route (service token). A failure is logged and returns None: the caller
    then keeps the previous owner's RAG copy, so the next cycle sees the owner
    change again and retries (code review 2026-10-23)."""
    if not user:
        return 0
    try:
        async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
            r = await c.post(f"{MEM0_API}/v1/internal/distilled/purge",
                             json={"user_id": user, "source": source, "doc_id": doc_id})
            r.raise_for_status()
            n = int(r.json().get("deleted", 0))
        if n:
            log.info(f"{source}: '{doc_id}' — {n} distilled memories of {user} purged")
        return n
    except Exception as e:
        log.warning(f"purge_distilled failed for '{source}/{doc_id}' ({user}): {e}")
        return None

async def evict_if_owner_changed(known: dict, doc_id: str, owner: str, source: str,
                                 per_user_mirror: bool = False):
    """A document moved between users: remove its previous source copy AND the
    memories distilled from it for the previous owner.

    `per_user_mirror`: delete only the previous owner's Markdown mirror (for
    per-user sources where the same doc_id can legitimately exist under two
    owners, like a calendar UID)."""
    for previous_owner in list(known.get(doc_id, {})):
        if previous_owner != owner:
            # Facts first: the RAG inventory is what remembers the previous
            # owner. Removing the RAG copy before a failed purge would forget
            # it, and the distilled facts would stay with them for good.
            if await purge_distilled(source, doc_id, previous_owner) is None:
                log.error(f"{source}: '{doc_id}' moved from {previous_owner}, but its distilled "
                          f"memories could not be purged: RAG copy kept, retried next cycle")
                continue
            await rag_delete(doc_id, source, previous_owner)
            delete_markdown(source, doc_id, user=previous_owner if per_user_mirror else "")
            log.info(f"{source}: '{doc_id}' moved {previous_owner} → {owner or 'quarantine'}, re-indexing")

async def rag_delete_known_owners(doc_id: str, source: str, known: dict) -> int:
    """Delete a stale document only from owners recorded for that source."""
    owners = (known.get(doc_id) or {}).keys()
    return sum([await rag_delete(doc_id, source, owner) for owner in owners])

async def rag_delete(doc_id: str, source: str, user: str | None = None) -> int:
    """Delete only one source document; never delete an unrelated same-ID row."""
    try:
        params = {"source": source}
        if user:
            params["user_id"] = user
        async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
            # Nextcloud ids are WebDAV hrefs (slashes, spaces, '?'): encoded whole.
            r = await c.delete(f"{RAG_API}/v1/source/{quote(doc_id, safe='')}", params=params)
            r.raise_for_status()
            return r.json().get("deleted", 0)
    except Exception as e:
        log.warning(f"rag_delete failed for '{source}/{doc_id}': {e}")
        return 0

DISTILL_WEEKLY_PROMPT = """You are the conservative curator of {user}'s long-term personal memory.

Review ONE complete source document. Extract facts ONLY when they are explicitly about {user} (or their household/agent context) and materially useful long-term: financial/legal obligations, owned assets, durable preferences, important relationships, medical facts explicitly stated, significant commitments or dated events.

Never extract generic knowledge, course/book/manual content, instructions, professional reference material, document boilerplate, opinions of third parties, or facts merely mentioned in a document. A technical document, textbook, receipt without a durable commitment, or generic scan normally produces no memory.

NEVER extract a one-off amount. A single month's electricity bill, one quarter's condo charges, one invoice total, one payment already made: these are already searchable in the document archive and do not belong in memory. Extract the durable thing behind them instead — the subscription, the contract, the recurring obligation, the rate — or nothing at all. If the only thing you can say is "X cost N euros on date D", return nothing.

`fact_key`: a stable snake_case identifier that says WHICH fact a memory is, so that a newer value of the SAME fact replaces the old one and nothing else does. Return the exact same key for the same fact in every document, even when the value differs.

{key_policy_rules}

A fact_key names ONE ATOMIC VALUE — a number, an amount, a date, an address, a single name — never a topic, a category, or a bundle of clauses. Test it like this: two facts may share a key ONLY if they are different VALUES of the same measurable thing, such that stating both at once would be a contradiction. "Salary is 2800" and "salary is 2900" contradict: same key. "The probation period is 4 months" and "the contract forbids competing employment" do NOT contradict — they are separate clauses that coexist, so they get NO key, even though both concern the employment contract. Never invent umbrella keys like `employment_contract_terms`, `insurance_details`, `account_info`: collapsing those destroys real facts. When in doubt, return null — a duplicate is a nuisance, a deleted fact is a loss.

REUSE AN EXISTING KEY WHENEVER ONE FITS. Below is the list of keys already in use in this brain. If the fact you are extracting is the same measurable thing as one of them, you MUST return that exact key, character for character. Inventing `favorite_protein_brand` when `favorite_nutrition_brand` already exists defeats the entire mechanism: the two never collapse and both stay live, contradicting each other.

CLASSES ALREADY IN USE (reuse the class name; add the `:<period/identifier>` part yourself when its policy needs it):
{known_keys}

If none fits, pick a class from this vocabulary (the shape of the key is in brackets; a class that is not listed here never replaces anything):
{key_vocabulary}

Singular and stable: `phone_mobile` not `phone_numbers`. Distinguish gross from net, monthly from annual, home from work — they are different facts, not different values of one. A payslip is `payslip_net:<YYYY-MM>`, never `salary_net_monthly`: that one is only for the GENERAL monthly salary.

For facts that legitimately accumulate (separate commitments, distinct assets, distinct relationships, distinct contractual clauses), return null.

`valid_from`: the date the fact became true IN THE REAL WORLD, read from the document — the month a payslip covers, the date a contract takes effect, the day a subscription starts. Return null if the document gives no such evidence; the ingest will then fall back to the document's own date. Never guess, and never use the upload or scan time.

Return JSON only: an array of objects with keys `fact` (Italian, concise), `category` (finance|legal|relationship|asset|health|commitment|preference|technical), `fact_key` (snake_case or null), `valid_from` (YYYY-MM-DD or null), `confidence` (0..1), and `evidence` (short quote or description). Return [] unless every fact is direct, personal, durable and confidence >= 0.85.

Source: {source}
Title: {title}
Source timestamp: {source_date}
Owner: {user}

Document:
{text}
"""

async def enqueue_weekly_distill(source: str, title: str, doc_id: str, content_hash: str,
                                 user: str, source_date: str = ""):
    """Durably queue only new/changed eligible documents; no immediate LLM call."""
    try:
        async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
            r = await c.post(f"{RAG_API}/v1/distill/candidates", json={
                "user_id": user or INGEST_USER, "source": source, "title": title,
                "doc_id": doc_id, "content_hash": content_hash, "source_date": source_date or ""})
            r.raise_for_status()
        log.info(f"Distill weekly queued: {source}/{title}")
    except Exception as e:
        # RAG remains correct; a later content change retries candidate registration.
        log.warning(f"Distill candidate enqueue failed '{title}': {e}")

def _distill_fact_key(raw, fact: str, date: str, has_doc: bool) -> str:
    """The `fact_key` to send for a distilled fact. Plain keys are cleaned as ever; a key with a discriminator, or of a class
    that needs one, goes through the registry: an IBAN/plate/mandate id is replaced by a salted hash verified against the
    fact text BEFORE the key is logged or sent (SPEC §287), a period is validated, anything unverifiable is dropped."""
    k = str(raw or "").strip().lower().replace(" ", "_")
    base = k.split(":", 1)[0]
    cls = fact_classes.lookup(base)
    if ":" in k or (cls is not None and cls.disc):
        return fact_policy.canonicalize(k, fact, date, has_doc, rewrite_aliases=cls is not None and base == cls.name)
    return re.sub(r"[^a-z0-9_]", "", k)[:60]

def _parse_facts(out: str) -> list:
    """Estrae la lista di fatti dalla risposta del modello, tollerando le tre
    forme che produce davvero.

    Il parser originale cercava solo `\\[.*\\]`. Misurato il 2026-07-28: dopo aver
    allungato il prompt con l'elenco delle fact_key esistenti, il modello ha
    iniziato a restituire gli oggetti separati da virgola SENZA le parentesi
    quadre. Il risultato era che fatti perfettamente validi — con le chiavi
    riusate correttamente e le date giuste — venivano scartati in silenzio: nessun
    errore, zero memorie, e nessun modo di accorgersene guardando i log.

    Un parser rigido su un output di LLM e' una perdita di dati mascherata da
    correttezza.
    """
    out = re.sub(r"```(?:json)?\s*|\s*```", "", out).strip()
    # 1) un vero array
    m = re.search(r"\[.*\]", out, re.DOTALL)
    if m:
        try:
            v = json.loads(m.group())
            if isinstance(v, list):
                return v
        except json.JSONDecodeError:
            pass
    # 2) oggetti separati da virgola, senza parentesi quadre
    if out.startswith("{"):
        try:
            v = json.loads("[" + out.rstrip(",") + "]")
            if isinstance(v, list):
                return v
        except json.JSONDecodeError:
            pass
    # 3) ultimo tentativo: raccogli gli oggetti bilanciati uno per uno
    facts, depth, start = [], 0, None
    for i, ch in enumerate(out):
        if ch == "{":
            if depth == 0: start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                try:
                    o = json.loads(out[start:i + 1])
                    if isinstance(o, dict): facts.append(o)
                except json.JSONDecodeError:
                    pass
                start = None
    if facts:
        return facts
    raise RuntimeError("weekly distill: nessun JSON riconoscibile nella risposta")


async def run_weekly_distill():
    """Consume new/changed documents once per week, preserving semantic dates."""
    worker_id = f"weekly-distill-{os.getenv('HOSTNAME', 'local')}-{os.getpid()}"
    processed = 0
    log.info(f"=== Distillazione settimanale avviata (modello={DISTILL_MODEL}, "
             f"max={DISTILL_MAX_DOCS or 'illimitato'}) ===")
    # Le fact_key gia' in uso, lette UNA volta per esecuzione: se il modello non
    # le vede, ne inventa una nuova a ogni documento e la supersessione non
    # collassa piu' niente (misurato: tre chiavi diverse per la stessa marca di
    # integratori). Se la chiamata fallisce si prosegue col vocabolario canonico
    # del prompt: peggio, ma non un motivo per fermare la distillazione.
    known_keys_block = "(nessuna ancora)"
    try:
        async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
            r = await c.get(f"{MEM0_API}/v1/memories/fact-keys", params={"limit": 250})
            r.raise_for_status()
            keys = [k["key"] for k in r.json().get("fact_keys", []) if k.get("key")]
            if keys:
                # solo i nomi di classe: una chiave con discriminatore nell'elenco verrebbe copiata su un altro conto o mese
                known_keys_block = ", ".join(fact_classes.class_names_only(keys))
                log.info(f"Distill: {len(keys)} fact_key gia' in uso passate al modello")
    except Exception as e:
        log.warning(f"Distill: impossibile leggere le fact_key esistenti ({e}), uso solo il vocabolario canonico")
    while True:
        if DISTILL_MAX_DOCS and processed >= DISTILL_MAX_DOCS:
            log.info(f"Distill weekly: raggiunto il tetto di {DISTILL_MAX_DOCS} documenti, mi fermo")
            break
        try:
            async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
                r = await c.post(f"{RAG_API}/v1/distill/candidates/claim", json={
                    "worker_id": worker_id, "lease_seconds": 14400})
                r.raise_for_status(); candidate = r.json().get("candidate")
            if not candidate:
                break
            cid = str(candidate["id"])
            try:
                path = md_path(candidate["source"], candidate["title"], candidate["doc_id"], candidate["user_id"])
                if not os.path.exists(path):
                    raise RuntimeError("markdown mirror missing")
                raw = open(path, encoding="utf-8", errors="ignore").read()
                text = raw.split("---", 2)[-1].strip() if raw.startswith("---") else raw
                if len(text) > DISTILL_FULL_DOC_MAX_CHARS:
                    log.warning(f"Distill weekly skip '{candidate['title']}': {len(text)} chars exceeds full-doc ceiling")
                    facts = []
                else:
                    prompt = DISTILL_WEEKLY_PROMPT.format(
                        user="the household" if candidate["user_id"] == SHARED_SCOPE else candidate["user_id"].title(),
                        source=candidate["source"], title=candidate["title"],
                        known_keys=known_keys_block,
                        key_policy_rules=fact_classes.render_prompt_rules(),
                        key_vocabulary=fact_classes.render_prompt_vocabulary(),
                        source_date=candidate.get("source_date") or "unknown", text=text)
                    async with httpx.AsyncClient(timeout=900) as c:
                        r = await c.post(f"{LLM_BASE_URL}/chat/completions", headers={"Authorization": f"Bearer {LLM_API_KEY}"}, json={
                            "model": DISTILL_MODEL, "messages": [{"role":"user","content":prompt}],
                            # same reason as auto_tag: extracting facts from a document
                            # is structured reading, not deliberation. Measured on the
                            # benchmark payslip: 41.5s with thinking vs 10.9s without,
                            # same amounts, same dates, valid JSON both ways.
                            "chat_template_kwargs": {"enable_thinking": False},
                            "max_tokens": 4000, "temperature": 0.0})
                        r.raise_for_status(); msg=r.json()["choices"][0]["message"]
                    out=(msg.get("content") or msg.get("reasoning_content") or "").strip()
                    facts=_parse_facts(out)
                accepted=0
                for item in facts[:5]:
                    if not isinstance(item,dict): continue
                    fact=(item.get("fact") or "").strip(); confidence=float(item.get("confidence") or 0)
                    date=(item.get("valid_from") or "").strip()
                    if len(fact)<10 or confidence < .85 or (date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}",date)):
                        continue
                    # Fact date, in order of trust: what the document says → the
                    # document's own date → nothing. Never ingestion time: mem0-api
                    # stamps today when valid_from is absent, which is how many
                    # contradictory salary memories all ended up dated on the day
                    # of the backfill instead of the months their payslips covered.
                    if not date:
                        date = _doc_date(candidate.get("source_date"))
                    # un identificatore (IBAN, targa, mandato) non resta mai nella chiave: canonicalize() lo sostituisce con
                    # un hash salato verificato sul testo, PRIMA di qualunque log. La parte di classe e' normalizzata come prima.
                    fact_key=_distill_fact_key(item.get("fact_key"), fact, date, bool(candidate.get("doc_id")))
                    # Rete contro le chiavi ombrello. Il prompt le vieta, ma il
                    # modello ci ricasca: in un pilota ha prodotto
                    # `education_contract_details` su un contratto d'iscrizione.
                    # Una chiave così raggruppa clausole che COESISTONO (durata,
                    # tasse, foro competente) e la supersessione ne archivierebbe
                    # tutte tranne una. Un doppione è una seccatura, un fatto
                    # cancellato è una perdita: nel dubbio nessuna chiave.
                    if fact_key and UMBRELLA_KEY.search(fact_key.split(":", 1)[0]):
                        log.info(f"Distill: scartata chiave ombrello '{fact_key}'")
                        fact_key=""
                    meta={"source":candidate["source"],"source_doc_id":candidate["doc_id"],"title":candidate["title"],
                          "content_hash":candidate["content_hash"],"distilled":True,"distill_version":DISTILL_VERSION,
                          "category":(item.get("category") or "personal").lower(),"confidence":confidence,
                          "evidence":(item.get("evidence") or "")[:500],"tags":["distilled",candidate["source"]]}
                    if date: meta["valid_from"]=date
                    if fact_key: meta["fact_key"]=fact_key
                    async with httpx.AsyncClient(timeout=60, headers=_REST_H) as c:
                        # infer=False: il fatto è GIÀ stato estratto e curato dal
                        # distillatore, è una frase atomica. Lasciando il default
                        # True, mem0 ci fa sopra una SECONDA passata LLM — inutile
                        # (non c'è altro da estrarre da una frase già atomica), e
                        # costosa: fino a 5 fatti per documento, cioè migliaia di
                        # chiamate ridondanti sui 731 in coda.
                        # Ma soprattutto rompe le passate su un modello alternativo:
                        # quella seconda chiamata va su LLM_MODEL=eri-nothink, e se la
                        # distillazione gira sul 26B (gruppo exclusive) gemma NON può
                        # partire — misurato 2026-07-28, ogni scrittura falliva con
                        # 500 "upstream command exited prematurely".
                        # La deduplica non si perde: la fa fact_key in mem0-api,
                        # meglio di quanto facesse l'infer.
                        mr=await c.post(f"{MEM0_API}/v1/memories/",json={"messages":[{"role":"user","content":fact}],"user_id":candidate["user_id"],"metadata":meta,"infer":False})
                        mr.raise_for_status()
                    accepted+=1
                async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
                    r=await c.post(f"{RAG_API}/v1/distill/candidates/{cid}/complete",json={"success":True}); r.raise_for_status()
                log.info(f"Distill weekly: '{candidate['title']}' → {accepted} memorie")
                processed+=1
            except Exception as e:
                log.warning(f"Distill weekly failed '{candidate.get('title','?')}': {e}")
                async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
                    await c.post(f"{RAG_API}/v1/distill/candidates/{cid}/complete",json={"success":False,"error":str(e)[:1000]})
        except Exception as e:
            log.error(f"Distill weekly worker error: {e}"); break
    log.info(f"=== Distillazione settimanale completata: {processed} documenti ===")

async def distill_to_memory(text: str, title: str, source: str, user: str = ""):
    user = user or INGEST_USER
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS]
    prompt = DISTILL_PROMPT.format(
        text=text, user="the household" if user == SHARED_SCOPE else user.title())
    try:
        async with httpx.AsyncClient(timeout=300) as c:
            r = await c.post(f"{LLM_BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {LLM_API_KEY}"},
                json={
                    "model": LLM_MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    # Qwopus is a reasoning model: thinking tokens count toward
                    # max_tokens, so leave enough headroom or content comes back null
                    "max_tokens": 8000,
                    "temperature": 0.1,
                })
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            # content can still be null if thinking exhausts the budget —
            # fall back to reasoning_content (the array often appears there)
            content = (msg.get("content") or msg.get("reasoning_content") or "").strip()
            if not content:
                log.warning(f"Distill empty LLM response for '{title}'")
                return
            content = re.sub(r'```json\s*|\s*```', '', content).strip()
            match = re.search(r'\[.*\]', content, re.DOTALL)
            if not match:
                return
            facts = json.loads(match.group())
            if not isinstance(facts, list) or not facts:
                return
            log.info(f"Distilled {len(facts)} facts from '{title}'")
            for fact in facts[:5]:
                if not isinstance(fact, str) or len(fact.strip()) < 10:
                    continue
                async with httpx.AsyncClient(timeout=60, headers=_REST_H) as c2:
                    await c2.post(f"{MEM0_API}/v1/memories/", json={
                        "messages": [{"role": "user", "content": fact}],
                        "user_id": user,
                        "metadata": {"source": source, "title": title, "distilled": True}
                    })
                log.info(f"  → Memory: {fact[:80]}")
    except json.JSONDecodeError as e:
        log.warning(f"Distill JSON parse failed for '{title}': {e}")
    except Exception as e:
        log.warning(f"Distill failed for '{title}': {e}")


# ── PDF extraction (PDFium text + vision fallback) ──────────────────────────
#
# Text and page images come from extractors/pdf.py: PDFium (pypdfium2) with a
# per-page pdfminer.six fallback, no AGPL code in the image. Benchmark against
# the pymupdf this replaced: docs/benchmarks/pdf-epub-msg.md.

async def extract_pdf(pdf_bytes: bytes, fname: str = "") -> str:
    try:
        from extractors import pdf as pdfx
        from extractors.ocr_image import shrink as ocr_shrink
        pages_text = pdfx.page_texts(pdf_bytes)
        page_count = len(pages_text)
        full_text  = "\n".join(pages_text).strip()
        avg_chars  = len(full_text) / max(page_count, 1)

        if avg_chars >= PDF_CHARS_PER_PAGE:
            log.info(f"extract: '{fname}' → {pdfx.engine_name()} ({avg_chars:.0f} chars/page)")
            PDF_PAGES.set([(i + 1, t) for i, t in enumerate(pages_text)])
            return full_text

        log.info(f"extract: '{fname}' → vision-fallback (sparse {avg_chars:.0f} chars/page)")
        pages_to_do = min(page_count, PDF_VISION_MAX_PAGES)
        extracted   = []
        ocr_pages = []
        numbers = []
        with pdfx.PdfPages(pdf_bytes) as doc:
            async with httpx.AsyncClient(timeout=300) as c:
                for i in range(pages_to_do):
                    png = doc.render_png(i, dpi=150)
                    # a very large page (a poster, a drawing) is capped like a
                    # photo; an A4 at 150 dpi (1240×1754) is never touched
                    png, _ = ocr_shrink(png)
                    try:
                        # ocr-proxy owns prompt + bbox/preamble cleanup (POST /ocr)
                        r = await c.post(f"{OCR_PROXY_URL}/ocr",
                            headers={"X-Filename": f"page-{i+1}.png"},
                            content=png)
                        r.raise_for_status()
                        result = r.json()
                        page_text = (result.get("text") or "").strip()
                        if page_text:
                            extracted.append(page_text)
                            ocr_pages.append(result)
                            numbers.append(i + 1)
                    except Exception as e:
                        log.warning(f"PDF '{fname}' page {i+1} vision error: {e}")

        if extracted:
            confidences = [float(page.get("ocr_confidence") or 0.0) for page in ocr_pages]
            minima = [float(page.get("ocr_min_confidence") or 0.0) for page in ocr_pages]
            OCR_METADATA.set({"ocr_engine": ocr_pages[0].get("ocr_engine", "pp-ocrv6-medium-openvino"), "ocr_confidence": round(sum(confidences) / len(confidences), 4) if confidences else 0.0, "ocr_min_confidence": round(min(minima), 4) if minima else 0.0, "ocr_pages": len(ocr_pages)})
            log.info(f"extract: '{fname}' → paddle-ocr ({len(extracted)}/{pages_to_do} pages ok)")
            PDF_PAGES.set(list(zip(numbers, extracted)))
            return "\n\n".join(extracted)

        log.warning(f"extract: '{fname}' → both PDF text and vision failed, skipping")
        return ""
    except Exception as e:
        log.warning(f"extract_pdf failed '{fname}': {e}")
        return ""


# ── Sync extractors ────────────────────────────────────────────────────────

def _extract_docx(data: bytes) -> str:
    import docx
    doc   = docx.Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for tbl in doc.tables:
        for row in tbl.rows:
            row_txt = '\t'.join(c.text for c in row.cells if c.text.strip())
            if row_txt:
                parts.append(row_txt)
    return '\n'.join(parts)

def _extract_xlsx(data: bytes) -> str:
    import openpyxl
    wb    = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts = []
    for name in wb.sheetnames:
        ws = wb[name]
        parts.append(f"[Sheet: {name}]")
        for row in ws.iter_rows(values_only=True):
            row_txt = '\t'.join(str(v) for v in row if v is not None)
            if row_txt.strip():
                parts.append(row_txt)
    return '\n'.join(parts)

def _extract_xls(data: bytes) -> str:
    import xlrd
    wb    = xlrd.open_workbook(file_contents=data)
    parts = []
    for name in wb.sheet_names():
        ws = wb.sheet_by_name(name)
        parts.append(f"[Sheet: {name}]")
        for i in range(ws.nrows):
            row_txt = '\t'.join(str(ws.cell_value(i, j)) for j in range(ws.ncols))
            if row_txt.strip():
                parts.append(row_txt)
    return '\n'.join(parts)

def _extract_pptx(data: bytes) -> str:
    from pptx import Presentation
    prs   = Presentation(io.BytesIO(data))
    parts = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    t = para.text.strip()
                    if t:
                        parts.append(t)
    return '\n'.join(parts)

def _extract_html(data: bytes) -> str:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(data, 'html.parser')
    for tag in soup(['script', 'style']):
        tag.decompose()
    return soup.get_text(separator='\n').strip()

def _extract_xml(data: bytes) -> str:
    import xml.etree.ElementTree as ET
    try:
        root  = ET.fromstring(data)
        texts = [t.strip() for t in root.itertext() if t.strip()]
        return '\n'.join(texts)
    except ET.ParseError:
        return re.sub(r'<[^>]+>', ' ', data.decode(errors='ignore')).strip()

def _extract_rtf(data: bytes) -> str:
    from striprtf.striprtf import rtf_to_text
    return rtf_to_text(data.decode(errors='ignore')).strip()

def _extract_ipynb(data: bytes) -> str:
    nb    = json.loads(data)
    parts = []
    for cell in nb.get('cells', []):
        src = ''.join(cell.get('source', []))
        if not src.strip():
            continue
        if cell.get('cell_type') == 'markdown':
            parts.append(src)
        elif cell.get('cell_type') == 'code':
            parts.append(f"```\n{src}\n```")
    return '\n\n'.join(parts)

def _extract_epub(data: bytes) -> str:
    # zipfile + OPF spine + BeautifulSoup (extractors/epub.py); was ebooklib (AGPL).
    from extractors.epub import epub_text
    return epub_text(data)

def _extract_eml(data: bytes) -> str:
    msg   = email.message_from_bytes(data, policy=email_policy.default)
    parts = [
        f"Subject: {msg.get('Subject', '')}",
        f"From: {msg.get('From', '')}",
        f"To: {msg.get('To', '')}",
    ]
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == 'text/plain':
                try:
                    parts.append(part.get_payload(decode=True).decode(errors='ignore'))
                except Exception:
                    pass
    else:
        try:
            parts.append(msg.get_payload(decode=True).decode(errors='ignore'))
        except Exception:
            pass
    return '\n'.join(parts).strip()

def _extract_msg(data: bytes) -> str:
    # olefile (extractors/msg.py); extract-msg (GPL) only if installed and chosen.
    from extractors.msg import msg_text
    return msg_text(data)


# ── Async extractors ───────────────────────────────────────────────────────

async def _extract_libreoffice(data: bytes, fname: str) -> str:
    with tempfile.TemporaryDirectory() as tmpdir:
        infile = os.path.join(tmpdir, fname)
        with open(infile, 'wb') as f:
            f.write(data)
        try:
            proc = await asyncio.create_subprocess_exec(
                'libreoffice', '--headless', '--convert-to', 'txt:Text',
                '--outdir', tmpdir, infile,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await asyncio.wait_for(proc.communicate(), timeout=30)
        except asyncio.TimeoutError:
            log.warning(f"LibreOffice timeout for '{fname}'")
            return ""
        except FileNotFoundError:
            log.warning(f"LibreOffice not found, skipping '{fname}'")
            return ""
        outfile = os.path.splitext(infile)[0] + '.txt'
        if os.path.exists(outfile):
            with open(outfile, 'r', errors='ignore') as f:
                return f.read().strip()
        log.warning(f"LibreOffice produced no output for '{fname}'")
        return ""

async def _extract_image_ocr(data: bytes, fname: str) -> str:
    # the proxy treats unknown extensions as plain text — force a known image ext
    if _file_ext(fname) not in {'.jpg', '.jpeg', '.png', '.webp', '.tif', '.tiff'}:
        fname = f"{fname}.jpg"
    # OCR_MAX_SIDE: a phone photo is capped before it reaches paddle-ocr
    # (memory and time; benchmark in docs/benchmarks/ocr-max-side.md)
    from extractors.ocr_image import shrink as ocr_shrink
    data, resized = ocr_shrink(data)
    if resized:
        log.info("OCR image shrunk %dx%d -> %dx%d", *resized)
    try:
        async with httpx.AsyncClient(timeout=180) as c:
            # ocr-proxy owns prompt + bbox/preamble cleanup (POST /ocr)
            r = await c.post(f"{OCR_PROXY_URL}/ocr",
                headers={"X-Filename": fname},
                content=data)
            r.raise_for_status()
            result = r.json()
            OCR_METADATA.set({"ocr_engine": result.get("ocr_engine", "pp-ocrv6-medium-openvino"), "ocr_confidence": float(result.get("ocr_confidence") or 0.0), "ocr_min_confidence": float(result.get("ocr_min_confidence") or 0.0), "ocr_pages": 1})
            return (result.get("text") or "").strip()
    except Exception as e:
        log.warning(f"Image OCR failed for '{fname}': {e}")
        return ""

async def _extract_archive_members(tmpdir: str) -> str:
    """Recursively extract text from all supported files in a directory."""
    parts = []
    for root, _, files in os.walk(tmpdir):
        for fn in sorted(files):
            if not _is_supported(fn):
                continue
            fpath = os.path.join(root, fn)
            with open(fpath, 'rb') as f:
                fdata = f.read()
            if len(fdata) < 500:
                continue
            text = await extract_text(fdata, fn)
            if text:
                parts.append(f"[{fn}]\n{text}")
    return '\n\n'.join(parts)

async def _extract_zip(data: bytes, fname: str) -> str:
    with tempfile.TemporaryDirectory() as tmpdir:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                zf.extractall(tmpdir)
        except Exception as e:
            log.warning(f"ZIP extract failed for '{fname}': {e}")
            return ""
        return await _extract_archive_members(tmpdir)

async def _extract_tar(data: bytes, fname: str) -> str:
    with tempfile.TemporaryDirectory() as tmpdir:
        try:
            with tarfile.open(fileobj=io.BytesIO(data)) as tf:
                tf.extractall(tmpdir)
        except Exception as e:
            log.warning(f"TAR extract failed for '{fname}': {e}")
            return ""
        return await _extract_archive_members(tmpdir)



async def _run_ffmpeg(args: list[str], fname: str, timeout: int = 300) -> bool:
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        if proc.returncode == 0:
            return True
        msg = (stderr or stdout).decode(errors='ignore').strip().splitlines()[-3:]
        log.warning(f"ffmpeg failed for '{fname}': {' | '.join(msg)}")
        return False
    except asyncio.TimeoutError:
        log.warning(f"ffmpeg timeout for '{fname}'")
        return False
    except FileNotFoundError:
        log.warning("ffmpeg not found, media extraction disabled")
        return False
    except Exception as e:
        log.warning(f"ffmpeg error for '{fname}': {e}")
        return False

async def _media_to_wav(src_path: str, dst_path: str, fname: str) -> bool:
    args = [
        'ffmpeg', '-nostdin', '-y', '-hide_banner', '-loglevel', 'error',
        '-i', src_path, '-vn', '-map', '0:a:0?', '-ac', '1', '-ar', '16000',
        '-t', str(MEDIA_MAX_SECONDS), dst_path,
    ]
    ok = await _run_ffmpeg(args, fname, timeout=MEDIA_TRANSCRIBE_TIMEOUT)
    return ok and os.path.exists(dst_path) and os.path.getsize(dst_path) > 1000

async def _transcribe_audio_path(path: str, fname: str) -> str:
    try:
        async with httpx.AsyncClient(timeout=MEDIA_TRANSCRIBE_TIMEOUT) as c:
            with open(path, 'rb') as f:
                files = {'file': (fname, f, _guess_mime(fname, 'audio/wav'))}
                data = {'model': ASR_MODEL}
                r = await c.post(f"{SPEACHES_URL.rstrip('/')}/v1/audio/transcriptions",
                                 data=data, files=files)
            r.raise_for_status()
            payload = r.json()
            if isinstance(payload, dict):
                return str(payload.get('text') or payload.get('transcript') or '').strip()
            return str(payload).strip()
    except Exception as e:
        log.warning(f"Audio transcription failed for '{fname}': {e}")
        return ""

async def _probe_media_duration(src_path: str, fname: str) -> float:
    try:
        proc = await asyncio.create_subprocess_exec(
            'ffprobe', '-v', 'error', '-show_entries', 'format=duration',
            '-of', 'default=noprint_wrappers=1:nokey=1', src_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        if proc.returncode != 0:
            msg = (stderr or stdout).decode(errors='ignore').strip()
            log.debug(f"ffprobe failed for '{fname}': {msg}")
            return 0.0
        return max(float(stdout.decode().strip() or 0), 0.0)
    except Exception as e:
        log.debug(f"ffprobe error for '{fname}': {e}")
        return 0.0

async def _sample_video_frames(src_path: str, tmpdir: str, fname: str) -> list[str]:
    duration = await _probe_media_duration(src_path, fname)
    if duration > 1:
        count = max(1, VIDEO_FRAME_COUNT)
        timestamps = [duration * (i + 0.5) / count for i in range(count)]
    else:
        timestamps = [i * max(VIDEO_FRAME_INTERVAL_SECONDS, 1) for i in range(VIDEO_FRAME_COUNT)]

    frames = []
    for idx, timestamp in enumerate(timestamps, start=1):
        out = os.path.join(tmpdir, f'frame_{idx:02d}.jpg')
        args = [
            'ffmpeg', '-nostdin', '-y', '-hide_banner', '-loglevel', 'error',
            '-ss', f'{timestamp:.3f}', '-i', src_path, '-an', '-frames:v', '1',
            '-vf', 'scale=768:-2', out,
        ]
        ok = await _run_ffmpeg(args, fname, timeout=60)
        if ok and os.path.exists(out) and os.path.getsize(out) > 1000:
            frames.append(out)
    return frames[:VIDEO_FRAME_COUNT]

async def _describe_video_frames(frame_paths: list[str], fname: str) -> str:
    if not frame_paths:
        return ""
    content = [{"type": "text", "text": VIDEO_FRAME_PROMPT}]
    try:
        for path in frame_paths:
            with open(path, 'rb') as f:
                b64 = base64.b64encode(f.read()).decode()
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
            })
        async with httpx.AsyncClient(timeout=300) as c:
            r = await c.post(f"{VISION_URL}/chat/completions",
                headers={"Authorization": f"Bearer {LLM_API_KEY}"},
                json={
                    "model": LLM_MODEL,
                    "messages": [{"role": "user", "content": content}],
                    "max_tokens": 8000,
                })
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            return (msg.get("content") or msg.get("reasoning_content") or "").strip()
    except Exception as e:
        log.warning(f"Video frame analysis failed for '{fname}': {e}")
        return ""

async def extract_media_file(path: str, fname: str) -> str:
    ext = _file_ext(fname)
    with tempfile.TemporaryDirectory() as tmpdir:
        wav_path = os.path.join(tmpdir, 'audio.wav')
        parts = []

        if ext in VIDEO_EXTS:
            log.info(f"extract: '{fname}' -> video audio+vision")
            if await _media_to_wav(path, wav_path, fname):
                transcript = await _transcribe_audio_path(wav_path, 'audio.wav')
                if transcript:
                    parts.append(f"[Audio transcript]\n{transcript}")
            frames = await _sample_video_frames(path, tmpdir, fname)
            visual = await _describe_video_frames(frames, fname)
            if visual:
                parts.append(f"[Visual summary]\n{visual}")
            return "\n\n".join(parts).strip()

        if ext in AUDIO_EXTS:
            log.info(f"extract: '{fname}' -> audio transcription")
            audio_path = wav_path if await _media_to_wav(path, wav_path, fname) else path
            transcript = await _transcribe_audio_path(audio_path, fname)
            if transcript:
                return f"[Audio transcript]\n{transcript}"
            return ""

    return ""

async def _download_to_temp(c: httpx.AsyncClient, file_url: str, suffix: str) -> tuple[str, int, str, int]:
    fd, tmp_path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    digest = hashlib.md5()
    total = 0
    status = 0
    try:
        async with c.stream('GET', file_url) as r:
            status = r.status_code
            if status != 200:
                return tmp_path, total, digest.hexdigest(), status
            with open(tmp_path, 'wb') as f:
                async for chunk in r.aiter_bytes():
                    if not chunk:
                        continue
                    total += len(chunk)
                    digest.update(chunk)
                    f.write(chunk)
        return tmp_path, total, digest.hexdigest(), status
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


# ── Dispatcher ─────────────────────────────────────────────────────────────

async def extract_text(data: bytes, fname: str) -> str:
    """Route file bytes to the right extractor, e restituisce testo bonificato.

    La bonifica sta qui e non solo in `rag_ingest` perche' da questo testo i
    chiamanti derivano ANCHE il content_hash e il mirror Markdown: se il NUL
    sparisse solo all'accodamento, l'hash e il file .md resterebbero calcolati su
    un testo diverso da quello indicizzato, e ogni ciclo vedrebbe il documento
    come cambiato. Bonificando a monte, le tre copie coincidono.
    """
    text = scrub_text(await _extract_text_raw(data, fname), fname)
    if not fname.lower().endswith('.pdf'):
        # an archive's member PDF must not lend its pages to the archive
        PDF_PAGES.set([])
    return text

async def _extract_text_raw(data: bytes, fname: str) -> str:
    """Route file bytes to the right extractor. Returns plain text or ''."""
    OCR_METADATA.set({})
    PDF_PAGES.set([])
    fn = fname.lower()
    try:
        # Plain text — read directly
        if fn.endswith(('.md', '.txt', '.csv', '.json', '.yaml', '.yml')):
            log.info(f"extract: '{fname}' → plain-text")
            return data.decode(errors='ignore').strip()

        if fn.endswith('.pdf'):
            return await extract_pdf(data, fname)

        if fn.endswith(('.html', '.htm')):
            log.info(f"extract: '{fname}' → html")
            return _extract_html(data)

        if fn.endswith('.xml'):
            log.info(f"extract: '{fname}' → xml")
            return _extract_xml(data)

        if fn.endswith('.rtf'):
            log.info(f"extract: '{fname}' → rtf")
            return _extract_rtf(data)

        if fn.endswith('.docx'):
            log.info(f"extract: '{fname}' → docx")
            return _extract_docx(data)

        if fn.endswith('.xlsx'):
            log.info(f"extract: '{fname}' → xlsx")
            return _extract_xlsx(data)

        if fn.endswith('.xls'):
            log.info(f"extract: '{fname}' → xls")
            return _extract_xls(data)

        if fn.endswith('.pptx'):
            log.info(f"extract: '{fname}' → pptx")
            return _extract_pptx(data)

        if fn.endswith('.doc'):
            log.info(f"extract: '{fname}' → libreoffice/doc")
            return await _extract_libreoffice(data, fname)

        if fn.endswith(('.pages', '.numbers', '.key')):
            log.info(f"extract: '{fname}' → libreoffice/apple")
            return await _extract_libreoffice(data, fname)

        if fn.endswith('.ipynb'):
            log.info(f"extract: '{fname}' → ipynb")
            return _extract_ipynb(data)

        if fn.endswith('.epub'):
            log.info(f"extract: '{fname}' → epub")
            return _extract_epub(data)

        if fn.endswith('.eml'):
            log.info(f"extract: '{fname}' → eml")
            return _extract_eml(data)

        if fn.endswith('.msg'):
            log.info(f"extract: '{fname}' → msg")
            return _extract_msg(data)

        if fn.endswith(('.jpg', '.jpeg', '.png', '.webp', '.tiff')):
            log.info(f"extract: '{fname}' → vision-ocr")
            return await _extract_image_ocr(data, fname)

        if fn.endswith('.zip'):
            log.info(f"extract: '{fname}' → zip")
            return await _extract_zip(data, fname)

        if fn.endswith(('.tar', '.tar.gz', '.tgz')):
            log.info(f"extract: '{fname}' → tar")
            return await _extract_tar(data, fname)

    except Exception as e:
        log.warning(f"extract_text error for '{fname}': {e}")
    return ""


# ── Source ingestors ───────────────────────────────────────────────────────

async def _siyuan_api(c: httpx.AsyncClient, path: str, payload: dict):
    r = await c.post(path, json=payload, headers={"Authorization": f"Token {SIYUAN_TOKEN}"})
    r.raise_for_status()
    body = r.json()
    if body.get("code", 0) != 0:
        raise RuntimeError(f"SiYuan {path}: {body.get('msg')}")
    return body.get("data")

async def siyuan_notebook_routes():
    """Configured SiYuan notebook ownership, or None when it cannot be read.

    None and not {}: with an empty map every notebook falls back to
    SIYUAN_OWNER, and a run with a transient mem0-api outage would re-label —
    evict and re-index — every notebook mapped to `family` or an agent. The
    caller skips the cycle instead."""
    try:
        async with httpx.AsyncClient(timeout=15, headers=_REST_H) as c:
            r = await c.get(f"{MEM0_API}/v1/siyuan/notebooks")
            r.raise_for_status()
        return {
            item["id"]: {"owner": item["owner_id"],
                         "distill_to_memory": bool(item.get("distill_to_memory"))}
            for item in r.json().get("notebooks", [])
            if item.get("id") and item.get("owner_id")
        }
    except Exception as e:
        log.warning(f"SiYuan: mapping notebook→owner non disponibile ({e}); ciclo saltato")
        return None

async def ingest_siyuan():
    """Embed SiYuan wiki notes into RAG so the shared knowledge base is
    semantically searchable (not just live keyword search) and rank-fused into
    ask_brain's document layer. The live /v1/knowledge/* path stays for freshness."""
    if not is_configured(SIYUAN_URL, SIYUAN_TOKEN):
        log.info("SiYuan: non configurato, skip"); return
    routes = await siyuan_notebook_routes()
    if routes is None:
        return
    known = await rag_fetch_known("siyuan")
    live_ids: set = set()
    n = 0
    try:
        async with httpx.AsyncClient(timeout=60, base_url=SIYUAN_URL) as c:
            # Paginate every root document. A fixed LIMIT coupled to stale cleanup
            # can delete valid documents beyond the first page.
            docs = []
            page_size, offset = 1000, 0
            while True:
                page = await _siyuan_api(c, "/api/query/sql", {"stmt":
                    "SELECT id, content, hpath, box, updated FROM blocks WHERE type='d' "
                    f"ORDER BY updated DESC LIMIT {page_size} OFFSET {offset}"}) or []
                docs.extend(page)
                if len(page) < page_size:
                    break
                offset += page_size
            completed = True
            for doc in docs:
                route = routes.get(doc.get("box") or "", {})
                owner = route.get("owner") or SIYUAN_OWNER
                distill = bool(route.get("distill_to_memory", False))
                raw_doc_id = doc.get("id", "")
                doc_id = f"siyuan:{raw_doc_id}" if raw_doc_id else ""
                title  = (doc.get("content") or doc.get("hpath") or "untitled").strip()
                if not doc_id:
                    continue
                try:
                    md = await _siyuan_api(c, "/api/export/exportMdContent", {"id": raw_doc_id})
                except Exception as e:
                    # Enumeration succeeded but this document was not read: retain
                    # its previous index rather than misclassifying it as stale.
                    completed = False
                    live_ids.add(doc_id)
                    log.warning(f"SiYuan export failed '{title}': {e}"); continue
                content = ((md or {}).get("content") or "").strip()
                live_ids.add(doc_id)
                if not content or len(content) < 40:
                    continue
                h = _md5(content)
                if is_known_unchanged(known, doc_id, h, owner) and md_exists("siyuan", title, doc_id, owner):
                    continue
                await evict_if_owner_changed(known, doc_id, owner, "siyuan")
                write_markdown(content, "siyuan", title, doc_id, h, user=owner)
                ok = await rag_ingest(content, "siyuan", title, doc_id,
                                      file_type="markdown", content_hash=h, user=owner)
                if ok:
                    n += 1
                    log.info(f"SiYuan RAG: '{title}' → {owner} ({len(content)} chars)")
                    if distill:
                        await enqueue_weekly_distill("siyuan", title, doc_id, h, owner,
                                                     _siyuan_date(doc.get("updated")))
        stale = set(known) - live_ids if completed else set()
        if not completed:
            log.warning("SiYuan: lettura parziale, cancellazioni stale saltate")
        for doc_id in stale:
            deleted = await rag_delete_known_owners(doc_id, "siyuan", known)
            delete_markdown("siyuan", doc_id)
            log.info(f"SiYuan: deleted stale doc_id={doc_id} ({deleted} chunks)")
        log.info(f"SiYuan: {n} nuovi/aggiornati, {len(stale)} eliminati")
    except Exception as e:
        log.error(f"SiYuan error: {e}")

# ── ERI Note's own store (SPEC §243) ─────────────────────────────────────────
# Notes of a person WITHOUT Nextcloud live in mem0-api (`/v1/internal/notes`);
# the Nextcloud ones reach the RAG as ordinary files of the Notes folder
# (`ingest_nextcloud`, source `nextcloud`), so each note is indexed once. This
# pulls the internal ones as source `notes`, doc_id `notes:<owner>:<id>`, the way
# SiYuan does: hash skip, stale deletion, Markdown mirror. The feed already
# leaves out the trash, notes migrated away and folders called `nobrain` (the
# internal store has no tags: the folder name is its equivalent of Nextcloud's
# `nobrain` tag), so those drop out of the RAG at the next pass as stale.
# A copy imported from Nextcloud is skipped only while the connector is linked AND
# nobody has edited it here (`edited`): its Nextcloud file is already indexed; once
# it is edited the Nextcloud file is stale and this one is the live text.
NOTES_MIN_CHARS = 40

async def ingest_notes():
    """Un giro per ogni persona; chi non ha note interne non produce nulla."""
    nc_linked = {u for u, cfg in connections("nextcloud")
                 if is_configured(cfg.get("url"), cfg.get("user"), cfg.get("password"))}
    failed = []
    for owner in all_users():
        try:
            await _ingest_notes_one(owner, owner in nc_linked)
        except Exception as e:
            # one person's failure must not leave the others unindexed; the source
            # is still reported failed at the end
            log.error(f"Notes[{owner}] error: {e}")
            failed.append(owner)
    if failed:
        raise RuntimeError("notes: ingest failed for " + ", ".join(failed))

async def _ingest_notes_one(owner: str, nextcloud_linked: bool):
    async with httpx.AsyncClient(timeout=60, headers=_REST_H) as c:
        r = await c.get(f"{MEM0_API}/v1/internal/notes/feed", params={"user_id": owner})
    if r.status_code == 404:
        log.info("Notes: mem0-api senza l'archivio note, skip"); return
    r.raise_for_status()                    # un feed illeggibile NON cancella nulla
    feed = r.json().get("notes") or []
    known = await rag_fetch_known("notes", only_user=owner)
    live_ids: set = set()
    n = 0
    for note in feed:
        # una nota importata da Nextcloud, con Nextcloud ancora collegato, e' gia'
        # indicizzata dai suoi file: due copie darebbero doppioni nelle risposte
        if (nextcloud_linked and str(note.get("source_ref") or "").startswith("nextcloud:")
                and not note.get("edited")):
            continue                        # unchanged since the import; an edited copy IS indexed
        doc_id = f"notes:{owner}:{note['id']}"
        title = (note.get("title") or "untitled").strip()
        content = (note.get("content") or "").strip()
        if len(content) < NOTES_MIN_CHARS:
            continue
        live_ids.add(doc_id)
        h = _md5(f"{title}\0{content}")
        if is_known_unchanged(known, doc_id, h, owner) and md_exists("notes", title, doc_id, owner):
            continue
        when = ""
        if note.get("modified"):
            when = datetime.fromtimestamp(int(note["modified"]), timezone.utc).strftime("%Y-%m-%d")
        write_markdown(content, "notes", title, doc_id, h, user=owner)
        ok = await rag_ingest(content, "notes", title, doc_id, file_type="markdown",
                              content_hash=h, user=owner, doc_date=when)
        if ok:
            n += 1
            log.info(f"Notes RAG: '{title}' → {owner} ({len(content)} chars)")
            await enqueue_weekly_distill("notes", title, doc_id, h, owner, when)
    stale = set(known) - live_ids
    for doc_id in stale:
        deleted = await rag_delete_known_owners(doc_id, "notes", known)
        delete_markdown("notes", doc_id, user=owner)
        log.info(f"Notes: deleted stale doc_id={doc_id} ({deleted} chunks)")
    log.info(f"Notes[{owner}]: {n} nuovi/aggiornati, {len(stale)} eliminati")

async def ingest_monica():
    """Un giro per ogni utente: in Monica ogni persona ha il proprio account e
    vede solo i propri contatti."""
    for owner, cfg in connections("monica"):
        if not is_configured(cfg.get("url"), cfg.get("token")):
            log.info(f"Monica[{owner}]: non configurato, skip"); continue
        try:
            await _ingest_monica_one(owner, cfg)
        except Exception as e:
            log.error(f"Monica[{owner}] error: {e}")

async def _ingest_monica_one(owner: str, cfg: dict):
    """Embed Monica CRM contacts (with notes + reminders) into RAG so people,
    relationships and important dates are retrievable via ask_brain."""
    MONICA_URL = cfg["url"]
    MONICA_TOKEN = cfg["token"]
    h_hdr = {"Authorization": f"Bearer {MONICA_TOKEN}", "Accept": "application/json"}
    known = await rag_fetch_known("monica", only_user=owner)
    state = load_state()
    live_ids: set = set()
    n = 0
    try:
        async with httpx.AsyncClient(timeout=45, base_url=MONICA_URL) as c:
            async def monica_get(path: str):
                for attempt in range(4):
                    r = await c.get(path, headers=h_hdr)
                    if r.status_code != 429:
                        return r
                    retry_after = r.headers.get("Retry-After", "")
                    try:
                        delay = min(max(float(retry_after), 1), 60)
                    except ValueError:
                        delay = min(2 ** attempt, 30)
                    log.warning(f"Monica rate limited: retry in {delay:.0f}s ({path})")
                    await asyncio.sleep(delay)
                return r

            completed = True
            page = 1
            while True:
                r = await monica_get(f"/api/contacts?page={page}&limit=60")
                if r.status_code != 200:
                    completed = False
                    log.warning(f"Monica contacts page {page}: HTTP {r.status_code}"); break
                body = r.json()
                for ct in body.get("data", []):
                    raw_cid = str(ct.get("id", ""))
                    cid = f"monica:{raw_cid}" if raw_cid else ""
                    name = ct.get("complete_name") or "unknown"
                    if not cid:
                        continue
                    live_ids.add(cid)
                    # Contact-list updated_at is a cheap, server-provided cursor.
                    # If it is unchanged, do not make the two expensive per-contact
                    # notes/reminders requests; the stored RAG/mirror is still valid.
                    stamp = ct.get("updated_at") or ""
                    # Gli id contatto ripartono da 1 in ogni account Monica:
                    # senza l'utente nella chiave due persone si sovrascriverebbero
                    # lo stato a vicenda. La chiave storica senza utente viene
                    # ancora letta, altrimenti il primo giro dopo l'aggiornamento
                    # ri-embedderebbe l'intera rubrica senza che sia cambiato nulla.
                    state_key = f"monica:{owner}:contact:{raw_cid}"
                    seen = state.get(state_key, state.get(f"monica:contact:{raw_cid}"))
                    seen = seen if isinstance(seen, dict) else {"source_version": seen}
                    if stamp and seen.get("source_version") == stamp and cid in known \
                       and md_exists("monica", name, cid, owner):
                        continue
                    # build a readable per-contact document
                    parts = [f"# {name}"]
                    if ct.get("description"): parts.append(ct["description"])
                    info = ct.get("information", {}) or {}
                    dates = (info.get("dates") or {})
                    if dates.get("birthdate", {}).get("date"):
                        parts.append(f"Birthday: {dates['birthdate']['date']}")
                    rel = (info.get("relationships") or {})
                    if rel:
                        parts.append("Relationships: " + json.dumps(rel)[:400])
                    # notes
                    try:
                        rn = await monica_get(f"/api/contacts/{raw_cid}/notes?limit=20")
                        for nt in (rn.json().get("data", []) if rn.status_code == 200 else []):
                            if nt.get("body"): parts.append("Note: " + nt["body"])
                    except Exception:
                        pass
                    # reminders
                    try:
                        rr = await monica_get(f"/api/contacts/{raw_cid}/reminders?limit=20")
                        for rm in (rr.json().get("data", []) if rr.status_code == 200 else []):
                            if rm.get("title"):
                                parts.append(f"Reminder: {rm['title']} ({rm.get('next_expected_date','')})")
                    except Exception:
                        pass
                    content = "\n".join(parts).strip()
                    if len(content) < 40:
                        continue
                    hh = _md5(content)
                    if is_known_unchanged(known, cid, hh, owner) and md_exists("monica", name, cid, owner):
                        continue
                    write_markdown(content, "monica", name, cid, hh, user=owner)
                    ok = await rag_ingest(content, "monica", name, cid,
                                          file_type="text", content_hash=hh, user=owner,
                                          doc_date=stamp)
                    if ok:
                        n += 1
                        log.info(f"Monica RAG: '{name}' → {owner}")
                    if stamp:
                        state[state_key] = {"source_version": stamp, "content_hash": hh}
                if not (body.get("links", {}) or {}).get("next"):
                    break
                page += 1

            # ── attività: le interazioni, che finora non entravano affatto ──
            #
            # Il difetto: i documenti `source='monica'` erano schede contatto in cui il testo utile era
            # il nome e basta — «Bob», «Bob Esempio (Bob)». Monica le
            # interazioni ce le HA, ed è stato verificato chiamandola:
            #   GET /api/activities → {"summary": "📸 2 foto insieme",
            #     "happened_at": "2026-03-02",
            #     "attendees": {"contacts": [{"first_name": "Bob", …}]}}
            # Nessuno gliele chiedeva. Il buco si vedeva solo dall'altro capo:
            # «quando ho visto X» non trovava risposta né qui né in calendario.
            #
            # PERCHÉ UN DOCUMENTO PER ATTIVITÀ e non righe in più nella scheda
            # del contatto. Non è un gusto, è una misura: il corto circuito
            # della scheda è `contact.updated_at`, e un'attività NON lo tocca.
            # Un contatto può avere `updated_at` fermo da settimane mentre
            # un'attività che lo riguarda ha un `updated_at` molto più recente.
            # Appese alla scheda, le attività nuove non avrebbero mai
            # provocato un reindex: il `continue` qui sopra salta il contatto
            # prima ancora di chiedere note e reminder. Sarebbe stato l'ennesimo
            # difetto muto, con il connettore verde e il corpus fermo.
            # Le altre due ragioni: un'attività ha più partecipanti
            # (`attendees.total`) e appesa alle schede verrebbe duplicata su
            # ciascuno; e un documento per attività ha una DATA propria, che è
            # esattamente ciò che «quando ho visto X» chiede.
            # Si tentano anche se la scansione dei contatti è fallita: sono due
            # collezioni indipendenti, e `completed` è già False, quindi la
            # potatura resta spenta comunque. Rinunciarvi perderebbe le
            # interazioni per un guasto che non le riguarda.
            page = 1
            while True:
                r = await monica_get(f"/api/activities?page={page}&limit=60")
                if r.status_code != 200:
                    # Stessa disciplina dei contatti: una scansione incompleta
                    # spegne la potatura invece di cancellare ciò che non ha
                    # potuto vedere. Vale per l'intero giro, contatti compresi,
                    # perché `live_ids` è uno solo.
                    completed = False
                    log.warning(f"Monica activities page {page}: HTTP {r.status_code}"); break
                body = r.json()
                for act in body.get("data", []):
                    raw_aid = str(act.get("id", ""))
                    if not raw_aid:
                        continue
                    # `monica:activity:<id>` e non `monica:<id>`: gli id delle
                    # attività e quelli dei contatti sono due sequenze diverse
                    # che ripartono entrambe da 1, e senza il discriminante
                    # l'attività 2 e il contatto 2 sarebbero lo stesso
                    # documento — uno cancellerebbe l'altro a ogni giro.
                    aid = f"monica:activity:{raw_aid}"
                    live_ids.add(aid)
                    stamp = act.get("updated_at") or ""
                    state_key = f"monica:{owner}:activity:{raw_aid}"
                    seen = state.get(state_key)
                    seen = seen if isinstance(seen, dict) else {"source_version": seen}

                    when = str(act.get("happened_at") or "")[:10]
                    people = [str(c.get("complete_name") or "").strip()
                              for c in ((act.get("attendees") or {}).get("contacts") or [])]
                    people = [p for p in people if p]
                    summary = " ".join(str(act.get("summary") or "").split())
                    title = f"{when} {summary}".strip() or f"Attività {raw_aid}"

                    # Il nome delle persone e la data stanno nel CORPO, non solo
                    # nei metadati: chi consuma il RAG impagina il testo, e un
                    # documento che dice «2 foto insieme» senza dire con chi né
                    # quando non risponde a nessuna domanda. È lo stesso motivo
                    # per cui `event_text` mette la data dentro il testo.
                    parts = [f"# {title}"]
                    if when:
                        parts.append(f"Data: {when}")
                    if people:
                        parts.append("Con: " + ", ".join(people))
                    if summary:
                        parts.append(summary)
                    if act.get("description"):
                        parts.append(" ".join(str(act["description"]).split()))
                    if act.get("activity_type"):
                        t = act["activity_type"]
                        label = t.get("name") if isinstance(t, dict) else str(t)
                        if label:
                            parts.append(f"Tipo: {label}")
                    content = "\n".join(parts).strip()

                    hh = _md5(content)
                    # Due condizioni in AND come per i contatti: il cursore del
                    # server evita il lavoro, l'hash evita di ri-embeddare ciò
                    # che non è cambiato davvero, e `md_exists` ripara lo
                    # specchio se è stato cancellato sotto.
                    if stamp and seen.get("source_version") == stamp \
                       and aid in known and md_exists("monica", title, aid, owner):
                        continue
                    if is_known_unchanged(known, aid, hh, owner) \
                       and md_exists("monica", title, aid, owner):
                        continue
                    write_markdown(content, "monica", title, aid, hh, user=owner)
                    ok = await rag_ingest(content, "monica", title, aid,
                                          file_type="text", content_hash=hh, user=owner,
                                          doc_date=when)
                    if ok:
                        n += 1
                        log.info(f"Monica RAG: attività '{title}' → {owner}")
                    if stamp:
                        state[state_key] = {"source_version": stamp, "content_hash": hh}
                if not (body.get("links", {}) or {}).get("next"):
                    break
                page += 1
        stale = set(known) - live_ids if completed else set()
        if not completed:
            log.warning("Monica: scan incompleta, cancellazioni stale saltate")
        for cid in stale:
            deleted = await rag_delete_known_owners(cid, "monica", known)
            # `user=owner` e non il carattere jolly: Monica è un connettore
            # PER-UTENTE (`connections("monica")`), quindi lo stesso doc_id può
            # esistere sotto due proprietari e la potatura del giro di una
            # persona cancellava lo specchio Markdown dell'altra. Il RAG non
            # aveva il problema — `rag_delete_known_owners` filtra già per
            # proprietario — ed è per questo che il buco non si vedeva: si
            # ripara da solo al ciclo dopo, ma nel frattempo la copia leggibile
            # del corpus ha un vuoto che nessuno segnala. È la prescrizione
            # scritta nel docstring di `delete_markdown`, mai applicata qui.
            delete_markdown("monica", cid, user=owner)
            raw = cid.removeprefix("monica:")
            if raw.startswith("activity:"):
                state.pop(f"monica:{owner}:activity:{raw.removeprefix('activity:')}", None)
            else:
                state.pop(f"monica:{owner}:contact:{raw}", None)
                state.pop(f"monica:contact:{raw}", None)   # chiave storica
            log.info(f"Monica: deleted stale doc={cid} ({deleted} chunks)")
        if completed:
            save_state(state)
        log.info(f"Monica[{owner}]: {n} nuovi/aggiornati, {len(stale)} eliminati")
    except Exception as e:
        log.error(f"Monica[{owner}] error: {e}")

async def _paperless_usernames(c, headers: dict) -> dict:
    """{paperless user id: username lowercased}, all pages."""
    out, url = {}, "/api/users/?page_size=100"
    while url:
        r = await c.get(url, headers=headers)
        r.raise_for_status()
        data = r.json()
        for u in data.get("results", []):
            if u.get("id") is not None and u.get("username"):
                out[u["id"]] = str(u["username"]).strip().lower()
        nxt = data.get("next") or ""
        # `next` is absolute and may name the public host: keep path+query only.
        url = (urlparse(nxt).path + ("?" + urlparse(nxt).query if urlparse(nxt).query else "")) if nxt else ""
    return out

async def _paperless_names(c, headers: dict, path: str) -> dict:
    """{id: name} for a Paperless lookup table (correspondents, document_types),
    all pages. Same shape as `_paperless_usernames`, reused for `meta` names
    instead of owner routing: `tag_names` already does this one request per
    cycle for tags, this is the same idea for the other two name tables."""
    out, url = {}, f"{path}?page_size=100"
    while url:
        r = await c.get(url, headers=headers)
        r.raise_for_status()
        data = r.json()
        for item in data.get("results", []):
            if item.get("id") is not None and item.get("name"):
                out[item["id"]] = str(item["name"]).strip()
        nxt = data.get("next") or ""
        url = (urlparse(nxt).path + ("?" + urlparse(nxt).query if urlparse(nxt).query else "")) if nxt else ""
    return out

async def _paperless_token_username(c, headers: dict) -> str:
    """The Paperless account the API token belongs to (= the primary user)."""
    r = await c.get("/api/ui_settings/", headers=headers)
    r.raise_for_status()
    return str(((r.json() or {}).get("user") or {}).get("username") or "").strip().lower()

async def paperless_pages(c, headers: dict, raw_doc_id: str, doc: dict, content: str):
    """SPEC §156: [(page, text), …] of a Paperless PDF, or None.

    One page needs no download: every chunk is page 1. Otherwise the PDF
    Paperless serves (the archived version when there is one — the same OCR
    that produced `content`) is read page by page; `rag_ingest` then places
    those pages inside `content` by matching words. Best effort: any failure
    means no page numbers, never a missing document."""
    if not PDF_PAGE_NUMBERS:
        return None
    if doc.get("mime_type") != "application/pdf" and not doc.get("archived_file_name"):
        return None
    if doc.get("page_count") == 1:
        return [(1, content)]
    try:
        buf = bytearray()
        async with c.stream("GET", f"/api/documents/{raw_doc_id}/download/", headers=headers,
                            timeout=120) as r:
            if r.status_code != 200 or "pdf" not in r.headers.get("content-type", ""):
                return None
            async for part in r.aiter_bytes():
                buf.extend(part)
                if len(buf) > PAPERLESS_PDF_MAX_BYTES:
                    log.info(f"Paperless: id {raw_doc_id} oltre {PAPERLESS_PDF_MAX_BYTES >> 20} MB, "
                             "niente numeri di pagina")
                    return None
        from extractors import pdf as pdfx
        texts = await asyncio.to_thread(pdfx.page_texts, bytes(buf))
        return [(i + 1, t) for i, t in enumerate(texts)]
    except Exception as e:
        log.info(f"Paperless: pagine di id {raw_doc_id} non lette ({e})")
        return None

async def ingest_paperless():
    if not is_configured(PAPERLESS_URL, PAPERLESS_TOKEN):
        log.info("Paperless: non configurato, skip"); return
    # La versione dell'API si dichiara: senza, Paperless serve la piu' recente e
    # la forma della risposta puo' cambiare sotto un aggiornamento. La 3.0 rimuove
    # la v1 e non supporta le versioni sotto la 9 — e non fallirebbe con un
    # errore, continuerebbe a indicizzare male in silenzio. La 2.20.15 serve gia'
    # la 9 (verificato via header x-api-version), quindi fissarla non cambia
    # niente oggi e regge l'aggiornamento.
    headers = {"Authorization": f"Token {PAPERLESS_TOKEN}",
               "Accept": "application/json; version=9"}
    known = await rag_fetch_known("paperless")
    sync = ((load_state().get("_sync", {}) or {}).get("paperless") or {})
    last_full = sync.get("full_scan_at")
    full_scan = True
    if last_full:
        try:
            full_scan = datetime.now() - datetime.fromisoformat(last_full).replace(tzinfo=None) >= timedelta(days=FULL_RESCAN_DAYS)
        except (TypeError, ValueError):
            pass
    # A change in the routing rules (code or env) forces one full scan: owner
    # and tags of an unmodified document are not re-read by an incremental run,
    # so it would keep its old owner until the weekly reconciliation.
    routing_sig = _md5(json.dumps([PAPERLESS_ROUTING_VERSION, PAPERLESS_TAG_USERS,
                                   sorted(PAPERLESS_USER_MAP.items()),
                                   PAPERLESS_UNOWNED_USER, PAPERLESS_UNMATCHED]))
    if sync.get("routing") != routing_sig:
        full_scan = True
    modified_after = sync.get("cursor") if not full_scan else None
    max_modified = modified_after or ""
    state = load_state()
    live_ids: set = set()
    n = 0
    try:
        async with httpx.AsyncClient(timeout=30, base_url=PAPERLESS_URL, verify=TLS_VERIFY) as c:
            tag_names: dict = {}
            try:
                rt = await c.get("/api/tags/?page_size=100", headers=headers)
                tag_names = {t["id"]: t.get("name", "") for t in rt.json().get("results", [])}
            except Exception as e:
                log.warning(f"Paperless tags fetch failed: {e}")
            # correspondent/document_type NAMES for `meta` (SPEC §119): a
            # failure here must never block the ingest — the document still
            # gets indexed, just without those two fields, same discipline as
            # the owner-routing fetch above (but that one DOES block, because
            # routing without it would silently mis-file every document).
            correspondent_names: dict = {}
            document_type_names: dict = {}
            try:
                correspondent_names = await _paperless_names(c, headers, "/api/correspondents/")
                document_type_names = await _paperless_names(c, headers, "/api/document_types/")
            except Exception as e:
                log.warning(f"Paperless correspondent/document_type fetch failed: {e}")
            # Owner routing needs the id → username table and the token's own
            # account. Without them an owned document cannot be routed, and
            # routing it anyway would quarantine (= un-index) the whole archive
            # on a transient error: skip the cycle instead.
            try:
                pl_users = await _paperless_usernames(c, headers)
                token_username = await _paperless_token_username(c, headers)
            except Exception as e:
                log.warning(f"Paperless: utenti non leggibili ({e}); ciclo saltato")
                return
            quarantined = 0
            completed = True
            page = 1
            while True:
                params = {"page": page, "page_size": 20}
                if modified_after:
                    params["modified__gte"] = modified_after
                r = await c.get("/api/documents/", params=params, headers=headers)
                if r.status_code != 200:
                    completed = False
                    log.warning(f"Paperless documents page {page}: HTTP {r.status_code}")
                    break
                data = r.json()
                for doc in data.get("results", []):
                    content = doc.get("content", "").strip()
                    title   = doc.get("title", "untitled")
                    raw_doc_id = str(doc.get("id", ""))
                    # IDs from Paperless are numeric and overlap with IDs from
                    # other upstreams (notably Monica). Keep the source in the
                    # external ID so a document cannot replace another source.
                    doc_id = f"paperless:{raw_doc_id}" if raw_doc_id else ""
                    if not content or not doc_id:
                        continue
                    live_ids.add(doc_id)
                    owner, why = paperless_route(
                        [tag_names.get(t, "") for t in doc.get("tags", [])],
                        pl_users.get(doc.get("owner")) or "", token_username)
                    if owner == QUARANTINE:
                        # Never silently someone else: an owner we cannot map is
                        # held back, and any copy indexed under a previous rule
                        # (with its distilled facts) is removed.
                        quarantined += 1
                        await evict_if_owner_changed(known, doc_id, QUARANTINE, "paperless")
                        log.warning(f"Paperless: '{title}' (id {raw_doc_id}) in quarantena — "
                                    f"proprietario Paperless non mappato ({why}); "
                                    "vedi PAPERLESS_USER_MAP")
                        continue
                    h = _md5(content)
                    source_version = str(doc.get("modified") or "")
                    max_modified = max(max_modified, source_version)
                    state[f"paperless:{raw_doc_id}"] = {"source_version": source_version, "content_hash": h}
                    if is_known_unchanged(known, doc_id, h, owner) and md_exists("paperless", title, doc_id, owner):
                        log.debug(f"Paperless: '{title}' unchanged, skip")
                        continue
                    await evict_if_owner_changed(known, doc_id, owner, "paperless")
                    write_markdown(content, "paperless", title, doc_id, h, user=owner)
                    doc_meta = {}
                    corr = correspondent_names.get(doc.get("correspondent"))
                    dtype = document_type_names.get(doc.get("document_type"))
                    if corr: doc_meta["correspondent"] = corr
                    if dtype: doc_meta["document_type"] = dtype
                    ok = await rag_ingest(content, "paperless", title, doc_id,
                                          content_hash=h, user=owner,
                                          doc_date=doc.get("created") or doc.get("created_date") or "",
                                          meta=doc_meta,
                                          pages=await paperless_pages(c, headers, raw_doc_id, doc, content))
                    if ok:
                        n += 1
                        log.info(f"Paperless RAG: '{title}' → {owner} ({len(content)} chars)")
                        await enqueue_weekly_distill("paperless", title, doc_id, h, owner, str(doc.get("created") or doc.get("added") or ""))
                if not data.get("next"): break
                page += 1
        stale = set(known) - live_ids if completed and full_scan else set()
        if not completed:
            log.warning("Paperless: scan incompleta, cancellazioni stale saltate")
        elif not full_scan:
            log.info("Paperless: scansione incrementale, cancellazioni rinviate alla riconciliazione completa")
        for doc_id in stale:
            deleted = await rag_delete_known_owners(doc_id, "paperless", known)
            delete_markdown("paperless", doc_id)
            log.info(f"Paperless: deleted stale doc_id={doc_id} ({deleted} chunks)")
        if completed:
            item = state.setdefault("_sync", {}).setdefault("paperless", {})
            item["last_success_at"] = datetime.now().isoformat()
            if max_modified: item["cursor"] = max_modified
            if full_scan:
                item["full_scan_at"] = item["last_success_at"]
                item["routing"] = routing_sig
                item["quarantined"] = quarantined
            save_state(state)
        log.info(f"Paperless: {n} nuovi/aggiornati, {len(stale)} eliminati, {quarantined} in quarantena "
                 f"({'full' if full_scan else 'incrementale'})")
    except Exception as e:
        log.error(f"Paperless error: {e}")

async def ingest_nextcloud():
    """Un giro per ogni account Nextcloud collegato."""
    for account_owner, cfg in connections("nextcloud"):
        if not is_configured(cfg.get("url"), cfg.get("user"), cfg.get("password")):
            log.info(f"Nextcloud[{account_owner}]: non configurato, skip"); continue
        try:
            await _ingest_nextcloud_one(account_owner, cfg)
        except Exception as e:
            log.error(f"Nextcloud[{account_owner}] error: {e}")

def _same_origin(url: str, base: str) -> bool:
    a, b = urlparse(url), urlparse(base)
    return bool(a.scheme and a.netloc) and (a.scheme, a.netloc.lower()) == (b.scheme, b.netloc.lower())


async def _ingest_nextcloud_one(account_owner: str, cfg: dict):
    NC_URL, NC_USER = cfg["url"], cfg["user"]
    NC_PASS, NC_PATH = cfg["password"], cfg.get("path") or "/"
    known = await rag_fetch_known("nextcloud")
    # Il doc_id di Nextcloud è l'href WebDAV, che contiene già /files/<account>/:
    # gli account sono quindi naturalmente separati. Restringere qui è ciò che
    # impedisce al giro di un account di dichiarare obsoleti — e cancellare —
    # i documenti di un altro.
    marker = f"/files/{NC_USER}/"
    known = {k: v for k, v in known.items() if marker in k}
    # Regole per cartella solo su un account dichiarato condiviso: su quello
    # personale di Alice una cartella «Bob» resta di Alice.
    folder_rules = nc_folder_rules_apply(account_owner, NC_SHARED_ACCOUNTS, cfg)
    state = load_state()
    live_ids: set = set()
    n = 0
    try:
        nc_url   = NC_URL.rstrip("/")     # scheme kept: https stays https
        dav_base = f"{nc_url}/remote.php/dav/files/{NC_USER}{NC_PATH}"
        async with httpx.AsyncClient(timeout=60, auth=(NC_USER, NC_PASS), verify=TLS_VERIFY) as c:
            # Depth: infinity is often truncated/denied by WebDAV servers and can
            # consume huge XML buffers. Walk collections with bounded Depth: 1.
            # getlastmodified serve al distillatore: senza, valid_from finisce per
            # essere la data di INGEST invece della data del documento. Verificato
            # sul campo: tutti i candidati nextcloud avevano source_date vuoto,
            # perche' chi li accodava non aveva nessuna data da passare.
            # `nc:system-tags` viaggia nella STESSA risposta: chiedere il tag non
            # costa una richiesta in piu'. Namespace `nc:` (nextcloud.org/ns) e
            # non `oc:` — verificato contro un server Nextcloud reale:
            # `oc:system-tags` torna in un propstat 404 anche quando il tag c'e',
            # `nc:system-tags` torna 200 con l'elenco. Il trabocchetto e' muto,
            # perche' una proprieta' assente si legge come "nessun tag".
            propfind = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:" '
                        b'xmlns:nc="http://nextcloud.org/ns"><d:prop>'
                        b'<d:getetag/><d:resourcetype/><d:getlastmodified/>'
                        b'<nc:system-tags/></d:prop></d:propfind>')
            etags: dict = {}
            lastmod: dict = {}
            queue, seen = [dav_base], set()
            max_dirs = int(os.getenv("NEXTCLOUD_MAX_DIRS", "5000"))
            while queue:
                current = queue.pop(0)
                key = current.rstrip("/")
                if key in seen:
                    continue
                seen.add(key)
                if len(seen) > max_dirs:
                    raise RuntimeError(f"Nextcloud directory limit exceeded ({max_dirs})")
                r = await c.request("PROPFIND", current,
                    headers={"Depth": "1", "Content-Type": "application/xml"}, content=propfind)
                if r.status_code not in (207, 200):
                    raise RuntimeError(f"Nextcloud PROPFIND {current}: HTTP {r.status_code}")
                for block in re.findall(r'<[^:]*:response>(.*?)</[^:]*:response>', r.text, re.DOTALL):
                    m_href = re.search(r'<[^:]*:href>([^<]+)</[^:]*:href>', block)
                    if not m_href:
                        continue
                    href = m_href.group(1)
                    if not href.startswith("/") or href.startswith("//"):
                        # An absolute href to another origin would get the
                        # Basic credentials of this account: only same-origin
                        # paths are followed.
                        if _same_origin(href, nc_url):
                            href = urlparse(href).path
                        else:
                            log.warning(f"Nextcloud: href outside {nc_url} ignored: {href[:120]}")
                            continue
                    m_etag = re.search(r'<[^:]*:getetag>([^<]*)</[^:]*:getetag>', block)
                    etag = (m_etag.group(1) if m_etag else "").replace("&quot;", "").strip('"')
                    is_dir = bool(re.search(r'<[^:]*:collection\s*/>', block))
                    if _has_excluded_tag(block):
                        # Un tag messo dall'utente vale quanto un percorso nella
                        # lista: si pota qui, prima di scendere o scaricare.
                        _tagged_out.append(unquote(href))
                        continue
                    if is_dir:
                        # Escludere la cartella QUI significa non scendervi
                        # affatto: non si enumera, non si scarica, non si
                        # incorpora. Molto piu' efficace che filtrare i file
                        # uno per uno a valle.
                        if href.rstrip("/") != current.rstrip("/") and not _is_excluded_path(href):
                            queue.append(f"{nc_url}{href}")
                    elif _is_excluded_path(href):
                        continue
                    elif _is_supported(href.split('/')[-1]):
                        # Il tetto di dimensione si applica QUI, non a valle:
                        # scartare prima di scaricare evita di trasferire e
                        # incorporare centinaia di MB per poi buttarli.
                        # `getcontentlength` e' nella stessa risposta PROPFIND,
                        # non costa una richiesta in piu'. Se manca, si passa.
                        m_len = re.search(r'<[^:]*:getcontentlength>([^<]*)</[^:]*:getcontentlength>', block)
                        nome = href.split('/')[-1]
                        if m_len and _is_too_big(nome, m_len.group(1)):
                            _skipped_big.append((nome, int(m_len.group(1))))
                            continue
                        etags[href] = etag
                        m_lm = re.search(r'<[^:]*:getlastmodified>([^<]*)</[^:]*:getlastmodified>', block)
                        if m_lm:
                            lastmod[href] = _http_date_to_iso(m_lm.group(1))
            files = list(etags)
            if _skipped_big:
                # Un file saltato in SILENZIO e' indistinguibile da un file mai
                # visto: va detto, con nome e dimensione, altrimenti il giorno
                # che salta qualcosa di importante non se ne accorge nessuno.
                tot = sum(s for _, s in _skipped_big) / (1024 * 1024)
                primi = ', '.join(f"{n} ({s/(1024*1024):.0f} MB)" for n, s in _skipped_big[:5])
                log.info(f"Nextcloud: {len(_skipped_big)} file saltati per dimensione "
                         f"({tot:.0f} MB totali) — {primi}")
                _skipped_big.clear()
            if _tagged_out:
                # Stessa ragione: se un tag mette fuori gioco una cartella, deve
                # risultare dal log. Altrimenti un tag messo per sbaglio su una
                # cartella importante la fa sparire senza che nulla lo dica.
                primi = ', '.join(_tagged_out[:5])
                log.info(f"Nextcloud: {len(_tagged_out)} percorsi esclusi dal tag "
                         f"{'/'.join(EXCLUDED_TAGS)} — {primi}")
                _tagged_out.clear()

            ext_counts: dict = {}
            for h in files:
                e = _file_ext(h.split('/')[-1])
                ext_counts[e] = ext_counts.get(e, 0) + 1
            summary = ' '.join(f"{e.lstrip('.')}={v}"
                               for e, v in sorted(ext_counts.items()))
            log.info(f"Nextcloud: {len(files)} file trovati — {summary}")

            for href in files:
                live_ids.add(href)
                file_url = f"{nc_url}{href}"
                fname = href.split('/')[-1]
                ftype = _file_ext(fname).lstrip('.') or "text"
                owner = user_for_nc(href, account_owner, apply_rules=folder_rules)

                # etag unchanged since last cycle → skip the download entirely,
                # as long as the work it represents was actually completed
                # (markdown written + indexed under the right owner, or
                # marked permanently empty)
                etag = etags.get(href, "")
                prev = state.get(f"nc:{href}", {})
                previous_version = prev.get("source_version", prev.get("etag", ""))
                if etag and previous_version == etag:
                    same_owner = owner in known.get(href, {})
                    if prev.get("status") in ("empty", "skipped-small") or (same_owner and md_exists("nextcloud", fname, href, owner)):
                        continue

                tmp_path = ""
                try:
                    tmp_path, size, file_hash, status = await _download_to_temp(c, file_url, _file_ext(fname))
                    if status != 200:
                        continue
                    if size < 500:
                        log.debug(f"Nextcloud: skip '{fname}' ({size} bytes < 500)")
                        # An intentional small-file skip is complete for this ETag.
                        state[f"nc:{href}"] = {"source_version": etag, "status": "skipped-small"}
                        continue

                    if _is_media(fname):
                        h = file_hash
                        if is_known_unchanged(known, href, h, owner) and md_exists("nextcloud", fname, href, owner):
                            log.debug(f"Nextcloud: '{fname}' unchanged, skip")
                            # L'etag è nuovo ma i byte no. Va memorizzato lo stesso,
                            # altrimenti il salto per hash risparmia l'indicizzazione
                            # ma non il download: Nextcloud cambia l'etag a ogni
                            # scrittura anche a contenuto invariato, e il file si
                            # riscarica a ogni ciclo per sempre. Su un PDF che passa
                            # dall'OCR è lavoro GPU vero, ogni sei ore.
                            state[f"nc:{href}"] = {"source_version": etag,
                                                   "content_hash": h, "status": "ok"}
                            continue
                        text = await extract_media_file(tmp_path, fname)
                    else:
                        with open(tmp_path, 'rb') as f:
                            content = f.read()
                        h = _md5(content.decode(errors='ignore'))
                        if is_known_unchanged(known, href, h, owner) and md_exists("nextcloud", fname, href, owner):
                            log.debug(f"Nextcloud: '{fname}' unchanged, skip")
                            # Stesso motivo del ramo media qui sopra: senza questa
                            # riga l'etag memorizzato resta quello vecchio e il
                            # ciclo dopo riscarica.
                            state[f"nc:{href}"] = {"source_version": etag,
                                                   "content_hash": h, "status": "ok"}
                            continue
                        text = await extract_text(content, fname)

                    await evict_if_owner_changed(known, href, owner, "nextcloud")
                    write_markdown(text, "nextcloud", fname, href, h, ftype, user=owner)
                    ok = await rag_ingest(text, "nextcloud", fname, href, ftype,
                                          content_hash=h, user=owner, ocr_metadata=OCR_METADATA.get(),
                                          doc_date=lastmod.get(href, ""),
                                          pages=PDF_PAGES.get() if fname.lower().endswith('.pdf') else None)
                    state[f"nc:{href}"] = {"source_version": etag, "content_hash": h,
                        "status": "ok" if text and len(text.strip()) >= 40 else "empty"}
                    if ok:
                        n += 1
                        log.info(f"Nextcloud RAG: '{fname}' → {owner} ({ftype})")
                        await enqueue_weekly_distill("nextcloud", fname, href, h, owner, lastmod.get(href, ""))
                finally:
                    if tmp_path and os.path.exists(tmp_path):
                        os.unlink(tmp_path)
        stale = set(known) - live_ids
        for doc_id in stale:
            deleted = await rag_delete_known_owners(doc_id, "nextcloud", known)
            delete_markdown("nextcloud", doc_id)
            state.pop(f"nc:{doc_id}", None)
            log.info(f"Nextcloud: deleted stale '{doc_id}' ({deleted} chunks)")
        save_state(state)
        log.info(f"Nextcloud[{account_owner}]: {n} nuovi/aggiornati, {len(stale)} eliminati")
    except Exception as e:
        log.error(f"Nextcloud error: {e}")

def _affine_mcp_url(ws_id: str) -> str:
    """Per-workspace MCP endpoint, derived from the configured URL pattern."""
    # Derivato da AFFINE_URL: l'host era cablato, e con AFFINE_WORKSPACE_ID
    # vuoto (il caso normale) questo ramo non viene comunque percorso.
    base = AFFINE_MCP_URL or (f"{AFFINE_URL.rstrip('/')}/api/workspaces/{AFFINE_WS}/mcp"
                              if AFFINE_URL else "")
    return re.sub(r'/workspaces/[^/]+/mcp', f'/workspaces/{ws_id}/mcp', base)

async def affine_list_workspaces() -> list:
    """All workspace ids the token can access — new workspaces are picked up
    automatically, no config change needed."""
    try:
        async with httpx.AsyncClient(timeout=30, base_url=AFFINE_URL) as c:
            r = await c.post("/graphql",
                headers={"Authorization": f"Bearer {AFFINE_TOKEN}",
                         "Content-Type": "application/json"},
                json={"query": "query { workspaces { id } }"})
            ws = [w["id"] for w in r.json().get("data", {}).get("workspaces", []) if w.get("id")]
            if ws:
                return ws
    except Exception as e:
        log.warning(f"AFFiNE workspace discovery failed ({e}), falling back to configured ws")
    return [AFFINE_WS] if AFFINE_WS else []

async def affine_mcp_call(method: str, params: dict, ws_id: str = "") -> dict:
    url = _affine_mcp_url(ws_id or AFFINE_WS)
    headers = {
        "Authorization": f"Bearer {AFFINE_TOKEN}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(url, headers=headers,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        # Due formati, entrambi legittimi per un server MCP che dichiara
        # `Accept: application/json, text/event-stream`: puo' rispondere in SSE
        # (righe `data: {...}`) oppure in JSON semplice, e sceglie lui.
        #
        # Qui c'era solo il ramo SSE. AFFiNE risponde in JSON semplice, quindi
        # non veniva trovata nessuna riga `data: ` e ogni documento moriva su
        # "No data in MCP response" — degradato a warning dal try/except per
        # documento, con il connettore che chiudeva regolarmente e dichiarava
        # `complete`. Risultato: zero documenti AFFiNE in archivio da sempre,
        # senza che nulla apparisse rotto. Verificato il 2026-08-01: la stessa
        # chiamata fatta a mano restituiva il contenuto senza problemi.
        for line in r.text.splitlines():
            if line.startswith("data: "):
                return json.loads(line[6:])
        try:
            body = r.json()
        except ValueError:
            raise Exception(f"MCP: risposta non interpretabile (HTTP {r.status_code}, "
                            f"{len(r.text)} byte)")
        if isinstance(body, dict) and ("result" in body or "error" in body):
            return body
        raise Exception(f"MCP: risposta senza result ne' error (HTTP {r.status_code})")

async def ingest_affine():
    if not is_configured(AFFINE_TOKEN, AFFINE_WS):
        log.info("AFFiNE: non configurato, skip"); return
    known = await rag_fetch_known("affine")
    state = load_state()
    live_ids: set = set()
    n = 0
    try:
        gql_headers = {"Authorization": f"Bearer {AFFINE_TOKEN}",
                       "Content-Type": "application/json"}
        workspaces = await affine_list_workspaces()
        log.info(f"AFFiNE: {len(workspaces)} workspace(s)")
        docs = []
        async with httpx.AsyncClient(timeout=30, base_url=AFFINE_URL) as c:
            for ws_id in workspaces:
                offset, ws_count = 0, 0
                while True:
                    r = await c.post("/graphql", headers=gql_headers, json={
                        "query": """query($wsId: String!, $p: PaginationInput!) {
                          workspace(id: $wsId) { docs(pagination: $p) {
                            edges { node { id title updatedAt } }
                          }}
                        }""",
                        "variables": {"wsId": ws_id, "p": {"first": 100, "offset": offset}}
                    })
                    r.raise_for_status()
                    body = r.json()
                    if body.get("errors"):
                        raise RuntimeError(f"AFFiNE GraphQL: {body['errors'][0].get('message', 'unknown error')}")
                    edges = body.get("data",{}).get("workspace",{}).get("docs",{}).get("edges",[])
                    ws_docs = [{**e["node"], "ws_id": ws_id} for e in edges if e.get("node")]
                    docs.extend(ws_docs); ws_count += len(ws_docs)
                    if len(ws_docs) < 100:
                        break
                    offset += len(ws_docs)
                log.info(f"AFFiNE ws {ws_id[:8]}: {ws_count} documenti")

        for doc in docs:
            raw_doc_id = doc.get("id")
            doc_id = f"affine:{raw_doc_id}" if raw_doc_id else ""
            if not doc_id:
                continue
            title  = doc.get("title") or raw_doc_id[:8]
            live_ids.add(doc_id)
            owner = user_for_affine(doc.get("ws_id", ""))
            # updatedAt unchanged since last cycle → skip the MCP read entirely
            updated = str(doc.get("updatedAt") or "")
            prev = state.get(f"affine:{raw_doc_id}", {})
            if updated and prev.get("updatedAt") == updated:
                same_owner = owner in known.get(doc_id, {})
                if prev.get("status") == "empty" or (same_owner and md_exists("affine", title, doc_id, owner)):
                    continue
            try:
                result = await affine_mcp_call("tools/call", {
                    "name": "read_document", "arguments": {"docId": raw_doc_id}
                }, ws_id=doc.get("ws_id", ""))
                content = ""
                mc = result.get("result", {})
                if isinstance(mc, dict) and mc.get("isError"):
                    # Un errore MCP arriva con la stessa forma di un successo:
                    # `content: [{type: text, text: "..."}]`. Senza questo
                    # controllo "Doc with id X not found." (43 caratteri, sopra
                    # la soglia dei 20) verrebbe indicizzato come CONTENUTO del
                    # documento — cioe' un messaggio d'errore che finisce negli
                    # embedding e torna nelle ricerche come se fosse una nota.
                    testo = " ".join(i.get("text", "") for i in mc.get("content", [])
                                     if isinstance(i, dict))
                    raise Exception(f"MCP isError: {testo[:120]}")
                if isinstance(mc, dict):
                    for item in mc.get("content", []):
                        if isinstance(item, dict) and item.get("type") == "text":
                            content += item.get("text", "")
                if not content or len(content.strip()) < MIN_DOC_CHARS:
                    state[f"affine:{raw_doc_id}"] = {"updatedAt": updated, "status": "empty"}
                    continue
                h = _md5(content)
                state[f"affine:{raw_doc_id}"] = {"updatedAt": updated, "status": "ok"}
                if is_known_unchanged(known, doc_id, h, owner) and md_exists("affine", title, doc_id, owner):
                    log.debug(f"AFFiNE: '{title}' unchanged, skip")
                    continue
                await evict_if_owner_changed(known, doc_id, owner, "affine")
                write_markdown(content, "affine", title, doc_id, h, user=owner)
                ok = await rag_ingest(content, "affine", title, doc_id,
                                      content_hash=h, user=owner)
                if ok:
                    n += 1
                    log.info(f"AFFiNE RAG: '{title}' → {owner} ({len(content)} chars)")
                    await enqueue_weekly_distill("affine", title, doc_id, h, owner, updated)
            except Exception as e:
                log.warning(f"AFFiNE '{title}': {e}")
        stale = set(known) - live_ids
        for doc_id in stale:
            deleted = await rag_delete_known_owners(doc_id, "affine", known)
            delete_markdown("affine", doc_id)
            state.pop(f"affine:{doc_id.removeprefix('affine:')}", None)
            log.info(f"AFFiNE: deleted stale doc_id={doc_id} ({deleted} chunks)")
        save_state(state)
        log.info(f"AFFiNE: {n} nuovi/aggiornati, {len(stale)} eliminati")
    except Exception as e:
        log.error(f"AFFiNE error: {e}")


# ── Scheduler ──────────────────────────────────────────────────────────────

async def ingest_hinotes():
    """Un giro per ogni utente che ha collegato il proprio account HiNotes."""
    for owner, cfg in connections("hinotes"):
        if not is_configured(cfg.get("url"), cfg.get("email"), cfg.get("password")):
            log.info(f"HiNotes[{owner}]: non configurato, skip"); continue
        try:
            await _ingest_hinotes_one(owner, cfg)
        except Exception as e:
            log.error(f"HiNotes[{owner}] error: {e}")

async def _ingest_hinotes_one(HINOTES_OWNER: str, cfg: dict):
    """OpenHiNotes meeting/voice transcriptions (HiDock). Auth is the app's own
    JWT login; transcripts become RAG documents under the connecting user."""
    HINOTES_URL = cfg["url"]
    HINOTES_EMAIL = cfg["email"]
    HINOTES_PASSWORD = cfg["password"]
    # The configured service name has repeatedly failed DNS. Fail before auth
    # with an actionable message; no stale cleanup is ever performed on this path.
    host = urlparse(HINOTES_URL).hostname
    try:
        if host:
            await asyncio.to_thread(socket.getaddrinfo, host, None)
    except socket.gaierror:
        log.error(f"HiNotes: backend '{host}' non risolvibile; skip sicuro. Verifica HINOTES_URL/rete Docker.")
        return
    known = await rag_fetch_known("hinotes", only_user=HINOTES_OWNER)
    live_ids: set = set()
    n = 0
    try:
        async with httpx.AsyncClient(timeout=60, base_url=HINOTES_URL, verify=TLS_VERIFY) as c:
            r = await c.post("/api/auth/login",
                             json={"email": HINOTES_EMAIL, "password": HINOTES_PASSWORD})
            r.raise_for_status()
            headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
            page = 1
            completed = True
            while True:
                r = await c.get(f"/api/transcriptions?page={page}&page_size=50",
                                headers=headers)
                if r.status_code != 200:
                    completed = False
                    log.warning(f"HiNotes transcriptions page {page}: HTTP {r.status_code}")
                    break
                data = r.json()
                items = data.get("items", [])
                for t in items:
                    if t.get("status") != "completed":
                        continue
                    tid    = str(t.get("id", ""))
                    doc_id = f"hinotes-{tid}"
                    title  = t.get("title") or t.get("original_filename") or f"registrazione {tid[:8]}"
                    speakers = t.get("speakers") or {}
                    parts = []
                    for seg in (t.get("segments") or []):
                        spk = speakers.get(seg.get("speaker") or "", seg.get("speaker") or "")
                        txt = (seg.get("text") or "").strip()
                        if txt:
                            parts.append(f"{spk}: {txt}" if spk else txt)
                    content = "\n".join(parts) or (t.get("text") or "")
                    notes = (t.get("notes") or "").strip()
                    if notes:
                        content = f"NOTE:\n{notes}\n\nTRASCRIZIONE:\n{content}"
                    when = (t.get("completed_at") or t.get("created_at") or "")[:10]
                    if when:
                        content = f"Registrazione del {when}.\n{content}"
                    content = content.strip()
                    if len(content) < 40:
                        continue
                    live_ids.add(doc_id)
                    h = _md5(content)
                    if is_known_unchanged(known, doc_id, h, HINOTES_OWNER) and md_exists("hinotes", title, doc_id, HINOTES_OWNER):
                        continue
                    write_markdown(content, "hinotes", title, doc_id, h, user=HINOTES_OWNER)
                    ok = await rag_ingest(content, "hinotes", title, doc_id,
                                          content_hash=h, user=HINOTES_OWNER)
                    if ok:
                        n += 1
                        log.info(f"HiNotes RAG: '{title}' → {HINOTES_OWNER} ({len(content)} chars)")
                        await enqueue_weekly_distill("hinotes", title, doc_id, h, HINOTES_OWNER, when)
                if len(items) < 50:
                    break
                page += 1
        stale = set(known) - live_ids if completed else set()
        if not completed:
            log.warning("HiNotes: scan incompleta, cancellazioni stale saltate")
        for doc_id in stale:
            deleted = await rag_delete_known_owners(doc_id, "hinotes", known)
            delete_markdown("hinotes", doc_id)
            log.info(f"HiNotes: deleted stale doc_id={doc_id} ({deleted} chunks)")
        log.info(f"HiNotes[{HINOTES_OWNER}]: {n} nuovi/aggiornati, {len(stale)} eliminati")
    except Exception as e:
        log.error(f"HiNotes[{HINOTES_OWNER}] error: {e}")

async def ingest_dawarich():
    """Un giro per ogni utente che ha collegato il proprio Dawarich."""
    for owner, cfg in connections("dawarich"):
        if not is_configured(cfg.get("url"), cfg.get("token")):
            log.info(f"Dawarich[{owner}]: non configurato, skip"); continue
        try:
            await _ingest_dawarich_one(owner, cfg)
        except Exception as e:
            log.error(f"Dawarich[{owner}] error: {e}")

async def _ingest_dawarich_one(owner: str, cfg: dict):
    """Embed the location timeline (Dawarich) into RAG as per-day place docs from
    *visits* (stays), named via defined areas — 'where was I around <date>' /
    'when did I last go to <place>'. Time-anchored (feeds ask_brain recency)."""
    DAWARICH_URL = cfg["url"]
    DAWARICH_TOKEN = cfg["token"]
    # Finestra di scansione e vista dei documenti noti sono per utente: sono
    # condivise per sorgente altrove, ma qui il giro di uno dichiarerebbe
    # obsoleti i documenti degli altri e li cancellerebbe.
    scan_days, full_scan = rolling_sync_window(f"dawarich:{owner}", cfg_int(cfg, "days", 60))
    end = datetime.now(); start = end - timedelta(days=scan_days)
    hdr = {"X-Forwarded-Proto": "https", "Host": cfg.get("host") or ""}
    def _q(extra=""):  # api_key as query param, per Dawarich API
        return f"?api_key={DAWARICH_TOKEN}" + extra
    known = await rag_fetch_known("dawarich", only_user=owner)
    live_ids: set = set()
    n = 0
    try:
        async with httpx.AsyncClient(timeout=60, base_url=DAWARICH_URL, headers=hdr) as c:
            # named areas → id→name map (visits reference area_id when matched)
            areas: dict = {}
            try:
                ra = await c.get(f"/api/v1/areas{_q()}")
                for a in (ra.json() if ra.status_code == 200 else []):
                    if a.get("id") is not None:
                        areas[a["id"]] = a.get("name") or ""
            except Exception:
                pass
            rv = await c.get(f"/api/v1/visits" + _q(
                f"&start_at={start.date().isoformat()}&end_at={end.date().isoformat()}"))
            if rv.status_code != 200:
                log.warning(f"Dawarich visits: HTTP {rv.status_code}"); return
            days: dict = {}
            for v in (rv.json() or []):
                st = v.get("started_at") or ""
                day = st[:10]
                if not day:
                    continue
                name = areas.get(v.get("area_id")) or (v.get("name") or "").strip()
                if not name or name.lower() == "suggested place":
                    pl = v.get("place") or {}
                    name = (f"luogo {pl.get('latitude')},{pl.get('longitude')}"
                            if pl.get("latitude") else "luogo sconosciuto")
                dur = v.get("duration")  # minutes
                days.setdefault(day, []).append((name, dur))
            for day, visits in days.items():
                doc_id = f"dawarich-{day}"
                # dedupe/aggregate by place name, summing durations
                agg: dict = {}
                for name, dur in visits:
                    agg[name] = agg.get(name, 0) + (int(dur) if isinstance(dur, (int, float)) else 0)
                places = ", ".join(f"{nm}" + (f" ({mins}min)" if mins else "")
                                   for nm, mins in agg.items())
                content = (f"On {day}, places visited (location timeline via Dawarich): "
                           f"{places}.")
                live_ids.add(doc_id); h = _md5(content)
                if is_known_unchanged(known, doc_id, h, owner) and md_exists("dawarich", day, doc_id, owner):
                    continue
                write_markdown(content, "dawarich", f"Places {day}", doc_id, h, user=owner)
                if await rag_ingest(content, "dawarich", f"Places {day}", doc_id,
                                    file_type="text", content_hash=h, user=owner, doc_date=day):
                    n += 1
        for doc_id in stale_in_window(known, live_ids, "dawarich-", start.date().isoformat(), full_scan):
            await rag_delete_known_owners(doc_id, "dawarich", known); delete_markdown("dawarich", doc_id)
        if full_scan: mark_full_scan(f"dawarich:{owner}")
        log.info(f"Dawarich[{owner}]: {n} giorni nuovi/aggiornati "
                 f"({scan_days}g{' full' if full_scan else ' incrementale'})")
    except Exception as e:
        log.error(f"Dawarich[{owner}] error: {e}")

async def ingest_immich():
    """Un giro per ogni utente che ha collegato il proprio Immich."""
    for owner, cfg in connections("immich"):
        if not is_configured(cfg.get("url"), cfg.get("token")):
            log.info(f"Immich[{owner}]: non configurato, skip"); continue
        try:
            await _ingest_immich_one(owner, cfg)
        except Exception as e:
            log.error(f"Immich[{owner}] error: {e}")

async def _ingest_immich_one(owner: str, cfg: dict):
    """Embed photo metadata (Immich) into RAG as per-day docs — dates, places and
    captions of photos taken — so visual memories are searchable in ask_brain."""
    IMMICH_URL = cfg["url"]
    IMMICH_TOKEN = cfg["token"]
    scan_days, full_scan = rolling_sync_window(f"immich:{owner}", cfg_int(cfg, "days", 45))
    end = datetime.now(); start = end - timedelta(days=scan_days)
    known = await rag_fetch_known("immich", only_user=owner)
    live_ids: set = set()
    n = 0
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            items, page, page_size = [], 1, 1000
            while True:
                r = await c.post(f"{IMMICH_URL}/api/search/metadata",
                    json={"takenAfter": start.strftime("%Y-%m-%dT00:00:00.000Z"),
                          "takenBefore": end.strftime("%Y-%m-%dT23:59:59.000Z"),
                          "page": page, "size": page_size,
                          # search/metadata omits exifInfo and people unless asked
                          "withExif": True, "withPeople": True},
                    headers={"x-api-key": IMMICH_TOKEN, "Accept": "application/json"})
                if r.status_code != 200:
                    log.warning(f"Immich search page {page}: HTTP {r.status_code}"); return
                batch = (r.json().get("assets", {}) or {}).get("items", []) or []
                items.extend(batch)
                if len(batch) < page_size:
                    break
                page += 1
            days: dict = {}
            for a in items:
                ex = a.get("exifInfo") or {}
                when = (a.get("localDateTime") or ex.get("dateTimeOriginal")
                        or a.get("fileCreatedAt") or "")[:10]
                if not when: continue
                d = days.setdefault(when, {"n": 0, "cities": set(), "caps": [], "people": set()})
                d["n"] += 1
                if ex.get("city"): d["cities"].add(ex["city"])
                cap = (ex.get("description") or "").strip()
                # skip camera-generated noise (e.g. "Screenshot") and dupes
                if cap and cap.lower() not in ("screenshot",) and cap not in d["caps"]:
                    d["caps"].append(cap)
                for pers in (a.get("people") or []):
                    if pers.get("name"): d["people"].add(pers["name"])
            for day, d in days.items():
                doc_id = f"immich-{day}"
                try:
                    wd = datetime.fromisoformat(day).strftime("%A")
                except Exception:
                    wd = ""
                bits = [f"On {day}{f' ({wd})' if wd else ''}, {d['n']} photo(s) were "
                        f"taken and saved to the photo library (Immich)"]
                if d["cities"]: bits.append("in " + ", ".join(sorted(d["cities"])))
                if d["people"]: bits.append("with " + ", ".join(sorted(d["people"])))
                content = " ".join(bits) + "."
                if d["caps"]:
                    content += " Captions: " + " | ".join(d["caps"][:20])
                live_ids.add(doc_id); h = _md5(content)
                if is_known_unchanged(known, doc_id, h, owner) and md_exists("immich", day, doc_id, owner):
                    continue
                write_markdown(content, "immich", f"Photos {day}", doc_id, h, user=owner)
                if await rag_ingest(content, "immich", f"Photos {day}", doc_id,
                                    file_type="text", content_hash=h, user=owner, doc_date=day):
                    n += 1
        for doc_id in stale_in_window(known, live_ids, "immich-", start.date().isoformat(), full_scan):
            await rag_delete_known_owners(doc_id, "immich", known); delete_markdown("immich", doc_id)
        if full_scan: mark_full_scan(f"immich:{owner}")
        log.info(f"Immich[{owner}]: {n} giorni nuovi/aggiornati "
                 f"({scan_days}g{' full' if full_scan else ' incrementale'})")
    except Exception as e:
        log.error(f"Immich[{owner}] error: {e}")

async def link_photos_to_monica():
    """Gira per ogni utente che ha collegato *entrambi* Monica e Immich: le foto
    di una persona vanno annotate sui contatti del suo stesso account."""
    immich_by_user = dict(connections("immich"))
    for owner, m_cfg in connections("monica"):
        i_cfg = immich_by_user.get(owner)
        if not i_cfg:
            continue
        try:
            await _link_photos_to_monica_one(owner, m_cfg, i_cfg)
        except Exception as e:
            log.error(f"Monica-link[{owner}] error: {e}")

async def _link_photos_to_monica_one(owner: str, m_cfg: dict, i_cfg: dict):
    """Active photo-linking: for each (day, named person) in the last IMMICH_DAYS
    of Immich photos, create a Monica activity '📸 N foto insieme' on the matched
    contact (happened_at = day). Idempotent via the 📸 prefix; unmatched names
    are logged only. Failures never break the ingest cycle."""
    if not is_configured(m_cfg.get("url"), m_cfg.get("token")) or \
       not is_configured(i_cfg.get("url"), i_cfg.get("token")):
        log.info(f"Monica-link[{owner}]: non configurato, skip"); return
    MONICA_URL, MONICA_TOKEN = m_cfg["url"], m_cfg["token"]
    IMMICH_URL, IMMICH_TOKEN = i_cfg["url"], i_cfg["token"]
    m_hdr = {"Authorization": f"Bearer {MONICA_TOKEN}", "Accept": "application/json"}
    end = datetime.now()
    link_days, link_full_scan = rolling_sync_window(f"monica-photo-link:{owner}",
                                                    cfg_int(i_cfg, "days", 45))
    # Recent photos can still change metadata; older reconciliation is weekly.
    link_days = link_days if link_full_scan else min(link_days, int(os.getenv("PHOTO_LINK_INCREMENTAL_DAYS", "3")))
    start = end - timedelta(days=link_days)
    created = existing = 0
    unmatched: set = set()
    try:
        # 1) Immich: per-day per-person photo counts + cities of the day
        async with httpx.AsyncClient(timeout=60) as c:
            items, page, page_size = [], 1, 1000
            while True:
                r = await c.post(f"{IMMICH_URL}/api/search/metadata",
                    json={"takenAfter": start.strftime("%Y-%m-%dT00:00:00.000Z"),
                          "takenBefore": end.strftime("%Y-%m-%dT23:59:59.000Z"),
                          "page": page, "size": page_size, "withExif": True, "withPeople": True},
                    headers={"x-api-key": IMMICH_TOKEN, "Accept": "application/json"})
                if r.status_code != 200:
                    log.warning(f"Monica-link: Immich search page {page} HTTP {r.status_code}"); return
                batch = (r.json().get("assets", {}) or {}).get("items", []) or []
                items.extend(batch)
                if len(batch) < page_size:
                    break
                page += 1
        days: dict = {}   # day -> {person_name: {"count": n, "cities": set()}}
        for a in items:
            ex = a.get("exifInfo") or {}
            when = (a.get("localDateTime") or ex.get("dateTimeOriginal")
                    or a.get("fileCreatedAt") or "")[:10]
            if not when: continue
            for pers in (a.get("people") or []):
                name = (pers.get("name") or "").strip()
                # Salta te stesso: comparire in ogni propria foto non è
                # un'informazione. I nomi vengono da IMMICH_SELF_NAMES
                # (separati da virgola) perché sono l'etichetta che *tu* hai
                # dato al tuo volto in Immich, non un dato del progetto.
                if not name or name.lower() in _IMMICH_SELF_NAMES:
                    continue
                p = days.setdefault(when, {}).setdefault(name, {"count": 0, "cities": set()})
                p["count"] += 1
                if ex.get("city"): p["cities"].add(ex["city"])
        if not days:
            log.info("Monica-link: nessuna foto con persone nel periodo"); return
        async with httpx.AsyncClient(timeout=45, base_url=MONICA_URL) as c:
            # 2) Monica contacts → name→id map (complete_name + unambiguous first_name)
            name_map: dict = {}
            first_names: dict = {}   # lowercase first_name -> set of ids
            page = 1
            while True:
                r = await c.get(f"/api/contacts?page={page}&limit=100", headers=m_hdr)
                if r.status_code != 200:
                    log.warning(f"Monica-link: contacts page {page} HTTP {r.status_code}"); break
                body = r.json()
                for ct in body.get("data", []):
                    cid = ct.get("id")
                    if not cid: continue
                    full = (ct.get("complete_name") or "").strip().lower()
                    first = (ct.get("first_name") or "").strip().lower()
                    if full: name_map[full] = cid
                    if first: first_names.setdefault(first, set()).add(cid)
                meta = body.get("meta", {}) or {}
                if page >= int(meta.get("last_page") or page):
                    break
                page += 1
            full_keys = list(name_map)   # complete_name keys, before first-name aliases
            for first, ids in first_names.items():
                if len(ids) == 1 and first not in name_map:
                    name_map[first] = next(iter(ids))

            def match_contact(person: str):
                """Exact complete_name / unambiguous first_name, else a strict
                fuzzy match on complete_name (handles spelling variants like
                'Maria Rossi' vs 'Maria Rosi'). Unique best match only."""
                key = person.strip().lower()
                if key in name_map:
                    return name_map[key]
                import difflib
                close = difflib.get_close_matches(key, full_keys, n=2, cutoff=0.88)
                if len(close) == 1 or (len(close) > 1 and
                        difflib.SequenceMatcher(None, key, close[0]).ratio() -
                        difflib.SequenceMatcher(None, key, close[1]).ratio() > 0.05):
                    return name_map[close[0]]
                return None
            # 3) Per contact: cached existing 📸 activity dates for idempotency
            act_cache: dict = {}   # contact_id -> set of happened_at days with 📸
            async def photo_days(cid) -> set:
                if cid in act_cache: return act_cache[cid]
                found: set = set()
                p = 1
                while True:
                    try:
                        ra = await c.get(f"/api/contacts/{cid}/activities?page={p}&limit=100",
                                         headers=m_hdr)
                        if ra.status_code != 200:
                            log.warning(f"Monica-link: activities contact={cid} HTTP {ra.status_code}")
                            break
                        ab = ra.json()
                        for act in ab.get("data", []):
                            if (act.get("summary") or "").startswith("📸"):
                                found.add((act.get("happened_at") or "")[:10])
                        if p >= int((ab.get("meta", {}) or {}).get("last_page") or p):
                            break
                        p += 1
                    except Exception as e:
                        log.warning(f"Monica-link: activities contact={cid}: {e}"); break
                act_cache[cid] = found
                return found
            # 4) Create missing activities
            for day in sorted(days):
                for person, info in days[day].items():
                    cid = match_contact(person)
                    if not cid:
                        unmatched.add(person); continue
                    try:
                        if day in await photo_days(cid):
                            existing += 1; continue
                        summary = f"📸 {info['count']} foto insieme"
                        if info["cities"]:
                            summary += " a " + ", ".join(sorted(info["cities"]))
                        rp = await c.post("/api/activities", headers=m_hdr,
                            json={"activity_type_id": None, "summary": summary,
                                  "description": None, "happened_at": day,
                                  "contacts": [cid]})
                        if rp.status_code in (200, 201):
                            created += 1
                            act_cache[cid].add(day)
                            log.info(f"Monica-link: '{summary}' → {person} ({day})")
                        else:
                            log.warning(f"Monica-link: POST activity {person}/{day} "
                                        f"HTTP {rp.status_code}: {rp.text[:200]}")
                    except Exception as e:
                        log.warning(f"Monica-link: {person}/{day}: {e}")
        if unmatched:
            log.info("Monica-link: nessun contatto per: " + ", ".join(sorted(unmatched)))
        if link_full_scan:
            mark_full_scan(f"monica-photo-link:{owner}")
        log.info(f"Monica-link: {created} attività create, {existing} già esistenti, "
                 f"{len(unmatched)} persone senza contatto ({link_days}g{' full' if link_full_scan else ' incrementale'})")
    except Exception as e:
        log.error(f"Monica-link error: {e}")

def _fmt_dur(mins):
    try:
        mins = int(round(float(mins)))
    except (TypeError, ValueError):
        return None
    return f"{mins//60}h{mins%60:02d}m"

async def ingest_wearables():
    """Un giro per ogni utente che ha collegato la propria piattaforma salute."""
    for owner, cfg in connections("wearables"):
        if not is_configured(cfg.get("url"), cfg.get("token"), cfg.get("user_id")):
            log.info(f"Wearables[{owner}]: non configurato, skip"); continue
        try:
            await _ingest_wearables_one(owner, cfg)
        except Exception as e:
            log.error(f"Wearables[{owner}] error: {e}")

async def _ingest_wearables_one(owner: str, cfg: dict):
    """Embed daily health summaries (Open-Wearables) into RAG as readable per-day
    docs (sleep + recovery), so 'how did I sleep / recover around <date>' is
    answerable. Auth: X-Open-Wearables-API-Key; params start_date/end_date; the
    'data' array is per-day. Activity is empty for Whoop; body is a snapshot (not
    per-day) so it's not ingested here — the weekly insight job curates trends."""
    WEARABLES_TOKEN = cfg["token"]
    scan_days, full_scan = rolling_sync_window(f"wearables:{owner}", cfg_int(cfg, "days", 21))
    end = datetime.now(); start = end - timedelta(days=scan_days)
    hdr = {"X-Open-Wearables-API-Key": WEARABLES_TOKEN, "Accept": "application/json"}
    base = f"{cfg['url']}/api/v1/users/{cfg['user_id']}/summaries"
    # NB the summaries end_date is EXCLUSIVE — use tomorrow so *today* is included
    # as soon as Whoop has it.
    qp = {"start_date": start.date().isoformat(),
          "end_date": (end + timedelta(days=1)).date().isoformat(), "limit": 100}
    known = await rag_fetch_known("wearables", only_user=owner)
    live_ids: set = set()
    n = 0
    try:
        days: dict = {}   # date -> {"sleep": {...}, "recovery": {...}}
        completed = True
        async with httpx.AsyncClient(timeout=60) as c:
            for kind in ("sleep", "recovery"):
                try:
                    r = await c.get(f"{base}/{kind}", params=qp, headers=hdr)
                    if r.status_code != 200:
                        completed = False
                        log.warning(f"Wearables {kind}: HTTP {r.status_code}"); continue
                    for row in (r.json().get("data") or []):
                        day = (row.get("date") or "")[:10]
                        if day:
                            days.setdefault(day, {})[kind] = row
                except Exception as e:
                    completed = False
                    log.warning(f"Wearables {kind}: {e}")
        for day, k in days.items():
            bits = []
            s = k.get("sleep")
            if s:
                dur = _fmt_dur(s.get("duration_minutes"))
                st = s.get("stages") or {}
                stg = ", ".join(f"{name} {st[key]}m" for name, key in
                                (("deep", "deep_minutes"), ("REM", "rem_minutes"),
                                 ("light", "light_minutes"), ("awake", "awake_minutes"))
                                if isinstance(st.get(key), (int, float)))
                seg = "Slept " + (dur or "?")
                if s.get("efficiency_percent") is not None:
                    seg += f" (efficiency {round(s['efficiency_percent'])}%"
                    seg += f"; {stg})" if stg else ")"
                elif stg:
                    seg += f" ({stg})"
                bits.append(seg + ".")
            rc = k.get("recovery")
            if rc:
                rv = []
                if rc.get("recovery_score") is not None: rv.append(f"recovery score {rc['recovery_score']}")
                if rc.get("resting_heart_rate_bpm") is not None: rv.append(f"resting HR {rc['resting_heart_rate_bpm']}bpm")
                if rc.get("avg_hrv_sdnn_ms") is not None: rv.append(f"HRV {round(rc['avg_hrv_sdnn_ms'])}ms")
                if rc.get("avg_spo2_percent") is not None: rv.append(f"SpO2 {round(rc['avg_spo2_percent'])}%")
                if rv: bits.append("Recovery: " + ", ".join(rv) + ".")
            if not bits:
                continue
            content = f"On {day} (health via Open-Wearables/{(s or rc or {}).get('source',{}).get('provider','wearable')}): " + " ".join(bits)
            doc_id = f"wearables-{day}"
            live_ids.add(doc_id); h = _md5(content)
            if is_known_unchanged(known, doc_id, h, owner) and md_exists("wearables", day, doc_id, owner):
                continue
            write_markdown(content, "wearables", f"Health {day}", doc_id, h, user=owner)
            if await rag_ingest(content, "wearables", f"Health {day}", doc_id,
                                file_type="text", content_hash=h, user=owner, doc_date=day):
                n += 1
        stale = stale_in_window(known, live_ids, "wearables-", start.date().isoformat(), full_scan) if completed else set()
        if not completed:
            log.warning("Wearables: scan incompleta, cancellazioni stale e watermark saltati")
        for doc_id in stale:
            await rag_delete_known_owners(doc_id, "wearables", known); delete_markdown("wearables", doc_id)
        if full_scan and completed: mark_full_scan(f"wearables:{owner}")
        log.info(f"Wearables[{owner}]: {n} giorni nuovi/aggiornati "
                 f"({scan_days}g{' full' if full_scan else ' incrementale'})")
    except Exception as e:
        log.error(f"Wearables[{owner}] error: {e}")

def _parse_ics_events(ics: str) -> list:
    """Minimal VEVENT extractor: SUMMARY/DTSTART/DTEND/LOCATION/DESCRIPTION.
    Handles RFC5545 line folding (continuation lines start with space/tab).

    RECURRENCE-ID e RRULE servono a `ingest_calendar`: la prima identifica
    l'occorrenza dentro la serie (e quindi l'identita' del documento), la
    seconda dice che il server NON ha espanso e che quel DTSTART e' la prima
    occorrenza della serie, non una data reale."""
    lines, buf = [], ""
    for ln in ics.splitlines():
        if ln[:1] in (" ", "\t"):
            buf += ln[1:]
        else:
            if buf: lines.append(buf)
            buf = ln
    if buf: lines.append(buf)
    events, cur = [], None
    for ln in lines:
        if ln.startswith("BEGIN:VEVENT"): cur = {}
        elif ln.startswith("END:VEVENT"):
            if cur is not None: events.append(cur); cur = None
        elif cur is not None and ":" in ln:
            key, val = ln.split(":", 1)
            k = key.split(";", 1)[0].upper()
            if k in ("SUMMARY", "DTSTART", "DTEND", "LOCATION", "DESCRIPTION", "UID",
                     "RECURRENCE-ID", "RRULE"):
                cur[k] = val.strip().replace("\\,", ",").replace("\\n", " ")
    return events

def caldav_connections() -> list:
    """[(owner, cfg)] per il calendario, col ripiego storico sempre garantito.

    Il caso di un'installazione esistente, ed e' il motivo per cui questa
    funzione esiste invece di iterare direttamente `connections("caldav")`:

        GET /v1/internal/connections/caldav
        -> {"service":"caldav","scope":"per_user","users":{}}

    il registro e' VUOTO, e nel compose non compaiono ne' CALDAV_DAYS_BACK ne'
    CALDAV_DAYS_FORWARD — che sono le uniche due chiavi che il catalogo mappa su
    variabili d'ambiente per questo connettore. Quindi `_env_config("caldav")`
    e' vuoto, `connections("caldav")` restituisce `[]`, e un ciclo per-utente
    scritto nel modo ovvio spegnerebbe in silenzio un ingest che oggi funziona:
    tutti i documenti `calendar` di un'installazione esistente sono di
    proprieta' `family`, nessuno degli altri utenti.

    L'entrata di ripiego per CALDAV_OWNER resta anche quando altri utenti hanno
    configurato il proprio calendario. Toglierla renderebbe la prima
    configurazione salvata dalla UI una cancellazione di massa: il giro
    dell'utente nuovo non vedrebbe i documenti di `family`, che nessuno
    starebbe piu' rinfrescando. Per disattivare il calendario storico si
    configura esplicitamente CALDAV_OWNER nel registro."""
    conns = list(connections("caldav"))
    if not any(owner == CALDAV_OWNER for owner, _ in conns):
        conns.append((CALDAV_OWNER, {}))
    return sorted(conns)

def caldav_creds(owner: str, cfg: dict) -> tuple:
    """(url, utente, password) del calendario di `owner`, in tre gradini.

    I gradini sono descritti in `brain_core.connectors.caldav.creds_for`, dove
    la regola vive da quando la usa anche mem0-api per il layer calendario di
    /v1/ask. Due copie che divergono valgono un ingest che scrive il calendario
    di un utente e una risposta che mostra quello di un altro, senza errori."""
    nc = dict(connections("nextcloud")).get(owner) or {}
    return caldav_creds_for(owner, cfg, nc, (NC_URL, NC_USER, NC_PASS), CALDAV_OWNER)

def caldav_home(url: str, user: str) -> tuple:
    """(home delle collezioni, origine per risolvere gli href relativi).

    La regola vive in `brain_core.connectors.caldav.collections_home` da quando
    la usa anche mem0-api: dal 2026-09-03 gli endpoint /v1/calendar/* enumerano
    le collezioni per href esattamente come qui, e due copie che divergessero
    darebbero all'ingest e alla dashboard due elenchi di calendari diversi —
    con il gate verde da entrambe le parti. Vedi la docstring di
    `parse_collections` per il perche' l'href e' l'unica strada."""
    return collections_home(url, user)

async def ingest_calendar():
    """Un giro per ogni utente che ha collegato il proprio calendario."""
    conns = caldav_connections()
    # Se lo scope condiviso ha un calendario suo, l'allowlist non si applica:
    # i due giri si vedrebbero a vicenda come obsoleti (vedi `calendar_label`).
    shared_has_own = any(o == SHARED_SCOPE for o, _ in conns)
    for owner, cfg in conns:
        url, user, pwd = caldav_creds(owner, cfg)
        if not is_configured(url, user, pwd):
            log.info(f"Calendar[{owner}]: non configurato, skip"); continue
        try:
            await _ingest_calendar_one(owner, cfg, url, user, pwd,
                                       shared_has_own=shared_has_own)
        except Exception as e:
            log.error(f"Calendar[{owner}] error: {e}")

async def _ingest_calendar_one(owner: str, cfg: dict, url: str, user: str, password: str,
                               shared_has_own: bool = False):
    """Embed calendar events (CalDAV) into RAG as time-anchored docs, so past and
    upcoming appointments surface in ask_brain.

    Le ricorrenze le espande il SERVER, via `<C:expand>` dentro
    `<C:calendar-data>` (RFC 4791 §9.6.5): il REPORT torna una VEVENT per
    occorrenza, con DTSTART della singola occorrenza, RECURRENCE-ID valorizzato
    e nessuna RRULE. Senza expand il server torna l'evento MASTER e il suo
    DTSTART e' la PRIMA occorrenza della serie — per un compleanno, l'anno di
    nascita."""
    from datetime import timedelta
    days_back = cfg_int(cfg, "days_back", CALDAV_DAYS_BACK)
    days_fwd = cfg_int(cfg, "days_forward", CALDAV_DAYS_FWD)
    start = (datetime.now() - timedelta(days=days_back)).strftime("%Y%m%dT000000Z")
    end = (datetime.now() + timedelta(days=days_fwd)).strftime("%Y%m%dT000000Z")
    auth = (user, password)
    home, origin = caldav_home(url, user)
    # `only_user` non e' un dettaglio: `known` finisce nel calcolo degli
    # obsoleti (`set(known) - live_ids`), e senza il filtro il giro di un utente
    # dichiarerebbe obsoleto tutto il calendario degli altri e lo cancellerebbe.
    known = await rag_fetch_known("calendar", only_user=owner)
    # Collezioni dell'account primario nell'allowlist CALDAV_FAMILY_CALENDARS:
    # si indicizzano come SHARED_SCOPE. Lo scope condiviso senza calendario
    # proprio non ha un giro suo, quindi i suoi documenti `calendar` li governa
    # questo giro — anche ad allowlist VUOTA: e' cosi' che i 194 eventi che
    # CALDAV_OWNER=family aveva etichettato `family` (audit 2026-10-11,
    # finding 9) e una collezione tolta dall'allowlist tornano al proprietario.
    governs_shared = (owner == CALDAV_OWNER and not shared_has_own
                      and owner != SHARED_SCOPE)
    allow = CALDAV_FAMILY_CALENDARS if governs_shared else frozenset()
    if governs_shared:
        for _d, _owners in (await rag_fetch_known("calendar", only_user=SHARED_SCOPE)).items():
            known.setdefault(_d, {}).update(_owners)
    labelled: dict = {}   # doc_id -> label assigned in this run
    live_ids: set = set()
    n = 0
    completed = True
    state = load_state()
    propfind = ('<d:propfind xmlns:d="DAV:" xmlns:cal="urn:ietf:params:xml:ns:caldav" xmlns:cs="http://calendarserver.org/ns/">'
                '<d:prop><d:resourcetype/><d:displayname/><cs:getctag/></d:prop></d:propfind>')
    report = ('<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
              f'<d:prop><c:calendar-data><c:expand start="{start}" end="{end}"/>'
              '</c:calendar-data></d:prop>'
              '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
              f'<c:time-range start="{start}" end="{end}"/>'
              '</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>')
    try:
        async with httpx.AsyncClient(timeout=60, auth=auth) as c:
            pf = await c.request("PROPFIND", home, content=propfind,
                                 headers={"Depth": "1", "Content-Type": "application/xml"})
            if pf.status_code >= 400:
                log.warning(f"Calendar[{owner}] PROPFIND: HTTP {pf.status_code}"); return
            # collection hrefs that hold VEVENTs (skip the home itself).
            # L'href e' l'UNICA chiave che risolve: ricostruire l'URL dal display
            # name — quello che fa `python-caldav`, e che mem0-api faceva fino al
            # 2026-09-03 — su un nome con caratteri da codificare produce un 404.
            # Vedi `parse_collections`. E' il motivo per cui l'ingest ha sempre
            # indicizzato i due import da Google Calendar e /v1/calendar/* no.
            cals = [(href, name, ctag) for href, name, ctag in parse_collections(pf.text, home)]
            for cal, cal_name, ctag in cals:
                # Di chi e' questa collezione: del titolare dell'account, salvo
                # che sia nell'allowlist di famiglia (solo account primario).
                label = calendar_label(owner, cal, cal_name, primary_owner=CALDAV_OWNER,
                                       shared_scope=SHARED_SCOPE, allowlist=allow,
                                       shared_has_own=shared_has_own)
                # `:v2:` e' deliberato. Il salto per CTag confronta lo stato con
                # il calendario REMOTO: se cambia il modo in cui NOI leggiamo il
                # calendario, il CTag remoto non se ne accorge e il primo ciclo
                # dopo il rilascio salterebbe ogni collezione — le ricorrenze
                # resterebbero indicizzate alla prima occorrenza per sempre.
                # Cambiare la chiave forza una scansione completa una volta sola.
                #
                # `{owner}` per lo stesso motivo, ma orizzontale: il CTag e' una
                # proprieta' della COLLEZIONE, non della persona. Due utenti su
                # due server diversi possono benissimo esporre lo stesso href
                # `/remote.php/dav/calendars/admin/personal/` — con la chiave
                # senza proprietario si sovrascriverebbero il watermark a
                # vicenda e uno dei due smetterebbe di aggiornarsi in silenzio,
                # perche' un REPORT saltato non e' un errore. L'aggiunta del
                # proprietario invalida da sola le chiavi vecchie, quindi il
                # primo ciclo dopo il rilascio rifa un REPORT per collezione
                # (0.7 s, misurato) e non riembedda nulla: il contenuto non e'
                # cambiato, `is_known_unchanged` salta tutti i documenti.
                state_key = f"calendar:ctag:v2:{owner}:{cal}"
                # L'etichetta entra nel watermark: cambiare l'allowlist non
                # cambia il CTag remoto, e senza questo la collezione verrebbe
                # saltata e resterebbe col proprietario di prima.
                ctag_mark = ctag if label == owner else f"{ctag}|{label}"
                if ctag and state.get(state_key) == ctag_mark:
                    completed = False  # no full live-id set: never stale-delete from a partial scan
                    log.debug(f"Calendar[{owner}]: {cal} invariato (CTag), REPORT saltato")
                    continue
                # `cal_url` e non `url`: `url` e' il parametro con la base
                # configurata, e riassegnarlo qui lo faceva sparire dentro il ciclo.
                cal_url = collection_url(cal, origin)
                rp = await c.request("REPORT", cal_url, content=report,
                                     headers={"Depth": "1", "Content-Type": "application/xml"})
                if rp.status_code >= 400:
                    completed = False
                    log.warning(f"Calendar[{owner}] REPORT {cal_url}: HTTP {rp.status_code}")
                    continue
                if ctag:
                    state[state_key] = ctag_mark
                # calendar-data blocks contain raw ICS (may be XML-escaped)
                for block in re.findall(r"<[^>]*calendar-data[^>]*>(.*?)</[^>]*calendar-data>",
                                        rp.text, re.S | re.I):
                    ics = (block.replace("&#13;", "").replace("&#10;", "\n")
                                .replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&"))
                    for ev in _parse_ics_events(ics):
                        uid = ev.get("UID") or _md5(json.dumps(ev, sort_keys=True))
                        raw_day = (ev.get("DTSTART") or "")[:8]
                        day = (f"{raw_day[0:4]}-{raw_day[4:6]}-{raw_day[6:8]}"
                               if len(raw_day) == 8 and raw_day.isdigit() else "")
                        summary = ev.get("SUMMARY") or "(untitled event)"
                        if ev.get("RRULE"):
                            # Il server ha ignorato <C:expand>: quel DTSTART e'
                            # la prima occorrenza, non una data. Meglio saltare
                            # l'evento che indicizzare "compleanno: <anno di nascita>".
                            log.warning(f"Calendar[{owner}]: RRULE non espansa da {cal_url} "
                                        f"({summary[:40]!r}, DTSTART {raw_day}), evento saltato")
                            continue
                        # L'UID e' lo STESSO per tutte le occorrenze di una
                        # serie: senza il suffisso, N occorrenze si
                        # sovrascriverebbero a vicenda su un solo doc_id e ogni
                        # ciclo ne riscriverebbe il contenuto. Il suffisso e'
                        # la data dell'occorrenza, che e' deterministica: due
                        # cicli consecutivi producono gli stessi doc_id, quindi
                        # `is_known_unchanged` salta e non nascono duplicati.
                        occ = (ev.get("RECURRENCE-ID") or "")[:8]
                        doc_id = (f"calendar-{uid}-{occ}"
                                  if len(occ) == 8 and occ.isdigit() else f"calendar-{uid}")
                        parts = [f"Event: {summary}"]
                        if day: parts.append(f"Date: {day}")
                        if ev.get("LOCATION"): parts.append(f"Location: {ev['LOCATION']}")
                        if ev.get("DESCRIPTION"): parts.append(ev["DESCRIPTION"][:400])
                        content = "\n".join(parts)
                        if len(content) < MIN_DOC_CHARS: continue
                        live_ids.add(doc_id); h = _md5(content)
                        if doc_id in labelled and labelled[doc_id] != label:
                            # stesso UID in una collezione condivisa e in una
                            # personale: vince la prima vista, niente ping-pong
                            continue
                        labelled[doc_id] = label
                        if is_known_unchanged(known, doc_id, h, label) and md_exists("calendar", summary, doc_id, label):
                            continue
                        await evict_if_owner_changed(known, doc_id, label, "calendar",
                                                     per_user_mirror=True)
                        write_markdown(content, "calendar", summary[:80], doc_id, h, user=label)
                        if await rag_ingest(content, "calendar", summary[:80], doc_id,
                                            file_type="text", content_hash=h, user=label, doc_date=day):
                            n += 1
        save_state(state)
        stale = set(known) - live_ids if completed else set()
        if not completed:
            log.warning(f"Calendar[{owner}]: scan incompleta, cancellazioni stale saltate")
        for doc_id in stale:
            # `known` e' gia' filtrato su `owner`, quindi la cancellazione sul
            # RAG tocca solo la copia di questo utente; allo specchio Markdown
            # il proprietario va detto a mano (vedi `delete_markdown`).
            owners_of_doc = list((known.get(doc_id) or {}))
            await rag_delete_known_owners(doc_id, "calendar", known)
            for prev in owners_of_doc or [owner]:
                delete_markdown("calendar", doc_id, user=prev)
        log.info(f"Calendar[{owner}]: {n} eventi nuovi/aggiornati "
                 f"(finestra -{days_back}g/+{days_fwd}g, {len(cals)} collezioni)")
    except Exception as e:
        log.error(f"Calendar[{owner}] error: {e}")

async def ingest_daily_digest():
    """Aggregate the per-day sources (dawarich/immich/wearables markdown mirrors
    + journal entries) into one plain-text daily digest doc per day — no LLM.
    Runs LAST in run_all so it sees the cycle's fresh data. Skips today (day not
    finished) and days with no data at all."""
    from datetime import timedelta
    owner = INGEST_USER
    today = datetime.now().date()
    scan_days, full_scan = rolling_sync_window("digest", DIGEST_DAYS)
    start = today - timedelta(days=scan_days)
    known = await rag_fetch_known("digest")
    live_ids: set = set()
    n = 0

    def _day_body(source: str, prefix: str, day: str) -> str:
        """Body of the day's mirror doc: frontmatter stripped, leading
        'On YYYY-MM-DD (...),' time anchor removed."""
        try:
            path = md_find_path(source, f"{source}-{day}")
            if not path:
                return ""
            with open(path, encoding="utf-8") as f:
                text = f.read()
            if text.startswith("---"):
                text = text.partition("\n---\n")[2]
            text = re.sub(r"^On \d{4}-\d{2}-\d{2}(?:\s*\([^)]*\))?,?\s*", "", text.strip())
            return text.strip()
        except Exception as e:
            log.warning(f"Digest: lettura {source} {day} fallita: {e}")
            return ""

    # Journal entries for the whole window in one call, grouped by day
    journal: dict = {}
    journal_complete = True
    try:
        async with httpx.AsyncClient(timeout=60, headers=_REST_H) as c:
            r = await c.get(f"{MEM0_API}/v1/journal/", params={
                "user_id": owner, "date_from": start.isoformat(),
                "date_to": today.isoformat(), "limit": 1000})
            r.raise_for_status()
            for e in (r.json().get("results") or []):
                day = ((e.get("metadata") or {}).get("date") or "")[:10]
                txt = (e.get("memory") or "").strip()
                txt = re.sub(r"^\[\d{4}-\d{2}-\d{2}\]\s*", "", txt)
                txt = re.sub(r"\s*\n\s*", " ", txt)
                if day and txt:
                    journal.setdefault(day, []).append(txt)
    except Exception as e:
        journal_complete = False
        log.warning(f"Digest: journal fetch failed, preservo i digest esistenti: {e}")
    if not journal_complete:
        return

    try:
        for i in range(1, scan_days + 1):
            d = today - timedelta(days=i)
            day = d.isoformat()
            try:
                sections = []
                luoghi = _day_body("dawarich", "Places", day)
                foto   = _day_body("immich", "Photos", day)
                salute = _day_body("wearables", "Health", day)
                if luoghi: sections.append(f"Luoghi: {luoghi}")
                if foto:   sections.append(f"Foto: {foto}")
                if salute: sections.append(f"Salute: {salute}")
                if journal.get(day):
                    sections.append("Journal: " + " | ".join(journal[day]))
                if not sections:
                    continue
                content = f"Diario di {day} ({d.strftime('%A')}).\n" + "\n".join(sections)
                doc_id = f"digest-{day}"
                title = f"Diario {day}"
                live_ids.add(doc_id); h = _md5(content)
                if is_known_unchanged(known, doc_id, h, owner) and md_exists("digest", title, doc_id, owner):
                    continue
                write_markdown(content, "digest", title, doc_id, h, user=owner)
                if await rag_ingest(content, "digest", title, doc_id,
                                    file_type="text", content_hash=h, user=owner):
                    n += 1
            except Exception as e:
                log.warning(f"Digest {day}: {e}")
        for doc_id in stale_in_window(known, live_ids, "digest-", start.isoformat(), full_scan):
            await rag_delete_known_owners(doc_id, "digest", known); delete_markdown("digest", doc_id)
        if full_scan: mark_full_scan("digest")
        log.info(f"Digest: {n} giorni nuovi/aggiornati ({scan_days}g{' full' if full_scan else ' incrementale'})")
    except Exception as e:
        log.error(f"Digest error: {e}")

async def _hc_ping(suffix: str = ""):
    """Best-effort Healthchecks ping (no-op if HC_PING_URL unset). Never raises."""
    if not HC_PING_URL:
        return
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            await c.get(f"{HC_PING_URL}{suffix}")
    except Exception:
        pass

async def _run_source(name: str, func) -> bool:
    """Isolate source failures and persist a per-source operational status.

    Non basta piu' distinguere `complete` da `failed`: un connettore puo'
    terminare senza sollevare nulla e aver comunque lasciato indietro dei
    documenti, perche' `rag_ingest` inghiotte il proprio fallimento e ritorna
    False — che per il chiamante e' indistinguibile da "niente di nuovo". E' cosi'
    che dieci PDF hanno potuto non entrare mai in coda mentre lo stato diceva
    `complete` con `last_error` vuoto. Un terzo stato, `degraded`, porta il
    conteggio e i doc_id fin dentro `ingest_source_status`, cioe' dentro la
    dashboard (:8769) e `/v1/today`, che leggono `status` e `last_error` cosi'
    come sono.
    """
    started = datetime.now().isoformat()
    _enqueue_failures.clear()
    try:
        await func()
    except Exception as e:
        not_queued = _enqueue_failure_summary()
        state = load_state()
        state.setdefault("_source_health", {})[name] = {
            "status": "failed", "last_started_at": started,
            "last_error_at": datetime.now().isoformat(),
            "last_error": (f"{e} | {not_queued}" if not_queued else str(e))[:500],
            "not_queued": len(_enqueue_failures),
        }
        save_state(state)
        try:
            await _rag_post(f"/v1/ingest-status/{name}", params={"status": "failed"}, json=state["_source_health"][name])
        except Exception:
            pass
        log.exception(f"{name}: failure not handled internally")
        return False
    not_queued = _enqueue_failure_summary()
    state = load_state()
    details = {"last_started_at": started, "last_completed_at": datetime.now().isoformat(),
               # `last_error` descrive SEMPRE e SOLO questo giro. Fino al
               # 2026-09-01 c'era un ripiego `or previous.get("last_error")` che
               # faceva l'opposto del commento che lo accompagnava: a ogni giro
               # pulito l'errore vecchio veniva riscritto tale e quale, quindi
               # sopravviveva per sempre. Risultato osservato: "18 documenti non
               # accodati" mostrato per settimane accanto a `not_queued: 0` e
               # `status: complete`, con i 18 documenti in realta' gia'
               # indicizzati. Un'esclusione VERA sarebbe stata indistinguibile
               # da quel fossile. Se serve lo storico, sta in `last_error_at`
               # del ramo di fallimento, non qui.
               "last_error": not_queued,
               "not_queued": len(_enqueue_failures)}
    status = "degraded" if _enqueue_failures else "complete"
    state.setdefault("_source_health", {})[name] = {"status": status, **details}
    save_state(state)
    if _enqueue_failures:
        _degraded_sources.append(f"{name} ({len(_enqueue_failures)} doc)")
        log.error(f"{name}: sorgente DEGRADED — {not_queued}")
    try:
        await _rag_post(f"/v1/ingest-status/{name}", params={"status": status}, json=details)
    except Exception as e:
        log.warning(f"{name}: status publish failed: {e}")
    return True

def refresh_shared_config():
    """Rilegge dal registro i connettori a istanza unica, una volta per ciclo.

    Le loro credenziali sono usate in decine di punti come costanti di modulo
    (NC_URL, PAPERLESS_TOKEN…). Riassegnarle qui, invece di riscrivere ogni
    chiamata, mantiene il diff minimo e il comportamento identico quando il
    registro è vuoto: shared_config() ripiega comunque sull'ambiente, cioè sui
    valori con cui queste costanti erano già state inizializzate.
    """
    global NC_URL, NC_USER, NC_PASS, NC_PATH
    global PAPERLESS_URL, PAPERLESS_TOKEN, SIYUAN_URL, SIYUAN_TOKEN
    global AFFINE_URL, AFFINE_TOKEN, AFFINE_WS
    try:
        # Nextcloud è diventato per-account. `ingest_calendar` è per-utente dal
        # 2026-09-03 e legge la connessione `nextcloud` del proprio proprietario
        # (vedi `caldav_creds`); queste costanti restano il TERZO gradino, quello
        # di CALDAV_OWNER, e si tengono allineate al primo account.
        nc = connections("nextcloud")
        if nc:
            c = nc[0][1]
            NC_URL, NC_USER = c.get("url", NC_URL), c.get("user", NC_USER)
            NC_PASS, NC_PATH = c.get("password", NC_PASS), c.get("path", NC_PATH)
        c = shared_config("paperless")
        PAPERLESS_URL, PAPERLESS_TOKEN = c.get("url", PAPERLESS_URL), c.get("token", PAPERLESS_TOKEN)
        c = shared_config("siyuan")
        SIYUAN_URL, SIYUAN_TOKEN = c.get("url", SIYUAN_URL), c.get("token", SIYUAN_TOKEN)
        c = shared_config("affine")
        AFFINE_URL, AFFINE_TOKEN = c.get("url", AFFINE_URL), c.get("token", AFFINE_TOKEN)
        AFFINE_WS = c.get("workspace_id", AFFINE_WS)
    except Exception as e:
        log.warning(f"config condivisa non aggiornabile, resto sui valori correnti: {e}")

async def run_all():
    log.info(f"=== Ingest avviato {datetime.now().isoformat()} ===")
    refresh_shared_config()
    await _hc_ping("/start")
    jobs = [
        ("paperless", ingest_paperless), ("affine", ingest_affine),
        ("nextcloud", ingest_nextcloud), ("hinotes", ingest_hinotes),
        ("siyuan", ingest_siyuan), ("notes", ingest_notes), ("monica", ingest_monica),
        ("dawarich", ingest_dawarich), ("immich", ingest_immich),
        ("monica-photo-link", link_photos_to_monica), ("wearables", ingest_wearables),
        ("calendar", ingest_calendar), ("digest", ingest_daily_digest),
    ]
    _degraded_sources.clear()
    failed = [name for name, func in jobs if not await _run_source(name, func)]
    now = datetime.now()
    state = load_state()
    meta = state.setdefault("_meta", {})
    meta["last_completed_at"] = now.isoformat()
    # Il degrado non fa fallire il ciclo (le altre sorgenti hanno lavorato), ma
    # deve restare scritto: senza questa riga un ciclo con documenti persi e'
    # indistinguibile da un ciclo perfetto sia nello stato sia nei log.
    if _degraded_sources:
        meta["last_degraded_sources"] = list(_degraded_sources)
        meta["last_degraded_at"] = now.isoformat()
        log.error("=== Ingest: documenti NON accodati in " + ", ".join(_degraded_sources) +
                  " — sorgenti marcate degraded in ingest_source_status ===")
    else:
        meta.pop("last_degraded_sources", None)
        meta.pop("last_degraded_at", None)
    if failed:
        meta["last_failed_sources"] = failed
        save_state(state)
        await _hc_ping("/fail")
        log.error("=== Ingest completato con sorgenti fallite: " + ", ".join(failed) + " ===")
        return
    # Heartbeat only represents a cycle whose source calls all completed.
    with open(HEARTBEAT_FILE, "w") as hb:
        hb.write(now.isoformat())
    meta["last_success_at"] = now.isoformat()
    meta.pop("last_failed_sources", None)
    save_state(state)
    await _hc_ping()
    log.info("=== Ingest completato ===")

INGEST_HOUR_DEFAULT = "1"

# ── Liveness e recupero del ciclo saltato ──────────────────────────────────
# Lo scenario: il container viene ricreato da un deploy alle 01:04, quattro
# minuti dopo il ciclo delle 01:00. `misfire_grace_time` vale solo dentro uno
# scheduler che sta girando: in un processo nuovo il job delle 01:00 non e'
# mai esistito, quindi il ciclo e' stato saltato e il prossimo era fissato a
# 24h dopo. L'healthcheck di allora (heartbeat del ciclo notturno < 26h) ha
# tenuto il container `unhealthy` tutto il giorno mentre il worker della coda
# lavorava benissimo, e quell'`unhealthy` ha fatto fallire il deploy di un
# altro servizio. Due correzioni, due segnali separati:
#
#   * LIVENESS: il processo vivo tocca LIVENESS_FILE ogni minuto, ma solo se
#     lo scheduler gira e il worker della coda non e' terminato. E' cio' che
#     legge l'HEALTHCHECK del Dockerfile. Sta in /tmp di proposito: e' lo
#     stato di QUESTO container, un file rimasto da quello precedente
#     direbbe il falso.
#   * CICLO NOTTURNO: resta l'heartbeat su /data/markdown, piu' il ping di
#     Healthchecks (HC_PING_URL, /start e /fail) che e' l'allarme vero. Se
#     l'ultimo ciclo riuscito supera NIGHTLY_STALE_SECONDS, un WARNING nei
#     log ogni ora. E all'avvio, se l'ultima occorrenza dell'orario e' passata
#     senza un ciclo, il ciclo parte CATCHUP_DELAY_SECONDS dopo l'avvio (non
#     subito: gli smoke test del deploy non devono contendersi l'LLM con
#     l'ingest), sullo STESSO job "ingest", quindi con la stessa guardia
#     max_instances=1.
LIVENESS_FILE = os.getenv("INGEST_LIVENESS_FILE", "/tmp/ingest-alive")
LIVENESS_EVERY_SECONDS = 60
# Come la soglia dell'healthcheck di prima: 24h di periodo + 2h di margine.
NIGHTLY_STALE_SECONDS = 26 * 3600
CATCHUP_DELAY_SECONDS = int(os.getenv("INGEST_CATCHUP_DELAY_SECONDS", "300"))
_ultimo_avviso_notturno: list = [None]


def _naive(dt: datetime) -> datetime:
    """Ora locale senza fuso: e' cio' che scrive run_all (`datetime.now()`)."""
    return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt


def _ultimo_successo():
    """L'ultimo ciclo RIUSCITO: l'heartbeat, o `_meta.last_success_at`."""
    candidati = []
    try:
        candidati.append(datetime.fromtimestamp(os.path.getmtime(HEARTBEAT_FILE)))
    except OSError:
        pass
    try:
        candidati.append(_naive(datetime.fromisoformat(load_state()["_meta"]["last_success_at"])))
    except Exception:
        pass
    return max(candidati, default=None)


def _ultimo_ciclo():
    """L'ultimo ciclo FINITO, riuscito o no.

    Per decidere il recupero conta il tentativo, non il successo: un ciclo con
    una sorgente rotta ha gia' girato (e ha gia' mandato /fail a Healthchecks);
    ripeterlo a ogni deploy della giornata costerebbe un ingest completo, con
    l'LLM conteso, per riottenere lo stesso errore.
    """
    candidati = []
    ok = _ultimo_successo()
    if ok:
        candidati.append(ok)
    try:
        candidati.append(_naive(datetime.fromisoformat(load_state()["_meta"]["last_completed_at"])))
    except Exception:
        pass
    return max(candidati, default=None)


def _ultima_occorrenza(ora: str, adesso: datetime):
    """L'ultima volta, <= adesso, in cui il cron `hour=ora, minute=0` scattava.

    `ora` e' quella delle impostazioni ("1", "1,13"). Un'espressione diversa da
    una lista di ore restituisce None: chi chiama ripiega sulle 24h.
    """
    try:
        ore = {int(h) for h in str(ora).split(",")}
    except ValueError:
        return None
    if not ore or any(h < 0 or h > 23 for h in ore):
        return None
    oggi = adesso.replace(minute=0, second=0, microsecond=0)
    candidati = [oggi.replace(hour=h) - timedelta(days=d) for d in (0, 1) for h in ore]
    return max(c for c in candidati if c <= adesso)


def _serve_recupero(ora: str, adesso: datetime) -> bool:
    """Il ciclo dell'ultima occorrenza dell'orario e' stato saltato?

    Non basta "ultimo ciclo piu' vecchio di 24h": se il ciclo precedente e'
    finito alle 01:18 del giorno prima e il riavvio e' delle
    01:04, cioe' 23h46m dopo — sotto le 24h, eppure il ciclo delle 01:00 era
    saltato. Si confronta con l'occorrenza, non con un intervallo.
    """
    ultimo = _ultimo_ciclo()
    if ultimo is None:
        return True  # installazione nuova: nessun ciclo e' mai finito
    occorrenza = _ultima_occorrenza(ora, adesso)
    if occorrenza is None:
        return adesso - ultimo > timedelta(hours=24)
    return ultimo < occorrenza


def _avvisa_se_notturno_vecchio(adesso: datetime) -> bool:
    """WARNING (al massimo uno all'ora) se l'ultimo ciclo riuscito e' troppo
    vecchio. Il container resta healthy: e' vivo, e' il ciclo che manca."""
    ok = _ultimo_successo()
    if ok is not None and (adesso - ok).total_seconds() < NIGHTLY_STALE_SECONDS:
        return False
    prima = _ultimo_avviso_notturno[0]
    if prima is not None and adesso - prima < timedelta(hours=1):
        return False
    _ultimo_avviso_notturno[0] = adesso
    quando = ok.isoformat(timespec="minutes") if ok else "mai"
    log.warning(f"Ingest: nessun ciclo notturno riuscito da oltre "
                f"{NIGHTLY_STALE_SECONDS // 3600}h (ultimo: {quando}). Il servizio e' vivo; "
                f"guarda i log del ciclo e il ping di Healthchecks.")
    return True


def _battito(scheduler, worker) -> bool:
    """Un giro di liveness: tocca LIVENESS_FILE solo se c'e' davvero vita."""
    if not getattr(scheduler, "running", False) or worker.done():
        log.error("Liveness: scheduler fermo o worker della coda terminato; "
                  f"{LIVENESS_FILE} non viene piu' aggiornato (il container diventera' unhealthy)")
        return False
    try:
        with open(LIVENESS_FILE, "a"):
            pass
        os.utime(LIVENESS_FILE, None)
    except OSError as e:
        log.warning(f"Liveness: {LIVENESS_FILE} non scrivibile: {e}")
        return False
    return True


async def liveness_loop(scheduler, worker):
    while True:
        _battito(scheduler, worker)
        _avvisa_se_notturno_vecchio(datetime.now())
        await asyncio.sleep(LIVENESS_EVERY_SECONDS)



def _ora_ingest() -> str:
    """L'ora dell'ingest: prima l'impostazione, poi l'ambiente, poi il default.

    Quest'ordine e' deliberato. L'impostazione vince perche' e' la sola che
    l'utente puo' cambiare da solo; INGEST_HOUR resta sotto come ripiego per il
    caso in cui mem0-api non risponda — un'API irraggiungibile non deve
    impedire allo scheduler di partire, altrimenti un guasto del Brain si porta
    dietro anche l'indicizzazione.
    """
    try:
        r = httpx.get(f"{MEM0_API}/v1/internal/settings/ingest",
                      headers=_REST_H, timeout=10)
        if r.status_code == 200:
            ore = str((r.json() or {}).get("hour") or "").strip()
            if ore:
                return ore
    except Exception as e:
        log.info(f"Ingest: orario dall'API non leggibile ({e}), uso il ripiego")
    return (os.environ.get("INGEST_HOUR") or INGEST_HOUR_DEFAULT).strip()


def _riallinea_orario(scheduler) -> None:
    """Riprogramma il ciclo se l'orario e' cambiato nelle impostazioni."""
    job = scheduler.get_job("ingest")
    if job is None:
        return
    voluta = _ora_ingest()
    # `str()` di un campo cron di APScheduler restituisce l'espressione com'e'
    # stata scritta ("1", "1,13"): verificato, non dedotto. E' quindi
    # confrontabile direttamente con il valore delle impostazioni.
    campi = getattr(job.trigger, "fields", []) or []
    attuale = next((str(f) for f in campi if f.name == "hour"), "")
    if voluta and voluta != attuale:
        scheduler.reschedule_job("ingest", trigger="cron", hour=voluta, minute=0)
        log.info(f"Ingest: orario cambiato da {attuale} a {voluta}, riprogrammato")


async def main():
    # 2026-09-02 — DA "ogni 6h" A "ogni notte all'01:00", e non e' cosmetica.
    #
    # Con `interval, hours=6` ancorato a last_success_at l'orario DERIVA: ogni
    # ciclo parte 6h dopo la FINE del precedente, quindi la finestra scivola in
    # avanti di giro in giro e prima o poi cade in orario di uso reale.
    #
    # Il costo misurato: mentre l'ingest macina, la generazione del
    # driver passa da 58.1 a 24.3 tok/s — il 42%. Non e' un guasto, e' contesa:
    # llama-swap gira con `--parallel 2` e le due generazioni si spartiscono la
    # banda di memoria della GPU. Il prefill invece non ne risente (893 contro
    # 949 tok/s) perche' e' un matmul che satura la GPU comunque.
    # In pratica: un turno di ERI che costerebbe 10s ne costava 25.
    #
    # Un cron fisso notturno toglie la deriva alla radice. `hour=1` e non un
    # intervallo: la sovrapposizione va esclusa per costruzione, non ridotta.
    # INGEST_HOUR resta configurabile per non dover ricostruire l'immagine solo
    # per spostare l'orario — era proprio il motivo per cui questa modifica ha
    # richiesto un giro completo di build.
    ora_ingest = _ora_ingest()
    scheduler = AsyncIOScheduler()
    # Recupero del ciclo saltato (vedi sopra LIVENESS_FILE): stesso job, solo
    # la PRIMA esecuzione anticipata; dopo, APScheduler riprende dal cron.
    recupero = {}
    adesso = datetime.now()
    if _serve_recupero(ora_ingest, adesso):
        recupero["next_run_time"] = adesso + timedelta(seconds=CATCHUP_DELAY_SECONDS)
        ultimo = _ultimo_ciclo()
        log.warning(f"Ingest: il ciclo delle {ora_ingest}:00 e' stato saltato (ultimo ciclo finito: "
                    f"{ultimo.isoformat(timespec='minutes') if ultimo else 'mai'}); "
                    f"recupero tra {CATCHUP_DELAY_SECONDS}s")
    scheduler.add_job(run_all, "cron", hour=ora_ingest, minute=0, id="ingest",
                      max_instances=1, coalesce=True,
                      misfire_grace_time=3600, **recupero)
    # Rilegge l'impostazione e riprogramma senza riavviare il container: senza
    # questo, cambiare l'orario dalla dashboard non avrebbe effetto fino al
    # prossimo redeploy — cioe' l'interfaccia direbbe una cosa e il servizio ne
    # farebbe un'altra, in silenzio. Dieci minuti bastano: e' un orario, non un
    # interruttore d'emergenza.
    scheduler.add_job(_riallinea_orario, "interval", minutes=10,
                      id="ingest-riallinea", args=[scheduler],
                      max_instances=1, coalesce=True)
    scheduler.add_job(run_weekly_distill, "cron", day_of_week="sun", hour=3, minute=30,
                      id="weekly-distill", max_instances=1, coalesce=True)
    scheduler.start()
    worker = asyncio.create_task(queue_worker(), name="rag-queue-worker")
    vivo = asyncio.create_task(liveness_loop(scheduler, worker), name="liveness")
    log.info(f"Ingest scheduler attivo (cron, ore {ora_ingest}:00)")
    try:
        await asyncio.Event().wait()
    finally:
        worker.cancel()
        vivo.cancel()
        await asyncio.gather(worker, vivo, return_exceptions=True)

if __name__ == "__main__":
    asyncio.run(main())
