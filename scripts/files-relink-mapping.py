#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Build the mapping file for `rag-relink-source` (docs/operate/rag-relink-source.md) from a COPY of the ERI Files database.

    files-relink-mapping.py --db COPY-of-meta.sqlite --writer ingest|stage6 --out FILE
                            [--compat-file compat.json] [--md5-file identities.jsonl] [--doc-id-prefix /files]
                            [--migrate-state STATE.jsonl --migrate-account ACCOUNT]

Run it on the host, on a snapshot copy (`eri-files snapshot`, or a plain file copy taken while the server is stopped): the
database is opened read-only (`mode=ro`) and the live file is never opened. Output: JSON lines, mode 0600, ids and paths
(it is PRIVATE: keep it out of any repository). The paths are in it because the old hrefs are paths; the summary printed on
stdout is counts only.

`--writer` says who writes the index after the switch, which decides the new key:

* `ingest`  the Python ingest reading the ERI Files compat root. Source stays `nextcloud`, the new doc_id is the compat href
            `/remote.php/dav/files/<account>/<path>` (one entry per account that sees the file: its home alias and every mount),
            hash and pipeline version stay as they are. Needs `--compat-file` (the file the server reads as
            ERI_FILES_COMPAT_FILE).
* `stage6`  the native indexer (ERI_FILES_STAGE6). Source `files`, doc_id `<prefix>/<scope>/<encoded path>`, and the entry
            carries the hash and pipeline version the indexer sends (`blake3 hex`, `files-v1`) so that its first pass finds the
            document "unchanged" instead of re-embedding it. Every old identity of the item (any source) is listed.

`--migrate-state` is the state file of the bulk copy (`eri-files-migrate`): it records, for every file copied, the OLD path (relative to
the account's root) and where it went (`space`, `dest`). With `--migrate-account` (the old account that copy read) each record becomes an
old href `/remote.php/dav/files/<account>/<encoded old path>` of the new item. Without it the only old hrefs are the `doc_identity`
rows, which the bulk copy does not write (measured on the 27/12 snapshot: none), so almost nothing would match by identity.
The state file holds names: it is read, never printed or copied.

`--md5-file` is a JSON-lines file with `{"href": ..., "content_md5": ...}` (the `--identities-out` file of the document-manager
import has exactly that): it supplies the OLD content hash, which makes the hash match and the "file changed" check possible.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict

NC_PREFIX = "/remote.php/dav/files/"
RAW = set(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.~()/:@")


def encode_path(path: str) -> str:
    """Nextcloud (sabre/dav) href encoding: the raw set above, every other byte as lowercase %xx
    (the same rule as rust/crates/eri-files-core/src/nchref.rs)."""
    return "".join(chr(b) if b in RAW else "%%%02x" % b for b in path.encode("utf-8"))


def owner_of_href(href: str) -> str:
    return href[len(NC_PREFIX):].split("/", 1)[0] if href.startswith(NC_PREFIX) else ""


def open_ro(path: str) -> sqlite3.Connection:
    # URI form, read-only, no WAL side files created next to the copy
    return sqlite3.connect("file:" + path + "?mode=ro&immutable=1", uri=True)


def load_tree(db: sqlite3.Connection):
    """(items, spaces): live items by id and the spaces by id. A path is built from the parent chain, root excluded."""
    spaces = {r[0]: {"name": r[1], "scope": r[2]} for r in db.execute("SELECT id,name,scope FROM space")}
    items = {r[0]: {"parent": r[1], "name": r[2], "dir": bool(r[3]), "space": r[4], "hash": r[5], "uid": r[6],
                    "policy": r[7], "rev": r[8], "mtime": r[9]}
             for r in db.execute("SELECT id,parent,name,is_dir,space,hash,uid,index_policy,content_rev,mtime_ns FROM item WHERE deleted=0")}
    return items, spaces


def comps_of(items, iid):
    out, cur, guard = [], iid, 0
    while cur and guard < 4096:
        it = items.get(cur)
        if it is None or it["parent"] == 0:
            break
        out.append(it["name"])
        cur = it["parent"]
        guard += 1
    return list(reversed(out))


def etag_of(it) -> str:
    """The WebDAV etag the server serves (Meta::etag): `<content_rev>-<first 8 bytes of the hash, hex>`."""
    return f"{it['rev']}-{it['hash'][:8].hex()}" if it["hash"] else f"{it['rev']}-m{it['mtime']:x}"


def uid_str(b: bytes) -> str:
    h = b.hex()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", required=True)
    ap.add_argument("--writer", choices=("ingest", "stage6"), required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--compat-file", default="")
    ap.add_argument("--md5-file", default="")
    ap.add_argument("--doc-id-prefix", default="/files")
    ap.add_argument("--migrate-state", default="")
    ap.add_argument("--migrate-account", default="")
    a = ap.parse_args(argv)
    if bool(a.migrate_state) != bool(a.migrate_account):
        print("refused: --migrate-state and --migrate-account go together", file=sys.stderr)
        return 2
    if a.writer == "ingest" and not a.compat_file:
        print("refused: --writer ingest needs --compat-file", file=sys.stderr)
        return 2
    compat = json.load(open(a.compat_file)) if a.compat_file else {}
    aliases = defaultdict(list)                       # space name -> accounts whose home it is
    for acc, sp in (compat.get("aliases") or {}).items():
        aliases[sp].append(acc)
    mounts = compat.get("mounts") or []
    md5 = {}
    if a.md5_file:
        for line in open(a.md5_file, encoding="utf-8"):
            try:
                v = json.loads(line)
            except ValueError:
                continue
            if v.get("href") and v.get("content_md5"):
                md5[v["href"]] = v["content_md5"]
    db = open_ro(a.db)
    items, spaces = load_tree(db)
    ident = defaultdict(list)                         # item id -> [(source, owner, href)]
    for iid, src, owner, href in db.execute("SELECT item,source,owner,href FROM doc_identity WHERE state='indexed'"):
        ident[iid].append((src, owner, href))
    stats: Counter = Counter()
    stats["identities_total"] = sum(len(v) for v in ident.values())
    stats["identities_without_live_item"] = sum(len(v) for k, v in ident.items() if k not in items)
    if a.migrate_state:
        by_space = {s["name"]: i for i, s in spaces.items()}
        at = {}                                       # (space id, path in the space) -> item id
        for iid, it in items.items():
            if not it["dir"]:
                at[(it["space"], "/".join(comps_of(items, iid)))] = iid
        for line in open(a.migrate_state, encoding="utf-8"):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("t") != "f" or r.get("st") != "done":
                continue
            sid = by_space.get(r.get("space"))
            iid = at.get((sid, r.get("dest", "")))
            if iid is None:
                stats["state_records_unresolved"] += 1
                continue
            ident[iid].append(("nextcloud", a.migrate_account, NC_PREFIX + a.migrate_account + "/" + encode_path(r["k"])))
            stats["state_records_attached"] += 1
    fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    out = os.fdopen(fd, "w", encoding="utf-8")
    with out:
        for iid, it in items.items():
            if it["dir"]:
                continue
            sp = spaces.get(it["space"])
            if sp is None:
                continue
            comps = comps_of(items, iid)
            if not comps:
                continue
            ids = ident.get(iid, [])
            nobrain = it["policy"] not in ("index", None, "")
            if nobrain:
                stats["items_not_indexed_by_policy"] += 1
            sources = {s for s, _, _ in ids} | {"nextcloud"}      # `nextcloud` also without an identity row: the path match
            for source in sorted(sources):
                hrefs = [h for s, _, h in ids if s == source]
                if a.writer == "ingest":
                    if source != "nextcloud":
                        stats["skipped_source_without_python_writer"] += 1
                        continue
                    views = []                                   # (account, path inside the account)
                    for acc in aliases.get(sp["name"], []):
                        views.append((acc, comps))
                    for m in mounts:
                        at, to = [x for x in m["at"].split("/") if x], [x for x in m.get("to", "").split("/") if x]
                        if m["space"] == sp["name"] and comps[:len(to)] == to:
                            views.append((m["alias"], at + comps[len(to):]))
                    if not views:
                        stats["no_account_for_space"] += 1
                        continue
                    for acc, p in views:
                        rec = {"file_id": uid_str(it["uid"]), "space": sp["name"], "new_etag": etag_of(it), "source": source,
                               "scope": sp["scope"], "path": "/".join(p), "accounts": [acc],
                               "old_hrefs": [h for h in hrefs if owner_of_href(h) == acc],
                               "new_source": "nextcloud",
                               "new_doc_id": NC_PREFIX + acc + "/" + encode_path("/".join(p))}
                        for h in rec["old_hrefs"]:
                            if h in md5:
                                rec["old_md5"] = md5[h]
                        out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        stats["entries"] += 1
                else:
                    if not it["hash"]:
                        stats["no_hash"] += 1
                        continue
                    rec = {"file_id": uid_str(it["uid"]), "space": sp["name"], "new_etag": etag_of(it), "source": source,
                           "scope": sp["scope"], "path": "/".join(comps),
                           "old_hrefs": hrefs, "new_source": "files",
                           "new_doc_id": f"{a.doc_id_prefix}/{sp['scope']}/{encode_path('/'.join(comps))}",
                           "new_content_hash": it["hash"].hex(), "new_pipeline_version": "files-v1"}
                    for h in hrefs:
                        if h in md5:
                            rec["old_md5"] = md5[h]
                    out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    stats["entries"] += 1
    print(json.dumps({"writer": a.writer, "out": a.out, **dict(stats)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
