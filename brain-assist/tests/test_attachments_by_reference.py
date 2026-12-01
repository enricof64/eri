# SPDX-License-Identifier: AGPL-3.0-only
"""Attached files by reference (SPEC §81): explicit truncation markers, the
`artifact` action `from_attachment`, binary PDF artifacts, `convert_file`
(the converter is a fake Gotenberg on httpx.MockTransport) and the loop
guard's answer. Fictional people only (`alice`, `bob`), fictional files.
"""
import json

import httpx
import pytest

from conftest import bearer

from assist import attachments, steps, user_texts
from assist.artifacts import spec
from assist.artifacts.store import store
from assist.convert import engine

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


def _resume(lines: int = 411) -> bytes:
    """A fictional CV-like page of `lines` lines (~60 characters each)."""
    head = ["<!doctype html>", "<html><head><meta charset='utf-8'><title>CV Alice Example</title>",
            "<style>body{font-family:serif;color:#123}</style></head><body>",
            "<h1>Alice Example</h1>"]
    body = [f"<p class='row'>Experience item {i:03d}: built things at Example Corp.</p>"
            for i in range(lines - len(head) - 1)]
    return ("\n".join(head + body + ["</body></html>"]) + "\n").encode()


FAKE_PDF = b"%PDF-1.7\n1 0 obj << /Type /Page >> endobj\n2 0 obj << /Type /Page >> endobj\n%%EOF\n"


@pytest.fixture
def users(fake, monkeypatch):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    monkeypatch.setenv("ASSIST_LANG", "en")
    store()._conn().execute("DELETE FROM artifacts").connection.commit()
    return fake


@pytest.fixture
def gotenberg(users, monkeypatch):
    """A fake converter at http://convert.test: records what it got."""
    monkeypatch.setenv("CONVERT_URL", "http://convert.test")
    seen = []

    def route(req: httpx.Request) -> httpx.Response:
        seen.append({"path": req.url.path, "body": req.content})
        if getattr(route, "fail", False):
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(200, content=FAKE_PDF, headers={"content-type": "application/pdf"})

    users.routes["POST convert.test/forms/chromium/convert/html"] = route
    users.routes["POST convert.test/forms/libreoffice/convert"] = route
    route.seen = seen
    return route


def _post(client, text, files=(), session_id=None, h=A):
    data = {"text": text}
    if session_id:
        data["session_id"] = session_id
    if not files:
        return client.post("/v1/assist", json=data, headers=h)
    return client.post("/v1/assist", data=data, files=[("file", f) for f in files], headers=h)


def _user_msg(fake, i=-1):
    return [m for m in fake.llm_requests[i]["messages"] if m["role"] == "user"][-1]["content"]


def _tool_results(fake, i=-1):
    msgs = fake.llm_requests[i]["messages"]
    last_user = max(j for j, m in enumerate(msgs) if m["role"] == "user")
    return [m["content"] for m in msgs[last_user:] if m["role"] == "tool"]


def _offered(fake, i=-1):
    return [t["function"]["name"] for t in fake.llm_requests[i].get("tools") or []]


# ── truncation: what the model sees, and that it is told ────────────────────

def test_a_411_line_page_is_shown_whole_by_default():
    a = attachments.from_bytes(_resume(), "Cv3.html", "text/html")
    assert a.text_lines == 411 and not a.text_truncated
    block = attachments.turn_block([a], attachments.turn_chars(121_000))
    assert "Experience item 405" in block and "truncated" not in block
    assert f"id {a.id}" in block and "411 lines" in block and "(complete)" in block
    # the by-reference rule is in every file block
    assert "from_attachment" in block and "convert_file" in block and "NEVER retype" in block


def test_cut_text_says_which_lines_and_forbids_a_faithful_copy_claim():
    a = attachments.from_bytes(_resume(), "Cv3.html", "text/html")
    block = attachments.turn_block([a], 8000)
    shown = block.split("<dati_esterni", 1)[1]
    n = shown.count("Experience item")
    assert 0 < n < 400
    assert f"[truncated: lines 1–{n + 4} of 411]" in block         # 4 head lines + n rows
    assert "never say you read, copied or reproduced the whole file" in block
    assert "Experience item 405" not in block


def test_budget_follows_the_context_window(monkeypatch):
    monkeypatch.delenv("FILE_TEXT_CHARS", raising=False)
    assert attachments.turn_chars(None) == 48000
    assert attachments.turn_chars(121_000) == 48000
    assert attachments.turn_chars(8192) == int(8192 * 0.35 * 3)
    monkeypatch.setenv("FILE_TEXT_CHARS", "1000")
    assert attachments.turn_chars(121_000) == 1000


def test_budget_is_shared_between_files_and_small_files_leave_room():
    small = attachments.from_bytes(b"one line only\n", "note.txt", "text/plain")
    big = attachments.from_bytes(_resume(), "Cv3.html", "text/html")
    block = attachments.turn_block([small, big], 6000)
    assert "one line only" in block and "Content of «note.txt»" in block
    assert f"Content of «note.txt» (id {small.id}) (complete):" in block
    # the cut file is marked before AND after its text (the model reads both ends)
    assert block.count("[truncated:") == 2 and block.count("of 411]") == 2


def test_extraction_keeps_whole_lines_and_counts_the_whole_file(monkeypatch):
    monkeypatch.setenv("FILE_TEXT_KEEP_CHARS", "600")
    monkeypatch.setenv("FILE_TEXT_CHARS", "500")
    a = attachments.from_bytes(("riga\n\n\n" * 400).encode(), "lista.txt", "text/plain")
    assert a.text_truncated and a.text_lines == 1200 and len(a.text) <= 600
    assert a.text.endswith("riga") or a.text.endswith("\n")
    assert "of 1200]" in attachments.turn_block([a])


def test_turn_after_the_upload_says_the_content_is_not_there(client, users):
    users.llm_reply("ok")
    r = _post(client, "keep this", files=[("Cv3.html", _resume(), "text/html")])
    assert r.status_code == 200, r.text
    users.llm_reply("It has 411 lines.")
    _post(client, "can you see all of it?", session_id=r.json()["session_id"])
    msg = _user_msg(users)
    assert "Their content is NOT in this message" in msg and "411 lines" in msg
    assert "Experience item" not in msg


def test_the_turn_uses_the_window_budget(client, users, monkeypatch):
    monkeypatch.setenv("CONTEXT_WINDOW_DEFAULT", "4096")
    users.llm_reply("ok")
    r = _post(client, "summarise", files=[("Cv3.html", _resume(), "text/html")])
    assert r.status_code == 200, r.text
    msg = _user_msg(users)
    assert "[truncated: lines 1–" in msg and "of 411]" in msg


# ── artifact from an attachment: the original bytes, never retyped ──────────

def test_artifact_from_attachment_keeps_the_bytes(client, users):
    raw = _resume()
    users.llm_reply("", tool_calls=[("artifact", {"action": "from_attachment",
                                                  "attachment_id": "Cv3.html"})])
    users.llm_reply("Here is the preview.")
    r = _post(client, "show it to me", files=[("Cv3.html", raw, "text/html")])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["artifacts"] and d["artifacts"][0]["type"] == "html"
    aid = d["artifacts"][0]["id"]
    assert "content unchanged" in _tool_results(users)[0]
    got = client.get(f"/v1/artifacts/{aid}", headers=A).json()
    assert got["content"].encode() == raw and "binary" not in got
    # the HTML preview is the sandboxed render of the person's own page
    page = client.get(f"/v1/artifacts/{aid}/render", headers=A)
    assert page.status_code == 200 and "Experience item 405" in page.text
    assert "sandbox allow-scripts" in page.headers["content-security-policy"]
    assert client.get(f"/v1/artifacts/{aid}", headers=B).status_code == 404


def test_from_attachment_without_a_file_says_attach_again(client, users):
    users.llm_reply("", tool_calls=[("artifact", {"action": "from_attachment",
                                                  "attachment_id": "nope"})])
    users.llm_reply("Please attach it again.")
    r = _post(client, "make the pdf")
    assert r.status_code == 200, r.text
    out = _tool_results(users)[0]
    assert "no attached file is available" in out and "Do NOT rewrite it" in out
    assert store().conversation_ids() == []


def test_pdf_attachment_becomes_a_binary_artifact(client, users):
    pdf = FAKE_PDF + b"x" * 100
    users.llm_reply("", tool_calls=[("artifact", {"action": "from_attachment",
                                                  "attachment_id": "letter.pdf"})])
    users.llm_reply("Done.")
    r = _post(client, "keep it here", files=[("letter.pdf", pdf, "application/pdf")])
    assert r.status_code == 200, r.text
    ref = r.json()["artifacts"][0]
    assert ref["type"] == "pdf"
    got = client.get(f"/v1/artifacts/{ref['id']}", headers=A).json()
    assert got["binary"] is True and got["mime"] == "application/pdf" and got["size"] == len(pdf)
    assert got["filename"].endswith(".pdf") and "letter.pdf" in got["content"]
    dl = client.get(f"/v1/artifacts/{ref['id']}/download", headers=A)
    assert dl.status_code == 200 and dl.content == pdf
    assert dl.headers["content-type"] == "application/pdf"
    assert "attachment" in dl.headers["content-disposition"]
    card = client.get(f"/v1/artifacts/{ref['id']}/render?lang=it", headers=A)
    assert card.status_code == 200 and "Scarica" in card.text and "<script" not in card.text
    assert client.get(f"/v1/artifacts/{ref['id']}/download", headers=B).status_code == 404


def test_binary_artifacts_are_not_replayed_nor_editable(client, users):
    from assist.artifacts import tool
    art = store().create("c1", "alice", "pdf", "X", "PDF «x.pdf» (1 KB).", data=FAKE_PDF)
    assert tool.replay([{"id": art["id"], "version": 1}]) == []
    with pytest.raises(spec.ArtifactInvalid):
        spec.normalise_type("pdf")           # the model can never create one by hand


def test_identical_create_in_one_turn_is_not_duplicated(client, users):
    args = {"action": "create", "type": "markdown", "title": "Notes", "content": "# Notes\nhi"}
    users.llm_reply("", tool_calls=[("artifact", args)])
    users.llm_reply("", tool_calls=[("artifact", args)])
    users.llm_reply("Done.")
    r = client.post("/v1/assist", json={"text": "notes please"}, headers=A)
    assert r.status_code == 200, r.text
    assert len(r.json()["artifacts"]) == 1
    assert "ALREADY created" in _tool_results(users)[-1]


# ── convert_file ─────────────────────────────────────────────────────────────

def test_convert_file_is_offered_only_with_a_converter(client, users, monkeypatch):
    monkeypatch.delenv("CONVERT_URL", raising=False)
    users.llm_reply("hi")
    client.post("/v1/assist", json={"text": "hello"}, headers=A)
    assert "artifact" in _offered(users) and "convert_file" not in _offered(users)
    monkeypatch.setenv("CONVERT_URL", "http://convert.test")
    users.llm_reply("hi")
    client.post("/v1/assist", json={"text": "hello"}, headers=A)
    names = _offered(users)
    assert names.index("convert_file") == names.index("artifact") + 1


def test_convert_html_attachment_to_downloadable_pdf(client, users, gotenberg):
    raw = _resume()
    users.llm_reply("", tool_calls=[("convert_file", {"attachment_id": "Cv3.html", "to": "pdf"})])
    users.llm_reply("Your PDF is ready to download.")
    r = _post(client, "make me a PDF I can download here in chat",
              files=[("Cv3.html", raw, "text/html")])
    assert r.status_code == 200, r.text
    # the converter got the ORIGINAL page, as index.html, on A4 with backgrounds
    sent = gotenberg.seen[0]
    assert sent["path"] == "/forms/chromium/convert/html"
    assert raw in sent["body"] and b'filename="index.html"' in sent["body"]
    assert b"8.27" in sent["body"] and b"printBackground" in sent["body"]
    ref = r.json()["artifacts"][0]
    assert ref["type"] == "pdf" and ref["title"] == "Cv3"
    dl = client.get(f"/v1/artifacts/{ref['id']}/download", headers=A)
    assert dl.content == FAKE_PDF
    got = client.get(f"/v1/artifacts/{ref['id']}", headers=A).json()
    assert "2 pages" in got["content"] and "Cv3.html" in got["content"]
    assert "Download" in _tool_results(users)[0]


def test_convert_office_document_goes_to_libreoffice(client, users, gotenberg):
    docx = b"PK\x03\x04" + b"\x00" * 64
    users.llm_reply("", tool_calls=[("convert_file", {"attachment_id": "letter.docx"})])
    users.llm_reply("Ready.")
    r = _post(client, "pdf please", files=[("letter.docx", docx, "application/octet-stream")])
    assert r.status_code == 200, r.text
    assert gotenberg.seen[0]["path"] == "/forms/libreoffice/convert"
    assert b'filename="letter.docx"' in gotenberg.seen[0]["body"]


def test_convert_an_artifact_uses_the_stored_content(client, users, gotenberg):
    users.llm_reply("", tool_calls=[("artifact", {"action": "create", "type": "markdown",
                                                  "title": "Plan", "content": "# Plan\n- a"})])
    users.llm_reply("Made.")
    r = client.post("/v1/assist", json={"text": "a plan"}, headers=A)
    aid = r.json()["artifacts"][0]["id"]
    users.llm_reply("", tool_calls=[("convert_file", {"artifact_id": aid})])
    users.llm_reply("PDF ready.")
    r = client.post("/v1/assist", json={"text": "as pdf", "session_id": r.json()["session_id"]},
                    headers=A)
    assert r.status_code == 200, r.text
    assert b"# Plan" in gotenberg.seen[0]["body"]          # rendered by our markdown viewer
    assert r.json()["artifacts"][0]["type"] == "pdf"


def test_convert_refuses_an_artifact_of_another_conversation(client, users, gotenberg):
    other = store().create("someone-elses-chat", "bob", "html", "B", "<p>b</p>")
    users.llm_reply("", tool_calls=[("convert_file", {"artifact_id": other["id"]})])
    users.llm_reply("Not found.")
    r = client.post("/v1/assist", json={"text": "convert it"}, headers=A)
    assert r.status_code == 200, r.text
    assert "artifact not found" in _tool_results(users)[0]
    assert gotenberg.seen == []


def test_converter_failure_is_reported_and_the_loop_ends_with_the_reason(client, users,
                                                                          gotenberg):
    gotenberg.fail = True
    for _ in range(3):
        users.llm_reply("", tool_calls=[("convert_file", {"attachment_id": "Cv3.html"})])
    users.llm_reply("")             # SPEC §155: the wrap-up step says nothing → the guard's text
    r = _post(client, "pdf", files=[("Cv3.html", _resume(), "text/html")])
    assert r.status_code == 200, r.text
    d = r.json()
    assert len(gotenberg.seen) == 2                         # flagged after 2, the 3rd not run
    assert d["timings"]["loop_stopped"] == "convert_file"
    assert d["text"].startswith("I stopped: I called «convert_file» 3 times")
    assert "the converter refused the file (503" in d["text"]
    assert "riformula" not in d["text"] and "Fix it" not in d["text"]
    assert d.get("artifacts") in (None, [])


# ── the loop guard's answer ─────────────────────────────────────────────────

def test_repeated_failing_artifact_stops_with_what_went_wrong(client, users):
    bad = {"action": "create", "type": "svg", "title": "Logo", "content": "<div>no</div>"}
    for _ in range(3):
        users.llm_reply("", tool_calls=[("artifact", bad)])
    users.llm_reply("")             # SPEC §155: empty wrap-up → the guard's text
    r = client.post("/v1/assist", json={"text": "a logo"}, headers=A)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["timings"]["loop_stopped"] == "artifact"
    assert "svg content must start with an <svg> element" in d["text"]
    assert "attached" in d["text"] and "riformula" not in d["text"]
    # the model was warned after the 2nd identical call
    assert any("repeating artifact" in m for m in _tool_results(users, -2))


def test_loop_end_texts_are_translated(monkeypatch):
    monkeypatch.setenv("ASSIST_LANG", "it")
    it = steps.loop_end("artifact", 3, "Artifact NOT saved: content is empty. Fix it and call "
                                       "the tool again.", failed=True)
    assert it.startswith("Mi sono fermato: ho chiamato «artifact» 3 volte")
    assert "content is empty" in it and "Fix it" not in it and "allegalo di nuovo" in it
    monkeypatch.setenv("ASSIST_LANG", "en")
    en = steps.loop_end("oapi__srv__cerca", 3, "Artifact x created.", failed=False)
    assert en.startswith("I stopped: I called «cerca» 3 times") and "had already worked" in en
    for key, d in user_texts.TEXTS.items():
        assert {"it", "en"} <= set(d), key


def test_page_count_without_pypdf(monkeypatch):
    import builtins
    real = builtins.__import__

    def no_pypdf(name, *a, **k):
        if name == "pypdf":
            raise ImportError(name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_pypdf)
    assert engine.page_count(FAKE_PDF) == 2
    assert json.dumps({"n": engine.page_count(b"%PDF-1.4\n")}) == '{"n": null}'
