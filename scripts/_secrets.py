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
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, val = line.split("=", 1)
                    _cache[key.strip()] = val.strip().strip('"').strip("'")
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
    """Model name for the scripts' LLM calls (LLM_MODEL). Required, no default."""
    return require("LLM_MODEL")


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
# nome storico e imposta PG_CONTAINER=postgresql16-mem0 (ambiente o file del cron).

PG_CONTAINER_DEFAULT = "second_brain-postgres-1"


def pg_container() -> str:
    """Name of the postgres container: PG_CONTAINER (alias MEM0_PG_CONTAINER)."""
    return get("PG_CONTAINER", "MEM0_PG_CONTAINER", default=PG_CONTAINER_DEFAULT).strip()
