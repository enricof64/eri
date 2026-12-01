# SPDX-License-Identifier: AGPL-3.0-only
"""Open an attachment of a chat message (SPEC attachment viewer): authz isolation,
sniffed type and allow-list, nosniff/disposition/CSP headers, Range, signed
links, thumbnails, size caps, history fields. Fictional people and files only."""
import io
import time

import pytest
from PIL import Image

from conftest import bearer

from assist import attachment_files as af

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


@pytest.fixture
def users(fake, tmp_path, monkeypatch):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    monkeypatch.setenv("ATTACH_FILES_DIR", str(tmp_path / "files"))
    monkeypatch.setenv("ASSIST_LANG", "en")
    return fake


def png(w=40, h=20, color=(200, 30, 30)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "PNG")
    return b.getvalue()


def jpeg_rotated() -> bytes:
    im = Image.new("RGB", (60, 30), (10, 120, 10))
    ex = im.getexif()
    ex[0x0112] = 6                              # rotated 90: displayed 30x60
    b = io.BytesIO()
    im.save(b, "JPEG", exif=ex)
    return b.getvalue()


PDF = b"%PDF-1.7\n1 0 obj << /Type /Page >> endobj\n%%EOF\n"


def send(client, fake, files, h=A):
    fake.llm_reply("Got it.")
    r = client.post("/v1/assist", data={"text": "here you go"}, headers=h,
                    files=[("file", f) for f in files])
    assert r.status_code == 200, r.text
    cid = r.json()["conversation_id"]
    msgs = client.get(f"/v1/history/conversations/{cid}", headers=h).json()["messages"]
    return cid, [a for m in msgs for a in m["attachments"]]


def test_history_fields_for_an_image(client, users):
    _, atts = send(client, users, [("pic.png", png(40, 20), "image/png")])
    a = atts[0]
    assert a["kind"] == "image" and a["mime"] == "image/png" and a["available"] is True
    assert (a["width"], a["height"], a["thumb"]) == (40, 20, True) and a["size"] > 0


def test_exif_orientation_swaps_dimensions(client, users):
    _, atts = send(client, users, [("pic.jpg", jpeg_rotated(), "image/jpeg")])
    assert (atts[0]["width"], atts[0]["height"]) == (30, 60)


def test_original_headers_and_bytes(client, users):
    raw = png()
    _, atts = send(client, users, [("my pic.png", raw, "image/png")])
    r = client.get(f"/v1/history/attachments/{atts[0]['id']}", headers=A)
    assert r.status_code == 200 and r.content == raw
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-disposition"].startswith("inline")
    assert "sandbox" in r.headers["content-security-policy"]
    assert r.headers["accept-ranges"] == "bytes"


def test_client_label_is_never_trusted(client, users):
    # an HTML page labelled image/png: it is text, served as a download, never as html
    html = b"<html><script>alert(1)</script></html>"
    _, atts = send(client, users, [("evil.html", html, "image/png")])
    a = atts[0]
    assert a["kind"] == "text"
    r = client.get(f"/v1/history/attachments/{a['id']}", headers=A)
    assert r.headers["content-type"].startswith("application/octet-stream") or \
        r.headers["content-type"].startswith("text/plain")
    assert "html" not in r.headers["content-type"]
    assert r.headers["content-disposition"].startswith("attachment")
    assert "sandbox" in r.headers["content-security-policy"]
    # viewing the source: text/plain, inline, still nosniff
    v = client.get(f"/v1/history/attachments/{a['id']}?disposition=inline", headers=A)
    assert v.headers["content-type"].startswith("text/plain") and v.headers["content-disposition"].startswith("inline")
    assert v.headers["x-content-type-options"] == "nosniff"


def test_svg_is_source_or_download_only(client, users):
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    _, atts = send(client, users, [("logo.svg", svg, "image/svg+xml")])
    a = atts[0]
    assert a["thumb"] is False
    r = client.get(f"/v1/history/attachments/{a['id']}", headers=A)
    assert "svg" not in r.headers["content-type"] and r.headers["content-disposition"].startswith("attachment")
    assert client.get(f"/v1/history/attachments/{a['id']}?variant=thumb", headers=A).status_code == 404


def test_pdf_inline_other_download(client, users):
    _, atts = send(client, users, [("doc.pdf", PDF, "application/pdf"),
                                   ("blob.bin", b"\x00\x01\x02\x03" * 10, "application/octet-stream")])
    pdf = next(a for a in atts if a["kind"] == "pdf")
    other = next(a for a in atts if a["kind"] == "other")
    r = client.get(f"/v1/history/attachments/{pdf['id']}", headers=A)
    assert r.headers["content-type"] == "application/pdf" and r.headers["content-disposition"].startswith("inline")
    assert "sandbox" not in r.headers["content-security-policy"]       # the PDF viewer needs it
    o = client.get(f"/v1/history/attachments/{other['id']}?disposition=inline", headers=A)
    assert o.headers["content-type"] == "application/octet-stream" and o.headers["content-disposition"].startswith("attachment")


def test_other_person_gets_404_everywhere(client, users):
    _, atts = send(client, users, [("pic.png", png(), "image/png")])
    aid = atts[0]["id"]
    for path in (f"/v1/history/attachments/{aid}", f"/v1/history/attachments/{aid}?variant=thumb"):
        assert client.get(path, headers=B).status_code == 404
    assert client.post(f"/v1/history/attachments/{aid}/link", headers=B).status_code == 404
    assert client.get(f"/v1/history/attachments/{aid}", headers=A).status_code == 200
    assert client.get(f"/v1/history/attachments/{'0' * 32}", headers=A).status_code == 404
    assert client.get("/v1/history/attachments/..%2f..%2fetc", headers=A).status_code in (404, 422)
    assert client.get(f"/v1/history/attachments/{aid}").status_code in (401, 403)


def test_trashed_chat_is_not_readable(client, users):
    cid, atts = send(client, users, [("pic.png", png(), "image/png")])
    assert client.delete(f"/v1/history/conversations/{cid}", headers=A).status_code == 200
    assert client.get(f"/v1/history/attachments/{atts[0]['id']}", headers=A).status_code == 404


def test_range_206_and_416(client, users):
    raw = b"0123456789" * 100 + b"\n"
    _, atts = send(client, users, [("notes.txt", raw, "text/plain")])
    u = f"/v1/history/attachments/{atts[0]['id']}?disposition=inline"
    r = client.get(u, headers={**A, "Range": "bytes=10-19"})
    assert r.status_code == 206 and r.content == raw[10:20]
    assert r.headers["content-range"] == f"bytes 10-19/{len(raw)}"
    r = client.get(u, headers={**A, "Range": "bytes=-5"})
    assert r.status_code == 206 and r.content == raw[-5:]
    r = client.get(u, headers={**A, "Range": f"bytes={len(raw) + 5}-"})
    assert r.status_code == 416 and r.headers["content-range"] == f"bytes */{len(raw)}"


def test_thumbnail_is_webp_and_small(client, users):
    _, atts = send(client, users, [("big.png", png(1600, 900), "image/png")])
    r = client.get(f"/v1/history/attachments/{atts[0]['id']}?variant=thumb", headers=A)
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    im = Image.open(io.BytesIO(r.content))
    assert max(im.size) <= af.thumb_px() and im.size[0] > im.size[1]


def test_signed_link_works_without_header_and_expires(client, users, monkeypatch):
    _, atts = send(client, users, [("pic.png", png(), "image/png")])
    aid = atts[0]["id"]
    d = client.post(f"/v1/history/attachments/{aid}/link?variant=thumb", headers=A).json()
    r = client.get(d["url"])
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    bad = d["url"].replace("variant=thumb", "variant=original")
    assert client.get(bad).status_code == 404                      # the signature covers the variant
    now = time.time()
    monkeypatch.setattr(af.time, "time", lambda: now + af.LINK_TTL_S + 5)
    assert client.get(d["url"]).status_code == 404                 # expired


def test_signed_link_dies_with_the_chat(client, users):
    cid, atts = send(client, users, [("pic.png", png(), "image/png")])
    d = client.post(f"/v1/history/attachments/{atts[0]['id']}/link", headers=A).json()
    assert client.get(d["url"]).status_code == 200
    client.delete(f"/v1/history/conversations/{cid}", headers=A)
    assert client.get(d["url"]).status_code == 404


def test_size_cap_and_disabled_store(client, users, monkeypatch):
    monkeypatch.setenv("ATTACH_STORE_MAX_BYTES", "100")
    _, atts = send(client, users, [("pic.png", png(200, 200), "image/png")])
    assert atts[0]["available"] is False and atts[0]["kind"] == "image"
    assert client.get(f"/v1/history/attachments/{atts[0]['id']}", headers=A).status_code == 404
    monkeypatch.delenv("ATTACH_STORE_MAX_BYTES")
    monkeypatch.setenv("ATTACH_STORE", "0")
    _, atts = send(client, users, [("pic.png", png(), "image/png")])
    assert atts[0]["available"] is False


def test_rate_limit(client, users, monkeypatch):
    _, atts = send(client, users, [("pic.png", png(), "image/png")])
    monkeypatch.setenv("ATTACH_RATE_PER_MIN", "3")
    af._hits.clear()
    codes = [client.get(f"/v1/history/attachments/{atts[0]['id']}", headers=A).status_code for _ in range(5)]
    assert codes[:3] == [200] * 3 and codes[3:] == [429, 429]


def test_heic_without_decoder_is_download_only(client, users, monkeypatch):
    monkeypatch.setattr(af, "HEIC_OK", False)
    heic = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 40
    _, atts = send(client, users, [("IMG_1.heic", heic, "image/heic")])
    a = atts[0]
    assert a["kind"] == "image" and a["thumb"] is False and a["available"] is True
    r = client.get(f"/v1/history/attachments/{a['id']}", headers=A)
    assert r.headers["content-disposition"].startswith("attachment")


def test_purge_removes_files_and_sweep_orphans(client, users, tmp_path):
    cid, atts = send(client, users, [("pic.png", png(), "image/png")])
    aid = atts[0]["id"]
    assert af.open_fd(aid) is not None
    client.delete(f"/v1/history/conversations/{cid}", headers=A)
    assert client.delete(f"/v1/history/trash/{cid}", headers=A).status_code == 200
    assert af.open_fd(aid) is None
    orphan = af.new_id()
    assert af.put(orphan, b"x")
    assert af.sweep([]) == 0                                      # inside the 24 h grace period
    assert af.sweep([], now=time.time() + 86400 + 10) == 1 and af.open_fd(orphan) is None


def test_old_rows_are_not_available(client, users):
    from assist.history import service as svc
    conv = svc.store().create_conversation("alice", "app")
    m = svc.store().add_message(conv["id"], "user", "old", None)
    svc.store().add_attachments(m["id"], conv["id"], [{"name": "old.pdf", "mime": "application/pdf",
                                                       "size": 9, "kind": "pdf"}])
    atts = client.get(f"/v1/history/conversations/{conv['id']}", headers=A).json()["messages"][0]["attachments"]
    assert atts[0]["available"] is False and atts[0]["thumb"] is False and atts[0]["width"] is None
    assert client.get(f"/v1/history/attachments/{atts[0]['id']}", headers=A).status_code == 404


def test_untrusted_rows_cannot_claim_a_stored_copy(client, users):
    from assist.history import service as svc
    conv = svc.store().create_conversation("alice", "app")
    m = svc.store().add_message(conv["id"], "user", "imported", None)
    victim = af.new_id()
    assert af.put(victim, png())
    svc.store().add_attachments(m["id"], conv["id"], [{"name": "x.png", "mime": "image/png", "size": 9,
                                                       "kind": "image", "att_id": victim, "stored": True,
                                                       "width": 1, "height": 1, "thumb": True}])
    atts = client.get(f"/v1/history/conversations/{conv['id']}", headers=A).json()["messages"][0]["attachments"]
    assert atts[0]["available"] is False and atts[0]["id"] != victim and atts[0]["thumb"] is False


def test_signed_responses_are_embeddable_authenticated_ones_are_not(client, users):
    _, atts = send(client, users, [("pic.png", png(), "image/png")])
    aid = atts[0]["id"]
    assert client.get(f"/v1/history/attachments/{aid}", headers=A).headers["cross-origin-resource-policy"] == "same-origin"
    d = client.post(f"/v1/history/attachments/{aid}/link", headers=A).json()
    assert client.get(d["url"]).headers["cross-origin-resource-policy"] == "cross-origin"


def test_decompression_bomb_is_kept_but_not_decoded(monkeypatch):
    monkeypatch.setattr(af, "MAX_THUMB_PIXELS", 100)
    assert af.dims(png(40, 20), "image/png") == (None, None, False)
