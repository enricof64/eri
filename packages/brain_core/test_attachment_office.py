# SPDX-License-Identifier: MPL-2.0
"""Office / OpenDocument text for the `mail_index` channel: read in the sandbox, refused everywhere else. Invented files only."""
import io
import json
import zipfile

import pytest

from brain_core.attachments import channels as ch
from brain_core.attachments import office, policy, worker
from brain_core.attachments.clamd import AvResult
from brain_core.attachments.inprocess import InProcessRunner
from brain_core.attachments.pipeline import Pipeline
from brain_core.attachments.policy import Limits, Reject
from brain_core.attachments.sandbox import DockerSandbox
from brain_core.attachments.store import Store

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
T = 'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"'
LIM = Limits(allow_office=True, max_text_chars=ch.INDEX_TEXT_CHARS)


def zipped(parts: dict, comp=zipfile.ZIP_DEFLATED) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", comp) as z:
        for k, v in parts.items():
            z.writestr(k, v)
    return b.getvalue()


def docx(text="Home insurance policy 2026 Acme Assurance") -> bytes:
    return zipped({"[Content_Types].xml": "<x/>",
                   "word/document.xml": f'<w:document {W}><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>',
                   "word/header1.xml": f'<w:hdr {W}><w:p><w:r><w:t>Header canary</w:t></w:r></w:p></w:hdr>'})


def xlsx() -> bytes:
    return zipped({"xl/workbook.xml": "<x/>",
                   "xl/sharedStrings.xml": f'<sst {S}><si><t>Rent</t></si><si><t>Quarter</t></si></sst>',
                   "xl/worksheets/sheet1.xml": f'<worksheet {S}><sheetData><row><c t="s"><v>0</v></c><c><v>1200</v></c></row>'
                   f'<row><c t="s"><v>1</v></c><c><f>SUM(A1)</f><v>7</v></c></row></sheetData></worksheet>'})


def pptx() -> bytes:
    return zipped({"ppt/presentation.xml": "<x/>",
                   "ppt/slides/slide1.xml": f'<p:sld {A} xmlns:p="urn:p"><a:p><a:r><a:t>Slide canary</a:t></a:r></a:p></p:sld>'})


def odt(kind="odt", mime=b"application/vnd.oasis.opendocument.text") -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("mimetype", mime, compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", f'<office:document-content xmlns:office="urn:o" {T}><text:p>Lease agreement canary</text:p>'
                                  '<text:h>Title</text:h></office:document-content>')
    return b.getvalue()


def extract(kind, data):
    return office.extract_office(kind, data, LIM)


def test_each_format_gives_its_text_and_nothing_executable():
    assert "Home insurance policy 2026" in extract("docx", docx())[0] and "Header canary" in extract("docx", docx())[0]
    t = extract("xlsx", xlsx())[0]
    assert "Rent\t1200" in t and "Quarter\t7" in t and "SUM" not in t            # values, never formulas
    assert "Slide canary" in extract("pptx", pptx())[0]
    assert "Lease agreement canary" in extract("odt", odt())[0]


@pytest.mark.parametrize("bad,reason", [
    (zipped({"word/document.xml": '<!DOCTYPE x [<!ENTITY a "b">]><w:document ' + W + '/>'}), "office_xml_declaration"),
    (zipped({"word/document.xml": "<w:document " + W + ">"}), "office_xml_error"),
    (zipped({"other.xml": "<x/>"}), "office_mismatch"),
    (b"PK\x03\x04 not really a zip", "office_unreadable"),
])
def test_hostile_or_wrong_files_are_refused(bad, reason):
    with pytest.raises(office.Refuse) as e:
        extract("docx", bad)
    assert e.value.reason == reason


def test_a_zip_bomb_part_and_too_many_members_are_refused(monkeypatch):
    big = zipped({"word/document.xml": "<w:document " + W + ">" + "<w:p/>" * 10 + "</w:document>" + " " * (office.MAX_PART_BYTES + 10)})
    with pytest.raises(office.Refuse) as e:
        extract("docx", big)
    assert e.value.reason == "office_part_too_large"
    many = zipped({f"f{i}.txt": "x" for i in range(office.MAX_MEMBERS + 1)} | {"word/document.xml": "<x/>"})
    with pytest.raises(office.Refuse) as e:
        extract("docx", many)
    assert e.value.reason == "office_too_many_parts"


def test_an_encrypted_member_refuses_the_file():
    raw = bytearray(docx())
    i = raw.find(b"PK\x03\x04")
    raw[i + 6] |= 1                                                   # general purpose flag bit 0 = encrypted
    j = raw.find(b"PK\x01\x02")
    raw[j + 8] |= 1
    with pytest.raises(office.Refuse) as e:
        extract("docx", bytes(raw))
    assert e.value.reason == "office_encrypted"


def test_the_policy_opens_office_only_when_the_plan_allows_it():
    assert isinstance(policy.decide("a.docx", docx(), Limits()), Reject)
    assert policy.decide("a.docx", docx(), Limits()).reason == "archive"
    assert policy.decide("a.docx", docx(), LIM).kind == "docx"
    assert isinstance(policy.decide("a.docx", b"plain text, not a zip", LIM), Reject)        # the extension is a claim
    assert isinstance(policy.decide("a.docx.exe", docx(), LIM), Reject)
    assert isinstance(policy.decide("a.zip", docx(), LIM), Reject)                           # a zip is still a zip
    assert isinstance(policy.decide("a.docm", docx(), LIM), Reject)                          # macro formats never


def test_only_the_mail_index_channel_allows_office_and_it_ignores_trust():
    for channel in ("mail", "whatsapp", "share"):
        assert ch.plan(channel, "unknown", "document", "application/pdf").limits.allow_office is False
    for trust in ("unknown", "trusted", "bogus"):
        p = ch.plan("mail_index", trust, mode_trusted="av_only")
        assert p.mode == "sandbox" and p.limits.allow_office and "docx" in p.allowed_kinds and p.trust == "unknown"


class Av:
    def scan(self, data):
        return AvResult("clean")


def pipe(tmp_path):
    return Pipeline(Store(str(tmp_path)), Av(), InProcessRunner(), Limits())


def test_pipeline_reads_office_for_mail_index_and_refuses_it_for_mail(tmp_path):
    p = pipe(tmp_path)
    ok = p.process("alice", "policy.docx", docx(), channel="mail_index", trust="trusted")
    assert ok.verdict == "delivered" and ok.mode == "sandbox" and "Home insurance policy 2026" in ok.extract
    no = p.process("alice", "policy.docx", docx(), channel="mail")
    assert no.verdict == "rejected" and no.reason == "archive"
    no = p.process("alice", "policy.docx", docx(), channel="share")
    assert no.verdict == "delivered" and no.reason == "av_only"                      # share never opens it (outbound, av only)


def test_worker_reads_the_allow_flag_from_the_environment_the_sandbox_sets(monkeypatch):
    assert Limits.from_env({}).allow_office is False and Limits.from_env({"ATTACH_ALLOW_OFFICE": "1"}).allow_office is True
    out = json.loads(worker.run_job("a.docx", docx(), Limits()))
    assert out["ok"] is False and out["reason"] == "archive"                          # without the flag the worker refuses
    out = json.loads(worker.run_job("a.docx", docx(), LIM))
    assert out["ok"] is True and out["kind"] == "docx"


def test_the_docker_command_carries_the_flag_only_for_the_index_plan():
    sb = DockerSandbox(image="img@sha256:" + "0" * 64)
    assert "ATTACH_ALLOW_OFFICE=1" not in sb.argv("c", Limits())
    assert "ATTACH_ALLOW_OFFICE=1" in sb.argv("c", LIM) and "ATTACH_MAX_TEXT_CHARS=100000" in sb.argv("c", LIM)
