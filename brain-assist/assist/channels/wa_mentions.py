"""Risoluzione menzioni @Nome nei messaggi di gruppo WhatsApp."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Set, Tuple

from . import identity

TOKEN = re.compile(r"(?<![\w@])@([^\W\d_]+)")


def resolve_mentions(text: str, participants: List[Dict[str, Any]],
                     known: Dict[str, Set[str]]) -> Tuple[str, List[str]]:
    """Risolvi i token @nome nei testi, sostituendoli con menzioni WhatsApp.

    Args:
        text: testo che contiene @Token
        participants: lista di dicts con almeno {jid, name?, phone?, lid?, self?}
        known: {norm_id -> {nomi}} di identita' e contatti fidati

    Returns:
        (testo_con_menzioni, lista_di_jid)
    """
    # Indice nome -> primary_jid di uno solo se unico, altrimenti set di jid (ambiguo)
    index: Dict[str, str | Set[str]] = {}

    for p in participants:
        if not isinstance(p, dict):
            continue
        jid = (p.get("jid") or "").strip()
        if not jid or p.get("self"):
            continue

        primary_jid = identity.norm_id(jid)
        if not primary_jid:
            continue

        # Colleziona gli id della persona (tutti gli alias)
        ids: Set[str] = set()
        for k in ("jid", "phone", "lid"):
            norm = identity.norm_id(p.get(k) or "")
            if norm:
                ids.add(norm)

        # Colleziona i nomi
        names: Set[str] = set()
        name = (p.get("name") or "").strip()
        if name:
            names.add(name)
        for id_ in ids:
            names.update(known.get(id_, set()))

        # Indice: prima parola di ogni nome, casefolded, senza @
        # Mappiamo al primary_jid (quello in "jid" del participant)
        for name in names:
            if name:
                key = name.split()[0].casefold().lstrip("@")
                if key:
                    old = index.get(key)
                    if old is None:
                        index[key] = primary_jid
                    elif isinstance(old, str) and old != primary_jid:
                        # Ambiguo: due persone diverse con lo stesso nome
                        index[key] = {old, primary_jid}
                    elif isinstance(old, set):
                        old.add(primary_jid)

    # Rapido: testo senza @ ritorna subito
    if "@" not in text:
        return text, []

    mentions: List[str] = []
    seen: Set[str] = set()

    def replace_mention(m):
        nonlocal mentions
        key = m.group(1).casefold()
        hit = index.get(key)
        if hit and isinstance(hit, str):
            # Unica persona con questo nome
            if hit not in seen:
                mentions.append(hit)
                seen.add(hit)
            return "@" + hit.split("@")[0]
        return m.group(0)

    new_text = TOKEN.sub(replace_mention, text)
    return new_text, mentions
