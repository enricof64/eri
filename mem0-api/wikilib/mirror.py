# SPDX-License-Identifier: AGPL-3.0-only
"""Nightly mirror between a wiki's vault folder and a plain folder (SPEC §806.10, «vault mirror»).

Opt-in (`WIKI_MIRROR_DIR` set), **dry run by default**, two-way, and conservative:

* a file changed on one side only is copied to the other; changed on both → **both survive**: the folder's copy is renamed
  `<name>.conflict-<hash8>.md` in the folder and the vault's text is written under the original name (the conflict file is
  not read back as a page);
* the base of the comparison is `.eri-mirror.json` in the folder (hash of each file at the last sync); no state = nothing is
  deleted, ever: a file missing on one side is copied, not removed;
* never on a FUSE mount (Unraid's `/mnt/user` share is shfs: SPEC house rule, two freezes): the target must be on a real
  filesystem, checked from `/proc/mounts`;
* only `.md` pages and allow-listed assets move; dot folders (`.obsidian`, `.git`, the trash) are left alone;
* the changes the folder brought in reach the index through the normal scan.
"""
from __future__ import annotations

import json
import os
import stat
from typing import Any, Dict, List, Optional

from . import fm
from .service import WikiError
from .transfer import asset_type
from .vault import FsVault, VaultError, clean_rel, sha, space_dir, wiki_dir

STATE = ".eri-mirror.json"
MAX_FILES = 5000


def is_fuse(path: str, mounts: Optional[str] = None) -> bool:
    """True when `path` lives on a FUSE filesystem (longest matching mount point wins)."""
    real = os.path.realpath(path)
    try:
        text = mounts if mounts is not None else open("/proc/mounts", encoding="utf-8").read()
    except OSError:
        return True                      # fail closed: a filesystem we cannot identify is treated as the forbidden kind
    best, kind = "", ""
    for ln in text.splitlines():
        parts = ln.split()
        if len(parts) < 3:
            continue
        mp = parts[1].replace("\\040", " ")
        if (real == mp or real.startswith(mp.rstrip("/") + "/")) and len(mp) >= len(best):
            best, kind = mp, parts[2]
    return kind.startswith("fuse") or real.startswith("/mnt/user/") or real == "/mnt/user"


def _local_files(root: str) -> Dict[str, bytes]:
    out: Dict[str, bytes] = {}
    for dp, dn, fns in os.walk(root, followlinks=False):
        dn[:] = [d for d in dn if not d.startswith(".") and not os.path.islink(os.path.join(dp, d))]
        for fn in fns:
            full = os.path.join(dp, fn)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if fn.startswith(".") or os.path.islink(full) or (".conflict-" in fn):
                continue
            if rel.endswith(".md") or asset_type(rel):
                if len(out) >= MAX_FILES:
                    return out
                try:
                    fd = os.open(full, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                except OSError:
                    continue
                with os.fdopen(fd, "rb") as f:
                    if stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                        out[rel] = f.read(21 * 1024 * 1024)
    return out


def _vault_files(vault, w_dir: str) -> Dict[str, bytes]:
    out: Dict[str, bytes] = {}
    for p in vault.listing(w_dir):
        rel = p[len(w_dir) + 1:]
        parts = rel.split("/")
        if any(x.startswith(".") for x in parts) or parts[0] in ("_views",):
            continue
        if rel.endswith(".md"):
            cur = vault.read(p)
            if cur is not None:
                out[rel] = cur[0].encode("utf-8")
        elif asset_type(rel) and hasattr(vault, "read_bytes"):
            b = vault.read_bytes(p)
            if b is not None:
                out[rel] = b
    return out


def mirror(vault: FsVault, space: str, slug: str, base_dir: str, *, dry_run: bool = True,
           mounts: Optional[str] = None) -> Dict[str, Any]:
    if not base_dir:
        raise WikiError(404, "wiki.mirror_off", "the mirror is not configured (WIKI_MIRROR_DIR)")
    if is_fuse(base_dir, mounts):
        raise WikiError(422, "wiki.mirror_fuse", "the mirror folder is on a FUSE share (shfs): refused, use a real disk path")
    w_dir = wiki_dir(space, slug)
    target = os.path.join(os.path.realpath(base_dir), space_dir(space), slug)
    if os.path.realpath(target) != target and os.path.lexists(target):
        raise WikiError(422, "wiki.mirror_path", "the mirror path is a link")
    _safe_base = os.path.realpath(base_dir)
    os.makedirs(_safe_base, exist_ok=True)
    _safe_dir(_safe_base, os.path.join(target, STATE))
    state_path = os.path.join(target, STATE)
    try:
        base: Dict[str, str] = json.load(open(state_path, encoding="utf-8")).get("files", {})
    except (OSError, ValueError):
        base = {}
    first = not base
    v, f = _vault_files(vault, w_dir), _local_files(target)
    plan: Dict[str, List[str]] = {"to_folder": [], "to_vault": [], "conflicts": [], "same": []}
    for rel in sorted(set(v) | set(f)):
        hv = sha(v[rel].decode("utf-8", "replace")) if rel in v and rel.endswith(".md") else (
            __import__("hashlib").sha256(v[rel]).hexdigest() if rel in v else "")
        hf = __import__("hashlib").sha256(f[rel]).hexdigest() if rel in f else ""
        if rel.endswith(".md") and rel in f:
            hf = sha(f[rel].decode("utf-8", "replace"))
        hb = base.get(rel, "")
        if hv == hf:
            plan["same"].append(rel)
        elif rel not in f:
            plan["to_folder"].append(rel)                 # never a deletion: a missing file is copied back
        elif rel not in v:
            plan["to_vault"].append(rel)
        elif hf == hb:
            plan["to_folder"].append(rel)
        elif hv == hb:
            plan["to_vault"].append(rel)
        else:
            plan["conflicts"].append(rel)
    report = {"dry_run": dry_run, "target": target, "first_run": first,
              **{k: (len(x) if k == "same" else x[:200]) for k, x in plan.items()}}
    if dry_run:
        return report
    for rel in plan["to_folder"]:
        _write(os.path.join(target, rel), v[rel], target)
    for rel in plan["to_vault"]:
        try:
            clean_rel(rel)
            if rel.endswith(".md"):
                vault.write(f"{w_dir}/{rel}", f[rel].decode("utf-8", "replace"))
            else:
                vault.write_bytes(f"{w_dir}/{rel}", f[rel])
        except VaultError:
            report.setdefault("skipped", []).append(rel)
    for rel in plan["conflicts"]:
        keep = os.path.join(target, rel[:-3] + f".conflict-{sha(f[rel].decode('utf-8', 'replace'))[:8]}.md") \
            if rel.endswith(".md") else os.path.join(target, rel + ".conflict")
        _write(keep, f[rel], target)
        _write(os.path.join(target, rel), v[rel], target)
    new_state = {}
    for rel in set(v) | set(f):
        src = v.get(rel) if rel in plan["to_folder"] or rel in plan["conflicts"] else f.get(rel, v.get(rel))
        if src is not None:
            new_state[rel] = sha(src.decode("utf-8", "replace")) if rel.endswith(".md") else __import__("hashlib").sha256(src).hexdigest()
    _write(state_path, json.dumps({"files": new_state}, indent=1).encode(), target)
    return report


def _safe_dir(root: str, path: str) -> str:
    """Create the folders of `path` under `root` one component at a time, refusing any link on the way (FsVault's rule)."""
    rel = os.path.relpath(os.path.dirname(path), root)
    cur = root
    for part in ([] if rel == "." else rel.split(os.sep)):
        cur = os.path.join(cur, part)
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            os.mkdir(cur, 0o750)
            continue
        if not stat.S_ISDIR(st.st_mode):             # a symlink (or a file) where a folder must be
            raise WikiError(422, "wiki.mirror_path", "the mirror folder contains a link or a file where a folder is expected")
    return cur


def _write(path: str, data: bytes, root: Optional[str] = None) -> None:
    root = root or os.path.dirname(path)
    if os.path.relpath(path, root).startswith(".."):
        raise WikiError(422, "wiki.mirror_path", "the path leaves the mirror folder")
    d = _safe_dir(root, path)
    if os.path.islink(path):
        raise WikiError(422, "wiki.mirror_path", "the mirror path is a link")
    tmp = os.path.join(d, f".tmp-{os.getpid()}-{os.urandom(6).hex()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o640)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


__all__ = ["mirror", "is_fuse", "fm"]
