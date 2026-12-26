#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""The checks of scripts/smoke-files-share-search.sh, run from a container on the throwaway network.
Standard library only. Invented data. Exit 0 = every step passed (a step may SKIP, never silently fail)."""
import http.client
import json
import os
import sys
import time
from urllib.parse import urlparse

FILES = os.environ.get("FILES_URL", "http://files:8795")
SHARE = os.environ.get("SHARE_URL", "http://share:8800")
SEARCH = os.environ.get("SEARCH_URL", "http://search:8811")
FTOK = os.environ["FILES_TOKEN"]
STOK = os.environ["SEARCH_TOKEN"]
PW = "smoke-pass-phrase-0001"
BODY = b"invented quarterly note: nothing real here\n" * 50

fails, skips = [], []


def req(method, url, headers=None, body=None, timeout=60):
    u = urlparse(url)
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=timeout)
    c.request(method, u.path + (f"?{u.query}" if u.query else ""), body=body, headers=headers or {})
    r = c.getresponse()
    data = r.read()
    out = (r.status, dict((k.lower(), v) for k, v in r.getheaders()), data)
    c.close()
    return out


def jreq(method, url, token, obj=None):
    h = {"Authorization": f"Bearer {token}"}
    b = None
    if obj is not None:
        h["Content-Type"] = "application/json"
        b = json.dumps(obj).encode()
    s, hd, d = req(method, url, h, b)
    try:
        return s, json.loads(d or b"{}")
    except ValueError:
        return s, {}


def step(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""), flush=True)
    if not ok:
        fails.append(name)


def skip(name, why):
    print(f"SKIP {name}  ({why})", flush=True)
    skips.append(name)


def wait(url, what, secs=90):
    end = time.time() + secs
    while time.time() < end:
        try:
            if req("GET", url, timeout=3)[0] == 200:
                return
        except OSError:
            pass
        time.sleep(1)
    print(f"FAIL {what} did not come up at {url}")
    sys.exit(1)


def eventually(fn, secs=15):
    end = time.time() + secs
    while True:
        v = fn()
        if v or time.time() > end:
            return v
        time.sleep(0.5)


wait(f"{FILES}/health", "files")
wait(f"{SHARE}/healthz", "share gateway")
wait(f"{SEARCH}/health", "search gateway")

# ---- Files: upload -> share link ------------------------------------------------------------------------------------
s, item = jreq("GET", f"{FILES}/v1/files/spaces", FTOK)
step("files: the owner sees the space", s == 200, f"status {s}")
s, hd, d = req("PUT", f"{FILES}/v1/files/personal-alice/content?path=note.txt",
               {"Authorization": f"Bearer {FTOK}", "Content-Type": "application/octet-stream"}, BODY)
up = json.loads(d or b"{}")
step("files: upload (PUT)", s == 200 and bool(up.get("id")), f"status {s} {d[:200]!r}")
uid = up.get("id", "")

s, link = jreq("POST", f"{FILES}/v1/share-links", FTOK,
               {"space": "personal-alice", "items": [uid], "days": 1, "password": PW, "mode": "download", "title": "Smoke note"})
step("share: create a link (fake scanner says clean)", s == 201 and bool(link.get("id")), f"status {s} {link}")
lid = link.get("id", "")
step("share: the link says it was scanned", link.get("scan") not in (None, "", "none", "skipped"), str(link.get("scan")))

# a file the fake scanner refuses never becomes a link
s, hd, d = req("PUT", f"{FILES}/v1/files/personal-alice/content?path=bad.bin",
               {"Authorization": f"Bearer {FTOK}"}, b"x" + b"FAKE-MALWARE-MARKER" + b"y")
bad = json.loads(d or b"{}").get("id", "")
s, e = jreq("POST", f"{FILES}/v1/share-links", FTOK,
            {"space": "personal-alice", "items": [bad], "days": 1, "password": PW, "mode": "download"})
step("share: a file the scanner refuses gets no link (422 blocked)", s == 422 and e.get("error", {}).get("code") == "blocked", f"{s} {e}")

# ---- Gateway: form -> unlock -> download -> zip ---------------------------------------------------------------------
s, hd, d = req("GET", f"{SHARE}/files/{lid}")
step("gateway: the password form", s == 200 and b"password" in d.lower(), f"status {s}")
s, hd, d = req("POST", f"{SHARE}/files/{lid}/unlock", {"Content-Type": "application/x-www-form-urlencoded"}, f"password={PW}".encode())
cookie = hd.get("set-cookie", "").split(";")[0]
step("gateway: the right password opens it (303 and a session cookie)", s == 303 and "=" in cookie, f"status {s}")
ck = {"Cookie": cookie}
s, hd, d = req("GET", f"{SHARE}/files/{lid}", ck)
step("gateway: the file list shows the file", s == 200 and b"note.txt" in d, f"status {s}")
s, hd, d = req("GET", f"{SHARE}/files/{lid}/f/0", ck)
step("gateway: download returns the same bytes", s == 200 and d == BODY, f"status {s}, {len(d)} bytes")
s, hd, d = req("GET", f"{SHARE}/files/{lid}/zip", ck)
step("gateway: zip download", s == 200 and d[:2] == b"PK", f"status {s}")

s, hd, d = req("POST", f"{SHARE}/files/{lid}/unlock", {"Content-Type": "application/x-www-form-urlencoded"}, b"password=wrong-guess-000000")
# a wrong password is answered with a redirect back to the form (Post/Redirect/Get) or an error page: never with a session cookie
step("gateway: a wrong password does not open it", s in (200, 303, 401, 403, 429) and "set-cookie" not in hd, f"status {s}")
s, hd, d = req("GET", f"{SHARE}/files/{lid}/f/0")
step("gateway: and the file still does not download without the session", s != 200, f"status {s}")

# ---- Report -> hold -> release --------------------------------------------------------------------------------------
s, hd, d = req("POST", f"{SHARE}/files/{lid}/report", {"Content-Type": "application/x-www-form-urlencoded"}, b"")
step("gateway: a report is accepted without a password", s in (200, 202, 204, 303), f"status {s}")
s, hd, d = req("GET", f"{SHARE}/files/{lid}/f/0", ck)
step("gateway: a reported link is on hold (403 on download)", s == 403, f"status {s}")
s, hd, d = req("GET", f"{SHARE}/files/{lid}")
step("gateway: a reported link shows a neutral 403 page", s == 403, f"status {s}")


def held():
    st, row = jreq("GET", f"{FILES}/v1/share-links/{lid}", FTOK)
    return st == 200 and row.get("held") is True


step("owner: the link is shown as held", eventually(held))
s, rep = jreq("GET", f"{FILES}/v1/share-links/{lid}/report", FTOK)
step("owner: the access report is available and lists the downloads", s == 200 and rep.get("available") is True and rep.get("downloads", 0) >= 1, f"{s} {str(rep)[:200]}")
s, row = jreq("POST", f"{FILES}/v1/share-links/{lid}/release", FTOK)
step("owner: release", s == 200 and row.get("held") is False, f"{s} {row}")
s, hd, d = req("POST", f"{SHARE}/files/{lid}/unlock", {"Content-Type": "application/x-www-form-urlencoded"}, f"password={PW}".encode())
ck = {"Cookie": hd.get("set-cookie", "").split(";")[0]}
s, hd, d = req("GET", f"{SHARE}/files/{lid}/f/0", ck)
step("gateway: after the release the file downloads again", s == 200 and d == BODY, f"status {s}")
s, row = jreq("DELETE", f"{FILES}/v1/share-links/{lid}", FTOK)
s2, hd, d = req("GET", f"{SHARE}/files/{lid}/f/0", ck)
step("owner: revoke closes the link at once", s == 200 and s2 in (401, 403, 404), f"{s} {s2}")

# ---- Search: query through a fake provider, then fetch --------------------------------------------------------------
s, hd, d = req("GET", f"{SEARCH}/search?q=smoke&format=json")
step("search: no token, no answer (401)", s == 401, f"status {s}")
s, v = jreq("GET", f"{SEARCH}/search?q=smoke+test&format=json", STOK)
r = v.get("results") or [{}]
step("search: SearXNG-shaped answer from the fake provider", s == 200 and r[0].get("url") == "https://docs.example.org/one", f"{s} {str(v)[:200]}")
s, v = jreq("POST", f"{SEARCH}/v1/search", STOK, {"query": "smoke typed", "count": 5})
step("search: typed answer names the provider", s == 200 and v.get("provider") == "searxng", f"{s} {str(v)[:200]}")

s, v = jreq("POST", f"{SEARCH}/v1/fetch", STOK, {"url": "http://fakes:8888/page"})
if s == 404 and not os.environ.get("FETCH_EXPECTED"):
    skip("search: fetch", "this build has no /v1/fetch")
else:
    # the fake page lives on a private address on purpose: the SSRF guard must refuse it, and nothing of it may come back
    step("search: fetch of a private address is refused", s in (400, 403, 422) and "invented text" not in json.dumps(v), f"{s} {str(v)[:200]}")

print(f"\n{'PASS' if not fails else 'FAIL'}: {len(fails)} failed, {len(skips)} skipped")
sys.exit(1 if fails else 0)
