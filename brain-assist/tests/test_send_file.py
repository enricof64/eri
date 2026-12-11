# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §867: `send_file` hands the person an existing file as a card of the conversation.

Sources, caps, the attachment gate, `nobrain`, permissions, traversal and symlinks, the sniffed type and the cleaned
name, the headers of the download and the preview route. Nextcloud and Paperless are the fakes of test_share_links;
every name and byte is invented."""
import asyncio
import io
import os

import httpx
import pytest
from PIL import Image

from assist import attachment_gate, attachments, orchestrator, project_folders
from assist.artifacts import render, spec
from assist.artifacts import tool as artifact_tool
from assist.artifacts.store import store
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext
from assist import send_file as sf
from conftest import bearer

from test_share_links import world, run  # the fake Nextcloud, Paperless and gate (a fixture)

FIXTURES = (world,)                      # the fixture is used: a test argument of the same name is then not a redefinition

CONV = {"id": "conv-send", "owner": "erin"}
ZIP = b"PK\x03\x04" + b"z" * 200


def route(world, fake, extra=None):
    """One transport for the test: Nextcloud, Paperless and the gate's world, and the fake backends of the API."""
    from urllib.parse import urlsplit
    from test_mail_attach_nextcloud import NC
    from assist import http
    hosts = {"pl.example", "share.example", urlsplit(NC).hostname}

    def handle(req):
        if extra is not None:
            got = extra(req)
            if got is not None:
                return got
        return world.handle(req) if req.url.host in hosts else fake.handler(req)
    http.reset(httpx.MockTransport(handle))


@pytest.fixture
def api(world, client, fake):
    fake.add_token("sbmcp_erin", "erin", ["erin"], name="app-erin")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    route(world, fake)
    return client


def png(size=(640, 480), color=(200, 30, 30)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


def ctx(user="erin", sess=None, turn="t1", project=None, conv=CONV, channel=None, token="tok"):
    p = Principal(user, (user, "family"), token, f"{user}+family")
    sess = sess or orchestrator.Session(id="s-send", user_id=user, token_name=token)
    c = ToolContext(principal=p, session=sess, user_text="send it", turn_id=turn, channel=channel or {},
                    conversation=dict(conv) if conv else None)
    c.project = project
    return c


def go(args, **kw):
    c = ctx(**kw)
    return run(sf.handle(c, args)), c


@pytest.fixture(autouse=True)
def clean(request):
    if "world" in request.fixturenames:             # real PDF signatures (the shared fake's are not)
        w = request.getfixturevalue("world")
        w.dav.files["Docs/Invoices/a.pdf"] = b"%PDF-1.4\n" + b"a" * 30
        w.paperless["7"] = b"%PDF-1.4\n" + b"seven" * 6
    store()._conn().execute("DELETE FROM artifacts").connection.commit()
    yield
    store()._conn().execute("DELETE FROM artifacts").connection.commit()


def versions(cid="conv-send"):
    st = store()
    return [(a, st.version(a["id"])) for a in st.by_conversation(cid)]


# ── registration ────────────────────────────────────────────────────────────

def test_registered_and_offered_with_the_artifact_tools_only_to_chat_clients():
    assert "send_file" in REGISTRY and REGISTRY["send_file"].idempotency == "natural"
    names = artifact_tool.offer(["ask_brain"], "chat")
    assert names[-1] == "send_file" and names.index("create_office_file") < names.index("send_file")
    assert "send_file" not in artifact_tool.offer(["ask_brain", "send_file"], "voice")


@pytest.mark.parametrize("user,token", [("family", "tok"), ("secretary", "tok"), ("erin", "channel:whatsapp")])
def test_not_offered_to_shared_or_channel_profiles(user, token):
    p = Principal(user, (user,), token, user)
    assert sf._offered(p) is False
    assert sf._offered(Principal("erin", ("erin",), "app", "erin")) is True


def test_refused_for_a_channel_profile_at_execution_too(world):
    out, _c = go({"files": ["nextcloud:/Docs/b.txt"]}, channel={"role": "guest"})
    assert "not available from this profile" in out and not versions()


# ── spec helpers ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("evil,expect", [
    ("../../etc/passwd", "passwd"), ("C:\\Users\\me\\x.txt", "x.txt"), ("a\r\nSet-Cookie: x=1.pdf", "a Set-Cookie x=1.pdf"),
    ('we"ird<na|me>.pdf', "weirdname.pdf"), ("\u202egnp.exe", "gnp.exe"), ("", "file"), ("...", "file")])
def test_clean_filename(evil, expect):
    assert spec.clean_filename(evil) == expect


def test_content_disposition_has_ascii_fallback_and_utf8_form_and_no_injection():
    h = spec.content_disposition('Résumé "q"\r\nX-Evil: 1.pdf')
    assert h.startswith('attachment; filename="') and "filename*=UTF-8''" in h
    assert "\r" not in h and "\n" not in h and h.count('"') == 2 and "R%C3%A9sum%C3%A9" in h


@pytest.mark.parametrize("mime", ["text/html", "image/svg+xml", "application/xhtml+xml", "text/xml", "TEXT/HTML; charset=x",
                                  "application/javascript", "not a mime", "", None])
def test_served_mime_never_hands_a_browser_active_content(mime):
    assert spec.served_mime(mime) == "application/octet-stream"


def test_served_mime_keeps_a_plain_type():
    assert spec.served_mime("application/zip") == "application/zip"
    assert spec.served_mime("image/png") == "image/png"


def test_the_cap_defaults_to_25_mb_and_follows_the_env(monkeypatch):
    assert spec.send_max_bytes() == 25 * 1024 * 1024
    monkeypatch.setenv("SEND_FILE_MAX_MB", "1.5")
    assert spec.send_max_bytes() == int(1.5 * 1024 * 1024)
    monkeypatch.setenv("SEND_FILE_MAX_MB", "nonsense")
    assert spec.send_max_bytes() == 25 * 1024 * 1024


# ── sources ─────────────────────────────────────────────────────────────────

def test_nextcloud_file_becomes_a_file_card_with_its_real_name(world):
    world.dav.files["Docs/Piano finale.zip"] = ZIP
    out, c = go({"files": ["nextcloud:/Docs/Piano finale.zip"]})
    assert out.startswith("SENT") and "Piano finale.zip" in out and "Preview and Download" in out
    (art, v), = versions()
    assert art["type"] == "file" and v["filename"] == "Piano finale.zip" and v["mime"] == "application/zip"
    assert bytes(v["data"]) == ZIP and v["size"] == len(ZIP)
    ref, = c.artifacts
    assert ref["type"] == "file" and ref["filename"] == "Piano finale.zip" and ref["size"] == len(ZIP)
    assert ("erin", "Piano finale.zip", "share") in world.scans         # outside source: scanned, on the share channel


def test_a_pdf_keeps_the_pdf_type_so_older_clients_still_show_it(world):
    out, c = go({"files": ["nextcloud:/Docs/Invoices/a.pdf"]})
    assert out.startswith("SENT")
    (art, v), = versions()
    assert art["type"] == "pdf" and v["filename"] == "a.pdf" and v["mime"] == "application/pdf"


def test_a_bare_path_and_a_bare_artifact_id_are_understood(world):
    out, _c = go({"files": ["/Docs/Invoices/a.pdf"]})
    assert out.startswith("SENT")
    aid = versions()[0][0]["id"]
    assert sf._split(aid) == ("artifact", aid) and sf._split("paperless:7") == ("paperless", "7")
    assert sf._split("attachment:x") == ("chat", "x") and sf._split("project:/p/a") == ("folder", "/p/a")
    assert sf._split("whatever")[0] == ""


def test_several_files_are_several_cards(world):
    world.dav.files["Docs/a.zip"] = ZIP
    out, c = go({"files": ["nextcloud:/Docs/a.zip", "paperless:7", "nextcloud:/Docs/b.txt"]})
    assert out.startswith("SENT") and len(c.artifacts) == 3 and len(versions()) == 3
    assert {v["filename"] for _a, v in versions()} == {"a.zip", "scan-7.pdf", "b.txt"}


def test_chat_attachment_is_sent_by_reference_without_the_gate(world):
    sess = orchestrator.Session(id="s-send", user_id="erin", token_name="tok")
    att = attachments.from_bytes(png(), "foto.png", "image/png")
    attachments.store(sess, [att])
    out, c = go({"files": [f"chat:{att.id}"]}, sess=sess)
    assert out.startswith("SENT")
    (art, v), = versions()
    assert art["type"] == "file" and v["mime"] == "image/png" and bytes(v["data"]) == att.data
    assert not world.scans                                              # inside the conversation: no scan
    out, _c = go({"files": ["chat:all"]}, sess=sess, turn="t2")
    assert out.startswith("SENT") and len(versions()) == 2


def test_paperless_document_is_sent_with_its_original_name(world):
    out, _c = go({"files": ["paperless:7"]})
    assert out.startswith("SENT")
    (art, v), = versions()
    assert art["type"] == "pdf" and v["filename"] == "scan-7.pdf"


def test_an_earlier_artifact_of_another_conversation_is_copied_and_a_text_one_is_a_plain_file(world):
    other = store().create("conv-old", "erin", "markdown", "Notes", "# hello\nbody", turn_id="x")
    out, _c = go({"files": [f"artifact:{other['id']}"]})
    assert out.startswith("SENT")
    (art, v), = versions()
    assert art["type"] == "file" and v["filename"].endswith(".md") and bytes(v["data"]) == b"# hello\nbody"
    store().delete_conversation("conv-old")


def test_a_file_already_in_this_conversation_is_not_duplicated(world):
    made = store().create("conv-send", "erin", "pdf", "Report", "PDF «Report» (1 KB).", data=b"%PDF-1.4 x" * 20)
    out, _c = go({"files": [f"artifact:{made['id']}"]})
    assert "already in this conversation" in out and len(versions()) == 1


def test_a_mail_shown_to_the_person_is_not_a_file(world):
    mail = store().create("conv-old", "erin", "html", spec.MAIL_VIEW_TITLE + "x", spec.MAIL_VIEW_MARK + "<p>hi</p>")
    out, _c = go({"files": [mail["id"]]})
    assert "not a file" in out and not versions()
    store().delete_conversation("conv-old")


# ── caps ────────────────────────────────────────────────────────────────────

def test_size_cap_refuses_a_big_file_and_names_the_limit(world, monkeypatch):
    monkeypatch.setenv("SEND_FILE_MAX_MB", "0.0001")                    # 104 bytes
    world.dav.files["Docs/big.zip"] = ZIP * 2
    out, _c = go({"files": ["nextcloud:/Docs/big.zip"]})
    assert out.startswith("NOT SENT") and "limit" in out and not versions()


def test_a_file_that_grew_past_the_cap_after_listing_is_refused_at_download(world, monkeypatch):
    world.dav.files["Docs/g.zip"] = ZIP
    items, _p = run(sf.resolve(ctx(), ["nextcloud:/Docs/g.zip"]))
    world.dav.files["Docs/g.zip"] = ZIP * 50
    with pytest.raises(sf.Problem):
        run(sf._send_one(ctx(), "conv-send", "erin", items[0], 300))
    assert not versions()


def test_a_file_that_changed_between_check_and_send_is_refused(world):
    world.dav.files["Docs/c.zip"] = ZIP
    items, _p = run(sf.resolve(ctx(), ["nextcloud:/Docs/c.zip"]))
    world.dav.files["Docs/c.zip"] = ZIP + b"more"
    with pytest.raises(sf.Problem, match="changed"):
        run(sf._send_one(ctx(), "conv-send", "erin", items[0], spec.send_max_bytes()))


def test_at_most_ten_files_a_call(world):
    for i in range(12):
        world.dav.files[f"Docs/f{i}.zip"] = ZIP + bytes([i])
    out, c = go({"files": [f"nextcloud:/Docs/f{i}.zip" for i in range(12)]})
    assert len(versions()) == sf.MAX_FILES and "At most 10" in out


def test_an_empty_file_is_refused(world):
    world.dav.files["Docs/empty.zip"] = b""
    out, _c = go({"files": ["nextcloud:/Docs/empty.zip"]})
    assert out.startswith("NOT SENT") and not versions()


# ── the gate ────────────────────────────────────────────────────────────────

def test_a_file_the_gate_rejects_is_never_stored(world):
    world.dav.files["Docs/virus.zip"] = b"PK\x03\x04EICAR"
    out, _c = go({"files": ["nextcloud:/Docs/virus.zip", "nextcloud:/Docs/Invoices/a.pdf"]})
    assert "NOT SENT" in out and "virus.zip" in out and "blocked by the scan" in out and "SENT:" in out
    assert [v["filename"] for _a, v in versions()] == ["a.pdf"]          # the clean one still goes


def test_gate_off_refuses_outside_sources_but_not_the_chat(world, monkeypatch):
    monkeypatch.delenv("ATTACH_GATE_URL")
    out, _c = go({"files": ["nextcloud:/Docs/b.txt", "paperless:7"]})
    assert out.startswith("NOT SENT") and "never sent unscanned" in out and not versions()
    sess = orchestrator.Session(id="s-send", user_id="erin", token_name="tok")
    att = attachments.from_bytes(b"plain text", "n.txt", "text/plain")
    attachments.store(sess, [att])
    out, _c = go({"files": [f"chat:{att.id}"]}, sess=sess)
    assert out.startswith("SENT")


def test_a_gate_that_cannot_answer_fails_closed(world, monkeypatch):
    monkeypatch.setattr(attachment_gate, "scan", lambda *a, **k: attachment_gate.Verdict("blocked", reason="gate_unavailable"))
    out, _c = go({"files": ["nextcloud:/Docs/b.txt"]})
    assert "gate_unavailable" in out and not versions()


# ── nobrain, permissions ────────────────────────────────────────────────────

def test_nobrain_tag_is_respected_when_asked_and_again_at_send(world):
    world.dav.tags["Docs"] = ["nobrain"]
    out, _c = go({"files": ["nextcloud:/Docs/b.txt"]})
    assert "nobrain" in out and not versions()
    world.dav.tags.clear()
    items, _p = run(sf.resolve(ctx(), ["nextcloud:/Docs/b.txt"]))
    world.dav.tags["Docs/b.txt"] = ["nobrain"]                           # tagged between the check and the send
    with pytest.raises(sf.Problem, match="nobrain"):
        run(sf._send_one(ctx(), "conv-send", "erin", items[0], spec.send_max_bytes()))
    assert not versions()


def test_a_paperless_document_the_person_cannot_read_is_refused(world):
    out, _c = go({"files": ["paperless:9"]})
    assert "not available" in out and not versions()


def test_someone_else_cannot_send_a_file_of_a_conversation_they_cannot_read(world):
    made = store().create("conv-erin-private", "erin", "pdf", "Secret", "PDF.", data=b"%PDF-1.4 s" * 20)
    out, _c = go({"files": [f"artifact:{made['id']}"]}, user="bob", conv={"id": "conv-bob", "owner": "bob"})
    assert "not available to this user" in out and not versions("conv-bob")
    store().delete_conversation("conv-erin-private")


def test_nextcloud_not_linked_for_the_person(world):
    out, _c = go({"files": ["nextcloud:/Docs/b.txt"]}, user="carol", conv={"id": "conv-c", "owner": "carol"})
    assert "not linked" in out and not versions("conv-c")


def test_a_folder_a_missing_file_and_a_traversal_are_refused(world):
    for ref in ("nextcloud:/Docs", "nextcloud:/Docs/none.pdf", "nextcloud:/../../etc/passwd", "nextcloud:/Docs/../../x", "nextcloud:/"):
        out, _c = go({"files": [ref]})
        assert out.startswith("NOT SENT"), ref
    assert not versions() and not any("passwd" in n for _o, n, _c in world.scans)


# ── server folders: roots, symlinks, secrets ────────────────────────────────

@pytest.fixture
def folder(tmp_path, monkeypatch):
    root = tmp_path / "srv"
    (root / "proj" / "docs").mkdir(parents=True)
    (root / "proj" / "docs" / "report.zip").write_bytes(ZIP)
    (root / "proj" / ".env").write_text("TOKEN=hunter2hunter2")
    (root / "proj" / "id_rsa").write_text("KEY")
    outside = tmp_path / "outside.txt"
    outside.write_text("not for you")
    os.symlink(outside, root / "proj" / "docs" / "link.txt")
    os.symlink(tmp_path, root / "proj" / "docs" / "updir")
    os.symlink(root / "proj" / ".env", root / "proj" / "docs" / "innocent.txt")
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_ROOTS", f"srv={root}")
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_USERS", "erin")
    tf = project_folders.TurnFolders("pr_1", "erin", "Proj", [{"provider": "local", "path": "/srv/proj"}], None)
    return tf


def test_a_file_of_the_projects_server_folder_is_sent(world, folder):
    out, _c = go({"files": ["folder:/srv/proj/docs/report.zip"]}, project=folder)
    assert out.startswith("SENT")
    (art, v), = versions()
    assert v["filename"] == "report.zip" and bytes(v["data"]) == ZIP
    assert ("erin", "report.zip", "share") in world.scans


def test_the_relative_form_works_inside_the_first_folder(world, folder):
    out, _c = go({"files": ["folder:docs/report.zip"]}, project=folder)
    assert out.startswith("SENT")


@pytest.mark.parametrize("ref", [
    "folder:/srv/proj/docs/link.txt",            # a symlink out of the root
    "folder:/srv/proj/docs/updir/outside.txt",   # a directory symlink out of the root
    "folder:/srv/proj/docs/innocent.txt",        # a harmless name pointing at a secret
    "folder:/srv/proj/.env", "folder:/srv/proj/id_rsa",
    "folder:/srv/proj/../outside.txt", "folder:/srv/other/x", "folder:/etc/passwd", "folder:/srv/proj/docs",
    "folder:/srv/proj/.git/config"])
def test_server_folder_traversal_symlinks_and_secrets_are_refused(world, folder, ref):
    out, _c = go({"files": [ref]}, project=folder)
    assert out.startswith("NOT SENT") and not versions(), (ref, out)


def test_folder_needs_a_project_with_a_server_folder_and_the_right_person(world, folder):
    out, _c = go({"files": ["folder:/srv/proj/docs/report.zip"]})
    assert "not linked to a project folder" in out
    out, _c = go({"files": ["folder:/srv/proj/docs/report.zip"]}, user="bob", conv={"id": "conv-bob", "owner": "bob"},
                 project=project_folders.TurnFolders("pr_1", "erin", "P", [{"provider": "local", "path": "/srv/proj"}], None))
    assert out.startswith("NOT SENT") and not versions("conv-bob")


def test_a_nextcloud_project_folder_is_not_a_folder_source(world, folder):
    tf = project_folders.TurnFolders("pr_1", "erin", "P", [{"provider": "nextcloud", "path": "/Docs"}], None)
    out, _c = go({"files": ["folder:/Docs/b.txt"]}, project=tf)
    assert "server folder" in out and not versions()


# ── the sniffed type, the name, active content ──────────────────────────────

def test_the_type_comes_from_the_bytes_not_from_the_name(world):
    world.dav.files["Docs/holiday.pdf"] = png()                           # named .pdf, is a PNG
    world.dav.files["Docs/data.png"] = b"%PDF-1.7\n" + b"p" * 50           # named .png, is a PDF
    go({"files": ["nextcloud:/Docs/holiday.pdf", "nextcloud:/Docs/data.png"]})
    got = {v["filename"]: (a["type"], v["mime"]) for a, v in versions()}
    assert got["holiday.pdf"] == ("file", "image/png") and got["data.png"] == ("pdf", "application/pdf")


def test_html_and_svg_are_files_to_download_never_rendered(world, api):
    client = api
    world.dav.files["Docs/page.html"] = b"<html><script>alert(1)</script><body>hi</body></html>"
    world.dav.files["Docs/pic.svg"] = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    out, _c = go({"files": ["nextcloud:/Docs/page.html", "nextcloud:/Docs/pic.svg"]})
    assert out.startswith("SENT")
    for art, v in versions():
        assert art["type"] == "file"
        r = client.get(f"/v1/artifacts/{art['id']}/download", headers=bearer("sbmcp_erin"))
        assert r.status_code == 200 and r.headers["content-type"] == "application/octet-stream"
        assert r.headers["content-disposition"].startswith("attachment; filename=") and "filename*=UTF-8''" in r.headers["content-disposition"]
        assert r.headers["x-content-type-options"] == "nosniff" and "sandbox" in r.headers["content-security-policy"]
        assert b"alert(1)" in r.content                                   # the bytes are the file's, unchanged
        page = client.get(f"/v1/artifacts/{art['id']}/render", headers=bearer("sbmcp_erin"))
        assert page.status_code == 200 and b"alert(1)" not in page.content and b"<script>alert" not in page.content


def test_a_hostile_name_is_cleaned_in_the_row_the_header_and_the_listing(world, api):
    client = api
    world.dav.files["Docs/x.zip"] = ZIP
    # the name arrives from the source: simulate a hostile one through the resolver's output
    items, _p = run(sf.resolve(ctx(), ["nextcloud:/Docs/x.zip"]))
    items[0]["name"] = 'a"/../b\r\nSet-Cookie: s=1.zip'
    run(sf._send_one(ctx(), "conv-send", "erin", items[0], spec.send_max_bytes()))
    (art, v), = versions()
    assert "/" not in v["filename"] and "\n" not in v["filename"] and '"' not in v["filename"]
    r = client.get(f"/v1/artifacts/{art['id']}/download", headers=bearer("sbmcp_erin"))
    assert "\n" not in r.headers["content-disposition"] and "set-cookie" not in r.headers
    line = artifact_tool.context_line("conv-send")
    assert "\n" not in line.split("(Artifacts")[1].split("«")[1].split("»")[0]


def test_get_artifact_returns_the_real_name_and_a_safe_mime(world, api):
    client = api
    world.dav.files["Docs/readme.html"] = b"<html>hi</html>"
    go({"files": ["nextcloud:/Docs/readme.html"]})
    aid = versions()[0][0]["id"]
    j = client.get(f"/v1/artifacts/{aid}", headers=bearer("sbmcp_erin")).json()
    assert j["binary"] is True and j["filename"] == "readme.html" and j["mime"] == "application/octet-stream"
    assert j["type"] == "file"


# ── previews ────────────────────────────────────────────────────────────────

def test_an_image_gets_a_bounded_reencoded_preview_and_a_thumb(world, api):
    client = api
    world.dav.files["Docs/big.png"] = png((3000, 2000))
    go({"files": ["nextcloud:/Docs/big.png"]})
    (art, v), = versions()
    assert v["preview_mime"] in ("image/jpeg", "image/png") and 0 < len(v["preview"]) <= sf.PREVIEW_MAX_BYTES
    assert max(Image.open(io.BytesIO(bytes(v["preview"]))).size) <= 1600
    full = client.get(f"/v1/artifacts/{art['id']}/preview", headers=bearer("sbmcp_erin"))
    thumb = client.get(f"/v1/artifacts/{art['id']}/preview?variant=thumb", headers=bearer("sbmcp_erin"))
    assert full.status_code == 200 and thumb.status_code == 200 and len(thumb.content) < len(full.content)
    assert max(Image.open(io.BytesIO(thumb.content)).size) <= 240
    assert full.headers["x-content-type-options"] == "nosniff" and full.headers["content-disposition"].startswith("inline")
    assert client.get(f"/v1/artifacts/{art['id']}", headers=bearer("sbmcp_erin")).json()["preview"] is True


def test_a_file_without_a_preview_says_404_and_the_card_keeps_its_icon(world, api):
    client = api
    world.dav.files["Docs/a.zip"] = ZIP
    go({"files": ["nextcloud:/Docs/a.zip"]})
    aid = versions()[0][0]["id"]
    r = client.get(f"/v1/artifacts/{aid}/preview", headers=bearer("sbmcp_erin"))
    assert r.status_code == 404 and r.json()["error"]["code"] == "artifact.no_preview"
    page = client.get(f"/v1/artifacts/{aid}/render", headers=bearer("sbmcp_erin")).text
    assert "ZIP" in page and "data:image" not in page


def test_a_pdf_first_page_comes_from_the_sources_own_renderer(world, api, fake):
    client = api
    first_page = png((595, 842), (240, 240, 240))

    def extra(req):
        if (req.url.host == "pl.example" and req.url.path.endswith("/thumb/")) or "core/preview.png" in str(req.url):
            return httpx.Response(200, content=first_page)
        return None
    route(world, fake, extra)
    go({"files": ["paperless:7", "nextcloud:/Docs/Invoices/a.pdf"]})
    assert len(versions()) == 2 and all(v["preview"] for _a, v in versions())
    aid = versions()[0][0]["id"]
    page = client.get(f"/v1/artifacts/{aid}/render", headers=bearer("sbmcp_erin")).text
    assert "data:image/" in page and "PDF" in page


def test_the_preview_route_follows_the_conversations_visibility(world, api):
    client = api
    world.dav.files["Docs/p.png"] = png()
    go({"files": ["nextcloud:/Docs/p.png"]})
    aid = versions()[0][0]["id"]
    for path in ("preview", "download", "render", ""):
        r = client.get(f"/v1/artifacts/{aid}/{path}".rstrip("/"), headers=bearer("sbmcp_bob"))
        assert r.status_code == 404, path


def test_render_card_shows_a_generic_badge_and_the_hint(world):
    art = {"type": "file", "title": "a.tar.gz"}
    ver = {"type": "file", "title": "a.tar.gz", "content": "GZ «a.tar.gz» (1 KB).", "size": 2048, "filename": "a.tar.gz"}
    html, _n = render.document(art, ver, lang="it")
    assert "GZ" in html and "Usa «Scarica» per salvare il file." in html and "FILE" not in html.split("<style>")[0]


# ── the loop guards ─────────────────────────────────────────────────────────

def test_the_same_file_twice_in_one_turn_is_one_card(world):
    c = ctx()
    a = run(sf.handle(c, {"files": ["nextcloud:/Docs/b.txt"]}))
    b = run(sf.handle(c, {"files": ["nextcloud:/Docs/b.txt"]}))
    assert a.startswith("SENT") and "already sent in this turn" in b and len(versions()) == 1


def test_bad_arguments_give_a_usable_message(world):
    assert "Pass files" in go({})[0]
    assert go({"files": ["nonsense"]})[0].startswith("NOT SENT")
    assert "no conversation" in run(sf.handle(ctx(conv=None), {"files": ["/x"]}))


def test_the_tool_text_tells_the_model_to_pass_references_and_say_one_sentence():
    d = REGISTRY["send_file"].description
    assert "NEVER paste" in d and "ONE sentence" in d and "REFERENCES" in d and "convert_file" in d


def test_a_sent_file_attaches_to_a_mail_under_its_own_name(world):
    from assist import mail_attachments
    world.dav.files["Docs/Plan finale.zip"] = ZIP
    go({"files": ["nextcloud:/Docs/Plan finale.zip"]})
    aid = versions()[0][0]["id"]
    item, why = run(mail_attachments._resolve_artifact(ctx(), aid))
    assert why == "" and item["name"] == "Plan finale.zip" and item["size"] == len(ZIP)
