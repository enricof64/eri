# SPDX-License-Identifier: AGPL-3.0-only
"""Risoluzione dell'identita' di piattaforma sugli utenti del brain.

Fail-closed per costruzione: se non sappiamo con certezza chi e' l'interlocutore,
non leggiamo memorie personali e non scriviamo nulla. Vedi spec 4.4.

NESSUN identificativo reale in questo file. La mappa arriva dalla configurazione
(env SECOND_BRAIN_SCOPE_MAP, JSON), e il default e' vuoto: senza configurazione il
plugin non conosce nessuno e quindi non scrive e non legge dati personali. Cablare
qui un numero renderebbe un cambio di numero una modifica al programma invece di
una riga di configurazione.
"""
import json
import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

ENV_VAR = "SECOND_BRAIN_SCOPE_MAP"


def load_mapping(raw: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """Carica la mappa identita'→scope. Su assenza o JSON invalido: {} (nega tutto).

    Formato atteso:
      {"<id-piattaforma>": {"read_users": ["alice", "family"],
                            "write_user": "alice",
                            "location_user": "alice"}}
    `write_user: null` = legge ma non scrive. `location_user` e' facoltativo:
    senza, nel blocco di sessione non compare mai una posizione.
    """
    if raw is None:
        raw = os.environ.get(ENV_VAR, "")
    if not raw or not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        logger.error("second-brain: %s non e' JSON valido, nessuna identita' "
                     "riconosciuta (fail-closed)", ENV_VAR)
        return {}
    if not isinstance(data, dict):
        logger.error("second-brain: %s non e' un oggetto, ignorata", ENV_VAR)
        return {}
    return data


@dataclass(frozen=True)
class Scope:
    read_users: Tuple[str, ...]
    write_user: Optional[str]
    soul_read: bool
    soul_write: bool
    # Di chi si puo' mostrare l'ultima posizione nota, se di qualcuno. Solo per
    # concessione ESPLICITA nella mappa: la posizione dice dove si trova una
    # persona adesso, e dedurla dagli scope (per esempio "il primo scope non
    # condiviso") vorrebbe dire indovinare quali scope sono gruppi.
    location_user: Optional[str] = None


def resolve(
    platform_user_id: Optional[str],
    agent_context: Optional[str],
    mapping: Dict[str, Dict[str, Any]],
    platform: Optional[str] = None,
    chat_id: Optional[str] = None,
) -> Scope:
    """Traduce l'identita' in uno Scope.

    Ordine di risoluzione:
      0. il `chat_id`, se in mappa. Viene PRIMA perche' un gruppo e' un contesto
         a se': nei gruppi WhatsApp `user_id` resta il LID del mittente (quindi il
         proprietario, con il suo scope pieno) mentre il JID del gruppo sta in
         `chat_id`. Senza questo passo, scrivere in un gruppo condiviso userebbe
         lo scope personale. Nei DM `chat_id` coincide col LID, quindi e' innocuo.
      1. l'id di piattaforma esatto (es. il DM del proprietario);
      2. il ripiego `platform:<nome>` (es. `platform:api_server` per la dashboard,
         che non ha un id di mittente).
    Il ripiego per piattaforma e' CONFIGURAZIONE ESPLICITA, non inferenza
    dall'assenza di un id: se non e' nella mappa, non si applica.

    Il soul e' sempre leggibile: e' identita' dell'agente, non dato personale.
    La scrittura richiede identita' nota E agent_context == "primary".
    """
    entry = mapping.get(chat_id or "") if chat_id else None
    if entry is None:
        entry = mapping.get(platform_user_id or "")
    if entry is None and platform:
        entry = mapping.get("platform:" + platform)
    read_users: Tuple[str, ...] = tuple(entry.get("read_users") or ()) if entry else ()
    write_user = entry.get("write_user") if entry else None

    is_primary = agent_context == "primary"
    if not is_primary:
        write_user = None

    # il soul si scrive solo dove si scrive anche il personale (spec 4.4)
    soul_write = bool(write_user) and is_primary

    # la posizione: solo se concessa E leggibile da questa identita'. Un
    # `location_user` fuori dai `read_users` e' un refuso di configurazione,
    # e un refuso non deve allargare cio' che si vede.
    location_user = entry.get("location_user") if entry else None
    if location_user not in read_users:
        location_user = None

    return Scope(
        read_users=read_users,
        write_user=write_user,
        soul_read=True,
        soul_write=soul_write,
        location_user=location_user,
    )
