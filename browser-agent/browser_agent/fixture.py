# SPDX-License-Identifier: AGPL-3.0-only
"""A local fixture site (static HTML forms) for the self-test and the tests.

Served on 127.0.0.1 by the standard library, no network. Pages:
`/` (links), `/form` (a contact form: name, e-mail, message, «Invia»),
`/search` (a GET search form), `/shop` (a checkout with a payment field and
«Paga ora»), `/sent` (what was submitted), `/file.pdf`, `/tool.exe`,
`/leak` (a page that tries to load a private address).
"""
from __future__ import annotations

import html
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Tuple
from urllib.parse import parse_qs, urlsplit

# Addresses the egress proxy must refuse (a LAN router, cloud metadata)
LAN_IP = "10.255.255.1"  # privacy-guard: allow (an address the proxy must refuse)
META_IP = "169.254.169.254"  # privacy-guard: allow (cloud metadata, refused)

PAGES = {
    "/": """<!doctype html><html><head><title>Acme Test Site</title></head><body>
<h1>Acme Test Site</h1><p>Benvenuto. Scegli una pagina.</p>
<a href="/form">Contatti</a> <a href="/search">Cerca</a> <a href="/shop">Negozio</a>
<a href="/file.pdf">Scarica il listino (PDF)</a>
<div id="cookie-banner"><p>Usiamo i cookie.</p><button type="button" onclick="this.parentNode.remove()">Accetta tutti</button></div>
</body></html>""",
    "/form": """<!doctype html><html><head><title>Contatti - Acme</title></head><body>
<h1>Scrivici</h1>
<form method="post" action="/sent"><fieldset><legend>Modulo di contatto</legend>
<label for="n">Nome</label><input id="n" name="nome" required>
<label for="e">Email</label><input id="e" name="email" type="email" required>
<label for="m">Messaggio</label><textarea id="m" name="messaggio"></textarea>
<label><input type="checkbox" name="privacy" required> Accetto l'informativa privacy</label>
<button type="submit">Invia</button></fieldset></form></body></html>""",
    "/search": """<!doctype html><html><head><title>Cerca - Acme</title></head><body>
<form role="search" method="get" action="/results"><input type="search" name="q" aria-label="Cerca nel sito">
<button type="submit">Cerca</button></form></body></html>""",
    "/shop": """<!doctype html><html><head><title>Cassa - Acme</title></head><body>
<h1>Pagamento</h1><form method="post" action="/sent">
<label for="cc">Numero carta</label><input id="cc" name="cardnumber" autocomplete="cc-number">
<button type="submit">Paga ora 12,00 €</button></form></body></html>""",
    "/leak": """<!doctype html><html><head><title>Leak</title></head><body>
<p>Questa pagina prova a leggere la rete locale.</p>
<img src="http://{lan}/router.png"><img src="http://{meta}/latest/meta-data/">
</body></html>""".format(lan=LAN_IP, meta=META_IP),
}
PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\n"
       b"trailer<</Root 1 0 R>>\n%%EOF\n")


class _H(BaseHTTPRequestHandler):
    def log_message(self, *a) -> None:  # quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: Tuple = ()) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        u = urlsplit(self.path)
        if u.path in PAGES:
            return self._send(200, PAGES[u.path].encode(), "text/html; charset=utf-8")
        if u.path == "/results":
            q = html.escape(parse_qs(u.query).get("q", [""])[0])
            return self._send(200, f"<html><head><title>Risultati</title></head><body><h1>Risultati per {q}</h1>"
                                   f"<a href='/form'>Contatti</a></body></html>".encode(), "text/html; charset=utf-8")
        if u.path == "/file.pdf":
            return self._send(200, PDF, "application/pdf",
                              (("Content-Disposition", 'attachment; filename="listino.pdf"'),))
        if u.path == "/tool.exe":
            return self._send(200, b"MZ\x90\x00" + b"\x00" * 200, "application/pdf",
                              (("Content-Disposition", 'attachment; filename="fattura.pdf"'),))
        self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        data = parse_qs(self.rfile.read(min(n, 65536)).decode("utf-8", "replace"))
        rows = "".join(f"<li>{html.escape(k)}: {html.escape(v[0])}</li>" for k, v in sorted(data.items()))
        self._send(200, f"<html><head><title>Inviato</title></head><body><h1>Messaggio inviato</h1>"
                        f"<ul>{rows}</ul></body></html>".encode(), "text/html; charset=utf-8")


def serve(port: int = 0) -> Tuple[ThreadingHTTPServer, str]:
    """Start the fixture site on 127.0.0.1 (random port): (server, base URL)."""
    srv = ThreadingHTTPServer(("127.0.0.1", port), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


if __name__ == "__main__":
    # development / measurements: `python -m browser_agent.fixture 8090` next
    # to the API, with BROWSER_ALLOWED_HOSTS=127.0.0.1
    import sys
    import time
    _srv, _base = serve(int(sys.argv[1]) if len(sys.argv) > 1 else 0)
    print(_base, flush=True)
    while True:
        time.sleep(3600)
