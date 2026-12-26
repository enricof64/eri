# SPDX-License-Identifier: MPL-2.0
"""Mailbox provider catalog: ONE data file, no logic about any single provider.

Adding a provider = adding one entry to `PROVIDERS`. Nothing else changes: the
`email` connector derives its presets from here, the dashboard wizard renders
the guidance from here (`GET /v1/mail/providers`), the test button maps its
failures to the `hints` here.

Entry fields
------------
id            stable key stored in a mailbox row (`provider`)
name          display name
domains       address domains the provider is recognised by (hint only: an
              explicit `provider` on a mailbox always wins, e.g. a Google
              Workspace address on a custom domain)
auth          auth methods in order of preference: `app_password`, `password`,
              `oauth2` (declared strategy, see mail_auth.py)
available     False = shown as "coming later", cannot be linked
imap/smtp     host, port, security (`tls` implicit | `starttls` required;
              there is NO plaintext option and the catalog test refuses one)
sent_folder / drafts_folder   defaults for himalaya
steps         {"it": [...], "en": [...]} guided steps; `{link}` marks where the
              deep link goes
link          deep link to create the app password (https only)
help_url      official help page
verified      what was checked against the provider's own help, and when
hints         {failure code: {"it": ..., "en": ...}} plain-language fixes, keyed
              by the codes `mail_check` returns (`rejected`, `app_password_required`,
              `imap_disabled`, `tls`, `timeout`, `unreachable`, `blocked`)

The `generic` entry has no hosts: the person types them.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

AUTH_METHODS = ("app_password", "password", "oauth2")
SECURITIES = ("tls", "starttls")
LANGS = ("it", "en")
FAILURE_CODES = ("rejected", "app_password_required", "imap_disabled", "tls",
                 "timeout", "unreachable", "blocked", "incomplete", "bad_config")

_COMMON = {
    "timeout": {
        "it": "Il server non ha risposto in tempo. Riprova tra poco e controlla server e porta.",
        "en": "The server did not answer in time. Try again shortly and check server and port."},
    "unreachable": {
        "it": "Non riesco a raggiungere il server. Controlla il nome del server e la porta.",
        "en": "The server could not be reached. Check the server name and port."},
    "tls": {
        "it": "La connessione sicura non è riuscita (certificato non valido o TLS non offerto). "
              "ERI non usa mai connessioni non cifrate: controlla server e porta.",
        "en": "The secure connection failed (invalid certificate or TLS not offered). "
              "ERI never uses unencrypted connections: check server and port."},
    "blocked": {
        "it": "Questo server non è ammesso (indirizzo locale o non pubblico).",
        "en": "This server is not allowed (local or non-public address)."},
}

PROVIDERS: List[Dict[str, Any]] = [
    {
        "id": "gmail", "name": "Gmail / Google Workspace",
        "domains": ["gmail.com", "googlemail.com"],
        "auth": ["app_password"], "available": True,
        "imap": {"host": "imap.gmail.com", "port": 993, "security": "tls"},
        "smtp": {"host": "smtp.gmail.com", "port": 465, "security": "tls"},
        "sent_folder": "[Gmail]/Sent Mail", "drafts_folder": "[Gmail]/Drafts",
        "link": "https://myaccount.google.com/apppasswords",
        "help_url": "https://support.google.com/accounts/answer/185833",
        "steps": {
            "it": ["Attiva la verifica in due passaggi sul tuo account Google (se non c'è, la pagina delle password per le app non compare).",
                   "Apri {link} e accedi.",
                   "Dai un nome (per esempio «ERI») e crea la password: sono 16 lettere.",
                   "Copiala e incollala qui sotto. Google la mostra una sola volta; gli spazi non contano.",
                   "Non usare la password normale del tuo account: non funziona e non va mai data a ERI."],
            "en": ["Turn on 2-Step Verification on your Google account (without it the app-passwords page does not appear).",
                   "Open {link} and sign in.",
                   "Give it a name (for example \"ERI\") and create the password: it is 16 letters.",
                   "Copy it and paste it below. Google shows it only once; spaces do not matter.",
                   "Do not use your normal account password: it does not work and must never be given to ERI."]},
        "verified": "Google help 185833 (checked 2026-11-17): app passwords need 2-Step Verification; "
                    "the page may be missing with security-key-only 2SV, work/school accounts and "
                    "Advanced Protection; changing the account password revokes them. NOT verified: "
                    "whether Gmail still has an IMAP on/off toggle (the page does not mention one) "
                    "and the exact host/port values (taken from the long-standing public settings).",
        "hints": {
            "rejected": {
                "it": "Google ha rifiutato l'accesso. Usa una password per le app (16 lettere, non la password dell'account), "
                      "senza errori di battitura, e controlla l'indirizzo.",
                "en": "Google refused the login. Use an app password (16 letters, not the account password), "
                      "typed without mistakes, and check the address."},
            "app_password_required": {
                "it": "Google chiede una password per le app. Attiva la verifica in due passaggi e creane una da "
                      "https://myaccount.google.com/apppasswords.",
                "en": "Google requires an app password. Turn on 2-Step Verification and create one at "
                      "https://myaccount.google.com/apppasswords."},
            "imap_disabled": {
                "it": "L'accesso IMAP sembra disattivato. Se il tuo account lo prevede, attivalo nelle impostazioni di Gmail "
                      "(Inoltro e POP/IMAP); per un account di lavoro o scuola potrebbe doverlo consentire l'amministratore.",
                "en": "IMAP access looks disabled. If your account has the setting, enable it in Gmail settings "
                      "(Forwarding and POP/IMAP); on a work or school account the administrator may have to allow it."},
        },
    },
    {
        "id": "icloud", "name": "iCloud Mail",
        "domains": ["icloud.com", "me.com", "mac.com"],
        "auth": ["app_password"], "available": True,
        "imap": {"host": "imap.mail.me.com", "port": 993, "security": "tls"},
        "smtp": {"host": "smtp.mail.me.com", "port": 587, "security": "starttls"},
        "sent_folder": "Sent Messages", "drafts_folder": "Drafts",
        "link": "https://account.apple.com",
        "help_url": "https://support.apple.com/en-us/102654",
        "steps": {
            "it": ["Attiva l'autenticazione a due fattori sul tuo Apple Account.",
                   "Apri {link} e accedi.",
                   "In «Accesso e sicurezza» scegli «Password per app» e genera una nuova password.",
                   "Incollala qui sotto insieme al tuo indirizzo iCloud (l'utente è la parte prima di @, se l'indirizzo non basta)."],
            "en": ["Turn on two-factor authentication for your Apple Account.",
                   "Open {link} and sign in.",
                   "Under Sign-In and Security choose App-Specific Passwords and generate a new one.",
                   "Paste it below with your iCloud address (the username is the part before @ if the full address is rejected)."]},
        "verified": "Apple help 102654 (checked 2026-11-17): steps above. NOT verified: host/port/username "
                    "(the Apple page does not list them; values are the public iCloud Mail settings).",
        "hints": {
            "rejected": {
                "it": "Apple ha rifiutato l'accesso. Serve una password per app, non quella dell'Apple Account. "
                      "Se non basta, prova come utente solo la parte prima di @.",
                "en": "Apple refused the login. An app-specific password is required, not the Apple Account password. "
                      "If that is not enough, try the part before @ as username."},
        },
    },
    {
        "id": "yahoo", "name": "Yahoo Mail",
        "domains": ["yahoo.com", "yahoo.it", "ymail.com"],
        "auth": ["app_password"], "available": True,
        "imap": {"host": "imap.mail.yahoo.com", "port": 993, "security": "tls"},
        "smtp": {"host": "smtp.mail.yahoo.com", "port": 465, "security": "tls"},
        "sent_folder": "Sent", "drafts_folder": "Draft",
        "link": "https://login.yahoo.com/account/security",
        "help_url": "https://help.yahoo.com/kb/SLN15241.html",
        "steps": {
            "it": ["Apri {link} e accedi.",
                   "In «Connessioni esterne» scegli «Crea password per app».",
                   "Dai un nome (per esempio «ERI») e genera la password.",
                   "Incollala qui sotto. Cambiare la password principale NON la revoca: va eliminata da quella pagina."],
            "en": ["Open {link} and sign in.",
                   "Under External connections choose Create app password.",
                   "Name it (for example \"ERI\") and generate the password.",
                   "Paste it below. Changing your main password does NOT revoke it: delete it from that page."]},
        "verified": "Yahoo help SLN15241 (checked 2026-11-17): steps above. NOT verified: whether two-step "
                    "verification is required (the page does not say), and host/port values.",
        "hints": {
            "rejected": {
                "it": "Yahoo ha rifiutato l'accesso. Usa una password per app creata dalla pagina di sicurezza, non la password dell'account.",
                "en": "Yahoo refused the login. Use an app password created on the security page, not the account password."},
        },
    },
    {
        "id": "fastmail", "name": "Fastmail",
        "domains": ["fastmail.com", "fastmail.fm"],
        "auth": ["app_password"], "available": True,
        "imap": {"host": "imap.fastmail.com", "port": 993, "security": "tls"},
        "smtp": {"host": "smtp.fastmail.com", "port": 465, "security": "tls"},
        "sent_folder": "Sent", "drafts_folder": "Drafts",
        "link": "https://app.fastmail.com/settings/security",
        "help_url": "https://www.fastmail.help/hc/en-us/articles/360058752854-App-passwords",
        "steps": {
            "it": ["Apri {link} e accedi.",
                   "In «Connected apps & API tokens» scegli «Manage app passwords and access» e poi «New app password».",
                   "Lascia l'accesso alla posta (IMAP/SMTP) e genera la password.",
                   "Incollala qui sotto. I piani Basic non hanno IMAP/SMTP e quindi nemmeno le password per le app."],
            "en": ["Open {link} and sign in.",
                   "Under Connected apps & API tokens choose Manage app passwords and access, then New app password.",
                   "Keep mail (IMAP/SMTP) access and generate the password.",
                   "Paste it below. Basic plans have no IMAP/SMTP and therefore no app passwords."]},
        "verified": "Fastmail help 360058752854 (checked 2026-11-17): steps above. NOT verified: host/port values "
                    "(the page does not list them).",
        "hints": {
            "rejected": {
                "it": "Fastmail ha rifiutato l'accesso. Usa una password per app con accesso alla posta, non la password dell'account.",
                "en": "Fastmail refused the login. Use an app password with mail access, not the account password."},
        },
    },
    {
        "id": "microsoft", "name": "Outlook.com / Microsoft 365",
        "domains": ["outlook.com", "hotmail.com", "live.com", "outlook.it", "hotmail.it", "msn.com"],
        "auth": ["oauth2"], "available": False,
        "imap": {"host": "outlook.office365.com", "port": 993, "security": "tls"},
        "smtp": {"host": "smtp.office365.com", "port": 587, "security": "starttls"},
        "sent_folder": "Sent", "drafts_folder": "Drafts",
        "link": "", "help_url": "https://learn.microsoft.com/en-us/exchange/client-developer/legacy-protocols/how-to-authenticate-an-imap-pop-smtp-application-by-using-oauth",
        "steps": {
            "it": ["Outlook.com e Microsoft 365 non accettano più le password per le app per IMAP/SMTP: serve l'accesso con OAuth. Si collega da ERI Mail > Impostazioni > Account > Collega Outlook.com o Microsoft 365 (codice di accesso), se chi gestisce il server l'ha attivato. Qui non serve nessuna password."],
            "en": ["Outlook.com and Microsoft 365 no longer accept app passwords for IMAP/SMTP: OAuth sign-in is required. Connect it from ERI Mail > Settings > Accounts > Connect Outlook.com or Microsoft 365 (code sign-in), if the server's operator has switched it on. No password is needed here."]},
        "verified": "NOT verified against a live Microsoft account yet; the operator guide (docs/operate/microsoft-mail.md) lists what is needed. `available` stays False on purpose: it means «cannot be linked with a password here», and Microsoft has its own sign-in.",
        "hints": {},
    },
    {
        "id": "generic", "name": "Altro provider (IMAP/SMTP) / Other (IMAP/SMTP)",
        "domains": [],
        "auth": ["app_password", "password"], "available": True,
        "imap": {"host": "", "port": 993, "security": "tls"},
        "smtp": {"host": "", "port": 465, "security": "tls"},
        "sent_folder": "Sent", "drafts_folder": "Drafts",
        "link": "", "help_url": "",
        "steps": {
            "it": ["Cerca nell'aiuto del tuo provider «impostazioni IMAP e SMTP» (e, se esiste, «password per le app»).",
                   "Scrivi qui sotto server e porta IMAP e SMTP: 993 / 465 con TLS, oppure 143 / 587 con STARTTLS. Le connessioni non cifrate non sono ammesse.",
                   "Il server deve essere raggiungibile da Internet: indirizzi locali o di rete privata sono rifiutati."],
            "en": ["Look in your provider's help for \"IMAP and SMTP settings\" (and \"app passwords\" if offered).",
                   "Type the IMAP and SMTP server and port below: 993 / 465 with TLS, or 143 / 587 with STARTTLS. Unencrypted connections are not allowed.",
                   "The server must be reachable from the Internet: local or private-network addresses are refused."]},
        "verified": "n/a (manual entry)",
        "hints": {
            "rejected": {
                "it": "Il server ha rifiutato utente o password. Controlla l'utente (a volte è solo la parte prima di @) "
                      "e, se il provider le offre, usa una password per le app.",
                "en": "The server refused the username or password. Check the username (sometimes only the part before @) "
                      "and, if the provider offers them, use an app password."},
        },
    },
]

BY_ID: Dict[str, Dict[str, Any]] = {p["id"]: p for p in PROVIDERS}


def get(provider_id: str) -> Dict[str, Any]:
    return BY_ID.get(str(provider_id or "").strip().lower(), {})


def by_domain(address: str) -> Dict[str, Any]:
    dom = (address or "").rpartition("@")[2].strip().lower()
    for p in PROVIDERS:
        if dom and dom in p["domains"]:
            return p
    return {}


def hint(provider_id: str, code: str, lang: str = "en") -> str:
    """Plain-language fix for a failure code (provider-specific, else common)."""
    lang = lang if lang in LANGS else "en"
    p = get(provider_id)
    h = (p.get("hints") or {}).get(code) or _COMMON.get(code) or {}
    return h.get(lang, "")


def public() -> List[Dict[str, Any]]:
    """What the dashboard may see: everything (the catalog holds no secret)."""
    out = []
    for p in PROVIDERS:
        q = {k: v for k, v in p.items() if k != "verified"}
        q["hints"] = {c: hint(p["id"], c, "en") and {l: hint(p["id"], c, l) for l in LANGS}
                      for c in FAILURE_CODES if hint(p["id"], c, "en")}
        out.append(q)
    return out


def validate() -> List[str]:
    """Problems with the catalog itself (the tests assert it is empty)."""
    errs: List[str] = []
    seen = set()
    for p in PROVIDERS:
        pid = p.get("id", "?")
        if pid in seen or not pid.isidentifier():
            errs.append(f"{pid}: duplicate or invalid id")
        seen.add(pid)
        if not p.get("name"):
            errs.append(f"{pid}: no name")
        if not p.get("auth") or any(a not in AUTH_METHODS for a in p["auth"]):
            errs.append(f"{pid}: bad auth methods")
        if p["available"] and "oauth2" in p["auth"] and len(p["auth"]) == 1:
            errs.append(f"{pid}: oauth2-only provider cannot be available yet")
        for side in ("imap", "smtp"):
            s = p.get(side) or {}
            if s.get("security") not in SECURITIES:
                errs.append(f"{pid}: {side} security must be tls or starttls")
            if not isinstance(s.get("port"), int):
                errs.append(f"{pid}: {side} port")
            if pid != "generic" and not s.get("host"):
                errs.append(f"{pid}: {side} host")
            if s.get("security") == "tls" and s.get("port") not in (993, 465):
                errs.append(f"{pid}: {side} tls on a non-standard port")
            if s.get("security") == "starttls" and s.get("port") not in (143, 587):
                errs.append(f"{pid}: {side} starttls on a non-standard port")
        for lang in LANGS:
            if not (p.get("steps") or {}).get(lang):
                errs.append(f"{pid}: steps.{lang} missing")
        if p.get("link") and not p["link"].startswith("https://"):
            errs.append(f"{pid}: link must be https")
        if p.get("help_url") and not p["help_url"].startswith("https://"):
            errs.append(f"{pid}: help_url must be https")
        if p["available"] and "app_password" in p["auth"] and pid != "generic" and not p.get("link"):
            errs.append(f"{pid}: app-password provider without deep link")
        for code, h in (p.get("hints") or {}).items():
            if code not in FAILURE_CODES or any(not h.get(l) for l in LANGS):
                errs.append(f"{pid}: bad hint {code}")
        for dom in p["domains"]:
            if by_domain("x@" + dom).get("id") != pid:
                errs.append(f"{pid}: domain {dom} claimed twice")
    return errs
