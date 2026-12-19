# SPDX-License-Identifier: MPL-2.0
import io
import zipfile

import pytest

from browser_agent.downloads import Refused, safe_name, sniff


def _zip(names):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n in names:
            z.writestr(n, "x")
    return b.getvalue()


@pytest.mark.parametrize("raw,mime", [
    (b"%PDF-1.7\n...", "application/pdf"), (b"\xff\xd8\xff\xe0JFIF", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n....", "image/png"), (b"nome;importo\nAlice;12\n", "text/plain"),
])
def test_allowed(raw, mime):
    assert sniff(raw)[0] == mime


def test_office_and_zip():
    assert "wordprocessingml" in sniff(_zip(["[Content_Types].xml", "word/document.xml"]))[0]
    assert sniff(_zip(["fatture/gennaio.pdf", "fatture/febbraio.pdf"]))[1] == "archive"


@pytest.mark.parametrize("raw", [b"MZ\x90\x00rest", b"\x7fELFrest", b"#!/bin/sh\nrm -rf /", b"\x00\x01\x02\x03binary",
                                 _zip(["setup.exe"]), _zip(["AndroidManifest.xml", "classes.dex"])])
def test_refused(raw):
    with pytest.raises(Refused):
        sniff(raw, "fattura.pdf")


def test_safe_name():
    assert safe_name("../../etc/passwd", "text/plain") == "passwd.txt"
    assert safe_name("fattura.exe", "application/pdf") == "fattura.pdf"
    assert safe_name("", "application/pdf") == "download.pdf"


# ── V4-M3: macros, HTML, zip bombs ──────────────────────────────────────────

OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def test_v4m3_legacy_office_refused_by_default_and_vba_even_when_allowed(monkeypatch):
    with pytest.raises(Refused, match="macros"):
        sniff(OLE + b"rest", "a.doc")
    monkeypatch.setenv("BROWSER_DOWNLOAD_MACROS", "allow")
    assert sniff(OLE + b"plain document")[0] == "application/x-ole-storage"
    with pytest.raises(Refused, match="macros"):
        sniff(OLE + "VBA".encode("utf-16-le") + b"\x00" * 8, "a.xls")


@pytest.mark.parametrize("names", [
    ["[Content_Types].xml", "word/document.xml", "word/vbaProject.bin"],
    ["[Content_Types].xml", "xl/workbook.xml", "xl/macrosheets/sheet1.xml"],
    ["[Content_Types].xml", "word/document.xml", "word/activeX/activeX1.xml"],
    ["mimetype", "Basic/Standard/Module1.xml"],
])
def test_v4m3_macro_parts_refused(names, monkeypatch):
    with pytest.raises(Refused, match="macros"):
        sniff(_zip(names), "x.docx")
    monkeypatch.setenv("BROWSER_DOWNLOAD_MACROS", "allow")
    sniff(_zip(names), "x.docx")


def test_v4m3_macro_enabled_content_type_refused():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("[Content_Types].xml", '<Override ContentType="application/vnd.ms-word.document.macroEnabled.main+xml"/>')
        z.writestr("word/document.xml", "x")
    with pytest.raises(Refused, match="macros"):
        sniff(b.getvalue())


def test_v4m3_html_is_never_served_as_html():
    mime, kind = sniff(b"<!DOCTYPE html><html><script>alert(1)</script></html>")
    assert mime == "text/plain"
    assert safe_name("page.html", mime) == "page.txt" and safe_name("x.svg", mime) == "x.txt"
    assert safe_name("data.xml", mime) == "data.xml"


def test_v4m3_mimetype_read_is_bounded(monkeypatch):
    """The old `z.read("mimetype")[:100]` inflated the whole entry first."""
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text" + "A" * 2_000_000)
    reads = []
    orig = zipfile.ZipFile.read

    def spy(self, name, pwd=None):
        reads.append(name)
        return orig(self, name, pwd)
    monkeypatch.setattr(zipfile.ZipFile, "read", spy)
    assert sniff(b.getvalue())[0].startswith("application/vnd.oasis.opendocument")
    assert reads == []                                      # never the whole-entry read


def test_v4m3_zip_bomb_refused_without_inflating_it():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("mimetype", "x" * (60 * 1024 * 1024))          # ~60 KB packed, 60 MiB declared
    assert len(b.getvalue()) < 200_000
    with pytest.raises(Refused, match="ratio|too much"):
        sniff(b.getvalue())


def test_v4m3_too_many_entries_refused():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for i in range(5100):
            z.writestr(f"f{i}.txt", "")
    with pytest.raises(Refused, match="too many"):
        sniff(b.getvalue())


def test_ooxml_looking_zip_with_a_program_is_refused():
    with pytest.raises(Refused):
        sniff(_zip(["[Content_Types].xml", "setup.exe"]), "x.docx")
    # a real Office file may hold .bin parts (printer settings, embeddings)
    assert sniff(_zip(["[Content_Types].xml", "word/document.xml", "word/printerSettings/p1.bin"]))[1] == "document"
