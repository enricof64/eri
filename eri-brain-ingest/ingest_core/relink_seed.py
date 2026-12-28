# SPDX-License-Identifier: MPL-2.0
"""Seed the ingest's own bookkeeping for documents whose index rows were relinked in place (docs/operate/rag-relink-source.md).

`rag-relink-source` moves the index rows to their new key. That saves the embedding. What decides whether the ingest READS a file
again (download, extraction, OCR of a scan) is kept elsewhere, under the OLD names:

* the state file, `nc:<doc_id>` -> {source_version (the etag), status, content_hash}: a file whose etag is unchanged is not even
  downloaded;
* the Markdown mirror, `<markdown>/[<user>/]<source>/<md5(doc_id)[:16]>.md`: a downloaded file whose hash is known is skipped
  before extraction only if its mirror file exists.

This module re-keys both from the relink BACKUP file (exactly what moved, with the user) and the mapping (the new etag), and
prepares the input of the native indexer's `eri-files relink-seed`. It never touches the index, never downloads, never deletes
a mirror file unless `prune-old` is asked, and everything it writes is listed in a private backup so `revert` can undo it.

    preflight  --mapping M [--source nextcloud]                        counts only: what the first pass would still read
    seed       --backup B [--backup B2] --mapping M [--stage6-out F]    dry run; `--apply --confirm seed --ingest-stopped` writes
    revert     LISTFILE [--apply]                                       removes what `seed` added
    prune-old  LISTFILE [--apply]                                       deletes the OLD mirror files of a seed (after the watch period)

The state file is read and written whole, like the ingest does: run `--apply` only with the ingest stopped (`--ingest-stopped`).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

OCR_EXT = {"pdf", "png", "jpg", "jpeg", "tif", "tiff", "webp", "bmp", "gif", "heic"}
DONE_STATUSES = ("ok", "empty", "skipped-small")


def _md5(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()


def mirror_path(markdown_dir: str, ingest_user: str, source: str, doc_id: str, user: str) -> str:
    """The same rule as `ingest_core.files.md_path` (a test keeps the two equal)."""
    user = user or ingest_user
    base = os.path.join(markdown_dir, source) if user == ingest_user else os.path.join(markdown_dir, user, source)
    return os.path.join(base, f"{_md5(str(doc_id))[:16]}.md")


def ext_of(doc_id: str) -> str:
    n = doc_id.rsplit("/", 1)[-1]
    return n.rsplit(".", 1)[-1].lower() if "." in n else ""


def load_state(path: str) -> dict:
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def load_mapping_by_new(path: str, to_source: str) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                v = json.loads(line)
            except ValueError:
                continue
            if isinstance(v, dict) and v.get("new_doc_id") and str(v.get("new_source") or to_source) == to_source:
                out.setdefault(v["new_doc_id"], v)
    return out


def load_moves(backups: List[str]) -> List[dict]:
    """Every document the relink moved: {old:{...keys}, new:{...keys}}, one per row group of the backup lines."""
    moves = []
    for b in backups:
        with open(b, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                rec = json.loads(line)
                for r in rec.get("rows", []):
                    moves.append({"old": r["old"], "new": r["new"]})
    return moves


# ── preflight ─────────────────────────────────────────────────────────────────

def _mirror_names(markdown_dir: str, source: str) -> set:
    names = set()
    roots = [os.path.join(markdown_dir, source)]
    try:
        for d in os.listdir(markdown_dir):
            p = os.path.join(markdown_dir, d, source)
            if os.path.isdir(p):
                roots.append(p)
    except OSError:
        pass
    for r in roots:
        try:
            names.update(os.listdir(r))
        except OSError:
            continue
    return names


def preflight(mapping: str, state_file: str, markdown_dir: str, source: str = "nextcloud") -> Dict[str, Any]:
    """Counts only. Reads the mapping, the state file and the NAMES of the mirror folders; opens no document.

    For each mapping entry that has an old href the ingest already processed (a state record), it says what the first pass after
    the relink would do WITHOUT seeding and WITH seeding."""
    state = load_state(state_file)
    mirror = _mirror_names(markdown_dir, source)
    c: Counter = Counter()
    for line in open(mapping, encoding="utf-8"):
        try:
            e = json.loads(line)
        except ValueError:
            c["bad_line"] += 1
            continue
        if str(e.get("source")) != source or not e.get("old_hrefs"):
            continue
        rec = next((state.get(f"nc:{h}") for h in e["old_hrefs"] if state.get(f"nc:{h}")), None)
        h0 = e["old_hrefs"][0]
        if rec is None:
            c["entries_never_processed"] += 1          # the ingest never kept a record: not a relink cost
            continue
        c["entries_with_state"] += 1
        ocr = ext_of(e.get("new_doc_id", h0)) in OCR_EXT
        status = rec.get("status", "ok")
        has_mirror = any(f"{_md5(h)[:16]}.md" in mirror for h in e["old_hrefs"])
        has_etag = bool(e.get("new_etag"))
        # WITHOUT seeding: new keys miss the state (download) and the mirror (extract, so OCR for scans) unless the status needs none
        if status in ("empty", "skipped-small"):
            c["without_seed_download"] += 1
        else:
            c["without_seed_download"] += 1
            c["without_seed_extract"] += 1
            c["without_seed_ocr"] += 1 if ocr else 0
        # WITH seeding
        if status == "extract-failed":
            c["with_seed_retry_failed_extract"] += 1
        elif status in ("empty", "skipped-small"):
            c["with_seed_" + ("no_download" if has_etag else "download_once")] += 1
        elif has_mirror:
            c["with_seed_" + ("no_download" if has_etag else "download_once_no_ocr")] += 1
        else:
            c["with_seed_download_and_extract"] += 1
            c["with_seed_ocr"] += 1 if ocr else 0
    return dict(sorted(c.items()))


# ── seed ──────────────────────────────────────────────────────────────────────

def _rewrite_front_matter(text: str, source: str, doc_id: str, user: str, h: str) -> str:
    if not text.startswith("---\n"):
        return text
    end = text.find("\n---\n", 4)
    if end < 0:
        return text
    head, body = text[4:end], text[end:]
    out = []
    for ln in head.split("\n"):
        if ln.startswith("source:"):
            ln = f"source: {source}"
        elif ln.startswith("doc_id:"):
            ln = f"doc_id: {json.dumps(doc_id)}"
        elif ln.startswith("user:"):
            ln = f"user: {user}"
        elif ln.startswith("content_hash:") and h:
            ln = f"content_hash: {h}"
        out.append(ln)
    return "---\n" + "\n".join(out) + body


def plan_seed(moves: List[dict], mapping: Dict[str, dict], state_file: str, markdown_dir: str, ingest_user: str) -> dict:
    state = load_state(state_file)
    c: Counter = Counter()
    st_add: List[Tuple[str, dict]] = []
    md_copy: List[Tuple[str, str, dict]] = []
    stage6: List[dict] = []
    for m in moves:
        o, n = m["old"], m["new"]
        ent = mapping.get(n["doc_id"], {})
        # state record
        if o["source"] == "nextcloud" and n["source"] == "nextcloud":
            rec = state.get(f"nc:{o['doc_id']}")
            nk = f"nc:{n['doc_id']}"
            if rec is None:
                c["state_no_old_record"] += 1
            elif nk in state:
                c["state_already_seeded"] += 1
            else:
                new = dict(rec)
                if ent.get("new_etag"):
                    new["source_version"] = ent["new_etag"]
                    new.pop("etag", None)
                    c["state_to_seed"] += 1
                else:
                    new["source_version"] = ""         # no known etag: the file is fetched once, but the record is kept
                    c["state_to_seed_without_etag"] += 1
                st_add.append((nk, new))
        # mirror file
        op = mirror_path(markdown_dir, ingest_user, o["source"], o["doc_id"], o["user_id"])
        np_ = mirror_path(markdown_dir, ingest_user, n["source"], n["doc_id"], n["user_id"])
        if not os.path.exists(op):
            c["mirror_missing"] += 1
        elif os.path.exists(np_):
            c["mirror_already_there"] += 1
        else:
            md_copy.append((op, np_, n))
            c["mirror_to_copy"] += 1
        if n["source"] == "files" and ent.get("space") and ent.get("file_id"):
            stage6.append({"space": ent["space"], "id": ent["file_id"], "doc_id": n["doc_id"],
                           "text_file": os.path.relpath(np_, markdown_dir)})
    return {"counts": dict(sorted(c.items())), "state": st_add, "mirror": md_copy, "stage6": stage6}


def apply_seed(plan: dict, state_file: str, markdown_dir: str, list_file: str) -> Dict[str, int]:
    """Writes the mirror copies and the state records; the list file (0600) is written FIRST."""
    res: Counter = Counter()
    fd = os.open(list_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)      # never overwrite an earlier list
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as lf:
        lf.write(json.dumps({"v": 1, "ts": int(time.time()), "state_keys": [k for k, _ in plan["state"]],
                             "mirror": [[o, n] for o, n, _ in plan["mirror"]]}) + "\n")
        lf.flush()
        os.fsync(lf.fileno())
    for o, n, k in plan["mirror"]:
        try:
            with open(o, encoding="utf-8") as f:
                text = f.read()
            text = _rewrite_front_matter(text, k["source"], k["doc_id"], k["user_id"], k.get("content_hash", ""))
            os.makedirs(os.path.dirname(n), mode=0o750, exist_ok=True)
            nfd = os.open(n, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o640)
            with os.fdopen(nfd, "w", encoding="utf-8") as f:
                f.write(text)
            res["mirror_copied"] += 1
        except FileExistsError:
            res["mirror_already_there"] += 1
        except OSError:
            res["mirror_failed"] += 1
    if plan["state"]:
        state = load_state(state_file)
        # a copy of the file as it was, next to the list (0600)
        bak = list_file + ".state.bak"
        bfd = os.open(bak, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.fchmod(bfd, 0o600)
        with os.fdopen(bfd, "w") as f:
            json.dump(state, f)
        for k, v in plan["state"]:
            if k not in state:
                state[k] = v
                res["state_seeded"] += 1
        tmp = state_file + ".tmp"
        tfd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
        with os.fdopen(tfd, "w") as f:
            json.dump(state, f)
        os.replace(tmp, state_file)
    return dict(res)


def revert(list_file: str, state_file: str, live: bool) -> Dict[str, int]:
    """Removes the NEW mirror files and the state keys a seed added (the OLD ones were never touched). Run it with the ingest
    stopped: a key the ingest rewrote since is removed too, and the ingest simply reads that file again."""
    res: Counter = Counter()
    rec = json.loads(open(list_file, encoding="utf-8").readline())
    for _o, n in rec.get("mirror", []):
        if os.path.exists(n):
            res["mirror_removed" if live else "mirror_to_remove"] += 1
            if live:
                os.unlink(n)
    state = load_state(state_file)
    keys = [k for k in rec.get("state_keys", []) if k in state]
    res["state_removed" if live else "state_to_remove"] += len(keys)
    if live and keys:
        for k in keys:
            state.pop(k, None)
        tmp = state_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, state_file)
    return dict(res)


def prune_old(list_file: str, live: bool) -> Dict[str, int]:
    res: Counter = Counter()
    rec = json.loads(open(list_file, encoding="utf-8").readline())
    for o, n in rec.get("mirror", []):
        if os.path.exists(o) and os.path.exists(n):          # never the old one unless the new one is there
            res["old_removed" if live else "old_to_remove"] += 1
            if live:
                os.unlink(o)
    return dict(res)


# ── command line ──────────────────────────────────────────────────────────────

def main(argv: Optional[List[str]] = None) -> int:
    from ingest_core import config
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preflight")
    p.add_argument("--mapping", required=True)
    p.add_argument("--source", default="nextcloud")
    s = sub.add_parser("seed")
    s.add_argument("--backup", action="append", required=True)
    s.add_argument("--mapping", required=True)
    s.add_argument("--to-source", default="")
    s.add_argument("--out-dir", default="")
    s.add_argument("--stage6-out", default="")
    s.add_argument("--apply", action="store_true")
    s.add_argument("--confirm", default="")
    s.add_argument("--ingest-stopped", action="store_true")
    for name in ("revert", "prune-old"):
        r = sub.add_parser(name)
        r.add_argument("listfile")
        r.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    md, sf = config.MARKDOWN_DIR, os.path.join(config.MARKDOWN_DIR, ".ingest-state.json")
    if a.cmd == "preflight":
        print(json.dumps({"mode": "preflight", **preflight(a.mapping, sf, md, a.source)}, indent=1))
        return 0
    if a.cmd == "revert":
        print(json.dumps(revert(a.listfile, sf, a.apply), indent=1))
        return 0
    if a.cmd == "prune-old":
        print(json.dumps(prune_old(a.listfile, a.apply), indent=1))
        return 0
    moves = load_moves(a.backup)
    to_source = a.to_source or (moves[0]["new"]["source"] if moves else "nextcloud")
    plan = plan_seed(moves, load_mapping_by_new(a.mapping, to_source), sf, md, config.INGEST_USER)
    out = {"mode": "apply" if a.apply else "dry_run", **plan["counts"], "stage6_lines": len(plan["stage6"])}
    if a.apply:
        if a.confirm != "seed" or not a.ingest_stopped:
            print("refused: --apply needs --confirm seed and --ingest-stopped (the state file is rewritten whole)", file=sys.stderr)
            return 2
        d = a.out_dir or os.path.join(md, ".relink")
        os.makedirs(d, mode=0o700, exist_ok=True)
        if plan["mirror"] or plan["state"]:
            lf = os.path.join(d, f"seed-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 10**9:09d}.list.jsonl")
            out["applied"] = apply_seed(plan, sf, md, lf)
            out["list_file"] = lf
        else:
            out["applied"] = {}
    if a.stage6_out:
        fd = os.open(a.stage6_out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for r in plan["stage6"]:
                f.write(json.dumps(r) + "\n")
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
