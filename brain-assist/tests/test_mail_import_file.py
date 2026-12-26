# SPDX-License-Identifier: MPL-2.0
"""ERI Mail import from a file: mbox/mboxrd, .eml directory, Takeout zip, dry run, idempotence, counts-only. Invented data only."""
import base64
import logging
import os
import secrets
import zipfile

import pytest

from assist.mailclient import crypto, import_file as I, store as S

PEOPLE = "zed@example.test"


@pytest.fixture
def st(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    kf = tmp_path / "key"
    kf.write_text("# k\n" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(kf, 0o600)
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", str(kf))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))
    s = S.MailStore("erin", "import")
    yield s
    s.close()


def msg(mid, subj="Hello PLANETSUBJECT", date="Tue, 01 Dec 2026 10:00:00 +0000", extra="", body="body text COMETBODY"):
    return (f"From: Ann <ann@example.test>\r\nTo: {PEOPLE}\r\nSubject: {subj}\r\nDate: {date}\r\n"
            f"Message-ID: <{mid}@example.test>\r\n{extra}\r\n{body}\r\n").encode()


def mbox(*raws):
    out = b""
    for r in raws:
        out += b"From ann@example.test Tue Dec  1 10:00:00 2026\n" + r.replace(b"\r\n", b"\n") + b"\n"
    return out


def test_mbox_dry_run_writes_nothing_then_import_is_idempotent(st, tmp_path):
    p = tmp_path / "a.mbox"
    p.write_bytes(mbox(msg("m1"), msg("m2", date="Wed, 02 Dec 2026 10:00:00 +0000"), msg("m1")))
    r = I.run_import(st, str(p))
    assert r.dry_run and r.messages == 3 and r.new == 2 and r.duplicate_in_file == 1
    assert (r.oldest, r.newest) == ("2026-12-01", "2026-12-02")
    assert not st.all_ids()
    r = I.run_import(st, str(p), dry_run=False)
    assert r.new == 2 and len(st.all_ids()) == 2
    r2 = I.run_import(st, str(p), dry_run=False)
    assert r2.new == 0 and r2.duplicate_in_store == 2 and len(st.all_ids()) == 2
    mid = st.all_ids()[0]
    assert st.get_blob(mid) and b"COMETBODY" in st.get_blob(mid)
    assert st.containers_of(mid) == ["import"]


def test_same_message_id_with_another_date_is_another_message(st, tmp_path):
    p = tmp_path / "a.mbox"
    p.write_bytes(mbox(msg("m1"), msg("m1", date="Thu, 03 Dec 2026 10:00:00 +0000")))
    assert I.run_import(st, str(p), dry_run=False).new == 2


def test_mboxrd_unescapes_from_lines_and_splits_only_after_a_blank_line(st, tmp_path):
    body = "line\n>From the start of a line\n>>From deeper\nFrom inside text\n"
    p = tmp_path / "a.mbox"
    p.write_bytes(mbox(msg("m1", body=body.replace("\n", "\r\n"))) + mbox(msg("m2")))
    r = I.run_import(st, str(p), dry_run=False)
    assert r.messages == 2 and r.new == 2
    blob = b"".join(st.get_blob(m) for m in st.all_ids())
    assert b"\nFrom the start of a line" in blob and b"\n>From deeper" in blob and b"From inside text" in blob


def test_takeout_labels_become_tags_flags_and_junk_is_skipped(st, tmp_path):
    z = tmp_path / "takeout.zip"
    raws = [msg("t1", extra='X-Gmail-Labels: Inbox,Unread,Starred,"Trips, 2026"\r\n'),
            msg("t2", extra="X-Gmail-Labels: Spam\r\n"), msg("t3", extra="X-Gmail-Labels: Sent,Opened\r\n")]
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Takeout/Mail/All mail.mbox", mbox(*raws))
        zf.writestr("Takeout/readme.txt", "x")
    dry = I.run_import(st, str(z))
    assert dry.new == 2 and dry.skipped_junk == 1 and dry.labels_distinct == 3 and dry.sources == 1
    I.run_import(st, str(z), dry_run=False)
    rows = {r["mid"]: r for r in st.meta.execute("SELECT mid, seen, flagged, row FROM message")}
    assert len(rows) == 2
    tags = {r["tag"] for r in st.meta.execute("SELECT tag FROM local_tag")}
    assert tags == {"Inbox", "Trips, 2026", "Sent"}
    assert sorted((r["seen"], r["flagged"]) for r in rows.values()) == [(0, 1), (1, 0)]
    assert I.run_import(st, str(z), dry_run=False, include_junk=True).new == 1


def test_eml_directory_ignores_symlinks_and_counts_unreadable(st, tmp_path):
    d = tmp_path / "eml"
    (d / "sub").mkdir(parents=True)
    (d / "one.eml").write_bytes(msg("e1"))
    (d / "sub" / "two.EML").write_bytes(msg("e2"))
    (d / "notes.txt").write_bytes(b"not mail")
    (d / "junk.eml").write_bytes(b"\x00\x01\x02 no header at all")
    outside = tmp_path / "outside.eml"
    outside.write_bytes(msg("e3"))
    os.symlink(outside, d / "link.eml")
    r = I.run_import(st, str(d), dry_run=False)
    assert (r.new, r.unreadable) == (2, 1)


def test_oversize_message_is_counted_not_read(st, tmp_path):
    p = tmp_path / "a.mbox"
    p.write_bytes(mbox(msg("big", body="x" * 1_200_000), msg("ok")))
    r = I.run_import(st, str(p), dry_run=False, max_message_mb=1)
    assert r.too_large == 1 and r.new == 1


def test_pst_is_refused_with_a_stable_code(st, tmp_path):
    p = tmp_path / "old.pst"
    p.write_bytes(b"!BDN" + b"\x00" * 64)
    with pytest.raises(I.ImportError_) as e:
        I.run_import(st, str(p))
    assert e.value.code == "import.pst_unsupported"
    with pytest.raises(I.ImportError_) as e:
        I.run_import(st, str(tmp_path / "missing"))
    assert e.value.code == "import.not_found" and str(tmp_path) not in str(e.value)


def test_a_decompression_bomb_is_refused(st, tmp_path):
    z = tmp_path / "bomb.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("x.mbox", b"From a@b Tue Dec  1 10:00:00 2026\n" + b"\0" * (300 * 1024 * 1024))
    with pytest.raises(I.ImportError_) as e:
        I.run_import(st, str(z))
    assert e.value.code == "import.bad_archive"


def test_report_and_logs_carry_counts_only(st, tmp_path, caplog):
    p = tmp_path / "a.mbox"
    p.write_bytes(mbox(msg("m1", extra="X-Gmail-Labels: SECRETLABEL\r\n")))
    with caplog.at_level(logging.DEBUG):
        r = I.run_import(st, str(p), dry_run=False)
    text = repr(r.as_dict()) + caplog.text
    for secret in ("PLANETSUBJECT", "ann@example.test", "SECRETLABEL", "COMETBODY", str(tmp_path)):
        assert secret not in text


def test_disk_low_stops_the_run_and_a_second_run_resumes(st, tmp_path):
    p = tmp_path / "a.mbox"
    p.write_bytes(mbox(*[msg(f"m{i}", date=f"Tue, 0{1 + i % 8} Dec 2026 10:00:00 +0000") for i in range(5)]))

    def full():
        raise crypto.StoreUnavailable("mail.store_disk_low", "disk low")
    r = I.run_import(st, str(p), dry_run=False, check_space=full)
    assert r.stopped == "disk_low" and not st.all_ids()
    r2 = I.run_import(st, str(p), dry_run=False)
    assert len(st.all_ids()) == 5 and not r2.stopped


# ── hostile inputs: memory is bounded by the chunk size, not by what the file claims ──────────────────────────

import io  # noqa: E402


class _Spy(io.BytesIO):
    """A file that remembers the biggest piece anyone asked it for or got from it."""
    biggest = 0

    def readline(self, n=-1):
        got = super().readline(n)
        _Spy.biggest = max(_Spy.biggest, len(got))
        return got


def test_a_line_with_no_newline_is_read_in_pieces(monkeypatch):
    monkeypatch.setattr(I, "MAX_LINE", 64 * 1024)
    _Spy.biggest = 0
    body = b"A" * (5 * 1024 * 1024)                                  # 5 MB without a single newline
    data = b"From a@example.test Tue Dec  1 10:00:00 2026\nSubject: big\n\n" + body + b"\n\n" + mbox(msg("after"))
    out = list(I.iter_mbox(_Spy(data), max_bytes=1024 * 1024))
    assert _Spy.biggest <= 64 * 1024
    assert out[0].oversize and out[0].raw == b""                      # refused, not held
    assert out[-1].raw and b"<after@example.test>" in out[-1].raw     # the next message is still found


def test_a_piece_of_a_long_line_never_starts_a_message(monkeypatch):
    monkeypatch.setattr(I, "MAX_LINE", 64)
    head = b"From a@example.test Tue Dec  1 10:00:00 2026\nSubject: s\n\n"
    # a 64-space chunk looks «blank», and its continuation begins with «From »: neither may open a message
    data = head + b" " * 64 + b"From evil@example.test Tue Dec  1 10:00:00 2026\nlast line\n"
    assert len(list(I.iter_mbox(io.BytesIO(data), max_bytes=10_000))) == 1
    # a real blank line followed by «From » still does (the normal mbox rule)
    data = head + b"body\n\nFrom z@example.test Tue Dec  1 10:00:00 2026\nSubject: t\n\nx\n"
    assert len(list(I.iter_mbox(io.BytesIO(data), max_bytes=10_000))) == 2


def test_a_mbox_of_normal_lines_is_unchanged_by_the_bounded_reader():
    data = mbox(msg("a"), msg("b"), msg("c"))
    assert len(list(I.iter_mbox(io.BytesIO(data), max_bytes=1 << 20))) == 3


def _zip(tmp_path, members):
    p = tmp_path / "t.zip"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members:
            z.writestr(name, data)
    return str(p)


def test_zip_ratio_is_checked_on_every_member_not_only_mbox_ones(tmp_path):
    p = _zip(tmp_path, [("Takeout/Mail/All.mbox", mbox(msg("a"))), ("Takeout/other.bin", b"\0" * (6 * 1024 * 1024))])
    with pytest.raises(I.ImportError_) as e:
        list(I.iter_takeout(p, max_bytes=1 << 20))
    assert e.value.code == "import.bad_archive"


def test_zip_total_and_member_count_are_capped(tmp_path, monkeypatch):
    p = _zip(tmp_path, [(f"m{i}.mbox", mbox(msg(str(i)))) for i in range(3)])
    monkeypatch.setattr(I, "MAX_ZIP_TOTAL", 100)
    with pytest.raises(I.ImportError_) as e:
        list(I.iter_takeout(p, max_bytes=1 << 20))
    assert e.value.code == "import.archive_too_large"
    monkeypatch.setattr(I, "MAX_ZIP_TOTAL", 10 ** 9)
    monkeypatch.setattr(I, "MAX_ZIP_MEMBERS", 2)
    with pytest.raises(I.ImportError_) as e:
        list(I.iter_takeout(p, max_bytes=1 << 20))
    assert e.value.code == "import.bad_archive"


def test_a_member_that_inflates_past_its_declared_size_is_stopped():
    over = io.BytesIO(b"x" * 10_000)                                 # the header said 100 bytes
    cap = I._Capped(over, 100)
    with pytest.raises(I.ImportError_) as e:
        while cap.readline(64):
            pass
    assert e.value.code == "import.bad_archive"


def test_a_normal_takeout_still_imports(tmp_path):
    p = _zip(tmp_path, [("Takeout/Mail/All.mbox", mbox(msg("a"), msg("b")))])
    got = [r for _n, it in I.iter_takeout(p, max_bytes=1 << 20) for r in it]
    assert len(got) == 2


def test_an_eml_bigger_than_the_cap_is_never_read_whole(tmp_path):
    d = tmp_path / "eml"
    d.mkdir()
    (d / "big.eml").write_bytes(b"Subject: x\r\n\r\n" + b"z" * 300_000)
    (d / "ok.eml").write_bytes(msg("ok"))
    out = list(I.iter_eml_dir(str(d), max_bytes=100_000))
    assert [o.oversize for o in out] == [True, False] and out[0].raw == b""
    single = list(I.iter_eml_dir_file(str(d / "big.eml"), max_bytes=100_000))
    assert single[0].oversize and single[0].raw == b""
