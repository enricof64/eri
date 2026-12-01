# SPDX-License-Identifier: AGPL-3.0-only
"""Fakes: an Open Wearables behind httpx.MockTransport, a noop_sync SQLite on
disk, a master key in a temporary file. No network, no real data: every
number below is invented.

Shapes mirror the running Open Wearables (verified 2026-10-13): summaries
{data, pagination{next_cursor, has_more}}, health-scores with WHOOP
recovery/strain, events/workouts; noop_sync `records(stream, key_json,
data_json, selector_day)`.
"""
import base64
import json
import os
import sqlite3
import sys
from datetime import date, timedelta

import httpx
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "..", "packages"))   # brain_core

from health_agent import interazioni, sapere, store  # noqa: E402

TODAY = date(2026, 10, 13)
OW_URL = "http://ow.test"
TOKENS = {"tok-alice": "ow-alice", "tok-bob": "ow-bob"}


def bundle(d):
    return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")


def headers(user, token=None, uid=None):
    h = {"X-Brain-User": user, "X-Brain-Connectors": ""}
    if token:
        h["X-Brain-Connectors"] = bundle({"wearables": {"url": OW_URL, "token": token, "user_id": uid}})
    return h


ALICE = headers("alice", "tok-alice", "ow-alice")
BOB = headers("bob", "tok-bob", "ow-bob")
NOBODY = headers("ospite")                      # no connector, no NOOP


def _days(n=45):
    return [TODAY - timedelta(days=i) for i in range(n)][::-1]


class FakeOW:
    """Alice: 45 days, the last 3 with low HRV and high RHR (an illness
    signal); WHOOP cloud until 2026-10-11, NOOP afterwards. Bob: 10 quiet days."""

    def __init__(self):
        self.calls = []
        self.data = {"ow-alice": self._series(45, sick=True), "ow-bob": self._series(10, sick=False, rhr=48)}

    @staticmethod
    def _series(n, sick, rhr=55):
        sleep, rec, act, scores, wk = [], [], [], [], []
        for i, d in enumerate(_days(n)):
            last = sick and (TODAY - d).days < 3
            prov = {"provider": "whoop", "device": None} if d < date(2026, 10, 12) else \
                {"provider": "NOOP", "device": "WHOOP (NOOP)"}
            ds = d.isoformat()
            sleep.append({"date": ds, "source": prov, "duration_minutes": 420 + (i % 5) * 10 - (90 if last else 0),
                          "efficiency_percent": 92.0, "stages": {"deep_minutes": 80, "rem_minutes": 100,
                                                                 "light_minutes": 220, "awake_minutes": 20},
                          "avg_hrv_rmssd_ms": None, "avg_respiratory_rate": 14.0 + (2.5 if last else 0)})
            rec.append({"date": ds, "source": prov, "resting_heart_rate_bpm": rhr + (i % 3) + (9 if last else 0),
                        "avg_hrv_sdnn_ms": 60.0 + (i % 4) * 2 - (25 if last else 0), "avg_spo2_percent": 96.0,
                        "recovery_score": 70 - (45 if last else 0) if prov["provider"] == "whoop" else None})
            act.append({"date": ds, "source": prov, "steps": 8000 + i * 10, "active_calories_kcal": 500.0})
            if prov["provider"] == "whoop":
                scores.append({"category": "strain", "value": 10.5 + (i % 3), "recorded_at": f"{ds}T16:00:00Z",
                               "provider": "whoop", "components": {}})
            if i % 3 == 0:
                wk.append({"id": f"w{i}", "type": "running", "name": None, "start_time": f"{ds}T17:00:00Z",
                           "duration_seconds": 2700, "calories_kcal": 450.0, "distance_meters": 7000.0,
                           "avg_heart_rate_bpm": 150, "max_heart_rate_bpm": 178, "source": prov})
        return {"sleep": sleep, "recovery": rec, "activity": act, "scores": scores, "workouts": wk}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path, request.headers.get("x-open-wearables-api-key")))
        uid = TOKENS.get(request.headers.get("x-open-wearables-api-key", ""))
        parts = request.url.path.split("/")
        # /api/v1/users/{id}/...
        if uid is None:
            return httpx.Response(401, json={"detail": "bad key"})
        if parts[4] != uid:
            return httpx.Response(403, json={"detail": "not your user"})
        q = dict(request.url.params)
        d = self.data[uid]
        rest = "/".join(parts[5:])
        start, end = q.get("start_date", "0"), q.get("end_date", "9")

        def window(rows, key="date"):
            return [r for r in rows if start <= (r.get(key) or r.get("start_time") or "")[:10] < end]

        if rest.startswith("summaries/"):
            rows = window(d[rest.split("/")[1]])
            # two pages, to exercise the cursor
            if "cursor" not in q and len(rows) > 20:
                return httpx.Response(200, json={"data": rows[:20], "pagination": {"next_cursor": "p2",
                                                                                   "has_more": True}})
            return httpx.Response(200, json={"data": rows[20:] if q.get("cursor") == "p2" else rows,
                                             "pagination": {"next_cursor": None, "has_more": False}})
        if rest == "health-scores":
            rows = [r for r in d["scores"] if r["category"] == q.get("category")
                    and start <= r["recorded_at"][:10] < end]
            return httpx.Response(200, json={"data": rows, "pagination": {"has_more": False}})
        if rest == "events/workouts":
            rows = [w for w in d["workouts"] if start <= w["start_time"][:10] < end]
            return httpx.Response(200, json={"data": rows, "pagination": {"has_more": False}})
        return httpx.Response(404, json={"detail": "fake: " + rest})


def make_noop_db(path, days):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path))
    db.execute("CREATE TABLE records (source_id TEXT, device_id TEXT, stream TEXT, key_json TEXT, data_json TEXT, "
               "selector_day TEXT, selector_ts REAL, PRIMARY KEY (source_id, device_id, stream, key_json))")
    for d, data in days.items():
        db.execute("INSERT INTO records VALUES ('s','dev','dailyMetric',?,?,?,NULL)",
                   (json.dumps({"day": d}), json.dumps(data), d))
    db.commit()
    db.close()


@pytest.fixture
def fake():
    return FakeOW()


@pytest.fixture
def client(fake, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from health_agent import app as appmod
    for k in ("HEALTH_API_KEY", "HEALTH_API_KEY_FILE", "HEALTH_BROKER_JWKS", "WEARABLES_ALLOWED_URLS",
              "HEALTH_NOOP_MAP", "HEALTH_EMBED_URL", "HEALTH_EMBED_MODEL", "HEALTH_MASTER_KEY",
              "HEALTH_ALLOW_UNSIGNED_IDENTITY"):
        monkeypatch.delenv(k, raising=False)
    # Existing tests use unsigned headers, so enable it by default in fixtures
    monkeypatch.setenv("HEALTH_ALLOW_UNSIGNED_IDENTITY", "1")
    key = tmp_path / "master.key"
    key.write_text(base64.urlsafe_b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("HEALTH_MASTER_KEY_FILE", str(key))
    monkeypatch.setenv("HEALTH_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("WEARABLES_URL", OW_URL)
    monkeypatch.setenv("HEALTH_TODAY", TODAY.isoformat())
    monkeypatch.setenv("HEALTH_OPENFDA", "off")
    noop_root = tmp_path / "noop"
    monkeypatch.setenv("HEALTH_NOOP_ROOT", str(noop_root))
    make_noop_db(noop_root / "alice" / "noop_sync.sqlite3", {
        "2026-10-12": {"recovery": 31.5, "strain": 40.0, "skinTempDevC": 0.6, "avgHrv": 33.0, "efficiency": 0.95},
        "2026-10-13": {"recovery": 22.0, "strain": 25.0, "skinTempDevC": 0.7, "avgHrv": 30.0}})
    appmod.reset_caches()
    sapere.reset()
    interazioni.TRANSPORT = None

    def factory(base, token, uid):
        from health_agent.wearables import OpenWearables
        return OpenWearables(base, token, uid, transport=httpx.MockTransport(fake.handler))
    appmod.app.state.ow_factory = factory
    with TestClient(appmod.app, headers=ALICE) as c:
        yield c
    appmod.app.state.ow_factory = None
    sapere.reset()


__all__ = ["store"]
