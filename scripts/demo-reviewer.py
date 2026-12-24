#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""demo-reviewer: the throwaway account that App Store / Google Play reviewers use on the DEMO server.

    cat scripts/demo-reviewer.py | docker compose exec -T eri-core python - create [--days 30] [--server https://demo.example]
    ... python - rotate        revoke every review token, make a new one
    ... python - wipe          remove everything the reviewer account holds (nightly; the account and its tokens stay)
    ... python - revoke        revoke every review token, keep the account
    ... python - status        counts only

(scripts/demo-server.sh wraps all of this and writes the credentials to a file with mode 600.)

What `create` does:
  * makes the person `demo-reviewer` (kind human, e-mail `demo-reviewer@eri-demo.example`, member of `demo-family`) or
    re-activates it. It stops, touching nothing, if a `demo-reviewer` exists that does not carry that e-mail marker;
  * mints ONE long-lived device token for it, `app-demo-reviewer-review`, through the service route the apps' own sign-in
    uses (`/v1/app-login/mint`), valid `--days` days (default 30, at most 90);
  * prints the credentials ONCE on standard output: server address, user name, the token. Redirect it to a file
    (mode 600); this script never writes a secret anywhere else and never prints one to a log.

Why a pasted device token and not a pairing code: the pairing code lives five minutes and works once (SPEC multi-user
audit, finding 21): a reviewer who opens the app days later could not use it. OIDC is not needed: every app takes the
server address and a token (the Files app also takes it). The token is the same kind a phone gets from «Connect an app», so
the apps, the sign-out that revokes it and the device list work as for a real person; it reads and writes only
`demo-reviewer` and `demo-family`, never the other demo people and never the administrator's account.

The administrator of the demo is a different account; this script cannot mint for it (it only names `demo-reviewer`).
Standard library only; runs inside eri-core like demo-seed.py (the tokens stay in the container's environment).
"""
import argparse
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

REVIEWER = "demo-reviewer"
FAMILY = "demo-family"
DEMO_TAG = "demo-seed"
EMAIL = f"{REVIEWER}@eri-demo.example"
TOKEN_NAME = f"app-{REVIEWER}-review"
MAX_DAYS = 90
GONE = (404, 501, 503)


class Stop(Exception):
    def __init__(self, msg, code=1):
        super().__init__(msg)
        self.code = code


def _secrets():
    return [v for k, v in os.environ.items() if v and len(v) >= 8 and any(w in k for w in ("KEY", "TOKEN", "SECRET", "PASSWORD"))]


def clean(text):
    text = str(text)
    for s in _secrets():
        text = text.replace(s, "***")
    return " ".join(text.split())[:300]


class Api:
    def __init__(self):
        self.brain = (os.environ.get("ERI_BRAIN_API_URL") or "http://127.0.0.1:8050").rstrip("/")
        self.rag = (os.environ.get("RAG_API_URL") or "http://eri-rag-api:8771").rstrip("/")
        self.assist = (os.environ.get("ASSIST_URL") or "http://brain-assist:8000").rstrip("/")
        self.admin = os.environ.get("BRAIN_ADMIN_TOKEN", "")
        self.rest = os.environ.get("BRAIN_REST_TOKEN", "")

    def call(self, method, base, path, body=None, token=None, timeout=60, service=False):
        url = {"brain": self.brain, "rag": self.rag, "assist": self.assist}[base] + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", "Bearer " + (token or self.rest))
        if token is None and not service:      # an admin header beside the service bearer wins, and /v1/app-login/* is service-only
            req.add_header("X-Admin-Token", self.admin)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw, status = r.read(), r.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        except (urllib.error.URLError, OSError) as e:
            raise Stop(f"cannot reach {base} ({clean(e)}): is the stack up?") from None
        try:
            return status, json.loads(raw or b"null")
        except ValueError:
            return status, raw.decode("utf-8", "replace")


def q(s):
    return urllib.parse.quote(str(s), safe="")


def need(st, body, what, ok=(200, 201)):
    if st not in ok:
        raise Stop(f"{what} failed: HTTP {st} {clean(body)}")
    return body


# ── the account ─────────────────────────────────────────────────────────────

def find_user(api):
    st, body = api.call("GET", "brain", "/v1/users/")
    rows = need(st, body, "listing the users")
    rows = rows.get("results") if isinstance(rows, dict) else rows
    return next((r for r in (rows or []) if isinstance(r, dict) and r.get("user_id") == REVIEWER), None)


def is_ours(rec):
    emails = [str(e).lower() for e in (rec.get("emails") or [])]
    return bool(emails) and all(e == EMAIL for e in emails)


def ensure_user(api):
    rec = find_user(api)
    if rec is None:
        need(*api.call("POST", "brain", "/v1/users/", {"user_id": REVIEWER, "display_name": "Demo Reviewer", "kind": "human",
                                                       "emails": [EMAIL], "memberships": [FAMILY]}), "creating the reviewer")
        return "created"
    if not is_ours(rec):
        raise Stop(f"an account '{REVIEWER}' exists that this script did not create (no demo e-mail marker). Nothing was changed.", 3)
    patch = {"memberships": [FAMILY], "display_name": "Demo Reviewer"}
    if rec.get("active") is False:
        patch["active"] = True
    need(*api.call("PATCH", "brain", f"/v1/users/{q(REVIEWER)}", patch), "updating the reviewer")
    return "already there"


def tokens(api):
    st, body = api.call("GET", "brain", f"/v1/mcp-tokens/owned/{q(REVIEWER)}")
    rows = need(st, body, "listing the review tokens").get("tokens") or []
    return [t for t in rows if str(t.get("name", "")).startswith(f"app-{REVIEWER}-")]


def revoke_all(api):
    n = 0
    for t in tokens(api):
        need(*api.call("DELETE", "brain", f"/v1/mcp-tokens/{int(t['id'])}"), "revoking a token")
        n += 1
    return n


def mint(api, days):
    st, body = api.call("POST", "brain", "/v1/app-login/mint",
                        {"user_id": REVIEWER, "name": TOKEN_NAME, "provider": "demo-review", "expires_days": days}, service=True)
    if st == 409:
        raise Stop("a review token already exists: run `rotate` to replace it (its value cannot be shown again).", 4)
    return need(st, body, "minting the review token")


def credentials(server, token, days, exp):
    out = [
        "ERI demo server: review credentials (invented data only; valid until %s, %d days)" % (exp or "?", days),
        "",
        "Server address : %s" % (server or "<your demo address, e.g. https://demo.example>"),
        "Account        : %s (a member of demo-family; not an administrator)" % REVIEWER,
        "Token          : %s" % token,
        "",
        "In every ERI app: open «New profile», fill Profile name (anything), Server (the address above, https://) and Token, tap Connect.",
        "Files app: the same address for the account, and the Files address given in the review notes.",
        "This account holds only invented data and is reset every night. Delete this file after copying it.",
    ]
    return "\n".join(out) + "\n"


def cmd_create(api, args, rotate=False):
    if rotate:
        n = revoke_all(api)
        print(f"revoked {n} previous review token(s)", file=sys.stderr)
    state = ensure_user(api)
    print(f"account {REVIEWER}: {state}", file=sys.stderr)
    days = max(1, min(args.days, MAX_DAYS))
    t = mint(api, days)
    sys.stdout.write(credentials(args.server or os.environ.get("DEMO_PUBLIC_URL", ""), t["token"], days,
                                 str(t.get("expires_at") or "")[:10]))
    sys.stdout.flush()
    print("the credentials above are shown once: store them in a file with mode 600 and in the store review notes", file=sys.stderr)
    return 0


# ── the data ────────────────────────────────────────────────────────────────

class Me:
    """A one-hour token of the reviewer, for the routes that act as the caller (notes, chats). Revoked at the end."""

    def __init__(self, api):
        self.api, self.token = api, ""

    def __enter__(self):
        st, body = self.api.call("POST", "brain", "/v1/app-login/mint",
                                 {"user_id": REVIEWER, "name": f"app-{REVIEWER}-wipe", "provider": "demo-review", "expires_days": 1}, service=True)
        if st == 409:                      # a leftover of a crashed run: remove and retry once
            for t in tokens(self.api):
                if t["name"] == f"app-{REVIEWER}-wipe":
                    self.api.call("DELETE", "brain", f"/v1/mcp-tokens/{int(t['id'])}")
            st, body = self.api.call("POST", "brain", "/v1/app-login/mint",
                                     {"user_id": REVIEWER, "name": f"app-{REVIEWER}-wipe", "provider": "demo-review", "expires_days": 1}, service=True)
        self.token = (body or {}).get("token", "") if st == 200 else ""
        return self

    def __exit__(self, *a):
        if self.token:
            self.api.call("POST", "brain", "/v1/app-login/revoke", {"token_hash": hashlib.sha256(self.token.encode()).hexdigest()}, service=True)
        return False

    def call(self, method, path, body=None):
        if not self.token:
            return 503, "no token"
        return self.api.call(method, "assist", path, body, token=self.token)


def _rows(body, key):
    rows = (body.get(key) or body.get("results") or body.get("items")) if isinstance(body, dict) else body
    return [r for r in (rows or []) if isinstance(r, dict)]


def cmd_wipe(api, args):
    """Everything the reviewer account holds, whoever put it there. The account and its tokens stay."""
    rec = find_user(api)
    if rec is None:
        print("nothing to wipe: no reviewer account")
        return 0
    if not is_ours(rec):
        raise Stop(f"an account '{REVIEWER}' exists that this script did not create. Nothing was changed.", 3)
    c = {"memories": 0, "documents": 0, "family rows": 0, "tasks": 0, "notes": 0, "chats": 0}
    st, body = api.call("GET", "brain", f"/v1/memories/?user_id={q(REVIEWER)}&limit=1000")
    for m in _rows(need(st, body, "listing memories"), "results"):
        need(*api.call("DELETE", "brain", f"/v1/memories/{q(m['id'])}?skip_trail=true"), "deleting a memory")
        c["memories"] += 1
    st, body = api.call("GET", "rag", f"/v1/sources?user_id={q(REVIEWER)}")
    for s in _rows(need(st, body, "listing documents"), "sources"):
        path = f"/v1/source/{urllib.parse.quote(str(s['doc_id']), safe='/')}?source={q(s['source'])}&user_id={q(REVIEWER)}"
        need(*api.call("DELETE", "rag", path), "deleting a document")
        c["documents"] += 1
    # The review token also writes `demo-family`. A row there that the seeder did not put there would stop every later
    # reset (the seeder refuses a demo scope that holds foreign rows): remove what lacks the demo marker.
    st, body = api.call("GET", "brain", f"/v1/memories/?user_id={q(FAMILY)}&limit=1000")
    for m in _rows(need(st, body, "listing the family memories"), "results"):
        if DEMO_TAG not in {str(t) for t in ((m.get("metadata") or {}).get("tags") or [])}:
            need(*api.call("DELETE", "brain", f"/v1/memories/{q(m['id'])}?skip_trail=true"), "deleting a family memory")
            c["family rows"] += 1
    st, body = api.call("GET", "rag", f"/v1/sources?user_id={q(FAMILY)}")
    for s in _rows(need(st, body, "listing the family documents"), "sources"):
        if not (s.get("source") == "demo" and str(s.get("doc_id", "")).startswith("demo/")):
            path = f"/v1/source/{urllib.parse.quote(str(s['doc_id']), safe='/')}?source={q(s['source'])}&user_id={q(FAMILY)}"
            need(*api.call("DELETE", "rag", path), "deleting a family document")
            c["family rows"] += 1
    st, body = api.call("GET", "brain", f"/v1/tasks/?user_id={q(REVIEWER)}&done=all")
    if st == 200:
        for t in _rows(body, "tasks"):
            if t.get("id"):
                api.call("DELETE", "brain", f"/v1/tasks/{q(t['id'])}?user_id={q(REVIEWER)}")
                c["tasks"] += 1
    with Me(api) as me:
        for path, key, field, counter, prefix in (("/v1/notes", "notes", "id", "notes", "/v1/notes/"),
                                                  ("/v1/history/conversations", "conversations", "id", "chats", "/v1/history/conversations/")):
            st, body = me.call("GET", path)
            if st != 200:
                continue
            for r in _rows(body, key):
                if me.call("DELETE", prefix + q(r[field]))[0] in (200, 204):
                    c[counter] += 1
    print("wiped: " + ", ".join(f"{n} {k}" for k, n in c.items()) + " (the account and its tokens stay)")
    return 0


def cmd_status(api, args):
    rec = find_user(api)
    if rec is None:
        print("no reviewer account")
        return 0
    ts = tokens(api)
    print(f"account {REVIEWER}: {'active' if rec.get('active') is not False else 'deactivated'}, ours={is_ours(rec)}, "
          f"memberships={rec.get('memberships')}")
    for t in ts:
        print(f"  token {t['name']}: expires {str(t.get('expires_at'))[:10]}")
    if not ts:
        print("  no review token")
    return 0


def main(argv=None, api=None):
    ap = argparse.ArgumentParser(prog="demo-reviewer", description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=["create", "rotate", "wipe", "revoke", "status"])
    ap.add_argument("--days", type=int, default=30, help=f"validity of the token, 1 to {MAX_DAYS} (default 30)")
    ap.add_argument("--server", default="", help="the public address of the demo (printed in the credentials; or DEMO_PUBLIC_URL)")
    args = ap.parse_args(argv)
    try:
        api = api or Api()
        if args.command == "create":
            return cmd_create(api, args)
        if args.command == "rotate":
            return cmd_create(api, args, rotate=True)
        if args.command == "wipe":
            return cmd_wipe(api, args)
        if args.command == "revoke":
            print(f"revoked {revoke_all(api)} review token(s)")
            return 0
        return cmd_status(api, args)
    except Stop as e:
        print("STOP: " + clean(e), file=sys.stderr)
        return e.code
    except Exception as e:  # noqa: BLE001 - one readable line, never a traceback with the environment
        print(f"STOP: {type(e).__name__}: {clean(e)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
