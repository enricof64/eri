# SPDX-License-Identifier: MPL-2.0
import importlib.util
import time
from pathlib import Path

from noop_bridge.store import BridgeState
from test_bridge import FakeNoopSync

spec = importlib.util.spec_from_file_location("noop_freshness", Path(__file__).parent.parent / "tools" / "noop_freshness.py")
fr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fr)


def _setup(tmp_path, age_s, hw=0):
    noop = FakeNoopSync(tmp_path / "noop_sync.sqlite3")
    now = int(time.time())
    for i in range(10):
        noop.hr(now - age_s + i, 60)
    state_dir = tmp_path / "state"
    st = BridgeState(state_dir / "noop_bridge.sqlite3")
    st.put("alice", "hr_rowid", str(hw))
    return noop, st, state_dir


def test_healthy_when_phone_recent_and_bridge_caught_up(tmp_path):
    noop, st, d = _setup(tmp_path, 600, hw=10)
    st.put("alice", "hr_sent_ts", str(int(time.time()) - 600))
    m = fr.collect(noop.path, d, "alice")
    assert fr.verdict(m, 18, 20000, 3, 60) == []
    assert fr.main(["--receiver", str(noop.path), "--state", str(d), "--user", "alice"]) == 0


def test_phone_silence_is_reported(tmp_path):
    noop, st, d = _setup(tmp_path, 40 * 3600, hw=10)
    m = fr.collect(noop.path, d, "alice")
    assert any(p.startswith("PHONE") for p in fr.verdict(m, 18, 20000, 3, 60))


def test_bridge_backlog_and_failures_are_reported(tmp_path):
    noop, st, d = _setup(tmp_path, 600, hw=0)
    st.put("alice", "failures", "5"); st.put("alice", "last_error", "OperationalError: disk I/O error")
    st.put("alice", "hr_sent_ts", str(int(time.time()) - 5 * 3600))
    problems = fr.verdict(fr.collect(noop.path, d, "alice"), 18, 5, 3, 60)
    assert sum(p.startswith("BRIDGE") for p in problems) == 3        # errori, arretrato, ritardo


def test_output_never_contains_samples(tmp_path, capsys):
    noop, st, d = _setup(tmp_path, 600, hw=10)
    fr.main(["--receiver", str(noop.path), "--state", str(d), "--user", "alice"])
    out = capsys.readouterr().out
    assert "bpm" not in out and "strap-1" not in out


def test_backlog_right_after_a_good_round_is_not_an_alert(tmp_path):
    noop, st, d = _setup(tmp_path, 600, hw=0)                       # arretrato grande...
    st.put("alice", "last_ok_ts", str(int(time.time()) - 300))      # ...ma giro riuscito 5 min fa
    problems = fr.verdict(fr.collect(noop.path, d, "alice"), 18, 5, 3, 60)
    assert problems == []
    st.put("alice", "last_ok_ts", str(int(time.time()) - 3 * 3600))  # giro riuscito 3 h fa: ora sì
    assert any("arretrato" in p for p in fr.verdict(fr.collect(noop.path, d, "alice"), 18, 5, 3, 60))
