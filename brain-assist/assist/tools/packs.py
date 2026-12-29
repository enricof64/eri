# SPDX-License-Identifier: MPL-2.0
"""Lazy-loaded tool packs (SPEC §180: P1 the pilot pack `places`, P2 all the
packs, P3 the pill's profile).

Plain ERI (no agent, no closed channel profile, no work space) on a surface
of `TOOL_PACKS_SURFACES` declares a fixed **core** of tools plus `load_tools`
and `use_tool`; the tools of a **pack** leave the declared block. Two
profiles (`surface`): `chat` (typed turns of ERI Chat, client `chat`/`app`)
and `pill` (the phone assistant, client `assist`, and car mode `mode=car`):
each has its own core and pack table, fixed per profile.
Their schemas reach the model as TEXT at the end of the conversation, so the
cached prefix (tools + system prompt) never changes:

- the router preloads a pack (`preload`): its text is a pinned block at the
  head of the user message (`text`), kept as is by the compacted history;
- the model loads one with `load_tools` (the same text as the tool result);
- the model calls a pack tool with `use_tool(name, args)`: the orchestrator
  validates the arguments (`argcheck`) and runs the inner tool as if native.

`TOOL_PACKS_MODE=native` (an eval arm, §180.3 C) appends the loaded packs'
schemas to the declared tools instead (no text, no `use_tool`).

A pack is defined here (id, tools, index line, router triggers), so tests and
the eval know it; a tool belongs to at most one pack. A pack only exposes
tools the person already has: what `visible()`/`enabled()` filtered out is
not in any pack text, so nothing is granted.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterable, List, Optional, Pattern, Sequence, Tuple

from .. import voice as _voice
from ..tool_core import REGISTRY, ServerTool, ToolContext, register
from . import subpacks as sub_mod

LOAD = "load_tools"
USE = "use_tool"
#: the clients whose typed plain-ERI turns use the `chat` profile (P1, P2)
CHAT_CLIENTS = frozenset({"chat", "app"})
#: SPEC §180.7, P3: the pill's client (typed or spoken turns); car mode
#: (`mode=car` in the context, any client) uses the pill's profile too
PILL_CLIENTS = frozenset({"assist"})
SURFACES = ("chat", "pill")


def _rx(*words: str) -> Pattern:
    return re.compile(r"(?<![a-zà-ù])(?:" + "|".join(words) + r")", re.I)


@dataclass(frozen=True)
class Pack:
    id: str
    tools: Tuple[str, ...]
    index: str                      # the model-facing line of the system prompt's index
    rules: Tuple[str, ...] = ()     # router RULES that preload it
    words: Optional[Pattern] = None  # extra trigger words (the router RULES stay unchanged)


PACKS: Dict[str, Pack] = {p.id: p for p in (
    Pack("places", ("nearby_places", "percorso", "isocrona", "location"),
         "places — places nearby, open now, routes and travel times, where the user is",
         rules=("places", "location"),
         words=_rx(r"quanto ci (?:metto|vuole|metti|mettiamo)", r"percors", r"strada per",
                   r"come (?:arrivo|ci arrivo|si arriva|raggiungo)", r"a piedi", r"in macchina",
                   r"di macchina", r"in auto\b", r"in bici", r"in moto\b", r"raggiung",
                   r"isocron", r"fin dove", r"da qui a", r"mi trovo", r"in che (?:via|citt|quartiere|zona)",
                   # English (P2)
                   r"near me\b", r"nearby\b", r"directions to\b", r"route to\b", r"where am i\b",
                   r"how (?:long|far) (?:is it |does it take )?(?:to|from)\b")),
    # SPEC §180.4, P2. Owner decision of 2026-11-08: agenda is a pack the
    # router preloads (rules tasks/calendar, the day plan, timers, reminders).
    Pack("agenda", ("task_list", "task_add", "task_update", "calendar_list", "calendar_free",
                    "calendar_add", "calendar_move", "agenda_brief", "timer", "follow_up"),
         "agenda — tasks, calendar, free slots, day overview, timers, follow-ups",
         rules=("tasks", "calendar"),
         words=_rx(r"(?:cosa|che) (?:ho|devo|c'[eè]) (?:ancora )?da fare", r"(?:cosa|che) devo fare",
                   r"com'[eè] (?:la mia )?giornata", r"cosa ho oggi", r"programma di oggi",
                   r"la mia giornata", r"timer\b", r"countdown", r"conto alla rovescia", r"sveglia\b",
                   r"(?:tra|fra) (?:\d+|un|una|mezz|due|tre|cinque|dieci|quindici|venti|trenta) ?"
                   r"(?:minut|or[ae]\b|secondi|mezz)",
                   r"ricordami\b", r"promemori", r"avvisami (?:tra|fra|alle|domani|stasera)",
                   r"ricontroll", r"richiedimi", r"follow-?up",
                   # English
                   r"remind me\b", r"reminders?\b", r"to-?do\b", r"my (?:calendar|schedule|day)\b",
                   r"appointments?\b", r"free slots?\b", r"set a timer\b")),
    # SPEC 952: the public booking link (owner only, always behind a draft + confirmation)
    Pack("booking", ("booking_types", "booking_link", "booking_open", "booking_list", "booking_decide", "booking_block"),
         "booking — the user's public booking link: types, invite links, extra bookable hours, requests to approve",
         words=_rx(r"link di prenotazione", r"pagina di prenotazione", r"tipi? di (?:prenotazione|appuntamento)", r"richieste? di prenotazione",
                   r"prenotazioni (?:in arrivo|da approvare)", r"calendly", r"lien de r[eé]servation",
                   # English
                   r"booking (?:link|page|type|request)s?", r"schedul(?:e|ing) link", r"appointment link", r"invite link",
                   r"open (?:an |a )?(?:hour|slot) (?:for|on)")),
    # SPEC §997: Code Mode pilot. Offered only with CODE_MODE=on (`code_mode.offer`): flag off = no `run_code` in the
    # names, so `available()` drops the pack. No `rules`/`words`: the router never preloads it, the model asks for it.
    Pack("code_mode", ("run_code",),
         "code_mode — run ONE Python program over read-only tools: use it when you need to chain about 8 or more "
         "tool calls, loop over results, or aggregate across many items; do NOT use it for 1-3 calls"),
    Pack("documents", ("elenca_documenti", "conta_documenti", "estrai_da_documenti", "leggi_documento"),
         "documents — exact lists and counts of Brain documents, extraction over many documents, "
         "reading inside one document",
         words=_rx(r"document", r"fattur", r"contratt", r"bollett", r"ricevut", r"scontrin",
                   r"polizz", r"passaport", r"carta d'identit", r"estratt[oi] (?:conto|bancar)",
                   r"buste? paga", r"cedolin", r"\bpdf\b", r"scansion", r"estrai\b", r"estrarre",
                   r"tabella (?:di|con|dei|delle|degli)",
                   # English
                   r"invoices?\b", r"receipts?\b", r"payslips?\b", r"contracts?\b", r"statements?\b")),
    Pack("home", ("home_state", "home_control", "camera_look", "camera_privacy"),
         "home — lights, sensors, devices, cameras, camera privacy mode, alarm status",
         # not the router's `home` rule: the bare word «casa» is everyday language
         words=_rx(r"luc[ei]\b", r"lampad", r"accend[ei]", r"spegn", r"riscaldament", r"termosifon",
                   r"termostat", r"condizionator", r"aria condizionata", r"tapparell", r"interruttor",
                   r"\btv\b", r"televisor", r"sensor[ei]", r"netatmo", r"\bco2\b", r"aspirapolver",
                   r"temperatura (?:in|di|della|del) (?:casa|camera|soggiorno|cucina|bagno|studio)",
                   r"gradi (?:in|ci sono in) (?:casa|camera|soggiorno|cucina)", r"telecamer",
                   r"videocamer", r"inquadr", r"campanell", r"antifurt", r"domotic",
                   # SPEC §187: camera privacy mode, alarm status
                   r"allarm[ei](?! alle)", r"modalit[aà] privacy", r"in privacy", r"privacy (?:delle|della|di)",
                   # English
                   r"lights?\b", r"turn (?:on|off)\b", r"thermostat", r"heating\b", r"cameras?\b",
                   r"smart home", r"home assistant", r"privacy mode", r"burglar alarm")),
    Pack("mail", ("mail_search", "mail_read", "mail_show", "mail_triage", "mail_send", "mail_accounts", "whatsapp_trust",
                  "mail_save_attachments", "mail_read_attachment", "send_whatsapp_to_contact"),
         "mail — mailboxes, reading, triage, sending, saving attachments to Nextcloud, trusted WhatsApp contacts, WhatsApp to a contact",
         rules=("mail",),
         words=_rx(r"whatsapp", r"fidat", r"\bpec\b", r"messaggi non lett", r"mailbox", r"unread\b")),
    # SPEC §806.10: the native wiki's tools; reads are free, edits ask (tools/wiki.py)
    Pack("wiki", ("wiki_search", "wiki_read", "wiki_list", "wiki_link_suggest", "wiki_create", "wiki_update"),
         "wiki — the person's own wiki pages (runbooks, manuals, home and project docs): search, read, create, edit",
         words=_rx(r"\bwiki\b", r"runbook", r"my (?:wiki|runbook)", r"in the wiki")),
    # SPEC 1008: projects from the chat; offered only with spaces on, every write is a draft + confirm_id
    Pack("projects", ("project_list", "project_create", "project_set_faces", "project_move_chat", "project_link", "project_link_folder"),
         "projects — list the user's projects, create one with faces (code, product, business plan, client, research, "
         "launch, comms, event), change its faces, file this chat in a project, link a repo, folder or page to it",
         words=_rx(r"\bprogett[oi]\b", r"nuovo progetto", r"crea(?:re)? (?:un )?progetto", r"sposta (?:questa|la) (?:chat|conversazione)",
                   r"business plan", r"piano (?:di business|aziendale)",
                   # English
                   r"\bprojects?\b", r"new project", r"(?:create|start|make) (?:a |the )?(?:new )?project",
                   r"move (?:this|the) (?:chat|conversation)", r"project faces?", r"link (?:it |this )?to (?:the |a )?project",
                   # French
                   r"\bprojets?\b", r"nouveau projet")),
    Pack("server", ("stato_server", "azione_server"),
         "server — server status and approved actions",
         # a subset of the router's `ops` rule: «log», «check», «compose», «ram»,
         # «riavvia» alone are everyday words
         words=_rx(r"server", r"container", r"docker", r"\bgpu", r"vram", r"backup", r"restic",
                   r"healthcheck", r"llama-?swap", r"litellm", r"unraid", r"porte in ascolto",
                   r"crontab", r"\bcron\b", r"modelli? caricat", r"(?:carica|scarica)(?:re)? il modello",
                   r"riavvia(?:re)? (?:il|lo|la|i|gli) (?:container|servizi|server|stack|modell)",
                   r"\brestart\b", r"(?:spazio|stato) (?:su|sui|dei|del|nei) disc", r"uptime",
                   r"carico del (?:server|sistema)")),
    # a file the person names (a plan, notes, a path on the server): find and read it in the server folders
    Pack("server-files", ("server_files",),
         "server-files — find and read files in the server folders (plans, notes, READMEs, a path the user gives)",
         words=_rx(r"\bfile\b", r"\bfiles\b", r"cartell", r"percors[oi] (?:del|di|al) file", r"\.md\b", r"\.txt\b",
                   r"(?:^|\s)/\w[\w.\-]*/[\w.\-]+", r"_plans", r"\bpian[oi]\b", r"\bplan\b", r"readme", r"\bfichier", r"dossier\b")),
    Pack("research", ("deep_research", "research_status", "piano_lavoro"),
         "research — deep research, long jobs",
         rules=("research",),
         # not all of the `background` rule: «fammi sapere», «avvisami» are everyday words
         words=_rx(r"ricerca approfondit", r"analisi approfondit", r"report (?:dettagliat|complet|approfondit)",
                   r"piano di lavoro", r"lavoro lungo", r"in background", r"quando hai finito",
                   r"a che punto (?:[eè]|sta) la ricerca",
                   # English
                   r"deep research", r"in-depth (?:research|report)", r"research report")),
    Pack("code", ("github_repo", "code_task", "github_repos", "github_issues", "github_issue"),
         "code — GitHub/Forgejo repositories, ERI Code sessions",
         words=_rx(r"github", r"gitlab", r"forgejo", r"codeberg", r"\brepo\b", r"\brepos\b",
                   r"repository", r"repositori", r"pull request", r"\bpr ?#?\d", r"\bcommit\b",
                   r"\bbranch\b", r"eri code", r"\bissues?\b", r"codice sorgente", r"source code")),
    Pack("images", ("generate_image",),
         "images — generate a picture from a description",
         words=_rx(r"genera(?:mi|re|te)? (?:(?:un|una|delle|dei)'? ?|l')?(?:immagin|foto|disegn|illustrazion|logo)",
                   r"disegna(?:mi|re)?\b", r"crea(?:mi|re)? (?:(?:un|una)'? ?)?(?:immagin|illustrazion|disegn|logo)",
                   r"(?:fammi|fai) (?:(?:un|una)'? ?)?(?:immagin|disegn|illustrazion)",
                   # English
                   r"generate (?:an? |some )?(?:image|picture|photo|illustration|drawing|logo)",
                   r"(?:draw|paint|sketch) (?:me )?(?:an? |the )", r"make (?:me )?(?:an? )?(?:image|picture|illustration)",
                   r"text-to-image", r"image generation")),
    # SPEC §852: the public Hub. The pack index line (in the system prompt) is the whole hint that the Hub exists;
    # the tools are read as text only when a hard or specialised task, or the word «skill»/«hub», calls for them.
    Pack("hub", ("hub_search", "hub_describe", "hub_propose_install"),
         "hub — find a ready-made skill or agent preset in the public Hub for a hard or specialised task, and offer to install it",
         words=_rx(r"\bhub\b", r"\bskills?\b", r"(?:existing|ready[- ]made) (?:skill|agent)", r"agent preset")),
    # the assistant rings the person (urgent_call.py, URGENT_CALL_ENABLED): offered only when the person asks to be called
    Pack("urgent-call", ("urgent_call",),
         "urgent-call — ring the person's phone like an incoming call, only when they ask to be called about something urgent",
         words=_rx(r"call me\b", r"ring me\b", r"phone me\b", r"give me a call", r"chiamami\b", r"fammi uno squillo", r"squillami\b",  # i18n:allow trigger words (a regex)
                   r"appelle-?moi\b", r"sonne-?moi\b")),
    Pack("filing", ("paperless_upload", "nextcloud_upload", "nextcloud_list", "nextcloud_read", "nextcloud_mkdir",
                    "nextcloud_write_text", "nextcloud_move", "nextcloud_delete", "drive_search", "drive_read", "attachment_view", "share_stage", "share_create", "share_list", "share_revoke"),
         "filing — file attachments to Paperless or Nextcloud; browse, read, create, move and delete Nextcloud files; search and read Google Drive; public share links",
         # not the router's `files` rule: «cartella», «carica» alone are everyday words
         words=_rx(r"paperless", r"next\s*cloud", r"google drive", r"gdrive", r"\bdrive\b", r"archivia", r"archiviare", r"share link", r"download link", r"link di condivisione", r"pingvin",
                   r"carica(?:lo|la|li|le)? (?:su|in|nel|nella)\b", r"upload")),
)}


def _ext(rx: Pattern, *more: str) -> Pattern:
    """`rx` (built by `_rx`) with more alternatives of the same shape."""
    return re.compile(rx.pattern[:-1] + "|" + "|".join(more) + ")", rx.flags)


# N2: French trigger words (Italian and English are above). Added to each pack's own `words`.
_FR_WORDS: Dict[str, Tuple[str, ...]] = {
    "places": (r"pr[eè]s de moi", r"[aà] proximit[eé]", r"itin[eé]raire", r"comment aller", r"combien de temps (?:pour|faut)",  # i18n:allow French trigger words (a regex, not a text a person reads)
               r"o[uù] suis-?je", r"[aà] pied", r"en voiture"),
    "agenda": (r"qu'est-ce que j'ai [aà] faire", r"ma journ[eé]e", r"minuteur", r"rappelle-?moi", r"rappel\b", r"rendez-?vous",
               r"mon agenda", r"mon calendrier", r"t[aâ]ches?\b", r"cr[eé]neaux? libres?", r"dans \d+ (?:minutes?|heures?)"),
    "documents": (r"documents?\b", r"factures?\b", r"contrats?\b", r"re[cç]us?\b", r"quittances?", r"passeport",
                  r"relev[eé]s? (?:bancaires?|de compte)", r"fiches? de paie", r"bulletins? de salaire"),
    "home": (r"lumi[eè]res?", r"lampes?\b", r"allume", r"[eé]teins", r"chauffage", r"thermostat", r"volets?\b",
             r"alarme", r"domotique", r"mode (?:priv[eé]|confidentialit[eé])"),
    "mail": (r"courriels?", r"bo[iî]te (?:mail|de r[eé]ception)", r"messagerie", r"non lus?"),
    "wiki": (r"mon wiki", r"dans le wiki"),
    "server": (r"serveur", r"red[eé]marre", r"espace disque"),
    "research": (r"recherche approfondie", r"analyse approfondie", r"rapport d[eé]taill[eé]", r"en arri[eè]re-plan",
                 r"quand tu as fini"),
    "code": (r"code source", r"d[eé]p[oô]t", r"demande de fusion"),
    "images": (r"g[eé]n[eè]re (?:une |des )?(?:image|photo|illustration|dessin|logo)", r"dessine(?:-moi)?\b",  # i18n:allow French trigger words (a regex, not a text a person reads)
               r"fais-?moi (?:une |un )?(?:image|dessin|illustration)"),
    "filing": (r"archiv(?:e|er)\b", r"t[eé]l[eé]verse", r"envoie sur (?:paperless|nextcloud)"),
}
PACKS = {pid: (replace(p, words=_ext(p.words, *_FR_WORDS[pid])) if pid in _FR_WORDS and p.words is not None else p)
         for pid, p in PACKS.items()}
TOOL_PACK: Dict[str, str] = {t: p.id for p in PACKS.values() for t in p.tools}

# SPEC §180.7, P3: the pill's profile (the phone assistant over /v1/assist/ws,
# and car mode). Owner decisions of 2026-11-08: its core keeps home and timers,
# and the offline wiki. The phone's own tools are never in a pack: they are
# declared after the server tools as with packs off (what the pill is for;
# the app's level-0 rules already run the predictable phone commands, so what
# reaches the server is the unpredictable rest a keyword preload would miss).
PILL_CORE = ("ask_brain", "remember", "journal_note", "contact_info", "weather", "web_search",
             "read_url", "load_skill", "cerca_wiki", "leggi_wiki", "home_state", "home_control",
             "camera_look", "camera_privacy", "timer")
_PILL_AGENDA_WORDS = _rx(r"(?:cosa|che) (?:ho|devo|c'[eè]) (?:ancora )?da fare", r"(?:cosa|che) devo fare",
                         r"com'[eè] (?:la mia )?giornata", r"cosa ho oggi", r"programma di oggi",
                         r"la mia giornata", r"ricordami\b", r"promemori",
                         r"avvisami (?:domani|stasera|alle)", r"ricontroll", r"richiedimi", r"follow-?up",
                         r"remind me\b", r"reminders?\b", r"to-?do\b", r"my (?:calendar|schedule|day)\b",
                         r"appointments?\b", r"free slots?\b",
                         # French (N2)
                         r"qu'est-ce que j'ai [aà] faire", r"ma journ[eé]e", r"rappelle-?moi", r"rendez-?vous")


def _pill_table() -> Dict[str, Pack]:
    out: Dict[str, Pack] = {}
    for p in PACKS.values():
        ts = tuple(t for t in p.tools if t not in PILL_CORE)
        if not ts:
            continue                    # `home`: all of it is the pill's core
        if p.id == "agenda":            # the timer is core here: its words do not preload agenda
            p = replace(p, index="agenda — tasks, calendar, free slots, day overview, follow-ups",
                        words=_PILL_AGENDA_WORDS)
        out[p.id] = replace(p, tools=ts)
    for p in (
        # the chat core's tools that are not the pill's: packs here, never dropped
        Pack("agents", ("consult_agent", "delegate_task", "background_task_status"),
             "agents — ask one of the user's specialised agents, delegate a long job, background jobs",
             words=_rx(r"agent[ei]\b", r"\bdeleg", r"in background", r"lavori? in corso",
                       r"(?:il|un) lavoro (?:lungo|che ti ho)", r"\bagents?\b", r"\bdelegate\b")),
        Pack("skills", ("save_skill",), "skills — save a procedure as a skill",
             words=_rx(r"\bskill", r"procedur")),
        Pack("python", ("python",), "python — run Python for exact calculations and data",
             words=_rx(r"python", r"\bscript\b", r"calcola(?:mi|re)? (?:esattamente|con precisione)",
                       r"radice (?:quadrata|cubica)", r"logaritm", r"fattorial")),
        # car mode runs on the chat client, which offers the chat's cards
        Pack("cards", ("artifact", "ask_user", "mostra_ui"),
             "cards — documents, tables and charts shown in the chat, question cards",
             words=_rx(r"artifact", r"grafic", r"mostrami (?:una|la|il) (?:tabella|grafico|schema)")),
    ):
        out[p.id] = p
    return out


PILL_PACKS: Dict[str, Pack] = _pill_table()
#: the pack table of each profile
PROFILES: Dict[str, Dict[str, Pack]] = {"chat": PACKS, "pill": PILL_PACKS}
_TOOL_PACKS: Dict[str, Dict[str, str]] = {
    prof: {t: p.id for p in tbl.values() for t in p.tools} for prof, tbl in PROFILES.items()}

# SPEC §180.4, P2: every MCP / OpenAPI server ERI is offered is a pack of its
# own, `mcp-<slug>` / `api-<slug>`, generated from its tool list. Tool names are
# unique install-wide (`mcp__<slug>__<tool>`), so the pack of a tool follows
# from its name; the tools and packs seen last are kept here (by name) for the
# text, the index and the validation.
SERVER_PREFIX = {"mcp__": "mcp-", "oapi__": "api-"}
#
# V2-M2: they used to be module-level dicts written by every turn, so two concurrent turns offering different
# subsets of the same server (two people, two agents) overwrote each other's index lines and schemas. They now
# live on the turn's own `Avail` (what `available()`/`split()` return, kept by `TurnPacks.avail`).


class Avail(Dict[str, List[str]]):
    """`{pack: [tools]}` of ONE turn, with the server tools and packs that turn was offered."""

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.server_tools: Dict[str, ServerTool] = {}
        self.server_packs: Dict[str, Pack] = {}

    def like(self) -> "Avail":
        """An empty Avail that carries this one's server tools and packs."""
        out = Avail()
        out.server_tools.update(getattr(self, "server_tools", {}))
        out.server_packs.update(getattr(self, "server_packs", {}))
        return out
# schema line cache: (name, description, hint) -> (parameters, line). A server
# that sends the same schema with its keys in another order keeps the same
# bytes (dict equality ignores order), so the pinned block stays cached.
_LINES: Dict[Tuple[str, str, str], Tuple[Dict[str, Any], str]] = {}
_LINES_MAX = 2048
SERVER_INDEX_TOOLS = 8

INDEX_HEAD = {
    "dispatch": "Tool packs (call load_tools first, then use_tool; never say a tool is missing "
                "before loading its pack):",
    "native": "Tool packs (call load_tools first, then call their tools directly; never say a tool "
              "is missing before loading its pack):",
}
#: SPEC §745.6: an agent's instructions often name its connector's tools; the model then called `use_tool` with
#: guessed arguments (8 refused calls in 54 chef turns). Said once, in the index of an agent turn only.
AGENT_INDEX_NOTE_SUB = ("A tool named in your instructions is in one of the packs below: load the pack of the theme "
                        "of the request (several at once if needed) before use_tool. A use_tool call of a tool of "
                        "a pack not loaded yet loads it and answers with the schema.")
AGENT_INDEX_NOTE = ("A tool named in your instructions that is in a pack below still needs load_tools first: "
                    "use_tool without the schema fails on the arguments.")
HEAD = "[Tool packs loaded: "
_ID = r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)?"          # a pack id, or a sub-pack `connector.theme` (SPEC §745.8)
_BLOCK = re.compile(r"\[Tool packs loaded: (" + _ID + r"(?:, " + _ID + r")*)\.")
LOAD_MAX_CHARS = 24000


def _table(profile: str) -> Dict[str, Pack]:
    return PROFILES.get(profile) or PACKS


def pack_id_of(name: str, profile: str = "chat") -> Optional[str]:
    """The pack a tool belongs to: the profile's table, or its server's pack."""
    pid = _TOOL_PACKS.get(profile, TOOL_PACK).get(name)
    if pid is not None:
        return pid
    for pre, out in SERVER_PREFIX.items():
        if name.startswith(pre):
            slug = name[len(pre):].split("__", 1)[0]
            return out + slug if slug else None
    return None


def tool(name: str, avail: Optional[Dict[str, List[str]]] = None) -> Optional[ServerTool]:
    """A pack tool's definition: built-in, or an MCP/OpenAPI tool this turn (`avail`) was offered."""
    return REGISTRY.get(name) or getattr(avail, "server_tools", {}).get(name)


def pack(pid: str, profile: str = "chat", avail: Optional[Dict[str, List[str]]] = None) -> Optional[Pack]:
    return _table(profile).get(pid) or getattr(avail, "server_packs", {}).get(pid)


def _server_label(t: ServerTool) -> str:
    m = re.match(r"tools of «(.+)»$", t.ability or "")
    if m:
        return m.group(1)
    m = re.match(r"\[([^\]]+)\]", t.description or "")
    return m.group(1) if m else ""


def _server_rx(label: str, slug: str) -> Optional[Pattern]:
    """Router trigger of a server pack: its name or its slug. A one-word name
    («Media») is matched only as written (capitalised), and a slug that is a
    plain word not at all, so everyday words («in media») do not preload it;
    a longer name or a compound slug («server-ops»), case-insensitively."""
    ci: List[str] = []
    cs = ""
    if len(slug) >= 4 and not slug.isalpha():
        ci.append(re.escape(slug).replace(r"\-", r"[- ]?"))
    words = label.split()
    if len(words) == 1 and words[0].isalpha() and len(words[0]) >= 4:
        cs = re.escape(words[0][0].upper() + words[0][1:])
    elif len(words) > 1:
        ci.append(r"\s+".join(re.escape(w) for w in words))
    parts = (["(?i:" + "|".join(ci) + ")"] if ci else []) + ([cs] if cs else [])
    if not parts:
        return None
    return re.compile(r"(?<![\w-])(?:" + "|".join(parts) + r")(?![\w-])")


def _server_pack(pid: str, ts: Sequence[ServerTool]) -> Pack:
    label = _server_label(ts[0]) or pid
    short = [t.name.split("__", 2)[-1] for t in ts]
    more = f", … ({len(short)} tools)" if len(short) > SERVER_INDEX_TOOLS else ""
    slug = pid.split("-", 1)[1]
    return Pack(pid, tuple(t.name for t in ts),
                f"{pid} — tools of «{label}»: {', '.join(short[:SERVER_INDEX_TOOLS])}{more}",
                words=_server_rx(label, slug))


def preload(text: str, groups: Sequence[str], avail: Optional[Dict[str, List[str]]] = None,
            profile: str = "chat") -> List[str]:
    """The packs the router preloads for this request (rule hits, trigger
    words); with `avail`, the server packs of this profile too."""
    t = text or ""
    out = [p.id for p in _table(profile).values()
           if any(g in groups for g in p.rules) or (p.words is not None and p.words.search(t))]
    for pid in avail or {}:
        sp = getattr(avail, "server_packs", {}).get(pid)
        if sp is not None and sp.words is not None and sp.words.search(t):
            out.append(pid)
    return out


# ── SPEC §751: the safety net (a request that needs a tool never ends in «I have no tool») ─────────────────
# Tier 2 of the router: «better one pack too many than one too few» (a pack costs 0.3-2.2k tokens of text at the
# head of the user message, once per conversation; a missed pack is a wrong answer). The tier-1 `words` stay as
# they are (they carry the negatives of the tests); this tier adds the router's groups and looser words.
GENEROUS_GROUPS = {"tasks": "agenda", "calendar": "agenda", "mail": "mail", "places": "places",
                   "location": "places", "home": "home", "camera": "home", "ops": "server",
                   "files": "filing", "research": "research", "background": "research"}
GENEROUS_WORDS: Dict[str, Pattern] = {
    "agenda": _rx(r"agenda", r"calendar", r"appuntament", r"impegn", r"riunion", r"event[oi]\b", r"scadenz",
                  r"task", r"to-?do", r"attivit", r"da fare", r"promemoria", r"ricord(?:a|ami|ati) di",
                  r"sono liber", r"disponibil", r"slot", r"prenot", r"compleann", r"settimana prossima",
                  r"domani (?:ho|devo|alle|mattina|pomeriggio|sera)", r"stasera (?:ho|devo|alle)",
                  r"sveglia", r"timer", r"minut", r"meeting", r"schedule", r"deadline", r"tasks?\b"),
    "mail": _rx(r"courriel", r"messagerie", r"mail", r"e-?mail", r"posta", r"casella", r"inbox", r"messagg", r"whatsapp", r"scrivi a",
                r"rispondi a", r"invia(?:re)? (?:un|una|a)\b", r"manda(?:re)? (?:un|una|a)\b", r"allegat",
                r"newsletter", r"spam", r"\bsms\b", r"message", r"reply to", r"send (?:an? |the )?(?:mail|email|message)"),
    "home": _rx(r"casa\b", r"stanza", r"soggiorno", r"cucina", r"camera da letto", r"bagno", r"salotto",
                r"giardino", r"garage", r"luc[ei]\b", r"lamp", r"accend", r"spegn", r"caldo", r"freddo",
                r"gradi\b", r"temperatura", r"umidit", r"termo", r"riscald", r"clima", r"tapparell", r"porta\b",
                r"cancello", r"telecam", r"allarme", r"sensor", r"\btv\b", r"musica", r"volume", r"home"),
    "places": _rx(r"dove", r"vicin", r"strada", r"via\b", r"indirizzo", r"percors", r"distanz", r"quanto dista",
                  r"minuti (?:a piedi|in)", r"ristorant", r"farmaci", r"negozi", r"supermerc", r"benzin", r"mappa",
                  r"navigat", r"traffico", r"near\b", r"nearby", r"directions", r"route", r"posizione"),
    "documents": _rx(r"document", r"fattur", r"contratt", r"bollett", r"ricevut", r"polizz", r"\bpdf\b", r"file\b",
                     r"scans", r"estratto", r"cedolin", r"busta paga", r"dichiarazion", r"tasse", r"\bf24\b",
                     r"invoice", r"receipt", r"contract"),
    "server": _rx(r"server", r"container", r"docker", r"\bgpu", r"vram", r"\bram\b", r"\bcpu", r"dischi?\b",
                  r"backup", r"modell[oi]", r"servizi[oa]?\b", r"riavvi", r"\blog\b", r"stato del"),
    "research": _rx(r"approfond", r"ricerca", r"analisi", r"report", r"in background", r"quando hai finito",
                   r"piano di lavoro", r"research", r"investigat"),
    "code": _rx(r"codice", r"repo", r"github", r"\bpr\b", r"commit", r"branch", r"issue", r"bug\b", r"deploy",
                r"programm", r"script", r"\bcode\b"),
    "images": _rx(r"immagin", r"foto\b", r"disegn", r"illustraz", r"logo", r"image", r"picture", r"draw"),
    "filing": _rx(r"archivi", r"paperless", r"cloud", r"carica(?:lo|la|li|le)?\b", r"upload", r"allegato"),
}
# N2: the looser tier in French too
_FR_GENEROUS: Dict[str, Tuple[str, ...]] = {
    "agenda": (r"agenda", r"calendrier", r"rendez-?vous", r"r[eé]union", r"[eé]v[eè]nement", r"[eé]ch[eé]ance", r"t[aâ]ches?\b",  # i18n:allow French trigger words (a regex, not a text a person reads)
               r"[aà] faire", r"rappel", r"minuteur", r"anniversaire", r"demain (?:j'ai|je dois|[aà])", r"ce soir (?:j'ai|je dois)"),
    "mail": (r"courriel", r"messagerie", r"bo[iî]te mail", r"r[eé]ponds [aà]", r"envoie (?:un|une|[aà])", r"pi[eè]ce jointe",  # i18n:allow French trigger words (a regex, not a text a person reads)
             r"message"),
    "home": (r"maison", r"salon", r"cuisine", r"chambre", r"salle de bain", r"jardin", r"lumi[eè]re", r"lampe", r"allume",
             r"[eé]teins", r"chauffage", r"volets?\b", r"portail", r"alarme", r"capteur", r"musique"),
    "places": (r"o[uù]\b", r"pr[eè]s", r"itin[eé]raire", r"adresse", r"distance", r"restaurant", r"pharmacie", r"magasin",
               r"supermarch", r"essence", r"carte\b", r"navigat", r"trafic"),
    "documents": (r"document", r"facture", r"contrat", r"quittance", r"re[cç]u\b", r"\bpdf\b", r"fichier", r"d[eé]claration",
                  r"imp[oô]ts?\b", r"fiche de paie", r"bulletin de salaire"),
    "server": (r"serveur", r"conteneur", r"disque"),
    "research": (r"recherche", r"enqu[eê]te", r"plan de travail"),
    "code": (r"code\b", r"d[eé]p[oô]t", r"d[eé]ploi"),
    "images": (r"image", r"photo\b", r"dessin", r"illustration", r"logo"),
    "filing": (r"archiv", r"t[eé]l[eé]vers", r"pi[eè]ce jointe"),
}
GENEROUS_WORDS = {pid: (_ext(rx, *_FR_GENEROUS[pid]) if pid in _FR_GENEROUS else rx) for pid, rx in GENEROUS_WORDS.items()}


def generous_on() -> bool:
    """`TOOL_PACKS_GENEROUS` (default on): the router's second tier. `off`/`0` = tier 1 only (SPEC §180)."""
    return os.environ.get("TOOL_PACKS_GENEROUS", "").strip().lower() not in ("0", "off", "false", "no")


def preload_generous(text: str, groups: Sequence[str], avail: Optional[Dict[str, List[str]]] = None,
                     profile: str = "chat") -> List[str]:
    """`preload` plus tier 2: the packs of the router's groups and the looser words, among the packs the
    profile has. Used by the turn when `generous_on()`, and by the fallback to choose what to load."""
    out = preload(text, groups, avail, profile)
    table = _table(profile)
    t = text or ""
    for g in groups:
        pid = GENEROUS_GROUPS.get(g)
        if pid in table:
            out.append(pid)
    for pid, rx in GENEROUS_WORDS.items():
        if pid in table and rx.search(t):
            out.append(pid)
    return list(dict.fromkeys(out))


# What a model says when it believes it has no tool (IT/EN). Deliberately wide: a false positive costs one extra
# step with more tools in view, a miss costs the person the answer.
_NOTOOL = re.compile(
    r"non (?:ho|dispongo di|posso usare|ho a disposizione|ho accesso a)\s+(?:(?:un|uno|una|il|lo|la|alcun[oa]?|nessun[oa]?|"
    r"degli|dei|delle|gli|i|le)\s+)*(?:strument|tool|funzion|capacit|possibilit|accesso)"
    r"|non (?:ho|riesco a|posso|sono in grado di)\s+(?:accedere|consultare|controllare|leggere|vedere|gestire|"
    r"modificare|aggiungere|inviare|mandare|creare|impostare|eseguire|verificare|trovare|cercare)"
    r"|non (?:è|e'|sono) (?:disponibil[ei]|presenti?|collegat[oi]|accessibil[ei])\b.{0,60}(?:strument|tool|funzion)"
    r"|(?:strument|tool|funzion)\w*.{0,60}non (?:è|sono|risult\w+) (?:disponibil|present|collegat|accessibil|attiv)"
    r"|(?:mi )?manca(?:no)? (?:lo|gli|il|i|un|uno)? ?(?:strument|tool)"
    r"|nessun (?:strument|tool)"
    r"|(?:purtroppo|sfortunatamente),? non (?:posso|riesco|ho|dispongo)"
    r"|i(?:'m| am) unable to (?:access|use|check|read|see|manage|reach)\b.{0,40}(?:tool|function|access|calendar|mail|email|task)"
    r"|i (?:do not|don't|can't|cannot|am unable to|have no way to) (?:have|access|use|check|read|see|manage|reach)\b.{0,40}"
    r"(?:tool|function|access|calendar|mail|email|task)"
    r"|i (?:do not|don't) have (?:a|an|the|any)\s+(?:\w+\s+)?(?:tool|function|access|ability)"
    r"|no (?:such )?(?:tool|function) (?:is |are )?(?:available|connected)"
    r"|tool (?:is |was )?not (?:available|found|connected)"
    # French (N2)
    r"|je (?:n'ai pas|ne dispose pas|ne peux pas|ne suis pas en mesure)\s+(?:d'|de |du |des |acc[eè]s|acc[eé]der|consulter|"
    r"v[eé]rifier|lire|voir|g[eé]rer|modifier|ajouter|envoyer|cr[eé]er|r[eé]gler|ex[eé]cuter|trouver|chercher)"
    r"(?:.{0,40}(?:outil|fonction|acc[eè]s|calendrier|agenda|mail|t[aâ]che))?"
    r"|(?:aucun|pas d')\s?outil|(?:outil|fonction)\w*.{0,60}(?:n'est|ne sont|pas) (?:disponible|connect|accessible|activ)"
    r"|malheureusement,? je (?:ne peux|n'ai|ne dispose)", re.I | re.S)


def says_no_tool(text: str) -> bool:
    """The answer states that a tool/ability is missing (the safety net's trigger)."""
    return bool(text and _NOTOOL.search(text))


def subs_of(avail: Dict[str, List[str]], raw: str) -> List[str]:
    """SPEC §745.8: the sub-packs of the connector `raw` names (its pack id, or its slug); [] when it is none."""
    r = (raw or "").strip().lower().replace(" ", "-")
    if not r or "." in r:
        return []
    return [pid for pid in avail if "." in pid and pid.split(".", 1)[0] in (r, "api-" + r, "mcp-" + r)]


def resolve_id(raw: str, avail: Dict[str, List[str]], profile: str = "chat") -> Optional[str]:
    """A pack id the model wrote, resolved: exact; a tool name of a pack; a pack id/tool prefix or substring;
    a word of the pack's triggers («calendar», «email», «tasks», «lights»). None = nothing close."""
    r = (raw or "").strip().lower().replace(" ", "-")
    if not r:
        return None
    if r in avail:
        return r
    for pid, ts in avail.items():
        if r in ts:
            return pid
    for pid, ts in avail.items():
        if "." in pid and any(sub_mod.short(t).lower().replace("-", "_") == r.replace("-", "_") for t in ts):
            return pid                      # SPEC §745.8: a tool's short name opens the theme that holds it
    if subs_of(avail, r):
        return None                         # SPEC §745.8: a connector with themes: the model must choose one
    tails = [pid for pid in avail if "." in pid and pid.rsplit(".", 1)[1] == r]
    if len(tails) == 1:
        return tails[0]                     # «recipes» for api-chef.recipes
    for pid in avail:
        if len(r) >= 3 and (pid.startswith(r) or r.startswith(pid) or r in pid or pid in r):
            return pid
    for pid in avail:
        sp = pack(pid, profile, avail)
        g = GENEROUS_WORDS.get(pid)
        for rx in (sp.words if sp is not None else None, g):
            if rx is not None and rx.search(r.replace("-", " ")):
                return pid
    return None


def surface(client: str, *, input_kind: str = "text", car: bool = False) -> str:
    """The pack profile of a turn's surface: `pill` (client `assist`, typed or
    spoken, and car mode on any client), `chat` (a typed turn of `chat`/`app`)
    or "" (no packs: ERI Chat's voice mode, the channels, the API)."""
    c = (client or "").strip().lower()
    if car or c in PILL_CLIENTS:
        return "pill"
    if input_kind != "voice" and c in CHAT_CLIENTS:
        return "chat"
    return ""


def mode_for(user_id: str, client: str, *, input_kind: str = "text", closed: bool = False,
             agent: Any = None, space: Any = None, consult: bool = False, car: bool = False) -> str:
    """`off`, `dispatch` or `native` for this turn: the flag (`TOOL_PACKS`,
    `TOOL_PACKS_USERS`, `TOOL_PACKS_MODE`), plain ERI only (agents keep their
    own tool lists) and a surface listed in `TOOL_PACKS_SURFACES` (default
    `chat`: the pill's profile is a separate switch, P3)."""
    from ..config import settings, tool_packs_mode
    m = tool_packs_mode(user_id)
    if m == "off" or closed or agent is not None or space is not None or consult:
        return "off"
    surf = surface(client, input_kind=input_kind, car=car)
    if not surf or surf not in settings().tool_packs_surfaces:
        return "off"
    return m


AGENT_PACKS_MIN_DEFAULT = 8


def agent_packs_min() -> int:
    """`AGENT_TOOL_PACKS_MIN` (default 8, SPEC §745): a connector with fewer tools than this stays declared."""
    try:
        return max(2, int(os.environ.get("AGENT_TOOL_PACKS_MIN", "") or AGENT_PACKS_MIN_DEFAULT))
    except ValueError:
        return AGENT_PACKS_MIN_DEFAULT


def agent_mode_for(user_id: str, client: str, *, input_kind: str = "text", closed: bool = False,
                   agent: Any = None, space: Any = None, consult: bool = False, car: bool = False) -> str:
    """SPEC §745: `dispatch` for the turn of a SCOPED agent (§692) when `AGENT_TOOL_PACKS=on` and the plain-ERI
    flag allows packs for this user and surface; otherwise `off` (the §692 block, byte for byte). Only the
    agent's big connector tools become packs (see `server_only`); its built-in tools stay declared."""
    if (os.environ.get("AGENT_TOOL_PACKS", "").strip().lower() not in ("1", "on", "true", "yes")
            or agent is None or not agent.scoped() or consult or closed or space is not None):
        return "off"
    from ..config import settings, tool_packs_mode
    if tool_packs_mode(user_id) != "dispatch":
        return "off"
    surf = surface(client, input_kind=input_kind, car=car)
    return "dispatch" if surf and surf in settings().tool_packs_surfaces else "off"


def server_only(avail: Dict[str, List[str]], minimum: int = 0) -> Dict[str, List[str]]:
    """The MCP/OpenAPI packs of `avail` (ids `mcp-…`/`api-…`) with at least `minimum` tools, in their order."""
    out = avail.like() if isinstance(avail, Avail) else Avail()
    out.update({pid: ts for pid, ts in avail.items()
                if pid.startswith(tuple(SERVER_PREFIX.values())) and len(ts) >= minimum})
    return out


def available(names: Iterable[str], servers: Sequence[ServerTool] = (),
              profile: str = "chat") -> Dict[str, List[str]]:
    """`{pack: [tools]}` among `names` (the built-in tools this profile may be
    offered, after `visible`/`enabled`) and `servers` (its MCP/OpenAPI tools,
    in their stable order); a pack with none of them is absent. Built-in
    packs first (table order), then one pack per server, by id."""
    have = set(names)
    out = Avail()
    table = _table(profile)
    for p in table.values():
        ts = [t for t in p.tools if t in have and t in REGISTRY]
        if ts:
            out[p.id] = ts
    by: Dict[str, List[ServerTool]] = {}
    for t in servers:
        pid = pack_id_of(t.name, profile)
        if pid is not None and pid not in table:
            by.setdefault(pid, []).append(t)
    for pid in sorted(by):
        for t in by[pid]:
            out.server_tools[t.name] = t
        out.server_packs[pid] = _server_pack(pid, by[pid])
        out[pid] = [t.name for t in by[pid]]
    return out


def split(avail: Dict[str, List[str]], agent: bool = False) -> Dict[str, List[str]]:
    """SPEC §745.8: the connector packs of `avail` that have themed groups (`subpacks.json`) become sub-packs
    `<connector>.<theme>` (a tool no group takes falls in `<connector>.other`), in the data's order, `other` last.
    Off (`AGENT_TOOL_SUBPACKS` for an agent turn, `TOOL_SUBPACKS` for plain ERI) or no data: `avail` as it is."""
    if not sub_mod.on(agent) or not avail:
        return avail
    out = avail.like() if isinstance(avail, Avail) else Avail()
    for pid, ts in avail.items():
        gs = sub_mod.groups(pid) if pid.startswith(tuple(SERVER_PREFIX.values())) else ()
        by: Dict[str, List[str]] = {g.id: [] for g in gs}
        by[sub_mod.OTHER] = []
        for n in ts:
            by[sub_mod.classify(pid, n)].append(n)
        if not gs or len(by[sub_mod.OTHER]) == len(ts):
            out[pid] = ts                   # no data, or none of the data fits: one pack, as in §745
            continue
        t0 = tool(ts[0], avail)
        label = (_server_label(t0) if t0 is not None else "") or pid
        idx = {g.id: g.index for g in gs}
        idx[sub_mod.OTHER] = sub_mod.OTHER_INDEX
        words = {g.id: g.words for g in gs}
        for gid in list(idx):
            if not by[gid]:
                continue
            sid = f"{pid}.{gid}"
            names = [sub_mod.short(n) for n in by[gid]]
            more = ", …" if len(names) > 4 else ""
            out.server_packs[sid] = Pack(sid, tuple(by[gid]),
                                      f"{sid} — «{label}»: {idx[gid]} ({', '.join(names[:4])}{more})",
                                      words=words.get(gid))
            out[sid] = by[gid]
    return out


def core(names: Sequence[str], avail: Dict[str, List[str]], mode: str) -> List[str]:
    """The declared built-in block: `names` without the pack tools, with
    `load_tools` (and `use_tool` in dispatch mode) right after the `CANONICAL`
    tools (before `consult_agent`, `artifact`… — P1's place). Order otherwise kept."""
    if not avail:
        return list(names)
    from ..tool_core import CANONICAL
    packed = {t for ts in avail.values() for t in ts}
    out = [n for n in names if n not in packed and n not in (LOAD, USE)]
    at = next((i for i, n in enumerate(out) if n not in CANONICAL), len(out))
    return out[:at] + ([LOAD, USE] if mode == "dispatch" else [LOAD]) + out[at:]


def index_block(avail: Dict[str, List[str]], mode: str, profile: str = "chat", agent: bool = False) -> str:
    """The system prompt's pack index: fixed per profile (the packs it can see)."""
    if not avail:
        return ""
    subs = any("." in pid for pid in avail)
    return "\n".join([INDEX_HEAD.get(mode, INDEX_HEAD["dispatch"])]
                     + ([AGENT_INDEX_NOTE_SUB if subs else AGENT_INDEX_NOTE] if agent else [])
                     + [f"- {pack(pid, profile, avail).index}" for pid in avail if pack(pid, profile, avail) is not None])


def _schema_line(name: str, avail: Optional[Dict[str, List[str]]] = None) -> str:
    t = tool(name, avail)
    key = (t.name, t.description, t.hint or "")
    hit = _LINES.get(key)
    if hit is not None and hit[0] == t.parameters:
        return hit[1]
    line = json.dumps({"name": t.name, "description": t.description, "parameters": t.parameters},
                      ensure_ascii=False)
    if len(_LINES) >= _LINES_MAX:
        _LINES.clear()
    _LINES[key] = (t.parameters, line)
    return line


def text(ids: Sequence[str], avail: Dict[str, List[str]]) -> str:
    """The pinned block / `load_tools` result for the packs `ids` (dispatch):
    one schema JSON line per tool, then the tools' usage hints. Built from the
    CURRENT registry: a replay after a restart shows the current schemas."""
    ids = [i for i in ids if i in avail]
    if not ids:
        return ""
    lines = [f"{HEAD}{', '.join(ids)}. Call these tools with use_tool(name, args), "
             "args as each schema says:"]
    hints: List[str] = []
    for pid in ids:
        for n in avail[pid]:
            if tool(n, avail) is None:
                continue
            lines.append(_schema_line(n, avail))
            h = (tool(n, avail).hint or "").strip()
            if h and h not in hints:
                hints.append(h)
    lines += hints
    if "code_mode" in ids:
        from . import code_mode          # SPEC §997: the stub module of THIS turn's read-only tools
        lines.append(code_mode.stubs_text(avail))
    return "\n".join(lines) + "]"


def native_text(ids: Sequence[str]) -> str:
    return f"{HEAD}{', '.join(ids)}. Their tools are now declared: call them directly.]"


def place(body: str, block: str, placement: str = "head") -> str:
    """The user message with the pinned block: FIRST (`head`, SPEC §180.5) or
    LAST (`tail`, the §180.15 experiment), one newline between."""
    if not block:
        return body
    if not body:
        return block
    return f"{body}\n{block}" if placement == "tail" else f"{block}\n{body}"


def _tail_block(c: str) -> Optional[re.Match]:
    """A pinned block that ENDS a user message (tail placement, SPEC §180.15)."""
    i = c.rfind("\n" + HEAD)
    if i < 0 or not c.endswith("]"):
        return None
    return _BLOCK.match(c, i + 1)


def in_window(messages: Iterable[Dict[str, Any]], tail: bool = False) -> set:
    """Packs whose text is in `messages` already: a `load_tools` result (it
    STARTS with the block), or a pinned block at the head of a user message
    (an old image's placeholder may precede it on its line). A block anywhere
    else does not count: a shortened tool result may keep only its head, and
    the person may type anything. `tail` (SPEC §180.15): a block that ends a
    user message counts too."""
    out: set = set()
    for m in messages or []:
        role = m.get("role")
        if role not in ("user", "tool"):
            continue
        c = m.get("content")
        if isinstance(c, list):
            c = " ".join(str(x.get("text") or "") for x in c if isinstance(x, dict))
        if tail and role == "user" and isinstance(c, str):
            hit = _tail_block(c)
            if hit:
                out.update(x.strip() for x in hit.group(1).split(",") if x.strip())
                continue
        i = c.find(HEAD) if isinstance(c, str) else -1
        if i < 0 or (i > 0 and (role == "tool" or i > 80 or "\n" in c[:i])):
            continue
        hit = _BLOCK.match(c, i)
        if hit and c.find("]", hit.end()) > 0:
            out.update(x.strip() for x in hit.group(1).split(",") if x.strip())
    return out


def schemas_for(ids: Sequence[str], avail: Dict[str, List[str]],
                declared: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """Native arm: the schemas of the packs' tools not declared yet."""
    seen = set(declared)
    out = []
    for pid in ids:
        for n in avail.get(pid) or []:
            if n not in seen and tool(n, avail) is not None:
                seen.add(n)
                out.append(tool(n, avail).schema())
    return out


@dataclass
class TurnPacks:
    """The packs of one turn: the mode, what this profile may load, what is
    loaded (`{id: router|replay|history|model}`, the turn's `timings.packs`)
    and the session they persist in."""
    mode: str
    avail: Dict[str, List[str]]
    loaded: Dict[str, str] = field(default_factory=dict)
    session: Any = None
    model_calls: int = 0            # SPEC §997: the model's own read-only tool calls this turn (the nudge)
    nudged: bool = False            # ... and whether the hint was already given
    errors: int = 0                 # use_tool calls refused by the validation
    autoloads: int = 0              # SPEC §745.8: use_tool calls that loaded their pack themselves
    new_native: List[str] = field(default_factory=list)
    profile: str = "chat"           # SPEC §180.7: `chat` or `pill`
    agent: bool = False             # SPEC §745: the packs of a scoped agent's turn

    def tools(self) -> set:
        return {t for ts in self.avail.values() for t in ts}

    @property
    def themed(self) -> bool:
        """SPEC §745.8: the connectors of this turn are split in themed sub-packs (`connector.theme`)."""
        return any("." in pid for pid in self.avail)

    def pack_of(self, name: str) -> Optional[str]:
        pid = pack_id_of(name, self.profile)
        if pid in self.avail and name in self.avail[pid]:
            return pid
        if pid and any("." in p for p in self.avail):           # SPEC §745.8: a sub-pack of its connector
            for p, ts in self.avail.items():
                if p.startswith(f"{pid}.") and name in ts:
                    return p
        return None

    def canonical(self, name: str) -> Tuple[Optional[str], str]:
        """SPEC §745.8: `(full tool name, "")` for a name of an offered pack tool, written in full or by its short
        name (`simula_micro_entreprise`), case and `-`/`_` insensitive, when one tool answers to it; else
        `(None, candidates hint)`. Only tools of this turn's packs: the agent's list is already applied."""
        if self.pack_of(name) is not None:
            return name, ""
        key = re.sub(r"[-\s]+", "_", name.strip().lower())
        hits = [t for t in sorted(self.tools())
                if re.sub(r"[-\s]+", "_", t.lower()) == key or re.sub(r"[-\s]+", "_", sub_mod.short(t).lower()) == key]
        if len(hits) == 1:
            return hits[0], ""
        if hits:
            return None, "Which one: " + ", ".join(hits) + "."
        import difflib
        near = difflib.get_close_matches(key, [sub_mod.short(t).lower() for t in self.tools()], n=2, cutoff=0.8)
        full = [t for t in sorted(self.tools()) if sub_mod.short(t).lower() in near]
        return None, ("Did you mean " + " or ".join(full) + "?") if full else ""

    def load(self, pid: str, source: str) -> bool:
        """Marks `pid` loaded; True when it was not before (in this turn)."""
        if pid not in self.avail or pid in self.loaded:
            return False
        self.loaded[pid] = source
        stored = getattr(self.session, "packs", None)
        if isinstance(stored, dict):
            stored.setdefault(pid, source)
        if self.mode == "native":
            self.new_native.append(pid)
        return True

    def take_native(self) -> List[str]:
        out, self.new_native = self.new_native, []
        return out

    # ── use_tool ────────────────────────────────────────────────────────────

    def resolve(self, args: Dict[str, Any]) -> Tuple[str, Dict[str, Any], str]:
        """`(inner name, inner args, error)` of a `use_tool` call; error "" =
        valid (args coerced as the XML parser would). Errors are short,
        corrective and in English (SPEC §180.5)."""
        from . import argcheck
        name = args.get("name")
        inner = args.get("args", {})
        if isinstance(inner, str):
            try:
                inner = json.loads(inner) if inner.strip() else {}
            except ValueError:
                inner = None
        if inner is None:
            inner = {}
        if not isinstance(name, str) or not name.strip() or not isinstance(inner, dict):
            return "", {}, ('use_tool: "name" (a tool of a loaded pack) and "args" (a JSON object) '
                            "are required. " + self._listing())
        name = name.strip()
        if name in (LOAD, USE):
            # the benchmark's loop: use_tool(name="load_tools") over and over, the pack never loaded
            return name, {}, (f"use_tool: {name} is a tool, call it directly; use_tool is only for tools already "
                              "listed in a loaded pack. " + self._listing())
        if self.pack_of(name) is None:
            full, hint = self.canonical(name) if self.themed else (None, "")    # SPEC §745.8: the short name is an alias
            if full is None:
                return name, {}, f'use_tool: unknown tool "{name}". ' + (hint + " " if hint else "") + self._listing()
            name = full
        schema = tool(name, self.avail).parameters
        errs = argcheck.errors(schema, inner)
        if errs:
            return name, inner, (f"use_tool: {name}: {'; '.join(errs)}. Parameters: "
                                 f"{params_line(schema)}. Call use_tool again with corrected args.")
        return name, argcheck.coerce(schema, inner), ""

    def _listing(self) -> str:
        loaded = [t for pid in self.avail if pid in self.loaded for t in self.avail[pid]]
        other = [pid for pid in self.avail if pid not in self.loaded]
        out = f"Tools of the loaded packs: {', '.join(loaded) or 'none'}."
        if other:
            out += f" Other packs (load_tools first): {', '.join(other)}."
        return out


def params_line(schema: Dict[str, Any]) -> str:
    props = (schema or {}).get("properties") or {}
    req = set((schema or {}).get("required") or [])
    out = []
    for k, v in props.items():
        typ = v.get("type")
        typ = "|".join(typ) if isinstance(typ, list) else (typ or "any")
        bits = [typ] + (["required"] if k in req else [])
        enum = v.get("enum")
        if isinstance(enum, list) and len(enum) <= 8:
            bits.append("one of " + "|".join(map(str, enum)))
        out.append(f"{k} ({', '.join(bits)})")
    return ", ".join(out) or "none"


# ── the two declared tools ───────────────────────────────────────────────────

def _ids(args: Dict[str, Any]) -> List[str]:
    raw = args.get("packs", args.get("pack"))
    if isinstance(raw, str):
        raw = re.split(r"[,\s]+", raw)
    return [str(x).strip().lower() for x in (raw or []) if str(x).strip()]


async def _load(ctx: ToolContext, args: Dict[str, Any]) -> str:
    pk: Optional[TurnPacks] = getattr(ctx, "packs", None)
    if pk is None:
        return "load_tools: no tool packs in this conversation; use the declared tools."
    ids = list(dict.fromkeys(resolve_id(i, pk.avail, pk.profile) or i for i in _ids(args)))     # SPEC §751
    themed = [i for i in ids if i not in pk.avail and subs_of(pk.avail, i)]    # SPEC §745.8
    ids = [i for i in ids if i not in themed]
    new = [i for i in ids if i in pk.avail and pk.load(i, "model")]
    for i in new:
        _voice.live_pack(ctx, i, True, "model")             # SPEC §221
    already = [i for i in ids if i in pk.avail and i not in new]
    unknown = [i for i in ids if i not in pk.avail]
    parts: List[str] = []
    if new:
        parts.append(text(new, pk.avail) if pk.mode == "dispatch" else native_text(new))
    if already:
        parts.append(f"Already loaded: {', '.join(already)}. Call its tools with "
                     + ("use_tool." if pk.mode == "dispatch" else "their names."))
    for i in themed:
        parts.append(f"{i} is split into themes: load the one the request needs (several at once is fine).\n"
                     + "\n".join(f"- {pack(p, pk.profile, pk.avail).index}" for p in subs_of(pk.avail, i)
                                  if pack(p, pk.profile, pk.avail) is not None))
    if (unknown or not ids) and not themed:
        parts.append((f"Unknown pack: {', '.join(unknown)}. " if unknown else "No pack named. ")
                     + index_block(pk.avail, pk.mode, pk.profile, pk.agent))
    return "\n".join(parts)


async def _use(ctx: ToolContext, args: Dict[str, Any]) -> str:
    # The orchestrator dispatches use_tool itself (`_exec_tool`); this runs only
    # where no pack is active (e.g. a replayed call with TOOL_PACKS=off).
    return "use_tool: no tool packs in this conversation; call the declared tools directly."


register(ServerTool(
    LOAD,
    "Load tool packs (ids from the «Tool packs» list of the system prompt) so their tools can be "
    "used in this conversation. Load the pack before saying a tool is missing.",
    {"type": "object", "properties": {
        "packs": {"type": "array", "items": {"type": "string"}, "description": "pack ids, e.g. [\"places\"]"}},
     "required": ["packs"]},
    _load, timeout_s=5, source="packs", max_chars=LOAD_MAX_CHARS, idempotency="natural"))

register(ServerTool(
    USE,
    "Call a tool of a loaded tool pack: name = the tool, args = its arguments as its schema says.",
    {"type": "object", "properties": {
        "name": {"type": "string", "description": "a tool of a loaded pack"},
        "args": {"type": "object", "description": "the tool's arguments"}},
     "required": ["name"]},
    _use, timeout_s=5, source="packs", idempotency="none"))
