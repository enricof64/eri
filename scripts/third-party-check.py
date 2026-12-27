#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Keep docs/dev/third-party.md honest.

The table in that file is the register of third-party components we vendor,
patch or pin on purpose. This script reads it and:

  --list    print every row with the version currently pinned in the repo
            (derived from package.json, Cargo.toml, go.mod, Dockerfiles);
  --check   BLOCKING: every vendored directory has a row, the dashboard's
            vendor/SHA256SUMS matches the files byte for byte, every derivable pin
            still matches its row, every row has a valid last_checked date,
            and every upstream image of the row is still used in a compose file;
  --stale   NON-BLOCKING: list rows whose last_checked is older than 60 days
            (add --strict to make it exit 1);
  --days N  change the staleness threshold.

Standard library only, seconds. Policy: docs/dev/third-party.md.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs/dev/third-party.md"
CLASSES = {"vendored-unmodified", "vendored-patched", "pinned-dependency", "upstream-image"}

# Directories whose children are vendored, and loose vendored files that need a row.
VENDOR_PARENTS = ["third-party", "eri-brain-dashboard/vendor"]
VENDOR_DIRS = ["code-sandbox/pi-advisor"]
VENDOR_FILES_DIR = "brain-assist/assist/artifacts/static"
OWN_FILES = {"chart.js", "README.md"}  # written here, or documentation: no row needed


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def jget(rel: str, *keys: str) -> str:
    d = json.loads(read(rel))
    for k in keys:
        d = d[k]
    return str(d)


def rx(rel: str, pattern: str) -> str:
    m = re.search(pattern, read(rel), re.M)
    return m.group(1) if m else ""


# id -> (source file, function returning the version string currently pinned)
DERIVE = {
    "pi": ("apps/eri-cli/cli/package.json", lambda: jget("apps/eri-cli/cli/package.json", "dependencies", "@earendil-works/pi-coding-agent")),
    "pi-advisor": ("code-sandbox/pi-advisor/VENDORED.md", lambda: rx("code-sandbox/pi-advisor/VENDORED.md", r"pi-advisor\]\([^)]*\) (\d+\.\d+\.\d+)")),
    "dav-server": ("third-party/dav-server/Cargo.toml", lambda: rx("third-party/dav-server/Cargo.toml", r'^version = "([^"]+)"')),
    "codegraph": ("codegraph/Dockerfile", lambda: rx("codegraph/Dockerfile", r"ARG CODEGRAPH_VERSION=(\S+)")),
    "openspec": ("code-sandbox/tools/package.json", lambda: jget("code-sandbox/tools/package.json", "dependencies", "@fission-ai/openspec")),
    "whatsmeow": ("wa-bridge/go.mod", lambda: rx("wa-bridge/go.mod", r"go\.mau\.fi/whatsmeow (\S+)")),
}


def parse_rows() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    header: list[str] | None = None
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            header = None if header and not line.strip() else header
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if header is None:
            if cells and cells[0] == "id":
                header = cells
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        if len(cells) != len(header):
            raise SystemExit(f"{DOC.name}: row with {len(cells)} cells, header has {len(header)}: {line[:80]}")
        rows.append(dict(zip(header, cells)))
    return rows


def strip_ticks(s: str) -> str:
    return s.replace("`", "").strip()


def covered_paths(rows: list[dict[str, str]]) -> str:
    return "\n".join(r.get("where", "") for r in rows)


def check(rows: list[dict[str, str]]) -> list[str]:
    errs: list[str] = []
    if not rows:
        return [f"{DOC.name}: no table found (header must start with `id`)"]
    seen: set[str] = set()
    for r in rows:
        rid = r["id"]
        if rid in seen:
            errs.append(f"{rid}: duplicate id")
        seen.add(rid)
        if r["class"] not in CLASSES:
            errs.append(f"{rid}: class `{r['class']}` is not one of {sorted(CLASSES)}")
        try:
            dt.date.fromisoformat(r["last_checked"])
        except ValueError:
            errs.append(f"{rid}: last_checked `{r['last_checked']}` is not an ISO date")
        if not strip_ticks(r["compatibility_tag"]):
            errs.append(f"{rid}: empty compatibility_tag")
        if r["class"] == "vendored-patched" and r["patches"] in ("", "none", "-"):
            errs.append(f"{rid}: vendored-patched needs a patch list")
    # every vendored directory has a row
    where = covered_paths(rows)
    needed = list(VENDOR_DIRS)
    for parent in VENDOR_PARENTS:
        p = ROOT / parent
        needed += [f"{parent}/{c.name}" for c in sorted(p.iterdir()) if c.is_dir()]
    for f in sorted((ROOT / VENDOR_FILES_DIR).iterdir()):
        if f.is_file() and f.name not in OWN_FILES and not f.name.startswith("LICENSE"):
            needed.append(f"{VENDOR_FILES_DIR}/{f.name}")
    for path in needed:
        if f"`{path}`" not in where and f"`{path}/`" not in where:
            errs.append(f"{path}: vendored, but no row of docs/dev/third-party.md lists it in `where`")
    # derivable pins still match
    by_id = {r["id"]: r for r in rows}
    for rid, (src, fn) in DERIVE.items():
        if rid not in by_id:
            errs.append(f"{rid}: no row (expected, pin read from {src})")
            continue
        actual = fn()
        if not actual:
            errs.append(f"{rid}: could not read the pin from {src}")
        elif actual not in strip_ticks(by_id[rid]["pinned"]):
            errs.append(f"{rid}: table says `{strip_ticks(by_id[rid]['pinned'])}`, {src} pins `{actual}`")
    # upstream images are still used somewhere
    tracked = subprocess.run(["git", "ls-files", "docker-compose*.yml", "**/compose*.yml", "**/Dockerfile"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    blob = "\n".join(read(f) for f in tracked if (ROOT / f).is_file())
    for r in rows:
        if r["class"] == "upstream-image":
            ref = strip_ticks(r["pinned"]).split()[0]
            if ref not in blob:
                errs.append(f"{r['id']}: the pinned image `{ref}` is no longer in any compose file or Dockerfile (bumped or removed?): update `pinned`, `compatibility_tag` and `last_checked` of the row")
    return errs


def check_sums() -> list[str]:
    """eri-brain-dashboard/vendor/SHA256SUMS lists every vendored file with its full sha256, and nothing else."""
    base = ROOT / "eri-brain-dashboard/vendor"
    sums = base / "SHA256SUMS"
    if not sums.is_file():
        return ["eri-brain-dashboard/vendor/SHA256SUMS is missing"]
    errs: list[str] = []
    listed: dict[str, str] = {}
    for n, line in enumerate(sums.read_text(encoding="utf-8").splitlines(), 1):
        m = re.fullmatch(r"([0-9a-f]{64})  (\S.*)", line)
        if not m:
            errs.append(f"vendor/SHA256SUMS:{n}: not `<64 hex>  <path>`")
            continue
        listed[m.group(2)] = m.group(1)
    on_disk = {str(f.relative_to(base)) for f in base.rglob("*") if f.is_file() and f.name not in ("README.md", "SHA256SUMS")}
    for path in sorted(on_disk - set(listed)):
        errs.append(f"vendor/{path}: file is not in SHA256SUMS")
    for path in sorted(set(listed) - on_disk):
        errs.append(f"vendor/{path}: listed in SHA256SUMS but missing")
    for path in sorted(on_disk & set(listed)):
        if hashlib.sha256((base / path).read_bytes()).hexdigest() != listed[path]:
            errs.append(f"vendor/{path}: sha256 differs from SHA256SUMS (replaced the file? regenerate the list, see vendor/README.md)")
    return errs


def stale(rows: list[dict[str, str]], days: int) -> list[str]:
    today = dt.date.today()
    out = []
    for r in rows:
        try:
            age = (today - dt.date.fromisoformat(r["last_checked"])).days
        except ValueError:
            continue
        if age > days:
            out.append(f"{r['id']}: last_checked {r['last_checked']} ({age} days ago)")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--stale", action="store_true")
    ap.add_argument("--strict", action="store_true", help="with --stale: exit 1 when something is stale")
    ap.add_argument("--days", type=int, default=60)
    a = ap.parse_args()
    if not (a.list or a.check or a.stale):
        ap.error("pick --list, --check or --stale")
    rows = parse_rows()
    rc = 0
    if a.list:
        for r in rows:
            fn = DERIVE.get(r["id"], (None, lambda: ""))[1]
            live = fn() or "(table only)"
            print(f"{r['id']:<28} {r['class']:<20} pinned={live:<40} compat_tag={strip_ticks(r['compatibility_tag'])}  last_checked={r['last_checked']}")
    if a.check:
        errs = check(rows) + check_sums()
        for e in errs:
            print(f"third-party-check: ERROR {e}")
        print(f"third-party-check: {len(rows)} row(s), {len(errs)} error(s)")
        rc = 1 if errs else rc
    if a.stale:
        old = stale(rows, a.days)
        for s in old:
            print(f"third-party-check: STALE {s}")
        print(f"third-party-check: {len(old)} row(s) older than {a.days} days")
        if old and a.strict:
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
