# SPDX-License-Identifier: MPL-2.0
"""The opt-in `mail-worker` compose service and its heartbeat (ERI Mail M3). The compose file is read as text: no Docker needed."""
import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

from assist.mailclient import worker

ROOT = Path(__file__).resolve().parents[2]


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_multi_constructor("!", lambda l, t, n: l.construct_mapping(n) if isinstance(n, yaml.MappingNode)
                              else l.construct_sequence(n) if isinstance(n, yaml.SequenceNode) else l.construct_scalar(n))


@pytest.fixture(scope="module")
def svcs():
    return yaml.load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"), Loader=_Loader)["services"]


def test_the_worker_is_an_opt_in_service_of_the_same_image(svcs):
    w, a = svcs["mail-worker"], svcs["brain-assist"]
    assert w["profiles"] == ["mail-worker"]                              # nothing starts unless the operator asks
    assert w["image"] == a["image"] and w["command"] == ["python", "-m", "assist.mailclient.worker"]
    assert "ports" not in w and "no-new-privileges:true" in w["security_opt"] and "build" not in w
    assert w["env_file"] == a["env_file"]                                # the same MAIL_* settings
    assert "brain-assist-data:/data" in w["volumes"]
    assert w["depends_on"]["brain-assist"]["condition"] == "service_healthy"
    assert w["environment"]["MAIL_WATCH_ENABLED"].endswith(":-1}")


def test_brain_assist_does_not_default_to_an_external_worker(svcs):
    env = svcs["brain-assist"].get("environment") or {}
    assert "MAIL_WORKER" not in env                                      # without the profile the chat process keeps running backfills


def test_the_healthcheck_follows_the_heartbeat_file(svcs, tmp_path):
    code = svcs["mail-worker"]["healthcheck"]["test"][3]
    hb = tmp_path / "hb"

    def healthy():
        return subprocess.run([sys.executable, "-c", code], env={**os.environ, "MAIL_WORKER_HEARTBEAT": str(hb)}).returncode == 0
    assert healthy() is False                                            # no file yet
    worker.beat(str(hb))
    assert healthy() is True
    old = time.time() - 600
    os.utime(hb, (old, old))
    assert healthy() is False                                            # a stuck loop stops touching it


def test_beat_never_raises_on_a_bad_path(tmp_path):
    worker.beat(str(tmp_path / "no" / "such" / "dir" / "hb"))


def test_the_container_entry_idles_when_mail_is_off_and_keeps_beating(monkeypatch, tmp_path):
    monkeypatch.delenv("MAIL_CLIENT_ENABLED", raising=False)
    hb = tmp_path / "hb"
    monkeypatch.setenv("MAIL_WORKER_HEARTBEAT", str(hb))

    async def go():
        t = asyncio.ensure_future(worker.serve())
        await asyncio.sleep(0.2)
        alive = not t.done()
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        return alive
    assert asyncio.new_event_loop().run_until_complete(go()) is True and hb.exists()


def test_the_entry_runs_the_worker_when_mail_is_on(monkeypatch, tmp_path):
    monkeypatch.setenv("MAIL_CLIENT_ENABLED", "1")
    monkeypatch.setenv("MAIL_WORKER_HEARTBEAT", str(tmp_path / "hb"))
    ran = []

    async def fake_main():
        ran.append(1)
    monkeypatch.setattr(worker, "main", fake_main)
    asyncio.new_event_loop().run_until_complete(worker.serve())
    assert ran == [1]
