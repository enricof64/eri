# SPDX-License-Identifier: MPL-2.0
"""ERI Files exporter for scripts/eri-export.py (kind `python`). The tree on disk is the primary store, so the export is
the tree itself: a copy of the spaces one person can read, an index of what was copied, and nothing from `.eri/`
(index, versions, trash, text cache, snapshots, upload staging: internals the server rebuilds).

    "files-alice": {"kind": "python", "path": "/opt/eri-export/files.py", "opaque": ["spaces"],
                    "scope": {"owner": "alice"},
                    "options": {"volume": "/srv/eri-files", "person": "alice",
                                "spaces": ["alice", "family"]},
                    "restore": ["python3", "-I", "/opt/eri-export/files.py", "restore", "--target", "/srv/restore/spaces"]}

`spaces` is the list of spaces that person can read (a name under `<volume>/spaces/`, or an object `{name: directory}`
for a space kept at an explicit directory). One module entry per person: never mix people in one folder. The person's files
are listed under `opaque` so the host hashes them and never parses them (a person's own `.json` may be anything).

Copies are reflinks where the filesystem has them, else real copies; never hardlinks (a program writing in place into the
live tree would change the export behind the manifest). Symbolic links and names that start with `.eri` are not copied.
The same file also runs as the restore hook: `files.py restore --target DIR` (dry run unless ERI_EXPORT_APPLY=1).
"""
from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _exporthelp as H  # noqa: E402

SPACE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def internal(name: str) -> bool:
    return name.startswith(".eri") or name.endswith(".eri-part")


def space_dirs(options: dict) -> dict:
    vol = options.get("volume")
    spaces = options.get("spaces")
    if not spaces:
        raise H.fail("no spaces listed for this person")
    mapping = spaces if isinstance(spaces, dict) else {s: None for s in spaces}
    out = {}
    for name, d in mapping.items():
        if not isinstance(name, str) or not SPACE_RE.match(name):
            raise H.fail("a space name is not allowed")
        if d is None:
            if not vol or not os.path.isdir(vol):
                raise H.fail("volume folder missing")
            d = os.path.join(vol, "spaces", name)
            if os.path.realpath(d) != os.path.join(os.path.realpath(vol), "spaces", name):
                raise H.fail("a space folder resolves outside the volume")
        if not os.path.isdir(d):
            raise H.fail("a space folder is missing")
        out[name] = d
    return out


def walk(root: str):
    """Regular files under root as (relative POSIX path, skipped_symlink_count) pairs: skips internals and symlinks."""
    files, links = [], 0
    for dirpath, dirs, names in os.walk(root):
        keep = []
        for d in sorted(dirs):
            full = os.path.join(dirpath, d)
            if internal(d):
                continue
            if os.path.islink(full):
                links += 1
                continue
            keep.append(d)
        dirs[:] = keep
        for n in sorted(names):
            full = os.path.join(dirpath, n)
            if internal(n):
                continue
            if os.path.islink(full) or not os.path.isfile(full):
                links += 1
                continue
            files.append(os.path.relpath(full, root).replace(os.sep, "/"))
    return files, links


def export(out: str, options: dict) -> dict:
    person = str(options.get("person") or "")
    if not person:
        raise H.fail("option 'person' is needed (it labels the index rows)")
    rows, how, links = [], {"reflink": 0, "copy": 0}, 0
    for space, d in sorted(space_dirs(options).items()):
        rels, n_links = walk(d)
        links += n_links
        for rel in rels:
            dst = os.path.join(out, "spaces", space, rel)
            how[H.clone_or_copy(os.path.join(d, rel), dst)] += 1
            rows.append({"owner": person, "space": space, "path": rel, "bytes": os.path.getsize(dst),
                         "sha256": H.sha256_file(dst)})
    with open(os.path.join(out, "files-index.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    with open(os.path.join(out, "export-notes.json"), "w", encoding="utf-8") as f:
        json.dump({"copied": len(rows), "reflinks": how["reflink"], "plain_copies": how["copy"],
                   "skipped_symlinks_or_specials": links,
                   "left_out": "names starting with .eri and *.eri-part (server internals)"}, f, indent=1, sort_keys=True)
    return {"records": len(rows), "version": "1"}


# ------------------------------------------------------------------ restore hook
def restore(target: str, apply: bool, module_dir: str) -> int:
    """Put the exported files back under TARGET/<space>/. Never overwrites a file that exists and differs (counted, exit 1)."""
    idx = os.path.join(module_dir, "files-index.jsonl")
    todo = same = differ = 0
    with open(idx, encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    for r in rows:
        src = os.path.join(module_dir, "spaces", r["space"], r["path"])
        dst = os.path.join(target, r["space"], r["path"])
        if not SPACE_RE.match(r["space"]) or ".." in r["path"].split("/") or r["path"].startswith("/"):
            print("restore: a path in the index is not allowed", file=sys.stderr)
            return 2
        if os.path.lexists(dst):
            if os.path.isfile(dst) and not os.path.islink(dst) and H.sha256_file(dst) == r["sha256"]:
                same += 1
            else:
                differ += 1
            continue
        todo += 1
        if apply:
            H.clone_or_copy(src, dst)
    print(f"files restore ({'APPLY' if apply else 'dry run'}): {len(rows)} files in the export, {same} already there, "
          f"{todo} {'restored' if apply else 'would be restored'}, {differ} differ and are left untouched")
    if apply:
        print("next: let the server index the restored folders (eri-files scan / adopt)")
    return 1 if differ else 0


def main(argv: list) -> int:
    if not argv or argv[0] != "restore":
        print("usage: files.py restore --target DIR   (run by eri-export.py restore)", file=sys.stderr)
        return 2
    if "--target" not in argv or len(argv) < argv.index("--target") + 2:
        print("restore: --target DIR is needed", file=sys.stderr)
        return 2
    target = argv[argv.index("--target") + 1]
    mod, apply = H.hook_env()
    return restore(target, apply, mod)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
