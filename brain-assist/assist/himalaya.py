"""Posta via la CLI `himalaya` (P9 «posta», decisione del proprietario del 06/10).

Perche' himalaya e non IMAP a mano: e' quello che usava Hermes, la config e'
UN file TOML con un blocco per casella (`[accounts.<nome>]`), quindi le
caselle si aggiungono una alla volta senza toccare il codice.

Regole di sicurezza (valgono per TUTTO cio' che passa da qui):
- **mai segnare come letto**: la lettura usa SEMPRE `message read --preview`
  (`peek_messages`, cioe' `BODY.PEEK` in IMAP); `envelope list` non tocca i
  flag. Nessun comando `flag`, `move`, `delete`, `copy`, `template` passa da
  questo modulo: `_check_argv` li rifiuta prima di lanciare il processo.
- **mai `shell=True`**: argv esplicito, testo dell'utente solo come argomento
  validato (niente virgolette, barre rovesciate o caratteri di controllo).
- l'invio passa SOLO da `send_raw()`, che pretende un motivo dichiarato
  (`confirmed_by_user` oppure la casella della risposta automatica): le
  regole su chi puo' inviare stanno negli strumenti e nel job, qui c'e' la
  seconda serratura.
- i segreti non passano mai da qui: li legge himalaya dalla sua config
  (`backend.auth.cmd`/`raw`); al processo figlio si passano solo PATH, HOME,
  lingua e le variabili `MAIL_*` (per `auth.cmd = "printenv MAIL_PW_…"`).
- stderr di himalaya non finisce mai intero nei log o nelle risposte: solo
  una riga ripulita e troncata.

Configurazione:
- `MAIL_HIMALAYA_CONFIG` (default `/config/himalaya/config.toml`, montato ro);
- `HIMALAYA_BIN` (default `himalaya` nel PATH dell'immagine);
- `MAIL_ACCOUNTS_ENABLED` (es. `eri,example`): caselle accese; vuota = tutte
  quelle della config. Serve ad accenderle una per volta;
- `MAIL_AUTOREPLY_ACCOUNT` (nessun default, es. `eri`): la casella di ERI.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import time
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any, Dict, List, Optional, Sequence, Union

log = logging.getLogger("brain-assist.himalaya")

DEFAULT_CONFIG = "/config/himalaya/config.toml"
TIMEOUT_S = 25.0
MAX_OUT = 2_000_000          # byte letti da stdout: una mail enorme non riempie la RAM

# Sottocomandi ammessi. Tutto il resto (flag, move, delete, copy, template,
# attachment, account configure…) e' rifiutato prima di lanciare il processo.
_ALLOWED = {("envelope", "list"), ("message", "read"), ("message", "send"), ("message", "save"),
            ("folder", "list")}
_SAFE_TOKEN = re.compile(r"^[\w.@+\-/ \[\]]{1,200}$", re.UNICODE)
HEADERS = ["From", "To", "Cc", "Reply-To", "Subject", "Date", "Message-ID", "In-Reply-To",
           "References", "List-Id", "List-Unsubscribe", "Precedence", "Auto-Submitted",
           "X-Auto-Response-Suppress", "Return-Path", "Authentication-Results",
           "X-Spam-Flag", "X-Spam-Status", "Content-Type"]


class MailError(Exception):
    """Errore di himalaya o della configurazione: `str(e)` e' gia' ripulito."""


@dataclass
class Account:
    name: str
    email: str = ""
    default: bool = False
    # Da dove viene la casella: `legacy` = config TOML dell'impianto
    # (MAIL_HIMALAYA_CONFIG, solo dell'utente primario); `connector` = una
    # casella che la persona ha collegato (Impostazioni → Moduli collegati,
    # SPEC §32.4), con una config generata da assist/mailboxes.py.
    source: str = "legacy"
    label: str = ""
    owner: str = ""
    # Config himalaya di QUESTA casella ("" = quella dell'impianto) e variabili
    # da passare al processo (la password, letta con `auth.cmd = printenv`).
    config: str = ""
    env: Dict[str, str] = field(default_factory=dict, repr=False)


@dataclass
class Envelope:
    id: str
    subject: str = ""
    from_name: str = ""
    from_addr: str = ""
    date: str = ""
    flags: List[str] = field(default_factory=list)
    has_attachment: bool = False

    @property
    def seen(self) -> bool:
        return "seen" in self.flags

    def sender(self) -> str:
        if self.from_name and self.from_addr:
            return f"{self.from_name} <{self.from_addr}>"
        return self.from_addr or self.from_name


@dataclass
class Message:
    headers: Dict[str, str]
    body: str
    attachments: List[str]


# ── configurazione ──────────────────────────────────────────────────────────

def config_path() -> str:
    return os.getenv("MAIL_HIMALAYA_CONFIG", "").strip() or DEFAULT_CONFIG


def binary() -> Optional[str]:
    b = os.getenv("HIMALAYA_BIN", "").strip() or "himalaya"
    return b if os.path.sep in b and os.access(b, os.X_OK) else shutil.which(b)


def configured() -> bool:
    """Config dell'impianto leggibile + binario (caselle `legacy`, job
    mail-autoreply). Senza, il job risponde `error: mail non configurata`."""
    return os.path.isfile(config_path()) and binary() is not None


def available() -> bool:
    """Il binario c'e': gli strumenti di posta si registrano anche senza la
    config dell'impianto, perche' ognuno puo' collegare le proprie caselle."""
    return binary() is not None


def autoreply_account() -> str:
    """Nome (nella config himalaya dell'impianto) della casella dell'assistente.

    Nessun default cablato: vuoto = nessuna casella dell'assistente, quindi
    nessun invio senza conferma e il job mail-autoreply risponde «casella non
    configurata». Un impianto che la usa imposta `MAIL_AUTOREPLY_ACCOUNT`."""
    return os.getenv("MAIL_AUTOREPLY_ACCOUNT", "").strip().lower()


def autoreply_direct_send() -> bool:
    """Opt-in (default OFF): `mail_send` from the assistant's own mailbox sends
    on the user's explicit order without the draft + confirmation step. Off,
    that mailbox goes through the draft like every other (harness review
    2026-10-13 §4.2). The `mail-autoreply` job does not depend on it: it has its
    own switch (`MAIL_AUTOREPLY_MODE=live`) and its own limits."""
    return os.getenv("MAIL_AUTOREPLY_DIRECT_SEND", "").strip().lower() in ("1", "true", "yes", "on")


def is_autoreply(acc: Account) -> bool:
    """La casella dell'assistente (invio senza conferma): SOLO dalla config
    dell'impianto. Una casella collegata da una persona con lo stesso nome non
    eredita mai l'eccezione."""
    name = autoreply_account()
    return bool(name) and acc.source == "legacy" and acc.name.lower() == name


def accounts() -> List[Account]:
    """Caselle dalla config TOML (solo nome, indirizzo, default: i segreti si
    leggono ma non escono da questa funzione), filtrate da MAIL_ACCOUNTS_ENABLED."""
    import tomllib
    try:
        with open(config_path(), "rb") as f:
            data = tomllib.load(f)
    except (OSError, ValueError) as e:
        log.error("config himalaya illeggibile (%s): %s", config_path(), type(e).__name__)
        return []
    accs = data.get("accounts") if isinstance(data.get("accounts"), dict) else {}
    want = [a.strip().lower() for a in os.getenv("MAIL_ACCOUNTS_ENABLED", "").split(",") if a.strip()]
    out = []
    for name, a in accs.items():
        if not isinstance(a, dict) or (want and name.lower() not in want):
            continue
        out.append(Account(name=name, email=str(a.get("email") or ""), default=bool(a.get("default"))))
    return out


def account(name: str) -> Optional[Account]:
    n = (name or "").strip().lower()
    return next((a for a in accounts() if a.name.lower() == n), None)


def own_addresses() -> List[str]:
    """Tutti gli indirizzi delle caselle configurate (anti-loop: mai rispondere a se stessi)."""
    import tomllib
    try:
        with open(config_path(), "rb") as f:
            data = tomllib.load(f)
    except (OSError, ValueError):
        return []
    accs = data.get("accounts") if isinstance(data.get("accounts"), dict) else {}
    return sorted({str(a.get("email") or "").lower() for a in accs.values()
                   if isinstance(a, dict) and a.get("email")})


# ── esecuzione ──────────────────────────────────────────────────────────────

def _env(acc: Optional[Account] = None) -> Dict[str, str]:
    # Caselle collegate da una persona: SOLO le variabili della casella (la sua
    # password), mai le MAIL_* dell'impianto (password delle caselle legacy).
    if acc is not None and acc.source != "legacy":
        keep = dict(acc.env)
    else:
        keep = {k: v for k, v in os.environ.items() if k.startswith("MAIL_")}
    for k in ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "SSL_CERT_FILE", "SSL_CERT_DIR"):
        if os.environ.get(k):
            keep[k] = os.environ[k]
    keep["RUST_LOG"] = "off"
    keep.setdefault("HOME", "/tmp")
    return keep


def _check_argv(args: Sequence[str]) -> None:
    sub = tuple(args[:2])
    if sub not in _ALLOWED:
        raise MailError(f"comando himalaya non ammesso: {' '.join(sub)}")
    if sub == ("message", "read") and "--preview" not in args:
        # La serratura del «mai segnare come letto»: un read senza --preview
        # applicherebbe \Seen. Non deve poter partire, nemmeno per errore.
        raise MailError("message read senza --preview: rifiutato")


def _clean_err(raw: bytes) -> str:
    txt = raw.decode("utf-8", "replace")
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    # La riga piu' utile e' di solito l'ultima ("cannot authenticate…").
    msg = lines[-1] if lines else "errore sconosciuto"
    msg = re.sub(r"\x1b\[[0-9;]*m", "", msg)
    return msg[:200]


def _name(acc: Union[str, Account]) -> str:
    return acc.name if isinstance(acc, Account) else str(acc)


async def run(args: Sequence[str], *, stdin: Optional[bytes] = None, json_out: bool = True,
              timeout: float = TIMEOUT_S, acc: Optional[Account] = None) -> Any:
    """Lancia himalaya con la config della casella (o quella montata).
    Restituisce il JSON (o il testo)."""
    _check_argv(args)
    exe = binary()
    if not exe:
        raise MailError("himalaya non installato")
    if acc is not None and acc.source != "legacy" and not acc.config:
        raise MailError(f"casella {acc.name}: configurazione non pronta")
    cfg = (acc.config if acc is not None and acc.config else config_path())
    argv = [exe, "--config", cfg, "--quiet"]
    if json_out:
        argv += ["--output", "json"]
    argv += list(args)
    t0 = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=_env(acc))
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise MailError(f"himalaya: tempo scaduto ({timeout:.0f} s)")
    ms = round((time.perf_counter() - t0) * 1000)
    # Nel log solo sottocomando, casella ed esito: mai query, corpi o destinatari.
    acc = args[args.index("--account") + 1] if "--account" in args else "-"
    log.info("HIMALAYA %s account=%s rc=%s ms=%s", " ".join(args[:2]), acc, proc.returncode, ms)
    if proc.returncode != 0:
        raise MailError(_clean_err(err))
    out = out[:MAX_OUT]
    if not json_out:
        return out.decode("utf-8", "replace")
    try:
        return json.loads(out.decode("utf-8", "replace") or "null")
    except ValueError:
        raise MailError("risposta di himalaya non in JSON")


# ── lettura ─────────────────────────────────────────────────────────────────

def safe_text(s: str, n: int = 80) -> str:
    """Testo dell'utente dentro una query himalaya: niente virgolette, barre
    rovesciate, parentesi o caratteri di controllo (non puo' uscire dal pattern)."""
    s = re.sub(r'[\x00-\x1f\x7f"\\()]', " ", s or "")
    return re.sub(r"\s+", " ", s).strip()[:n]


def _flags(v: Any) -> List[str]:
    out = []
    for f in v or []:
        if isinstance(f, str):
            out.append(f.lower())
        elif isinstance(f, dict):            # {"Custom": "…"}
            out += [str(x).lower() for x in f.values()]
    return out


def _addr(v: Any) -> tuple:
    if isinstance(v, dict):
        return str(v.get("name") or ""), str(v.get("addr") or v.get("email") or "")
    if isinstance(v, list) and v:
        return _addr(v[0])
    s = str(v or "")
    m = re.search(r"<([^>]+)>", s)
    return (s.split("<")[0].strip().strip('"'), m.group(1)) if m else ("", s)


def parse_envelopes(data: Any) -> List[Envelope]:
    rows = data if isinstance(data, list) else (data or {}).get("envelopes") or []
    out = []
    for e in rows:
        if not isinstance(e, dict) or e.get("id") in (None, ""):
            continue
        name, addr = _addr(e.get("from"))
        out.append(Envelope(id=str(e["id"]), subject=str(e.get("subject") or ""),
                            from_name=name, from_addr=addr.lower(), date=str(e.get("date") or ""),
                            flags=_flags(e.get("flags")),
                            has_attachment=bool(e.get("has_attachment"))))
    return out


async def list_envelopes(acc: Union[str, Account], *, folder: str = "INBOX", query: str = "",
                         page_size: int = 20) -> List[Envelope]:
    args = ["envelope", "list", "--account", _name(acc), "--folder", folder,
            "--page-size", str(max(1, min(page_size, 100)))]
    q = (query.strip() + " order by date desc").strip()
    args += [q]
    return parse_envelopes(await run(args, acc=acc if isinstance(acc, Account) else None))


_PART = re.compile(r"<#part\b([^>]*)>", re.I)
_FNAME = re.compile(r'filename="?([^">]+)"?', re.I)


def parse_read(text: str) -> Message:
    """Uscita di `message read` (intestazioni richieste, riga vuota, corpo).
    Gli allegati compaiono come marcatori MML `<#part … filename=…>`: si
    elencano e si tolgono dal testo, mai scaricati."""
    if isinstance(text, (dict, list)):
        text = json.dumps(text, ensure_ascii=False)
    text = (text or "").replace("\r\n", "\n")
    head, _, body = text.partition("\n\n")
    headers: Dict[str, str] = {}
    last = None
    for ln in head.split("\n"):
        if ln[:1] in (" ", "\t") and last:
            headers[last] += " " + ln.strip()
            continue
        k, sep, v = ln.partition(":")
        if not sep or not re.match(r"^[A-Za-z0-9-]+$", k.strip()):
            # niente intestazioni (es. --no-headers): tutto e' corpo
            if not headers:
                body = text
                break
            continue
        last = k.strip().lower()
        headers[last] = (headers.get(last, "") + " " + v.strip()).strip()
    atts = []
    for m in _PART.finditer(body):
        fn = _FNAME.search(m.group(1))
        if fn:
            atts.append(fn.group(1).strip()[:120])
    body = _PART.sub("", body)
    body = re.sub(r"<#/part>", "", body, flags=re.I)
    return Message(headers=headers, body=body.strip(), attachments=atts)


async def read_message(acc: Union[str, Account], mid: str, *, folder: str = "INBOX",
                       headers: Sequence[str] = HEADERS) -> Message:
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", str(mid or "")):
        raise MailError("id del messaggio non valido")
    args = ["message", "read", "--preview", "--account", _name(acc), "--folder", folder]
    for h in headers:
        args += ["--header", h]
    args.append(str(mid))
    out = await run(args, acc=acc if isinstance(acc, Account) else None)
    m = parse_read(out if isinstance(out, str) else (out or ""))
    if not m.headers and not m.body:
        # himalaya 1.2 risponde rc=0 e testo vuoto per un id inesistente (misurato)
        raise MailError(f"messaggio {mid} non trovato in {folder}")
    return m


def html_to_text(s: str) -> str:
    if "<" not in s or not re.search(r"</?(?:p|div|br|table|span|a|html|body)\b", s, re.I):
        return s
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    import html
    return re.sub(r"[ \t]+", " ", html.unescape(s))


# ── invio (seconda serratura) ───────────────────────────────────────────────

_EMAIL = re.compile(r"^[A-Za-z0-9._%+\-']+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def valid_address(a: str) -> bool:
    return bool(_EMAIL.match((a or "").strip())) and len(a) <= 254


def build_message(acc: Account, to: List[str], subject: str, body: str, *,
                  in_reply_to: str = "", references: str = "",
                  auto_reply: bool = False, cc: Optional[List[str]] = None) -> EmailMessage:
    for a in list(to) + list(cc or []):
        if not valid_address(a):
            raise MailError(f"indirizzo non valido: {a[:60]}")
    if not acc.email or not valid_address(acc.email):
        raise MailError(f"la casella {acc.name} non ha un indirizzo 'email' nella config")
    if any(c in subject for c in "\r\n"):
        raise MailError("oggetto non valido")
    m = EmailMessage()
    m["From"] = acc.email
    m["To"] = ", ".join(to)
    if cc:
        m["Cc"] = ", ".join(cc)
    m["Subject"] = subject[:200]
    m["Date"] = formatdate(localtime=True)
    m["Message-ID"] = make_msgid(domain=acc.email.split("@")[1])
    if in_reply_to:
        m["In-Reply-To"] = in_reply_to
        m["References"] = (references + " " + in_reply_to).strip()[-900:]
    if auto_reply:
        # RFC 3834: chi riceve una risposta automatica non deve rispondere a sua volta.
        m["Auto-Submitted"] = "auto-replied"
        m["X-Auto-Response-Suppress"] = "All"
    m.set_content(body)
    return m


# himalaya invia via SMTP e POI salva una copia nella cartella `sent` via IMAP:
# se la cartella non esiste (Stalwart la chiama «Sent Items», la config di
# Hermes diceva «Sent») il processo esce con errore DOPO aver consegnato.
# Misurato il 06/10 (log di Stalwart: «Delivery completed», himalaya rc=1).
_COPY_FAILED = re.compile(r"(?i)\b(?:add|append|save|copy)\b.*\b(?:folder|mailbox)\b|"
                          r"\b(?:folder|mailbox)\b.*\b(?:not found|does ?n[o']t exist|nonexistent)\b")


class SentButNotSaved(MailError):
    """Consegnata, ma la copia in «Inviati» non e' stata salvata."""


# ── who may send from a PERSON's mailbox ────────────────────────────────────
#
# A person's mailbox (every box that is not the assistant's own) is written to
# ONLY with a `SendAuthority`: a sealed proof that the person's own click
# reached the server (the composer card's Send, or «Invia» on a proactive
# proposal). A plain `confirmed_by_user=True` is NOT enough for those boxes: no
# tool, agent, channel or job holds a proof. `tests/test_mail_card_matrix.py`
# keeps the list of modules that may mint one (AST test).

_SEAL = secrets.token_bytes(32)


@dataclass(frozen=True)
class SendAuthority:
    person: str
    account: str
    source: str            # "card" | "proposal"
    seal: str = field(default="", repr=False)


def _seal_of(person: str, account: str, source: str) -> str:
    return hmac.new(_SEAL, "\x1f".join((person, account, source)).encode(), "sha256").hexdigest()


def mint_authority(person: str, account: str, source: str) -> SendAuthority:
    """ONLY the person-click endpoints call this (see the AST test)."""
    person, account = (person or "").strip().lower(), (account or "").strip()
    if not person or not account or source not in ("card", "proposal"):
        raise MailError("send authority: missing person, mailbox or source")
    return SendAuthority(person, account, source, _seal_of(person, account, source))


def _authorised(acc: Account, authority: Optional[SendAuthority]) -> bool:
    if not isinstance(authority, SendAuthority) or authority.account != acc.name:
        return False
    if not hmac.compare_digest(authority.seal, _seal_of(authority.person, authority.account,
                                                          authority.source)):
        return False
    return not acc.owner or acc.owner.strip().lower() == authority.person


async def send_raw(acc: Account, msg: EmailMessage, *, confirmed_by_user: bool = False,
                   autoreply_job: bool = False, authority: Optional[SendAuthority] = None) -> None:
    """Invio.

    - The assistant's own mailbox (`is_autoreply`): as before. Without
      `confirmed_by_user` it goes out ONLY for the `mail-autoreply` job or with
      the explicit `MAIL_AUTOREPLY_DIRECT_SEND` opt-in. Default: refusal.
    - Any OTHER mailbox (a person's): ONLY with a `SendAuthority` minted by the
      person's own click. `confirmed_by_user` no longer opens it.
    """
    if is_autoreply(acc):
        unattended_ok = autoreply_job or autoreply_direct_send()
        if not confirmed_by_user and not unattended_ok:
            raise MailError(f"invio da {acc.name} senza conferma dell'utente: rifiutato")
    elif not _authorised(acc, authority):
        raise MailError(f"invio da {acc.name}: la casella e' di una persona, parte solo dal suo clic")
    try:
        await run(["message", "send", "--account", acc.name], stdin=bytes(msg), json_out=False,
                  timeout=40, acc=acc)
    except MailError as e:
        if _COPY_FAILED.search(str(e)) and "smtp" not in str(e).lower():
            raise SentButNotSaved(str(e)) from e
        raise


async def save_draft(acc: Account, msg: EmailMessage, authority: Optional[SendAuthority]) -> None:
    """Append the message to the mailbox's Drafts folder (nothing is sent). Same
    proof as a send: it is the person's click that asks for it."""
    if is_autoreply(acc) or not _authorised(acc, authority):
        raise MailError(f"bozza in {acc.name}: solo dal clic della persona sulla sua casella")
    await run(["message", "save", "--account", acc.name, "--folder", "drafts"], stdin=bytes(msg),
              json_out=False, timeout=40, acc=acc)
