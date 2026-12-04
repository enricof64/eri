# SPDX-License-Identifier: AGPL-3.0-only
"""Reliability audit 2026-12-04: the host-side templates in scripts/host (restic backup lock,
gitops memory guard, alert policy, signed infra notification). Offline: fake restic/curl on PATH."""
from __future__ import annotations

import hashlib
import hmac
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HOST = ROOT / "scripts" / "host"
sys.path.insert(0, str(HOST))

import alert_policy  # noqa: E402
import gitops_guard as gg  # noqa: E402
import infra_notify  # noqa: E402


# ── restic-backup.sh ────────────────────────────────────────────────────────

def _fakebin(tmp_path, restic_rc=0):
    b = tmp_path / "bin"
    b.mkdir()
    for name, body in {
        "restic": f'#!/bin/sh\necho "restic $*" >> "{tmp_path}/calls"\n[ "$1" = backup ] && exit {restic_rc}\nexit 0\n',
        "curl": f'#!/bin/sh\necho "curl $*" >> "{tmp_path}/curl"\ncat >/dev/null 2>&1 || true\nexit 0\n',
    }.items():
        (b / name).write_text(body)
        (b / name).chmod((b / name).stat().st_mode | stat.S_IEXEC)
    return b


def _run(tmp_path, extra_env=None, hold_lock=False, restic_rc=0, fresh_dump=True):
    dump = tmp_path / "dumps"
    dump.mkdir(exist_ok=True)
    if fresh_dump:
        (dump / "db.sql.gz").write_text("x")
    env = {"PATH": f"{_fakebin(tmp_path, restic_rc)}:{os.environ['PATH']}", "HOME": str(tmp_path),
           "SB_HOST_ENV": str(tmp_path / "none.env"),
           "BACKUP_PATHS": f"{dump} /data/photos", "DUMP_DIR": str(dump),
           "PG_DATA_DIRS": "/data/app/postgres", "BACKUP_EXCLUDES": "/data/app/cache",
           "BACKUP_LOCK": str(tmp_path / "lock"), "BACKUP_LOG": str(tmp_path / "log"),
           "PUSHGATEWAY_URL": "http://127.0.0.1:1", "ERI_INFRA_URL": "http://127.0.0.1:1/infra",
           "HERMES_INFRA_SECRET": "s3cret", **(extra_env or {})}
    holder = None
    if hold_lock:
        holder = subprocess.Popen(["flock", str(tmp_path / "lock"), "sleep", "30"])
        for _ in range(100):                                   # wait until the lock is really held
            if subprocess.run(["flock", "-n", str(tmp_path / "lock"), "true"]).returncode != 0:
                break
            time.sleep(0.1)
    try:
        return subprocess.run(["bash", str(HOST / "restic-backup.sh")], env=env, capture_output=True, text=True, timeout=60)
    finally:
        if holder:
            holder.kill()
            holder.wait()


def test_backup_excludes_the_live_postgres_dir_and_succeeds(tmp_path):
    r = _run(tmp_path)
    assert r.returncode == 0, r.stderr
    calls = (tmp_path / "calls").read_text()
    backup = next(l for l in calls.splitlines() if l.startswith("restic backup"))
    assert "--exclude=/data/app/postgres" in backup and "--exclude=/data/app/cache" in backup
    assert "restic forget" in calls and "restic unlock" in calls
    assert "backup_last_success_timestamp" not in calls          # metrics go through curl, not restic
    assert "X-Hub-Signature-256: sha256=" in (tmp_path / "curl").read_text()


def test_a_held_lock_is_a_failure_not_a_silent_success(tmp_path):
    r = _run(tmp_path, hold_lock=True)
    assert r.returncode == 75
    assert not (tmp_path / "calls").exists()                    # restic never ran
    assert "SKIPPED" in (tmp_path / "log").read_text()
    assert "SKIPPED" in (tmp_path / "curl").read_text() or "status" in (tmp_path / "curl").read_text()


def test_a_stale_lock_file_does_not_block_the_next_run(tmp_path):
    (tmp_path / "lock").write_text("left behind by a SIGKILLed run")   # a file nobody holds
    assert _run(tmp_path).returncode == 0


def test_no_fresh_dump_means_no_backup(tmp_path):
    r = _run(tmp_path, fresh_dump=False)
    assert r.returncode == 3 and not (tmp_path / "calls").exists()


def test_restic_failure_is_propagated(tmp_path):
    assert _run(tmp_path, restic_rc=3).returncode == 3


# ── gitops guard ────────────────────────────────────────────────────────────

def _mem(avail_gb, swap_pct):
    kb = 1048576
    return {"MemAvailable": int(avail_gb * kb), "SwapTotal": 100 * kb, "SwapFree": int((100 - swap_pct) * kb)}


def test_guard_ignores_a_full_compressed_swap_when_ram_is_available():
    assert gg.memory_ok(_mem(26.5, 100))[0] is True            # the 3-week deadlock of 2026-11
    assert gg.memory_ok(_mem(12, 100))[0] is False             # tight RAM AND full swap: postpone
    assert gg.memory_ok(_mem(5, 10))[0] is False


def test_guard_alerts_once_after_n_postponements_then_forces(tmp_path, monkeypatch):
    monkeypatch.setattr(gg, "ALERT_AFTER", 3)
    monkeypatch.setattr(gg, "REALERT_EVERY", 100)
    monkeypatch.setattr(gg, "FORCE_AFTER", 6)
    st = gg.Postponements(str(tmp_path))
    sent = []
    bad = _mem(5, 100)
    seen = [gg.decide(st, bad, lambda s, t: sent.append((s, t))) for _ in range(6)]
    assert seen == ["postpone"] * 5 + ["force"]
    assert len(sent) == 1 and sent[0][0] == "failed" and "3 times" in sent[0][1]
    assert gg.decide(st, _mem(30, 0)) == "run" and st.count() == 0     # recovery clears the streak


# ── alert policy ────────────────────────────────────────────────────────────

def test_warnings_are_forwarded_at_low_priority_and_rate_limited():
    alert_policy.reset()
    w = {"status": "firing", "labels": {"alertname": "LowDiskCache", "severity": "warning", "instance": "h"}}
    assert alert_policy.decide(w, now=1000.0) == ("2", "warning")
    assert alert_policy.decide(w, now=1060.0) is None                 # a flapping rule does not buzz again
    assert alert_policy.decide(w, now=1000.0 + alert_policy.WARN_COOLDOWN_S + 1) == ("2", "warning")
    assert alert_policy.decide({**w, "status": "resolved"}, now=9e9) is None


def test_critical_always_forwarded():
    c = {"status": "firing", "labels": {"alertname": "LowDiskCacheCritical", "severity": "critical"}}
    assert alert_policy.decide(c, {"LowDiskCacheCritical": "5"})[0] == "5"
    assert alert_policy.decide({**c, "status": "resolved"})[0] == "1"


# ── infra notification (the endpoint the dead Hermes port used to be) ───────

def test_infra_notify_posts_a_valid_hmac_to_the_given_url():
    seen = {}

    class R:
        def read(self):
            return b""

    def opener(req, timeout=0):
        seen["url"], seen["body"], seen["sig"] = req.full_url, req.data, req.headers["X-hub-signature-256"]
        return R()
    assert infra_notify.post("compose-deploy", "failed", "boom", url="http://assist.example.test/v1/internal/push/infra",
                             secret="k", opener=opener) is True
    assert seen["sig"] == "sha256=" + hmac.new(b"k", seen["body"], hashlib.sha256).hexdigest()
    assert seen["url"].endswith("/v1/internal/push/infra")


def test_infra_notify_never_raises():
    def boom(req, timeout=0):
        raise OSError("down")
    assert infra_notify.post("x", "failed", "y", url="http://a.example.test/", secret="k", opener=boom) is False
    assert infra_notify.post("x", "failed", "y", url="", secret="") is False
