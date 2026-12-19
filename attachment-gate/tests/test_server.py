# SPDX-License-Identifier: MPL-2.0
import pytest
from fastapi.testclient import TestClient

from attachment_gate import server
from brain_core.attachments.clamd import AvResult
from brain_core.attachments.pipeline import Pipeline
from brain_core.attachments.policy import Limits
from brain_core.attachments.inprocess import InProcessRunner
from brain_core.attachments.store import Store

H = {"Authorization": "Bearer test-token-not-real"}


def hdr(owner="alice", name="n.txt", sender="", extra=None):
    from urllib.parse import quote
    h = dict(H, **{"X-Attach-Owner": quote(owner, safe=""), "X-Attach-Name": quote(name, safe=""),
                   "X-Attach-Sender": quote(sender, safe="")})
    return {**h, **(extra or {})}


class Av:
    def __init__(self, status="clean"):
        self.status = status

    def scan(self, data):
        return AvResult(self.status)

    def ping(self):
        return self.status == "clean"


def client(tmp_path, av=None, limits=Limits()):
    pl = Pipeline(Store(str(tmp_path)), av or Av(), InProcessRunner(limits), limits)
    return TestClient(server.create_app(pl, token="test-token-not-real")), pl


def test_requires_a_token_to_start(tmp_path, monkeypatch):
    monkeypatch.delenv("ATTACH_GATE_TOKEN", raising=False)
    monkeypatch.delenv("ATTACH_GATE_TOKEN_FILE", raising=False)
    with pytest.raises(RuntimeError):
        server.create_app(Pipeline(Store(str(tmp_path)), Av(), InProcessRunner()))


def test_sandbox_image_is_mandatory(tmp_path):
    with pytest.raises(RuntimeError):
        server.build_pipeline({"ATTACH_STATE_DIR": str(tmp_path)})


def test_auth_is_enforced(tmp_path):
    c, _ = client(tmp_path)
    assert c.post("/v1/scan", content=b"hi", headers={"X-Attach-Owner": "alice"}).status_code == 401
    assert c.post("/v1/scan", content=b"hi", headers={"Authorization": "Bearer wrong",
                                                      "X-Attach-Owner": "alice"}).status_code == 401
    assert c.get("/v1/history", headers={"X-Attach-Owner": "alice"}).status_code == 401


def test_scan_delivers_wrapped_text(tmp_path):
    c, _ = client(tmp_path)
    r = c.post("/v1/scan", content=b"hello", headers=hdr(sender="bob@example.com")).json()
    assert r["verdict"] == "delivered" and "UNTRUSTED_ATTACHMENT" in r["text"] and "bob@example.com" in r["text"]


def test_scan_rejects_and_blocks(tmp_path):
    c, _ = client(tmp_path)
    r = c.post("/v1/scan", content=b"MZ\x90", headers=hdr(name="a.exe")).json()
    assert r["verdict"] == "rejected" and r["text"] == ""
    c2, _ = client(tmp_path / "b", av=Av("error"))
    r = c2.post("/v1/scan", content=b"hi", headers=hdr()).json()
    assert r["verdict"] == "blocked"


def test_owner_is_required_and_history_is_per_owner(tmp_path):
    c, _ = client(tmp_path)
    assert c.post("/v1/scan", content=b"hi", headers=H).status_code == 400          # no owner
    assert c.post("/v1/scan", content=b"hi", headers=hdr(owner=" ")).status_code == 400
    c.post("/v1/scan", content=b"one", headers=hdr())
    assert len(c.get("/v1/history", headers=hdr()).json()["items"]) == 1
    assert c.get("/v1/history", headers=hdr(owner="bob")).json()["items"] == []


def test_identifying_values_are_not_in_the_url(tmp_path):
    seen = []
    c, _ = client(tmp_path)
    r = c.post("/v1/scan", content=b"x", headers=hdr(owner="alice", name="a b.txt", sender="bob@example.com"))
    seen.append(str(r.request.url))
    assert "alice" not in seen[0] and "bob" not in seen[0] and "?" not in seen[0]


def test_oversize_is_refused_up_front(tmp_path):
    c, _ = client(tmp_path, limits=Limits(max_bytes=100))
    r = c.post("/v1/scan", content=b"x" * 500, headers=hdr())
    assert r.status_code == 413


def test_health_reports_av(tmp_path):
    c, _ = client(tmp_path)
    assert c.get("/health").json() == {"status": "ok"}
    c2, _ = client(tmp_path / "b", av=Av("error"))
    assert c2.get("/health").json() == {"status": "degraded"}


def test_channel_and_trust_headers_select_the_policy(tmp_path):
    c, pl = client(tmp_path)
    pl.trusted_mode = "av_only"
    h = lambda **k: hdr(extra={"X-Attach-Channel": "whatsapp", **k})   # noqa: E731
    r = c.post("/v1/scan", content=b"OggS" + b"\0" * 20,
               headers=h(**{"X-Attach-Media-Kind": "audio", "X-Attach-Mime": "audio/ogg", "X-Attach-Trust": "unknown"})).json()
    assert r["verdict"] == "rejected" and r["reason"] == "audio_not_supported"
    r = c.post("/v1/scan", content=b"OggS" + b"\0" * 20,
               headers=h(**{"X-Attach-Media-Kind": "audio", "X-Attach-Mime": "audio/ogg", "X-Attach-Trust": "trusted"})).json()
    assert r["verdict"] == "delivered" and r["mode"] == "av_only" and r["text"] == ""
    r = c.post("/v1/scan", content=b"hello", headers=hdr()).json()          # default channel is mail, a stranger
    assert r["mode"] == "sandbox"
    rows = c.get("/v1/history", headers=hdr()).json()["items"]
    assert {(x["channel"], x["trust"], x["mode"]) for x in rows} >= {("whatsapp", "trusted", "av_only"),
                                                                      ("mail", "unknown", "sandbox")}


def test_trusted_mail_sender_still_cannot_deliver_an_executable_or_archive(tmp_path):
    """av_only skips the sandbox, not the type allowlist: a trusted sender's .exe / zip is refused for mail."""
    c, pl = client(tmp_path)
    pl.trusted_mode = "av_only"
    h = lambda name: hdr(extra={"X-Attach-Trust": "trusted", "X-Attach-Name": name})   # noqa: E731
    for name, body in (("x.exe", b"MZ" + b"\0" * 60), ("a.zip", b"PK\x03\x04" + b"\0" * 60), ("n.txt", b"\x7fELF" + b"\0" * 60)):
        r = c.post("/v1/scan", content=body, headers=h(name)).json()
        assert r["verdict"] == "rejected", (name, r)
    r = c.post("/v1/scan", content=b"plain note", headers=h("n.txt")).json()      # a normal file is still av_only
    assert r["verdict"] == "delivered" and r["mode"] == "av_only" and r["kind"] == "text"


def test_share_channel_accepts_a_file_over_the_mail_cap_and_mail_still_413s(tmp_path):
    c, _ = client(tmp_path)
    big = b"x" * (Limits().max_bytes + 1)
    r = c.post("/v1/scan", content=big, headers=hdr(name="evidence.bin", extra={"X-Attach-Channel": "share"})).json()
    assert r["verdict"] == "delivered" and r["mode"] == "av_only"
    assert c.post("/v1/scan", content=big, headers=hdr(extra={"X-Attach-Channel": "mail"})).status_code == 413
    small = Limits(share_max_bytes=100)
    c2, _ = client(tmp_path, limits=small)
    assert c2.post("/v1/scan", content=b"x" * 101,
                   headers=hdr(extra={"X-Attach-Channel": "share"})).status_code == 413


def test_uploads_are_refused_before_buffering_when_too_many_are_in_flight(tmp_path):
    c, pl = client(tmp_path)
    c.app.state.inflight = 10 ** 6
    r = c.post("/v1/scan", content=b"hello", headers=hdr())
    assert r.status_code == 503
    c.app.state.inflight = 0
    assert c.post("/v1/scan", content=b"hello", headers=hdr()).status_code == 200
    assert c.app.state.inflight == 0


# -- streaming: the body goes to a spool on the state volume, never into one buffer --------------------------------

import asyncio  # noqa: E402
import hashlib  # noqa: E402
import os  # noqa: E402

from brain_core.attachments import body as bodymod  # noqa: E402


class StreamingAv(Av):
    """Takes the spooled body like the real clamd client does (`scan_body`), and reads it in chunks."""

    def __init__(self):
        super().__init__()
        self.seen = None

    def scan_body(self, body):
        h = hashlib.sha256()
        for chunk in body.chunks():
            h.update(chunk)
        self.seen = (body.in_memory, body.size, h.hexdigest())
        return AvResult("clean")


def spools(tmp_path):
    d = os.path.join(str(tmp_path), bodymod.SPOOL_DIR)
    return os.listdir(d) if os.path.isdir(d) else []


def test_a_large_share_upload_is_spooled_scanned_in_chunks_and_quarantined(tmp_path):
    av = StreamingAv()
    c, pl = client(tmp_path, av=av)
    data = os.urandom(1 << 20) * 30
    r = c.post("/v1/scan", content=data, headers=hdr(name="big.bin", extra={"X-Attach-Channel": "share"})).json()
    sha = hashlib.sha256(data).hexdigest()
    assert r["verdict"] == "delivered" and r["sha256"] == sha
    assert av.seen == (False, len(data), sha)                  # a spool file, not bytes in memory
    assert pl.store.has("alice", sha) and spools(tmp_path) == []


def test_body_over_the_cap_without_content_length_is_cut_and_not_kept(tmp_path):
    av = StreamingAv()
    c, pl = client(tmp_path, av=av, limits=Limits(share_max_bytes=1000))

    def gen():
        for _ in range(10):
            yield b"y" * 500
    r = c.post("/v1/scan", content=gen(), headers=hdr(extra={"X-Attach-Channel": "share"})).json()
    assert (r["verdict"], r["reason"]) == ("rejected", "too_large") and av.seen is None
    assert pl.store.history("alice")[0]["size"] == 1001        # read one byte past the cap, then stopped
    assert spools(tmp_path) == [] and not os.listdir(os.path.join(str(tmp_path), "quarantine"))


def _asgi_post(app, chunks, *, stall=False, channel="share"):
    """Drive the ASGI app by hand: `chunks` then either a client disconnect or (stall) nothing more."""
    headers = [(k.lower().encode(), v.encode()) for k, v in hdr(extra={"X-Attach-Channel": channel}).items()]
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": "/v1/scan", "raw_path": b"/v1/scan", "query_string": b"", "headers": headers,
             "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8795), "root_path": ""}
    msgs = [{"type": "http.request", "body": c, "more_body": True} for c in chunks]
    sent = []

    async def receive():
        if msgs:
            return msgs.pop(0)
        if stall:
            await asyncio.sleep(3600)
        return {"type": "http.disconnect"}

    async def send(m):
        sent.append(m)
    asyncio.run(app(scope, receive, send))
    return next((m["status"] for m in sent if m["type"] == "http.response.start"), None)


def test_client_disconnect_mid_upload_leaves_nothing_behind(tmp_path):
    av = StreamingAv()
    c, pl = client(tmp_path, av=av)
    status = _asgi_post(c.app, [b"z" * 65536] * 8)
    assert status == 400 and av.seen is None
    assert spools(tmp_path) == [] and pl.store.history("alice") == [] and c.app.state.inflight == 0
    assert not os.listdir(os.path.join(str(tmp_path), "quarantine"))


def test_a_stalled_upload_times_out(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTACH_UPLOAD_TIMEOUT_S", "0.3")
    av = StreamingAv()
    c, pl = client(tmp_path, av=av)
    assert _asgi_post(c.app, [b"z" * 1000], stall=True) == 408
    assert av.seen is None and spools(tmp_path) == [] and c.app.state.inflight == 0


def test_spools_left_by_a_crash_are_swept_at_start(tmp_path):
    leftover = bodymod.Spool(str(tmp_path))
    leftover.write(b"half an upload")
    client(tmp_path)
    assert not os.path.exists(leftover.path)


def test_identical_concurrent_uploads_are_all_answered(tmp_path):
    """Two people (or a retry) sending the same bytes at once must not trip over each other's quarantine copy."""
    from concurrent.futures import ThreadPoolExecutor
    c, pl = client(tmp_path, av=StreamingAv())
    data = os.urandom(1 << 20) * 4
    with ThreadPoolExecutor(4) as ex:
        codes = list(ex.map(lambda _: c.post("/v1/scan", content=data, headers=hdr(
            name="same.bin", extra={"X-Attach-Channel": "share"})).status_code, range(4)))
    assert codes == [200] * 4 and spools(tmp_path) == []


def test_bodies_waiting_for_a_slot_are_not_refused(tmp_path, monkeypatch):
    """`inflight` bounds uploads being RECEIVED; a received body that waits for a scan slot is on disk and is not
    counted, so a burst (several photos, a mail with many attachments) queues instead of getting 503."""
    from concurrent.futures import ThreadPoolExecutor
    import time as _t
    monkeypatch.setenv("ATTACH_MAX_PARALLEL", "1")
    monkeypatch.setenv("ATTACH_MAX_INFLIGHT", "2")

    class SlowAv(StreamingAv):
        def scan_body(self, body):
            _t.sleep(0.3)
            return super().scan_body(body)
    c, _ = client(tmp_path, av=SlowAv())
    def one(i):
        _t.sleep(0.05 * i)                                     # arrivals staggered: each body is in before the next
        return c.post("/v1/scan", content=b"note %d" % i, headers=hdr(extra={"X-Attach-Channel": "share"})).status_code
    with ThreadPoolExecutor(4) as ex:
        codes = list(ex.map(one, range(4)))
    assert codes == [200] * 4 and c.app.state.inflight == 0
