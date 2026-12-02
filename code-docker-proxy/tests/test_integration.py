# SPDX-License-Identifier: AGPL-3.0-only
"""Against a REAL dockerd, through the real docker CLI (dev only, opt-in).

    DOCKER_PROXY_IT=1 [DOCKER_PROXY_IT_IMAGE=alpine:3.20] python -m pytest tests/test_integration.py

Throwaway: the proxy listens on a temporary unix socket in front of
/var/run/docker.sock, containers are `--rm`, a bind root is a temp dir. The
image must already be present locally (pulls are denied by design).
"""
import asyncio
import os
import shutil
import subprocess
import threading
import uuid

import pytest

from docker_proxy.config import Config
from docker_proxy.server import Proxy

IT = os.environ.get("DOCKER_PROXY_IT") == "1" and shutil.which("docker") and os.path.exists("/var/run/docker.sock")
pytestmark = pytest.mark.skipif(not IT, reason="set DOCKER_PROXY_IT=1 (needs a local dockerd)")
IMAGE = os.environ.get("DOCKER_PROXY_IT_IMAGE", "alpine:3.20")
LABEL = "eri.code.session"


@pytest.fixture(scope="module")
def proxy_sock(tmp_path_factory):
    base = os.path.realpath(str(tmp_path_factory.mktemp("dp")))
    root = os.path.join(base, "root")
    os.makedirs(os.path.join(root, "w"))
    os.chmod(os.path.join(root, "w"), 0o777)
    sock = os.path.join(base, "proxy.sock")
    cfg = Config(images=(IMAGE,), networks=("code-sandbox-it",), bind_roots=(root,), label=LABEL,
                 max_memory=256 * 1024 ** 2, max_pids=128, max_nano_cpus=2 * 10 ** 9)
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def run():
        asyncio.set_event_loop(loop)
        srv = loop.run_until_complete(asyncio.start_unix_server(Proxy(cfg).handle, path=sock))
        ready.set()
        loop.run_forever()
        srv.close()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    ready.wait(10)
    yield {"sock": sock, "root": root}
    loop.call_soon_threadsafe(loop.stop)


def docker(p, *args, stdin=None, direct=False, timeout=60):
    env = dict(os.environ)
    if direct:
        env.pop("DOCKER_HOST", None)
    else:
        env["DOCKER_HOST"] = "unix://" + p["sock"]
    return subprocess.run(["docker", *args], input=stdin, capture_output=True, text=True, env=env,
                          timeout=timeout)


def run_args(p, name, *extra):
    return ["run", "--rm", "--name", name, "--label", f"{LABEL}=it", "--user", "65534:65534",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
            "--memory", "64m", "--memory-swap", "64m", "--cpus", "1", "--pids-limit", "64",
            "--network", "none", "--tmpfs", "/tmp:rw,size=8m",
            "-v", f"{p['root']}/w:/work:rw", *extra]


def _name():
    return "eri-code-it-" + uuid.uuid4().hex[:8]


def test_allowed_run_with_stdin_pipe(proxy_sock):
    r = docker(proxy_sock, *run_args(proxy_sock, _name(), "-i"), IMAGE, "sh", "-c",
               "cat > /work/in.txt; cat /work/in.txt", stdin="hello through the proxy\n")
    assert r.returncode == 0, r.stderr
    assert r.stdout == "hello through the proxy\n"


@pytest.mark.parametrize("extra,why", [
    (["--privileged"], "privileged"),
    (["-v", "/:/host:ro"], "forbidden"),
    (["-v", "/var/run/docker.sock:/var/run/docker.sock"], "forbidden"),
    (["--cap-add", "SYS_ADMIN"], "CapAdd"),
    (["--pid", "host"], "PidMode"),
    (["--security-opt", "seccomp=unconfined"], "security option"),
    (["--device", "/dev/null"], "Devices"),
])
def test_denied_run(proxy_sock, extra, why):
    r = docker(proxy_sock, *run_args(proxy_sock, _name(), *extra), IMAGE, "true")
    assert r.returncode != 0
    assert "docker-proxy: denied" in r.stderr and why.lower() in r.stderr.lower(), r.stderr


def test_denied_network_and_image(proxy_sock):
    args = run_args(proxy_sock, _name())
    i = args.index("--network")
    args[i + 1] = "host"
    r = docker(proxy_sock, *args, IMAGE, "true")
    assert "docker-proxy: denied" in r.stderr
    r = docker(proxy_sock, *run_args(proxy_sock, _name()), "busybox:does-not-exist-xyz", "true")
    assert r.returncode != 0 and "docker-proxy: denied" in r.stderr


def test_unlabelled_container_is_untouchable_and_ps_is_filtered(proxy_sock):
    other = _name()
    r = docker(proxy_sock, "run", "-d", "--rm", "--name", other, IMAGE, "sleep", "60", direct=True)
    assert r.returncode == 0, r.stderr
    try:
        for args in (("kill", other), ("rm", "-f", other), ("exec", other, "true"), ("logs", other),
                     ("inspect", other)):
            r = docker(proxy_sock, *args)
            assert r.returncode != 0 and "docker-proxy: denied" in r.stderr, (args, r.stderr)
        ps = docker(proxy_sock, "ps", "-a", "--format", "{{.Names}}")
        assert ps.returncode == 0, ps.stderr
        assert other not in ps.stdout.split()
        for args in (("volume", "ls"), ("info",), ("network", "ls"), ("image", "pull", IMAGE)):
            r = docker(proxy_sock, *args)
            assert r.returncode != 0 and "docker-proxy: denied" in r.stderr, (args, r.stderr)
    finally:
        docker(proxy_sock, "kill", other, direct=True)


def test_labelled_container_lifecycle(proxy_sock):
    name = _name()
    r = docker(proxy_sock, *run_args(proxy_sock, name, "-d"), IMAGE, "sleep", "60")
    assert r.returncode == 0, r.stderr
    ps = docker(proxy_sock, "ps", "--format", "{{.Names}}")
    assert name in ps.stdout.split()
    ps = docker(proxy_sock, "ps", "--filter", f"label={LABEL}", "--format", "{{.Names}}")   # what code-runner runs
    assert ps.returncode == 0 and name in ps.stdout.split(), ps.stderr
    assert docker(proxy_sock, "inspect", "-f", "{{.Name}}", name).returncode == 0
    assert docker(proxy_sock, "logs", name).returncode == 0
    k = docker(proxy_sock, "kill", name)
    assert k.returncode == 0, k.stderr
