# SPDX-License-Identifier: MPL-2.0
"""Relink the indexed documents of one source to their new identity, in place (docs/operate/rag-relink-source.md).

At a migration of the file store (the old file server and the old document manager -> ERI Files) the index must keep
its vectors: the text did not change, so re-embedding (and re-reading with OCR) thousands of documents would only cost
days. What changes is the KEY a document is known under: `source`, `doc_id` (the href / path) and, only when asked,
`user_id`, `content_hash` and `pipeline_version`. This module rewrites that key on the existing rows.

What it does, and what it never does:

* It reads a MAPPING file (JSON lines, produced on the host by `scripts/files-relink-mapping.py` from a read-only copy of the
  ERI Files database): one entry per old identity -> new identity. It never reads a file's content.
* It matches each indexed document, in this order: by CONTENT HASH (when the entry carries the old hash and it is unique),
  then by the EXACT OLD HREF (the identity rows), then by PATH. A document that matches several different targets is
  `ambiguous`, one that matches nothing is `unmatched`; neither is touched.
* It never changes the text, the embedding or a chunk's other fields. It never re-owns a document: `user_id` stays as it is
  unless `allow_scope_change` is given; a document whose owner differs from the scope of its new place is counted
  (`scope_mismatch`) and skipped.
* Dry run by default: counts per user, plus a private report (mode 0600, no names: a short digest of the id and the file id).
* `apply` needs the exact source name, refuses while ingest jobs of the source are queued or running, and moves documents in
  batches, ONE TRANSACTION PER BATCH. Before each batch the old and the new key of every touched row are appended to the backup
  file (mode 0600, JSON lines, ids and keys only, no text). `revert` puts them back. Running it again finds nothing left to
  move: it is idempotent, and a crash is resumed by running it again.
* The same keys are moved in `ingest_tombstones` (a document deleted on purpose must not come back under the new source) and in
  `distill_candidates` (so a document is not distilled twice).

What lives outside the index and is NOT touched here: the Markdown mirror (`markdown/<source>/`, file names are a digest of the
doc_id), the autotag queue, and the ingest state file (`nc:<href>` keys). See the operating doc.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import unquote

SOURCE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,79}$")
BATCH_DEFAULT = 200
NC_PREFIX = "/remote.php/dav/files/"
KEYS = ("source", "user_id", "doc_id", "content_hash", "pipeline_version")


class RelinkError(Exception):
    """A refusal (bad input, unsafe state). The message is safe to print: never a title, a path or a document id."""


# ── mapping ───────────────────────────────────────────────────────────────────

def canon_href(h: str) -> str:
    """The percent-decoded form of an href: two hrefs that differ only by hex case or by an over-eager encoder are the same."""
    return unquote(h or "")


def href_path(source: str, doc_id: str) -> str:
    """The path inside the account (decoded) of a file-server href, '' for any other kind of id (`paperless:12`)."""
    d = canon_href(doc_id)
    if source == "nextcloud" and d.startswith(NC_PREFIX):
        rest = d[len(NC_PREFIX):]
        return rest.split("/", 1)[1] if "/" in rest else ""
    return ""


def href_account(doc_id: str) -> str:
    d = canon_href(doc_id)
    return d[len(NC_PREFIX):].split("/", 1)[0] if d.startswith(NC_PREFIX) else ""


@dataclass
class Entry:
    """One old identity -> one new identity. Every field is a plain string; nothing here is a person's content."""
    file_id: str                       # the new store's stable id of the file (not a path)
    source: str                        # old source
    old_hrefs: Tuple[str, ...]         # the exact old doc_ids this file was known under
    path: str                          # decoded path inside the space (for the path match)
    accounts: Tuple[str, ...]          # old accounts (namespaces) the path match is valid for; empty = any
    scope: str                         # user scope of the new place (space owner rule)
    new_source: str
    new_doc_id: str
    old_md5: str = ""                  # the old content_hash, when the producer could compute it
    new_content_hash: str = ""         # only when the next writer's hash must be adopted
    new_pipeline_version: str = ""


def load_mapping(path: str, source: str, to_source: str) -> Tuple[List[Entry], Counter]:
    """Read the JSON-lines mapping. Bad lines and entries of another source are counted and skipped."""
    out: List[Entry] = []
    c: Counter = Counter()
    try:
        fh = open(path, "r", encoding="utf-8")
    except OSError as e:
        raise RelinkError("the mapping file cannot be read") from e
    with fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                v = json.loads(line)
                if not isinstance(v, dict):
                    raise ValueError
            except ValueError:
                c["bad_line"] += 1
                continue
            if str(v.get("source", "")).lower() != source:
                c["other_source"] += 1
                continue
            new_source = str(v.get("new_source") or to_source).lower()
            if new_source != to_source:
                c["other_target"] += 1
                continue
            hrefs = v.get("old_hrefs") or ([v["old_href"]] if v.get("old_href") else [])
            if not v.get("file_id") or not v.get("new_doc_id") or not str(v.get("scope", "")).strip():
                c["incomplete"] += 1
                continue
            out.append(Entry(
                file_id=str(v["file_id"]), source=source, old_hrefs=tuple(str(h) for h in hrefs),
                path=canon_href(str(v.get("path") or "")).strip("/"),
                accounts=tuple(str(a) for a in (v.get("accounts") or [])),
                scope=str(v["scope"]).strip().lower(), new_source=new_source, new_doc_id=str(v["new_doc_id"]),
                old_md5=str(v.get("old_md5") or "").lower(), new_content_hash=str(v.get("new_content_hash") or ""),
                new_pipeline_version=str(v.get("new_pipeline_version") or "")))
    c["entries"] = len(out)
    return out, c


class _Index:
    def __init__(self, entries: Iterable[Entry]):
        self.by_md5: Dict[str, List[Entry]] = defaultdict(list)
        self.by_href: Dict[str, List[Entry]] = defaultdict(list)
        self.by_path: Dict[str, List[Entry]] = defaultdict(list)
        for e in entries:
            if e.old_md5:
                self.by_md5[e.old_md5].append(e)
            for h in e.old_hrefs:
                self.by_href[canon_href(h)].append(e)
            if e.path:
                self.by_path[e.path].append(e)


def _distinct(es: List[Entry]) -> List[Entry]:
    seen, out = set(), []
    for e in es:
        k = (e.file_id, e.new_doc_id)
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out


# ── planning ──────────────────────────────────────────────────────────────────

@dataclass
class Doc:
    user_id: str
    doc_id: str
    content_hash: str
    pipeline_version: str
    chunks: int = 1


@dataclass
class Move:
    old: Doc
    entry: Entry
    how: str
    new_user: str
    new_hash: str
    new_pv: str

    @property
    def new_key(self) -> Tuple[str, str, str]:
        return (self.new_user, self.entry.new_source, self.entry.new_doc_id)


@dataclass
class Plan:
    moves: List[Move] = field(default_factory=list)
    tomb_moves: List[Tuple[Tuple[str, str, str], Tuple[str, str, str]]] = field(default_factory=list)   # (user, source, doc_id) old -> new
    counts: Dict[str, Counter] = field(default_factory=lambda: defaultdict(Counter))   # user -> bucket -> n
    verdicts: List[Dict[str, str]] = field(default_factory=list)                        # for the private report

    def bump(self, user: str, bucket: str, doc: Optional[Doc] = None, file_id: str = "") -> None:
        self.counts[user][bucket] += 1
        if doc is not None:
            self.verdicts.append({"doc": digest(doc.user_id, doc.doc_id), "user": user, "bucket": bucket, "file_id": file_id})


def digest(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:12]


def _classify(doc: Doc, source: str, ix: _Index) -> Tuple[str, Optional[Entry]]:
    """(bucket, entry). Buckets: hash, identity, path, ambiguous, unmatched, changed."""
    cands = _distinct(ix.by_md5.get(doc.content_hash.lower(), [])) if doc.content_hash else []
    if len(cands) > 1:        # same text in several files: the exact href settles it, else it is a guess
        exact = [e for e in cands if any(canon_href(h) == canon_href(doc.doc_id) for h in e.old_hrefs)]
        cands = _distinct(exact)
        if len(cands) != 1:
            return "ambiguous", None
    if len(cands) == 1:
        return "hash", cands[0]
    ids = _distinct(ix.by_href.get(canon_href(doc.doc_id), []))
    if len(ids) > 1:
        return "ambiguous", None
    if len(ids) == 1:
        e = ids[0]
        if e.old_md5 and doc.content_hash and e.old_md5 != doc.content_hash.lower():
            return "changed", None       # the file is not the one that was indexed: leave it to the next ingest pass
        return "identity", e
    p = href_path(source, doc.doc_id)
    if p:
        pe = _distinct([e for e in ix.by_path.get(p, []) if not e.accounts or href_account(doc.doc_id) in e.accounts])
        if len(pe) > 1:
            return "ambiguous", None
        if len(pe) == 1:
            e = pe[0]
            if e.old_md5 and doc.content_hash and e.old_md5 != doc.content_hash.lower():
                return "changed", None
            return "path", e
    return "unmatched", None


def build_plan(docs: Iterable[Doc], entries: List[Entry], source: str, to_source: str,
               existing_targets: Optional[set] = None, allow_scope_change: bool = False,
               tombstones: Iterable[Tuple[str, str]] = (), existing_tombstones: Optional[set] = None) -> Plan:
    """Pure: no database. `existing_targets` is the set of (user, source, doc_id) already in the index under the NEW names."""
    ix = _Index(entries)
    plan = Plan()
    existing = existing_targets or set()
    claimed: Dict[Tuple[str, str, str], List[Move]] = defaultdict(list)
    for d in docs:
        bucket, e = _classify(d, source, ix)
        user = d.user_id
        if e is None:
            plan.bump(user, bucket, d)
            continue
        new_user = e.scope if allow_scope_change else user
        if e.scope != user and not allow_scope_change:
            plan.bump(user, "scope_mismatch", d, e.file_id)
            plan.counts[user][f"scope_mismatch_to_{e.scope}"] += 1
            continue
        m = Move(d, e, bucket, new_user, e.new_content_hash or d.content_hash, e.new_pipeline_version or d.pipeline_version)
        claimed[m.new_key].append(m)
    for key, ms in claimed.items():
        if len(ms) > 1:
            # Two documents want the same new key: a file seen through two namespaces (re-owning allowed) or a plain copy.
            # When exactly one of them already belongs to the owner of the new place, that one moves and the others are
            # counted as shared copies (left for the purge of the old source); otherwise nobody moves.
            own = [m for m in ms if m.old.user_id == m.new_user]
            if len(own) == 1:
                for m in ms:
                    if m is not own[0]:
                        plan.bump(m.old.user_id, "shared_copy", m.old, m.entry.file_id)
                ms = own
            else:
                for m in ms:
                    plan.bump(m.old.user_id, "duplicate_target", m.old, m.entry.file_id)
                continue
        m = ms[0]
        if key == (m.old.user_id, source, m.old.doc_id) and (m.new_hash, m.new_pv) == (m.old.content_hash, m.old.pipeline_version):
            plan.bump(m.old.user_id, "already_linked", m.old, m.entry.file_id)
            continue
        if key in existing:
            plan.bump(m.old.user_id, "target_exists", m.old, m.entry.file_id)
            continue
        plan.moves.append(m)
        plan.bump(m.old.user_id, "matched_by_" + m.how, m.old, m.entry.file_id)
    # Tombstones (documents a person deleted on purpose) have no row in the index, so the documents above cannot reach them:
    # they are matched on their own, by href or path only. Those of a document that moves are moved WITH it, not here.
    moving = {(m.old.user_id, m.old.doc_id) for m in plan.moves}
    taken = set(existing_tombstones or ())
    for user, doc_id in tombstones:
        if (user, doc_id) in moving:
            continue
        bucket, e = _classify(Doc(user, doc_id, "", "v1"), source, ix)
        if e is None or (e.scope != user and not allow_scope_change):
            plan.counts[user]["tombstones_unmatched"] += 1
            continue
        new = (e.scope if allow_scope_change else user, e.new_source, e.new_doc_id)
        if new in taken or new == (user, source, doc_id):
            plan.counts[user]["tombstones_target_exists"] += 1
            continue
        taken.add(new)
        plan.tomb_moves.append(((user, source, doc_id), new))
        plan.counts[user]["tombstones_to_move"] += 1
    return plan


def summary(plan: Plan) -> Dict[str, Any]:
    """Counts only: per user and in total."""
    total: Counter = Counter()
    per_user = {}
    for u, c in sorted(plan.counts.items()):
        per_user[u] = dict(sorted(c.items()))
        total.update({k: v for k, v in c.items() if not k.startswith("scope_mismatch_to_")})
    total["to_move"] = len(plan.moves)
    total["tombstones_to_move"] = len(plan.tomb_moves)
    return {"per_user": per_user, "total": dict(sorted(total.items()))}


# ── database ──────────────────────────────────────────────────────────────────

_PV = "COALESCE(payload->>'pipeline_version','v1')"
_CH = "COALESCE(payload->>'content_hash','')"


def load_docs(cur, source: str, user: str = "") -> List[Doc]:
    """The distinct (user, doc_id, hash, version) of one source: a document = one row here, whatever its chunk count."""
    sql = (f"SELECT payload->>'user_id', payload->>'doc_id', {_CH}, {_PV}, count(*) FROM eri_rag "
           "WHERE payload->>'source' = %s")
    args: list = [source]
    if user:
        sql += " AND payload->>'user_id' = %s"
        args.append(user)
    cur.execute(sql + " GROUP BY 1,2,3,4 ORDER BY 1,2", args)
    return [Doc(r[0] or "", r[1] or "", r[2] or "", r[3] or "v1", int(r[4])) for r in cur.fetchall() if r[1]]


def existing_targets(cur, to_source: str) -> set:
    cur.execute("SELECT DISTINCT payload->>'user_id', payload->>'doc_id' FROM eri_rag WHERE payload->>'source' = %s", (to_source,))
    return {(r[0] or "", to_source, r[1] or "") for r in cur.fetchall()}


def load_tombstones(cur, source: str, user: str = "") -> Tuple[List[Tuple[str, str]], set]:
    cur.execute("SELECT user_id, doc_id, source FROM ingest_tombstones WHERE source = ANY(%s)", ([source],))
    old = [(r[0], r[1]) for r in cur.fetchall() if not user or r[0] == user]
    return old, set()


def tombstone_targets(cur, to_source: str) -> set:
    cur.execute("SELECT user_id, source, doc_id FROM ingest_tombstones WHERE source = %s", (to_source,))
    return {(r[0], r[1], r[2]) for r in cur.fetchall()}


def pending_jobs(cur, sources: Iterable[str]) -> int:
    cur.execute("SELECT count(*) FROM ingest_jobs WHERE payload->>'source' = ANY(%s) AND status IN ('queued','running')",
                (list(sources),))
    return int((cur.fetchone() or (0,))[0] or 0)


def _lock(cur, user: str, source: str, doc_id: str) -> None:
    """The same advisory lock the ingest takes for one logical document: a relink and an ingest never interleave on it."""
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{user}\x1f{source}\x1f{doc_id}",))


def _patch(m: Move, to_source: str) -> Dict[str, str]:
    return {"source": to_source, "user_id": m.new_user, "doc_id": m.entry.new_doc_id,
            "content_hash": m.new_hash, "pipeline_version": m.new_pv}


def _old_keys(m: Move, source: str) -> Dict[str, str]:
    return {"source": source, "user_id": m.old.user_id, "doc_id": m.old.doc_id,
            "content_hash": m.old.content_hash, "pipeline_version": m.old.pipeline_version}


def open_private(path: str):
    """Append, mode 0600 whatever the umask."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.fchmod(fd, 0o600)
    return os.fdopen(fd, "a", encoding="utf-8")


def write_report(path: str, plan: Plan, meta: Dict[str, Any]) -> None:
    """The private mapping report: a digest of each document, its bucket and the new file id. No title, no path."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps({"meta": meta, "summary": summary(plan)}) + "\n")
        for v in plan.verdicts:
            f.write(json.dumps(v) + "\n")


def apply_plan(conn, plan: Plan, source: str, to_source: str, backup_path: str, batch: int = BATCH_DEFAULT) -> Dict[str, int]:
    """Move `plan.moves` in batches of `batch` documents, one transaction each. The backup line of a batch is on disk
    BEFORE its transaction commits; a revert only touches rows that still carry the NEW key, so a line written for a
    batch that then failed is harmless."""
    res: Counter = Counter()
    bf = open_private(backup_path)
    try:
        for i in range(0, len(plan.moves), max(1, batch)):
            part = plan.moves[i:i + batch]
            cur = conn.cursor()
            try:
                cur.execute("SELECT pg_advisory_xact_lock(hashtext('rag-relink'))")
                rec: Dict[str, Any] = {"v": 1, "ts": int(time.time()), "from": source, "to": to_source,
                                       "rows": [], "tombstones": [], "distill": []}
                todo: List[Tuple[Move, List[str]]] = []
                for m in part:
                    _lock(cur, m.old.user_id, source, m.old.doc_id)
                    _lock(cur, m.new_user, to_source, m.entry.new_doc_id)
                    cur.execute("SELECT 1 FROM eri_rag WHERE payload->>'source'=%s AND payload->>'user_id'=%s "
                                "AND payload->>'doc_id'=%s LIMIT 1", (to_source, m.new_user, m.entry.new_doc_id))
                    if cur.fetchone():
                        res["skipped_target_exists"] += 1
                        continue
                    cur.execute(f"SELECT id::text FROM eri_rag WHERE payload->>'source'=%s AND payload->>'user_id'=%s "
                                f"AND payload->>'doc_id'=%s AND {_CH}=%s AND {_PV}=%s FOR UPDATE",
                                (source, m.old.user_id, m.old.doc_id, m.old.content_hash, m.old.pipeline_version))
                    ids = [r[0] for r in cur.fetchall()]
                    if not ids:
                        res["skipped_gone"] += 1
                        continue
                    todo.append((m, ids))
                    rec["rows"].append({"ids": ids, "old": _old_keys(m, source), "new": _patch(m, to_source)})
                    _plan_side_tables(cur, m, source, to_source, rec)
                if not todo:
                    conn.rollback()
                    continue
                bf.write(json.dumps(rec) + "\n")
                bf.flush()
                os.fsync(bf.fileno())
                for m, ids in todo:
                    cur.execute("UPDATE eri_rag SET payload = payload || %s::jsonb WHERE id = ANY(%s::uuid[])",
                                (json.dumps(_patch(m, to_source)), ids))
                    res["chunks"] += cur.rowcount
                    res["documents"] += 1
                _apply_side_tables(cur, rec, res)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.close()
        for i in range(0, len(plan.tomb_moves), max(1, batch)):
            part = plan.tomb_moves[i:i + batch]
            cur = conn.cursor()
            try:
                cur.execute("SELECT pg_advisory_xact_lock(hashtext('rag-relink'))")
                rec = {"v": 1, "ts": int(time.time()), "from": source, "to": to_source, "rows": [], "distill": [], "tombstones": []}
                for old, new in part:
                    cur.execute("SELECT 1 FROM ingest_tombstones WHERE user_id=%s AND source=%s AND doc_id=%s", old)
                    if not cur.fetchone():
                        continue
                    cur.execute("SELECT 1 FROM ingest_tombstones WHERE user_id=%s AND source=%s AND doc_id=%s", new)
                    if cur.fetchone():
                        continue
                    rec["tombstones"].append({"old": list(old), "new": list(new)})
                if rec["tombstones"]:
                    bf.write(json.dumps(rec) + "\n")
                    bf.flush()
                    os.fsync(bf.fileno())
                    _apply_side_tables(cur, rec, res)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.close()
    finally:
        bf.close()
    return dict(res)


def _cand_keys(user: str, source: str, doc_id: str, h: str) -> Tuple[str, str]:
    logical = hashlib.sha256("\0".join([user, source, doc_id]).encode()).hexdigest()
    key = hashlib.sha256("\0".join([user, source, doc_id, h]).encode()).hexdigest()
    return logical, key


def _plan_side_tables(cur, m: Move, source: str, to_source: str, rec: Dict[str, Any]) -> None:
    new_id = m.entry.new_doc_id
    cur.execute("SELECT 1 FROM ingest_tombstones WHERE user_id=%s AND source=%s AND doc_id=%s", (m.old.user_id, source, m.old.doc_id))
    if cur.fetchone():
        cur.execute("SELECT 1 FROM ingest_tombstones WHERE user_id=%s AND source=%s AND doc_id=%s", (m.new_user, to_source, new_id))
        if not cur.fetchone():
            rec["tombstones"].append({"old": [m.old.user_id, source, m.old.doc_id], "new": [m.new_user, to_source, new_id]})
    cur.execute("SELECT id::text, content_hash, status FROM distill_candidates WHERE user_id=%s AND source=%s AND doc_id=%s",
                (m.old.user_id, source, m.old.doc_id))
    for cid, ch, st in cur.fetchall():
        nh = m.new_hash if ch == m.old.content_hash else ch
        nl, nk = _cand_keys(m.new_user, to_source, new_id, nh)
        cur.execute("SELECT 1 FROM distill_candidates WHERE candidate_key=%s", (nk,))
        if cur.fetchone():
            continue
        ol, ok = _cand_keys(m.old.user_id, source, m.old.doc_id, ch)
        rec["distill"].append({"id": cid, "old": {"user_id": m.old.user_id, "source": source, "doc_id": m.old.doc_id,
                                                   "content_hash": ch, "candidate_key": ok, "logical_key": ol},
                               "new": {"user_id": m.new_user, "source": to_source, "doc_id": new_id,
                                       "content_hash": nh, "candidate_key": nk, "logical_key": nl}})


def _apply_side_tables(cur, rec: Dict[str, Any], res: Counter) -> None:
    for t in rec["tombstones"]:
        cur.execute("UPDATE ingest_tombstones SET user_id=%s, source=%s, doc_id=%s WHERE user_id=%s AND source=%s AND doc_id=%s",
                    (*t["new"], *t["old"]))
        res["tombstones"] += cur.rowcount
    for d in rec["distill"]:
        n = d["new"]
        cur.execute("UPDATE distill_candidates SET user_id=%s, source=%s, doc_id=%s, content_hash=%s, candidate_key=%s, "
                    "logical_key=%s WHERE id=%s::uuid", (n["user_id"], n["source"], n["doc_id"], n["content_hash"],
                                                          n["candidate_key"], n["logical_key"], d["id"]))
        res["distill_candidates"] += cur.rowcount


def revert_file(conn, backup_path: str, live: bool) -> Dict[str, int]:
    """Put the old keys back. A row is restored only while it still carries the new key (so a revert is idempotent and never
    overwrites something changed since). `live=False` counts what would be restored."""
    res: Counter = Counter()
    try:
        fh = open(backup_path, "r", encoding="utf-8")
    except OSError as e:
        raise RelinkError("the backup file cannot be read") from e
    with fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError as e:
                raise RelinkError("the backup file is not valid") from e
            cur = conn.cursor()
            try:
                cur.execute("SELECT pg_advisory_xact_lock(hashtext('rag-relink'))")
                for r in rec.get("rows", []):
                    n, o = r["new"], r["old"]
                    cur.execute(f"SELECT count(*) FROM eri_rag WHERE id = ANY(%s::uuid[]) AND payload->>'source'=%s "
                                f"AND payload->>'user_id'=%s AND payload->>'doc_id'=%s AND {_CH}=%s AND {_PV}=%s",
                                (r["ids"], n["source"], n["user_id"], n["doc_id"], n["content_hash"], n["pipeline_version"]))
                    k = int(cur.fetchone()[0])
                    res["chunks"] += k
                    if live and k:
                        cur.execute("UPDATE eri_rag SET payload = payload || %s::jsonb WHERE id = ANY(%s::uuid[]) "
                                    "AND payload->>'source'=%s AND payload->>'doc_id'=%s AND payload->>'user_id'=%s",
                                    (json.dumps(o), r["ids"], n["source"], n["doc_id"], n["user_id"]))
                for t in rec.get("tombstones", []):
                    if live:
                        cur.execute("UPDATE ingest_tombstones SET user_id=%s, source=%s, doc_id=%s "
                                    "WHERE user_id=%s AND source=%s AND doc_id=%s", (*t["old"], *t["new"]))
                        res["tombstones"] += cur.rowcount
                    else:
                        res["tombstones"] += 1
                for d in rec.get("distill", []):
                    o = d["old"]
                    if live:
                        cur.execute("UPDATE distill_candidates SET user_id=%s, source=%s, doc_id=%s, content_hash=%s, "
                                    "candidate_key=%s, logical_key=%s WHERE id=%s::uuid AND candidate_key=%s",
                                    (o["user_id"], o["source"], o["doc_id"], o["content_hash"], o["candidate_key"],
                                     o["logical_key"], d["id"], d["new"]["candidate_key"]))
                        res["distill_candidates"] += cur.rowcount
                    else:
                        res["distill_candidates"] += 1
                if live:
                    conn.commit()
                else:
                    conn.rollback()
            except Exception:
                conn.rollback()
                raise
            finally:
                cur.close()
    return dict(res)


# ── entry point used by admin_cli ─────────────────────────────────────────────

def data_dir() -> str:
    d = os.getenv("BRAIN_RELINK_DIR") or "/data/kuzu/relink"
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def run(conn, source: str, to_source: str, mapping: str, user: str = "", apply: bool = False, confirm: str = "",
        batch: int = BATCH_DEFAULT, allow_scope_change: bool = False, out_dir: str = "") -> Dict[str, Any]:
    source, to_source, user = source.strip().lower(), to_source.strip().lower(), user.strip().lower()
    for s in (source, to_source):
        if not SOURCE_RE.match(s):
            raise RelinkError("source names must be plain identifiers")
    if source == to_source and not mapping:
        raise RelinkError("a mapping file is needed")
    if apply and confirm.strip().lower() != source:
        raise RelinkError("--apply needs --confirm <the exact FROM source name>")
    entries, mc = load_mapping(mapping, source, to_source)
    if not entries:
        raise RelinkError("the mapping holds no usable entry for this source")
    cur = conn.cursor()
    try:
        docs = load_docs(cur, source, user)
        ex = existing_targets(cur, to_source)
        jobs = pending_jobs(cur, {source, to_source})
        tombs, _ = load_tombstones(cur, source, user)
        tex = tombstone_targets(cur, to_source)
        conn.rollback()
    finally:
        cur.close()
    plan = build_plan(docs, entries, source, to_source, ex, allow_scope_change, tombs, tex)
    out_dir = out_dir or data_dir()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    report = os.path.join(out_dir, f"relink-{source}-to-{to_source}-{stamp}.report.jsonl")
    rep: Dict[str, Any] = {"mode": "apply" if apply else "dry_run", "from": source, "to": to_source,
                           "documents_in_index": len(docs), "mapping": dict(mc), "queued_ingest_jobs": jobs,
                           **summary(plan), "report_file": report}
    write_report(report, plan, {"from": source, "to": to_source, "ts": stamp, "mode": rep["mode"]})
    if not apply:
        return rep
    if jobs:
        raise RelinkError(f"{jobs} ingest job(s) of these sources are queued or running: switch the ingest source off and let the queue drain first")
    backup = os.path.join(out_dir, f"relink-{source}-to-{to_source}-{stamp}.backup.jsonl")
    rep["backup_file"] = backup
    rep["applied"] = apply_plan(conn, plan, source, to_source, backup, batch)
    return rep
