# SPDX-License-Identifier: MPL-2.0
"""The cron scripts take everything installation-specific from ONE host file
(SB_HOST_ENV, see second-brain-host.env.example), never from their own text.

Fictional values only. Each test writes a config with invented values and
checks that the script behaves exactly as a script with those values written
into it would: the model sent to the LLM, the endpoint, the owner, the
container names, the mail subject, the metrics job, the backup folder.
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS, ROOT / "packages", ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from test_nightly_spaces import world, _run  # noqa: E402,F401  (fake eri-brain-api + fake LLM)

FAKE = {
    "model": "fake-model",
    "prefix": "Fake Brain",
    "metrics": "cron_fake",
    "pg": "fake-pg",
    "owner": "zed",
    "owner_name": "Zed",
    "wf": "fake-wealth",
}


def _write_config(tmp: Path, **extra) -> Path:
    tokens = tmp / "tokens.env"
    tokens.write_text("LITELLM_KEY=fake-llm-key\nBRAIN_REST_TOKEN=fake-rest-token\n")
    compose = tmp / "compose.env"
    compose.write_text("ERI_PUSH_SECRET=fake-push-secret\nHERMES_PUSH_URL=http://127.0.0.1:1/legacy\n"
                       "WEARABLES_URL=http://127.0.0.1:1\n")
    values = {
        "BRAIN_ENV_FILE": str(tokens),
        "SECOND_BRAIN_ENV_FILE": str(compose),
        "BRAIN_DIR": str(tmp),
        "BRAIN_DEFAULT_USER": FAKE["owner"],
        "BRAIN_OWNER_NAME": FAKE["owner_name"],
        "PG_CONTAINER": FAKE["pg"],
        "WEALTHFOLIO_CONTAINER": FAKE["wf"],
        "LLM_MODEL": FAKE["model"],
        "SB_MAIL_PREFIX": FAKE["prefix"],
        "CRON_METRICS_JOB": FAKE["metrics"],
    }
    values.update(extra)
    cfg = tmp / "host.env"
    cfg.write_text("# fake host config\n" + "".join(f"{k}={v}\n" for k, v in values.items()))
    return cfg


@pytest.fixture
def host(tmp_path, monkeypatch):
    """A fake host config in effect, with a clean environment and a fresh
    `_secrets` (the module reads the file once, at import)."""
    env = dict(os.environ)
    for k in list(env):
        if re.match(r"(BRAIN_|LLM_|LITELLM_|SB_|CRON_|PG_CONTAINER|ERI_POSTGRES|MEM0_PG|WEALTHFOLIO|WEARABLES|ERI_PUSH|HERMES_PUSH|"  # compat:old-name
                    r"SECOND_BRAIN_ENV)", k):
            del env[k]
    monkeypatch.setattr(os, "environ", env)
    cfg = _write_config(tmp_path)
    env["SB_HOST_ENV"] = str(cfg)
    monkeypatch.delitem(sys.modules, "_secrets", raising=False)
    yield tmp_path
    sys.modules.pop("_secrets", None)


def _load(file: str, name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── _secrets: the loader ──────────────────────────────────────────────────────

def test_host_file_fills_the_environment_and_env_wins(host, monkeypatch):
    monkeypatch.setenv("SB_MAIL_PREFIX", "From Env")
    import _secrets
    assert _secrets.owner() == FAKE["owner"]
    assert _secrets.llm_model() == FAKE["model"]
    assert _secrets.pg_container() == FAKE["pg"]
    assert _secrets.mail_prefix() == "From Env"           # the environment beats the file
    assert _secrets.ENV_FILE.endswith("tokens.env")        # BRAIN_ENV_FILE came from the host file
    assert _secrets.llm_key() == "fake-llm-key"            # ... and so did the token file it names


def test_missing_host_file_is_the_normal_case(host, monkeypatch):
    monkeypatch.setenv("SB_HOST_ENV", str(host / "nope.env"))
    import _secrets
    assert _secrets.mail_prefix() == "ERI"
    assert _secrets.owner() == "owner"
    assert _secrets.pg_container() == "second_brain-postgres-1"


def test_host_file_syntax(host, monkeypatch):
    f = host / "odd.env"
    f.write_text('# c\n\nexport A_ONE="quoted value"\nA_TWO = spaced\nA_THREE=eq=inside\nnot a line\n=novalue\n')
    monkeypatch.setenv("SB_HOST_ENV", str(f))
    import _secrets
    assert (os.environ["A_ONE"], os.environ["A_TWO"], os.environ["A_THREE"]) == (
        "quoted value", "spaced", "eq=inside")


# ── the LLM jobs, run against the fake eri-brain-api / fake LLM ────────────────────

class Spy:
    """Wraps urlopen: records LLM bodies and pushgateway posts."""

    def __init__(self, monkeypatch):
        self.llm, self.push = [], []
        real = urllib.request.urlopen

        def spy(req, *a, **kw):
            url = req if isinstance(req, str) else req.full_url
            data = getattr(req, "data", None)
            if url.startswith("http://127.0.0.1:9091"):
                self.push.append(url)

                class R:
                    def read(self_): return b""
                    def __enter__(self_): return self_
                    def __exit__(self_, *x): return False
                return R()
            if url.endswith("/llm") and data:
                self.llm.append((url, json.loads(data)))
            return real(req, *a, **kw)
        monkeypatch.setattr(urllib.request, "urlopen", spy)


JOBS = [
    ("consolidate.py", "consolidation"),
    ("hierarchy.py", None),
    ("memory-hygiene.py", "memory hygiene"),
    ("weekly-digest.py", "weekly digest"),
]


@pytest.mark.parametrize("file,subject", JOBS)
def test_llm_jobs_take_their_values_from_the_host_file(world, host, monkeypatch, file, subject):  # noqa: F811
    for k in ("LLM_BASE_URL", "LLM_MODEL", "LITELLM_KEY", "BRAIN_ENV_FILE"):
        monkeypatch.delenv(k, raising=False)
    cfg = _write_config(host, LLM_URL=world.base + "/llm")      # the fake LLM answers on /llm
    monkeypatch.setenv("SB_HOST_ENV", str(cfg))
    monkeypatch.setenv("BRAIN_DEFAULT_USER", "alice")           # the fake mem0 knows alice, not zed
    spy = Spy(monkeypatch)
    mod = _load(file, "t_" + file.replace("-", "_").removesuffix(".py"))
    assert mod.LLM_URL == world.base + "/llm"
    _run(world, mod, monkeypatch)
    assert spy.llm, "the job never called the model"
    assert {b["model"] for _u, b in spy.llm} == {FAKE["model"]}
    subjects = [a[a.index("-s") + 1] for a in world.notified if isinstance(a, list) and "-s" in a]
    if subject:
        assert subjects and all(s.startswith(FAKE["prefix"] + " — ") for s in subjects), subjects
        assert any(subject in s for s in subjects), subjects
    if not hasattr(mod, "_cron_push"):          # hierarchy.py reports no metrics
        return
    mod._cron_push("job", 0, 0)
    assert spy.push and all(f"/metrics/job/{FAKE['metrics']}" in u for u in spy.push), spy.push
    assert any(f"/metrics/job/{FAKE['metrics']}_ok/" in u for u in spy.push)


def test_full_consolidation_runs_psql_in_the_configured_container(host, monkeypatch):
    monkeypatch.setenv("SB_HOST_ENV", str(_write_config(host, LLM_BASE_URL="http://127.0.0.1:1/v1")))
    monkeypatch.delitem(sys.modules, "_secrets", raising=False)
    mod = _load("full-consolidation.py", "t_full")
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: calls.append(args) or
                        subprocess.CompletedProcess(args, 0, stdout="", stderr=""))
    mod.sql("select 1")
    assert calls[0][:4] == ["docker", "exec", "-i", FAKE["pg"]]


# ── health_insights.py and wealth-snapshot.py ─────────────────────────────────

def test_health_insights_uses_the_host_file(host, monkeypatch):
    cfg = _write_config(host, WEARABLES_OWNER="wearer", ERI_PUSH_URL="http://127.0.0.1:2/push",
                        LLM_BASE_URL="http://127.0.0.1:1/v1")
    monkeypatch.setenv("SB_HOST_ENV", str(cfg))
    monkeypatch.delitem(sys.modules, "_secrets", raising=False)
    mod = _load("health_insights.py", "t_health")
    assert mod.OWNER == "wearer"
    assert mod._ENV.endswith("compose.env")
    seen = []

    class R:
        def read(self): return b"ok"
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, **kw: seen.append(req) or R())
    mod.push_whatsapp("hello")
    assert seen[0].full_url == "http://127.0.0.1:2/push"           # ERI_PUSH_URL beats the legacy name
    assert seen[0].get_header("X-hub-signature-256", "").startswith("sha256=")


def test_wealth_snapshot_pushes_through_brain_assist_not_hermes(host, monkeypatch):
    cfg = _write_config(host, ERI_PUSH_URL="http://127.0.0.1:3/v1/internal/push/push")
    monkeypatch.setenv("SB_HOST_ENV", str(cfg))
    monkeypatch.delitem(sys.modules, "_secrets", raising=False)
    mod = _load("wealth-snapshot.py", "t_wealth")
    assert (mod.USER, mod.WF_CONTAINER) == (FAKE["owner"], FAKE["wf"])
    assert mod.SB_ENV.endswith("compose.env") and mod.CRON_TOKENS.endswith("tokens.env")
    assert mod.BRAIN_DIR == str(host)
    seen = []

    class R:
        def read(self): return b"{}"
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, **kw: seen.append(req) or R())
    assert mod.push_whatsapp("snapshot") is True
    assert seen[0].full_url == "http://127.0.0.1:3/v1/internal/push/push"
    assert b"snapshot" in seen[0].data


@pytest.mark.parametrize("out,want", [
    ("172.25.0.5 172.31.0.18 ", "172.25.0.5"),      # several networks: the first one
    (" 172.31.0.18 ", "172.31.0.18"),
    ("172.25.0.5172.31.0.18", ""),                  # the old concatenation is not an address
    ("  fe80::1 999.1.1.1 10.0.0.7", "10.0.0.7"),   # skips empty/invalid/non-IPv4
    ("", ""),
])
def test_wealth_snapshot_container_ip_multi_network(host, monkeypatch, out, want):
    cfg = _write_config(host)
    monkeypatch.setenv("SB_HOST_ENV", str(cfg))
    monkeypatch.delitem(sys.modules, "_secrets", raising=False)
    mod = _load("wealth-snapshot.py", "t_wealth_ip")
    seen = []
    monkeypatch.setattr(mod, "_docker", lambda args: seen.append(args) or out)
    assert mod.container_ip("wf") == want
    assert seen[0][-1].endswith("{{.IPAddress}} {{end}}")


def test_wealth_snapshot_default_push_is_brain_assist(host, monkeypatch):
    (host / "compose.env").write_text("ERI_PUSH_SECRET=fake-push-secret\n")
    mod = _load("wealth-snapshot.py", "t_wealth2")
    seen = []

    class R:
        def read(self): return b"{}"
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, **kw: seen.append(req) or R())
    mod.push_whatsapp("x")
    assert seen[0].full_url == "http://127.0.0.1:8790/v1/internal/push/push"


# ── nothing personal left in the scripts ──────────────────────────────────────

SHELL = [SCRIPTS / "backup-db.sh", SCRIPTS / "restore-drill.sh", ROOT / "scripts" / "graphify" / "update-graphs.sh"]
PY = [SCRIPTS / f for f in ("consolidate.py", "hierarchy.py", "memory-hygiene.py", "full-consolidation.py",
                            "weekly-digest.py", "health_insights.py", "wealth-snapshot.py", "_secrets.py")]


@pytest.mark.parametrize("path", SHELL + PY, ids=lambda p: p.name)
def test_no_installation_specific_value_in_the_script(path):
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if "privacy-guard: allow" in line:
            continue
        low = line.lower()
        assert "/boot/config" not in low and "/mnt/disk" not in low, (path.name, n)
        assert not re.search(r"\bjarvis\b", low), (path.name, n)
        assert not re.search(r"\b192\.168\.|postgresql\d+-mem0|wealthfolio_(?!alice)[a-z]+", line), (path.name, n)
        assert not re.search(r'USER\s*=\s*"[a-z]+"', line), (path.name, n)
        if path.suffix == ".py":
            assert not re.search(r'"model":\s*"[\w.-]+"', line), (path.name, n)
            assert "cron_jarvis" not in line, (path.name, n)
