# SPDX-License-Identifier: AGPL-3.0-only
"""Resolution of @Name mentions in WhatsApp group messages."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set, Tuple

from . import identity

TOKEN = re.compile(r"(?<![\w@])@([^\W\d_]+)")


def resolve_mentions(text: str, participants: List[Dict[str, Any]],
                     known: Dict[str, Set[str]], persons: Optional[Dict[str, Tuple[str, int]]] = None,
                     last_seen: Optional[Dict[str, float]] = None) -> Tuple[str, List[str]]:
    """Risolvi i token @nome nei testi, sostituendoli con menzioni WhatsApp.

    Args:
        text: testo che contiene @Token
        participants: lista di dicts con almeno {jid, name?, phone?, lid?, self?}
        known: {norm_id -> {nomi}} di identita' e contatti fidati
        persons: norm_id -> (person_key, rank). person_key identifies a configured person;
                 rank = index of that id in the person's id list (0 = primary).
        last_seen: norm_id -> timestamp of the last message that id sent in THIS group.

    Returns:
        (testo_con_menzioni, lista_di_jid)
    """
    if persons is None:
        persons = {}
    if last_seen is None:
        last_seen = {}

    # Union-find to group participants by person
    parent: Dict[int, int] = {}  # participant index -> root index

    def find(i: int) -> int:
        if i not in parent:
            parent[i] = i
        if parent[i] != i:
            parent[i] = find(parent[i])
        return parent[i]

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[ri] = rj

    # Build eligible participants with all their ids and names
    eligible = []  # [(index, primary_jid, {all_ids}, {names}), ...]
    for i, p in enumerate(participants):
        if not isinstance(p, dict):
            continue
        jid = (p.get("jid") or "").strip()
        if not jid or p.get("self"):
            continue
        primary_jid = identity.norm_id(jid)
        if not primary_jid:
            continue

        # Collect all ids for this participant
        ids: Set[str] = set()
        for k in ("jid", "phone", "lid"):
            norm = identity.norm_id(p.get(k) or "")
            if norm:
                ids.add(norm)

        # Collect names
        names: Set[str] = set()
        name = (p.get("name") or "").strip()
        if name:
            names.add(name)
        for id_ in ids:
            names.update(known.get(id_, set()))

        eligible.append((i, primary_jid, ids, names))

    # Union participants by person_key or bridge contact name (full name with multiple words)
    for i in range(len(eligible)):
        for j in range(i + 1, len(eligible)):
            i_idx, _, i_ids, _ = eligible[i]
            j_idx, _, j_ids, _ = eligible[j]
            # Same person_key from persons mapping
            if persons:
                # ids without a configured person (e.g. an unlisted LID) do not count
                i_person_keys = {persons[id_][0] for id_ in i_ids if id_ in persons}
                j_person_keys = {persons[id_][0] for id_ in j_ids if id_ in persons}
                if i_person_keys & j_person_keys:
                    union(i_idx, j_idx)
                    continue
            # Same bridge contact name (full name, not first word only)
            i_bridge_name = ""
            if i_idx < len(participants) and isinstance(participants[i_idx].get("name"), str):
                i_bridge_name = (participants[i_idx].get("name") or "").strip().casefold()
            j_bridge_name = ""
            if j_idx < len(participants) and isinstance(participants[j_idx].get("name"), str):
                j_bridge_name = (participants[j_idx].get("name") or "").strip().casefold()
            # Only group by bridge contact name if both have multi-word names (full names with last name)
            if (i_bridge_name and i_bridge_name == j_bridge_name and
                " " in i_bridge_name and " " in j_bridge_name):
                union(i_idx, j_idx)

    # Index: first word casefold -> set of person roots -> [participant indexes in that person]
    index: Dict[str, Dict[int, List[int]]] = {}
    for i, (pidx, _, _, names) in enumerate(eligible):
        for name in names:
            if name:
                key = name.split()[0].casefold().lstrip("@")
                if key:
                    root = find(pidx)
                    if key not in index:
                        index[key] = {}
                    if root not in index[key]:
                        index[key][root] = []
                    index[key][root].append(i)

    # Fast: text without @ returns immediately
    if "@" not in text:
        return text, []

    mentions: List[str] = []
    seen: Set[str] = set()

    def replace_mention(m):
        nonlocal mentions
        key = m.group(1).casefold()
        hit = index.get(key)
        if not hit or len(hit) > 1:
            # No hits or multiple different people -> unchanged
            return m.group(0)
        # Exactly one person root
        person_root = next(iter(hit))
        candidate_indices = hit[person_root]
        # Choose the best candidate
        chosen_idx = _choose_candidate(candidate_indices, eligible, persons, last_seen)
        if chosen_idx is None:
            return m.group(0)
        _, primary_jid, _, _ = eligible[chosen_idx]
        if primary_jid not in seen:
            mentions.append(primary_jid)
            seen.add(primary_jid)
        return "@" + primary_jid.split("@")[0]

    new_text = TOKEN.sub(replace_mention, text)
    return new_text, mentions


def _choose_candidate(candidate_indices: List[int], eligible: List[Tuple[int, str, Set[str], Set[str]]],
                      persons: Dict[str, Tuple[str, int]], last_seen: Dict[str, float]) -> Optional[int]:
    """Choose the best candidate from a list of participant indexes for the same person.

    Strategy:
    1. Pick the candidate with the highest last_seen over any of its ids
    2. Else pick the candidate with the lowest rank over any of its ids
    3. Else pick the first candidate
    """
    if not candidate_indices:
        return None

    best_idx = candidate_indices[0]
    best_last_seen = -1.0
    best_rank = float('inf')
    has_last_seen_entry = False

    for idx in candidate_indices:
        _, _, ids, _ = eligible[idx]
        # Check last_seen for any id
        max_last_seen = max((last_seen.get(id_, -1.0) for id_ in ids), default=-1.0)
        if max_last_seen >= 0:
            has_last_seen_entry = True
            if max_last_seen > best_last_seen:
                best_last_seen = max_last_seen
                best_idx = idx

    if has_last_seen_entry:
        return best_idx

    # No last_seen found, use rank
    for idx in candidate_indices:
        _, _, ids, _ = eligible[idx]
        min_rank = min((persons.get(id_, ("", float('inf')))[1] for id_ in ids), default=float('inf'))
        if min_rank < best_rank:
            best_rank = min_rank
            best_idx = idx

    return best_idx
