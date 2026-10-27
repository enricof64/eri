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
import ipaddress
import os
import re
import socket

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field

# Provider presets: an address on one of these domains needs nothing but the
# app password. Hosts/ports typed by the person always win.
PRESETS = {
    "gmail": {"domains": ("gmail.com", "googlemail.com"),
              "imap_host": "imap.gmail.com", "imap_port": 993,
              "smtp_host": "smtp.gmail.com", "smtp_port": 465,
              "sent_folder": "[Gmail]/Sent Mail", "drafts_folder": "[Gmail]/Drafts"},
    "icloud": {"domains": ("icloud.com", "me.com", "mac.com"),
               "imap_host": "imap.mail.me.com", "imap_port": 993,
               "smtp_host": "smtp.mail.me.com", "smtp_port": 587,
               "sent_folder": "Sent Messages", "drafts_folder": "Drafts"},
    "yahoo": {"domains": ("yahoo.com", "yahoo.it", "ymail.com"),
              "imap_host": "imap.mail.yahoo.com", "imap_port": 993,
              "smtp_host": "smtp.mail.yahoo.com", "smtp_port": 465,
              "sent_folder": "Sent", "drafts_folder": "Draft"},
    "fastmail": {"domains": ("fastmail.com", "fastmail.fm"),
                 "imap_host": "imap.fastmail.com", "imap_port": 993,
                 "smtp_host": "smtp.fastmail.com", "smtp_port": 465,
                 "sent_folder": "Sent", "drafts_folder": "Drafts"},
}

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


def preset_for(address: str):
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
        for k, kind in (("imap_port", "imap"), ("smtp_port", "smtp")):
            v = cfg.get(k)
            if v in ("", None):
                continue
            if _int(v, -1) not in allowed_ports(kind):
                ports = ", ".join(str(p) for p in sorted(allowed_ports(kind)))
                out.append(f"{k}: porta non ammessa (ammesse: {ports})")
        lab = str(cfg.get("label") or "")
        if len(lab) > 40 or any(c in lab for c in "\r\n\t"):
            out.append("Nome della casella: massimo 40 caratteri, una riga")
        return out

    def resolve(self, cfg: dict) -> dict:
        """Complete configuration for a mail client (brain-assist, an agent)."""
        cfg = dict(cfg or {})
        address = str(cfg.get("address") or "").strip()
        provider, p = preset_for(address)
        imap_port = _int(cfg.get("imap_port"), p.get("imap_port", 993))
        smtp_port = _int(cfg.get("smtp_port"), p.get("smtp_port", 465))
        return {
            "label": str(cfg.get("label") or "").strip(),
            "address": address,
            "login": str(cfg.get("login") or "").strip() or address,
            "password": str(cfg.get("password") or ""),
            "display_name": str(cfg.get("display_name") or "").strip(),
            "provider": provider,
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
        """Log in to IMAP and SMTP with the saved credentials, then log out.
        Nothing is read, nothing is sent. Only the outcome comes back."""
        r = self.resolve(cfg)
        if not r["address"] or not r["password"]:
            return {"ok": False, "reason": "incomplete"}
        if not r["imap_host"] or not r["smtp_host"]:
            return {"ok": False, "reason": "incomplete", "missing": "host"}
        if self.problems({k: r[k] for k in ("imap_host", "smtp_host", "imap_port", "smtp_port")}):
            return {"ok": False, "reason": "bad_config"}
        imap, smtp = await asyncio.gather(
            asyncio.to_thread(_try_imap, r), asyncio.to_thread(_try_smtp, r))
        ok = imap == "ok" and smtp == "ok"
        reason = "ok" if ok else ("rejected" if "rejected" in (imap, smtp)
                                  else "blocked" if "blocked" in (imap, smtp) else "unreachable")
        return {"ok": ok, "reason": reason, "imap": imap, "smtp": smtp}

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("email: nessun ingestore, solo credenziali per gli strumenti")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("email: nessun ingestore, solo credenziali per gli strumenti")


# ── prova di collegamento (sincrona, in un thread) ──────────────────────────

def _host_ok(host: str, port: int) -> bool:
    """No loopback / link-local / unspecified targets: the test runs inside
    the server's network and must not become a way to poke at it."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return True        # unresolvable: the connection attempt says so
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
            return False
    return True


def _try_imap(r: dict) -> str:
    import imaplib
    import ssl
    host, port = r["imap_host"], int(r["imap_port"])
    if not _host_ok(host, port):
        return "blocked"
    ctx = ssl.create_default_context()
    try:
        if r["imap_security"] == "starttls":
            c = imaplib.IMAP4(host, port, timeout=CHECK_TIMEOUT_S)
            c.starttls(ssl_context=ctx)
        else:
            c = imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=CHECK_TIMEOUT_S)
    except (OSError, imaplib.IMAP4.error):
        return "unreachable"
    try:
        c.login(r["login"], r["password"])
    except imaplib.IMAP4.error:
        return "rejected"
    except OSError:
        return "unreachable"
    finally:
        try:
            c.logout()
        except Exception:  # noqa: BLE001
            pass
    return "ok"


def _try_smtp(r: dict) -> str:
    import smtplib
    import ssl
    host, port = r["smtp_host"], int(r["smtp_port"])
    if not _host_ok(host, port):
        return "blocked"
    ctx = ssl.create_default_context()
    try:
        if r["smtp_security"] == "starttls":
            c = smtplib.SMTP(host, port, timeout=CHECK_TIMEOUT_S)
            c.ehlo()
            c.starttls(context=ctx)
            c.ehlo()
        else:
            c = smtplib.SMTP_SSL(host, port, context=ctx, timeout=CHECK_TIMEOUT_S)
    except (OSError, smtplib.SMTPException):
        return "unreachable"
    try:
        c.login(r["login"], r["password"])
    except smtplib.SMTPAuthenticationError:
        return "rejected"
    except (OSError, smtplib.SMTPException):
        return "unreachable"
    finally:
        try:
            c.quit()
        except Exception:  # noqa: BLE001
            pass
    return "ok"
