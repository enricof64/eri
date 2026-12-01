# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §180 P3: the pill's latency guard reads the per-step telemetry of
the history read-only and splits it by surface, pack mode and before/after.
Invented figures only."""
import importlib.util
import json
import sqlite3
from pathlib import Path

_P = Path(__file__).resolve().parents[1] / "scripts" / "packs_latency_report.py"
spec = importlib.util.spec_from_file_location("packs_latency_report", _P)
rep_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rep_mod)


def _db(tmp_path, rows):
    p = tmp_path / "h.sqlite"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE conversations (id TEXT, owner TEXT)")
    c.execute("CREATE TABLE messages (conversation_id TEXT, role TEXT, channel TEXT, meta TEXT, created_at REAL)")
    c.execute("INSERT INTO conversations VALUES ('c1', 'erin')")
    for t, surface, ttft, total, packs in rows:
        tr = {"surface": surface, "total_ms": total, "llm_steps": [{"first_token_ms": ttft}, {"first_token_ms": 9}]}
        if packs:
            tr.update(tool_packs="dispatch", pack_profile="pill")
        c.execute("INSERT INTO messages VALUES ('c1', 'assistant', 'assist', ?, ?)",
                  (json.dumps({"trace": tr}), t))
    c.commit()
    c.close()
    return str(p)


def test_split_by_surface_mode_and_time_and_verdict(tmp_path, capsys):
    now = 2_000_000_000
    db = _db(tmp_path, [(now - 500, "assist/voice", 1000, 3000, False),
                        (now - 400, "assist/voice", 1200, 3200, False),
                        (now - 100, "assist/voice", 1300, 3100, True),
                        (now - 50, "app", 2000, 5000, True)])
    traces = rep_mod.read(db, now - 1000, now + 1)
    rep = rep_mod.report(traces, now - 200)
    assert rep[("assist/voice", "off", "before")]["ttft_p50"] == 1100
    assert rep[("assist/voice", "dispatch", "after")]["turn_p50"] == 3100
    assert ("app", "dispatch", "after") in rep
    assert "KEEP" in rep_mod.verdict(rep, 200)
    assert "ROLL BACK" in rep_mod.verdict(rep, 100)
    assert "ROLL BACK" in rep_mod.verdict(rep, 200, baseline_ms=1000)
    assert "not enough" in rep_mod.verdict(rep_mod.report(traces[:1], now), 200)
    assert rep_mod.when("1700000000") == 1700000000.0
