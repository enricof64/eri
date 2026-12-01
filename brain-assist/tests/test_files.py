# SPDX-License-Identifier: AGPL-3.0-only
"""Condividi con ERI: file allegati al turno (REST multipart `file`, WS
`file`/`file_start`/`file_chunk`/`file_end`), tetti, riconoscimento del tipo,
estrazione del testo, strumenti `paperless_upload`/`nextcloud_upload` con le
loro serrature (ordine esplicito, conferma, permessi per ruolo, mai
sovrascrivere). Paperless e Nextcloud sono finti (httpx.MockTransport)."""
import base64
import io
import json
import re
from urllib.parse import unquote, urlsplit

import httpx
import pytest

from assist import attachments, docstores, orchestrator
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext, files as ftools
from conftest import bearer
from test_ws import _hello, _open, _until_done


# ── fixture ─────────────────────────────────────────────────────────────────

def _pdf(text: str) -> bytes:
    """Un PDF minimo VERO con una riga di testo (pypdf lo legge)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for o in offs:
        out += b"%010d 00000 n \n" % o
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


class Paperless:
    def __init__(self):
        self.tags = {1: "casa", 2: "cleo"}
        self.correspondents = {7: "Acme Energia"}
        self.uploads = []
        self.task_status = "SUCCESS"
        self.next_doc = 100

    def handle(self, req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == "Token pltok"
        p = req.url.path
        q = dict(req.url.params)
        if p in ("/api/tags/", "/api/correspondents/") and req.method == "GET":
            table = self.tags if "tags" in p else self.correspondents
            if "name__iexact" in q:
                res = [{"id": i, "name": n} for i, n in table.items()
                       if n.lower() == q["name__iexact"].lower()]
            else:
                res = [{"id": i, "name": n} for i, n in table.items()
                       if q["name__icontains"].lower() in n.lower()]
            return httpx.Response(200, json={"results": res})
        if p == "/api/tags/" and req.method == "POST":
            i = max(self.tags) + 1
            self.tags[i] = json.loads(req.content)["name"]
            return httpx.Response(201, json={"id": i, "name": self.tags[i]})
        if p == "/api/documents/post_document/":
            body = req.content
            ctype = req.headers["content-type"]
            self.uploads.append({"body": body, "ctype": ctype})
            return httpx.Response(200, json=f"task-{len(self.uploads)}")
        if p == "/api/tasks/":
            self.next_doc += 1
            if self.task_status == "PENDING":
                return httpx.Response(200, json=[{"status": "PENDING"}])
            if self.task_status == "FAILURE":
                return httpx.Response(200, json=[{"status": "FAILURE",
                                                  "result": "Not consuming x.pdf: It is a duplicate of y"}])
            return httpx.Response(200, json=[{"status": "SUCCESS", "related_document": "42"}])
        return httpx.Response(404)

    def fields(self, i=-1):
        """Campi del multipart caricato (nome -> lista di valori)."""
        up = self.uploads[i]
        bnd = up["ctype"].split("boundary=")[1].encode()
        out = {}
        for part in up["body"].split(b"--" + bnd)[1:-1]:
            head, _, val = part.partition(b"\r\n\r\n")
            name = re.search(rb'name="([^"]+)"', head).group(1).decode()
            fn = re.search(rb'filename="([^"]+)"', head)
            v = val[:-2]
            out.setdefault(name, []).append((fn.group(1).decode(), v) if fn else v.decode())
        return out


class Nextcloud:
    """WebDAV finto: cartelle e file in memoria sotto /remote.php/dav/files/admin."""
    BASE = "/remote.php/dav/files/admin"

    def __init__(self):
        self.dirs = {"", "Lavoro", "Documenti", "Documenti/Casa", "Lavori vecchi"}
        self.files = {"Lavoro/fattura.pdf": b"old"}
        self.puts = []
        self.mkcols = []

    def rel(self, req) -> str:
        p = unquote(urlsplit(str(req.url)).path)
        assert p.startswith(self.BASE)
        return p[len(self.BASE):].strip("/")

    def _resp(self, href_rel, is_dir):
        href = self.BASE + ("/" + href_rel if href_rel else "") + ("/" if is_dir else "")
        rt = "<d:resourcetype><d:collection/></d:resourcetype>" if is_dir else "<d:resourcetype/>"
        return f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{rt}</d:prop></d:propstat></d:response>"

    def handle(self, req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"].startswith("Basic ")
        rel = self.rel(req)
        if req.method == "PROPFIND":
            if rel in self.dirs:
                items = [self._resp(rel, True)]
                if req.headers.get("depth") == "1":
                    pre = rel + "/" if rel else ""
                    for d in sorted(self.dirs):
                        if d and d.startswith(pre) and "/" not in d[len(pre):]:
                            items.append(self._resp(d, True))
                    for f in sorted(self.files):
                        if f.startswith(pre) and "/" not in f[len(pre):]:
                            items.append(self._resp(f, False))
            elif rel in self.files:
                items = [self._resp(rel, False)]
            else:
                return httpx.Response(404)
            xml = '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">' + "".join(items) + "</d:multistatus>"
            return httpx.Response(207, content=xml.encode())
        if req.method == "MKCOL":
            self.mkcols.append(rel)
            if rel in self.dirs:
                return httpx.Response(405)
            self.dirs.add(rel)
            return httpx.Response(201)
        if req.method == "PUT":
            self.puts.append((rel, dict(req.headers)))
            if req.headers.get("if-none-match") == "*" and rel in self.files:
                return httpx.Response(412)
            self.files[rel] = req.content
            return httpx.Response(201)
        if req.method == "DELETE":
            self.files.pop(rel, None)
            return httpx.Response(204)
        return httpx.Response(405)


@pytest.fixture
def stores(fake, monkeypatch):
    pl, nc = Paperless(), Nextcloud()
    docstores.reset_cache()
    ftools.DRAFTS.clear()
    monkeypatch.setenv("PUBLIC_PAPERLESS_URL", "https://paper.example")
    monkeypatch.setenv("PUBLIC_NEXTCLOUD_URL", "https://cloud.example")
    monkeypatch.setattr(ftools, "PAPERLESS_WAIT_S", 0.3)
    fake.routes["GET mem0/v1/internal/connections/paperless"] = lambda r: httpx.Response(
        200, json={"service": "paperless", "scope": "shared",
                   "config": {"url": "http://pl", "token": "pltok"}})
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(
        200, json={"service": "nextcloud", "scope": "per_user", "users": {
            "erin": {"url": "http://nc", "user": "admin", "password": "ncpw", "path": "/"}}})
    orig = fake.handler

    def handler(req):
        if req.url.host == "pl":
            fake.calls.append(req)
            return pl.handle(req)
        if req.url.host == "nc":
            fake.calls.append(req)
            return nc.handle(req)
        return orig(req)
    from assist import http
    http.reset(httpx.MockTransport(handler))
    yield pl, nc
    docstores.reset_cache()
    ftools.DRAFTS.clear()


def _tok(fake, tok="sbmcp_e", scope="erin+family", allowed=("erin", "family")):
    fake.add_token(tok, scope, list(allowed))
    return bearer(tok)


def _post(client, fake, text, files=(), session_id=None, tok=None):
    data = {"text": text}
    if session_id:
        data["session_id"] = session_id
    mp = [("file", f) for f in files]
    if not mp:
        return client.post("/v1/assist", json=data, headers=tok or _tok(fake))
    return client.post("/v1/assist", data=data, files=mp, headers=tok or _tok(fake))


def _last_user(fake):
    return [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "user"][-1]


def _tool_results(fake):
    """Risultati degli strumenti del turno corrente (dopo l'ultimo messaggio utente)."""
    msgs = fake.llm_requests[-1]["messages"]
    last_user = max(i for i, m in enumerate(msgs) if m["role"] == "user")
    return [m["content"] for m in msgs[last_user:] if m["role"] == "tool"]


# ── attachments.py ──────────────────────────────────────────────────────────

def test_sniff_believes_bytes_not_labels():
    assert attachments.sniff(b"%PDF-1.7 ...", "text/plain", "x.txt") == "application/pdf"
    assert attachments.sniff(b"a;b\n1;2\n", "application/pdf", "dati.csv") == "text/csv"
    assert attachments.sniff(b"# Titolo\n", None, "nota.md") == "text/markdown"
    assert attachments.sniff(b"PK\x03\x04xxxx", None, "lettera.docx").endswith("wordprocessingml.document")
    assert attachments.sniff(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20, "application/octet-stream", "a") == "image/png"
    # binario con etichetta «testo»: non ci si fida
    assert attachments.sniff(b"\x00\x01\x02\x03" * 10, "text/plain", "x.bin") == "application/octet-stream"
    assert attachments.sniff(b"\x00\x01\x02\x03" * 10, "application/x-foo", "x.bin") == "application/x-foo"


@pytest.mark.parametrize("raw,expected", [
    ("../../etc/passwd", "passwd"), ("C:\\Users\\x\\doc.pdf", "doc.pdf"), ("..", "file"),
    ("a\x00b\nc.txt", "a_b_c.txt"), (".hidden", "hidden"), ("", "file"),
    ("x" * 300 + ".pdf", "x" * 116 + ".pdf"),
])
def test_safe_filename(raw, expected):
    assert attachments.safe_filename(raw) == expected


def test_text_file_is_read_and_truncated(monkeypatch):
    monkeypatch.setenv("FILE_TEXT_CHARS", "500")
    monkeypatch.setenv("FILE_TEXT_KEEP_CHARS", "500")
    a = attachments.from_bytes(("riga\n" * 400).encode(), "lista.txt", "text/plain")
    assert a.kind == "text" and a.text_truncated and len(a.text) <= 501
    a = attachments.from_bytes("Città: Évian".encode("latin-1"), "x.txt", None)
    assert a.kind == "text" and "vian" in a.text


def test_pdf_text_extracted():
    pytest.importorskip("pypdf")
    a = attachments.from_bytes(_pdf("Bolletta Acme ottobre 2026 totale 81 euro"), "bolletta", None)
    assert a.kind == "pdf" and a.name == "bolletta.pdf" and a.pages == 1
    assert "Bolletta Acme" in a.text


def test_pdf_without_pypdf_is_metadata_only(monkeypatch):
    monkeypatch.setattr(attachments, "_pypdf", None)
    a = attachments.from_bytes(_pdf("segreto"), "x.pdf", None)
    assert a.kind == "pdf" and a.text is None and a.pages is None
    blk = attachments.turn_block([a])
    assert "I could NOT read" in blk and "pypdf" in blk


def test_caps(monkeypatch):
    monkeypatch.setenv("FILE_MAX_BYTES", "1000")
    with pytest.raises(attachments.ApiError) as e:
        attachments.from_bytes(b"x" * 1001, "a.txt", None)
    assert e.value.code == "file.too_large" and e.value.status_code == 413
    with pytest.raises(attachments.ApiError) as e:
        attachments.from_bytes(b"", "a.txt", None)
    assert e.value.code == "file.empty"


def test_chunked_upload_checks_size_on_every_chunk(monkeypatch):
    monkeypatch.setenv("FILE_MAX_BYTES", "2000")
    up = attachments.Upload("t1", "a.txt", "text/plain", 1500)
    up.add_b64(base64.b64encode(b"a" * 1000).decode())
    with pytest.raises(attachments.ApiError) as e:
        up.add_b64(base64.b64encode(b"a" * 1000).decode())      # oltre la size annunciata
    assert e.value.code == "file.too_large"
    with pytest.raises(attachments.ApiError) as e:
        attachments.Upload("t1", "a.txt", "text/plain", 5000)
    assert e.value.code == "file.too_large"
    up = attachments.Upload("t1", "a.txt", "text/plain", 10)
    up.add_b64(base64.b64encode(b"abc").decode())
    with pytest.raises(attachments.ApiError) as e:
        up.finish()
    assert e.value.code == "file.incomplete"


def test_large_photo_kept_whole_but_reduced_for_the_model():
    PIL = pytest.importorskip("PIL.Image")
    buf = io.BytesIO()
    PIL.effect_noise((2400, 1800), 80).convert("RGB").save(buf, "PNG")
    raw = buf.getvalue()
    assert len(raw) > 3 * 1024 * 1024        # oltre il tetto delle immagini P3
    a = attachments.from_bytes(raw, "foto.png", "image/png")
    assert a.kind == "image" and a.data == raw
    assert a.image is not None and a.image.resized and max(a.image.width, a.image.height) == 896


def test_memory_cap_drops_oldest_session_attachments(monkeypatch):
    monkeypatch.setenv("ATTACH_MEM_MAX_BYTES", "150")
    p = Principal("erin", ("erin",), "t", "erin")
    orchestrator.SESSIONS.clear()
    s1 = orchestrator.get_session(p, "s1")
    s2 = orchestrator.get_session(p, "s2")
    attachments.store(s1, [attachments.from_bytes(b"a" * 100, "a.txt", None)])
    attachments.store(s2, [attachments.from_bytes(b"b" * 100, "b.txt", None)])
    assert s1.attachments == [] and len(s2.attachments) == 1
    orchestrator.SESSIONS.clear()


# ── REST multipart ──────────────────────────────────────────────────────────

def test_rest_file_turn_puts_text_in_turn_not_in_history(client, fake):
    fake.llm_reply("È una lista della spesa.")
    r = _post(client, fake, "Riassumilo", files=[("spesa.txt", b"latte\npane\nuova\n", "text/plain")])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["timings"]["files"][0]["name"] == "spesa.txt"
    assert d["timings"]["files"][0]["kind"] == "text"
    user = _last_user(fake)["content"]
    assert "«spesa.txt»" in user and "latte" in user and '<dati_esterni fonte="file allegato: spesa.txt"' in user
    sess = orchestrator.SESSIONS[d["session_id"]]
    hist_user = [m for m in sess.history if m["role"] == "user"][0]["content"]
    assert "latte" not in hist_user and "spesa.txt" in hist_user
    assert sess.attachments[0].data == b"latte\npane\nuova\n"
    # turno dopo, senza file: il modello sa che il file c'e' ancora
    fake.llm_reply("Ok")
    _post(client, fake, "e quindi?", session_id=d["session_id"])
    assert "still available" in _last_user(fake)["content"]


def test_rest_file_without_text_gets_default_question(client, fake):
    fake.llm_reply("È un PDF.")
    r = _post(client, fake, "", files=[("a.pdf", _pdf("ciao"), "application/pdf")])
    assert r.status_code == 200
    assert "Ti ho condiviso questo file" in _last_user(fake)["content"]


def test_rest_image_file_goes_to_vision_and_stays_as_file(client, fake):
    PIL = pytest.importorskip("PIL.Image")
    buf = io.BytesIO()
    PIL.new("RGB", (40, 30), (1, 2, 3)).save(buf, "JPEG")
    fake.llm_reply("Un quadrato scuro.")
    r = _post(client, fake, "Cos'è?", files=[("foto.jpg", buf.getvalue(), "image/jpeg")])
    assert r.status_code == 200
    content = _last_user(fake)["content"]
    assert isinstance(content, list) and any(p["type"] == "image_url" for p in content)
    assert r.json()["timings"]["image"]["source"] == "gallery"


def test_rest_caps(client, fake, monkeypatch):
    monkeypatch.setenv("FILE_MAX_BYTES", "100")
    r = _post(client, fake, "x", files=[("a.txt", b"x" * 101, "text/plain")])
    assert r.status_code == 413 and r.json()["error"]["code"] == "file.too_large"
    monkeypatch.setenv("FILE_MAX_COUNT", "2")
    r = _post(client, fake, "x", files=[(f"{i}.txt", b"x", "text/plain") for i in range(3)])
    assert r.status_code == 413 and r.json()["error"]["code"] == "file.too_many"


# ── WebSocket ───────────────────────────────────────────────────────────────

def test_ws_chunked_file_reaches_the_turn(client, fake):
    fake.llm_reply("Ricevuto.")
    data = ("x" * 3000).encode()
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        ws.send_text(json.dumps({"type": "file_start", "turn_id": "t1", "name": "note.md",
                                 "mime": "text/markdown", "size": len(data)}))
        for i in range(0, len(data), 1000):
            ws.send_text(json.dumps({"type": "file_chunk", "turn_id": "t1",
                                     "data_b64": base64.b64encode(data[i:i + 1000]).decode()}))
        ws.send_text(json.dumps({"type": "file_end", "turn_id": "t1"}))
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "riassumilo"}))
        msgs, _ = _until_done(ws)
    done = msgs[-1]
    assert done["type"] == "done" and done["timings"]["files"][0]["bytes"] == 3000
    assert "«note.md»" in _last_user(fake)["content"]


def test_ws_file_errors_and_orphans(client, fake):
    fake.llm_reply("ok")
    with _open(client, fake) as ws:
        _hello(ws, tts=False)
        ws.send_text(json.dumps({"type": "file_chunk", "turn_id": "t1", "data_b64": "eA=="}))
        assert json.loads(ws.receive_text())["code"] == "file.no_start"
        ws.send_text(json.dumps({"type": "file", "turn_id": "t1", "name": "a.txt", "data_b64": ""}))
        assert json.loads(ws.receive_text())["code"] == "file.empty"
        # file del turno t0, testo del turno t2: il file e' orfano
        ws.send_text(json.dumps({"type": "file", "turn_id": "t0", "name": "a.txt",
                                 "data_b64": base64.b64encode(b"segreto").decode()}))
        ws.send_text(json.dumps({"type": "text", "turn_id": "t2", "text": "ciao"}))
        msgs, _ = _until_done(ws)
    assert "files" not in msgs[-1]["timings"]
    assert "segreto" not in json.dumps(fake.llm_requests[-1])


# ── permessi ────────────────────────────────────────────────────────────────

def _ctx(user="erin", token="t", role=None, text="mettilo su paperless", turn="r1", sess=None):
    p = Principal(user, (user,), token, user)
    if sess is None:
        sess = orchestrator.Session(id="s-perm", user_id=user, token_name=token)
        attachments.store(sess, [attachments.from_bytes(b"ciao", "a.txt", None)])
    return ToolContext(principal=p, session=sess, user_text=text, turn_id=turn,
                       channel={"role": role} if role else {})


@pytest.mark.parametrize("user,token,role,ok", [
    ("erin", "app", None, True),
    ("erin", "wa", "owner", True),
    ("cleo", "wa", "partner", True),
    ("family", "wa", "couple_group", False),
    ("erin", "wa", "couple_group", False),
    ("secretary", "channel:secretary", "secretary", False),
    ("family", "app-family", None, False),
])
def test_permissions_per_role(user, token, role, ok):
    assert ftools.allowed(_ctx(user, token, role)) is ok


def test_couple_group_and_secretary_are_not_offered_the_tools():
    from assist.channels import identity
    assert "paperless_upload" not in identity.COUPLE_TOOLS
    assert "nextcloud_upload" not in identity.SECRETARY_TOOLS_AVAIL
    assert identity.profile_for("partner").tools is None        # = tutti, come l'app


def test_denied_profile_gets_refusal_without_calls(stores):
    import asyncio
    pl, nc = stores
    for name in ("paperless_upload", "nextcloud_upload"):
        out = asyncio.run(REGISTRY[name].handler(_ctx("family", "x"), {"folder": "Lavoro"}))
        assert out == ftools.DENIED
        out = asyncio.run(REGISTRY[name].handler(_ctx("erin", "wa", "couple_group"),
                                                 {"folder": "Lavoro"}))
        assert out == ftools.DENIED
    assert not pl.uploads and not nc.puts


# ── paperless_upload ────────────────────────────────────────────────────────

def test_paperless_direct_when_user_names_paperless(client, fake, stores):
    pl, _ = stores
    fake.llm_reply(tool_calls=[("paperless_upload", {"title": "Bolletta Acme ottobre",
                                                    "tags": "casa, bollette",
                                                    "correspondent": "acme"})])
    fake.llm_reply("Archiviata.")
    r = _post(client, fake, "Aggiungilo a Paperless", files=[("acme.pdf", _pdf("ACME"), "application/pdf")])
    assert r.status_code == 200 and "confirm" not in r.json()
    assert len(pl.uploads) == 1
    f = pl.fields()
    assert f["title"] == ["Bolletta Acme ottobre"]
    assert f["document"][0][0] == "acme.pdf" and f["document"][0][1].startswith(b"%PDF-")
    assert sorted(f["tags"]) == ["1", "3"]                      # casa + bollette (creato)
    assert f["correspondent"] == ["7"]                          # «acme» → Acme Energia (unico)
    res = _tool_results(fake)[0]
    assert "document 42" in res and "https://paper.example/documents/42/details" in res
    assert "new tags created: bollette" in res


def test_paperless_refuses_without_explicit_order(client, fake, stores):
    pl, _ = stores
    fake.llm_reply(tool_calls=[("paperless_upload", {})])
    fake.llm_reply("Vuoi che lo archivi?")
    _post(client, fake, "Che cos'è questo?", files=[("a.txt", b"ciao", "text/plain")])
    assert not pl.uploads and "only when the user asks" in _tool_results(fake)[0]


def test_paperless_confirmation_flow(client, fake, stores):
    pl, _ = stores
    fake.llm_reply(tool_calls=[("paperless_upload", {"title": "Contratto"})])
    fake.llm_reply("Lo archivio in Paperless?")
    r = _post(client, fake, "Archivialo", files=[("c.pdf", _pdf("contratto"), "application/pdf")])
    d = r.json()
    assert not pl.uploads
    assert d["confirm"]["tool"] == "paperless_upload" and "Paperless" in d["confirm"]["text"]
    cid = d["confirm"]["id"]
    # stesso turno: il modello non puo' confermare da se'
    ctx = _ctx(text="sì", turn="stesso", sess=orchestrator.SESSIONS[d["session_id"]])
    ctx.principal = Principal("erin", ("erin", "family"), "t", "erin+family")
    ftools.DRAFTS[cid].turn_id = "stesso"
    import asyncio
    out = asyncio.run(REGISTRY["paperless_upload"].handler(ctx, {"confirm_id": cid}))
    assert "NEXT message" in out and not pl.uploads
    ftools.DRAFTS[cid].turn_id = "vecchio"
    # turno dopo, ma non è un sì
    fake.llm_reply(tool_calls=[("paperless_upload", {"confirm_id": cid})])
    fake.llm_reply("Ok, cosa cambio?")
    _post(client, fake, "no aspetta, cambia titolo", session_id=d["session_id"])
    assert not pl.uploads and "not an explicit confirmation" in _tool_results(fake)[0]
    # turno dopo, sì
    fake.llm_reply(tool_calls=[("paperless_upload", {"confirm_id": cid})])
    fake.llm_reply("Fatto.")
    r2 = _post(client, fake, "sì, procedi", session_id=d["session_id"])
    assert len(pl.uploads) == 1 and pl.fields()["title"] == ["Contratto"]
    assert "confirm" not in r2.json()
    # una richiesta, un'esecuzione
    fake.llm_reply(tool_calls=[("paperless_upload", {"confirm_id": cid})])
    fake.llm_reply("…")
    _post(client, fake, "sì", session_id=d["session_id"])
    assert len(pl.uploads) == 1 and "expired" in _tool_results(fake)[0]


def test_paperless_draft_bound_to_session_and_token(client, fake, stores):
    pl, _ = stores
    fake.llm_reply(tool_calls=[("paperless_upload", {})])
    fake.llm_reply("Procedo?")
    d = _post(client, fake, "archivialo", files=[("a.txt", b"x", "text/plain")]).json()
    cid = d["confirm"]["id"]
    # un'altra sessione (anche dello stesso utente) non puo' usare quella conferma
    fake.llm_reply(tool_calls=[("paperless_upload", {"confirm_id": cid})])
    fake.llm_reply("…")
    _post(client, fake, "sì")
    assert not pl.uploads and "expired" in _tool_results(fake)[0]


def test_paperless_routing_tag_for_cleo_and_failure_reported(client, fake, stores, monkeypatch):
    pl, _ = stores
    monkeypatch.setenv("PAPERLESS_TAG_USERS", "cleo=cleo;family=family,famiglia")
    pl.task_status = "FAILURE"
    fake.llm_reply(tool_calls=[("paperless_upload", {})])
    fake.llm_reply("Era un doppione.")
    tok = _tok(fake, "sbmcp_c", "cleo+family", ("cleo", "family"))
    _post(client, fake, "mettilo su paperless", files=[("x.pdf", _pdf("x"), "application/pdf")], tok=tok)
    assert pl.fields()["tags"] == ["2"]
    assert "duplicate" in _tool_results(fake)[0]


def test_paperless_pending_task_follows_up_with_notification(client, fake, stores, monkeypatch):
    pl, _ = stores
    pl.task_status = "PENDING"
    sent = []

    async def fake_notify(user_id, payload, channel=None, *, category=None, source=None, app=None):
        sent.append((user_id, payload))
    from assist import notify
    monkeypatch.setattr(notify, "notify", fake_notify)
    monkeypatch.setattr(ftools, "PAPERLESS_BG_WAIT_S", 0.2)
    fake.llm_reply(tool_calls=[("paperless_upload", {})])
    fake.llm_reply("In elaborazione.")
    _post(client, fake, "aggiungilo a paperless", files=[("x.pdf", _pdf("x"), "application/pdf")])
    assert "processing" in _tool_results(fake)[0]
    import time
    t = time.time()
    while not sent and time.time() - t < 3:
        client.get("/health")        # fa girare il loop del TestClient
        time.sleep(0.05)
    assert sent and sent[0][0] == "erin" and "ancora in elaborazione" in sent[0][1]["body"]


def test_paperless_not_configured(client, fake, stores, monkeypatch):
    fake.routes["GET mem0/v1/internal/connections/paperless"] = lambda r: httpx.Response(
        200, json={"service": "paperless", "scope": "shared", "config": {}})
    monkeypatch.delenv("PAPERLESS_URL", raising=False)
    fake.llm_reply(tool_calls=[("paperless_upload", {})])
    fake.llm_reply("Non configurato.")
    _post(client, fake, "aggiungilo a paperless", files=[("x.txt", b"x", "text/plain")])
    assert "is not configured" in _tool_results(fake)[0]


# ── nextcloud_upload ────────────────────────────────────────────────────────

def test_nextcloud_existing_folder_named_by_user_goes_direct_and_never_overwrites(client, fake, stores):
    _, nc = stores
    fake.llm_reply(tool_calls=[("nextcloud_upload", {"folder": "lavoro"})])
    fake.llm_reply("Messo in Lavoro.")
    r = _post(client, fake, "Mettilo in Nextcloud nella cartella Lavoro",
              files=[("fattura.pdf", _pdf("nuova"), "application/pdf")])
    assert "confirm" not in r.json()
    assert nc.files["Lavoro/fattura.pdf"] == b"old"                     # intatto
    assert nc.files["Lavoro/fattura (2).pdf"].startswith(b"%PDF-")
    assert all(h.get("if-none-match") == "*" for _p, h in nc.puts)
    res = _tool_results(fake)[0]
    assert "«fattura.pdf» already existed" in res and "/Lavoro" in res
    assert "https://cloud.example/index.php/apps/files/?dir=/Lavoro&scrollto=fattura%20%282%29.pdf" in res


def test_nextcloud_put_race_412_moves_to_next_name(stores):
    _, nc = stores
    import asyncio
    conf = docstores.NextcloudConf("http://nc", "admin", "pw")
    nc.files["Lavoro/a.txt"] = b"x"        # comparso fra il controllo e il PUT
    name = asyncio.run(docstores.put_new(conf, "Lavoro", "a.txt", b"new", "text/plain"))
    assert name == "a (2).txt" and nc.files["Lavoro/a.txt"] == b"x"


def test_nextcloud_missing_folder_created_only_after_confirmation(client, fake, stores):
    _, nc = stores
    fake.llm_reply(tool_calls=[("nextcloud_upload", {"folder": "Lavoro/Clienti 2026"})])
    fake.llm_reply("La cartella non esiste: la creo?")
    d = _post(client, fake, "mettilo in nextcloud in Lavoro/Clienti 2026",
              files=[("o.txt", b"offerta", "text/plain")]).json()
    assert not nc.mkcols and not nc.puts
    assert "non esiste" in d["confirm"]["text"] and "/Lavoro/Clienti 2026" in d["confirm"]["text"]
    fake.llm_reply(tool_calls=[("nextcloud_upload", {"confirm_id": d["confirm"]["id"]})])
    fake.llm_reply("Fatto.")
    _post(client, fake, "sì", session_id=d["session_id"])
    assert nc.mkcols == ["Lavoro/Clienti 2026"]
    assert nc.files["Lavoro/Clienti 2026/o.txt"] == b"offerta"


def test_nextcloud_folder_not_named_by_user_needs_confirmation(client, fake, stores):
    _, nc = stores
    fake.llm_reply(tool_calls=[("nextcloud_upload", {"folder": "Documenti/Casa"})])
    fake.llm_reply("Lo metto in Documenti/Casa?")
    d = _post(client, fake, "salvalo su nextcloud dove ti sembra giusto",
              files=[("a.txt", b"x", "text/plain")]).json()
    assert not nc.puts and "Documenti/Casa" in d["confirm"]["text"]


def test_nextcloud_suggests_similar_folders(stores):
    _, nc = stores
    import asyncio
    conf = docstores.NextcloudConf("http://nc", "admin", "pw")
    m = asyncio.run(docstores.resolve_folder(conf, "Lavor"))
    assert m.missing == ["Lavor"] and "Lavoro" in m.suggestions
    m = asyncio.run(docstores.resolve_folder(conf, "documenti/CASA"))
    assert m.path == "Documenti/Casa" and not m.missing
    with pytest.raises(docstores.StoreError):
        asyncio.run(docstores.resolve_folder(conf, "../etc"))


def test_nextcloud_not_configured_for_cleo_unless_fallback_root(client, fake, stores, monkeypatch):
    _, nc = stores
    tok = _tok(fake, "sbmcp_c", "cleo+family", ("cleo", "family"))
    fake.llm_reply(tool_calls=[("nextcloud_upload", {"folder": "Lavoro"})])
    fake.llm_reply("Non collegato.")
    _post(client, fake, "mettilo in nextcloud in Lavoro", files=[("a.txt", b"x", "text/plain")], tok=tok)
    assert "is not linked" in _tool_results(fake)[0] and not nc.puts
    # ripiego: l'account dell'utente principale, ma SOLO sotto «Cleo/»
    monkeypatch.setenv("NEXTCLOUD_FALLBACK_ROOTS", "cleo=Cleo")
    nc.dirs |= {"Cleo", "Cleo/Lavoro"}
    docstores.reset_cache()
    fake.llm_reply(tool_calls=[("nextcloud_upload", {"folder": "Lavoro"})])
    fake.llm_reply("Fatto.")
    _post(client, fake, "mettilo in nextcloud in Lavoro", files=[("a.txt", b"x", "text/plain")], tok=tok)
    assert nc.files["Cleo/Lavoro/a.txt"] == b"x" and "Lavoro/a.txt" not in nc.files


def test_no_attachment_means_no_upload(client, fake, stores):
    _, nc = stores
    fake.llm_reply(tool_calls=[("nextcloud_upload", {"folder": "Lavoro"})])
    fake.llm_reply("Quale file?")
    _post(client, fake, "mettilo in nextcloud in Lavoro")
    assert not nc.puts and "No file is attached" in _tool_results(fake)[0]


def test_attachment_expires_after_ttl(client, fake, stores, monkeypatch):
    _, nc = stores
    fake.llm_reply("Ricevuto.")
    d = _post(client, fake, "tienilo", files=[("a.txt", b"x", "text/plain")]).json()
    orchestrator.SESSIONS[d["session_id"]].attachments_at -= 601
    fake.llm_reply(tool_calls=[("nextcloud_upload", {"folder": "Lavoro"})])
    fake.llm_reply("Scaduto.")
    _post(client, fake, "ora mettilo in nextcloud in Lavoro", session_id=d["session_id"])
    assert not nc.puts and "expired" in _tool_results(fake)[0]
