# SPDX-License-Identifier: MPL-2.0
"""docker-compose.demo.yml and scripts/demo-server.sh: the isolation promises of the demo server, checked as text (no Docker)."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


class _Loader(yaml.SafeLoader):
    pass


for tag in ("!reset", "!override"):          # compose-only tags: keep the value, drop the tag
    _Loader.add_constructor(tag, lambda ld, node: ld.construct_sequence(node) if isinstance(node, yaml.SequenceNode) else ld.construct_scalar(node))


@pytest.fixture(scope="module")
def demo():
    return yaml.load((ROOT / "docker-compose.demo.yml").read_text(encoding="utf-8"), Loader=_Loader)


def test_own_project_and_an_internal_network(demo):
    assert demo["name"] == "eri_demo"
    assert demo["networks"]["default"]["internal"] is True, "no container may reach the Internet or the LAN"
    assert demo["networks"]["default"]["name"].startswith("${DEMO_NET_PREFIX:-eri_demo}_internal")
    assert demo["networks"]["edge"]["name"] == "${DEMO_NET_PREFIX:-eri_demo}_edge"
    assert "internal" not in demo["networks"]["edge"]


def test_only_the_edge_has_a_way_in(demo):
    on_edge = [n for n, s in demo["services"].items() if "edge" in (s.get("networks") or {})]
    assert on_edge == ["demo-edge"]
    for name, s in demo["services"].items():
        for p in s.get("ports") or []:
            if isinstance(p, str):
                assert p.startswith(("127.0.0.1:", "${DEMO_PUBLIC_BIND:-127.0.0.1", "${DEMO_FILES_BIND:-127.0.0.1")), (name, p)


def test_nothing_of_the_host_is_mounted_and_nothing_privileged(demo):
    for name, s in demo["services"].items():
        for v in s.get("volumes") or []:
            src = v.split(":")[0] if isinstance(v, str) else v.get("source", "")
            if v == "./demo-secrets/mail-store.key:/run/secrets/mail-store.key:ro":
                assert name == "brain-assist"      # the generated key of the demo mail store: invented data only
                continue
            if v == "./demo/Caddyfile:/etc/caddy/Caddyfile:ro":
                assert name == "demo-edge" and (ROOT / "demo" / "Caddyfile").is_file()      # the one tracked file of the repository
                continue
            assert not src.startswith(("/", ".", "~", "$")), f"{name} mounts the host: {v}"
        assert not s.get("privileged") and s.get("network_mode") != "host" and s.get("pid") != "host"
        assert "/var/run/docker.sock" not in str(s)


def test_edge_exposes_only_what_the_apps_use():
    text = (ROOT / "demo" / "Caddyfile").read_text(encoding="utf-8")
    assert "@internal path /v1/internal/*" in text and "respond 404" in text
    assert "@api path /v1/* /health" in text and "max_size" in text


def test_dangerous_features_are_off_and_limits_are_on(demo):
    env = demo["services"]["brain-assist"]["environment"]
    assert env["WEB_SEARCH_PROVIDER"] == "" and env["SEARXNG_URL"] == "" and env["MODEL_BYOK"] == "off"
    assert env["CODE_OWNERS"] == "" and env["CLOUD_MODELS"] == "" and env["ASSIST_LAN_IDENTITY"] == "0"
    assert env["MAIL_CLIENT_ENABLED"] == "1" and env["MAIL_IMPORT_ENABLED"] == "1" and env["MAIL_STORE_KEY_FILE"]
    assert all(k in env for k in ("ASSIST_RATE_USER", "ASSIST_RATE_EXPENSIVE", "ASSIST_RATE_IP", "ASSIST_TRUSTED_PROXIES", "NOTES_QUOTA_MB"))
    assert demo["services"]["eri-brain-ingest"]["profiles"] == ["off"]
    assert demo["services"]["eri-core"]["environment"]["REST_AUTH_MODE"] == "enforce"
    for forbidden in ("docker-compose.code.yml", "whatsapp", "wa-bridge", "smtp"):
        assert forbidden not in (ROOT / "demo" / "env.demo.example").read_text(encoding="utf-8").lower()


def test_example_env_carries_no_secret():
    env = (ROOT / "demo" / "env.demo.example").read_text(encoding="utf-8")
    for line in env.splitlines():
        m = re.match(r"([A-Z_]+)=(.*)", line)
        if m and any(w in m.group(1) for w in ("PASSWORD", "TOKEN", "KEY", "SECRET")):
            assert m.group(2) == "", line
    assert "COMPOSE_PROJECT_NAME=eri_demo" in env and "docker-compose.demo.yml" in env


def test_stub_image_is_pinned_and_needs_a_key():
    df = (ROOT / "demo" / "llm-stub" / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^FROM python:\d+\.\d+\.\d+-\S+@sha256:[0-9a-f]{64}$", df, re.M) and "USER 10002" in df
    stub = (ROOT / "demo" / "llm-stub" / "stub.py").read_text(encoding="utf-8")
    assert 'os.environ.get("DEMO_LLM_KEY", "")' in stub and "16" in stub and "http.server" in stub


def test_server_script_refuses_a_foreign_project(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "demo-server.sh").write_text((ROOT / "scripts" / "demo-server.sh").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / ".env").write_text("COMPOSE_PROJECT_NAME=second_brain\n", encoding="utf-8")
    r = subprocess.run(["sh", str(tmp_path / "scripts" / "demo-server.sh"), "seed"], capture_output=True, text=True, timeout=20)
    assert r.returncode == 2 and "refusing" in r.stderr
    (tmp_path / ".env").unlink()
    r = subprocess.run(["sh", str(tmp_path / "scripts" / "demo-server.sh"), "up"], capture_output=True, text=True, timeout=20)
    assert r.returncode == 2 and "no .env" in r.stderr


def test_script_syntax():
    assert subprocess.run(["sh", "-n", str(ROOT / "scripts" / "demo-server.sh")]).returncode == 0


# ── the model stub, run for real on a loopback port ─────────────────────────

def test_stub_answers_chat_stream_and_embeddings_and_needs_the_key(monkeypatch):
    import importlib.util
    import json
    import threading
    import urllib.error
    import urllib.request
    monkeypatch.setenv("DEMO_LLM_KEY", "k" * 20)
    sp = importlib.util.spec_from_file_location("demo_llm_stub", ROOT / "demo" / "llm-stub" / "stub.py")
    stub = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(stub)
    srv = stub.serve("127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(path, body, key="k" * 20):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
        return urllib.request.urlopen(req, timeout=10)
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            post("/v1/chat/completions", {"messages": []}, key="wrong")
        assert e.value.code == 401
        out = json.loads(post("/v1/chat/completions", {"messages": [{"role": "user", "content": "hi"}]}).read())
        assert "demo server" in out["choices"][0]["message"]["content"]
        raw = post("/v1/chat/completions", {"stream": True, "messages": []}).read().decode()
        frames = [l[6:] for l in raw.splitlines() if l.startswith("data: ")]
        assert frames[-1] == "[DONE]"
        text = "".join(json.loads(f)["choices"][0]["delta"].get("content", "") for f in frames[:-1])
        assert text.strip() == stub.ANSWER
        emb = json.loads(post("/v1/embeddings", {"input": ["boiler", "boiler"]}).read())["data"]
        assert len(emb[0]["embedding"]) == 1024 and emb[0]["embedding"] == emb[1]["embedding"]
        assert urllib.request.urlopen(base + "/health", timeout=10).status == 200
    finally:
        srv.shutdown()


def test_stub_refuses_to_start_without_a_key(monkeypatch):
    import importlib.util
    monkeypatch.delenv("DEMO_LLM_KEY", raising=False)
    sp = importlib.util.spec_from_file_location("demo_llm_stub2", ROOT / "demo" / "llm-stub" / "stub.py")
    stub = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(stub)
    with pytest.raises(SystemExit):
        stub.main()
