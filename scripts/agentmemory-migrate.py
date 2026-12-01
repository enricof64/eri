#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""One-off: move the agentmemory data into the native capture store (SPEC §810.6).

    python3 scripts/agentmemory-migrate.py --source DIR                      # dry run (default)
    python3 scripts/agentmemory-migrate.py --source DIR --apply --url URL --token-file FILE [--user NAME]

DIR is the `state_store.db` folder of the agentmemory data volume (find the mount with
`docker inspect agentmemory --format '{{json .Mounts}}'`). The source is opened read-only
and never modified; the container is never started. Each `.bin` file is one JSON value
followed by a non-JSON trailer (read with raw_decode); some sessions lack fields.

Dry run: counts only; no network, no embedding, nothing printed from the content.
Apply: one deterministic summary per session (no model) through POST /v1/capture/end, and the curated
memories (`isLatest`) as lessons, one call per project. A session whose id already exists as a
coding session is SKIPPED, never updated (it may carry a better summary). Re-running is a no-op.
The token must be a service credential (the capture-only token cannot list sessions).
"""
import argparse
import glob
import json
import os
import re
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "integrations", "eri-capture"))
from eri_capture.core import _OPENER, url_allowed  # noqa: E402  (no redirects: the token is never resent elsewhere)
from eri_capture.redact import redact  # noqa: E402

_DEC = json.JSONDecoder()
_SLUG = re.compile(r"[^a-z0-9._-]+")
OBS_PREFIX = "mem%3Aobs%3A"
LIST_LIMIT = 5000


def first_json(path: str):
    with open(path, "rb") as f:                      # read-only
        s = f.read().decode("utf-8", "replace")
    s = s.lstrip(" \n\r\t\x00")
    try:
        return _DEC.raw_decode(s)[0]
    except ValueError:
        return {}


def slug(name: str) -> str:
    return _SLUG.sub("-", (name or "").lower()).strip("-._")[:64] or "imported"


def load(source: str):
    sessions = first_json(os.path.join(source, "mem%3Asessions.bin")) or {}
    memories = first_json(os.path.join(source, "mem%3Amemories.bin")) or {}
    obs = {}
    for p in glob.glob(os.path.join(source, OBS_PREFIX + "*.bin")):
        sid = os.path.basename(p)[len(OBS_PREFIX):-len(".bin")]
        d = first_json(p)
        if isinstance(d, dict):
            obs[sid] = [v for v in d.values() if isinstance(v, dict)]
    return sessions, memories, obs


def project_of(s: dict) -> str:
    return slug(os.path.basename(str(s.get("project") or s.get("cwd") or "").rstrip("/")))


def build_summary(sid: str, s: dict, obs: list) -> dict:
    top = sorted(obs, key=lambda o: -(o.get("importance") or 0))[:4]
    notes = [" ".join(str(o.get("narrative") or o.get("title") or "").split())[:240] for o in top]
    when = str(s.get("startedAt") or (obs[0].get("timestamp") if obs else "") or "")[:10]
    parts = [f"[imported from agentmemory{', ' + when if when else ''}]"]
    if s.get("firstPrompt"):
        parts.append("Task: " + " ".join(str(s["firstPrompt"]).split())[:400] + ".")
    notes = [n for n in notes if n]
    if notes:
        parts.append("Notes: " + " | ".join(notes))
    parts.append(f"{len(obs)} observations.")
    files = []
    for o in obs:
        for f in o.get("files") or []:
            if isinstance(f, str) and f not in files and not f.startswith("/"):
                files.append(f)
    return {"summary": redact(" ".join(parts))[:3000], "files_changed": files[:15]}


def plan(source: str) -> dict:
    sessions, memories, obs = load(source)
    out = {"sessions": [], "lessons": {}}
    for sid, s in sessions.items():
        s = s if isinstance(s, dict) else {}
        o = obs.get(sid, [])
        if not o and not s.get("firstPrompt"):
            continue
        out["sessions"].append((sid, project_of(s), build_summary(sid, s, o)))
    proj_of_sid = {sid: project_of(s) for sid, s in sessions.items() if isinstance(s, dict)}
    for m in memories.values():
        if not isinstance(m, dict) or m.get("isLatest") is False or not m.get("content"):
            continue
        project = next((proj_of_sid[x] for x in m.get("sessionIds") or [] if x in proj_of_sid), "imported")
        title = str(m.get("title") or "").strip()
        text = (f"{title}: " if title else "") + " ".join(str(m["content"]).split())
        out["lessons"].setdefault(project, []).append(redact(text)[:400])
    return out


def _req(url: str, token: str, path: str, body=None, params=None):
    q = ("?" + urllib.parse.urlencode(params)) if params else ""
    r = urllib.request.Request(url.rstrip("/") + path + q, method="POST" if body is not None else "GET",
                               data=json.dumps(body).encode() if body is not None else None,
                               headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with _OPENER.open(r, timeout=60) as resp:
        return json.loads(resp.read() or b"{}")


def existing_ids(url: str, token: str, user: str) -> set:
    d = _req(url, token, "/v1/sessions/", params={"limit": LIST_LIMIT, **({"user_id": user} if user else {})})
    rows = d.get("results", [])
    if len(rows) >= LIST_LIMIT:
        raise SystemExit(f"the list of existing sessions is cut at {LIST_LIMIT}: not safe to tell what already exists; aborting")
    return {((r.get("metadata") or {}).get("session_id")) for r in rows} - {None}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--url", default=os.environ.get("ERI_CAPTURE_URL", ""))
    ap.add_argument("--token-file", default="")
    ap.add_argument("--user", default="")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(argv)
    p = plan(a.source)
    sess = p["sessions"][:a.limit] if a.limit else p["sessions"]
    nl = sum(len(v) for v in p["lessons"].values())
    print(f"sessions to import: {len(sess)}; lessons: {nl} in {len(p['lessons'])} project(s)")
    if not a.apply:
        print("dry run: nothing sent (use --apply)")
        return 0
    if not a.url or not a.token_file or not a.user:
        print("--url, --token-file and --user are required with --apply (the service credential names the person)", file=sys.stderr)
        return 2
    if not url_allowed(a.url):
        print("refused: https is required unless the server is on loopback or a private network", file=sys.stderr)
        return 2
    token = open(os.path.expanduser(a.token_file), encoding="utf-8").read().strip()
    have = existing_ids(a.url, token, a.user)
    done = skipped = 0
    for sid, project, data in sess:
        if sid in have or f"agentmemory:{sid}" in have:      # the old hook used the bare id; capture namespaces it
            skipped += 1
            continue
        _req(a.url, token, "/v1/capture/end", {"client": "agentmemory", "session_id": sid, "project": project,
                                               **({"user_id": a.user} if a.user else {}), **data})
        done += 1
    for project, lessons in p["lessons"].items():
        for n, i in enumerate(range(0, len(lessons), 50)):
            part = lessons[i:i + 50]
            _req(a.url, token, "/v1/capture/end", {
                "client": "agentmemory", "session_id": f"agentmemory-lessons-{project}-{n + 1}", "project": project,
                **({"user_id": a.user} if a.user else {}),
                "summary": f"Curated lessons imported from agentmemory ({len(part)}).", "lessons": part})
    print(f"imported {done}, skipped {skipped} (already present), lesson groups {len(p['lessons'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
