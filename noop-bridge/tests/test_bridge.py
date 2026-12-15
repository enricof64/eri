# SPDX-License-Identifier: MPL-2.0
import json
import sqlite3
from pathlib import Path

import pytest

from noop_bridge import bridge
from noop_bridge.store import BridgeState, NoopStore

# Lo schema di noop_sync (noop_sync.py, Store.__init__) per le tabelle che il
# ponte legge. Se noop_sync lo cambia, questo test deve cambiare con lui.
NOOP_SYNC_SCHEMA = """
CREATE TABLE receiver_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE records (
    source_id TEXT NOT NULL, device_id TEXT NOT NULL, stream TEXT NOT NULL,
    key_json TEXT NOT NULL, data_json TEXT NOT NULL,
    selector_day TEXT, selector_ts INTEGER,
    PRIMARY KEY (source_id, device_id, stream, key_json));
CREATE INDEX records_window_ts ON records(source_id, device_id, stream, selector_ts);
"""

SRC, DEV = "3a3486dd-5030-4e17-a00d-a781399890f9", "strap-1"


class FakeNoopSync:
    def __init__(self, path: Path, state_id="11111111-1111-4111-8111-111111111111"):
        self.path = path
        with sqlite3.connect(path) as db:
            db.executescript(NOOP_SYNC_SCHEMA)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("INSERT INTO receiver_metadata VALUES('receiver_state_id',?)", (state_id,))

    def upsert(self, stream, key, data, day=None, ts=None):
        with sqlite3.connect(self.path) as db:
            db.execute(
                "INSERT INTO records VALUES(?,?,?,?,?,?,?) ON CONFLICT(source_id,device_id,stream,key_json) "
                "DO UPDATE SET data_json=excluded.data_json",
                (SRC, DEV, stream, json.dumps(key, sort_keys=True, separators=(",", ":")),
                 json.dumps(data), day, ts))

    def hr(self, ts, bpm):
        self.upsert("hrSample", {"ts": ts}, {"bpm": bpm}, ts=ts)


class FakeOW:
    def __init__(self, fail_after=None, retryable=True):
        self.payloads = []
        self.fail_after = fail_after
        self.retryable = retryable

    def post(self, payload):
        if self.fail_after is not None and len(self.payloads) >= self.fail_after:
            raise bridge.DeliveryError("HTTP 503", retryable=self.retryable)
        self.payloads.append(payload)

    def items(self, kind):
        return [x for p in self.payloads for x in p["data"][kind]]


@pytest.fixture
def env(tmp_path, monkeypatch):
    for v in ("WEARABLES_URL", "WEARABLES_TOKEN", "WEARABLES_USER_ID", "WEARABLES_OWNER", "BRAIN_DEFAULT_USER"):
        monkeypatch.delenv(v, raising=False)
    root = tmp_path / "noop"
    (root / "alice").mkdir(parents=True)
    noop = FakeNoopSync(root / "alice" / "noop_sync.sqlite3")
    s = bridge.Settings(data_root=root, state_path=tmp_path / "state" / "s.sqlite3",
                        heartbeat=tmp_path / "state" / "hb", hr_bucket_s=60, hr_days=0,
                        tz="Europe/Rome", brain_token="")
    return s, noop, BridgeState(s.state_path)


def _seed(noop):
    noop.upsert("dailyMetric", {"day": "2026-10-10"}, {"restingHr": 51, "avgHrv": 70.0, "steps": 9000},
                day="2026-10-10")
    noop.upsert("sleepSession", {"startTs": 1_760_050_000},
                {"endTs": 1_760_078_000, "userEdited": False,
                 "stagesJSON": json.dumps([{"start": 1_760_050_000, "end": 1_760_060_000, "stage": "light"},
                                           {"start": 1_760_060_000, "end": 1_760_078_000, "stage": "deep"}])},
                ts=1_760_050_000)
    noop.upsert("workout", {"startTs": 1_760_090_000, "sport": "Running"},
                {"endTs": 1_760_093_600, "source": "strap", "avgHr": 150}, ts=1_760_090_000)


def test_first_run_sends_everything_then_nothing(env):
    s, noop, state = env
    _seed(noop)
    ow = FakeOW()
    out = bridge.sync_user("alice", noop.path, {}, s, state, ow=ow)
    assert out == {"units": 3, "hr": 0}
    assert {r["type"] for r in ow.items("records")} == {"RESTING_HEART_RATE", "HEART_RATE_VARIABILITY",
                                                        "STEP_COUNT"}
    assert [r["stage"] for r in ow.items("sleep")] == ["in_bed", "light", "deep"]
    assert ow.items("workouts")[0]["type"] == "running"

    ow2 = FakeOW()
    assert bridge.sync_user("alice", noop.path, {}, s, state, ow=ow2) == {"units": 0, "hr": 0}
    assert ow2.payloads == []


def test_only_changed_rows_are_resent(env):
    s, noop, state = env
    _seed(noop)
    bridge.sync_user("alice", noop.path, {}, s, state, ow=FakeOW())
    noop.upsert("dailyMetric", {"day": "2026-10-10"}, {"restingHr": 49, "avgHrv": 70.0, "steps": 9000},
                day="2026-10-10")
    ow = FakeOW()
    assert bridge.sync_user("alice", noop.path, {}, s, state, ow=ow)["units"] == 1
    assert ow.items("sleep") == [] and ow.items("workouts") == []
    assert {r["type"]: r["value"] for r in ow.items("records")}["RESTING_HEART_RATE"] == 49


def test_failure_does_not_advance_state(env, monkeypatch):
    s, noop, state = env
    _seed(noop)
    monkeypatch.setattr(bridge, "CHUNK", 1)          # una richiesta per unità
    with pytest.raises(bridge.DeliveryError):
        bridge.sync_user("alice", noop.path, {}, s, state, ow=FakeOW(fail_after=1))
    assert len(state.sent_digests("alice")) == 1    # solo la prima richiesta è andata
    ow = FakeOW()
    assert bridge.sync_user("alice", noop.path, {}, s, state, ow=ow)["units"] == 2


def test_heart_rate_buckets_are_recomputed_whole(env):
    s, noop, state = env
    base = 1_760_000_040                              # secchio da 60 s che inizia a ...020
    noop.hr(base, 60)
    noop.hr(base + 5, 70)
    noop.hr(base + 200, 80)
    ow = FakeOW()
    assert bridge.sync_user("alice", noop.path, {}, s, state, ow=ow)["hr"] == 2
    vals = sorted(r["value"] for r in ow.items("records"))
    assert vals == [65.0, 80.0]
    first_id = min(ow.items("records"), key=lambda r: r["startDate"])["id"]

    # Arriva un campione tardivo nello stesso minuto: si rimanda il minuto intero.
    noop.hr(base + 10, 90)
    ow2 = FakeOW()
    assert bridge.sync_user("alice", noop.path, {}, s, state, ow=ow2)["hr"] == 1
    (rec,) = ow2.items("records")
    assert rec["value"] == 73.3 and rec["id"] == first_id


def test_heart_rate_disabled_and_age_limit(env):
    s, noop, state = env
    noop.hr(1_000, 60)
    s.hr_bucket_s = -1
    assert bridge.sync_user("alice", noop.path, {}, s, state, ow=FakeOW())["hr"] == 0
    s.hr_bucket_s, s.hr_days = 60, 1
    ow = FakeOW()
    assert bridge.sync_heart_rate("alice", NoopStore(noop.path), ow, state, bridge.ZoneInfo("UTC"),
                                  60, 1, now=10_000_000) == 0
    assert state.get("alice", "hr_rowid") == "1"     # visto e scartato, non riletto


def test_receiver_rotation_resets_progress(env):
    s, noop, state = env
    _seed(noop)
    bridge.sync_user("alice", noop.path, {}, s, state, ow=FakeOW())
    with sqlite3.connect(noop.path) as db:
        db.execute("UPDATE receiver_metadata SET value='22222222-2222-4222-8222-222222222222'")
    ow = FakeOW()
    assert bridge.sync_user("alice", noop.path, {}, s, state, ow=ow)["units"] == 3


def test_store_is_read_only(env):
    _s, noop, _state = env
    store = NoopStore(noop.path)
    with pytest.raises(sqlite3.OperationalError):
        with store._connect() as db:
            db.execute("DELETE FROM records")


def test_connections_registry_wins_and_env_fallback(env, monkeypatch):
    s, _noop, _state = env
    s.brain_token = "service-token"
    seen = {}

    def fetch(url, headers, timeout):
        seen["url"], seen["auth"] = url, headers["Authorization"]
        return {"users": {"Bob": {"url": "http://ow:8000", "token": "k2", "user_id": "u2"},
                          "nobody": {"url": "", "token": "", "user_id": ""}}}

    monkeypatch.setenv("WEARABLES_URL", "http://ow-env:8000")
    monkeypatch.setenv("WEARABLES_TOKEN", "k1")
    monkeypatch.setenv("WEARABLES_USER_ID", "u1")
    monkeypatch.setenv("WEARABLES_OWNER", "Alice")
    conns = bridge.wearables_connections(s, fetch=fetch)
    assert seen["url"].endswith("/v1/internal/connections/wearables")
    assert seen["auth"] == "Bearer service-token"
    assert set(conns) == {"alice", "bob"}
    assert conns["alice"]["user_id"] == "u1" and conns["bob"]["token"] == "k2"


def test_run_once_skips_users_without_connector(env, monkeypatch):
    s, noop, state = env
    _seed(noop)
    (s.data_root / "bob").mkdir()                     # cartella senza database: ignorata
    assert bridge.noop_databases(s) == {"alice": noop.path}
    assert bridge.run_once(s, state, fetch=lambda *a: {}) == {}


def test_run_once_backoff_on_failure(env, monkeypatch):
    s, noop, state = env
    _seed(noop)
    monkeypatch.setenv("WEARABLES_URL", "http://ow:8000")
    monkeypatch.setenv("WEARABLES_TOKEN", "k")
    monkeypatch.setenv("WEARABLES_USER_ID", "u")
    monkeypatch.setenv("WEARABLES_OWNER", "alice")
    s.wearables_bases = ("http://ow:8000",)

    def boom(*a, **kw):
        raise bridge.DeliveryError("HTTP 503", retryable=True)

    monkeypatch.setattr(bridge.OpenWearables, "post", boom)
    backoff = {}
    assert "error" in bridge.run_once(s, state, backoff)["alice"]
    assert "alice" in backoff
    assert bridge.run_once(s, state, backoff) == {}          # in pausa: non ci riprova subito


def test_open_wearables_client_status_handling():
    import io
    import urllib.error

    calls = []

    class Resp(io.BytesIO):
        status = 202

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(req, timeout):
        calls.append(req)
        return Resp(b"{}")

    ow = bridge.OpenWearables("http://ow:8000/", "secret", "u1", opener=opener)
    ow.post({"a": 1})
    assert calls[0].full_url == "http://ow:8000/api/v1/sdk/users/u1/sync"
    assert calls[0].get_header("X-open-wearables-api-key") == "secret"

    def http(code):
        def op(req, timeout):
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, None)
        return op

    with pytest.raises(bridge.DeliveryError) as e:
        bridge.OpenWearables("http://ow", "k", "u", opener=http(403)).post({})
    assert not e.value.retryable
    with pytest.raises(bridge.DeliveryError) as e:
        bridge.OpenWearables("http://ow", "k", "u", opener=http(502)).post({})
    assert e.value.retryable
    assert "secret" not in str(e.value)


# ── destinazioni: solo la base configurata, niente redirect ─────────────────

class _Recorder:
    """Server HTTP su loopback che registra le richieste e risponde `reply(path)`."""

    def __init__(self, reply):
        import http.server
        import threading

        self.seen = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def _any(self):
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                outer.seen.append((self.command, self.path, dict(self.headers)))
                code, headers = reply(self.path)
                self.send_response(code)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_POST = _any

            def log_message(self, *a):
                pass

        self.srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def test_redirect_to_another_origin_is_not_followed():
    other = _Recorder(lambda p: (200, {}))
    ow_srv = _Recorder(lambda p: (302, {"Location": other.url + "/steal"}))
    try:
        with pytest.raises(bridge.DeliveryError) as e:
            bridge.OpenWearables(ow_srv.url, "the-key", "u1").post({"a": 1})
        assert not e.value.retryable
        assert other.seen == []                      # la chiave non lascia l'origine
    finally:
        other.close()
        ow_srv.close()


def test_brain_registry_fetch_does_not_follow_redirects():
    other = _Recorder(lambda p: (200, {}))
    brain = _Recorder(lambda p: (307, {"Location": other.url + "/x"}))
    try:
        with pytest.raises(Exception):
            bridge._http_get_json(brain.url + "/v1/internal/connections/wearables",
                                  {"Authorization": "Bearer t"}, 5)
        assert other.seen == []
    finally:
        other.close()
        brain.close()


def test_user_id_cannot_escape_the_sync_path():
    ow = bridge.OpenWearables("http://ow:8000", "k", "../../admin?x=1#")
    assert ow.endpoint == "http://ow:8000/api/v1/sdk/users/..%2F..%2Fadmin%3Fx%3D1%23/sync"


@pytest.mark.parametrize("url,ok", [
    ("http://ow:8000", True),
    ("http://ow:8000/", True),
    ("HTTP://OW:8000", True),
    ("http://ow:8001", False),                       # altra porta
    ("https://ow:8000", False),                      # altro schema
    ("http://eri-brain-api:8050", False),                 # altro host
    ("http://ow:8000@eri-brain-api:8050", False),         # userinfo che maschera l'host
    ("http://user@ow:8000", False),
    ("file:///etc/passwd", False),
    ("", False),
])
def test_destination_must_match_configured_base(url, ok):
    assert bridge.allowed_destination(url, ("http://ow:8000",)) is ok


def test_base_with_path_prefix():
    bases = ("https://example.test/ow",)
    assert bridge.allowed_destination("https://example.test/ow/", bases)
    assert bridge.allowed_destination("https://example.test:443/ow/sub", bases)
    assert not bridge.allowed_destination("https://example.test/owned", bases)
    assert not bridge.allowed_destination("https://example.test/", bases)


def test_no_base_configured_refuses_everything():
    assert not bridge.allowed_destination("http://ow:8000", ())


def test_run_once_refuses_connector_url_outside_base(env, monkeypatch):
    s, noop, state = env
    _seed(noop)
    s.wearables_bases = ("http://ow:8000",)
    s.brain_token = "service-token"
    posted = []
    monkeypatch.setattr(bridge.OpenWearables, "post", lambda self, p: posted.append(self.endpoint))
    fetch = lambda *a: {"users": {"alice": {"url": "http://eri-brain-api:8050", "token": "k", "user_id": "u"}}}
    out = bridge.run_once(s, state, fetch=fetch)
    assert "error" in out["alice"] and posted == []


def test_bases_from_env(monkeypatch):
    monkeypatch.setenv("NOOP_BRIDGE_WEARABLES_BASE", " http://a:1 , https://b/x ")
    monkeypatch.setenv("WEARABLES_URL", "http://ignored:9")
    assert bridge._wearables_bases() == ("http://a:1", "https://b/x")
    monkeypatch.delenv("NOOP_BRIDGE_WEARABLES_BASE")
    assert bridge._wearables_bases() == ("http://ignored:9",)
    monkeypatch.delenv("WEARABLES_URL")
    assert bridge._wearables_bases() == ()


@pytest.mark.parametrize("url", [
    "https://example.test/ow/../admin",
    "https://example.test/ow/%2e%2e/admin",
    "https://example.test/ow/%2E%2E/admin",
    "https://example.test/ow/%252e%252e/admin",       # doppia codifica
    "https://example.test/ow/..%2fadmin",
    "https://example.test/ow/a%5c..%5cadmin",
    "https://example.test/ow/./x",
    "https://example.test/ow/x#frag",
    "https://example.test:8443/ow/x",
    "http://example.test/ow/x",
])
def test_destination_path_traversal_and_lookalikes_refused(url):
    assert not bridge.allowed_destination(url, ("https://example.test/ow",))


def test_destination_normalises_segments_not_strings():
    bases = ("https://example.test/ow",)
    assert bridge.allowed_destination("https://example.test/ow//v1//x", bases)
    assert bridge.allowed_destination("https://example.test/%6fw/x", bases)    # `o` codificata: stesso segmento
    assert not bridge.allowed_destination("https://example.test/ow-evil/x", bases)
    assert not bridge.allowed_destination("https://example.test/x", ("https://example.test/ow/../x",))


def test_store_uri_quotes_special_characters_in_path(tmp_path):
    d = tmp_path / "a?b#c%d"
    d.mkdir()
    p = d / "noop.db"
    sqlite3.connect(p).close()
    st = NoopStore(p)
    assert st._connect().execute("select 1").fetchone() == (1,)    # apre proprio quel file, in sola lettura
    with pytest.raises(sqlite3.OperationalError):
        st._connect().execute("create table t(x)")


def test_noop_databases_skips_symlinks_and_escapes(env, tmp_path):
    s, noop, state = env
    outside = tmp_path / "outside"
    outside.mkdir()
    sqlite3.connect(outside / s.db_name).close()
    (s.data_root / "evil").symlink_to(outside)                     # cartella-symlink fuori radice
    (s.data_root / "evil2").mkdir()
    (s.data_root / "evil2" / s.db_name).symlink_to(outside / s.db_name)   # file-symlink
    assert set(bridge.noop_databases(s)) == {"alice"}
