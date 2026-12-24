#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""demo_smoke_check: does each module of the demo server answer its key read route for the review account?

    python3 scripts/demo_smoke_check.py --url https://demo.example --token-file creds.txt [--files-url https://demo-files.example] [--require tasks,notes,mail]

Asks, as the review account and only with GET (plus the Files session POST), the route each app opens first, through the
public door. A module whose backend the stack does not run answers 404/501/503 or `configured: false`: that is `skipped`, and
stays a skip unless it is named in `--require` (then it fails). Every response body is also scanned: an e-mail address or phone
number that is not in the reserved invented ranges is a failure, so real data can never pass unnoticed.

Exit 0 when nothing failed. Standard library only. The token is read from a file (`Token : sbmcp_...` as `scripts/demo-reviewer.py`
prints it, or the bare token), never from the command line, and is never printed.
"""
import argparse
import json
import re
import ssl
import sys
import urllib.error
import urllib.request

GONE = (404, 501, 503)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"\+\d[\d ]{6,}\d")
INVENTED_MAIL = re.compile(r"(@example\.(org|com|test)$|\.example(\.org|\.com|\.test)?$|@eri-demo\.example$)")
INVENTED_PHONE = re.compile(r"^\+1 555 01\d\d$")


def read_token(path):
    text = open(path, encoding="utf-8").read()
    m = re.search(r"Token\s*:\s*(\S+)", text)
    return (m.group(1) if m else text.strip().split()[0])


class Http:
    def __init__(self, base, token, insecure=False):
        self.base, self.token = base.rstrip("/"), token
        self.ctx = ssl.create_default_context()
        if insecure:
            self.ctx.check_hostname, self.ctx.verify_mode = False, ssl.CERT_NONE

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Authorization", "Bearer " + self.token)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30, context=self.ctx) as r:
                raw, st = r.read(), r.status
        except urllib.error.HTTPError as e:
            raw, st = e.read(), e.code
        except (urllib.error.URLError, OSError) as e:
            return 0, str(e)[:120]
        try:
            return st, json.loads(raw or b"null")
        except ValueError:
            return st, raw.decode("utf-8", "replace")


def count(v, key):
    rows = v.get(key) if isinstance(v, dict) else v
    return len(rows) if isinstance(rows, list) else 0


# (module, label, method, path, host, test: (status, body) -> None | "reason it is empty")
def _nonempty(key, what):
    return lambda body: None if count(body, key) > 0 else f"answered, but no {what}"


CHECKS = [
    ("identity", "who am I", "GET", "/v1/me", "main", lambda b: None if isinstance(b, dict) and "demo-reviewer" in json.dumps(b) else "not the review account"),
    ("brain", "memories", "GET", "/v1/app/memory-list", "main", lambda b: None if b else "no memories"),
    ("tasks", "task store status", "GET", "/v1/tasks/status", "main", lambda b: "no task store linked to this person" if isinstance(b, dict) and b.get("configured") is False else (None if isinstance(b, dict) and b.get("configured") else "no answer")),
    ("notes", "notes", "GET", "/v1/notes", "main", _nonempty("notes", "notes")),
    ("chat", "conversations", "GET", "/v1/history/conversations", "main", lambda b: None if count(b, "results") > 0 else "answered, but no conversations"),
    ("mail", "mailboxes", "GET", "/v1/mail/mailboxes", "main", _nonempty("mailboxes", "mailboxes")),
    ("contacts", "birthdays (contacts)", "GET", "/v1/app/birthdays", "main", lambda b: None if isinstance(b, dict) and (b.get("count") or b.get("birthdays")) else "answered, but no birthdays: no contacts backend, or none seeded"),
    ("calendar", "the day (calendar)", "GET", "/v1/agenda/widget", "main", lambda b: None if isinstance(b, dict) and (b.get("events") or b.get("items")) else "answered, but no events: no calendar backend, or none seeded"),
    ("finance", "finance status", "GET", "/v1/finance/view/status", "main", lambda b: None if b else "empty answer"),
    ("files", "Files session, then the spaces on the Files host", "FILES", "/v1/files/spaces", "files", _nonempty("spaces", "spaces")),
]


def scan(body, problems):
    text = json.dumps(body) if not isinstance(body, str) else body
    for e in set(EMAIL.findall(text)):
        if not INVENTED_MAIL.search(e.lower().rstrip(".")):
            problems.append("a non-invented e-mail address")
    for p in set(PHONE.findall(text)):
        if not INVENTED_PHONE.match(p):
            problems.append("a non-invented phone number")


def files_call(http, files_http, path):
    """The Files app's way in: an ERI token buys a short session on the main door, the session opens the Files host."""
    if files_http is None:
        return 404, "no --files-url given"
    st, body = http.call("POST", "/v1/files/session", {})
    if st != 200 or not isinstance(body, dict) or not body.get("token"):
        return st or 0, body
    files_http.token = body["token"]
    return files_http.call("GET", path)


def run(http, require=(), say=print, files_http=None):
    fails = skips = passes = 0
    for module, label, method, path, _host, test in CHECKS:
        if method == "FILES":
            st, body = files_call(http, files_http, path)
        else:
            st, body = http.call(method, path, {} if method == "POST" else None)
        problems = []
        scan(body, problems)
        if st == 0:
            result, why = "FAIL", f"cannot reach the server ({body})"
        elif st in GONE or st == 403 and module in ("finance", "mail", "files"):
            result, why = "skip", f"HTTP {st}: this module is not switched on in the stack"
        elif st in (401,):
            result, why = "FAIL", "the review token is refused (HTTP 401)"
        elif st >= 400:
            result, why = "FAIL", f"HTTP {st}"
        else:
            empty = test(body)
            result, why = ("pass", "") if empty is None else ("skip", empty)
        if problems and result != "FAIL":
            result, why = "FAIL", "; ".join(sorted(set(problems))) + " in the answer"
        if result == "skip" and module in require:
            result, why = "FAIL", f"required, but skipped: {why}"
        fails += result == "FAIL"
        skips += result == "skip"
        passes += result == "pass"
        say(f"  {result:<4} {module:<9} {label}" + (f"  ({why})" if why else ""))
    say(f"{passes} passed, {skips} skipped, {fails} failed")
    return fails


def main(argv=None, http=None):
    ap = argparse.ArgumentParser(prog="demo_smoke_check", description=__doc__.split("\n")[0])
    ap.add_argument("--url", required=False)
    ap.add_argument("--token-file", required=False)
    ap.add_argument("--files-url", default="", help="the Files host (the Files app talks to its own address)")
    ap.add_argument("--require", default="", help="comma list of modules that must pass, not skip")
    ap.add_argument("--insecure", action="store_true", help="accept a self-signed certificate (a local boot only)")
    a = ap.parse_args(argv)
    if http is None:
        if not (a.url and a.token_file):
            ap.error("--url and --token-file are needed")
        http = Http(a.url, read_token(a.token_file), a.insecure)
    files = Http(a.files_url, "", a.insecure) if a.files_url else None
    return 1 if run(http, [m for m in a.require.split(",") if m], files_http=files) else 0


if __name__ == "__main__":
    sys.exit(main())
