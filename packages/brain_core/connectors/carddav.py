# SPDX-License-Identifier: AGPL-3.0-only
"""Address book (CardDAV) — one person's contacts, synchronised with Monica.

Not a document source: nothing is ingested from here. The person's address book
(Nextcloud, Radicale, Baikal, SOGo, iCloud, Fastmail, any CardDAV server) is kept in sync
with THEIR Monica account by `vdirsyncer` (SPEC §784.2c): one pair per person, rendered
from the connections saved here, not from the server's environment. Monica stays the only
CRM (relationships, notes, reminders, birthdays); CardDAV is the generic way contacts get
in and out of it.

The address is whatever the person has: the server (`https://dav.example.org`) or the
address book itself. ERI finds the rest with RFC 6764 discovery (`brain_core.dav`).
"""

import asyncio

from .. import dav
from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field

MASTERS = ("address_book", "monica")


class CardDAV(Connector):
    key = "carddav"
    label = "Rubrica (CardDAV)"
    icon = "☎"
    category = "contatti"
    scope = SCOPE_PER_USER
    summary = ("La tua rubrica su un server CardDAV (Nextcloud, Radicale, Baikal, SOGo, iCloud…), "
               "tenuta allineata al tuo Monica.")
    docs = "https://datatracker.ietf.org/doc/html/rfc6352"
    unlocks = "Contacts: your address book and Monica stay in step, in People and in chat."
    order = 11
    testable = True
    consumers = ["mem0-api", "vdirsyncer"]

    fields = [
        field("url", "Indirizzo CardDAV", "url", required=True, placeholder="https://dav.example.org",
              help="Il server o la rubrica stessa: ERI trova il resto."),
        field("user", "Utente", "text", required=True),
        field("password", "Password (or app password)", "secret", required=True),
        field("addressbook", "Address book", "text", placeholder="contacts",
              help="Only if the server has more than one: its name or the last part of its address."),
        field("master", "Which side wins on a conflict", "text", default="address_book",
              placeholder="address_book",
              help="address_book (default: the address book is the original, Monica enriches it) "
                   "or monica."),
        field("flavor", "Server type", "text", placeholder="",
              help="Empty = automatic discovery. \"nextcloud\" falls back to the Nextcloud path "
                   "when the server does not answer discovery."),
    ]

    def problems(self, cfg: dict) -> list:
        out = []
        m = str((cfg or {}).get("master") or "").strip().lower()
        if m and m not in MASTERS:
            out.append("Chi vince: address_book oppure monica")
        f = str((cfg or {}).get("flavor") or "").strip().lower()
        if f and f not in ("nextcloud", "generic"):
            out.append("Tipo di server: vuoto, nextcloud o generic")
        return out

    async def check(self, cfg: dict):
        """Run discovery with the saved credentials: the same code the sync uses.
        Outcome and a short hint only; never server text, never the address."""
        url, user, pwd = (cfg.get("url") or ""), (cfg.get("user") or ""), (cfg.get("password") or "")
        if not (url.strip() and user.strip() and pwd):
            return {"ok": False, "reason": "incomplete"}
        try:
            found = await asyncio.to_thread(dav.discover, "carddav", url, user, pwd)
            _url, _name = dav.pick_collection(found, str(cfg.get("addressbook") or ""))
        except dav.DavError as e:
            return {"ok": False, "reason": dav.reason_code(e), "hint": dav.reason_code(e)}
        return {"ok": True, "reason": "ok", "via": found.via, "count": len(found.collections)}

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("carddav: nessun ingestore, solo la sincronizzazione con Monica")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("carddav: nessun ingestore, solo la sincronizzazione con Monica")
