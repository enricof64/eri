"""Request models shared by several routers, and small metadata helpers."""

import os
import re
from datetime import datetime, timezone
from pydantic import BaseModel, Field
from typing import Any, Dict, List, Optional

# Termini tecnici riconosciuti come entità anche se non capitalizzati. L'elenco
# è generico (prodotti self-hosted pubblici); chi vuole aggiungere i propri
# (una banca, un fornitore, un progetto) li mette in MEM0_TECH_TERMS, separati da
# virgola, senza toccare il codice: i nomi personali non stanno nel repository.
_DEFAULT_TECH_TERMS = (
    "Unraid", "ERI", r"RTX\s*\d+\w*", "Nextcloud", "Paperless", "AFFiNE", "LibreChat", "Ollama", "Docker",
    "Gemma", "pgvector", "Kuzu", "Tailscale", "Cloudflare", "Forgejo", "Immich", "Authentik", "Vaultwarden",
    "n8n", "Actual", "Ghostfolio",
)


def _tech_terms_pattern(extra: str = "") -> "re.Pattern[str]":
    """The known technical terms: the generic list plus `extra` (comma
    separated, literal; a space also matches no space: "Acme Bank" ~ "AcmeBank")."""
    terms = list(_DEFAULT_TECH_TERMS)
    for t in (extra or "").split(","):
        t = t.strip()
        if t:
            terms.append(r"\s*".join(re.escape(w) for w in t.split()))
    return re.compile(r"\b(" + "|".join(terms) + r")\b", re.IGNORECASE)


_TECH_TERMS = _tech_terms_pattern(os.getenv("MEM0_TECH_TERMS", ""))


# Estrai entità semplici dal testo (nomi propri, sistemi tecnici)
def extract_entities(text: str) -> List[str]:
    # Nomi propri capitalizzati (non inizio frase)
    words = re.findall(r'(?<=[^.!?\s])\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)', text)
    # Termini tecnici noti (elenco generico + MEM0_TECH_TERMS)
    tech = _TECH_TERMS.findall(text)
    # Nomi propri singoli maiuscoli nel mezzo della frase
    proper = re.findall(r'\b([A-Z][a-z]{2,})\b', text)
    all_ents = list(set([w.strip() for w in words + tech + proper if len(w.strip()) > 2]))
    # Filtra stopwords comuni
    stopwords = {'User','The','This','That','With','From','Into','Upon','When','Where','Which','Their','There','These','Those','Has','Have','Had','Was','Were','Been','Being','Will','Would','Could','Should','Shall','May','Might','Must','Can','Did','Does','Both','Each','More','Most','Such','Also','Than','Then','Only','Very','Just','Even','Still','About','After','Before','Between','Through','During','Against','Within','Without'}
    return [e for e in all_ents if e not in stopwords][:10]

class AddRequest(BaseModel):
    messages: List[Dict[str, str]] = Field(min_length=1, max_length=100)
    user_id: str = Field(default="", max_length=80)
    metadata: Optional[Dict[str, Any]] = None
    tags: Optional[List[str]] = None
    category: Optional[str] = None
    project: Optional[str] = None
    infer: bool = True            # False = store verbatim, skip LLM fact extraction

class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=8_000)
    user_id: str = Field(default="", max_length=80)
    limit: int = Field(default=10, ge=1, le=100)
    tags: Optional[List[str]] = None
    category: Optional[str] = None
    project: Optional[str] = None
    type: Optional[str] = None    # e.g. "coding_session"

class PatchRequest(BaseModel):
    memory: str = Field(min_length=1, max_length=100_000)
    # SPEC §166: «Correggi» from the review UI — the person wrote this text, so
    # it becomes stated by them and confirmed (an agent's edit leaves it alone)
    confirm: bool = False

class RiassegnaFactKey(BaseModel):
    """Sposta una memoria sotto un'altra chiave di fatto.

    Serve al caso opposto della supersessione: non «questi sono lo stesso fatto,
    tienine uno» ma «questi NON sono lo stesso fatto, separali». Il backfill del
    fact_key del 27/07 ha accorpato troppo — `bank_iban` copriva tre conti
    diversi, `payment_day_of_month` due pagamenti distinti — e senza un modo per
    separarli l'unica alternativa era lasciarli in contraddizione per sempre.
    """
    id: str
    fact_key: str = Field(min_length=1, max_length=64)

class RiassegnaRequest(BaseModel):
    assegnazioni: List[RiassegnaFactKey] = Field(min_length=1, max_length=50)

class JournalRequest(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)
    date: Optional[str] = None    # YYYY-MM-DD, default today
    tags: Optional[List[str]] = None
    user_id: str = ""
    source_ui: str = "unknown"

class SessionRequest(BaseModel):
    project: str
    summary: str
    decisions: Optional[List[str]] = None
    files_changed: Optional[List[str]] = None
    next_steps: Optional[List[str]] = None
    tags: Optional[List[str]] = None
    user_id: str = ""
    source_ui: str = "unknown"
    # Claude session UUID — same key agentmemory uses, links the two stores
    session_id: Optional[str] = None
    # Che tipo di sessione e', quando non e' di codice.
    #
    # PERCHE' esiste: il plugin di Hermes lo manda da sempre
    # (`session_type: "hermes_chat"`), ma non essendo dichiarato qui pydantic
    # lo scartava in silenzio — verificato il 2026-08-01, zero righe su 143 lo
    # portavano. Il plugin credeva di marcare le conversazioni WhatsApp e non
    # marcava nulla, quindi finivano indistinguibili dalle sessioni di codice
    # e uscivano da `recall_coding_sessions`: dieci­mila caratteri di chat sul
    # limoncello in cima al contesto di ogni sessione di sviluppo.
    #
    # Il filtro oggi vive nell'MCP e si appoggia a `source_ui`/`project`, che
    # funzionano ma sono indizi. Questo e' il campo che dice la cosa
    # direttamente, ed e' quello su cui appoggiare il filtro a monte quando
    # tutti i consumatori saranno pronti.
    session_type: str = "coding_session"

class KnowledgeSearchRequest(BaseModel):
    query: str
    notebook: Optional[str] = None   # notebook id; default = tutti
    limit: int = 10

class KnowledgeNoteRequest(BaseModel):
    path: str            # es. "/idee/homelab"
    markdown: str
    notebook: Optional[str] = None   # default: SIYUAN_DEFAULT_NOTEBOOK (per nome)

class KnowledgeAppendRequest(BaseModel):
    parent_id: str
    markdown: str

class ProjectDocRequest(BaseModel):
    markdown: str

class TaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    list_id: Optional[str] = None       # None = the person's default list
    notes: str = ""
    due: Optional[str] = None           # YYYY-MM-DD, or ISO datetime with offset
    priority: int = Field(0, ge=0, le=3)  # 0 none, 1 low, 2 medium, 3 high
    labels: Optional[List[str]] = None
    user_id: str = ""

class TaskUpdateRequest(BaseModel):
    """Only the fields sent change (`due: null` clears it); `list_id` moves."""
    title: Optional[str] = None
    done: Optional[bool] = None
    due: Optional[str] = None
    notes: Optional[str] = None
    priority: Optional[int] = Field(None, ge=0, le=3)
    labels: Optional[List[str]] = None
    list_id: Optional[str] = None
    user_id: str = ""

class KnowledgeDocUpdateRequest(BaseModel):
    markdown: str

class CalendarEventCreate(BaseModel):
    summary: str
    start: str                      # ISO: YYYY-MM-DD (all-day) o YYYY-MM-DDTHH:MM
    end: Optional[str] = None       # default: start+1h (o stesso giorno se all-day)
    all_day: bool = False
    location: str = ""
    description: str = ""
    calendar: Optional[str] = None  # display name; default: primo calendario
    # Su QUALE agenda si scrive. Senza questo campo la creazione finiva sempre
    # sull'account CalDAV del compose, chiunque avesse premuto il bottone.
    user_id: str = ""
    # Promemoria dell'evento (VALARM DISPLAY), minuti PRIMA dell'inizio: 0 = all'ora
    # dell'evento. None = nessun allarme (comportamento di prima).
    alarm_minutes: Optional[int] = Field(None, ge=0, le=10080)
    # «Mostra come: Libero» (TRANSP:TRANSPARENT). False = occupato, come prima.
    transparent: bool = False

class CalendarEventUpdate(BaseModel):
    summary: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    all_day: Optional[bool] = None
    location: Optional[str] = None
    description: Optional[str] = None
    user_id: str = ""

def _build_metadata(req: AddRequest) -> Dict[str, Any]:
    meta = dict(req.metadata or {})
    if req.tags:     meta["tags"] = [t.strip().lower() for t in req.tags if t.strip()]
    if req.category: meta["category"] = req.category.strip().lower()
    if req.project:  meta["project"] = req.project.strip().lower()
    # bi-temporality: every fact carries when it became true (Graphiti-style
    # validity window; valid_to is implicit = superseded_at on replacement)
    meta.setdefault("valid_from", datetime.now(timezone.utc).date().isoformat())
    return meta

def _match_meta(meta: Any, tags=None, category=None, project=None, mtype=None) -> bool:
    if not isinstance(meta, dict): meta = {}
    if category and meta.get("category") != category.strip().lower(): return False
    if project and meta.get("project") != project.strip().lower(): return False
    if mtype and meta.get("type") != mtype: return False
    if tags:
        have = set(meta.get("tags") or [])
        if not have.intersection(t.strip().lower() for t in tags): return False
    return True
