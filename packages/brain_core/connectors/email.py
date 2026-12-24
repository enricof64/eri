# SPDX-License-Identifier: MPL-2.0
"""E-mail — one person, any number of mailboxes (IMAP + SMTP).

Not a document source: nothing is ingested. Each person links their own
mailboxes in Settings → Connected modules (`personale`, `lavoro`…); brain-assist
reads, triages and — only after the person's explicit confirmation — sends from
THE CALLER's mailboxes, and hands them to tool servers that declare the `email`
connector (SPEC §32, e.g. a mail-organising agent). Nobody's mailbox is ever
reachable from another person's conversation.

Authentication: password over TLS (for Gmail, iCloud, Yahoo… an *app password*;
the account password does not work and should never be used). OAuth is not
supported yet. Plain-text connections are never used: ports 993/465 mean
implicit TLS, 143/587 STARTTLS (required, not opportunistic).
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import os
import re

from .. import mail_auth, mail_check, mail_providers
from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field

# Provider presets come from the ONE catalog (brain_core/mail_providers.py). An
# address on a known domain needs nothing but the app password; hosts/ports
# typed by the person always win; an explicit `provider` beats the domain.
def _presets():
    out = {}
    for p in mail_providers.PROVIDERS:
        if p["id"] == "generic" or not p["available"] or not p["imap"]["host"]:
            continue
        out[p["id"]] = {"domains": tuple(p["domains"]),
                        "imap_host": p["imap"]["host"], "imap_port": p["imap"]["port"],
                        "smtp_host": p["smtp"]["host"], "smtp_port": p["smtp"]["port"],
                        "sent_folder": p["sent_folder"], "drafts_folder": p["drafts_folder"],
                        "available": p["available"]}
    return out


PRESETS = _presets()

# Connection tests run here, not in the loop's shared default executor: a handful
# of slow mail servers must not starve every other thread job of the service.
_EXEC = ThreadPoolExecutor(max_workers=4, thread_name_prefix="mail-check")

IMAP_PORTS = {993, 143}
SMTP_PORTS = {465, 587}
STARTTLS_PORTS = {143, 587}
_ADDR = re.compile(r"^[A-Za-z0-9._%+\-']+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.\-]{0,251}[A-Za-z0-9])?$")
CHECK_TIMEOUT_S = 10.0


def _extra_ports(var: str) -> set:
    out = set()
    for p in (os.getenv(var) or "").split(","):
        if p.strip().isdigit():
            out.add(int(p.strip()))
    return out


def allowed_ports(kind: str) -> set:
    """Ports a mailbox may use. Fixed lists (so the test button cannot be used
    to scan arbitrary services) plus `MAIL_EXTRA_IMAP_PORTS`/`_SMTP_PORTS`."""
    if kind == "imap":
        return IMAP_PORTS | _extra_ports("MAIL_EXTRA_IMAP_PORTS")
    return SMTP_PORTS | _extra_ports("MAIL_EXTRA_SMTP_PORTS")


def preset_for(address: str, provider: str = ""):
    if provider and provider in PRESETS:
        return provider, PRESETS[provider]
    dom = (address or "").rpartition("@")[2].strip().lower()
    for name, p in PRESETS.items():
        if dom in p["domains"]:
            return name, p
    return "", {}


def _bool(v) -> bool:
    return str(v).strip().lower() in ("1", "true", "si", "sì", "yes", "on")


def _int(v, default: int) -> int:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


class Email(Connector):
    key = "email"
    label = "Email"
    icon = "📧"
    category = "posta"
    scope = SCOPE_PER_USER
    summary = ("Le tue caselle di posta (IMAP/SMTP), quante vuoi: ERI le legge e le smista "
               "senza segnare nulla come letto, e invia solo dopo una tua conferma esplicita.")
    docs = "https://support.google.com/accounts/answer/185833"
    unlocks = "ERI reads and sorts your mail and answers questions about it."
    order = 175
    multi = True
    max_instances = 10
    exclusive = ("default",)
    provided_by = "brain-assist"

    fields = [
        field("label", "Nome della casella", placeholder="personale",
              help="Come la chiami parlando con ERI (personale, lavoro…)."),
        field("address", "Indirizzo", required=True, placeholder="nome@example.com"),
        field("password", "Password per le app", "secret", required=True,
              help="Gmail/iCloud/Yahoo: una password per le app (richiede la verifica in due "
                   "passaggi), mai la password dell'account."),
        field("provider", "Provider", help="gmail, icloud, yahoo, fastmail, generic (lo imposta la procedura guidata)."),
        field("auth", "Metodo di accesso", default="app_password",
              help="app_password (oggi). oauth2 è previsto ma non ancora disponibile."),
        field("login", "Utente IMAP/SMTP",
              help="Lascia vuoto se coincide con l'indirizzo."),
        field("display_name", "Nome del mittente", placeholder="Mario Rossi"),
        field("imap_host", "Server IMAP", placeholder="imap.example.com",
              help="Vuoto per Gmail, iCloud, Yahoo e Fastmail (impostazioni note)."),
        field("imap_port", "Porta IMAP", "int", placeholder="993"),
        field("smtp_host", "Server SMTP", placeholder="smtp.example.com"),
        field("smtp_port", "Porta SMTP", "int", placeholder="465"),
        field("sent_folder", "Cartella «Inviati»",
              help="Vuoto = quella del provider (Gmail in inglese: [Gmail]/Sent Mail; "
                   "in italiano: [Gmail]/Posta inviata)."),
        field("default", "Mittente predefinito", "bool",
              help="La casella da cui ERI propone di inviare quando non dici quale."),
    ]
    consumers = ["brain-assist"]

    def problems(self, cfg: dict) -> list:
        out = []
        a = str(cfg.get("address") or "").strip()
        if a and (not _ADDR.match(a) or len(a) > 254):
            out.append("Indirizzo: non è un indirizzo email valido")
        for k in ("imap_host", "smtp_host"):
            h = str(cfg.get(k) or "").strip()
            if h and not _HOST.match(h):
                out.append(f"{k}: nome host non valido")
            elif h and mail_check.host_refused(h, 993 if k == "imap_host" else 465):
                out.append(f"{k}: nome host non ammesso")      # one text for every refusal: it says nothing about the network
        for k, kind in (("imap_port", "imap"), ("smtp_port", "smtp")):
            v = cfg.get(k)
            if v in ("", None):
                continue
            if _int(v, -1) not in allowed_ports(kind):
                ports = ", ".join(str(p) for p in sorted(allowed_ports(kind)))
                out.append(f"{k}: porta non ammessa (ammesse: {ports})")
        prov = str(cfg.get("provider") or "").strip().lower()
        if prov and (prov not in mail_providers.BY_ID or not mail_providers.BY_ID[prov]["available"]):
            out.append("provider: non disponibile")
        auth = str(cfg.get("auth") or "").strip().lower()
        if auth and auth not in mail_auth.IMPLEMENTED:
            out.append("auth: metodo non disponibile")
        lab = str(cfg.get("label") or "")
        if len(lab) > 40 or any(c in lab for c in "\r\n\t"):
            out.append("Nome della casella: massimo 40 caratteri, una riga")
        return out

    def resolve(self, cfg: dict) -> dict:
        """Complete configuration for a mail client (brain-assist, an agent)."""
        cfg = dict(cfg or {})
        address = str(cfg.get("address") or "").strip()
        provider, p = preset_for(address, str(cfg.get("provider") or "").strip().lower())
        imap_port = _int(cfg.get("imap_port"), p.get("imap_port", 993))
        smtp_port = _int(cfg.get("smtp_port"), p.get("smtp_port", 465))
        return {
            "label": str(cfg.get("label") or "").strip(),
            "address": address,
            "login": str(cfg.get("login") or "").strip() or address,
            "password": str(cfg.get("password") or ""),
            "display_name": str(cfg.get("display_name") or "").strip(),
            "provider": provider or str(cfg.get("provider") or "").strip().lower(),
            "auth": str(cfg.get("auth") or "").strip().lower() or mail_auth.DEFAULT_METHOD,
            "imap_host": str(cfg.get("imap_host") or "").strip() or p.get("imap_host", ""),
            "imap_port": imap_port,
            "imap_security": "starttls" if imap_port in STARTTLS_PORTS else "tls",
            "smtp_host": str(cfg.get("smtp_host") or "").strip() or p.get("smtp_host", ""),
            "smtp_port": smtp_port,
            "smtp_security": "starttls" if smtp_port in STARTTLS_PORTS else "tls",
            "sent_folder": str(cfg.get("sent_folder") or "").strip() or p.get("sent_folder", "Sent"),
            "drafts_folder": p.get("drafts_folder", "Drafts"),
            "default": _bool(cfg.get("default", "")),
        }

    async def check(self, cfg: dict):
        """Log in to IMAP and SMTP with the credentials, then log out. Nothing
        is read, nothing is sent; only short codes come back (mail_check.py)."""
        r = self.resolve(cfg)
        return await asyncio.get_running_loop().run_in_executor(_EXEC, mail_check.run, r)

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("email: nessun ingestore, solo credenziali per gli strumenti")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("email: nessun ingestore, solo credenziali per gli strumenti")
