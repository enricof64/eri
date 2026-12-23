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
