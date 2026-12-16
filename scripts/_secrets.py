# SPDX-License-Identifier: MPL-2.0
"""Un solo punto da cui gli script di cron prendono le credenziali.

Prima la chiave LiteLLM era scritta in chiaro in dieci di questi file. Non per
disattenzione isolata: mancava un posto ovvio dove metterla, e ogni script nuovo
copiava il precedente. Questo modulo è quel posto.

Ordine di risoluzione, dal più esplicito al più comodo:

  1. la variabile d'ambiente, se impostata — è ciò che usano i contenitori;
  2. il file di token del cron, per gli script lanciati da crontab senza
     ambiente ereditato;
  3. niente: `require()` solleva, `get()` restituisce "".

Il terzo passo è deliberato. Un default silenzioso su una credenziale è il modo
in cui la chiave finisce nel sorgente la volta dopo: se manca, l'errore deve
essere immediato e dire quale variabile impostare, non una risposta 401 a metà
di un ciclo notturno.

Il percorso del file è configurabile perché è specifico di questa installazione
(Unraid tiene la configurazione persistente su /boot): chi clona il progetto
imposta BRAIN_ENV_FILE, o più semplicemente esporta le variabili.
"""

import os
import re
import stat
import sys

# ── Host configuration file ──────────────────────────────────────────────────
# Everything that is specific to one installation (paths, container and model
# names, who the owner is, the mail subject prefix…) lives in ONE plain file of
# KEY=value lines, outside the repository: SB_HOST_ENV, by default
# /boot/config/second-brain-host.env (see second-brain-host.env.example and  # privacy-guard: allow
# docs/operate/host-scripts.md). It is read once, here, before anything else,
# and a variable already present in the environment always wins over the file.
# A missing file is the normal case on a fresh install.
#
# SECRETS NEVER GO IN THIS FILE. On Unraid /boot is FAT32: there are no file
# permissions (everything looks world-readable, chmod 0600 is a no-op), so any
# user or container that can read the flash can read this file. Secrets live in
# BRAIN_ENV_FILE (/etc/second-brain/cron-tokens.env, mode 0600) only. A
# secret-looking key found in a world-readable file triggers a warning on stderr
# (name of the key only, never the value); behaviour is otherwise unchanged.
HOST_ENV = os.getenv("SB_HOST_ENV", "/boot/config/second-brain-host.env")  # privacy-guard: allow


def _parse_env_line(line: str):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        return None
    if line.startswith("export "):
        line = line[len("export "):]
    key, val = line.split("=", 1)
    return key.strip(), _unquote(val.strip())


def _unquote(val: str) -> str:
    """Remove ONE matching pair of surrounding quotes, nothing else. The format is
    plain KEY=value (docs/operate/host-scripts.md): no escape sequences, so the
    content between the quotes is taken literally. A quote that has no partner
    (`pa"ss`, `"abc`, `abc'`, or a value that merely ends in the other kind of
    quote) belongs to the value."""
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1]
    return val


_SECRETISH_KEY = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|(^|_)KEY$|CREDENTIAL)", re.I)
_warned: set = set()


def _warn_if_world_readable(path: str, keys) -> None:
    """Warn (stderr, once per file) when `path` is readable by everyone and holds
    secret-looking keys. Key names only: a value is never printed."""
    names = sorted(k for k in keys if _SECRETISH_KEY.search(k))
    if not names or path in _warned:
        return
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
    except OSError:
        return
    if mode & stat.S_IROTH:
        _warned.add(path)
        print(f"_secrets: warning: {path} is world-readable (mode {mode:04o}) and holds secret-looking "
              f"keys ({', '.join(names[:5])}); keep secrets in a 0600 file (BRAIN_ENV_FILE). "
              "On Unraid /boot is FAT32 and cannot be restricted.", file=sys.stderr)


def _load_host_env() -> None:
    try:
        keys = []
        with open(HOST_ENV) as fh:
            for line in fh:
                kv = _parse_env_line(line)
                if kv and kv[0]:
                    keys.append(kv[0])
                    os.environ.setdefault(*kv)
        _warn_if_world_readable(HOST_ENV, keys)
    except OSError:
        pass


_load_host_env()

ENV_FILE = os.getenv("BRAIN_ENV_FILE", "/etc/second-brain/cron-tokens.env")

_cache: dict | None = None


def _file_values() -> dict:
    """Le coppie KEY=value del file di token, lette una volta sola.

    Tollerante per scelta: un file assente è la norma fuori da questo server, e
    non deve impedire a uno script di funzionare con l'ambiente già impostato.
    """
    global _cache
    if _cache is None:
        _cache = {}
        try:
            with open(ENV_FILE) as fh:
                for line in fh:
                    kv = _parse_env_line(line)
                    if kv:
                        _cache[kv[0]] = kv[1]
            _warn_if_world_readable(ENV_FILE, _cache)
        except OSError:
            pass
    return _cache


def get(*names: str, default: str = "") -> str:
    """Primo valore non vuoto fra `names`, cercato nell'ambiente e poi nel file.

    Accetta più nomi perché la stessa credenziale ha alias storici diversi
    (LITELLM_KEY, LLM_API_KEY, GRAPHIFY_LLM_KEY sono la stessa chiave).
    """
    for name in names:
        val = os.getenv(name, "")
        if val:
            return val
    values = _file_values()
    for name in names:
        if values.get(name):
            return values[name]
    return default


def require(*names: str) -> str:
    """Come `get`, ma senza credenziale fallisce subito e spiega cosa manca."""
    val = get(*names)
    if not val:
        raise SystemExit(
            f"credenziale mancante: impostare {names[0]} nell'ambiente "
            f"o in {ENV_FILE}"
        )
    return val


# La chiave dell'endpoint LLM. Tre nomi per ragioni storiche, stesso valore.
def llm_key() -> str:
    return require("LITELLM_KEY", "LLM_API_KEY", "GRAPHIFY_LLM_KEY")


def llm_chat_url() -> str:
    """Chat-completions URL of the OpenAI-compatible endpoint.

    LLM_URL (the full .../chat/completions URL, kept for older setups) wins;
    otherwise LLM_BASE_URL + "/chat/completions". No default: the endpoint is
    specific to each installation, and a silent default would fail every night
    with a connection error nobody reads."""
    url = get("LLM_URL")
    if url:
        return url
    base = get("LLM_BASE_URL")
    if base:
        return base.rstrip("/") + "/chat/completions"
    raise SystemExit("LLM endpoint missing: set LLM_BASE_URL (e.g. http://localhost:4000/v1) "
                     f"in the environment or in {ENV_FILE}")


def llm_model() -> str:
    """Model name for the scripts' LLM calls: BATCH_MODEL (the batch alias, SPEC 826) if set, else
    LLM_MODEL. One of them is required, no default."""
    return get("BATCH_MODEL") or require("LLM_MODEL")


# ── Chi e' il proprietario dell'installazione ────────────────────────────────
# Gli script scrivevano nel diario e nelle memorie di un utente cablato per
# nome. Ora lo leggono come le credenziali: ambiente, poi il file del cron.
# Il ripiego "owner" e' lo stesso del seed del registro su un'installazione
# nuova; un deployment esistente imposta BRAIN_DEFAULT_USER (e, per i testi dei
# prompt, BRAIN_OWNER_NAME).

def owner() -> str:
    """user_id del proprietario: BRAIN_DEFAULT_USER, "owner" se assente."""
    return (get("BRAIN_DEFAULT_USER") or "owner").strip().lower()


def owner_name() -> str:
    """Nome del proprietario per i prompt: BRAIN_OWNER_NAME, poi l'id."""
    return (get("BRAIN_OWNER_NAME") or owner().title()).strip()


# ── Il container di PostgreSQL ───────────────────────────────────────────────
# Gli script di manutenzione fanno `docker exec` nel database. Il default è il
# nome che Compose dà al servizio `postgres` del repository (progetto
# `second_brain`, nessun container_name); l'installazione di riferimento ha il
# nome storico e imposta PG_CONTAINER (ambiente o file di configurazione dell'host).

PG_CONTAINER_DEFAULT = "second_brain-postgres-1"


def pg_container() -> str:
    """Name of the postgres container: PG_CONTAINER (aliases ERI_POSTGRES_CONTAINER, and the old MEM0_PG_CONTAINER)."""  # compat:old-name
    return get("PG_CONTAINER", "ERI_POSTGRES_CONTAINER", "MEM0_PG_CONTAINER", default=PG_CONTAINER_DEFAULT).strip()  # compat:old-name


# ── Texts that name the installation ─────────────────────────────────────────

def mail_prefix() -> str:
    """Prefix of the notification subjects ("<prefix> — weekly digest").
    SB_MAIL_PREFIX, default "ERI"."""
    return get("SB_MAIL_PREFIX", default="ERI").strip()
