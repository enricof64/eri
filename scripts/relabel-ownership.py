#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Rietichetta i dati gia' indicizzati secondo le regole di proprieta' nuove.

PERCHE' ESISTE
--------------
L'audit multi-utente del 2026-10-11 (finding 9, 13, 26) ha trovato dati di
Alice etichettati `family`, cioe' leggibili da ogni membro della famiglia:

  * calendar  — CALDAV_OWNER valeva `family`: tutti i 194 eventi dell'account
                Nextcloud admin (= Alice) erano dello scope condiviso;
  * siyuan    — i taccuini non mappati ricadevano su SIYUAN_OWNER=family, e il
                taccuino Projects era mappato esplicitamente a `family`.

Il codice nuovo (PR «data labelling») etichetta bene da qui in avanti e sposta
da solo cio' che rivede; questo script sistema subito quello che c'e' gia',
senza aspettare il giro dell'ingest e senza lasciare finestre in cui la copia
`family` e' ancora leggibile:

  1. calendar: i chunk `family` passano a CALDAV_OWNER (--owner). Le collezioni
     in CALDAV_FAMILY_CALENDARS tornano `family` al primo giro dell'ingest: nel
     RAG un chunk non dice da quale collezione viene, l'ingest si';
  2. siyuan: ogni documento prende il proprietario del suo taccuino secondo
     siyuan_notebook_owners (+ --siyuan-map), i non mappati vanno a --owner, e
     il taccuino Projects (SIYUAN_PROJECTS_NOTEBOOK_ID) e' rimappato a --owner
     nella tabella;
  3. i fatti DISTILLATI dai documenti spostati vengono cancellati per il
     proprietario precedente (--distilled purge, default, come fa ora l'ingest
     a ogni cambio di proprietario) oppure spostati (--distilled relabel);
     le candidature di distillazione in coda per il vecchio proprietario sono
     marcate `superseded`;
  4. doc_graph_cache prende il proprietario vero; i grafi vanno ricostruiti.

Se lo stesso documento esiste gia' sotto il proprietario nuovo, la copia vecchia
si CANCELLA invece di essere rietichettata (niente doppioni).

SICUREZZA
---------
DRY RUN per default: legge e stampa il piano, non scrive niente. --commit
esegue tutte le scritture in UNA transazione. Postgres via `docker exec psql`
(pattern di casa: il database mem0 non pubblica porte sull'host). I box dei
documenti SiYuan si leggono DENTRO eri-brain-api, che ha gia' URL e token: lo
script non vede e non stampa nessun segreto.

    python3 scripts/relabel-ownership.py                 # piano
    python3 scripts/relabel-ownership.py --commit        # esegue

Dopo il --commit: ricostruire i grafi (vedi l'ultima riga dell'output) e
lasciar girare l'ingest, che riscrive gli specchi Markdown sotto il
proprietario nuovo.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Dict, Iterable, List, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "packages"))
from brain_core import compat_env  # noqa: E402
from brain_core.scopes.labels import notebook_owner  # noqa: E402

# ERI_POSTGRES_CONTAINER (old: MEM0_PG_CONTAINER) or PG_CONTAINER; default: the repo compose name  # compat:old-name
PG_CONTAINER = (compat_env.get("ERI_POSTGRES_CONTAINER", "MEM0_PG_CONTAINER")  # compat:old-name
                or os.getenv("PG_CONTAINER")
                or "second_brain-postgres-1")
# An install whose container still has the old name sets MEM0_API_CONTAINER (docker exec ignores network aliases).  # compat:old-name
API_CONTAINER = compat_env.get("ERI_BRAIN_API_CONTAINER", "MEM0_API_CONTAINER", default="eri-brain-api")  # compat:old-name


# ── piano (puro, testato in tests/test_relabel_ownership.py) ───────────────

def plan_moves(rows: Iterable[Tuple[str, str]], target_of) -> Tuple[list, list]:
    """rows = [(doc_id, user)] distinti; target_of(doc_id, user) -> nuovo
    proprietario o None (lascia stare).

    Ritorna (relabel, delete): relabel = [(doc_id, da, a)] ; delete = [(doc_id,
    da, a)] quando `a` ha gia' una copia dello stesso documento."""
    have = {}
    for doc_id, user in rows:
        have.setdefault(doc_id, set()).add(user)
    relabel, delete = [], []
    for doc_id, user in sorted(set(rows)):
        new = target_of(doc_id, user)
        if not new or new == user:
            continue
        if new in have.get(doc_id, set()):
            delete.append((doc_id, user, new))
        else:
            relabel.append((doc_id, user, new))
            have[doc_id].add(new)
    return relabel, delete


def calendar_target(shared: str, owner: str):
    return lambda doc_id, user: owner if user == shared else None


def siyuan_target(boxes: Dict[str, str], mapping: Dict[str, str], owner: str):
    def _t(doc_id, user):
        raw = doc_id.split(":", 1)[1] if doc_id.startswith("siyuan:") else doc_id
        box = boxes.get(raw)
        if box is None:          # documento sparito da SiYuan: ci pensa l'ingest
            return None
        return notebook_owner(box, mapping, owner)
    return _t


def parse_map(items: List[str]) -> Dict[str, str]:
    out = {}
    for it in items or []:
        if "=" not in it:
            raise SystemExit(f"--siyuan-map vuole notebook_id=utente, non {it!r}")
        k, v = it.split("=", 1)
        out[k.strip()] = v.strip().lower()
    return out


def q(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def statements(source: str, relabel, delete, distilled: str) -> List[str]:
    out = []
    for doc_id, old, new in relabel:
        out.append("UPDATE eri_rag SET payload = jsonb_set(payload, '{user_id}', "
                   f"to_jsonb({q(new)}::text)) WHERE payload->>'source' = {q(source)} "
                   f"AND payload->>'doc_id' = {q(doc_id)} AND payload->>'user_id' = {q(old)};")
    for doc_id, old, _new in delete:
        out.append(f"DELETE FROM eri_rag WHERE payload->>'source' = {q(source)} "
                   f"AND payload->>'doc_id' = {q(doc_id)} AND payload->>'user_id' = {q(old)};")
    for doc_id, old, new in list(relabel) + list(delete):
        where = (f"payload->>'user_id' = {q(old)} AND payload->>'source' = {q(source)} "
                 f"AND payload->>'source_doc_id' = {q(doc_id)} AND payload->>'distilled' = 'true'")
        if distilled == "relabel":
            out.append("UPDATE mem0_memories SET payload = jsonb_set(payload, '{user_id}', "
                       f"to_jsonb({q(new)}::text)) WHERE {where};")
        else:
            out.append(f"DELETE FROM mem0_memories WHERE {where};")
        out.append("UPDATE distill_candidates SET status='superseded', updated_at=now() "
                   f"WHERE user_id = {q(old)} AND source = {q(source)} AND doc_id = {q(doc_id)} "
                   "AND status IN ('queued','failed');")
    return out


# ── I/O ─────────────────────────────────────────────────────────────────────

def sql(query: str) -> str:
    return subprocess.run(
        ["docker", "exec", "-i", PG_CONTAINER, "psql", "-U", "mem0", "-d", "mem0",
         "-t", "-A", "-F", "\t", "-v", "ON_ERROR_STOP=1"],
        input=query, capture_output=True, text=True, check=True).stdout


def rows(query: str) -> List[List[str]]:
    return [ln.split("\t") for ln in sql(query).splitlines() if ln.strip()]


_BOXES_PY = r'''
import json, os, httpx
u = os.environ.get("SIYUAN_URL", "http://siyuan:6806").rstrip("/")
h = {"Authorization": "Token " + os.environ.get("SIYUAN_TOKEN", "")}
out, off = {}, 0
while True:
    r = httpx.post(u + "/api/query/sql", headers=h, timeout=60, json={"stmt":
        "SELECT id, box FROM blocks WHERE type='d' ORDER BY id LIMIT 1000 OFFSET %d" % off})
    r.raise_for_status()
    page = r.json().get("data") or []
    out.update({d["id"]: d["box"] for d in page})
    if len(page) < 1000:
        break
    off += 1000
nb = httpx.post(u + "/api/notebook/lsNotebooks", headers=h, timeout=30, json={})
names = {n["id"]: n.get("name") or "" for n in ((nb.json().get("data") or {}).get("notebooks") or [])}
print(json.dumps({"boxes": out, "names": names,
                  "projects": os.environ.get("SIYUAN_PROJECTS_NOTEBOOK_ID", "")}))
'''


_NAMES: Dict[str, str] = {}

def siyuan_boxes() -> Tuple[Dict[str, str], str]:
    r = subprocess.run(["docker", "exec", "-i", API_CONTAINER, "python", "-"],
                       input=_BOXES_PY, capture_output=True, text=True, check=True)
    data = json.loads(r.stdout.strip().splitlines()[-1])
    _NAMES.update(data.get("names") or {})
    return data["boxes"], data["projects"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--commit", action="store_true", help="scrive (default: dry run)")
    ap.add_argument("--owner", default=os.getenv("BRAIN_DEFAULT_USER") or "owner",
                    help="utente primario (CALDAV_OWNER / SIYUAN_OWNER nuovi)")
    ap.add_argument("--shared", default=os.getenv("BRAIN_SHARED_SCOPE", "family"))
    ap.add_argument("--siyuan-map", action="append", default=[], metavar="NOTEBOOK=USER",
                    help="override della mappa taccuini (ripetibile)")
    ap.add_argument("--distilled", choices=["purge", "relabel"], default="purge")
    ap.add_argument("--skip-calendar", action="store_true")
    ap.add_argument("--skip-siyuan", action="store_true")
    a = ap.parse_args()
    owner, shared = a.owner.strip().lower(), a.shared.strip().lower()
    stmts: List[str] = []

    if not rows(f"SELECT 1 FROM brain_users WHERE user_id = {q(owner)}"):
        raise SystemExit(f"utente {owner!r} non esiste in brain_users")

    if not a.skip_calendar:
        cal = rows("SELECT DISTINCT payload->>'doc_id', payload->>'user_id' FROM eri_rag "
                   "WHERE payload->>'source' = 'calendar'")
        relabel, delete = plan_moves([tuple(r) for r in cal], calendar_target(shared, owner))
        print(f"calendar: {len(relabel)} documenti {shared} → {owner}, "
              f"{len(delete)} copie {shared} cancellate (gia' presenti sotto {owner})")
        stmts += statements("calendar", relabel, delete, a.distilled)

    if not a.skip_siyuan:
        boxes, projects = siyuan_boxes()
        mapping = {r[0]: r[1].strip().lower()
                   for r in rows("SELECT notebook_id, owner_id FROM siyuan_notebook_owners")}
        if projects and mapping.get(projects) != owner and projects not in parse_map(a.siyuan_map):
            print(f"siyuan: taccuino Projects {projects} {mapping.get(projects) or '(non mappato)'} → {owner}")
            stmts.append("INSERT INTO siyuan_notebook_owners(notebook_id, owner_id) "
                         f"VALUES ({q(projects)}, {q(owner)}) ON CONFLICT (notebook_id) "
                         "DO UPDATE SET owner_id = EXCLUDED.owner_id, updated_at = now();")
            mapping[projects] = owner
        for nb, u in parse_map(a.siyuan_map).items():
            stmts.append("INSERT INTO siyuan_notebook_owners(notebook_id, owner_id) "
                         f"VALUES ({q(nb)}, {q(u)}) ON CONFLICT (notebook_id) "
                         "DO UPDATE SET owner_id = EXCLUDED.owner_id, updated_at = now();")
            mapping[nb] = u
        per_box: Dict[str, int] = {}
        for b in boxes.values():
            per_box[b] = per_box.get(b, 0) + 1
        for b, n in sorted(per_box.items()):
            print(f"siyuan: taccuino {b} «{_NAMES.get(b, '?')}» ({n} documenti) → "
                  f"{notebook_owner(b, mapping, owner)}{'' if b in mapping else ' (non mappato)'}")
        siy = rows("SELECT DISTINCT payload->>'doc_id', payload->>'user_id' FROM eri_rag "
                   "WHERE payload->>'source' = 'siyuan'")
        relabel, delete = plan_moves([tuple(r) for r in siy], siyuan_target(boxes, mapping, owner))
        moves: Dict[str, int] = {}
        for _d, old, new in relabel + delete:
            moves[f"{old} → {new}"] = moves.get(f"{old} → {new}", 0) + 1
        print(f"siyuan: {len(relabel)} documenti rietichettati, {len(delete)} copie doppie "
              f"cancellate; {moves or 'nessuno spostamento'}")
        stmts += statements("siyuan", relabel, delete, a.distilled)
        for raw, box in boxes.items():
            stmts.append(f"UPDATE doc_graph_cache SET user_id = {q(notebook_owner(box, mapping, owner))} "
                         f"WHERE doc_id = {q(raw)} AND user_id IS DISTINCT FROM "
                         f"{q(notebook_owner(box, mapping, owner))};")

    # quanto pesano i fatti distillati che il piano tocca (lettura sola)
    affected = [s for s in stmts if s.startswith(("DELETE FROM mem0_memories",
                                                  "UPDATE mem0_memories"))]
    if affected:
        cnt = sum(int((rows("SELECT count(*) FROM mem0_memories WHERE "
                            + s.split(" WHERE ", 1)[1].rstrip(";")) or [["0"]])[0][0])
                  for s in affected)
        print(f"memorie distillate: {cnt} da {'cancellare' if a.distilled == 'purge' else 'spostare'}")

    if not a.commit:
        print(f"\nDRY RUN: {len(stmts)} istruzioni pronte, nessuna eseguita. "
              "Rilancia con --commit per applicarle.")
        return 0
    sql("BEGIN;\n" + "\n".join(stmts) + "\nCOMMIT;\n")
    print(f"\nFATTO: {len(stmts)} istruzioni in una transazione.")
    print("Poi: ricostruire i grafi per utente — "
          "POST /v1/graph/rebuild?user_id=<utente> su eri-brain-api (ogni utente del registro)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
