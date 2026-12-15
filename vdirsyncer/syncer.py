#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""vdirsyncer runner: one CardDAV address book per person ⇄ that person's Monica.

Replaces the old `entrypoint.sh` + `config.tmpl` (one global pair, Nextcloud URL fixed,
the second user's block commented out). SPEC §784.2c.

Where the pairs come from, in this order:
  1. eri-brain-api `/v1/internal/contacts/sync-plan` (service token): one pair per person who
     saved a `carddav` connection and has their own Monica. The address is already
     resolved (RFC 6764 discovery) and vetted by the SSRF guard there.
  2. The historical pair from the environment (NEXTCLOUD_URL, NC_DAV_USER,
     NC_DAV_APP_PASSWORD, MONICA_TOKEN, MONICA_DAV_EMAIL), kept byte for byte under its
     old names (`nc_monica_<VDIR_PROFILE>`) so vdirsyncer's saved state still applies.
     A plan pair for the same Monica login is dropped: one writer per Monica book.

Standard library only. The config holds passwords: it is written 0600 under /tmp and its
text is never logged; vdirsyncer's own output is logged only after every secret in it is
replaced, and truncated.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

import compat_env

CONFIG_PATH = "/tmp/config"
STATUS_PATH = "/data/status/"
INTERVAL_S = int(os.getenv("SYNC_INTERVAL_S", "1800"))


def log(msg: str) -> None:
    print(f"vdirsyncer: {msg}", flush=True)


def _q(v: str) -> str:
    """vdirsyncer reads each value as JSON."""
    return json.dumps(v)


def legacy_pair(env: Dict[str, str]) -> Optional[Dict[str, Any]]:
    pwd = env.get("NC_DAV_APP_PASSWORD", "")
    if not pwd or pwd == "CHANGE_ME":
        return None
    need = ("NEXTCLOUD_URL", "NC_DAV_USER", "MONICA_TOKEN", "MONICA_DAV_EMAIL")
    missing = [k for k in need if not env.get(k)]
    if missing:
        log(f"{', '.join(missing)} not set but needed by the historical pair: it stays off")
        return None
    prof = env.get("VDIR_PROFILE") or "owner"
    user = env["NC_DAV_USER"]
    return {
        "name": f"nc_monica_{prof}", "a_name": f"nc_{prof}", "b_name": f"monica_{prof}",
        "owner": "(environment)",
        "a": {"url": f"{env['NEXTCLOUD_URL']}/remote.php/dav/addressbooks/users/{user}/contacts/",
              "username": user, "password": pwd},
        "b": {"url": f"http://monica:80/dav/addressbooks/{env['MONICA_DAV_EMAIL']}/contacts/",
              "username": env["MONICA_DAV_EMAIL"], "password": env["MONICA_TOKEN"]},
        "conflict": "a wins",
    }


def merge(plan_pairs: List[Dict[str, Any]], legacy: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if legacy:
        out.append(legacy)
    for p in plan_pairs:
        if legacy and p["b"]["username"].lower() == legacy["b"]["username"].lower():
            log("a person's pair targets the Monica login the historical pair already syncs: dropped")
            continue
        out.append(p)
    return out


def render(pairs: List[Dict[str, Any]], status_path: str = STATUS_PATH) -> str:
    lines = ["[general]", f"status_path = {_q(status_path)}", ""]
    for p in pairs:
        a_name, b_name = p.get("a_name") or p["name"] + "_a", p.get("b_name") or p["name"] + "_b"
        lines += [f"[pair {p['name']}]", f"a = {_q(a_name)}", f"b = {_q(b_name)}",
                  "collections = null", f"conflict_resolution = {_q(p.get('conflict') or 'a wins')}", ""]
        for nm, side in ((a_name, p["a"]), (b_name, p["b"])):
            lines += [f"[storage {nm}]", 'type = "carddav"', f"url = {_q(side['url'])}",
                      f"username = {_q(side['username'])}", f"password = {_q(side['password'])}", ""]
    return "\n".join(lines)


def secrets_of(pairs: List[Dict[str, Any]]) -> List[str]:
    out = []
    for p in pairs:
        for side in (p["a"], p["b"]):
            for v in (side["password"], side["username"]):
                if v and len(v) >= 4:
                    out.append(v)
    return sorted(set(out), key=len, reverse=True)


def scrub(text: str, secrets: List[str], limit: int = 300) -> str:
    for s in secrets:
        text = text.replace(s, "***")
    text = " ".join(text.split())
    return text[-limit:]


def fetch_plan(api: str, token: str) -> Optional[Dict[str, Any]]:
    req = urllib.request.Request(f"{api.rstrip('/')}/v1/internal/contacts/sync-plan",
                                 headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except (urllib.error.URLError, OSError, ValueError) as e:
        log(f"sync plan not available ({type(e).__name__})")
        return None


def fingerprint(p: Dict[str, Any]) -> str:
    raw = json.dumps([p["a"]["url"], p["b"]["url"], p["a"]["username"], p["b"]["username"],
                      p.get("conflict")], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


# What the vdirsyncer child must not inherit: it reads its credentials from the 0600 config,
# and a crash dump / `ps e` of it would otherwise show these as well.
_CHILD_ENV_DROP = ("BRAIN_REST_TOKEN", "NC_DAV_APP_PASSWORD", "MONICA_TOKEN")


def child_env(environ: Dict[str, str]) -> Dict[str, str]:
    env = {k: v for k, v in environ.items() if k not in _CHILD_ENV_DROP}
    env["VDIRSYNCER_CONFIG"] = CONFIG_PATH
    return env


def run_vdir(args: List[str], secrets: List[str], stdin: bytes = b"") -> bool:
    try:
        r = subprocess.run(["vdirsyncer", *args], input=stdin, capture_output=True, timeout=1500,
                           env=child_env(dict(os.environ)))
    except subprocess.TimeoutExpired:
        log(f"`{args[0]} {args[-1]}` timed out")
        return False
    if r.returncode != 0:
        tail = scrub((r.stderr or r.stdout).decode("utf-8", "replace"), secrets)
        log(f"`{args[0]} {args[-1]}` failed (exit {r.returncode}): {tail}")
        return False
    return True


def cycle(pairs: List[Dict[str, Any]], seen: Dict[str, str]) -> None:
    # O_NOFOLLOW: never write the passwords through a symlink someone left at the path;
    # fchmod: a file that already existed keeps ITS mode otherwise.
    fd = os.open(CONFIG_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(render(pairs))
    secrets = secrets_of(pairs)
    for p in pairs:
        fp = fingerprint(p)
        if seen.get(p["name"]) != fp:
            log(f"discover {p['name']}")
            if not run_vdir(["discover", p["name"]], secrets, b"y\n" * 50):
                continue          # no sync on a pair that could not be discovered
            seen[p["name"]] = fp
        if run_vdir(["sync", p["name"]], secrets):
            log(f"synced {p['name']}")


def main() -> None:
    api = compat_env.get("ERI_BRAIN_API_URL", "MEM0_API_URL", "MEM0_API", default="http://eri-brain-api:8050") # compat:old-name
    token = os.getenv("BRAIN_REST_TOKEN", "")
    legacy = legacy_pair(dict(os.environ))
    seen: Dict[str, str] = {}
    last_plan: List[Dict[str, Any]] = []
    while True:
        plan = fetch_plan(api, token) if token else None
        if plan is not None:
            last_plan = plan.get("pairs") or []
            for s in plan.get("skipped") or []:
                log(f"person {s.get('owner')} not synced: {s.get('reason')}")
        pairs = merge(last_plan, legacy)       # a failed fetch keeps the last good plan
        if not pairs:
            log("nothing to sync (no CardDAV connection with a Monica account, no historical pair)")
        else:
            cycle(pairs, seen)
        time.sleep(INTERVAL_S)


if __name__ == "__main__":
    sys.exit(main())
