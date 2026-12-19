# SPDX-License-Identifier: MPL-2.0
"""Isolated mode (attachment sandbox): no binds, network none, pinned command, bounded ulimits."""
import pytest

from docker_proxy.config import Config
from docker_proxy.rules import Denied, check_create

DIGEST = "sha256:" + "a" * 64
IMG = f"ghcr.io/x/eri/attachment-sandbox@{DIGEST}"
ARGV = ("python", "-m", "brain_core.attachments.worker")


def cfg(**kw):
    base = dict(images=(IMG,), networks=(), bind_roots=(), label="eri.attachment.sandbox", isolated=True,
                pinned_argv=ARGV, max_memory=512 * 1024 ** 2, max_pids=64, max_nano_cpus=10 ** 9,
                name_prefixes=("eri-attach-",))
    base.update(kw)
    return Config(**base)


def body(**over):
    b = {
        "User": "65532:65532", "AttachStdin": True, "AttachStdout": True, "AttachStderr": True, "OpenStdin": True,
        "StdinOnce": True, "Env": ["ATTACH_MAX_BYTES=1"], "Entrypoint": ["python"],
        "Cmd": ["-m", "brain_core.attachments.worker"], "Image": IMG, "Labels": {"eri.attachment.sandbox": "1"},
        "HostConfig": {
            "NetworkMode": "none", "CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges"], "ReadonlyRootfs": True,
            "Tmpfs": {"/tmp": "rw,noexec,nosuid,nodev,size=32m"}, "Memory": 512 * 1024 ** 2,
            "MemorySwap": 512 * 1024 ** 2, "NanoCpus": 10 ** 9, "PidsLimit": 64, "AutoRemove": True,
            "Ulimits": [{"Name": "nofile", "Soft": 64, "Hard": 64}, {"Name": "core", "Soft": 0, "Hard": 0},
                        {"Name": "fsize", "Soft": 0, "Hard": 0}],
        },
        "NetworkingConfig": {"EndpointsConfig": {}},
    }
    for k, v in over.items():
        if k.startswith("hc_"):
            b["HostConfig"][k[3:]] = v
        else:
            b[k] = v
    return b


def test_the_gates_own_create_passes():
    check_create(body(), cfg())


def test_config_problems():
    assert cfg().problems() == []
    assert any("pinned by digest" in p for p in cfg(images=("x/y:latest",)).problems())
    assert any("pinned by digest" in p for p in cfg(images=("x/y:",)).problems())
    assert any("bind roots" in p for p in cfg(bind_roots=("/mnt/x",)).problems())
    assert any("no networks" in p for p in cfg(networks=("code-sandbox",)).problems())
    assert any("PINNED_ARGV" in p for p in cfg(pinned_argv=()).problems())


def test_from_env_isolated_defaults_to_no_network():
    c = Config.from_env({"DOCKER_PROXY_ISOLATED": "1", "DOCKER_PROXY_IMAGES": IMG,
                         "DOCKER_PROXY_PINNED_ARGV": "python -m brain_core.attachments.worker"})
    assert c.networks == () and c.isolated and c.problems() == []


@pytest.mark.parametrize("over,match", [
    ({"hc_Binds": ["/:/host:rw"]}, "bind"),
    ({"hc_Binds": ["/mnt/cache:/x:ro"]}, "bind"),
    ({"hc_NetworkMode": "bridge"}, "network"),
    ({"hc_NetworkMode": "host"}, "network"),
    ({"hc_Privileged": True}, "Privileged|privileged"),
    ({"hc_CapAdd": ["SYS_ADMIN"]}, "CapAdd"),
    ({"hc_SecurityOpt": ["seccomp=unconfined"]}, "security option"),
    ({"hc_PidMode": "host"}, "PidMode"),
    ({"hc_Devices": [{"PathOnHost": "/dev/sda"}]}, "Devices"),
    ({"hc_ReadonlyRootfs": False}, "ReadonlyRootfs"),
    ({"hc_Memory": 4 * 1024 ** 3, "hc_MemorySwap": 4 * 1024 ** 3}, "Memory"),
    ({"hc_PidsLimit": 5000}, "PidsLimit"),
    ({"hc_Ulimits": [{"Name": "nofile", "Soft": -1, "Hard": -1}]}, "ulimit"),
    ({"hc_Ulimits": [{"Name": "nofile", "Soft": 100000, "Hard": 100000}]}, "ulimit"),
    ({"hc_Ulimits": [{"Name": "nproc", "Soft": 1, "Hard": 1}]}, "ulimit"),
    ({"hc_Ulimits": [{"Name": "core", "Soft": 1, "Hard": 1}]}, "ulimit"),
    ({"hc_Ulimits": [{"Name": "fsize", "Soft": 10 ** 12, "Hard": 10 ** 12}]}, "ulimit"),
    ({"hc_Ulimits": "x"}, "Ulimits"),
    ({"User": "0"}, "root|numeric"),
    ({"User": "0:0"}, "root"),
    ({"Image": "alpine:latest"}, "image"),
    ({"Image": f"ghcr.io/x/eri/attachment-sandbox@sha256:{'b' * 64}"}, "image"),
    ({"Labels": {}}, "label"),
    ({"Entrypoint": ["sh"], "Cmd": ["-c", "id"]}, "pinned command"),
    ({"Cmd": ["-m", "brain_core.attachments.worker", "--evil"]}, "pinned command"),
    ({"Entrypoint": None, "Cmd": None}, "pinned command"),
    ({"Volumes": {"/data": {}}}, "Volumes"),
    ({"Hostname": "x"}, "Hostname"),
    ({"Env": ["PYTHONPATH=/tmp"]}, "environment"),
    ({"Env": ["ld_preload=/x.so"]}, "environment"),
    ({"WorkingDir": "/tmp"}, "WorkingDir"),
    ({"StopSignal": "SIGUSR1"}, "StopSignal"),
    ({"Healthcheck": {"Test": ["CMD", "id"]}}, "Healthcheck"),
    ({"hc_Tmpfs": {"/tmp": "rw,size=0"}}, "tmpfs size"),
    ({"hc_Tmpfs": {"/tmp": "rw,size=1m,nr_inodes=0"}}, "nr_inodes"),
])
def test_isolated_mode_denies(over, match):
    with pytest.raises(Denied, match=match):
        check_create(body(**over), cfg())


def test_ulimits_still_refused_outside_isolated_mode():
    c = cfg(isolated=False, networks=("none",), pinned_argv=())
    with pytest.raises(Denied, match="Ulimits"):
        check_create(body(), c)
