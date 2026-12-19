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
