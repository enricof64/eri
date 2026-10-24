"""Chi e' il proprietario dell'installazione, senza nomi nel sorgente.

Prima una dozzina di default cablavano l'id e il nome dell'autore
(`OPS_OWNERS`, `MAIL_OWNERS`, `BIRTHDAY_USERS`, le rotte push, i testi «chiedo
l'approvazione a …»). Ora passano tutti da qui:

  user_id: utente primario del registro (cache di brain.registry(), se gia'
           letta) > `BRAIN_DEFAULT_USER` (solo avvio a freddo / registro
           senza primario) > "owner" — vedi assist/authz.py (SPEC §39.5):
           il registro e' la fonte di verita', l'ambiente solo il bootstrap
  nome:    `BRAIN_OWNER_NAME` > display_name di quell'utente nel registro >
           "il proprietario"

Le funzioni sono sincrone e non fanno I/O: leggono solo la cache del registro.
Prima che il registro sia stato letto (avvio a freddo) vale l'ambiente o il
ripiego neutro; un'installazione che vuole un comportamento deterministico
imposta `BRAIN_DEFAULT_USER` (e `BRAIN_OWNER_NAME`).
"""
from __future__ import annotations

import os
from typing import List

FALLBACK_USER = "owner"
FALLBACK_NAME = "il proprietario"


def _reg() -> dict:
    try:
        from . import brain
        return brain._REG
    except Exception:  # noqa: BLE001 - mai bloccare per la cache
        return {}


def user_id() -> str:
    from . import authz
    return authz.primary_user(_reg()) or FALLBACK_USER


def name() -> str:
    env = (os.getenv("BRAIN_OWNER_NAME") or "").strip()
    if env:
        return env
    u = (_reg().get("users") or {}).get(user_id()) or {}
    return str(u.get("display_name") or "").strip() or FALLBACK_NAME


def static_name() -> str:
    """Per i testi fissati all'import (descrizioni degli strumenti, etichette):
    solo l'ambiente, perche' il registro a quel punto non e' ancora stato letto
    e il prefisso del prompt deve restare stabile fra un turno e l'altro."""
    return (os.getenv("BRAIN_OWNER_NAME") or "").strip() or FALLBACK_NAME


def with_prep(prep: str, who: str) -> str:
    """«a»/«di» + nome, con l'articolo giusto per il ripiego neutro:
    «a Anna», ma «al proprietario» / «del proprietario»."""
    if who == FALLBACK_NAME:
        return {"a": "al proprietario", "di": "del proprietario"}.get(prep, f"{prep} {who}")
    return f"{prep} {who}"


def users_from_env(var: str) -> List[str]:
    """CSV di user_id da `var`; vuota o assente -> [user_id()]
    (authz.owners: una sola regola per tutte le liste per funzione)."""
    from . import authz
    return list(authz.owners(var))
