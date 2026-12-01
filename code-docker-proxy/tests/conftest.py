# SPDX-License-Identifier: AGPL-3.0-only
"""Test infrastructure: a temporary bind root with a fake repository layout."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from docker_proxy import config as _config, hostplatform  # noqa: E402
from docker_proxy.config import Config  # noqa: E402

LABEL = "eri.code.session"
IMAGE = "registry.example/acme/code-sandbox"


@pytest.fixture
def use_platform(monkeypatch):
    """Switch the host platform profile (ERI_HOST_PLATFORM) for one test."""
    def _use(name):
        prof, paths = hostplatform.resolve(name)
        monkeypatch.setattr(_config, "FORBIDDEN_PATHS", paths)
        return prof
    return _use


@pytest.fixture(autouse=True)
def _generic_platform(use_platform):
    """Tests do not depend on the ERI_HOST_PLATFORM of whoever runs them."""
    use_platform("generic")


@pytest.fixture
def roots(tmp_path):
    base = os.path.realpath(str(tmp_path))
    projects = os.path.join(base, "projects")
    state = os.path.join(base, "state")
    for d in ("projects/demo/.git/worktrees/wt-code-demo-1", "projects/wt-code-demo-1",
              "projects/notes", "state/sessions/s1/agent", "outside"):
        os.makedirs(os.path.join(base, d))
    os.symlink(os.path.join(base, "outside"), os.path.join(projects, "escape"))
    return {"base": base, "projects": projects, "state": state}


@pytest.fixture
def cfg(roots):
    return Config(images=(IMAGE + ":", "code-sandbox:latest"), networks=("code-sandbox",),
                  bind_roots=(roots["projects"], roots["state"]), label=LABEL,
                  max_memory=8 * 1024 ** 3, max_pids=1024, max_nano_cpus=8 * 10 ** 9)


def good_body(roots, **over):
    """A create body as the docker CLI sends it for code-runner's engine run."""
    p, s = roots["projects"], roots["state"]
    hc = {
        "Binds": [f"{p}/wt-code-demo-1:/work:rw", f"{p}/demo/.git:{p}/demo/.git:ro",
                  f"{p}/demo/.git/worktrees/wt-code-demo-1:{p}/demo/.git/worktrees/wt-code-demo-1:rw",
                  f"{s}/sessions/s1/agent:/home/agent/.pi/agent:rw"],
        "ContainerIDFile": "", "LogConfig": {"Type": "", "Config": {}},
        "NetworkMode": "code-sandbox", "PortBindings": {}, "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0},
        "AutoRemove": True, "VolumeDriver": "", "VolumesFrom": None, "ConsoleSize": [0, 0],
        "CapAdd": None, "CapDrop": ["ALL"], "CgroupnsMode": "", "Dns": [], "DnsOptions": [],
        "DnsSearch": [], "ExtraHosts": None, "GroupAdd": None, "IpcMode": "", "Cgroup": "",
        "Links": None, "OomScoreAdj": 0, "PidMode": "", "Privileged": False, "PublishAllPorts": False,
        "ReadonlyRootfs": True, "SecurityOpt": ["no-new-privileges"],
        "Tmpfs": {"/tmp": "rw,nosuid,nodev,size=1g", "/home/agent": "rw,nosuid,nodev,size=512m"},
        "UTSMode": "", "UsernsMode": "", "ShmSize": 0, "Isolation": "", "CpuShares": 0,
        "Memory": 6 * 1024 ** 3, "NanoCpus": 6 * 10 ** 9, "CgroupParent": "", "BlkioWeight": 0,
        "Devices": [], "DeviceCgroupRules": None, "DeviceRequests": None, "MemoryReservation": 0,
        "MemorySwap": 6 * 1024 ** 3, "MemorySwappiness": -1, "OomKillDisable": None,
        "PidsLimit": 512, "Ulimits": None, "MaskedPaths": None, "ReadonlyPaths": None, "Init": None,
    }
    body = {
        "Hostname": "", "Domainname": "", "User": "1000:1000", "AttachStdin": True,
        "AttachStdout": True, "AttachStderr": True, "Tty": False, "OpenStdin": True, "StdinOnce": True,
        "Env": ["HOME=/home/agent", "LANG=C.UTF-8"], "Cmd": ["pi", "--mode", "rpc"],
        "Image": IMAGE + ":sha-abc1234", "Volumes": {}, "WorkingDir": "/work", "Entrypoint": None,
        "OnBuild": None, "Labels": {LABEL: "s1"}, "HostConfig": hc,
        "NetworkingConfig": {"EndpointsConfig": {"code-sandbox": {}}},
    }
    for k, v in over.items():
        if k.startswith("hc_"):
            if v is DELETE:
                hc.pop(k[3:], None)
            else:
                hc[k[3:]] = v
        elif v is DELETE:
            body.pop(k, None)
        else:
            body[k] = v
    return body


DELETE = object()
