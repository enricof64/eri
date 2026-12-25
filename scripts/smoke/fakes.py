#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Fake providers for scripts/smoke-files-share-search.sh. Standard library only, invented data.

One process, three small servers:
  :8899  fake attachment gate  POST /v1/scan -> {"verdict": "delivered"}; a body containing FAKE-MALWARE-MARKER is blocked
  :8888  fake metasearch       GET /search?q=..&format=json -> two engines, two results   (SearXNG-shaped)
                               GET /page                    -> a small HTML page on the search gateway's network
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

MARKER = b"FAKE-MALWARE-MARKER"


class Gate(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        if self.path != "/v1/scan":
            self.send_response(404); self.end_headers(); return
        out = {"verdict": "blocked", "reason": "malware"} if MARKER in body else {"verdict": "delivered"}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Meta(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, ctype, data):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/search":
            q = parse_qs(u.query).get("q", [""])[0]
            res = {
                "query": q,
                "results": [
                    {"title": f"Smoke result one for {q}", "url": "https://docs.example.org/one", "content": "first invented snippet", "engine": "alpha"},
                    {"title": f"Smoke result two for {q}", "url": "https://docs.example.org/two", "content": "second invented snippet", "engine": "beta"},
                ],
                "answers": [], "infoboxes": [], "unresponsive_engines": [],
            }
            self._send(200, "application/json", json.dumps(res).encode())
        elif u.path == "/page":
            self._send(200, "text/html", b"<html><head><title>Smoke page</title></head><body><h1>Smoke page</h1><p>invented text</p></body></html>")
        else:
            self._send(404, "text/plain", b"no")


def serve(port, handler):
    ThreadingHTTPServer(("0.0.0.0", port), handler).serve_forever()


if __name__ == "__main__":
    threading.Thread(target=serve, args=(8899, Gate), daemon=True).start()
    serve(8888, Meta)
