# SPDX-License-Identifier: MPL-2.0
"""File providers other than Nextcloud, end to end (SPEC §784 block B): a person with only a generic WebDAV server,
the neutral tool names, and what a provider without Nextcloud's extras says."""
import httpx
import pytest

from assist import docstores, http, tool_aliases
from assist.tools import files as ftools
from brain_core.files.testing import FakeDav

from test_files import _post, _tool_results


@pytest.fixture
def webdav_only(fake, monkeypatch):
    srv = FakeDav("/dav/erin", user="erin", password="wdpw")
    docstores.reset_cache()
    ftools.DRAFTS.clear()
    monkeypatch.setenv("OUTBOUND_GUARD_MODE", "off")      # the guard has its own tests; the fake host is not resolvable
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(
        200, json={"service": "nextcloud", "scope": "per_user", "users": {}})
    fake.routes["GET mem0/v1/internal/connections/webdav"] = lambda r: httpx.Response(
        200, json={"service": "webdav", "scope": "per_user", "users": {
            "erin": {"url": "http://files.example/dav/erin", "user": "erin", "password": "wdpw"}}})
    orig = fake.handler

    def handler(req):
        if req.url.host == "files.example":
            fake.calls.append(req)
            return srv.handle(req)
        return orig(req)
    http.reset(httpx.MockTransport(handler))
    yield srv
    docstores.reset_cache()
    ftools.DRAFTS.clear()


def test_a_person_with_only_webdav_gets_the_webdav_conf(webdav_only):
    import asyncio
    conf = asyncio.run(docstores.files_conf("erin"))
    assert conf is not None and conf.provider == "webdav" and conf.caps.tags is False
    assert asyncio.run(docstores.nextcloud_conf("erin")) is None          # the Nextcloud-only code still sees none


def test_upload_to_a_plain_webdav_server_never_overwrites(client, fake, webdav_only):
    webdav_only.put_file("/Lavoro/fattura.pdf", b"old")
    fake.llm_reply(tool_calls=[("nextcloud_upload", {"folder": "lavoro"})])
    fake.llm_reply("Fatto.")
    _post(client, fake, "Mettilo nel cloud nella cartella Lavoro", files=[("fattura.pdf", b"%PDF-1.4 new", "application/pdf")])
    assert webdav_only.files["/Lavoro/fattura.pdf"] == b"old"
    assert webdav_only.files["/Lavoro/fattura (2).pdf"].startswith(b"%PDF-")
    res = _tool_results(fake)[0]
    assert "Uploaded to WebDAV" in res and "https://" not in res        # no Nextcloud deep link on a plain server


def test_list_and_read_on_webdav_with_a_nobrain_marker(client, fake, webdav_only):
    webdav_only.put_file("/Note/ok.txt", b"hello " * 20)
    webdav_only.put_file("/Privato/.nobrain", b"")
    webdav_only.put_file("/Privato/segreto.txt", b"secret " * 20)
    fake.llm_reply(tool_calls=[("nextcloud_list", {"path": "Note"}), ("nextcloud_read", {"path": "Privato/segreto.txt"})])
    fake.llm_reply("ok")
    _post(client, fake, "cosa c'è in Note?")
    res = _tool_results(fake)
    assert "ok.txt" in res[0]
    assert "nobrain" in res[1] and "secret" not in res[1]


def test_missing_optional_features_say_so_instead_of_failing(webdav_only):
    import asyncio
    from brain_core.files import Unsupported
    conf = asyncio.run(docstores.files_conf("erin"))
    assert docstores.nextcloud_link(conf, "/Lavoro", "a.pdf") is None            # no deep link: None, not an error
    with pytest.raises(Unsupported) as e:
        asyncio.run(conf.store.tags("/x"))
    assert "does not offer" in str(e.value)


def test_neutral_tool_names_are_accepted_aliases_of_the_old_ones(client, fake, webdav_only):
    for new, old in tool_aliases.ALIASES.items():
        assert new.startswith("file_") and old.startswith("nextcloud_")
        assert tool_aliases.canonical(new) == old and tool_aliases.canonical(old) == old
    webdav_only.put_file("/A/x.txt", b"x" * 50)
    fake.llm_reply(tool_calls=[("file_list", {"path": "A"})])      # a neutral name, not offered to the model
    fake.llm_reply("ok")
    _post(client, fake, "elenca A")
    assert "x.txt" in _tool_results(fake)[0]


def test_a_pending_confirmation_made_under_the_old_name_resolves_under_the_new_one(client, fake, webdav_only):
    webdav_only.put_file("/Docs/.keep", b"")
    fake.llm_reply(tool_calls=[("nextcloud_upload", {"folder": "Docs"})])
    fake.llm_reply("Lo metto in Docs?")
    d = _post(client, fake, "salvalo nel cloud", files=[("o.txt", b"offerta", "text/plain")]).json()
    assert "confirm" in d
    fake.llm_reply(tool_calls=[("file_upload", {"confirm_id": d["confirm"]["id"]})])
    fake.llm_reply("Fatto.")
    _post(client, fake, "sì", session_id=d["session_id"])
    assert webdav_only.files["/Docs/o.txt"] == b"offerta"


def test_alias_membership_matches_in_every_name_set():
    """The old names sit in several sets; because the new names are rewritten before any check, the answer for a new name
    is always the answer for its old one: assert the rewrite is total and the old names are all registered."""
    from assist import egress, ephemeral
    from assist.tool_core import REGISTRY
    for new, old in tool_aliases.ALIASES.items():
        assert old in REGISTRY and new not in REGISTRY
    assert "nextcloud_upload" in ephemeral.CONFIRMED_WRITES and "nextcloud_list" in egress.PRIVATE_READ_TOOLS


def test_file_references_are_accepted_next_to_nextcloud_ones():
    from assist import mail_attachments, send_file
    assert send_file._split("file:/Docs/a.pdf") == ("nextcloud", "/Docs/a.pdf")
    assert send_file._split("nextcloud:/Docs/a.pdf") == ("nextcloud", "/Docs/a.pdf")
    assert mail_attachments.REF.match("file:/Docs/a.pdf").group(1) == "file"


def test_guard_wiring_nextcloud_unguarded_webdav_enforced(webdav_only):
    import asyncio
    wd = asyncio.run(docstores.webdav_conf("erin"))
    assert wd.store.guard_kind == "webdav"
    nc = docstores.FilesConf("http://nc", "u", "p")
    assert nc.store.guard_kind is None


@pytest.fixture
def local_only(fake, monkeypatch, tmp_path):
    docstores.reset_cache()
    ftools.DRAFTS.clear()
    root = tmp_path / "erin-files"
    (root / "Docs").mkdir(parents=True)
    (root / "Docs" / "note.txt").write_text("hello local " * 20)
    monkeypatch.setenv("FILES_LOCAL_ROOTS", f"erin={root}")
    for svc in ("nextcloud", "webdav"):
        fake.routes[f"GET mem0/v1/internal/connections/{svc}"] = lambda r, s=svc: httpx.Response(
            200, json={"service": s, "scope": "per_user", "users": {}})
    yield root
    docstores.reset_cache()
    ftools.DRAFTS.clear()


def test_a_server_folder_as_a_provider_lists_reads_and_uploads_without_overwriting(client, fake, monkeypatch, local_only):
    monkeypatch.setenv("FILES_LOCAL_RW", "erin")
    fake.llm_reply(tool_calls=[("nextcloud_list", {"path": "Docs"}), ("nextcloud_read", {"path": "Docs/note.txt"})])
    fake.llm_reply("ok")
    _post(client, fake, "cosa c'è in Docs?")
    res = _tool_results(fake)
    assert "note.txt" in res[0] and "hello local" in res[1]
    fake.llm_reply(tool_calls=[("nextcloud_upload", {"folder": "Docs"})])
    fake.llm_reply("Fatto.")
    _post(client, fake, "Mettilo nel cloud nella cartella Docs", files=[("note.txt", b"new content", "text/plain")])
    assert (local_only / "Docs" / "note.txt").read_text().startswith("hello local")          # untouched
    assert (local_only / "Docs" / "note (2).txt").read_bytes() == b"new content"


def test_a_server_folder_without_write_permission_refuses_an_upload(client, fake, local_only):
    fake.llm_reply(tool_calls=[("nextcloud_upload", {"folder": "Docs"})])
    fake.llm_reply("ok")
    _post(client, fake, "Mettilo nel cloud nella cartella Docs", files=[("x.txt", b"data", "text/plain")])
    assert not (local_only / "Docs" / "x.txt").exists()
    assert "not linked" in _tool_results(fake)[0]
