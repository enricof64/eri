# SPDX-License-Identifier: MPL-2.0
"""«Elimina e non riproporre»: forget ONE contact fact in every layer ERI keeps it in
(SPEC §190.5). One server operation, idempotent, audited with a content-free log line.

What it removes, in this order (the tombstone first, so a failure half-way still
leaves "never write it again"):

1. the tombstone: only the salted fact_id, never the text;
2. the Monica note (a note already gone is fine);
3. the RAG documents of that contact (chunks + embeddings): `monica:<old CRM id>` and
   `pim:<id>`. The id is resolved FIRST (`brain.crm_legacy_ids`): with the CRM in eri-pim
   the contact's id is a new one and only `legacy_ref` knows the old one, so deleting
   `monica:<this id>` could remove another contact's document. No old id = no `monica`
   document is touched. The next ingest cycle rebuilds a document from the notes the CRM
   still has, so the fact cannot come back; a `sensibile` note is never ingested at all
   (eri-brain-ingest);
4. mem0 memories LINKED to the fact (`metadata.provenance.fact_id`), plus the memories
   the owner explicitly picked among the candidates found by exact text. A text match
   without a link is shown to the owner, never deleted on a guess;
5. caches that held the contact (brain-assist context caches).

Layers that this pipeline does not feed (so there is nothing to erase, and the report
says so instead of pretending): the semantic graph (derived from memories only: it
follows layer 4), the weekly distillation, summaries and journal analysis (built from
chat, not from Monica notes).

NOT erased, by design or limit: past chat messages that quoted the fact (a separate
per-conversation delete) and database / file backups (restic, DB dumps), which keep it
until they age out.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from brain_core import crm_facts

from . import brain, brain_app, crm_fact_state, warmcache
from .errors import ApiError

log = logging.getLogger("brain-assist.crm_forget")

NOT_ERASED = ("past chat messages that quoted the fact (delete the conversation separately)",
              "database and file backups (restic, DB dumps) until they age out")


_ATTRIB = re.compile(r"^\s*mi ha detto il \S+ che\s+", re.I)  # i18n:allow stored-fact attribution format, matched on existing Monica notes


def _core(text: str) -> str:
    """The fact itself, without the «Mi ha detto il <data> che» attribution the note adds."""
    return crm_facts.normalize(_ATTRIB.sub("", str(text or "")))


def _provenance_fid(mem: Dict[str, Any]) -> str:
    md = mem.get("metadata") or {}
    prov = md.get("provenance") or {}
    return str(prov.get("fact_id") or md.get("fact_id") or "")


def _mem_text(mem: Dict[str, Any]) -> str:
    return str(mem.get("memory") or mem.get("text") or "")


async def _memory_candidates(user_id: str, fid: str, text: str) -> List[Dict[str, Any]]:
    """Memories that carry the link, or whose text contains the fact EXACTLY (normalized)."""
    out: List[Dict[str, Any]] = []
    needle = _core(text)
    try:
        found = await brain.search_memories(text, user_id, limit=10) if text else []
    except ApiError:
        found = []
    for m in found:
        linked = _provenance_fid(m) == fid
        exact = bool(needle) and needle in _core(_mem_text(m)) or needle in crm_facts.normalize(_mem_text(m))
        if linked or exact:
            out.append({"id": str(m.get("id")), "linked": linked, "text": _mem_text(m)})
    return out


async def _rag_docs(user_id: str, contact_id: int):
    """`(source, doc_id)` of every indexed document of the contact, or `(None, error)` when the ids cannot be resolved (then
    nothing is deleted on a guess)."""
    try:
        ids = await brain.crm_legacy_ids(user_id, contact_id)
    except ApiError as e:
        return None, f"error:legacy_ids_{e.status_code}"
    docs = [("monica", f"monica:{int(m)}") for m in ids.get("monica_ids") or []]
    if ids.get("backend") == "pim":
        docs.append(("pim", f"pim:{int(contact_id)}"))
    return docs, ""


async def _find(user_id: str, contact_id: int, fact_id: Optional[str], note_id: Optional[int]) -> Dict[str, Any]:
    detail = await brain.contact(user_id, contact_id, include_sensitive=True)
    for n in detail.get("notes") or []:
        p = crm_facts.parse_note(str(n.get("body") or ""))
        if p and p.get("fid") and ((fact_id and p["fid"] == fact_id) or (note_id and n.get("id") == note_id)):
            return {"fid": p["fid"], "note_id": n.get("id"), "text": p["text"], "detail": detail}
    return {"fid": fact_id or "", "note_id": note_id, "text": "", "detail": detail}


async def candidates(user_id: str, contact_id: int, fact_id: Optional[str] = None,
                     note_id: Optional[int] = None) -> Dict[str, Any]:
    """What a forget would touch, for the owner to look at BEFORE deleting."""
    f = await _find(user_id, contact_id, fact_id, note_id)
    return {"fact_id": f["fid"], "note_id": f["note_id"],
            "memories": await _memory_candidates(user_id, f["fid"], f["text"]),
            "not_erased": list(NOT_ERASED)}


async def forget_fact(user_id: str, contact_id: int, fact_id: Optional[str] = None,
                      note_id: Optional[int] = None, memory_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    f = await _find(user_id, contact_id, fact_id, note_id)
    fid, nid, text = f["fid"], f["note_id"], f["text"]
    if not fid:
        st = crm_fact_state.by_note(user_id, int(note_id)) if note_id else None
        fid = (st or {}).get("fact_id", "")
    if not fid:
        raise ApiError(404, "crm.fact_not_found", "no fact note with that id")
    rep: Dict[str, Any] = {"fact_id": fid, "layers": {}}
    crm_fact_state.tombstone(user_id, contact_id, fid)
    rep["layers"]["tombstone"] = "set"
    if nid is not None:
        try:
            await brain.crm_delete_note(user_id, int(nid))
            rep["layers"]["monica_note"] = "deleted"
        except ApiError as e:
            rep["layers"]["monica_note"] = "already_gone" if e.status_code == 404 else f"error:{e.code}"
    else:
        # no note id: the fact was not among the notes this caller may read (a sensitive note of a person who is not the
        # owner of the CRM is filtered out), so it is NOT known to be gone
        rep["layers"]["monica_note"] = "unverified:note_not_visible"
    docs, why = await _rag_docs(user_id, contact_id)
    if docs is None:
        rep["layers"]["rag_monica_doc"] = why
        rep["layers"]["rag_pim_doc"] = why
    else:
        for layer, src in (("rag_monica_doc", "monica"), ("rag_pim_doc", "pim")):
            gone, err = 0, ""
            for source, doc_id in docs:
                if source != src:
                    continue
                try:
                    r = await brain.rag_delete_source(doc_id, source, user_id)
                    gone += int((r or {}).get("deleted", 0))
                except ApiError as e:
                    if e.status_code != 404:
                        err = f"error:{e.code}"
            rep["layers"][layer] = err or {"deleted": gone}
    cands = await _memory_candidates(user_id, fid, text)
    picked = {str(x) for x in (memory_ids or [])}
    deleted, left = [], []
    for m in cands:
        if m["linked"] or m["id"] in picked:
            try:
                await brain_app.memory_delete(m["id"])
                deleted.append(m["id"])
                continue
            except ApiError:
                pass
        left.append(m["id"])
    rep["layers"]["memories"] = {"deleted": len(deleted), "candidates_left_for_owner": len(left)}
    warmcache.invalidate()
    rep["layers"]["caches"] = "invalidated"
    rep["layers"]["graph_distillation_journal"] = "not_fed_by_monica_notes"
    rep["not_erased"] = list(NOT_ERASED)
    log.info("crm.forget_fact fact=%s contact=%s layers=%s", fid, contact_id,
             {k: (v if isinstance(v, str) else "n") for k, v in rep["layers"].items()})   # no content
    return rep


async def audit(user_id: str, contact_id: int, fact_id: str, text: str = "") -> Dict[str, Any]:
    """Count hits per layer for `fact_id` (and `text`, when the caller still has it): zero
    everywhere = forgotten. Reports counts only."""
    detail = await brain.contact(user_id, contact_id, include_sensitive=True)
    needle = _core(text)
    note_hits = sum(1 for n in detail.get("notes") or []
                    if f"{crm_facts.MARKER_PREFIX}{fact_id}]" in str(n.get("body") or "")
                    or (needle and needle in crm_facts.normalize(str(n.get("body") or ""))))
    rag_hits = 0
    docs, _why = await _rag_docs(user_id, contact_id)
    for source, doc_id in docs or []:
        try:
            d = await brain.document(doc_id, user_id, source)
            blob = " ".join(str(c.get("text") or "") for c in (d.get("chunks") or []))
            rag_hits += int(f"{crm_facts.MARKER_PREFIX}{fact_id}]" in blob or bool(needle and needle in crm_facts.normalize(blob)))
        except ApiError:
            pass
    mem_hits = len(await _memory_candidates(user_id, fact_id, text)) if text else 0
    layers = {"monica_note": note_hits, "rag_monica_doc": rag_hits, "memories": mem_hits}
    return {"fact_id": fact_id, "tombstoned": crm_fact_state.is_tombstoned(user_id, contact_id, fact_id),
            "hits": layers, "clean": not any(layers.values()), "not_covered": list(NOT_ERASED)}
