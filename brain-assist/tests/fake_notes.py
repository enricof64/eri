# SPDX-License-Identifier: AGPL-3.0-only
"""A fake Nextcloud Notes API v1 (`/index.php/apps/notes/api/v1`), enough for
the proxy tests and for running a dev brain-assist against it (the emulator
E2E of ERI Note): ids, per-note etags, `pruneBefore`, list ETag/304,
`If-Match` → 412 with the current note, categories, favorites.

Fictional content only. Standalone: `python tests/fake_notes.py 8823` serves
it over HTTP for a dev container (Basic auth accepted as given).
"""
from __future__ import annotations

import hashlib
import json
import time
from email.utils import formatdate
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlsplit

API = "/index.php/apps/notes/api/v1"


class FakeNotes:
    def __init__(self, user: str = "alice-nc", clock=None):
        self.user = user
        self.clock = clock or (lambda: int(time.time()))
        self.notes: Dict[int, Dict[str, Any]] = {}
        self.next_id = 1
        self.requests: list = []
        self.enabled = True
        self.http_date = True
        self.notes_path = "Notes"
        # WebDAV of the same account (images of a note): path → bytes; folders
        self.files: Dict[str, bytes] = {}
        self.dirs: set = set()
        # Nextcloud's trash bin (files_trashbin, SPEC §74.5): item → entry
        self.trashbin = True
        self.trash: Dict[str, Dict[str, Any]] = {}

    def trash_file(self, location: str, deleted: Optional[int] = None,
                   note: Optional[Dict[str, Any]] = None) -> str:
        """Put a file in the trash bin as Nextcloud names it: `<name>.d<time>`."""
        name = location.rsplit("/", 1)[-1]
        when = deleted or self.clock()
        item = f"{name}.d{when}"
        self.trash[item] = {"name": name, "location": location, "deleted": when, "note": note}
        return item

    # ── state helpers (tests) ──────────────────────────────────────────────
    def add(self, title: str, content: str, category: str = "", favorite: bool = False,
            modified: Optional[int] = None, readonly: bool = False) -> Dict[str, Any]:
        n = {"id": self.next_id, "title": title, "content": content, "category": category,
             "favorite": favorite, "modified": modified or self.clock(), "readonly": readonly}
        n["etag"] = self._etag(n)
        self.notes[n["id"]] = n
        self.next_id += 1
        return n

    def edit(self, nid: int, **kw) -> Dict[str, Any]:
        n = self.notes[nid]
        n.update(kw)
        n["modified"] = kw.get("modified") or max(self.clock(), n["modified"] + 1)
        n["etag"] = self._etag(n)
        return n

    @staticmethod
    def _etag(n: Dict[str, Any]) -> str:
        raw = json.dumps([n["title"], n["content"], n["category"], n["favorite"], n["modified"]])
        return hashlib.md5(raw.encode()).hexdigest()

    def _list_etag(self) -> str:
        return '"' + hashlib.md5("".join(sorted(n["etag"] for n in self.notes.values()))
                                 .encode()).hexdigest() + '"'

    # ── HTTP ───────────────────────────────────────────────────────────────
    def handle(self, method: str, path: str, query: Dict[str, str], headers: Dict[str, str],
               body: bytes) -> tuple[int, Dict[str, str], Any]:
        self.requests.append((method, path, dict(query)))
        if not path.startswith(API) or not self.enabled:
            return 404, {}, {"message": "not found"}
        rest = path[len(API):].rstrip("/")
        if rest == "/settings" and method == "GET":
            return 200, {}, {"notesPath": self.notes_path, "fileSuffix": ".md"}
        if rest == "/notes" and method == "GET":
            etag = self._list_etag()
            if headers.get("if-none-match") == etag:
                return 304, {"ETag": etag}, None
            prune = int(query.get("pruneBefore") or 0)
            cat = query.get("category")
            excl = set((query.get("exclude") or "").split(","))
            out = []
            for n in sorted(self.notes.values(), key=lambda x: x["id"]):
                if cat is not None and n["category"] != cat:
                    continue
                if prune and n["modified"] < prune:
                    out.append({"id": n["id"]})
                    continue
                out.append({k: v for k, v in n.items() if k not in excl})
            # current Notes versions send the standard Last-Modified (HTTP date),
            # older ones X-Notes-LastModified (epoch seconds)
            lm = (formatdate(self.clock(), usegmt=True) if self.http_date
                  else str(self.clock()))
            return 200, {"ETag": etag, ("Last-Modified" if self.http_date else "X-Notes-LastModified"): lm}, out
        if rest == "/notes" and method == "POST":
            d = json.loads(body or b"{}")
            n = self.add(d.get("title") or (d.get("content") or "").split("\n", 1)[0][:100] or "New note",
                         d.get("content") or "", d.get("category") or "", bool(d.get("favorite")),
                         d.get("modified"))
            return 200, {"ETag": f'"{n["etag"]}"'}, n
        if rest.startswith("/notes/"):
            try:
                nid = int(rest.split("/")[2])
            except ValueError:
                return 404, {}, {"message": "bad id"}
            n = self.notes.get(nid)
            if n is None:
                return 404, {}, {"message": "note not found"}
            if method == "GET":
                return 200, {"ETag": f'"{n["etag"]}"'}, n
            if method == "PUT":
                im = headers.get("if-match")
                if im and im.strip('"') != n["etag"]:
                    return 412, {}, n
                if n["readonly"]:
                    return 403, {}, {"message": "read only"}
                d = json.loads(body or b"{}")
                kw = {k: d[k] for k in ("title", "content", "category", "favorite") if k in d}
                n = self.edit(nid, **kw, **({"modified": d["modified"]} if d.get("modified") else {}))
                return 200, {"ETag": f'"{n["etag"]}"'}, n
            if method == "DELETE":
                del self.notes[nid]
                if self.trashbin:
                    folder = "/".join(x for x in (self.notes_path, n["category"]) if x)
                    self.trash_file(f"{folder}/{n['title']}.md", note=n)
                return 200, {}, None
        return 405, {}, {"message": "method not allowed"}

    def dav(self, method: str, path: str, headers: Dict[str, str], body: bytes) -> tuple[int, bytes]:
        """Just enough WebDAV for the images of a note (MKCOL, PUT, GET) and
        for the trash bin (PROPFIND, MOVE to restore, DELETE)."""
        from urllib.parse import unquote
        tb = f"/remote.php/dav/trashbin/{self.user}/"
        if path.startswith(tb):
            return self._trashbin(method, unquote(path[len(tb):]).strip("/"), headers)
        prefix = f"/remote.php/dav/files/{self.user}/"
        if not path.startswith(prefix):
            return 404, b""
        rel = unquote(path[len(prefix):]).strip("/")
        if method == "PROPFIND":
            if rel not in self.dirs:
                return 404, b""
            base = f"/remote.php/dav/files/{self.user}/"
            from urllib.parse import quote as _q
            parts = [f"<d:response><d:href>{base}{_q(rel)}/</d:href><d:propstat><d:prop><d:resourcetype>"
                     "<d:collection/></d:resourcetype></d:prop></d:propstat></d:response>"]
            for f in sorted(self.files):
                if f.rsplit("/", 1)[0] == rel:
                    parts.append(f"<d:response><d:href>{base}{_q(f)}</d:href><d:propstat><d:prop>"
                                 "<d:resourcetype/></d:prop></d:propstat></d:response>")
            return 207, ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">' + "".join(parts)
                         + "</d:multistatus>").encode()
        if method == "MKCOL":
            if rel in self.dirs:
                return 405, b""
            self.dirs.add(rel)
            return 201, b""
        if method == "PUT":
            if rel.rsplit("/", 1)[0] not in self.dirs:
                return 409, b""
            if headers.get("if-none-match") == "*" and rel in self.files:
                return 412, b""
            self.files[rel] = body
            return 201, b""
        if method == "GET":
            return (200, self.files[rel]) if rel in self.files else (404, b"")
        return 405, b""

    def _trashbin(self, method: str, rel: str, headers: Dict[str, str]) -> tuple[int, bytes]:
        from urllib.parse import quote, unquote, urlsplit as _split
        if not self.trashbin:
            return 404, b""
        if rel == "trash" and method == "PROPFIND":
            base = f"/remote.php/dav/trashbin/{self.user}/trash/"
            parts = [f"<d:response><d:href>{base}</d:href><d:propstat><d:prop><d:resourcetype>"
                     "<d:collection/></d:resourcetype></d:prop></d:propstat></d:response>"]
            for item, e in self.trash.items():
                parts.append(
                    f"<d:response><d:href>{base}{quote(item)}</d:href><d:propstat><d:prop>"
                    "<d:resourcetype/>"
                    f"<d:getcontentlength>{len((e.get('note') or {}).get('content') or '')}</d:getcontentlength>"
                    f"<nc:trashbin-filename>{e['name']}</nc:trashbin-filename>"
                    f"<nc:trashbin-original-location>{e['location']}</nc:trashbin-original-location>"
                    f"<nc:trashbin-deletion-time>{e['deleted']}</nc:trashbin-deletion-time>"
                    "</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")
            xml = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:nc="http://nextcloud.org/ns" '
                   'xmlns:oc="http://owncloud.org/ns">' + "".join(parts) + "</d:multistatus>")
            return 207, xml.encode()
        if rel.startswith("trash/"):
            item = rel[len("trash/"):]
            e = self.trash.get(item)
            if e is None:
                return 404, b""
            if method == "DELETE":
                del self.trash[item]
                return 204, b""
            if method == "MOVE":
                dest = unquote(_split(headers.get("destination") or "").path)
                if dest != f"/remote.php/dav/trashbin/{self.user}/restore/{item}":
                    return 400, b""
                del self.trash[item]
                if e.get("note"):
                    self.notes[e["note"]["id"]] = e["note"]       # Nextcloud keeps the file id
                return 201, b""
        return 405, b""

    def httpx_handler(self, req):
        import httpx  # only the tests need it; the standalone server runs without
        assert req.headers["authorization"].startswith("Basic ")
        u = urlsplit(str(req.url))
        if u.path.startswith("/remote.php/dav/"):
            self.requests.append((req.method, u.path, {}))
            st, content = self.dav(req.method, u.path, {k.lower(): v for k, v in req.headers.items()},
                                   req.content)
            ext = u.path.rsplit(".", 1)[-1].lower()
            ct = {"png": "image/png", "jpg": "image/jpeg", "txt": "text/plain", "json": "application/json"}.get(ext, "application/octet-stream")
            return httpx.Response(st, content=content, headers={"content-type": ct} if content else {})
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        st, hd, data = self.handle(req.method, u.path, q, {k.lower(): v for k, v in req.headers.items()},
                                   req.content)
        if data is None:
            return httpx.Response(st, headers=hd)
        return httpx.Response(st, headers=hd, json=data)


def serve(port: int) -> None:  # pragma: no cover - dev helper
    """Plain HTTP server around one FakeNotes, with a few fictional notes."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    fake = FakeNotes()
    fake.add("Shopping list", "Shopping list\n\n- [ ] Bread\n- [x] Milk\n- [ ] Apples", "Home")
    fake.add("Trip to Lisbon", "# Trip to Lisbon\n\nFlights on **May 3rd**, hotel near the river.",
             "Travel", favorite=True)
    fake.add("Meeting notes", "Meeting notes\n\nDiscuss the roadmap and the new app.", "Work/Projects")

    class H(BaseHTTPRequestHandler):
        def _go(self):
            u = urlsplit(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            n = int(self.headers.get("content-length") or 0)
            st, hd, data = fake.handle(self.command, u.path, q,
                                       {k.lower(): v for k, v in self.headers.items()},
                                       self.rfile.read(n) if n else b"")
            raw = b"" if data is None else json.dumps(data).encode()
            self.send_response(st)
            for k, v in hd.items():
                self.send_header(k, v)
            if raw:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = do_PUT = do_DELETE = _go

        def log_message(self, *a):
            pass

    # test hook: POST /_edit/<id> {content} edits a note "from another device"
    orig = fake.handle

    def handle(method, path, query, headers, body):
        if path.startswith("/_edit/") and method == "POST":
            nid = int(path.rsplit("/", 1)[1])
            d = json.loads(body or b"{}")
            return 200, {}, fake.edit(nid, **d)
        if path == "/_dump" and method == "GET":
            return 200, {}, list(fake.notes.values())
        return orig(method, path, query, headers, body)
    fake.handle = handle  # type: ignore[assignment]
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()


if __name__ == "__main__":  # pragma: no cover
    import sys
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8823)
