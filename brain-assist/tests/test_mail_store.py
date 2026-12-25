# SPDX-License-Identifier: MPL-2.0
"""ERI Mail store (SPEC §941.3.4): key file, encryption at rest, location rules, FTS, UIDVALIDITY re-match, deletion.
Synthetic data only."""
import base64
import os
import secrets
import sqlite3

import pytest

from assist.mailclient import backend as B
from assist.mailclient import crypto, store as S

MARK_SUBJECT, MARK_ADDR, MARK_SNIPPET = "QUASARSUBJECT", "pulsaraddr@example.com", "NEBULASNIPPET"


def keyfile(tmp_path, name="key", mode=0o600):
    p = tmp_path / name
    p.write_text("# test key\n" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(p, mode)
    return str(p)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")       # the test directory is on the host's root device
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", keyfile(tmp_path))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))
    return tmp_path


def env_(i="g:1", uv=None, **kw):
    d = dict(id=i, thread_id="t1", from_name="Anna", from_addr=MARK_ADDR, subject=MARK_SUBJECT + " invoice",
             snippet=MARK_SNIPPET, date="2026-12-01T10:00:00+00:00", containers=["INBOX"], message_id="<a1@example.com>", size=100)
    d.update(kw)
    return B.Envelope(**d)


def test_a_missing_key_file_refuses_to_start(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "s"))
    monkeypatch.delenv("MAIL_STORE_KEY_FILE", raising=False)
    with pytest.raises(crypto.StoreUnavailable) as e:
        S.MailStore("erin", "box")
    assert e.value.code == "mail.store_key_missing"
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", str(tmp_path / "nope"))
    with pytest.raises(crypto.StoreUnavailable) as e:
        S.MailStore("erin", "box")
    assert e.value.code == "mail.store_key_missing" and str(tmp_path) not in str(e.value)


def test_a_world_readable_or_short_key_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", keyfile(tmp_path, "open", 0o644))
    with pytest.raises(crypto.StoreUnavailable) as e:
        crypto.load_master()
    assert e.value.code == "mail.store_key_invalid"
    short = tmp_path / "short"
    short.write_text("AAAA\n")
    os.chmod(short, 0o600)
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", str(short))
    with pytest.raises(crypto.StoreUnavailable) as e:
        crypto.load_master()
    assert e.value.code == "mail.store_key_invalid"


def test_a_wrong_key_file_is_detected_not_decrypted_to_garbage(env, monkeypatch):
    S.MailStore("erin", "box").upsert(env_())
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", keyfile(env, "other"))
    with pytest.raises(crypto.StoreUnavailable) as e:
        S.MailStore("erin", "box")
    assert e.value.code == "mail.store_key_invalid"


def test_rows_decrypt_only_with_their_own_mailbox_key_and_row(env):
    a = S.MailStore("erin", "box")
    b = S.MailStore("erin", "other")
    a.upsert(env_())
    blob = a.meta.execute("SELECT enc FROM message").fetchone()[0]
    assert crypto.open_sealed(a.key, "box", "g:1", blob)
    with pytest.raises(crypto.StoreUnavailable):
        crypto.open_sealed(b.key, "box", "g:1", blob)          # another mailbox's key
    with pytest.raises(crypto.StoreUnavailable):
        crypto.open_sealed(a.key, "box", "g:2", blob)          # moved to another row
    with pytest.raises(crypto.StoreUnavailable):
        crypto.open_sealed(a.key, "other", "g:1", blob)        # moved to another mailbox


def test_nothing_readable_on_disk_but_the_search_vocabulary(env):
    s = S.MailStore("erin", "box")
    s.upsert(env_(attachments=[B.Attachment("p0", "MAGNETARFILE.pdf", 5, "application/pdf")]))
    s.meta.commit()
    s.close()
    meta = open(os.path.join(s.dir, "meta.db"), "rb").read() + (open(os.path.join(s.dir, "meta.db-wal"), "rb").read()
                                                              if os.path.exists(os.path.join(s.dir, "meta.db-wal")) else b"")
    for marker in (MARK_SUBJECT, MARK_ADDR, MARK_SNIPPET, "MAGNETARFILE"):
        assert marker.encode() not in meta
        assert marker not in s.dir                            # no address or name in a path
    # the stated limit: the FTS vocabulary is in clear (contentless: no stored text to read back)
    fts = open(os.path.join(s.dir, "fts.db"), "rb").read() + (open(os.path.join(s.dir, "fts.db-wal"), "rb").read()
                                                            if os.path.exists(os.path.join(s.dir, "fts.db-wal")) else b"")
    assert MARK_SNIPPET.lower().encode() in fts.lower()


def test_search_index_off_writes_no_fts_file_and_no_vocabulary(env):
    s = S.MailStore("erin", "box", search_index=False)
    s.upsert(env_())
    s.close()
    assert not os.path.exists(os.path.join(s.dir, "fts.db"))
    assert s.search_rows(["invoice"]) is None
    blob = b"".join(open(os.path.join(s.dir, f), "rb").read() for f in os.listdir(s.dir))
    assert MARK_SNIPPET.lower().encode() not in blob.lower()


def test_fts_is_contentless_and_finds_by_subject_sender_and_attachment_name(env):
    s = S.MailStore("erin", "box")
    s.upsert(env_(attachments=[B.Attachment("p0", "contratto.pdf", 5, "application/pdf")]))
    assert s.search_rows(["invoice"]) and s.search_rows(["contratto"]) and s.search_rows(["pulsaraddr"])
    assert s.search_rows(["nothere"]) == []
    cols = s.fts.execute("SELECT highlight(fts, 0, '[', ']') FROM fts WHERE fts MATCH 'invoice'").fetchall()
    assert [tuple(r) for r in cols] == [(None,)]                                  # contentless: nothing to highlight from
    s.remove(["g:1"])
    assert s.search_rows(["invoice"]) == []                    # contentless_delete: a tombstone leaves no entry


def test_deleting_everything_shreds_the_key_and_the_files(env):
    s = S.MailStore("erin", "box")
    s.upsert(env_())
    blob = s.meta.execute("SELECT enc FROM message").fetchone()[0]
    d, pdir = s.dir, s.person_dir
    s.delete_all()
    assert not os.path.exists(d)
    import json
    assert "box" not in json.load(open(os.path.join(pdir, "keys.json")))["mailboxes"]
    again = S.MailStore("erin", "box")                         # a fresh key: the old blob cannot be opened any more
    with pytest.raises(crypto.StoreUnavailable):
        crypto.open_sealed(again.key, "box", "g:1", blob)


def test_a_store_on_the_root_device_is_refused(env, monkeypatch):
    monkeypatch.delenv("MAIL_STORE_ALLOW_ROOTFS")
    monkeypatch.setattr(S, "_root_dev", lambda: os.stat(env).st_dev)
    with pytest.raises(crypto.StoreUnavailable) as e:
        S.MailStore("erin", "box")
    assert e.value.code == "mail.store_unavailable" and "root filesystem" in str(e.value)
    monkeypatch.setattr(S, "_root_dev", lambda: -1)            # another device: allowed
    S.MailStore("erin", "box")


def test_a_nearly_full_disk_is_refused(env, monkeypatch):
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "99999999")
    with pytest.raises(crypto.StoreUnavailable) as e:
        S.MailStore("erin", "box")
    assert e.value.code == "mail.store_unavailable"


def test_a_directory_that_is_not_set_means_live_only(monkeypatch):
    monkeypatch.delenv("MAIL_STORE_DIR", raising=False)
    with pytest.raises(crypto.StoreUnavailable):
        S.check_dir()


def test_uidvalidity_change_rematches_by_message_id_without_a_second_row(env):
    s = S.MailStore("erin", "box")
    rid = s.upsert(env_("i:ab12cd34.7.5"))
    s.upsert(env_("i:ab12cd34.7.6", message_id="<other@example.com>", size=7, date="2026-12-02T10:00:00+00:00"))
    again = s.upsert(env_("i:ab12cd34.9.1"))                    # same Message-ID, size and date under the new validity
    assert again == rid and s.get("i:ab12cd34.9.1") and s.get("i:ab12cd34.7.5") is None
    assert s.meta.execute("SELECT COUNT(*) FROM message").fetchone()[0] == 2
    assert sorted(s.search_rows(["invoice"])) == [rid, rid + 1]  # the index entry is the same row's, not a new one
    s.upsert(env_("i:ffffffff.3.1"))                            # another folder's copy is a different message
    assert s.meta.execute("SELECT COUNT(*) FROM message").fetchone()[0] == 3


def test_views_unread_and_needs_reply_come_from_the_triage_columns(env):
    s = S.MailStore("erin", "box", own=["erin@example.com"])
    s.upsert(env_("g:1", thread_id="t1", date="2026-12-01T10:00:00+00:00"), ("people", 0.9, "known_contact", 2))
    s.upsert(env_("g:2", thread_id="t1", from_addr="erin@example.com", date="2026-12-01T11:00:00+00:00", message_id="<b@example.com>"), ("people", 0.9, "x", 2))
    s.upsert(env_("g:3", thread_id="t3", from_addr="bob@example.com", date="2026-12-02T10:00:00+00:00", message_id="<c@example.com>"), ("people", 0.9, "x", 2))
    s.upsert(env_("g:4", thread_id="t4", from_addr="news@example.net", date="2026-12-03T10:00:00+00:00", message_id="<d@example.com>", seen=True), ("newsletter", 0.8, "list_headers", 1))
    ids = lambda **kw: [i["id"] for i in s.list(**kw)[0]]
    assert ids(view="people") == ["g:3", "g:2", "g:1"]
    assert ids(view="needs_reply") == ["g:3"]                  # t1's last message is the owner's: nothing owed there
    assert ids(view="newsletter") == ["g:4"]
    assert ids(view="unread") == ["g:3", "g:2", "g:1"]
    c = s.counts()
    assert c["views"]["needs_reply"] == 1 and c["messages"] == 4 and c["unread"] == 3


def test_keyset_paging_is_stable_when_mail_arrives(env):
    s = S.MailStore("erin", "box")
    for n in range(5):
        s.upsert(env_(f"g:{n}", message_id=f"<m{n}@example.com>", date=f"2026-12-0{n + 1}T10:00:00+00:00"))
    p1, cur = s.list(limit=2)
    s.upsert(env_("g:new", message_id="<new@example.com>", date="2026-12-09T10:00:00+00:00"))   # arrives meanwhile
    p2, cur2 = s.list(cursor=cur, limit=2)
    assert [i["id"] for i in p1] == ["g:4", "g:3"] and [i["id"] for i in p2] == ["g:2", "g:1"]


def test_usage_reports_sizes_and_counts_but_no_content(env):
    s = S.MailStore("erin", "box")
    s.upsert(env_())
    import json
    out = json.dumps(s.usage()) + json.dumps(s.counts())
    for marker in (MARK_SUBJECT, MARK_ADDR, MARK_SNIPPET):
        assert marker not in out
    assert s.usage()["messages"] == 1


def test_a_new_store_is_incremental_and_an_old_one_converts_only_on_request(env):
    from assist.mailclient import maint
    st = S.MailStore("erin", "box")
    st.upsert(env_())
    modes = lambda d: {n: maint.mode_of(os.path.join(d, n)) for n in maint.DBS}   # noqa: E731
    assert set(modes(st.dir).values()) == {2}
    st.meta.commit()
    del st
    for n in maint.DBS:                                      # an older store: auto_vacuum off
        c = sqlite3.connect(os.path.join(S.MailStore("erin", "box").dir, n), isolation_level=None)
        c.execute("PRAGMA auto_vacuum=NONE")
        c.execute("VACUUM")
        c.close()
    st2 = S.MailStore("erin", "box")
    d = st2.dir
    assert set(modes(d).values()) == {0}                     # opening it does not convert it
    rows = maint.vacuum_store(d)                             # dry run writes nothing
    assert {r["action"] for r in rows} == {"convert"} and set(modes(d).values()) == {0}
    maint.vacuum_store(d, apply=True)
    assert set(modes(d).values()) == {2}
    assert S.MailStore("erin", "box").meta.execute("SELECT COUNT(*) FROM message").fetchone()[0] == 1


def test_the_index_state_is_visible_for_an_old_index_and_clears_after_reindex(env):
    st = S.MailStore("erin", "box")
    assert st.index_state() == {"state": "ready", "schema": S.FTS_SCHEMA}      # a fresh, empty store; the plain form has no counts
    st.upsert(env_())
    assert st.index_state(detail=True) == {"state": "ready", "schema": S.FTS_SCHEMA, "missing": 0}
    st.set_state(fts_rcpt="0")                                       # what opening an index from before the recipients column does
    assert st.index_state()["state"] == "rebuilding"
    st.fts.execute("DELETE FROM fts")
    st.fts.commit()
    assert st.index_state(detail=True) == {"state": "rebuilding", "schema": S.FTS_SCHEMA, "missing": 1}
    assert st.index_state() == {"state": "rebuilding", "schema": S.FTS_SCHEMA, "done": 0, "total": 1}   # the plain form carries the progress while rebuilding
    st.reindex()
    assert st.index_state()["state"] == "ready" and st.index_state(detail=True)["missing"] == 0 and st.get_state("fts_schema") == str(S.FTS_SCHEMA)


def _free_pages(st):
    return sum(c.execute("PRAGMA freelist_count").fetchone()[0] for c in (st.meta, st.fts) if c is not None)


def test_deleting_messages_gives_free_pages_back_only_when_the_flag_is_on_and_in_bounded_steps(env, monkeypatch):
    st = S.MailStore("erin", "box")
    ids = []
    for i in range(400):
        st.upsert(env_(f"g:{i}", subject=f"Subject {i} " + "x" * 400, snippet="y" * 400, message_id=f"<m{i}@example.com>", thread_id=f"t{i}"))
        ids.append(f"g:{i}")
    st.meta.commit()
    monkeypatch.delenv("MAIL_STORE_RECLAIM_PAGES", raising=False)
    st.remove(ids[:200])
    off = _free_pages(st)
    assert off > 0 and st.reclaim() == 0                                       # off by default: the pages stay on the free list
    monkeypatch.setenv("MAIL_STORE_RECLAIM_PAGES", "5")
    st.remove(ids[200:300])
    assert _free_pages(st) <= off + 100 and st.reclaim() > 0                   # a call frees at most 5 pages per database, never everything
    before = _free_pages(st)
    st.reclaim()
    assert before - _free_pages(st) <= 10
    monkeypatch.setenv("MAIL_STORE_RECLAIM_PAGES", "20000")
    st.remove(ids[300:])
    assert _free_pages(st) == 0                                                # a big enough bound takes it all
    assert st.meta.execute("SELECT COUNT(*) FROM message").fetchone()[0] == 0
    monkeypatch.setenv("MAIL_STORE_RECLAIM_PAGES", "banana")
    assert S.reclaim_pages() == 0


def test_reclaim_is_a_no_op_on_an_old_store_and_inside_a_bulk_write(env, monkeypatch):
    from assist.mailclient import maint
    monkeypatch.setenv("MAIL_STORE_RECLAIM_PAGES", "100")
    st = S.MailStore("erin", "box")
    for i in range(50):
        st.upsert(env_(f"g:{i}", subject="s" * 500, message_id=f"<m{i}@example.com>", thread_id=f"t{i}"))
    st.meta.commit()
    with st.bulk():
        assert st.reclaim() == 0                                               # inside a bulk write nothing is rewritten
    d = st.dir
    st.close()
    for n in maint.DBS:                                                        # an older store: auto_vacuum off
        c = sqlite3.connect(os.path.join(d, n), isolation_level=None)
        c.execute("PRAGMA auto_vacuum=NONE")
        c.execute("VACUUM")
        c.close()
    old = S.MailStore("erin", "box")
    old.remove([f"g:{i}" for i in range(50)])
    assert old.reclaim() == 0 and _free_pages(old) > 0                         # it keeps its free pages until `maint` converts it


def test_the_maint_reclaim_really_frees_every_page(env):
    from assist.mailclient import maint
    st = S.MailStore("erin", "box")
    for i in range(300):
        st.upsert(env_(f"g:{i}", subject="s" * 500, message_id=f"<m{i}@example.com>", thread_id=f"t{i}"))
    st.meta.commit()
    st.remove([f"g:{i}" for i in range(300)])
    assert _free_pages(st) > 5
    d = st.dir
    st.close()
    maint.vacuum_store(d, apply=True, reclaim_only=True)
    for n in maint.DBS:
        c = sqlite3.connect(os.path.join(d, n))
        assert c.execute("PRAGMA freelist_count").fetchone()[0] == 0, n
        c.close()
