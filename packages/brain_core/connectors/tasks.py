# SPDX-License-Identifier: MPL-2.0
"""Tasks — where a person's to-dos live, for ERI Task and ERI's task tools.

Not a document source: nothing is ingested. brain-assist reads it to pick the
person's task store (SPEC §36.1, docs/adr/0001-eri-task-backbone.md):

- CalDAV (default): VTODO in the person's calendars. The URL/user/password
  here are optional — empty = the person's `caldav` connector, else their
  `nextcloud` connector (one app password, as for the calendar).
- Vikunja (optional integration, for whoever already uses it): `backend =
  vikunja` + the URL of THEIR Vikunja and their own API token.

No `env` fallback on purpose: each person links their own store. (The
install's single Vikunja account, eri-brain-api's `VIKUNJA_TOKEN`, is gone since
2026-10-13: every consumer — ERI, the dashboard, `/v1/today`, the MCP task
tools — reads the CALLER's store, SPEC §36.11.)
"""

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Tasks(Connector):
    key = "tasks"
    label = "Attività (ERI Task)"
    icon = "✓"
    category = "eventi"
    scope = SCOPE_PER_USER
    summary = ("Dove stanno i tuoi task: CalDAV sul tuo Nextcloud (predefinito, funziona anche "
               "con DAVx5/Tasks.org e Promemoria di Apple) oppure, se lo usi già, il tuo Vikunja.")
    docs = "https://docs.nextcloud.com/server/latest/user_manual/en/groupware/sync_android.html"
    unlocks = "Tasks and reminders: ERI Task, the task tools in chat and the morning brief."
    order = 300

    fields = [
        field("backend", "Archivio", "text", placeholder="caldav",
              help="caldav (predefinito), internal (l'archivio di ERI, senza nessun server) oppure vikunja "
                   "per usare il tuo Vikunja. Vuoto = CalDAV con le credenziali del calendario o di Nextcloud."),
        field("url", "URL CalDAV", "url",
              help="Vuoto = le credenziali del calendario o di Nextcloud."),
        field("user", "Utente CalDAV", "text"),
        field("password", "Password app CalDAV", "secret"),
        field("flavor", "Server type", "text", placeholder="",
              help="Empty = automatic (Nextcloud layout when the address says so). \"nextcloud\" turns on "
                   "shared lists and who-changed-it; \"generic\" is any other CalDAV server (Radicale, "
                   "Baikal, SOGo, Stalwart, iCloud): lists stay personal, nothing Nextcloud-only is tried."),
        field("default_list", "Lista predefinita", "text", placeholder="Inbox",
              help="Dove finiscono i task senza lista (nome della lista)."),
        field("vikunja_url", "URL Vikunja", "url", placeholder="https://vikunja.example.org",
              help="Solo con Archivio = vikunja: l'indirizzo del TUO Vikunja."),
        field("vikunja_token", "Token API Vikunja", "secret",
              help="Solo con Archivio = vikunja. Vikunja → Impostazioni → Token API "
                   "(permessi task, progetti, etichette)."),
    ]
    consumers = ["brain-assist"]

    def problems(self, cfg: dict) -> list:
        out = []
        b = str((cfg or {}).get("backend") or "").strip().lower()
        if b and b not in ("caldav", "vikunja", "internal"):
            out.append("Archivio: caldav, vikunja oppure internal")
        f = str((cfg or {}).get("flavor") or "").strip().lower()
        if f and f not in ("auto", "nextcloud", "generic"):
            out.append("Tipo di server: vuoto, nextcloud o generic")
        return out

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("tasks: nessun ingestore, solo la scelta dell'archivio dei task")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("tasks: nessun ingestore, solo la scelta dell'archivio dei task")
