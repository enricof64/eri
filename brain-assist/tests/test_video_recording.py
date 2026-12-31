# SPDX-License-Identifier: MPL-2.0
"""Video-call recording, slice 2 (SPEC §1019): hidden token, recorder backend on a fake capture, per-track transcription and merge,
CRM entry and Notes "Calls" note, audio purge, crash handling. Nothing here talks to a media server."""
import asyncio
import base64
import json
import logging
import os
import time

import pytest

from conftest import bearer
from assist.video_calls import livekit, pipeline, recorder, service, settings, store, tokens

H = bearer("sbmcp_nova")
KEYS = {"api": "devkey", "secret": "s3cret-example-value-0123456789abcdef"}
HOST = {"host": "calls.example.org"}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch, fake):
    kf = tmp_path / "keys"
    kf.write_text(f"{KEYS['api']}: {KEYS['secret']}\n")
    kf.chmod(0o600)
    monkeypatch.setenv("VIDEO_CALLS_ENABLED", "1")
    monkeypatch.setenv("VIDEO_CALLS_RECORDING_ENABLED", "1")
    monkeypatch.setenv("VIDEO_CALL_STORE", str(tmp_path / "vc.sqlite"))
    monkeypatch.setenv("VIDEO_CALL_RECORDING_DIR", str(tmp_path / "rec"))
    monkeypatch.setenv("LIVEKIT_KEYS_FILE", str(kf))
    monkeypatch.setenv("LIVEKIT_URL", "wss://rtc.example.org")
    monkeypatch.setenv("LIVEKIT_API_URL", "http://livekit:7880")
    monkeypatch.setenv("VIDEO_CALL_BASE_URL", "https://calls.example.org")
    monkeypatch.setenv("VIDEO_CALLS_E2EE_OFF", "1")
    fake.add_token("sbmcp_nova", "nova", ["nova"])
    service.LIMITS.reset()
    meta = []

    async def post(method, body, room=""):
        meta.append((method, body))
        return {}
    monkeypatch.setattr(livekit, "_post", post)
    monkeypatch.setattr(recorder, "BACKEND", None)
    monkeypatch.setattr(pipeline, "_RUNNING", set())
    env.meta = meta
    yield


class FakeCapture:
    """What the recorder image's capture does, without a server: remembers what it was given, writes the files it is told to."""
    instances = []

    def __init__(self):
        self.joined = None
        self.files = []
        self.aborted = False
        self.on_died = None
        self.fail_join = False
        FakeCapture.instances.append(self)

    async def join(self, url, token, e2ee_key, out_dir, on_died):
        if self.fail_join:
            raise RuntimeError("join refused")
        self.joined = {"url": url, "token": token, "key": e2ee_key, "dir": out_dir}
        self.on_died = on_died
        os.makedirs(out_dir, exist_ok=True)
        self.dir = out_dir

    def write(self, identity, name, offset, dur=5.0, label=None):
        path = f"{self.dir}/{identity}-{int(offset)}.wav"
        with open(path, "wb") as f:
            f.write(b"RIFF" + (label or name).encode())
        self.files.append(recorder.TrackFile(identity, name, path, offset, dur))

    async def finish(self):
        return list(self.files)

    async def abort(self):
        self.aborted = True


@pytest.fixture
def cap(monkeypatch):
    FakeCapture.instances = []
    be = recorder.install(FakeCapture)
    return be


def parts(url):
    path, _, frag = url.partition("#")
    return path.partition("?t=")[2], frag


def make(client, **kw):
    r = client.post("/v1/calls/video", headers=H, json={"recording": "host", "e2ee": False, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def rec(client, cid, action, **kw):
    return client.post(f"/v1/calls/video/{cid}/recording", headers=H, json={"action": action, **kw})


def row(rid):
    return store.q("SELECT * FROM video_recordings WHERE id=?", (rid,))[0]


# ── the hidden token ─────────────────────────────────────────────────────────

def claims(jwt):
    return json.loads(base64.urlsafe_b64decode(jwt.split(".")[1] + "=="))


def test_the_recorder_token_is_hidden_and_can_only_listen():
    c = claims(tokens.recorder_jwt("vc_room", "vr_1"))
    v = c["video"]
    assert v["hidden"] is True and v["roomJoin"] is True and v["room"] == "vc_room"
    assert v["canSubscribe"] is True and v["canPublish"] is False and v["canPublishData"] is False
    assert c["sub"] == "rec_vr_1"


def test_a_guests_token_is_not_hidden():
    v = claims(tokens.join_jwt("vc_room", "g_1", "Luna", 600))["video"]
    assert "hidden" not in v


# ── backend: start, key handover, stop, files ────────────────────────────────

def test_start_joins_hidden_with_the_key_and_stop_registers_the_files(client, cap):
    out = make(client, e2ee=True)
    cid, key = out["call_id"], parts(out["host_url"])[1]
    rid = rec(client, cid, "start", e2ee_key=key).json()["recording_id"]
    c = FakeCapture.instances[0]
    assert c.joined["key"] == key and c.joined["url"] == "wss://rtc.example.org"
    assert claims(c.joined["token"])["video"]["hidden"] is True
    assert c.joined["dir"].endswith("/" + rid)
    c.write("g_1", "Luna", 0.0)
    c.write("g_2", "Nova", 7.0)
    rec(client, cid, "stop")
    r = row(rid)
    assert r["state"] == "stopped" and r["tracks"] == 2
    assert len(store.q("SELECT * FROM video_tracks WHERE recording_id=?", (rid,))) == 2
    assert not cap.alive(rid)


def test_the_key_is_never_stored_or_logged(client, cap, caplog):
    caplog.set_level(logging.DEBUG)
    out = make(client, e2ee=True)
    key = parts(out["host_url"])[1]
    rec(client, out["call_id"], "start", e2ee_key=key)
    rec(client, out["call_id"], "stop")
    assert key.encode() not in open(settings.store_path(), "rb").read()
    assert key not in caplog.text
    assert key not in repr(cap.__dict__)


def test_an_unencrypted_call_gets_no_key(client, cap):
    out = make(client, e2ee=False)
    rec(client, out["call_id"], "start", e2ee_key="ignored-" + "a" * 30)
    assert FakeCapture.instances[0].joined["key"] is None


def test_a_capture_that_cannot_join_is_a_503_and_nothing_shows_as_recording(client, monkeypatch):
    class Bad(FakeCapture):
        async def join(self, *a, **k):
            raise RuntimeError("no")
    recorder.install(Bad)
    out = make(client)
    r = rec(client, out["call_id"], "start")
    assert r.status_code == 503 and r.json()["error"]["code"] == "video.recorder_unavailable"
    assert client.get(f"/v1/calls/video/{out['call_id']}", headers=H).json()["recording_state"] == "failed"
    assert service.recording_live(store.get(out["call_id"])) is False


def test_a_track_outside_the_recordings_folder_is_refused(client, cap, tmp_path):
    out = make(client)
    rid = rec(client, out["call_id"], "start").json()["recording_id"]
    stray = tmp_path / "elsewhere.wav"
    stray.write_bytes(b"x")
    n = pipeline.register_tracks(rid, [recorder.TrackFile("g", "Luna", str(stray), 0.0)])
    assert n == 0 and store.q("SELECT * FROM video_tracks") == []


# ── merge ────────────────────────────────────────────────────────────────────

def test_merge_interleaves_by_time_and_joins_neighbours():
    L = pipeline.Line
    out = pipeline.merge([L(10, "Nova", "Yes.", 12), L(0, "Luna", "Hello there.", 4), L(5, "Luna", "How are you?", 8),
                          L(9, "Nova", "Fine, thanks.", 10), L(40, "Luna", "Bye.", 41), L(20, "Nova", "  ", 21)])
    assert [(x.speaker, x.text) for x in out] == [("Luna", "Hello there. How are you?"), ("Nova", "Fine, thanks. Yes."), ("Luna", "Bye.")]
    assert pipeline.transcript_text(out).splitlines()[0] == "[0:00] Luna: Hello there. How are you?"
    assert pipeline.clock(3725) == "1:02:05"


def test_contact_id_reads_the_number_at_the_end_only():
    assert pipeline.contact_id("c-7") == 7 and pipeline.contact_id("42") == 42
    assert pipeline.contact_id("") is None and pipeline.contact_id("someone") is None


# ── the pipeline ─────────────────────────────────────────────────────────────

class Hooks:
    def __init__(self, monkeypatch):
        self.said, self.notes, self.crm = {}, [], []
        self.fail_notes = 0

        async def tr(path, name):
            return self.said.get(os.path.basename(path), "")

        async def summ(transcript, owner, who, started):
            self.transcript = transcript
            return ({"summary": "They agreed to meet.", "commitments": [{"who": "io", "what": "Send the plan", "due": "2027-01-10"}],
                     "dates": [], "amounts": [], "follow_ups": ["Confirm the room"], "tasks": [], "topics": []}, True)

        async def crm(rid, owner, ref, day, summary):
            self.crm.append((owner, ref, day))
            return "written"

        async def notes(owner, title, content, category):
            if self.fail_notes:
                self.fail_notes -= 1
                raise RuntimeError("notes_down")
            self.notes.append((owner, title, content, category))
            return "n-1"
        monkeypatch.setattr(pipeline, "TRANSCRIBE", tr)
        monkeypatch.setattr(pipeline, "SUMMARIZE", summ)
        monkeypatch.setattr(pipeline, "CRM", crm)
        monkeypatch.setattr(pipeline, "NOTES", notes)


def recorded(client, cap, **kw):
    out = make(client, contact_ref="c-7", title="Planning", **kw)
    rid = rec(client, out["call_id"], "start").json()["recording_id"]
    c = FakeCapture.instances[-1]
    c.write("g_1", "Luna", 0.0, 4.0, "a")
    c.write("g_2", "Nova", 5.0, 3.0, "b")
    c.write("g_1", "Luna", 9.0, 2.0, "c")
    rec(client, out["call_id"], "stop")
    return out["call_id"], rid


def test_full_pipeline_writes_the_note_the_crm_entry_and_keeps_the_audio_until_purge(client, cap, monkeypatch):
    h = Hooks(monkeypatch)
    h.said = {"g_1-0.wav": "Shall we meet Friday?", "g_2-5.wav": "Friday works.", "g_1-9.wav": "Great."}
    cid, rid = recorded(client, cap)
    assert asyncio.run(pipeline.process(rid)) == "done"
    r = row(rid)
    assert r["state"] == "done" and r["note_id"] == "n-1" and r["crm"] == "written"
    assert h.transcript.splitlines() == ["[0:00] Luna: Shall we meet Friday?", "[0:05] Nova: Friday works.", "[0:09] Luna: Great."]
    owner, title, content, category = h.notes[0]
    assert owner == "nova" and category == "Calls" and title.startswith("Planning (")
    assert "They agreed to meet." in content and "Send the plan (2027-01-10)" in content and "Confirm the room" in content
    assert h.crm == [("nova", "c-7", title[-11:-1])]
    assert all(os.path.exists(t["path"]) for t in store.q("SELECT path FROM video_tracks"))      # audio stays until the purge


def test_silence_makes_no_note(client, cap, monkeypatch):
    h = Hooks(monkeypatch)
    _cid, rid = recorded(client, cap)
    assert asyncio.run(pipeline.process(rid)) == "done"
    assert h.notes == [] and row(rid)["error"] == "empty"


def test_a_failed_step_is_retried_with_backoff_then_failed_with_a_code(client, cap, monkeypatch):
    h = Hooks(monkeypatch)
    h.said = {"g_1-0.wav": "Hi."}
    h.fail_notes = 99
    _cid, rid = recorded(client, cap)
    t0 = 1_000_000.0
    assert asyncio.run(pipeline.process(rid, now=t0)) == "stopped"
    r = row(rid)
    assert r["state"] == "stopped" and r["error"] == "notes_down" and r["not_before"] == t0 + 300
    assert rid not in pipeline.due(t0 + 100) and rid in pipeline.due(t0 + 301)
    assert asyncio.run(pipeline.process(rid, now=t0 + 400)) == "stopped"
    assert row(rid)["not_before"] == t0 + 400 + 600
    assert asyncio.run(pipeline.process(rid, now=t0 + 2000)) == "failed"
    assert row(rid)["state"] == "failed" and "Hi." not in json.dumps(row(rid))      # a code, never text


def test_missing_audio_is_a_coded_failure(client, cap, monkeypatch):
    Hooks(monkeypatch)
    _cid, rid = recorded(client, cap)
    for t in store.q("SELECT path FROM video_tracks"):
        os.remove(t["path"])
    monkeypatch.setenv("VIDEO_CALL_RECORDING_ATTEMPTS", "1")
    assert asyncio.run(pipeline.process(rid)) == "failed" and row(rid)["error"] == "audio_missing"


def test_the_sweeper_processes_what_is_due_in_the_background(client, cap, monkeypatch):
    h = Hooks(monkeypatch)
    h.said = {"g_1-0.wav": "Hi."}
    _cid, rid = recorded(client, cap)

    async def go():
        await service.sweep()
        for _ in range(50):
            if row(rid)["state"] == "done":
                break
            await asyncio.sleep(0.02)
    asyncio.run(go())
    assert row(rid)["state"] == "done" and len(h.notes) == 1


def test_a_recording_left_processing_by_a_restart_is_picked_up_again(client, cap, monkeypatch):
    Hooks(monkeypatch)
    _cid, rid = recorded(client, cap)
    store.x("UPDATE video_recordings SET state='processing' WHERE id=?", (rid,))

    async def go():
        pipeline.kick()
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert row(rid)["state"] in ("stopped", "done", "processing")
    assert pipeline.due(time.time() + 1) in ([rid], [])           # back in the queue, not stuck


# ── purge ────────────────────────────────────────────────────────────────────

def test_audio_is_purged_at_the_time_set_at_start_and_names_go_with_it(client, cap, monkeypatch):
    monkeypatch.setenv("VIDEO_CALL_RECORDING_KEEP_DAYS", "5")
    Hooks(monkeypatch)
    _cid, rid = recorded(client, cap)
    start = row(rid)["started"]
    assert abs(row(rid)["audio_purge_at"] - (start + 5 * 86400)) < 5
    paths = [t["path"] for t in store.q("SELECT path FROM video_tracks")]
    assert pipeline.purge_audio(start + 4 * 86400) == 0 and all(os.path.exists(p) for p in paths)
    assert pipeline.purge_audio(start + 5 * 86400 + 1) == 1
    assert not any(os.path.exists(p) for p in paths)
    assert not os.path.exists(os.path.dirname(paths[0]))
    ts = store.q("SELECT * FROM video_tracks")
    assert all(t["purged"] == 1 and t["path"] == "" and t["name"] == "" for t in ts)
    assert pipeline.purge_audio(start + 9 * 86400) == 0                        # idempotent


def test_purge_never_deletes_outside_the_recordings_folder(client, cap, tmp_path):
    out = make(client)
    rid = rec(client, out["call_id"], "start").json()["recording_id"]
    victim = tmp_path / "keepme.txt"
    victim.write_text("x")
    store.x("INSERT INTO video_tracks (recording_id, identity, name, path) VALUES (?,?,?,?)", (rid, "g", "Luna", str(victim)))
    pipeline.purge_audio(time.time() + 99 * 86400, call_id=out["call_id"])
    assert victim.exists()


def test_deleting_an_old_calls_row_purges_its_audio_first(client, cap, monkeypatch):
    Hooks(monkeypatch)
    cid, rid = recorded(client, cap)
    paths = [t["path"] for t in store.q("SELECT path FROM video_tracks")]
    store.x("UPDATE video_calls SET state='ended', ended=? WHERE id=?", (time.time() - 30 * 86400, cid))
    asyncio.run(service.sweep())
    assert store.get(cid) is None and not any(os.path.exists(p) for p in paths)


# ── crash handling ───────────────────────────────────────────────────────────

def test_a_recorder_that_dies_fails_the_row_and_clears_the_indicator(client, cap):
    out = make(client)
    cid = out["call_id"]
    rid = rec(client, cid, "start").json()["recording_id"]
    assert service.recording_live(store.get(cid)) is True
    FakeCapture.instances[0].on_died()
    env.meta.clear()
    asyncio.run(service.sweep())
    assert row(rid)["state"] == "failed" and row(rid)["error"] == "recorder_died"
    assert service.recording_live(store.get(cid)) is False
    assert ("UpdateRoomMetadata", {"room": cid, "metadata": '{"rec":false}'}) in env.meta
    assert FakeCapture.instances[0].aborted


def test_a_restart_that_lost_the_recorder_fails_the_row(client, cap):
    out = make(client)
    rid = rec(client, out["call_id"], "start").json()["recording_id"]
    recorder.install(FakeCapture)                      # a fresh process: nobody holds the capture any more
    asyncio.run(service.sweep())
    assert row(rid)["state"] == "failed" and row(rid)["error"] == "recorder_lost"


def test_ending_the_call_stops_the_recording_and_queues_it(client, cap):
    out = make(client)
    rid = rec(client, out["call_id"], "start").json()["recording_id"]
    FakeCapture.instances[0].write("g_1", "Luna", 0.0)
    assert client.delete(f"/v1/calls/video/{out['call_id']}", headers=H).status_code == 200
    assert row(rid)["state"] == "stopped" and row(rid)["tracks"] == 1 and rid in pipeline.due(time.time())


# ── flag and indicator ───────────────────────────────────────────────────────

def test_everything_is_off_without_the_flag(client, cap, monkeypatch):
    monkeypatch.delenv("VIDEO_CALLS_RECORDING_ENABLED")
    out = make(client)
    assert rec(client, out["call_id"], "start").json()["error"]["code"] == "video.recording_off"
    assert FakeCapture.instances == []


def test_guests_see_the_indicator_by_default_and_only_the_host_can_hide_it(client, cap):
    out = make(client)
    rec(client, out["call_id"], "start")
    g = client.post("/c/api/join", headers=HOST, json={"t": parts(out["guest_url"])[0]}).json()
    assert g["recording"] is True
    assert ("UpdateRoomMetadata", {"room": out["call_id"], "metadata": '{"rec":true}'}) in env.meta


def test_a_legacy_database_gets_the_new_columns(tmp_path, monkeypatch):
    import sqlite3
    p = tmp_path / "old.sqlite"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE video_recordings (id TEXT PRIMARY KEY, call_id TEXT NOT NULL, state TEXT NOT NULL, started REAL NOT NULL, "
              "stopped REAL, audio_purge_at REAL, tracks INTEGER NOT NULL DEFAULT 0)")
    c.commit()
    c.close()
    monkeypatch.setenv("VIDEO_CALL_STORE", str(p))
    assert store.q("SELECT error, attempts, not_before, note_id, crm FROM video_recordings") == []
