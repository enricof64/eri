# SPDX-License-Identifier: MPL-2.0
"""Contacts and calendar exporter for scripts/eri-export.py (kind `python`): the plain-file mirror of eri-pim
(`docs/dev/eri-pim.md`, "Plain-file mirror"), cut down to ONE person.

    "contacts-calendar-alice": {"kind": "python", "path": "/opt/eri-export/pim.py",
        "options": {"mirror_dir": "/srv/eri-pim/export", "owner": "alice"},
        "restore": ["python3", "-I", "/opt/eri-export/pim.py", "restore", "--pim-bin", "/usr/local/bin/eri-pim"]}

What it writes: `addressbooks/<owner>/...` (`.vcf`, one card per file, plus `original/` and `_all.vcf`), `calendars/<owner>/...`
(`.ics`, plus `_all.ics`), the person's `brain-data/<owner>.json` when the mirror has one, a root `manifest.json` filtered to
those collections (so `eri-pim rebuild` can read the folder), and `contacts-calendar.zip`: the same tree as one
deterministic zip that Apple, Android and desktop apps import. The owner's name is a folder under the mirror: the mirror is
copied, never regenerated, and nothing of another person is read.

The export fails (and leaves nothing) when an address book's `_all.vcf` does not hold as many cards as the book has card files:
that is a mirror still catching up with its database, and an incomplete copy must not look complete.
The same file runs as the restore hook: `pim.py restore --pim-bin eri-pim` calls `eri-pim rebuild contacts-calendar.zip` (the module folder when there is no zip: the zip would
be an unlisted orphan file for it), with
`--dry-run` unless ERI_EXPORT_APPLY=1. `rebuild` only fills an EMPTY database and reads its connection from the service's own
environment.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _exporthelp as H  # noqa: E402

OWNER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")


def _tree(mirror: str, owner: str) -> dict:
    """The person's files as {relative path: bytes}. Refuses symlinks."""
    files = {}
    for kind in ("addressbooks", "calendars"):
        root = os.path.join(mirror, kind, owner)
        if not os.path.isdir(root):
            continue
        for dirpath, dirs, names in os.walk(root):
            for n in dirs + names:
                if os.path.islink(os.path.join(dirpath, n)):
                    raise H.fail("symbolic link in the mirror")
            for n in names:
                full = os.path.join(dirpath, n)
                files[os.path.relpath(full, mirror).replace(os.sep, "/")] = open(full, "rb").read()
    return files


def _filtered_root(mirror: str, owner: str, files: dict) -> dict:
    p = os.path.join(mirror, "manifest.json")
    if not os.path.isfile(p):
        raise H.fail("the mirror has no root manifest.json")
    try:
        root = json.load(open(p, encoding="utf-8"))
        cols = root["collections"]
        brain = root.get("brain_data", [])
    except (ValueError, KeyError, TypeError):
        raise H.fail("the mirror's root manifest has an unexpected shape") from None
    if not (isinstance(cols, list) and all(isinstance(c, str) for c in cols)
            and isinstance(brain, list) and all(isinstance(b, dict) for b in brain)):
        raise H.fail("the mirror's root manifest has an unexpected shape")
    mine = [c for c in cols if c.startswith((f"addressbooks/{owner}/", f"calendars/{owner}/"))]
    mine_brain = [b for b in brain if str(b.get("scope", "")).lower() == owner.lower()]
    for b in mine_brain:
        f = str(b.get("file", ""))
        if not H_safe(f) or not f.startswith("brain-data/"):
            raise H.fail("unsafe brain-data path in the mirror's manifest")
        bp = os.path.join(mirror, f)
        if os.path.isfile(bp) and not os.path.islink(bp):
            files[f] = open(bp, "rb").read()
    missing = [c for c in mine if f"{c}/manifest.json" not in files]
    if missing:
        raise H.fail("a collection listed in the mirror's manifest is missing")
    root = dict(root)
    root["collections"], root["brain_data"] = mine, mine_brain
    return root


def H_safe(rel: str) -> bool:
    return bool(rel) and not rel.startswith("/") and "\\" not in rel and ".." not in rel.split("/")


def _check_books(files: dict) -> None:
    books = {}
    for path in files:
        m = re.match(r"^(addressbooks/[^/]+/[^/]+)/(.+)$", path)
        if not m:
            continue
        b, rest = m.groups()
        d = books.setdefault(b, {"cards": 0, "all": None})
        if rest == "_all.vcf":
            d["all"] = len(re.findall(rb"^BEGIN:VCARD\s*$", files[path], re.M))
        elif rest.endswith(".vcf") and "/" not in rest:
            d["cards"] += 1
    for b, d in books.items():
        if d["all"] is not None and d["all"] != d["cards"]:
            raise H.fail("an address book's _all.vcf and its card files disagree: the mirror is not caught up")


def deterministic_zip(files: dict) -> bytes:
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(files):
            zi = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o600 << 16
            z.writestr(zi, files[path])
    return buf.getvalue()


def export(out: str, options: dict) -> dict:
    mirror, owner = options.get("mirror_dir"), str(options.get("owner") or "")
    if not mirror or not os.path.isdir(mirror):
        raise H.fail("mirror folder missing")
    if not OWNER_RE.match(owner):
        raise H.fail("option 'owner' is missing or not allowed")
    files = _tree(mirror, owner)
    if not files:
        raise H.fail("the mirror holds nothing for this owner")
    root = _filtered_root(mirror, owner, files)
    files["manifest.json"] = json.dumps(root, indent=1, sort_keys=True).encode()
    _check_books(files)
    for path, data in sorted(files.items()):
        H.write_private(os.path.join(out, path), data)
    if options.get("zip", True):
        H.write_private(os.path.join(out, "contacts-calendar.zip"), deterministic_zip(files))
    return {"version": "1"}


# ------------------------------------------------------------------ restore hook
def restore(pim_bin: str, apply: bool, module_dir: str) -> int:
    # the zip when there is one: the folder also holds contacts-calendar.zip, which rebuild would report as an orphan file
    # (a file its manifest does not list) and answer exit 3 "needs attention" every time
    zp = os.path.join(module_dir, "contacts-calendar.zip")
    argv = [pim_bin, "rebuild", zp if os.path.isfile(zp) else module_dir] + ([] if apply else ["--dry-run"])
    print(f"pim restore ({'APPLY' if apply else 'dry run'}): eri-pim rebuild")
    r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    # only the closing count line is shown: the report lines may name collections or contacts
    last = [ln for ln in r.stdout.splitlines() if re.match(r"^\d+ people, \d+ collections, \d+ items", ln)]
    print(last[-1] if last else f"no summary line (exit {r.returncode})")
    if r.returncode == 3:
        print("rebuild needs attention: see its full report, run it by hand")
    return r.returncode


def main(argv: list) -> int:
    if not argv or argv[0] != "restore" or "--pim-bin" not in argv or len(argv) < argv.index("--pim-bin") + 2:
        print("usage: pim.py restore --pim-bin PATH   (run by eri-export.py restore)", file=sys.stderr)
        return 2
    mod, apply = H.hook_env()
    return restore(argv[argv.index("--pim-bin") + 1], apply, mod)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
