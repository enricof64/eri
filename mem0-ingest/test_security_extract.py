#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Regression tests for the untrusted-file audit (V5-C3, V5-M2, V5-M3): archives, LibreOffice,
ffmpeg argv, Office/MSG bombs, mirror permissions. Synthetic data only.

    cd mem0-ingest && python -m pytest test_security_extract.py -q
"""
from __future__ import annotations

import asyncio
import gzip
import io
import os
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(HERE.parent / "packages") not in sys.path:
    sys.path.insert(0, str(HERE.parent / "packages"))

from ingest_core import extract, extract_docs, files, limits, media, procs, state  # noqa: E402

BODY = ("Contratto di locazione di prova, testo sintetico. " * 20).encode()   # > 500 bytes


def run(coro):
    return asyncio.run(coro)


# ── archives ────────────────────────────────────────────────────────────────

def _zip(entries, symlinks=()):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            z.writestr(name, data)
        for name, target in symlinks:
            zi = zipfile.ZipInfo(name)
            zi.create_system = 3
            zi.external_attr = 0o120777 << 16
            z.writestr(zi, target)
    return b.getvalue()


def _tar(entries, mode="w", links=()):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode=mode) as t:
        for name, data in entries:
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))
        for name, kind, target in links:
            ti = tarfile.TarInfo(name)
            ti.type, ti.linkname = kind, target
            t.addfile(ti)
    return b.getvalue()


@pytest.mark.parametrize("name,ok", [
    ("a/b/doc.txt", "doc.txt"), ("doc.txt", "doc.txt"),
    ("../x.txt", None), ("a/../../x.txt", None), ("/etc/x.txt", None), ("\\x.txt", None),
    ("C:evil.txt", None), ("a\\..\\b.txt", None), ("dir/", None), ("", None), ("a\x00b.txt", None),
])
def test_safe_member_name(name, ok):
    assert extract._safe_member_name(name) == ok


def test_zip_hostile_names_and_symlinks_never_touch_disk_and_good_member_survives(tmp_path, monkeypatch):
    data = _zip([("../../escape.txt", BODY), ("/tmp/abs.txt", BODY), ("a\\..\\b.txt", BODY),
                 ("sub/ok.txt", BODY)], symlinks=[("link.txt", "/etc/passwd")])
    # nothing may be written anywhere: extractall must be gone
    monkeypatch.setattr(zipfile.ZipFile, "extractall", lambda *a, **k: pytest.fail("extractall used"))
    monkeypatch.setattr(tarfile.TarFile, "extractall", lambda *a, **k: pytest.fail("extractall used"))
    text = run(extract._extract_zip(data, "evil.zip"))
    assert "[ok.txt]" in text and "[escape.txt]" not in text and "[abs.txt]" not in text
    assert "[link.txt]" not in text and "passwd" not in text


def test_tar_hostile_members_skipped():
    data = _tar([("../../escape.txt", BODY), ("/tmp/abs.txt", BODY), ("ok/doc.txt", BODY)],
                links=[("sym", tarfile.SYMTYPE, "/etc"), ("hard", tarfile.LNKTYPE, "ok/doc.txt"),
                       ("dev", tarfile.CHRTYPE, ""), ("fifo", tarfile.FIFOTYPE, "")])
    text = run(extract._extract_tar(data, "evil.tar"))
    assert "[doc.txt]" in text
    for bad in ("escape.txt", "abs.txt", "sym", "hard", "dev", "fifo"):
        assert f"[{bad}]" not in text


def test_tar_gz_is_read_too():
    data = _tar([("x/doc.txt", BODY)], mode="w:gz")
    assert "[doc.txt]" in run(extract._extract_tar(data, "ok.tar.gz"))


def test_zip_bomb_by_ratio_is_refused():
    data = _zip([("big.txt", b"\0" * (24 * 1024 * 1024))])          # 24 MB -> a few KB
    assert len(data) < 100_000
    with pytest.raises(limits.ExtractionLimit, match="ratio"):
        limits.check_zip(data)
    assert run(extract._extract_zip(data, "bomb.zip")) == ""


def test_zip_with_too_many_entries_is_refused():
    data = _zip([(f"f{i}.txt", b"x") for i in range(extract.ARCHIVE_MAX_MEMBERS + 1)])
    assert run(extract._extract_zip(data, "many.zip")) == ""


def test_zip_member_read_is_capped_whatever_the_header_says():
    # the declared size is attacker-controlled: read_member counts what it really reads
    z = zipfile.ZipFile(io.BytesIO(_zip([("a.txt", BODY * 40)])))
    info = z.infolist()[0]
    with pytest.raises(limits.ExtractionLimit):
        limits.read_member(z, info, 1000)
    assert len(limits.read_member(z, info, 10_000_000)) == len(BODY * 40)


def test_tar_bomb_gz_is_refused():
    data = _tar([("big.txt", b"\0" * (24 * 1024 * 1024))], mode="w:gz")
    assert len(data) < 200_000
    assert run(extract._extract_tar(data, "bomb.tar.gz")) == ""


def test_tar_too_many_members_is_refused():
    data = _tar([(f"f{i}.txt", b"x") for i in range(extract.ARCHIVE_MAX_MEMBERS + 5)])
    assert run(extract._extract_tar(data, "many.tar")) == ""


# ── LibreOffice ─────────────────────────────────────────────────────────────

class _FakeLO:
    """Stands in for run_bounded: records argv and writes the converted file where asked."""
    def __init__(self, raise_exc=None, produce=True):
        self.calls, self.raise_exc, self.produce = [], raise_exc, produce

    async def __call__(self, args, timeout, **kw):
        self.calls.append(list(args))
        if self.raise_exc:
            raise self.raise_exc
        if self.produce:
            outdir = args[args.index("--outdir") + 1]
            Path(outdir, "input.txt").write_text("testo convertito")
        return 0, b"", b""


@pytest.mark.parametrize("fname", ["../../etc/cron.d/x.doc", "/etc/cron.d/x.doc", "-evil.doc",
                                   "--convert-to=x.doc", "a/b/c.doc", "x\x00y.doc"])
def test_libreoffice_hostile_name_stays_in_tmpdir_and_is_not_an_option(fname):
    fake = _FakeLO()
    with mock.patch.object(extract_docs, "run_bounded", fake):
        assert run(extract_docs._extract_libreoffice(b"data", fname)) == "testo convertito"
    argv = fake.calls[0]
    infile = argv[-1]
    outdir = argv[argv.index("--outdir") + 1]
    tmp = os.path.dirname(outdir)
    assert os.path.basename(infile) == "input.doc"
    assert os.path.dirname(infile) == tmp and tmp.startswith(tempfile.gettempdir())
    assert infile.startswith("/")                                   # never parsed as an option
    assert any(a.startswith("-env:UserInstallation=file://" + tmp) for a in argv)
    assert "--norestore" in argv and "--headless" in argv
    assert not os.path.exists("/etc/cron.d/x.doc")


@pytest.mark.parametrize("fname", ["x.sh", "x.exe", "x", "x.doc.sh", "x.pages/../y.bin"])
def test_libreoffice_extension_allowlist(fname):
    fake = _FakeLO()
    with mock.patch.object(extract_docs, "run_bounded", fake):
        assert run(extract_docs._extract_libreoffice(b"data", fname)) == ""
    assert fake.calls == []


@pytest.mark.parametrize("ext", [".doc", ".pages", ".numbers", ".key", ".DOC"])
def test_libreoffice_allowed_extensions(ext):
    fake = _FakeLO()
    with mock.patch.object(extract_docs, "run_bounded", fake):
        assert run(extract_docs._extract_libreoffice(b"data", "Relazione" + ext))
    assert fake.calls[0][-1].endswith("input" + ext.lower())


def test_libreoffice_timeout_returns_empty():
    with mock.patch.object(extract_docs, "run_bounded", _FakeLO(raise_exc=asyncio.TimeoutError())):
        assert run(extract_docs._extract_libreoffice(b"data", "a.doc")) == ""


# ── run_bounded: kill and reap the whole process group ─────────────────────

def _alive(pid: int) -> bool:
    try:
        st = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except OSError:
        return False
    return st != "Z"


def test_run_bounded_timeout_kills_the_whole_group(tmp_path):
    pidfile = tmp_path / "child.pid"
    script = f"sleep 60 & echo $! > {pidfile}; wait"
    with pytest.raises(asyncio.TimeoutError):
        run(procs.run_bounded(["sh", "-c", script], timeout=1.0))
    pid = int(pidfile.read_text())
    for _ in range(50):
        if not _alive(pid):
            break
        import time
        time.sleep(0.1)
    assert not _alive(pid), "grandchild survived the timeout"


def test_run_bounded_returns_output_and_code():
    rc, out, err = run(procs.run_bounded(["sh", "-c", "echo hi; echo oops >&2; exit 3"], timeout=10))
    assert (rc, out.strip(), err.strip()) == (3, b"hi", b"oops")


def test_run_bounded_missing_binary():
    with pytest.raises(FileNotFoundError):
        run(procs.run_bounded(["/nonexistent/converter"], timeout=5))


# ── ffmpeg / ffprobe argv ──────────────────────────────────────────────────

def _wl_before_input(argv):
    assert "-protocol_whitelist" in argv, argv
    i = argv.index("-protocol_whitelist")
    assert argv[i + 1] == "file"
    assert i < argv.index("-i") if "-i" in argv else True


def test_ffmpeg_and_ffprobe_get_protocol_whitelist(tmp_path):
    seen = []

    async def fake(args, timeout, **kw):
        seen.append(list(args))
        if args[0] == "ffprobe":
            return 0, b"10.0\n", b""
        Path(args[-1]).write_bytes(b"x" * 2000)
        return 0, b"", b""

    with mock.patch.object(media, "run_bounded", fake):
        assert run(media._media_to_wav("/data/in.mp4", str(tmp_path / "o.wav"), "in.mp4"))
        assert run(media._probe_media_duration("/data/in.mp4", "in.mp4")) == 10.0
        run(media._sample_video_frames("/data/in.mp4", str(tmp_path), "in.mp4"))
    assert {a[0] for a in seen} == {"ffmpeg", "ffprobe"} and len(seen) >= 4
    for argv in seen:
        _wl_before_input(argv)
        assert "-nostdin" in argv or argv[0] == "ffprobe"
        assert argv[argv.index("-i") + 1] == "/data/in.mp4" if "-i" in argv else argv[-1] == "/data/in.mp4"


def test_ffmpeg_timeout_goes_through_the_killing_runner():
    async def fake(args, timeout, **kw):
        raise asyncio.TimeoutError()
    with mock.patch.object(media, "run_bounded", fake):
        assert run(media._run_ffmpeg(["ffmpeg"], "x.mp4", timeout=1)) is False


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg not installed here (it is in the image)")
def test_real_ffmpeg_still_works_with_the_whitelist(tmp_path):
    src = tmp_path / "v.mp4"
    os.system(f"ffmpeg -nostdin -loglevel error -f lavfi -i testsrc=d=2 -f lavfi -i sine=d=2 -shortest {src}")
    assert run(media._media_to_wav(str(src), str(tmp_path / "o.wav"), "v.mp4"))
    assert run(media._probe_media_duration(str(src), "v.mp4")) > 1


# ── Office / MSG bombs ──────────────────────────────────────────────────────

def _xlsx(cells=(("A1", "ciao"), ("B2", "mondo")), dimension=None):
    import openpyxl
    wb = openpyxl.Workbook()
    for ref, v in cells:
        wb.active[ref] = v
    b = io.BytesIO()
    wb.save(b)
    if dimension is None:
        return b.getvalue()
    src = zipfile.ZipFile(io.BytesIO(b.getvalue()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for i in src.infolist():
            d = src.read(i)
            if i.filename.endswith("sheet1.xml"):
                d, n = re.subn(rb'<dimension ref="[^"]*" ?/>', f'<dimension ref="{dimension}"/>'.encode(), d)
                assert n == 1
            z.writestr(i, d)
    return out.getvalue()


def test_xlsx_normal_still_extracts():
    text = extract_docs._extract_xlsx(_xlsx())
    assert "ciao" in text and "mondo" in text


def test_xlsx_fake_dimension_does_not_multiply_cells(monkeypatch):
    # A1:XFD1048576 made read_only mode pad EVERY row to 16384 columns (x8192 work)
    data = _xlsx(dimension="A1:XFD1048576")
    monkeypatch.setattr(extract_docs, "MAX_SHEET_CELLS", 1000)       # 2 rows x 16384 would blow this
    text = extract_docs._extract_xlsx(data)
    assert "ciao" in text and "mondo" in text


def test_xlsx_cell_cap_raises(monkeypatch):
    monkeypatch.setattr(extract_docs, "MAX_SHEET_CELLS", 5)
    cells = [(f"A{i}", "v") for i in range(1, 40)]
    with pytest.raises(limits.ExtractionLimit, match="cells"):
        extract_docs._extract_xlsx(_xlsx(cells))


def test_xlsx_text_cap_raises(monkeypatch):
    monkeypatch.setattr(extract_docs, "MAX_SHEET_CHARS", 50)
    with pytest.raises(limits.ExtractionLimit, match="characters"):
        extract_docs._extract_xlsx(_xlsx([(f"A{i}", "x" * 30) for i in range(1, 10)]))


def test_xlsx_zip_bomb_is_skipped_by_the_dispatcher():
    bomb = _zip([("[Content_Types].xml", b"<x/>"), ("xl/worksheets/sheet1.xml", b"<a/>" * (8 * 1024 * 1024))])
    assert run(extract.extract_text(bomb, "bomb.xlsx")) == ""


@pytest.mark.parametrize("ext,fn", [("docx", "_extract_docx"), ("pptx", "_extract_pptx"), ("xlsx", "_extract_xlsx")])
def test_office_zip_bombs_raise_before_parsing(ext, fn):
    bomb = _zip([("a.xml", b"\0" * (24 * 1024 * 1024))])
    with pytest.raises(limits.ExtractionLimit):
        getattr(extract_docs, fn)(bomb)


def test_docx_normal_still_extracts():
    import docx
    d = docx.Document()
    d.add_paragraph("Verbale di assemblea")
    b = io.BytesIO()
    d.save(b)
    assert "Verbale di assemblea" in extract_docs._extract_docx(b.getvalue())


def test_msg_oversized_compressed_rtf_is_skipped():
    from extractors import msg
    import compressed_rtf
    huge_claim = (20).to_bytes(4, "little") + (msg._MAX_RTF_RAW + 1).to_bytes(4, "little") + b"LZFu" + b"\0" * 8
    with mock.patch.object(compressed_rtf, "decompress", side_effect=AssertionError("must not run")):
        assert msg._rtf_to_text(huge_claim) == ""
        assert msg._rtf_to_text(b"\0" * (msg._MAX_RTF_COMPRESSED + 1)) == ""


def test_msg_rtf_expansion_is_bounded_by_the_input():
    """compressed-rtf's worst case is 17 output bytes per 2 input bytes (~8.5x): with the input
    capped at _MAX_RTF_COMPRESSED the output cannot exceed ~68 MB."""
    import struct
    import compressed_rtf
    from compressed_rtf.crc32 import crc32
    payload = b"\x01" + struct.pack(">H", (0 << 4) | 15) * 8                # control bits: 8 back-references
    payload = payload * 5000
    hdr_size = len(payload) + 12
    data = struct.pack("<II", hdr_size, 0) + b"LZFu" + struct.pack("<I", crc32(payload)) + payload
    out = compressed_rtf.decompress(data)
    assert len(out) <= 9 * len(data)


# ── Markdown mirror permissions ─────────────────────────────────────────────

LONG = "Referto sintetico di prova. " * 20


def test_markdown_mirror_is_group_readable_only(tmp_path, monkeypatch):
    root = tmp_path / "markdown"
    monkeypatch.setattr(files, "MARKDOWN_DIR", str(root))
    old = os.umask(0)                                                # worst case: a permissive umask
    try:
        files.write_markdown(LONG, "nextcloud", "referto.pdf", "doc-1", "h", "pdf")
        files.write_markdown(LONG, "nextcloud", "busta.pdf", "doc-2", "h", "pdf", user="chiara")
    finally:
        os.umask(old)
    for p in root.rglob("*"):
        mode = stat.S_IMODE(p.stat().st_mode)
        assert mode & 0o007 == 0, f"{p} is world-accessible ({oct(mode)})"
        assert mode == (0o750 if p.is_dir() else 0o640), (p, oct(mode))
    assert len(list(root.rglob("*.md"))) == 2


def test_markdown_rewrite_tightens_an_old_world_readable_file(tmp_path, monkeypatch):
    root = tmp_path / "markdown"
    monkeypatch.setattr(files, "MARKDOWN_DIR", str(root))
    files.write_markdown(LONG, "nextcloud", "t", "doc-1", "h1")
    md = next(root.rglob("*.md"))
    os.chmod(md, 0o644)                                              # what the old code left behind
    files.write_markdown(LONG + "x", "nextcloud", "t", "doc-1", "h2")
    assert stat.S_IMODE(md.stat().st_mode) == 0o640
    assert "h2" in md.read_text()


def test_markdown_existing_mount_root_is_left_alone(tmp_path, monkeypatch):
    root = tmp_path / "markdown"
    root.mkdir()
    os.chmod(root, 0o777)                                            # the host share
    monkeypatch.setattr(files, "MARKDOWN_DIR", str(root))
    files.write_markdown(LONG, "nextcloud", "t", "doc-1", "h")
    assert stat.S_IMODE(root.stat().st_mode) == 0o777


def test_state_file_is_private_too(tmp_path, monkeypatch):
    root = tmp_path / "md"
    monkeypatch.setattr(state, "MARKDOWN_DIR", str(root))
    monkeypatch.setattr(state, "STATE_FILE", str(root / ".ingest-state.json"))
    state.save_state({"a": 1})
    assert stat.S_IMODE((root / ".ingest-state.json").stat().st_mode) == 0o640
    assert stat.S_IMODE(root.stat().st_mode) == 0o750
