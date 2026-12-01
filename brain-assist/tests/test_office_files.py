# SPDX-License-Identifier: AGPL-3.0-only
"""create_office_file (SPEC §435): golden checks that open the produced files."""
import io
import zipfile

import pytest

from assist.office import build

from conftest import bearer
from assist.artifacts.store import store

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


@pytest.fixture
def users(fake, monkeypatch):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    monkeypatch.setenv("ASSIST_LANG", "en")
    store()._conn().execute("DELETE FROM artifacts").connection.commit()
    return fake


def _zip_ok(data: bytes) -> zipfile.ZipFile:
    z = zipfile.ZipFile(io.BytesIO(data))
    assert z.testzip() is None
    return z


def test_docx_structure():
    from docx import Document
    md = ("# Intro\n\nHello **bold** and *it* and `code`.\nSecond line.\n\n- one\n  - nested\n"
          "1. first\n\n| Name | Qty |\n|---|---|\n| apple | 3 |\n| pear | 4 |\n\n---\n\n"
          "```\nx = 1\n```\n> quoted\n")
    d = Document(io.BytesIO(build.build_docx("My doc", md)))
    paras = [(p.style.name, p.text) for p in d.paragraphs]
    assert ("Title", "My doc") in paras and ("Heading 1", "Intro") in paras
    assert ("Normal", "Hello bold and it and code. Second line.") in paras
    assert ("List Bullet", "one") in paras and ("List Bullet 2", "nested") in paras
    assert ("List Number", "first") in paras and ("Quote", "quoted") in paras
    assert any(t == "x = 1" for _, t in paras)
    t = d.tables[0]
    assert [c.text for c in t.rows[0].cells] == ["Name", "Qty"] and t.rows[2].cells[0].text == "pear"
    assert t.rows[0].cells[0].paragraphs[0].runs[0].bold
    bold = [r for p in d.paragraphs for r in p.runs if r.bold]
    assert any(r.text == "bold" for r in bold)
    assert d.core_properties.title == "My doc"


def test_docx_empty_and_too_big(monkeypatch):
    with pytest.raises(build.OfficeInvalid, match="markdown"):
        build.build_docx("t", "  ")
    monkeypatch.setenv("OFFICE_MAX_CHARS", "10")
    with pytest.raises(build.OfficeInvalid, match="over the limit"):
        build.build_docx("t", "x" * 11)


def test_xlsx_sheets_formulas_numbers():
    from openpyxl import load_workbook
    data = build.build_xlsx("Budget", [
        {"name": "Q1", "rows": [["Item", "Cost"], ["a", 10], ["b", 2.5], ["Total", "=SUM(B2:B3)"]]},
        {"name": "Q1", "rows": [["x"], [True], [None]]},
        {"name": "bad/name:*", "rows": [["only"]], "header": False}])
    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Q1", "Q1_2", "bad name"]
    ws = wb["Q1"]
    assert ws["B2"].value == 10 and ws["B3"].value == 2.5 and ws["B4"].value == "=SUM(B2:B3)"
    assert ws["A1"].font.bold and ws.freeze_panes == "A2"
    assert not wb["bad name"]["A1"].font.bold
    assert wb["Q1_2"]["A2"].value is True


@pytest.mark.parametrize("f", ['=WEBSERVICE("http://x")', "=[1]Sheet1!A1", "='C:\\a.xlsx'!A1",
                               '=HYPERLINK("http://e","x")', "=cmd|' /c calc'!A0"])
def test_xlsx_refuses_outside_formulas(f):
    with pytest.raises(build.OfficeInvalid, match="outside the workbook"):
        build.build_xlsx("t", [{"name": "s", "rows": [["h"], [f]]}])


def test_xlsx_text_that_looks_like_a_formula_trigger_stays_text():
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(build.build_xlsx("t", [{"rows": [["+1+1", "@x", "-5"]]}])))
    assert [c.data_type for c in wb.active[1]] == ["s", "s", "s"]


def test_xlsx_precise_errors(monkeypatch):
    with pytest.raises(build.OfficeInvalid, match="sheets"):
        build.build_xlsx("t", None)
    with pytest.raises(build.OfficeInvalid, match="list of lists"):
        build.build_xlsx("t", [{"rows": ["a"]}])
    with pytest.raises(build.OfficeInvalid, match="not a list or object"):
        build.build_xlsx("t", [{"rows": [[{"a": 1}]]}])
    monkeypatch.setenv("OFFICE_MAX_CELLS", "3")
    with pytest.raises(build.OfficeInvalid, match="cells"):
        build.build_xlsx("t", [{"rows": [[1, 2], [3, 4]]}])


def test_pptx_slides():
    from pptx import Presentation
    data = build.build_pptx("Deck", [
        {"title": "Deck", "subtitle": "by ERI"},
        {"title": "Points", "bullets": ["one", "  - nested", {"text": "dict", "level": 1}],
         "notes": "say this"},
        {"title": "Numbers", "table": [["a", "b"], ["1", "2"]]}])
    p = Presentation(io.BytesIO(data))
    s = list(p.slides)
    assert len(s) == 3 and s[0].shapes.title.text == "Deck" and s[0].placeholders[1].text == "by ERI"
    body = [sh for sh in s[1].placeholders if sh.placeholder_format.idx == 1][0]
    assert [(x.text, x.level) for x in body.text_frame.paragraphs] == [
        ("one", 0), ("nested", 1), ("dict", 1)]
    assert s[1].notes_slide.notes_text_frame.text == "say this"
    tbl = [sh for sh in s[2].shapes if sh.has_table][0].table
    assert tbl.cell(1, 1).text == "2"
    assert build.count("pptx", data) == 3


def test_pptx_errors():
    with pytest.raises(build.OfficeInvalid, match="slides"):
        build.build_pptx("t", [])
    with pytest.raises(build.OfficeInvalid, match="at most 30"):
        build.build_pptx("t", [{"title": "x", "bullets": ["a"] * 31}])


def test_control_chars_are_dropped():
    from docx import Document
    d = Document(io.BytesIO(build.build_docx("t", "a\x00b\x07c")))
    assert any(p.text == "abc" for p in d.paragraphs)


def test_files_are_valid_zip_with_content_types():
    for data in (build.build_docx("t", "x"), build.build_xlsx("t", [{"rows": [[1]]}]),
                 build.build_pptx("t", [{"title": "a"}])):
        assert "[Content_Types].xml" in _zip_ok(data).namelist()


# ── through the chat: tool, artifact, download ───────────────────────────────

def _offered(users):
    return [t["function"]["name"] for t in (users.llm_requests[0].get("tools") or [])]


def test_offered_and_delivered_as_download(client, users, monkeypatch):
    monkeypatch.delenv("CONVERT_URL", raising=False)
    users.llm_reply("hi")
    client.post("/v1/assist", json={"text": "hello"}, headers=A)
    names = _offered(users)
    assert "create_office_file" in names and names.index("create_office_file") == names.index("artifact") + 1
    users.llm_reply("", tool_calls=[("create_office_file", {
        "format": "xlsx", "title": "Spese 2026",
        "sheets": [{"name": "Mese", "rows": [["Voce", "€"], ["Affitto", 800], ["Totale", "=SUM(B2:B2)"]]}]})])
    users.llm_reply("Your spreadsheet is ready to download.")
    d = client.post("/v1/assist", json={"text": "make me a spreadsheet"}, headers=A).json()
    ref = d["artifacts"][0]
    assert ref["type"] == "xlsx"
    r = client.get(f"/v1/artifacts/{ref['id']}/download", headers=A)
    assert r.status_code == 200 and "spese-2026.xlsx" in r.headers["content-disposition"]
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml")
    from openpyxl import load_workbook
    assert load_workbook(io.BytesIO(r.content)).active["B3"].value == "=SUM(B2:B2)"
    meta = client.get(f"/v1/artifacts/{ref['id']}", headers=A).json()
    assert meta["binary"] is True and "XLSX (" in meta["content"] and "1 sheet" in meta["content"] and "1 sheets" not in meta["content"]
    # someone else cannot download it
    assert client.get(f"/v1/artifacts/{ref['id']}/download", headers=B).status_code in (403, 404)
    # the card the panel shows
    card = client.get(f"/v1/artifacts/{ref['id']}/render", headers=A)
    assert card.status_code != 200 or "ico-xlsx" in card.text


def test_invalid_spec_is_a_precise_error(client, users):
    users.llm_reply("", tool_calls=[("create_office_file", {"format": "pptx", "title": "x", "slides": []})])
    users.llm_reply("sorry")
    d = client.post("/v1/assist", json={"text": "deck"}, headers=A).json()
    assert not d.get("artifacts")
    res = [m for m in users.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]["content"]
    assert res.startswith("NOT created:") and "slides" in res
