# SPDX-License-Identifier: AGPL-3.0-only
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
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest", "application/x-ole-storage"),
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
