#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""ERI discovery helper (docs/design/2026-11-17-conversational-setup.md §19.1): a ONE-SHOT program, not the model, looks at
the host and writes a short sanitised JSON (`discovery/1`) that the setup chat can read.

    ./install.sh --discover [--root PATH]        (runs this file, prints where the JSON was written)

What it does: lists containers and networks with `docker ps` / `docker network ls` (names, image, state, ports, networks: never
`inspect`, never `exec`, never environment or labels), and lists FOLDER NAMES to depth 3 under ONE root the person chose. It
never opens a file. Stdlib only; no network.

What it never emits: environment variables, labels, commands, mount sources, anything outside the root, an image string it does
not know (that becomes null), a folder or container name that matches the denylist or is not plain (omitted and COUNTED), IPs.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import platform
import re
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

SCHEMA = "discovery/1"
MAX_DEPTH = 3
MAX_FOLDERS = 300
MAX_CONTAINERS = 200
MAX_BYTES = 200_000

# The second layer (the first is that this program never opens a file): a folder name that matches is omitted and counted.
DENY = (".env*", ".ssh", ".gnupg", ".aws", ".kube", ".docker", "*key*", "*secret*", "*token*", "*credential*", "*passw*",
        "*.pem", "*.p12", "*.pfx", "*.kdbx", "*.crt", "*backup*", "*.sql*", "*dump*", "*.bak", "etc", ".git", "node_modules")
PLAIN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.@+-]{0,63}$")
CONTAINER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")

PROFILE_ROOTS = {
    "unraid": ["/mnt/user", "/mnt/cache"],
    "linux": ["/srv", "/opt", "~"],
    "macos": ["~/Documents", "/Users", "/Volumes"],
    "wsl": ["/mnt/c/Users", "~"],
}
# Only these docker invocations are ever made (a test pins it).
DOCKER_CALLS = (["docker", "ps", "-a", "--no-trunc", "--format", "{{json .}}"],
                ["docker", "network", "ls", "--no-trunc", "--format", "{{json .}}"])

Runner = Callable[[List[str]], str]


def os_profile(system: Optional[str] = None, release: Optional[str] = None, exists: Callable[[str], bool] = os.path.exists) -> str:
    s = (system or platform.system()).lower()
    if s == "darwin":
        return "macos"
    if s == "windows":
        return "wsl"
    if "microsoft" in (release if release is not None else platform.release()).lower():
        return "wsl"
    if exists("/etc/unraid-version") or exists("/boot/config/plugins/dynamix"):
        return "unraid"
    return "linux"


def suggested_roots(profile: str) -> List[str]:
    return [os.path.expanduser(r) for r in PROFILE_ROOTS.get(profile, PROFILE_ROOTS["linux"])]


def fold(path: str, profile: str) -> str:
    """The comparison form of a path: macOS (APFS) and Windows paths are case-insensitive, so `~/ERI` and `~/eri` are one."""
    p = os.path.normpath(path)
    return p.lower() if profile in ("macos", "wsl") and p.startswith(("/Users", "/Volumes", "/mnt/c", "/System")) or profile == "macos" else p


def denied(name: str) -> bool:
    n = name.lower()
    return any(fnmatch.fnmatch(n, pat) for pat in DENY)


def list_folders(root: str, profile: str, depth: int = MAX_DEPTH) -> Tuple[List[Dict[str, Any]], int, str]:
    """Folder NAMES under `root` (never files, never contents, never a symlink followed). Returns (folders, omitted, root)."""
    real_root = os.path.realpath(os.path.expanduser(root))
    if not os.path.isdir(real_root):
        raise SystemExit(f"the root {root!r} is not a folder")
    out: List[Dict[str, Any]] = []
    omitted = 0
    stack: List[Tuple[str, str, int]] = [(real_root, "", 0)]
    while stack and len(out) < MAX_FOLDERS:
        base, rel, d = stack.pop()
        try:
            with os.scandir(base) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_symlink() or not e.is_dir(follow_symlinks=False):
                    continue                                      # files and links are not even counted
            except OSError:
                continue
            if denied(e.name) or not PLAIN_NAME.match(e.name):
                omitted += 1
                continue
            path = f"{rel}/{e.name}" if rel else e.name
            real = os.path.realpath(e.path)
            if fold(real, profile) != fold(os.path.join(real_root, *path.split("/")), profile) \
                    and not fold(real, profile).startswith(fold(real_root, profile) + os.sep):
                omitted += 1                                      # resolves outside the root
                continue
            out.append({"path": path, "depth": d + 1})
            if len(out) >= MAX_FOLDERS:
                break
            if d + 1 < depth:
                stack.append((e.path, path, d + 1))
    out.sort(key=lambda f: f["path"].lower())
    return out, omitted, real_root


def _jsonl(text: str) -> List[Dict[str, Any]]:
    rows = []
    for line in (text or "").splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict):
            rows.append(d)
    return rows


def parse_ports(s: str) -> List[Dict[str, Any]]:
    """`0.0.0.0:8000->8000/tcp, :::8000->8000/tcp, 5432/tcp` -> [{container, host?, proto}] (no addresses kept)."""
    out, seen = [], set()
    for part in str(s or "").split(","):
        m = re.search(r"(?:(\d{1,5})->)?(\d{1,5})/(tcp|udp)", part.strip())
        if not m:
            continue
        item = {"container": int(m.group(2)), "proto": m.group(3)}
        if m.group(1):
            item["host"] = int(m.group(1))
        key = json.dumps(item, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out[:8]


def image_name(image: str) -> str:
    """`ghcr.io/paperless-ngx/paperless-ngx:2.1@sha256:..` -> `paperless-ngx`."""
    s = str(image or "").split("@")[0].split(":")[0].rstrip("/")
    return s.rsplit("/", 1)[-1].lower()


def docker_view(runner: Runner, table: Dict[str, Tuple[str, int]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]], int]:
    containers, networks, omitted = [], [], 0
    for c in _jsonl(runner(DOCKER_CALLS[0]))[:MAX_CONTAINERS]:
        name = str(c.get("Names") or "").split(",")[0]
        if not CONTAINER_NAME.match(name) or denied(name):
            omitted += 1
            continue
        known = table.get(image_name(str(c.get("Image") or "")))
        nets = [n for n in str(c.get("Networks") or "").split(",") if CONTAINER_NAME.match(n)][:6]
        containers.append({"name": name, "image_known": image_name(str(c.get("Image") or "")) if known else None,
                           "state": "running" if str(c.get("State") or "").lower() == "running" else "stopped",
                           "ports": parse_ports(str(c.get("Ports") or "")), "networks": nets})
    for n in _jsonl(runner(DOCKER_CALLS[1]))[:100]:
        name, driver = str(n.get("Name") or ""), str(n.get("Driver") or "")
        if CONTAINER_NAME.match(name) and driver in ("bridge", "overlay", "macvlan", "ipvlan", "host", "null"):
            networks.append({"name": name, "driver": driver})
    return containers, networks, omitted


def candidates(containers: List[Dict[str, Any]], table: Dict[str, Tuple[str, int]]) -> List[Dict[str, Any]]:
    out = []
    for c in containers:
        known = table.get(c["image_known"] or "")
        if not known or c["state"] != "running":
            continue
        key, port = known
        listens = [p["container"] for p in c["ports"]]
        use = port if (not listens or port in listens) else listens[0]
        if use:
            out.append({"connector": key, "url": f"http://{c['name']}:{use}", "evidence": "container+image"})
    return out


def build(root: str, profile: str, runner: Optional[Runner], table: Dict[str, Tuple[str, int]], now: Optional[float] = None) -> Dict[str, Any]:
    folders, omitted, real_root = list_folders(root, profile)
    containers: List[Dict[str, Any]] = []
    networks: List[Dict[str, str]] = []
    if runner is not None:
        try:
            containers, networks, om = docker_view(runner, table)
            omitted += om
        except (OSError, subprocess.SubprocessError):
            pass
    doc = {"schema": SCHEMA, "os_profile": profile, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now or time.time())),
           "root": real_root, "containers": containers, "networks": networks, "folders": folders, "omitted": omitted,
           "candidates": candidates(containers, table)}
    if len(json.dumps(doc)) > MAX_BYTES:
        doc["folders"] = doc["folders"][:50]
    return doc


def docker_runner(argv: List[str]) -> str:
    if argv not in DOCKER_CALLS:
        raise ValueError("this helper only lists containers and networks")
    return subprocess.run(argv, capture_output=True, text=True, timeout=20, check=False).stdout


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Write a sanitised description of this host for the ERI setup chat.")
    ap.add_argument("--root", help="the ONE folder to look inside (names only, to depth 3)")
    ap.add_argument("--out", default="eri-discovery.json")
    ap.add_argument("--no-docker", action="store_true")
    ap.add_argument("--profile", choices=sorted(PROFILE_ROOTS))
    a = ap.parse_args(argv)
    profile = a.profile or os_profile()
    root = a.root
    if not root:
        sug = [r for r in suggested_roots(profile) if os.path.isdir(r)]
        print(f"OS profile: {profile}. Pick ONE folder to look inside (folder names only, no files are opened).")
        for i, r in enumerate(sug, 1):
            print(f"  {i}) {r}")
        ans = input("Number or path: ").strip() if sys.stdin.isatty() else ""
        root = sug[int(ans) - 1] if ans.isdigit() and 0 < int(ans) <= len(sug) else ans
        if not root:
            print("No root given: pass --root PATH.", file=sys.stderr)
            return 2
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.join(os.path.dirname(here), "packages"))
    from brain_core.connectors import registry
    doc = build(root, profile, None if a.no_docker else docker_runner, registry.known_images())
    fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
    print(f"Wrote {a.out}: {len(doc['containers'])} containers, {len(doc['folders'])} folders, {doc['omitted']} omitted, "
          f"{len(doc['candidates'])} services recognised. Load it in Settings > Setup chat.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
