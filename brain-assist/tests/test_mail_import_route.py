# SPDX-License-Identifier: MPL-2.0
"""ERI Mail, mail from a file: the import routes (chunked resumable upload, check, confirmation, cancel), the `file` mailbox kind in the
unified inbox, per-person isolation, the guards, and the privacy canaries. Invented mbox data at example.test only."""
import base64
import json
import logging
import os
import secrets
import time

import pytest

from assist import attachment_files as af, mailboxes
from assist.mailclient import filemail as F
from assist.mailclient import import_file as I
from assist.mailclient import service as V
from assist.mailclient import store as S
from conftest import bearer

CANARY_SUBJ, CANARY_ADDR, CANARY_BODY = "QUASARSUBJECT", "pulsar.canary@example.test", "NEBULABODYWORDS"


def keyfile(tmp_path):
    p = tmp_path / "key"
    p.write_text(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(p, 0o600)
    return str(p)


def raw(mid, subj="Hello", date="Tue, 01 Dec 2026 10:00:00 +0000", frm="Ann <ann@example.test>", body="plain body", extra=""):
    return (f"From: {frm}\nTo: erin@example.test\nSubject: {subj}\nDate: {date}\nMessage-ID: <{mid}@example.test>\n{extra}\n{body}\n").encode()


def mbox(*msgs):
    return b"".join(b"From ann@example.test Tue Dec  1 10:00:00 2026\n" + m + b"\n" for m in msgs)


def day(i):
    return f"{(i % 27) + 1:02d} Dec 2026 10:{i % 60:02d}:00 +0000"


@pytest.fixture
def env(fake, client, monkeypatch, tmp_path):
    fake.users = [{"user_id": "erin", "display_name": "Erin", "kind": "human"}, {"user_id": "frank", "display_name": "Frank", "kind": "human"}]
    fake.add_token("sbmcp_erin", "erin", ["erin"], name="app-erin-phone")
    fake.add_token("sbmcp_frank", "frank", ["frank"], name="app-frank-phone")
    fake.add_token("sbmcp_all", "erin", ["all"], name="service")
    monkeypatch.setenv("MAIL_CLIENT_ENABLED", "1")
    monkeypatch.setenv("MAIL_IMPORT_ENABLED", "1")
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", keyfile(tmp_path))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("MAIL_TRIAGE_DIR", str(tmp_path / "triage"))

    def no_provider(user, acc, row):
        raise AssertionError("a file mailbox must never reach a provider backend")
    monkeypatch.setattr(V, "backend_factory", no_provider)

    async def for_user(u, **_kw):
        return []

    async def rows(user):
        return {}
    monkeypatch.setattr(mailboxes, "for_user", for_user)
    monkeypatch.setattr(mailboxes, "_connector_rows", rows)
    V.reset()
    F.reset()
    af._hits.clear()
    yield client
    F.reset()
    V.reset()


def call(c, method, path, tok="sbmcp_erin", **kw):
    return getattr(c, method)("/v1/mail" + path, headers=bearer(tok), **kw)


def upload(c, data, name="old.mbox", tok="sbmcp_erin", chunk=None, stop_after=None):
    r = call(c, "post", "/import/uploads", tok, json={"filename": name, "size": len(data)})
    assert r.status_code == 200, r.text
    uid = r.json()["id"]
    step = chunk or r.json()["chunk_bytes"]
    off = 0
    while off < len(data) and (stop_after is None or off < stop_after):
        r = call(c, "put", f"/import/uploads/{uid}/chunk?offset={off}", tok, content=data[off:off + step])
        assert r.status_code == 200, r.text
        off = r.json()["offset"]
    return uid


def wait_phase(c, uid, want, tok="sbmcp_erin"):
    F.wait_idle()
    j = call(c, "get", f"/import/uploads/{uid}", tok).json()
    assert j["phase"] in (want if isinstance(want, tuple) else (want,)), j
    return j


def run_import(c, data, tok="sbmcp_erin", name="old.mbox", plan_opts=None, label="Old mail"):
    uid = upload(c, data, name, tok)
    assert call(c, "post", f"/import/uploads/{uid}/plan", tok, json=plan_opts or {}).status_code == 200
    j = wait_phase(c, uid, "planned", tok)
    r = call(c, "post", f"/import/uploads/{uid}/start", tok, json={"confirm_token": j["confirm_token"], "label": label})
    assert r.status_code == 200, r.text
    return uid, wait_phase(c, uid, ("done", "stopped", "canceled", "failed"), tok)


ARCHIVE = mbox(raw("a1", "Dinner on Friday", day(1)), raw("a2", "Quarterly report", day(2), body="see " + CANARY_BODY),
               raw("a3", CANARY_SUBJ + " memo", day(3), frm=f"Pulsar <{CANARY_ADDR}>"))


# ── the flag and the person ───────────────────────────────────────────────────

def test_everything_is_off_without_the_flag(env, monkeypatch):
    monkeypatch.delenv("MAIL_IMPORT_ENABLED")
    for method, path in (("get", "/import"), ("post", "/import/uploads"), ("get", "/import/uploads/u0123456789abcdef")):
        r = call(env, method, path, **({"json": {"filename": "a.mbox", "size": 5}} if method == "post" else {}))
        assert r.status_code == 404 and r.json()["error"]["code"] == "import.disabled", path
    monkeypatch.delenv("MAIL_CLIENT_ENABLED")
    assert call(env, "get", "/import").json()["error"]["code"] == "mail.disabled"


def test_person_only_like_every_mail_route(env):
    r = call(env, "get", "/import", "sbmcp_all")
    assert r.status_code == 403 and r.json()["error"]["code"] == "mail.person_only"


def test_overview_lists_limits_and_the_persons_own_imports(env):
    r = call(env, "get", "/import").json()
    assert r["enabled"] and r["imports"] == [] and r["limits"]["pst"] == "unsupported" and "mbox" in r["limits"]["types"]
    uid = upload(env, ARCHIVE)
    assert [i["id"] for i in call(env, "get", "/import").json()["imports"]] == [uid]
    assert call(env, "get", "/import", "sbmcp_frank").json()["imports"] == []


def test_another_person_gets_404_on_every_verb_of_an_upload(env):
    uid = upload(env, ARCHIVE)
    for method, path, kw in (("get", f"/import/uploads/{uid}", {}), ("put", f"/import/uploads/{uid}/chunk?offset=0", {"content": b"x"}),
                             ("post", f"/import/uploads/{uid}/plan", {"json": {}}),
                             ("post", f"/import/uploads/{uid}/start", {"json": {"confirm_token": "x.y"}}),
                             ("post", f"/import/uploads/{uid}/cancel", {}), ("delete", f"/import/uploads/{uid}", {})):
        r = call(env, method, path, "sbmcp_frank", **kw)
        assert r.status_code == 404 and r.json()["error"]["code"] == "import.not_found", path
    assert call(env, "get", f"/import/uploads/{uid}").status_code == 200


# ── upload: refusals, resume, limits ──────────────────────────────────────────

def test_pst_is_refused_before_a_byte_arrives_with_the_clear_message(env):
    for name in ("mail.pst", "MAIL.PST", "x.ost"):
        r = call(env, "post", "/import/uploads", json={"filename": name, "size": 100})
        assert r.status_code == 415 and r.json()["error"]["code"] == "import.pst_unsupported"
        assert "export to mbox" in r.json()["error"]["message"]
    r = call(env, "post", "/import/uploads", json={"filename": "a.docx", "size": 100})
    assert r.status_code == 415 and r.json()["error"]["code"] == "import.bad_type"


def test_a_pst_renamed_to_mbox_is_caught_by_its_content_at_the_check(env):
    uid = upload(env, b"!BDN" + b"\0" * 64)
    assert call(env, "post", f"/import/uploads/{uid}/plan", json={}).status_code == 200
    j = wait_phase(env, uid, "plan_failed")
    assert j["error"] == "import.pst_unsupported" and j["resumable"]


def test_bad_offset_says_the_real_one_and_an_interrupted_upload_resumes(env):
    data = ARCHIVE * 3
    r = call(env, "post", "/import/uploads", json={"filename": "a.mbox", "size": len(data)}).json()
    uid = r["id"]
    assert call(env, "put", f"/import/uploads/{uid}/chunk?offset=0", content=data[:100]).json()["offset"] == 100
    bad = call(env, "put", f"/import/uploads/{uid}/chunk?offset=50", content=data[50:150])
    assert bad.status_code == 409 and bad.json()["error"]["code"] == "import.bad_offset" and bad.json()["offset"] == 100
    again = call(env, "put", f"/import/uploads/{uid}/chunk?offset=100", content=data[100:])
    assert again.json()["phase"] == "uploaded" and again.json()["received"] == len(data)
    # "the page was closed": a new session asks where the upload is
    got = call(env, "get", f"/import/uploads/{uid}").json()
    assert got["offset"] == len(data) and got["phase"] == "uploaded"


def test_chunk_cap_and_declared_size_are_enforced(env, monkeypatch):
    monkeypatch.setattr(F, "CHUNK_BYTES", 64)
    uid = call(env, "post", "/import/uploads", json={"filename": "a.mbox", "size": 200}).json()["id"]
    r = call(env, "put", f"/import/uploads/{uid}/chunk?offset=0", content=b"x" * 65)
    assert r.status_code == 413 and r.json()["error"]["code"] == "import.chunk_too_big"
    assert call(env, "put", f"/import/uploads/{uid}/chunk?offset=0", content=b"x" * 64).status_code == 200
    monkeypatch.setattr(F, "CHUNK_BYTES", 10_000)
    r = call(env, "put", f"/import/uploads/{uid}/chunk?offset=64", content=b"x" * 400)
    assert r.status_code == 413 and r.json()["error"]["code"] == "import.too_big"


def test_size_and_disk_guards(env, monkeypatch):
    monkeypatch.setenv("MAIL_IMPORT_MAX_GB", "1")
    r = call(env, "post", "/import/uploads", json={"filename": "a.mbox", "size": 2 * 1024 ** 3})
    assert r.status_code == 413 and r.json()["error"]["code"] == "import.too_big"
    assert call(env, "post", "/import/uploads", json={"filename": "a.mbox", "size": 1}).status_code == 200
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "100000000")
    r = call(env, "post", "/import/uploads", json={"filename": "a.mbox", "size": 5})
    assert r.status_code in (503, 507)                                # no room at all: refused before any byte


def test_at_most_three_pending_uploads(env):
    for _ in range(3):
        upload(env, ARCHIVE, stop_after=0)
    r = call(env, "post", "/import/uploads", json={"filename": "a.mbox", "size": 5})
    assert r.status_code == 409 and r.json()["error"]["code"] == "import.too_many"


def test_discard_removes_the_staged_file(env, tmp_path):
    uid = upload(env, ARCHIVE)
    assert call(env, "delete", f"/import/uploads/{uid}").json() == {"deleted": True}
    assert call(env, "get", f"/import/uploads/{uid}").status_code == 404
    assert not [f for _d, _s, fs in os.walk(tmp_path / "store") for f in fs if f.startswith("data.")]


def test_abandoned_uploads_are_swept_after_the_ttl(env, monkeypatch):
    uid = upload(env, ARCHIVE, stop_after=0)
    monkeypatch.setattr(F, "ttl_s", lambda: -1.0)
    assert call(env, "get", "/import").json()["imports"] == []
    assert call(env, "get", f"/import/uploads/{uid}").status_code == 404


# ── check (dry run), confirmation, run ────────────────────────────────────────

def test_the_check_needs_the_whole_file_and_stores_nothing(env):
    uid = upload(env, ARCHIVE, stop_after=0)
    r = call(env, "post", f"/import/uploads/{uid}/plan", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "import.not_uploaded"
    uid = upload(env, ARCHIVE)
    call(env, "post", f"/import/uploads/{uid}/plan", json={})
    j = wait_phase(env, uid, "planned")
    assert j["report"]["dry_run"] and j["report"]["messages"] == 3 and j["report"]["new"] == 3 and j["confirm_token"]
    assert (j["report"]["oldest"], j["report"]["newest"]) == ("2026-12-02", "2026-12-04")
    assert call(env, "get", "/mailboxes").json()["mailboxes"] == []          # nothing became a mailbox


def test_start_needs_the_token_of_this_check_for_this_file_and_these_options(env):
    uid = upload(env, ARCHIVE)
    r = call(env, "post", f"/import/uploads/{uid}/start", json={"confirm_token": "nope.nope"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "import.not_planned"
    call(env, "post", f"/import/uploads/{uid}/plan", json={})
    tok = wait_phase(env, uid, "planned")["confirm_token"]
    r = call(env, "post", f"/import/uploads/{uid}/start", json={"confirm_token": tok[:-3] + "000"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "import.confirm_required"
    other = upload(env, ARCHIVE)
    call(env, "post", f"/import/uploads/{other}/plan", json={})
    wait_phase(env, other, "planned")
    r = call(env, "post", f"/import/uploads/{other}/start", json={"confirm_token": tok})
    assert r.status_code == 409 and r.json()["error"]["code"] == "import.confirm_required"      # a token of another file
    call(env, "post", f"/import/uploads/{uid}/plan", json={"include_junk": True})                  # other options: the old token is void
    wait_phase(env, uid, "planned")
    r = call(env, "post", f"/import/uploads/{uid}/start", json={"confirm_token": tok})
    assert r.status_code == 409 and r.json()["error"]["code"] == "import.confirm_required"


def test_a_confirmed_import_makes_a_file_mailbox_readable_in_the_unified_inbox(env):
    uid, j = run_import(env, ARCHIVE)
    assert j["phase"] == "done" and j["report"]["new"] == 3 and not j["report"]["dry_run"] and j["mailbox"].startswith("file-")
    box = j["mailbox"]
    boxes = call(env, "get", "/mailboxes").json()["mailboxes"]
    assert [b["id"] for b in boxes] == [box]
    b = boxes[0]
    assert b["provider"] == "file" and b["kind"] == "file" and b["label"] == "Old mail" and b["mode"] == "full" and b["copy_modes"] == ["full"]
    assert b["send"]["available"] is False and b["write"]["available"] is False
    # the all-accounts Inbox does not drown in archived mail; picking the archive (its chip), «all mail» and search show it
    assert call(env, "get", "/inbox").json()["items"] == []
    picked = call(env, "get", f"/inbox?account={box}").json()
    assert len(picked["items"]) == 3 and all(i["mailbox"].get("kind") == "file" and i["mailbox"]["provider"] == "file" for i in picked["items"])
    assert picked["coverage"]["complete"] is True
    allmail = call(env, "get", "/inbox?container=").json()
    assert len(allmail["items"]) == 3
    found = call(env, "get", f"/search?q={CANARY_SUBJ}").json()
    assert len(found["items"]) == 1 and found["items"][0]["mailbox"]["id"] == box
    counts = call(env, "get", f"/inbox/counts?account={box}").json()
    assert counts["total"]["conversations"] == 3
    # reading comes from the sealed copy, offline
    mid = picked["items"][0]["last_id"]
    assert call(env, "get", f"/mailboxes/{box}/messages/{mid}").status_code == 200
    lst = call(env, "get", f"/mailboxes/{box}/messages").json()
    assert lst["source"] == "store" and len(lst["items"]) == 3 and not lst["stale"]
    folders = call(env, "get", f"/mailboxes/{box}/folders").json()
    assert folders["containers"][0]["total"] == 3
    tid = lst["items"][0]["thread_id"]
    thread = call(env, "get", f"/mailboxes/{box}/threads/{tid}").json()
    assert thread["stale"] is False and thread["messages"][-1]["text"]


def test_the_staged_file_is_deleted_when_the_import_is_done(env, tmp_path):
    run_import(env, ARCHIVE)
    assert not [f for _d, _s, fs in os.walk(tmp_path / "store") for f in fs if f.startswith("data.")]


def test_a_file_mailbox_is_read_only_nothing_reaches_a_provider(env, monkeypatch):
    monkeypatch.setenv("MAIL_CLIENT_WRITES", "1")
    _uid, j = run_import(env, ARCHIVE)
    box = j["mailbox"]
    mid = call(env, "get", f"/mailboxes/{box}/messages").json()["items"][0]["id"]
    # `backend_factory` raises if any provider backend is built: none of these may build one
    assert call(env, "post", f"/mailboxes/{box}/sync", json={}).status_code == 200
    r = call(env, "post", f"/mailboxes/{box}/actions", json={"ops": [{"op": "archive", "message_ids": [mid]}]})
    assert r.status_code in (403, 409), r.text
    assert call(env, "patch", f"/mailboxes/{box}", json={"mode": "live"}).json()["error"]["code"] == "mail.file_readonly"
    assert call(env, "patch", f"/mailboxes/{box}", json={"send_enabled": True}).json()["error"]["code"] == "mail.file_readonly"
    assert call(env, "post", f"/mailboxes/{box}/backfill", json={}).json()["error"]["code"] == "mail.file_readonly"
    # the mail worker leaves it alone
    import asyncio

    from assist.mailclient import worker
    assert asyncio.run(worker.run_pass(["erin"])) == []


def test_running_it_again_over_the_same_file_stores_nothing_twice_and_adds_to_the_same_archive(env):
    _u, first = run_import(env, ARCHIVE)
    box = first["mailbox"]
    uid = upload(env, ARCHIVE)
    call(env, "post", f"/import/uploads/{uid}/plan", json={"mailbox": box})
    j = wait_phase(env, uid, "planned")
    assert j["report"]["new"] == 0 and j["report"]["duplicate_in_store"] == 3
    call(env, "post", f"/import/uploads/{uid}/start", json={"confirm_token": j["confirm_token"]})
    done = wait_phase(env, uid, "done")
    assert done["mailbox"] == box and done["report"]["new"] == 0
    more = mbox(raw("b1", "Another one", day(9)))
    uid = upload(env, more)
    call(env, "post", f"/import/uploads/{uid}/plan", json={"mailbox": box})
    j = wait_phase(env, uid, "planned")
    call(env, "post", f"/import/uploads/{uid}/start", json={"confirm_token": j["confirm_token"]})
    wait_phase(env, uid, "done")
    assert len(call(env, "get", "/mailboxes").json()["mailboxes"]) == 1
    assert len(call(env, "get", f"/inbox?account={box}").json()["items"]) == 4
    uid = upload(env, more)
    r = call(env, "post", f"/import/uploads/{uid}/plan", json={"mailbox": "file-0000000000"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "mail.mailbox"


def test_a_mailbox_of_another_person_cannot_be_the_target(env):
    _u, first = run_import(env, ARCHIVE)
    uid = upload(env, ARCHIVE, tok="sbmcp_frank")
    r = call(env, "post", f"/import/uploads/{uid}/plan", "sbmcp_frank", json={"mailbox": first["mailbox"]})
    assert r.status_code == 404
    assert call(env, "get", "/mailboxes", "sbmcp_frank").json()["mailboxes"] == []
    assert call(env, "get", f"/mailboxes/{first['mailbox']}/messages", "sbmcp_frank").status_code == 404


def test_cancel_takes_effect_between_batches_and_a_rerun_finishes_the_job(env, monkeypatch):
    monkeypatch.setattr(I, "BATCH", 2)
    data = mbox(*[raw(f"c{i}", f"Subject {i}", day(i)) for i in range(10)])
    uid = upload(env, data)
    call(env, "post", f"/import/uploads/{uid}/plan", json={})
    j = wait_phase(env, uid, "planned")
    calls = []
    real = V.verdict_of

    def verdict(e, box):
        if not calls:
            calls.append(1)
            assert call(env, "post", f"/import/uploads/{uid}/cancel").status_code == 200       # the person presses «stop» mid-run
        return real(e, box)
    monkeypatch.setattr(V, "verdict_of", verdict)
    call(env, "post", f"/import/uploads/{uid}/start", json={"confirm_token": j["confirm_token"], "label": "Ten"})
    c = wait_phase(env, uid, "canceled")
    assert c["report"]["stopped"] == "canceled" and 0 < c["report"]["new"] < 10 and c["resumable"]
    box = c["mailbox"]
    got = len(call(env, "get", f"/inbox?account={box}").json()["items"])
    assert got == c["report"]["new"]
    monkeypatch.setattr(V, "verdict_of", real)
    call(env, "post", f"/import/uploads/{uid}/plan", json={"mailbox": box})
    j = wait_phase(env, uid, "planned")
    assert j["report"]["new"] == 10 - got and j["report"]["duplicate_in_store"] == got
    call(env, "post", f"/import/uploads/{uid}/start", json={"confirm_token": j["confirm_token"]})
    d = wait_phase(env, uid, "done")
    assert len(call(env, "get", f"/inbox?account={box}").json()["items"]) == 10 and d["mailbox"] == box


def test_cancel_with_nothing_running_is_a_409(env):
    uid = upload(env, ARCHIVE)
    r = call(env, "post", f"/import/uploads/{uid}/cancel")
    assert r.status_code == 409 and r.json()["error"]["code"] == "import.not_running"


def test_a_canceled_first_run_leaves_no_empty_archive_behind(env, monkeypatch):
    uid = upload(env, ARCHIVE)
    call(env, "post", f"/import/uploads/{uid}/plan", json={})
    j = wait_phase(env, uid, "planned")
    real, seen = I.to_envelope, []

    def read(item):
        seen.append(1)
        if len(seen) == 3:                                                  # «stop» arrives before the first batch was stored
            assert call(env, "post", f"/import/uploads/{uid}/cancel").status_code == 200
        return real(item)
    monkeypatch.setattr(I, "to_envelope", read)
    call(env, "post", f"/import/uploads/{uid}/start", json={"confirm_token": j["confirm_token"]})
    c = wait_phase(env, uid, "canceled")
    assert c["report"]["new"] == 3 and c["report"]["stopped"] == "canceled"
    assert call(env, "get", "/mailboxes").json()["mailboxes"] == []


def test_one_live_import_per_person(env):
    uid = upload(env, ARCHIVE)
    import threading
    F._LIVE[("erin", "u0000000000000000")] = threading.Event()
    r = call(env, "post", f"/import/uploads/{uid}/plan", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "import.busy" and r.json()["job_id"] == "u0000000000000000"
    F._LIVE.pop(("erin", "u0000000000000000"))
    assert call(env, "post", f"/import/uploads/{uid}/plan", json={}).status_code == 200
    wait_phase(env, uid, "planned")


def test_a_job_the_process_died_with_is_interrupted_and_can_be_run_again(env):
    uid = upload(env, ARCHIVE)
    m = F._read("erin", uid)
    m["phase"] = "running"
    F._save("erin", uid, m)                                               # a restart: «running» with no thread behind it
    j = call(env, "get", f"/import/uploads/{uid}").json()
    assert j["phase"] == "interrupted" and j["error"] == "import.interrupted" and j["resumable"]
    assert call(env, "post", f"/import/uploads/{uid}/plan", json={}).status_code == 200
    wait_phase(env, uid, "planned")


def test_deleting_the_archive_removes_it_from_the_list(env):
    _u, j = run_import(env, ARCHIVE)
    box = j["mailbox"]
    r = env.request("DELETE", f"/v1/mail/mailboxes/{box}/data", headers=bearer("sbmcp_erin"), json={"confirm": "Old mail"})
    assert r.status_code == 200, r.text
    assert call(env, "get", "/mailboxes").json()["mailboxes"] == []


def test_the_flag_off_hides_existing_archives_without_deleting_them(env, monkeypatch):
    run_import(env, ARCHIVE)
    monkeypatch.delenv("MAIL_IMPORT_ENABLED")
    assert call(env, "get", "/mailboxes").json()["mailboxes"] == []


# ── privacy ───────────────────────────────────────────────────────────────────

def test_no_subject_address_name_or_path_in_any_response_error_or_log(env, caplog, tmp_path):
    caplog.set_level(logging.DEBUG)
    seen = []
    orig = env.request

    def spy(*a, **kw):
        r = orig(*a, **kw)
        seen.append(r.text)
        return r
    env.request = spy
    secret_name = "my-very-private-filename-ZEBRA.mbox"
    uid = upload(env, ARCHIVE, name=secret_name)
    call(env, "post", f"/import/uploads/{uid}/plan", json={})
    j = wait_phase(env, uid, "planned")
    call(env, "post", f"/import/uploads/{uid}/start", json={"confirm_token": j["confirm_token"], "label": "Archive"})
    done = wait_phase(env, uid, "done")
    call(env, "get", "/import")
    call(env, "get", f"/import/uploads/{uid}")
    call(env, "put", f"/import/uploads/{uid}/chunk?offset=0", content=b"x")                       # an error body too
    blob = "\n".join(seen) + "\n" + caplog.text + json.dumps(done)
    for canary in (CANARY_SUBJ, CANARY_ADDR, CANARY_BODY, "ZEBRA", "Dinner on Friday", str(tmp_path), "ann@example.test"):
        assert canary not in blob, canary
    meta = open(next(os.path.join(d, f) for d, _s, fs in os.walk(tmp_path / "store") for f in fs if f == "meta.json")).read()
    assert "ZEBRA" not in meta


# ── what a fast test cannot see: time, resume without saying the archive, a delete mid-run, a real chunk, a full disk ──

def test_an_archive_never_goes_stale_however_long_ago_it_was_imported(env):
    _u, j = run_import(env, ARCHIVE)
    st = V._STORES[("erin", j["mailbox"])]
    assert V.status_of(st, now=time.time() + 400 * 86400)["health"] == {"level": "ok", "code": "ok"}
    got = call(env, "get", f"/mailboxes/{j['mailbox']}/changes").json()
    assert got["status"]["health"]["code"] == "ok" and got["status"]["state"] == "idle"


def test_resuming_a_canceled_import_without_naming_the_archive_goes_on_into_the_same_one(env, monkeypatch):
    monkeypatch.setattr(I, "BATCH", 2)
    data = mbox(*[raw(f"r{i}", f"Subject {i}", day(i)) for i in range(8)])
    uid = upload(env, data)
    call(env, "post", f"/import/uploads/{uid}/plan", json={})
    j = wait_phase(env, uid, "planned")
    real, calls = V.verdict_of, []

    def verdict(e, box):
        if not calls:
            calls.append(1)
            call(env, "post", f"/import/uploads/{uid}/cancel")
        return real(e, box)
    monkeypatch.setattr(V, "verdict_of", verdict)
    call(env, "post", f"/import/uploads/{uid}/start", json={"confirm_token": j["confirm_token"], "label": "Eight"})
    c = wait_phase(env, uid, "canceled")
    box, stored = c["mailbox"], c["report"]["new"]
    monkeypatch.setattr(V, "verdict_of", real)
    call(env, "post", f"/import/uploads/{uid}/plan", json={})              # the web client does NOT name the archive again
    j = wait_phase(env, uid, "planned")
    assert j["mailbox"] == box and j["report"]["duplicate_in_store"] == stored and j["report"]["new"] == 8 - stored
    call(env, "post", f"/import/uploads/{uid}/start", json={"confirm_token": j["confirm_token"]})
    assert wait_phase(env, uid, "done")["mailbox"] == box
    assert [b["id"] for b in call(env, "get", "/mailboxes").json()["mailboxes"]] == [box]


def test_an_archive_cannot_be_deleted_while_an_import_writes_to_it(env):
    import threading
    _u, first = run_import(env, ARCHIVE)
    box = first["mailbox"]
    uid = upload(env, ARCHIVE)
    call(env, "post", f"/import/uploads/{uid}/plan", json={"mailbox": box})
    wait_phase(env, uid, "planned")
    F._LIVE[("erin", uid)] = threading.Event()                              # a check or import of this job is running
    r = env.request("DELETE", f"/v1/mail/mailboxes/{box}/data", headers=bearer("sbmcp_erin"), json={"confirm": "Old mail"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "import.busy"
    F._LIVE.pop(("erin", uid))
    r = env.request("DELETE", f"/v1/mail/mailboxes/{box}/data", headers=bearer("sbmcp_erin"), json={"confirm": "Old mail"})
    assert r.status_code == 200


def test_a_real_8_mib_chunk_goes_through_the_app(env):
    size = 8 * 1024 * 1024
    r = call(env, "post", "/import/uploads", json={"filename": "big.mbox", "size": size + 10}).json()
    assert r["chunk_bytes"] == size
    body = b"x" * size
    got = call(env, "put", f"/import/uploads/{r['id']}/chunk?offset=0", content=body)
    assert got.status_code == 200 and got.json()["offset"] == size
    assert call(env, "put", f"/import/uploads/{r['id']}/chunk?offset={size}", content=b"y" * 10).json()["phase"] == "uploaded"


def test_the_disk_guard_also_holds_while_the_file_arrives(env, monkeypatch):
    import shutil
    uid = call(env, "post", "/import/uploads", json={"filename": "a.mbox", "size": 5000}).json()["id"]
    assert call(env, "put", f"/import/uploads/{uid}/chunk?offset=0", content=b"x" * 1000).status_code == 200
    real = shutil.disk_usage
    monkeypatch.setattr(shutil, "disk_usage", lambda p: real(p)._replace(free=500))
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    r = call(env, "put", f"/import/uploads/{uid}/chunk?offset=1000", content=b"x" * 1000)
    assert r.status_code == 507 and r.json()["error"]["code"] == "import.no_space"
    r = call(env, "post", "/import/uploads", json={"filename": "b.mbox", "size": 10_000})
    assert r.status_code == 507 and r.json()["error"]["code"] == "import.no_space"


def test_an_archive_has_no_address_to_compose_from(env):
    _u, j = run_import(env, ARCHIVE)
    box = j["mailbox"]
    mid = call(env, "get", f"/mailboxes/{box}/messages").json()["items"][0]["id"]
    r = call(env, "post", f"/mailboxes/{box}/compose", json={"mode": "reply", "message_id": mid})
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.file_readonly"
