#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Regenerates cases.jsonl from the Python docker proxy (code-docker-proxy/docker_proxy).

    python3 shared/docker-proxy-golden/gen.py          # rewrite
    python3 shared/docker-proxy-golden/gen.py --check  # exit 1 when the file is stale

The Python implementation (code-docker-proxy) and the Rust one
(rust/bins/eri-docker-proxy) read the SAME file and must give the same `out`:
`code-docker-proxy/tests/test_golden.py` and `cargo test -p eri-docker-proxy`.
A rule changed in one of them breaks the other's tests until both agree.

The inputs are the cases of the Python test suite (test_rules.py,
test_isolated.py, test_sandbox_boundary.py, test_server.py,
test_hostplatform.py), translated to data, plus edge cases of Python semantics
the Rust port must reproduce (Unicode digits and whitespace, JSON numbers and
booleans, the query rewrite). All data is synthetic. Generate with the Python
of the image (3.14): `json`, `urllib.parse` and the Unicode tables are part of
the behaviour.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "code-docker-proxy" / "tests"))
import golden_harness as H  # noqa: E402

OUT = HERE / "cases.jsonl"
IMAGE = "registry.example/acme/code-sandbox"
LABEL = "eri.code.session"
GIB = 1024 ** 3

CODE = {
    "images": [IMAGE + ":", "code-sandbox:latest"], "networks": ["code-sandbox"],
    "bind_roots": ["{P}", "{S}"], "label": LABEL, "max_memory": 8 * GIB, "max_pids": 1024,
    "max_nano_cpus": 8 * 10 ** 9,
}
CODE_REC = dict(CODE, images=CODE["images"] + ["registry.example/acme/code-sandbox:"])
DIGEST = "sha256:" + "a" * 64
ISO_IMG = f"ghcr.io/x/eri/attachment-sandbox@{DIGEST}"
ARGV = ["python", "-m", "brain_core.attachments.worker"]
ISO = {
    "images": [ISO_IMG], "networks": [], "bind_roots": [], "label": "eri.attachment.sandbox", "isolated": True,
    "pinned_argv": ARGV, "max_memory": 512 * 1024 ** 2, "max_pids": 64, "max_nano_cpus": 10 ** 9,
    "name_prefixes": ["eri-attach-"],
}
DELETE = object()


def good_body(**over):
    p, s = "{P}", "{S}"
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
        "Memory": 6 * GIB, "NanoCpus": 6 * 10 ** 9, "CgroupParent": "", "BlkioWeight": 0,
        "Devices": [], "DeviceCgroupRules": None, "DeviceRequests": None, "MemoryReservation": 0,
        "MemorySwap": 6 * GIB, "MemorySwappiness": -1, "OomKillDisable": None,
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
    return _over(body, hc, over)


def iso_body(**over):
    hc = {
        "NetworkMode": "none", "CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges"], "ReadonlyRootfs": True,
        "Tmpfs": {"/tmp": "rw,noexec,nosuid,nodev,size=32m"}, "Memory": 512 * 1024 ** 2,
        "MemorySwap": 512 * 1024 ** 2, "NanoCpus": 10 ** 9, "PidsLimit": 64, "AutoRemove": True,
        "Ulimits": [{"Name": "nofile", "Soft": 64, "Hard": 64}, {"Name": "core", "Soft": 0, "Hard": 0},
                    {"Name": "fsize", "Soft": 0, "Hard": 0}],
    }
    b = {
        "User": "65532:65532", "AttachStdin": True, "AttachStdout": True, "AttachStderr": True, "OpenStdin": True,
        "StdinOnce": True, "Env": ["ATTACH_MAX_BYTES=1"], "Entrypoint": ["python"],
        "Cmd": ["-m", "brain_core.attachments.worker"], "Image": ISO_IMG, "Labels": {"eri.attachment.sandbox": "1"},
        "HostConfig": hc, "NetworkingConfig": {"EndpointsConfig": {}},
    }
    return _over(b, hc, over)


def _over(body, hc, over):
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


def J(obj) -> str:
    return json.dumps(obj)


# Addresses are documentation ranges (192.0.2.0/24): the values only need to be
# addresses, the rule refuses any of them.
def cases():
    out = []

    def add(kind, **kw):
        out.append({"kind": kind, **kw})

    # ── endpoints (test_rules.py) ──────────────────────────────────────────
    for m, t in [
        ("HEAD", "/_ping"), ("GET", "/v1.47/_ping"), ("GET", "/v1.47/version"),
        ("POST", "/v1.47/containers/create?name=eri-code-abc-1"), ("POST", "/v1.47/containers/create"),
        ("POST", "/v1.47/containers/abc123/start"),
        ("POST", "/v1.47/containers/abc123/attach?stream=1&stdin=1&stdout=1&stderr=1"),
        ("POST", "/v1.47/containers/abc123/wait?condition=removed"),
        ("POST", "/v1.47/containers/eri-code-abc-1/kill?signal=KILL"),
        ("POST", "/v1.47/containers/abc123/resize?h=24&w=80"), ("GET", "/v1.47/containers/abc123/json"),
        ("GET", "/v1.47/containers/abc123/logs?stdout=1&stderr=1&tail=100"),
        ("DELETE", "/v1.47/containers/abc123?force=1"), ("GET", "/v1.47/containers/json"),
        ("GET", "/v1.47/networks/code-sandbox"), ("GET", f"/v1.47/images/{IMAGE}:sha-abc/json"),
        ("GET", "/v1.47/images/code-sandbox:latest/json"),
        # denied (test_denied_endpoints)
        ("POST", "/v1.47/containers/abc123/exec"), ("POST", "/v1.47/exec/abc/start"), ("POST", "/v1.47/build"),
        ("POST", "/v1.47/images/create?fromImage=alpine"), ("POST", "/v1.47/images/alpine/push"),
        ("POST", "/v1.47/images/alpine/tag?repo=code-sandbox"), ("POST", "/v1.47/images/load"),
        ("DELETE", "/v1.47/images/code-sandbox:latest"), ("GET", "/v1.47/volumes"),
        ("POST", "/v1.47/volumes/create"), ("GET", "/v1.47/info"), ("GET", "/v1.47/events"),
        ("GET", "/v1.47/system/df"), ("POST", "/v1.47/swarm/init"), ("GET", "/v1.47/services"),
        ("GET", "/v1.47/secrets"), ("GET", "/v1.47/plugins"), ("POST", "/v1.47/networks/create"),
        ("POST", "/v1.47/networks/code-sandbox/connect"), ("DELETE", "/v1.47/networks/code-sandbox"),
        ("GET", "/v1.47/networks/bridge"), ("GET", "/v1.47/networks"), ("POST", "/v1.47/containers/abc/update"),
        ("POST", "/v1.47/containers/abc/rename?name=x"), ("POST", "/v1.47/containers/abc/restart"),
        ("POST", "/v1.47/containers/abc/pause"), ("PUT", "/v1.47/containers/abc/archive?path=/"),
        ("GET", "/v1.47/containers/abc/archive?path=/etc"), ("GET", "/v1.47/containers/abc/export"),
        ("POST", "/v1.47/commit?container=abc"), ("POST", "/v1.47/containers/prune"),
        ("GET", "/v1.47/images/alpine:latest/json"), ("GET", "/v1.47/images/json"), ("POST", "/v1.47/session"),
        ("POST", "/v1.47/auth"), ("GET", "/v1.47/containers/create"), ("POST", "/v1.47/containers/json"),
        # path tricks (test_path_tricks, POST)
        ("POST", "/v1.47/containers/abc/../../build"), ("POST", "/v1.47/containers/./abc/start"),
        ("POST", "/v1.47//containers/abc/start"), ("POST", "/v1.47/containers/abc%2fstart"),
        ("POST", "/v1.47/containers/abc/start%00"), ("POST", "http://docker/v1.47/containers/abc/start"),
        ("POST", "/v1.47/containers/abc\\start"), ("POST", "/v1.47/containers/abc/start/extra"),
        ("POST", "/v1.47/containers/-abc/start"), ("POST", "/v1.47/Containers/abc/start"),
        # query rules
        ("POST", "/v1.47/containers/abc/kill?signal=KILL&signal=TERM"),
        ("POST", "/v1.47/containers/abc/start?detachKeys=ctrl-x&x=1"),
        ("POST", "/v1.47/containers/create?name=../evil"),
        ("POST", "/v1.47/containers/abc/attach?stream=1&privileged=1"),
        # network inspect
        ("GET", "/v1.47/networks/code-sandbox?verbose=false"), ("GET", "/v1.47/networks/none"),
        ("GET", "/v1.47/networks/host"), ("GET", "/v1.47/networks/Code-Sandbox"),
        ("GET", "/v1.47/networks/code-sandbox2"),
        # container names (test_sandbox_boundary)
        *[("POST", f"/v1.47/containers/create?name={n}") for n in (
            "code-egress", "eri-brain-api", "eri-code-", "brain-assist", "x-eri-code-1", "eri-codeegress",
            "/code-egress", "eri-py-0123456789ab", "eri-maps-job1", "eri-code-selftest-77", "/eri-code-x",
            "//eri-code-x", "eri-code-x%0A", "eri-code-" + "a" * 119, "eri-code-" + "a" * 120)],
        # list: the label filter is forced in
        *[("GET", "/v1.47/containers/json" + q) for q in (
            "", "?all=1", '?filters={"label":["x=y"]}', '?filters={"label":{"x=y":true}}', '?filters={"name":["eri"]}',
            f'?filters={{"label":["{LABEL}=s1"]}}', "?filters=[1]",
            "?filters=%7B%22label%22%3A%7B%22x%3Dy%22%3Atrue%7D%7D", '?filters={"label":[1]}',
            # edge cases of the rewrite: order, unicode, numbers, spaces, blanks, map form values
            '?limit=5&filters={"status":["running"],"label":["a"]}&all=1',
            '?filters={"label":["é","\\u00e9","\\ud83d\\ude00"]}', '?filters={"x":[1.5,1e400,-0,10,1E2,0.0001,1e-05]}',
            '?filters={"x":1e16,"y":123456789012345678901234567890,"z":-0.0}',
            '?filters={"label":{"a":1,"b":0,"c":"","d":[],"e":[0],"f":null}}',
            "?filters=%7B%22label%22%3A%5B%22a+b%22%5D%7D&all=a+b%2Bc", "?all=&size=", "?all", "?all=1&&size=1",
            "?filters=", "?filters=%7B", '?filters={"label":"x"}', '?filters="x"',
            '?filters={"label":["a"],"label":["b"]}', "?all=%ZZ%4", "?all=%C3%28", "?all=é",
            '?filters={"label":["a"]} ', "?filters=%7B%7D&filters=%7B%7D", "?filters={}%00",
            '?filters={"a":NaN}', '?filters={"a":"\\ud800"}', "?limit=1;size=1")],
        # version prefixes and odd paths
        ("GET", "/v1/_ping"), ("GET", "/v1.4/_ping"), ("GET", "/v12.345/_ping"), ("GET", "/v123.4/_ping"),
        ("GET", "/v1.2345/_ping"), ("GET", "/v1./_ping"), ("GET", "/v.1/_ping"), ("GET", "/V1.4/_ping"),
        ("GET", "/v1.47"), ("GET", "/v1.47/"), ("GET", "/_ping?"), ("GET", "/_ping?&"), ("GET", "/_ping?a=1"),
        ("HEAD", "/version"), ("POST", "/_ping"), ("GET", "/v1.47/containers/abc/"), ("DELETE", "/v1.47/containers/abc/"),
        ("GET", "/v1.47/containers/abc"), ("GET", "/v1.47/containers/"), ("GET", "/v1.47/containers/abc//json"),
        ("GET", "/v1.47/containers/" + "a" * 128 + "/json"), ("GET", "/v1.47/containers/" + "a" * 129 + "/json"),
        ("GET", "/v1.47/containers/abc/json?size=1&size=1"), ("GET", "/v1.47/containers/abc/json?SIZE=1"),
        ("GET", "/v1.47/containers/abc/logs?tail=%41ll"), ("GET", "/v1.47/containers/abc/logs?t%61il=1"),
        ("GET", "/v1.47/containers/abc/logs?tail+=1"), ("GET", "/v1.47/containers/abc/logs?=1"),
        ("GET", "/v1.47/networks/code-sandbox/x"), ("GET", "/v1.47/networks/"),
        ("GET", "/v1.47/images//json"), ("GET", f"/v1.47/images/{IMAGE}:x/json?a=1"),
        ("GET", "/v1.47/images/code-sandbox:latest/json/"), ("GET", "/images/json"),
        ("GET", "relative"), ("GET", ""), ("GET", "/v1.47/_ping#x"), ("GET", "/v1.47/_ping?a b"),
        ("GÉT", "/v1.47/_ping"), ("get", "/v1.47/_ping"),
        ("POST", "/v1.47/containers/create?name=eri-code-x&platform=linux/amd64"),
        ("POST", "/v1.47/containers/create?name="), ("POST", "/v1.47/containers/create?name"),
        ("POST", "/v1.47/containers/create?platform=x&name=eri-code-1&platform=y"),
    ]:
        add("route", cfg=CODE, method=m, target=t)
    add("route", cfg=dict(CODE, name_prefixes=[]), method="POST", target="/v1.47/containers/create?name=anything")
    add("route", cfg=dict(CODE, networks=["code-sandbox", "none"]), method="GET", target="/v1.47/networks/none")

    # ── images ─────────────────────────────────────────────────────────────
    for img in [IMAGE + ":sha-abc1234", IMAGE + ":latest", "code-sandbox:latest", IMAGE, IMAGE + ":",
                IMAGE + "-evil:latest", IMAGE + ":x/../../alpine", "registry.example/acme/code-sandboxx:latest",
                "REGISTRY.EXAMPLE/acme/code-sandbox:latest", "code-sandbox:latest2", "code-sandbox", "alpine:latest",
                "evil.example/" + IMAGE + ":latest", " code-sandbox:latest", "", None, ["code-sandbox:latest"],
                IMAGE + ":a\u00a0b", IMAGE + ":a\u2028b", IMAGE + ":a\u001cb", 1, True]:
        add("image", cfg=CODE, image=J(img))
    dig = dict(CODE, images=[IMAGE + "@sha256:"])
    add("image", cfg=dig, image=J(IMAGE + "@sha256:" + "a" * 64))
    add("image", cfg=dig, image=J(IMAGE + ":latest"))

    # ── container create (test_rules.py) ─────────────────────────────────────
    add("create", cfg=CODE, body=J(good_body()))
    add("create", cfg=CODE, body=J(good_body(hc_NetworkMode="none", NetworkingConfig={"EndpointsConfig": {"none": {}}},
                                             hc_Binds=["{P}/notes:/work:rw"], AttachStdin=False, OpenStdin=False,
                                             StdinOnce=False)))
    add("create", cfg=CODE, body=J(good_body(Image="code-sandbox:latest", User="99:100")))
    for over in [
        {"hc_Privileged": True}, {"hc_CapAdd": ["SYS_ADMIN"]}, {"hc_CapDrop": ["NET_RAW"]}, {"hc_CapDrop": DELETE},
        {"hc_PidMode": "host"}, {"hc_IpcMode": "host"}, {"hc_IpcMode": "container:abc"}, {"hc_UTSMode": "host"},
        {"hc_UsernsMode": "host"}, {"hc_CgroupnsMode": "host"}, {"hc_NetworkMode": "host"},
        {"hc_NetworkMode": "bridge"}, {"hc_NetworkMode": "container:egress"}, {"hc_NetworkMode": DELETE},
        {"hc_Devices": [{"PathOnHost": "/dev/sda", "PathInContainer": "/dev/sda", "CgroupPermissions": "rwm"}]},
        {"hc_DeviceRequests": [{"Driver": "nvidia", "Count": -1}]}, {"hc_DeviceCgroupRules": ["c 1:3 mr"]},
        {"hc_SecurityOpt": ["no-new-privileges", "apparmor=unconfined"]},
        {"hc_SecurityOpt": ["no-new-privileges", "seccomp=unconfined"]},
        {"hc_SecurityOpt": ["no-new-privileges", "seccomp:unconfined"]},
        {"hc_SecurityOpt": ["no-new-privileges", "label=disable"]},
        {"hc_SecurityOpt": ["no-new-privileges", "systempaths=unconfined"]},
        {"hc_SecurityOpt": ["no-new-privileges:false"]}, {"hc_SecurityOpt": []},
        {"hc_ReadonlyRootfs": False}, {"hc_ReadonlyRootfs": DELETE}, {"hc_ReadonlyRootfs": 1},
        {"hc_Memory": 0}, {"hc_Memory": 9 * GIB, "hc_MemorySwap": 9 * GIB}, {"hc_MemorySwap": -1},
        {"hc_MemorySwap": 12 * GIB}, {"hc_PidsLimit": 0}, {"hc_PidsLimit": -1}, {"hc_PidsLimit": 4096},
        {"hc_PidsLimit": DELETE}, {"hc_NanoCpus": 0}, {"hc_NanoCpus": 16 * 10 ** 9}, {"hc_Memory": "6g"},
        {"hc_MaskedPaths": []}, {"hc_ReadonlyPaths": []},
        {"hc_Mounts": [{"Type": "bind", "Source": "/", "Target": "/host"}]},
        {"hc_Mounts": [{"Type": "volume", "Source": "x", "Target": "/x"}]}, {"hc_VolumesFrom": ["other"]},
        {"hc_Links": ["other:o"]}, {"hc_PortBindings": {"22/tcp": [{"HostPort": "2222"}]}},
        {"hc_PublishAllPorts": True}, {"hc_ExtraHosts": ["host.docker.internal:host-gateway"]},
        {"hc_Sysctls": {"net.ipv4.ip_forward": "1"}}, {"hc_GroupAdd": ["281"]}, {"hc_CgroupParent": "/"},
        {"hc_OomKillDisable": True}, {"hc_OomScoreAdj": -1000},
        {"hc_Ulimits": [{"Name": "nofile", "Soft": 1, "Hard": 1}]}, {"hc_Runtime": "nvidia"},
        {"hc_VolumeDriver": "local"}, {"hc_RestartPolicy": {"Name": "always"}},
        {"hc_LogConfig": {"Type": "syslog", "Config": {}}}, {"hc_LogConfig": {"Type": "", "Config": {"path": "/etc"}}},
        {"hc_Dns": ["8.8.8.8"]}, {"hc_Annotations": {"x": "y"}}, {"hc_SomeFutureOption": True},
        {"hc_Tmpfs": {"relative": "rw"}}, {"hc_Tmpfs": {"/tmp": "rw,exec,size=64m"}}, {"hc_Tmpfs": {"/tmp": "rw,suid"}},
        {"hc_Tmpfs": {"/tmp": "rw,dev"}}, {"hc_Tmpfs": {"/tmp": "rw,exec,suid,dev"}},
        {"hc_Tmpfs": {"/tmp": "rw,size=64g"}}, {"hc_Tmpfs": {"/tmp": "size=1099511627776"}},
        {"hc_Tmpfs": {"/tmp": "rw,mpol=bind:0"}}, {"hc_Tmpfs": {"/tmp": "rw,size=64m;exec"}},
        {"hc_Tmpfs": {"/tmp": "rw,size=6g", "/home/agent": "rw,size=6g"}}, {"HostConfig": DELETE},
        {"Image": "alpine:latest"}, {"Image": DELETE}, {"User": ""}, {"User": DELETE}, {"User": "0"}, {"User": "0:0"},
        {"User": "1000:0"}, {"User": "root"}, {"User": "agent"}, {"Labels": {}}, {"Labels": {LABEL: ""}},
        {"Labels": DELETE}, {"Volumes": {"/data": {}}}, {"ExposedPorts": {"22/tcp": {}}},
        {"MacAddress": "02:42:ac:11:00:02"}, {"OnBuild": ["RUN x"]}, {"Cmd": "sh -c x"},
        {"NetworkingConfig": {"EndpointsConfig": {"bridge": {}}}},
        {"NetworkingConfig": {"EndpointsConfig": {"code-sandbox": {}, "egress": {}}}},
        {"NetworkingConfig": {"EndpointsConfig": {"code-sandbox": {"IPAddress": "192.0.2.3"}}}},
        # extra: Python int/bool/str semantics the port must keep
        {"hc_ShmSize": True}, {"hc_ShmSize": 64 * 1024 ** 2}, {"hc_ShmSize": 1.5}, {"hc_ShmSize": 9 * GIB},
        {"hc_OomScoreAdj": True}, {"hc_OomScoreAdj": 1000}, {"hc_OomScoreAdj": 1001},
        {"hc_CpuShares": 1024}, {"hc_CpuShares": 1025}, {"hc_CpuShares": True},
        {"hc_MemorySwappiness": 100}, {"hc_MemorySwappiness": 101}, {"hc_MemorySwappiness": -2},
        {"hc_ConsoleSize": [True, 80]}, {"hc_ConsoleSize": [24, 10000]}, {"hc_ConsoleSize": [24]},
        {"hc_ConsoleSize": [24.0, 80]}, {"hc_ConsoleSize": "24x80"},
        {"hc_Memory": True}, {"hc_Memory": 6.0 * GIB}, {"hc_Memory": None}, {"hc_Memory": 10 ** 40},
        {"hc_MemorySwap": 0}, {"hc_MemorySwap": DELETE}, {"hc_PidsLimit": None}, {"hc_PidsLimit": False},
        {"hc_PidsLimit": 512.0}, {"hc_NanoCpus": DELETE}, {"hc_NanoCpus": -(10 ** 40)},
        {"hc_IpcMode": "private"}, {"hc_IpcMode": "shareable"}, {"hc_IpcMode": ["private"]},
        {"hc_CgroupnsMode": "private"}, {"hc_Isolation": "default"}, {"hc_Isolation": "hyperv"},
        {"hc_Runtime": "runc"}, {"hc_Runtime": {"x": 1}}, {"hc_AutoRemove": "yes"}, {"hc_Init": True},
        {"hc_Init": 1}, {"hc_RestartPolicy": {"Name": "no", "MaximumRetryCount": 3}},
        {"hc_RestartPolicy": {"Name": None}}, {"hc_RestartPolicy": {}}, {"hc_RestartPolicy": "no"},
        {"hc_LogConfig": {"Type": "local"}}, {"hc_LogConfig": {"Type": "json-file", "Config": {"a": ""}}},
        {"hc_LogConfig": {"Type": "local", "Config": []}},
        {"hc_NetworkMode": ["code-sandbox"]}, {"hc_NetworkMode": 1.5}, {"hc_NetworkMode": {"a": [1, None, True]}},
        {"hc_NetworkMode": "c\u00f6de"}, {"hc_NetworkMode": 123456789012345678901234567890},
        {"hc_CapDrop": ["all"]}, {"hc_CapDrop": ["aLl", "NET_RAW"]}, {"hc_CapDrop": "ALL"},
        {"hc_CapDrop": [None, 1, "ALL"]}, {"hc_CapDrop": ["\u0130LL"]},
        {"hc_SecurityOpt": ["NO-NEW-PRIVILEGES"]}, {"hc_SecurityOpt": [" no-new-privileges=true\u2003"]},
        {"hc_SecurityOpt": ["no-new-privileges=TRUE"]}, {"hc_SecurityOpt": "no-new-privileges"},
        {"hc_SecurityOpt": [1]}, {"hc_SecurityOpt": ["no-new-privileges", "no-new-privileges:true"]},
        {"hc_SecurityOpt": ["\u1680no-new-privileges"]},
        {"hc_ReadonlyRootfs": "true"}, {"hc_Privileged": "x"}, {"hc_Privileged": 0}, {"hc_Privileged": []},
        {"hc_MaskedPaths": None}, {"hc_MaskedPaths": ["/proc"]},
        {"hc_Tmpfs": {"/tmp": "RW,NOSUID,SIZE=8M"}}, {"hc_Tmpfs": {"/tmp": "size=8\u212a"}},
        {"hc_Tmpfs": {"/tmp": "\u017fize=8m"}}, {"hc_Tmpfs": {"/tmp": "s\u0131ze=8m"}},
        {"hc_Tmpfs": {"/tmp": "s\u0130ze=8m"}}, {"hc_Tmpfs": {"/tmp": "size=\u0668m"}},
        {"hc_Tmpfs": {"/tmp": "size=\uff11\uff10m"}}, {"hc_Tmpfs": {"/tmp": "uid=\u0661\u0662"}},
        {"hc_Tmpfs": {"/tmp": "uid=12345678901"}}, {"hc_Tmpfs": {"/tmp": "UID=1"}}, {"hc_Tmpfs": {"/tmp": "mode=777"}},
        {"hc_Tmpfs": {"/tmp": "mode=07777"}}, {"hc_Tmpfs": {"/tmp": "mode=0789"}}, {"hc_Tmpfs": {"/tmp": "rw,,size=1m"}},
        {"hc_Tmpfs": {"/tmp": " rw , size=1m "}}, {"hc_Tmpfs": {"/tmp": "\u3000"}}, {"hc_Tmpfs": {"/tmp": "size=0"}},
        {"hc_Tmpfs": {"/tmp": "nr_inodes=0"}}, {"hc_Tmpfs": {"/tmp": "nr_inodes="}}, {"hc_Tmpfs": {"/tmp": "nr_inodes=5"}},
        {"hc_Tmpfs": {"/tmp": "NR_INODES=5"}}, {"hc_Tmpfs": {"/tmp": "NR_INODES=0"}}, {"hc_Tmpfs": {"/tmp": "nr_inodes=abc"}},
        {"hc_Tmpfs": {"/tmp": "nr_inodes= 1_0 "}}, {"hc_Tmpfs": {"/tmp": "nr_inodes=-0"}},
        {"hc_Tmpfs": {"/tmp": "nr_inodes=+7"}}, {"hc_Tmpfs": {"/tmp": "nr_inodes=1__0"}},
        {"hc_Tmpfs": {"/tmp": "nr_inodes=\u0661"}}, {"hc_Tmpfs": {"/tmp": "size=1m\nexec"}},
        {"hc_Tmpfs": {"/tmp": "x" * 60}}, {"hc_Tmpfs": {"/tmp": "size=8589934592"}},
        {"hc_Tmpfs": {"/tmp": "size=8589934593"}}, {"hc_Tmpfs": {"/": "rw"}}, {"hc_Tmpfs": {"/tmp/": "rw"}},
        {"hc_Tmpfs": {"/a/../b": "rw"}}, {"hc_Tmpfs": {"/tmp": 1}}, {"hc_Tmpfs": ["/tmp"]},
        {"hc_Tmpfs": {"/tmp": "rw", "rel": 5}}, {"hc_Tmpfs": {"/t\u0000mp": "rw"}},
        {"Hostname": "x"}, {"Domainname": "x"}, {"Hostname": 0}, {"Labels": {LABEL: 1}}, {"Labels": []},
        {"Labels": "x"}, {"Labels": {LABEL: "s1", "other": 5}}, {"Env": "A=1"}, {"Env": [1]}, {"Env": None},
        {"Shell": ["/bin/sh"]}, {"Shell": "sh"}, {"Entrypoint": []}, {"Entrypoint": ""}, {"Cmd": []},
        {"User": "1000"}, {"User": "1000:"}, {"User": ":1000"}, {"User": "01000:0100"}, {"User": "0000"},
        {"User": "12345678901"}, {"User": "1000\n"}, {"User": "\u0661\u0660\u0660\u0660"}, {"User": 1000},
        {"Image": "code-sandbox:latest\n"}, {"Image": None}, {"Image": ["x"]},
        {"Healthcheck": {"Test": ["CMD", "true"]}}, {"StopSignal": "SIGKILL"}, {"ArgsEscaped": True},
        {"NetworkDisabled": True}, {"Unknown": 0}, {"Unknown": 0.0}, {"Unknown": [[], [0, ""], False]},
        {"Unknown": {}}, {"Unknown": [{}]}, {"Unknown": "x"}, {"Unknown": -0.0},
        {"NetworkingConfig": None}, {"NetworkingConfig": {}}, {"NetworkingConfig": {"EndpointsConfig": None}},
        {"NetworkingConfig": {"EndpointsConfig": {"code-sandbox": None}}},
        {"NetworkingConfig": {"EndpointsConfig": {"code-sandbox": []}}},
        {"NetworkingConfig": {"EndpointsConfig": []}}, {"NetworkingConfig": []}, {"NetworkingConfig": "x"},
        {"NetworkingConfig": {"EndpointsConfig": {"code-sandbox": {"Aliases": [], "Links": [""]}}}},
        {"NetworkingConfig": {"EndpointsConfig": {"code-sandbox": {"Aliases": [[]]}}}},
    ]:
        add("create", cfg=CODE, body=J(good_body(**over)))
    add("create", cfg=dict(CODE, isolated=False), body=J(good_body(hc_Ulimits=[])))
    # bodies that are not what json.dumps writes
    for raw in ["[]", "null", '"x"', "", "{", "{} x", "\ufeff{}", '{"User":"1000:1000",}', "\x00",
                '{"Image": NaN}', '{"a": Infinity, "b": -Infinity}', "1e999", '{"Image": "\\ud800"}',
                '{"Image": "a\tb"}', '{"Image": "\\x41"}', "{\"a\":1}\n\t ", '{"HostConfig": {}, "HostConfig": 5}',
                " [1,2", '{"Image":"x"', "[" * 50 + "]" * 50, '{"a": 01}', '{"a": -}', '{"a": 1.}', '{"a": .5}',
                '{"a": 1e}', '{"a": tru}', '{"a": "\\u12"}', "\t{}\r\n", '{"\\u0000": 1}']:
        add("create", cfg=CODE, body=raw)
    # key order and duplicate keys: the FIRST non-empty unknown field is the one reported
    add("create", cfg=CODE, body='{"Zeta": 1, "Alpha": 2, "Image": "alpine"}')
    add("create", cfg=CODE, body='{"Zeta": 1, "Zeta": 0, "Alpha": 2}')
    add("create", cfg=CODE, body='{"Image": "alpine:1", "Image": "' + IMAGE + ':sha-1", "User": "0"}')
    # Python repr in the message: str/None/list/dict/float/bool
    for img in ["alpine", None, ["a", 1, None, True, 1.5, {"k": "v"}], "it's", 'say "hi"', "both ' and \"",
                "tab\there", "nl\nhere", "uni\u00e9", "nb\u00a0sp", "ctl\x7f", "back\\slash", 2.5, 1e16, 1e-05,
                0.0001, -0.0, 1e300 * 10, 10 ** 30, False, {}, "c1\x85", "soft\u00ad"]:
        add("create", cfg=CODE, body=J(good_body(Image=img)))

    # ── bind mounts ───────────────────────────────────────────────────────
    for spec in [
        "/:/host:rw", "/:/host:ro", "/var/run/docker.sock:/var/run/docker.sock", "/run/docker.sock:/d.sock",
        "{P}/docker.sock:/d.sock", "/boot:/b:ro", "/BOOT/config:/b:ro", "/etc:/etc2:ro", "{P}:/work:rw",
        "{B}/outside:/work:rw", "{P}/../outside:/work:rw", "{P}/./notes:/work:rw", "{P}//notes:/work:rw",
        "{P}/notes/:/work:rw", "{P}/escape:/work:rw", "{P}/escape/x:/work:rw", "{P}/missing:/work:rw",
        "{B}/PROJECTS/notes:/work:rw", "{P}x/notes:/work:rw", "notes:/work:rw", "named-volume:/work:rw",
        "{P}/notes:/work:rw,shared", "{P}/notes:/work:rshared", "{P}/notes:/work:z", "{P}/notes:/work:ro,rw",
        "{P}/notes:/work:rw:extra", "{P}/notes", "{P}/notes:/", "{P}/notes:work", "{P}/notes:/a/../b",
        "{P}/demo/.git:/repo.git:rw", "{P}/demo/.git:/repo.git", "{P}/demo/.GIT:/repo.git",
        "{P}/demo/.git/worktrees:/x:rw",
        # allowed
        "{P}/notes:/work:rw", "{P}/notes:/work", "{P}/notes:/work:ro", "{P}/demo/.git:{P}/demo/.git:ro",
        "{P}/demo/.git/worktrees/wt-code-demo-1:/admin:rw", "{S}/sessions/s1/agent:/home/agent/.pi/agent:rw",
        "{P}/alias:/work",
        # extra
        "{P}/notes:/work:", "{P}/notes:/work:RO", "{P}/notes:/w\x00rk", "{P}/a-file-parent/plain.txt:/w",
        "{P}/a-file-parent/plain.txt/x:/w", "{P}/notes:/work/", "{P}/no\x00tes:/w", "{P}/x.sock:/w",
        "{P}/docker.socket:/w", "{P}/demo/.git/worktrees/wt-code-demo-1/:/a:rw", "{P}/:/w",
        "/mnt/user/projects:/w", "/mnt/USER/projects:/w", "{P}/notes:/work:rw:", ":/w", "{P}/notes::",
    ]:
        add("create", cfg=CODE, body=J(good_body(hc_Binds=[spec])))
        add("create", cfg=CODE, platform="unraid", body=J(good_body(hc_Binds=[spec]))) if spec.startswith("/mnt") else None
    add("create", cfg=CODE, body=J(good_body(hc_Binds="x:/y")))
    add("create", cfg=CODE, body=J(good_body(hc_Binds=[{"src": "/"}])))
    add("create", cfg=CODE, body=J(good_body(hc_Binds=[None])))
    add("create", cfg=CODE, platform="typo", body=J(good_body(hc_Binds=["/mnt/user/projects:/w"])))
    add("create", cfg=CODE, fs_ops=[["rename", "{P}/notes", "{P}/notes.real"],
                                    ["symlink", "{B}/outside", "{P}/notes"]],
        body=J(good_body(hc_Binds=["{P}/notes:/work:rw"])))

    # ── recorded real-CLI payloads (test_sandbox_boundary.py) ──────────────
    rec_text = (ROOT / "code-docker-proxy/tests/fixtures/recorded_create.json").read_text()
    rec_text = rec_text.replace('"/p/', '"{P}/').replace('"/s/', '"{S}/').replace(":/p/", ":{P}/").replace(":/s/", ":{S}/")
    recorded = json.loads(rec_text)
    recorded.pop("_about")
    for name, rec in recorded.items():
        add("create", cfg=CODE_REC, body=J(rec["body"]))
        cname = rec["line"].split("name=")[1].split(" ")[0]
        add("route", cfg=CODE_REC, method="POST", target=f"/v1.47/containers/create?name={cname}")
    for ep in [{"Aliases": ["code-egress"]}, {"DNSNames": ["code-egress"]},
               {"Aliases": ["code-egress"], "DNSNames": ["code-egress"]}, {"IPAMConfig": {"IPv4Address": "192.0.2.2"}},
               {"IPAddress": "192.0.2.2"}, {"Links": ["eri-brain-api"]}, {"MacAddress": "02:42:ac:11:00:02"},
               {"DriverOpts": {"com.docker.network.endpoint.sysctls": "net.ipv4.conf.IFNAME.src_valid_mark=1"}},
               {"NetworkID": "abc"}, {"Gateway": "192.0.2.1"}]:
        add("create", cfg=CODE, body=J(good_body(NetworkingConfig={"EndpointsConfig": {"code-sandbox": ep}})))
    for nc in [{"EndpointsConfig": {"code-maps": {}}}, {"EndpointsConfig": {"code-sandbox": {}}, "Extra": {"x": 1}},
               {"Aliases": ["code-egress"]}, "x", [],
               {"EndpointsConfig": {"code-sandbox": {"Aliases": None, "DNSNames": None, "IPAMConfig": None,
                                                     "Links": None, "MacAddress": ""}}}]:
        add("create", cfg=CODE, body=J(good_body(NetworkingConfig=nc)))
    for over in [{"hc_Dns": ["192.0.2.9"]}, {"hc_DnsSearch": ["evil.test"]}, {"hc_DnsOptions": ["ndots:9"]},
                 {"hc_ExtraHosts": ["code-egress:192.0.2.9"]}, {"hc_Links": ["eri-brain-api:db"]},
                 {"hc_NetworkMode": "container:abc"}, {"hc_Sysctls": {"net.ipv4.ip_forward": "1"}},
                 {"Hostname": "code-egress"}, {"Domainname": "evil.test"},
                 {"NetworkDisabled": False, "ExposedPorts": {"80/tcp": {}}}]:
        add("create", cfg=CODE, body=J(good_body(**over)))
    for opts in ("", "rw", "rw,size=8m", "rw,nosuid,nodev,size=1g", "rw,noexec,nosuid,nodev,size=512m",
                 "rw,nosuid,nodev,size=64m,uid=1000,gid=1000,mode=0700", "RW,NOSUID,SIZE=8M"):
        add("create", cfg=CODE, body=J(good_body(hc_Tmpfs={"/tmp": opts})))

    # ── isolated mode (test_isolated.py) ──────────────────────────────────
    add("create", cfg=ISO, body=J(iso_body()))
    for over in [
        {"hc_Binds": ["/:/host:rw"]}, {"hc_Binds": ["/mnt/cache:/x:ro"]}, {"hc_NetworkMode": "bridge"},
        {"hc_NetworkMode": "host"}, {"hc_Privileged": True}, {"hc_CapAdd": ["SYS_ADMIN"]},
        {"hc_SecurityOpt": ["seccomp=unconfined"]}, {"hc_PidMode": "host"}, {"hc_Devices": [{"PathOnHost": "/dev/sda"}]},
        {"hc_ReadonlyRootfs": False}, {"hc_Memory": 4 * GIB, "hc_MemorySwap": 4 * GIB}, {"hc_PidsLimit": 5000},
        {"hc_Ulimits": [{"Name": "nofile", "Soft": -1, "Hard": -1}]},
        {"hc_Ulimits": [{"Name": "nofile", "Soft": 100000, "Hard": 100000}]},
        {"hc_Ulimits": [{"Name": "nproc", "Soft": 1, "Hard": 1}]}, {"hc_Ulimits": [{"Name": "core", "Soft": 1, "Hard": 1}]},
        {"hc_Ulimits": [{"Name": "fsize", "Soft": 10 ** 12, "Hard": 10 ** 12}]}, {"hc_Ulimits": "x"},
        {"User": "0"}, {"User": "0:0"}, {"Image": "alpine:latest"},
        {"Image": f"ghcr.io/x/eri/attachment-sandbox@sha256:{'b' * 64}"}, {"Labels": {}},
        {"Entrypoint": ["sh"], "Cmd": ["-c", "id"]}, {"Cmd": ["-m", "brain_core.attachments.worker", "--evil"]},
        {"Entrypoint": None, "Cmd": None}, {"Volumes": {"/data": {}}}, {"Hostname": "x"}, {"Env": ["PYTHONPATH=/tmp"]},
        {"Env": ["ld_preload=/x.so"]}, {"WorkingDir": "/tmp"}, {"StopSignal": "SIGUSR1"},
        {"Healthcheck": {"Test": ["CMD", "id"]}}, {"hc_Tmpfs": {"/tmp": "rw,size=0"}},
        {"hc_Tmpfs": {"/tmp": "rw,size=1m,nr_inodes=0"}},
        # extra
        {"hc_Ulimits": [{"Name": "nofile", "Soft": True, "Hard": 1}]}, {"hc_Ulimits": [{"Name": "nofile", "Soft": 1}]},
        {"hc_Ulimits": [{"Name": "nofile", "Soft": 1, "Hard": 1, "X": 1}]}, {"hc_Ulimits": [5]},
        {"hc_Ulimits": [{"Name": None, "Soft": 1, "Hard": 1}]}, {"hc_Ulimits": [{"Name": {"a": "b" * 40}}]},
        {"hc_Ulimits": [{"Name": "fsize", "Soft": 67108864, "Hard": 67108864}]},
        {"hc_Ulimits": [{"Name": "fsize", "Soft": 67108865, "Hard": 1}]}, {"hc_Ulimits": []},
        {"Env": ["GCONV_PATH=/x"]}, {"Env": ["GCONV_PATHX=/x"]}, {"Env": ["gconv_path\n=/x"]},
        {"Env": ["NL\u017fPATH=/x"]}, {"Env": ["NLSPATH"]}, {"Env": ["MALLOC_ARENA_MAX=2"]}, {"Env": ["LD"]},
        {"Env": ["XLD_PRELOAD=1"]}, {"Env": ["Python=1"]}, {"Env": ["LOCPATH=a=b"]}, {"Env": ["LOCPATH2=1"]},
        {"Env": ["L\u0130D_X=1"]}, {"Entrypoint": ["python", "-m"], "Cmd": ["brain_core.attachments.worker"]},
        {"Entrypoint": None, "Cmd": ["python", "-m", "brain_core.attachments.worker"]}, {"WorkingDir": ""},
        {"hc_NetworkMode": "none", "NetworkingConfig": {"EndpointsConfig": {"none": {}}}},
        {"hc_Binds": []}, {"hc_Binds": None},
    ]:
        add("create", cfg=ISO, body=J(iso_body(**over)))
    add("create", cfg=dict(ISO, isolated=False, networks=["none"], pinned_argv=[]), body=J(iso_body()))

    # ── start-time re-check, inspect labels ───────────────────────────────
    def inspect(binds, **extra):
        d = {"Id": H.FULL_ID, "Config": {"Labels": {LABEL: "s1"}}, "HostConfig": {"Binds": binds, "Privileged": False},
             "Mounts": [{"Type": "bind", "Source": b.split(":")[0], "Destination": b.split(":")[1]} for b in binds]}
        d.update(extra)
        return J(d)
    gb = good_body()["HostConfig"]["Binds"]
    add("start", cfg=CODE, inspect=inspect(gb))
    swap = [["rename", "{P}/wt-code-demo-1", "{P}/wt-code-demo-1.real"], ["symlink", "{B}/outside", "{P}/wt-code-demo-1"]]
    add("start", cfg=CODE, fs_ops=swap, inspect=inspect(["{P}/wt-code-demo-1:/work:rw"]))
    add("start", cfg=CODE, fs_ops=[["rmdir", "{P}/wt-code-demo-1"]], inspect=inspect(["{P}/wt-code-demo-1:/work:rw"]))
    for raw in ["null", "[]", '{"HostConfig": []}', '{"HostConfig": {"Privileged": true}}', '{}',
                '{"HostConfig": {"Binds": "x"}}', '{"HostConfig": {"Binds": [1]}}',
                '{"Mounts": [{"Type": "bind", "Source": "/etc"}]}', '{"Mounts": [{"Type": "bind"}]}',
                '{"Mounts": [{"Type": "volume", "Source": "/etc"}, "x", 5]}', '{"Mounts": {"a": 1}}',
                '{"Mounts": "abc"}', '{"Mounts": 5}', '{"Mounts": true}', '{"HostConfig": null, "Mounts": null}',
                '{"HostConfig": {"Privileged": 0, "Binds": null}}']:
        add("start", cfg=CODE, inspect=raw)
    for raw in ['{"Id": "a", "Config": {"Labels": {"eri.code.session": "s1"}}}',
                '{"Id": "a", "Config": {"Labels": {"eri.code.session": ""}}}',
                '{"Id": "a", "Config": {"Labels": {"other": "x"}}}', '{"Id": "a", "Config": {"Labels": null}}',
                '{"Id": "a"}', "null", '{"Config": []}', '{"Config": "x"}', '{"Config": null}', '{"Config": {}}',
                '{"Config": {"Labels": []}}', '{"Config": {"Labels": {"eri.code.session": 1}}}',
                '{"Config": {"Labels": {"eri.code.session": [0]}}}', '{"Config": {"Labels": "x"}}']:
        add("labelled", cfg=CODE, inspect=raw)

    # ── configuration ─────────────────────────────────────────────────────
    add("config", env={"DOCKER_PROXY_IMAGES": f"{IMAGE}:, code-sandbox:latest", "DOCKER_PROXY_BIND_ROOTS": "{P}/,{S}",
                       "DOCKER_PROXY_MAX_MEMORY": "6g", "DOCKER_PROXY_MAX_CPUS": "2.5",
                       "DOCKER_PROXY_SOCKET_MODE": "660", "DOCKER_PROXY_SOCKET_GID": "1000"})
    base = {"DOCKER_PROXY_IMAGES": "code-sandbox:latest", "DOCKER_PROXY_BIND_ROOTS": "{P}"}
    for env in [{"DOCKER_PROXY_IMAGES": ""}, {"DOCKER_PROXY_IMAGES": ":"}, {"DOCKER_PROXY_BIND_ROOTS": ""},
                {"DOCKER_PROXY_BIND_ROOTS": "/"}, {"DOCKER_PROXY_BIND_ROOTS": "relative"},
                {"DOCKER_PROXY_BIND_ROOTS": "/nonexistent-root-xyz"}, {"DOCKER_PROXY_NETWORKS": "none"},
                {"DOCKER_PROXY_NETWORKS": "code-sandbox,host"}, {"DOCKER_PROXY_LABEL": ""},
                {"DOCKER_PROXY_LABEL": "a=b"}, {"DOCKER_PROXY_BIND_ROOTS": "{B}/link-to-projects"},
                {"DOCKER_PROXY_BIND_ROOTS": "{P}/escape"}, {"DOCKER_PROXY_BIND_ROOTS": "/etc/x"},
                {"DOCKER_PROXY_LABEL": "  lbl  "}, {"DOCKER_PROXY_NETWORKS": "a,container:b,bridge,default"},
                {"DOCKER_PROXY_IMAGES": "@x, :y"}, {"DOCKER_PROXY_MAX_MEMORY": "0"},
                {"DOCKER_PROXY_MAX_MEMORY": "1.5G"}, {"DOCKER_PROXY_MAX_MEMORY": " 2 kb "},
                {"DOCKER_PROXY_MAX_MEMORY": "3T"}, {"DOCKER_PROXY_MAX_MEMORY": "lots"},
                {"DOCKER_PROXY_MAX_PIDS": " 1_000 "}, {"DOCKER_PROXY_MAX_PIDS": "x"}, {"DOCKER_PROXY_MAX_CPUS": "0.0000000001"},
                {"DOCKER_PROXY_SOCKET_MODE": "777"}, {"DOCKER_PROXY_SOCKET_MODE": "9"}, {"DOCKER_PROXY_SOCKET_GID": " 5 "},
                {"DOCKER_PROXY_HEAD_TIMEOUT": "0"}, {"DOCKER_PROXY_BODY_TIMEOUT": "1.5"},
                {"DOCKER_PROXY_REQUEST_TIMEOUT": "-1"}, {"DOCKER_PROXY_LOG_ALLOWED": "yes"},
                {"DOCKER_PROXY_LOG_ALLOWED": "True"}, {"DOCKER_PROXY_NAME_PREFIXES": ""},
                {"DOCKER_PROXY_NAME_PREFIXES": "a-, b-"}, {"DOCKER_PROXY_LISTEN": "tcp://127.0.0.1:2375"},
                {"DOCKER_PROXY_MAX_BODY": "10"}, {"DOCKER_PROXY_MAX_CONNECTIONS": "4"},
                {"DOCKER_PROXY_UPSTREAM": "/x.sock"}, {"DOCKER_PROXY_PINNED_ARGV": "a 'b c' \"d\\\"e\" f\\ g"}]:
        add("config", env={**base, **env})
    add("config", fs_ops=[["symlink", "{P}", "{B}/link-to-projects"]],
        env={**base, "DOCKER_PROXY_BIND_ROOTS": "{B}/link-to-projects"})
    add("config", platform="unraid", env={**base, "DOCKER_PROXY_BIND_ROOTS": "/mnt/user/projects/eri-golden-absent"})
    iso_env = {"DOCKER_PROXY_ISOLATED": "1", "DOCKER_PROXY_IMAGES": ISO_IMG,
               "DOCKER_PROXY_PINNED_ARGV": "python -m brain_core.attachments.worker"}
    add("config", env=iso_env)
    for env in [{"DOCKER_PROXY_IMAGES": "x/y:latest"}, {"DOCKER_PROXY_IMAGES": "x/y:"},
                {"DOCKER_PROXY_IMAGES": "sha256:" + "b" * 64}, {"DOCKER_PROXY_IMAGES": "sha256:" + "B" * 64},
                {"DOCKER_PROXY_BIND_ROOTS": "/mnt/x"}, {"DOCKER_PROXY_NETWORKS": "code-sandbox"},
                {"DOCKER_PROXY_NETWORKS": "none"}, {"DOCKER_PROXY_PINNED_ARGV": ""},
                {"DOCKER_PROXY_PINNED_ARGV": "'unclosed"}, {"DOCKER_PROXY_ISOLATED": "true"},
                {"DOCKER_PROXY_ISOLATED": "on"}]:
        add("config", env={**iso_env, **env})
    for t in ["512m", "1g", "100", "6G", "1.5g", " 2 KB", "3tb", "lots", "", "1e3", "-1", "1x", "\u0665m", ".5g", "5.g"]:
        add("size", text=t)
    for name in ("generic", "unraid", "typo"):
        for p in ["/", "/boot", "/Boot/x", "/var/lib/docker/x", "/srv/docker.sock", "/srv/x.sock", "/srv/projects",
                  "/etcetera", "/mnt/user", "/mnt/user/projects", "/mnt/cache/projects", "/mnt/userdata", "/etc/",
                  "//", "/ETC", "/mnt/US\u212aR", "/proc/1", "/usr", "/usr2"]:
            add("forbidden", platform=name, path=p)
    for v in (None, "", " generic ", "unraid", "unraid ", "UNRAID", "unraidd", "strict"):
        add("platform", value=v)

    # ── the wire (test_server.py, test_sandbox_boundary.py) ───────────────
    def req(method, target, body="", extra=""):
        # {LEN}: the harness writes the body length AFTER replacing the path placeholders
        return (f"{method} {target} HTTP/1.1\r\nHost: docker\r\nUser-Agent: Docker-Client/27\r\n{extra}"
                "Content-Length: {LEN}\r\n\r\n") + body

    W = dict(CODE, max_body=1024 * 1024)
    add("wire", cfg=W, raw=req("POST", "/v1.47/containers/create?name=eri-code-x-1", J(good_body(hc_Privileged=True))))
    add("wire", cfg=W, raw=req("POST", "/v1.47/containers/create", J(good_body(hc_Binds=["/:/host"]))))
    add("wire", cfg=W, raw=req("POST", "/v1.47/containers/create?name=eri-code-x-1", J(good_body())))
    gbj = J(good_body(hc_Binds=[]))   # no path placeholders: the chunk sizes are computed here
    chunked = "".join(f"{len(gbj[i:i + 100].encode()):x}\r\n" + gbj[i:i + 100] + "\r\n"
                      for i in range(0, len(gbj), 100)) + "0\r\n\r\n"
    add("wire", cfg=W, raw="POST /v1.47/containers/create HTTP/1.1\r\nHost: docker\r\nTransfer-Encoding: chunked\r\n\r\n" + chunked)
    for raw in [
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nContent-Length: 0\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nContent-Length: 0\r\nContent-Length: 5\r\n\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nTransfer-Encoding: gzip\r\n\r\n",
        "POST /v1.47/containers/abc123/start HTTP/2.0\r\n\r\n",
        "POST  /v1.47/containers/abc123/start HTTP/1.1\r\n\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nBad Header: x\r\n\r\n",
        # extra wire shapes
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nContent-Length: 0\r\nContent-Length: 0\r\n\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nContent-Length: +0\r\n\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nContent-Length: \u00d9\u00a5\r\n\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nTransfer-Encoding: Chunked\r\n\r\n0\r\n\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nTransfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\ntransfer-encoding:  chunked \r\n\r\n3;ext=1\r\nabc\r\n0\r\nT: v\r\n\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabcX\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0x5\r\nhello\r\n0\r\n\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n123456789\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n 5 \r\nhello\r\n0\r\n\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n" + "T: v\r\n" * 40 + "\r\n",
        "POST /v1.47/containers/abc123/start HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n" + "1\r\na\r\n" * 4097 + "0\r\n\r\n",
        "GET /v1.47/_ping HTTP/1.1\r\nHost: docker\r\nX-A: a\nTransfer-Encoding: chunked\r\n\r\n",
        "GET /v1.47/_ping HTTP/1.1\r\nX-A: a\rb\r\n\r\n", "GET /v1.47/_ping HTTP/1.1\r\nX-A: a\x00b\r\n\r\n",
        "GET /v1.47/_ping HTTP/1.1\r\nX-A: a\x7fb\r\n\r\n", "GET /v1.47/_ping HTTP/1.1\r\nX-A: a\tb\r\n\r\n",
        "GET /v1.47/_ping HTTP/1.1\r\n" + "".join(f"X-{i}: v\r\n" for i in range(100)) + "\r\n",
        "GET /v1.47/_ping HTTP/1.1\r\n" + "".join(f"X-{i}: v\r\n" for i in range(101)) + "\r\n",
        "GET /v1.47/_ping HTTP/1.1\r\nX-A: " + "a" * 9000 + "\r\n\r\n",
        "GET /v1.47/_ping HTTP/1.1\r\nX-A: " + "a" * (8 * 1024 - 5) + "\r\n\r\n",
        "GET /v1.47/_ping HTTP/1.1\r\n" + "".join(f"X-{i}: " + "a" * 8000 + "\r\n" for i in range(9)) + "\r\n",
        "GET /v1.47/_ping HTTP/1.0\r\n\r\n", "GET /v1.47/_ping HTTP/1.1\r\n\r\n", "GET /v1.47/_ping\r\n\r\n",
        "\r\n\r\n", "GÉT /v1.47/_ping HTTP/1.1\r\n\r\n", "G\u00aaT /v1.47/_ping HTTP/1.1\r\n\r\n",
        "Get /v1.47/_ping HTTP/1.1\r\n\r\n", "GET /v1.47/_ping HTTP/1.1\r\n Host: x\r\n\r\n",
        "GET /v1.47/_ping HTTP/1.1\r\nHost : x\r\n\r\n", "GET /v1.47/_ping HTTP/1.1\r\n: x\r\n\r\n",
        "GET /v1.47/_ping HTTP/1.1\r\nHost\u00a0: x\r\n\r\n",
        "GET /v1.47/_ping HTTP/1.1\r\nHost: \u00a0docker\u0085\r\nX-Keep: v\u00e9\r\nConnection: keep-alive\r\nKeep-Alive: 5\r\n"
        "Proxy-Authorization: x\r\nTE: trailers\r\nUpgrade: h2c\r\nX-Empty:\r\n\r\n",
        "GET /v1.47/_ping HTTP/1.1\r\nHost: docker\r\nContent-Length: 3\r\n\r\nabc",
        "GET /v1.47/info HTTP/1.1\r\nHost: docker\r\n\r\n",
        "POST /v1.47/containers/create HTTP/1.1\r\nContent-Length: 4\r\n\r\nnull",
        "POST /v1.47/containers/create HTTP/1.1\r\nContent-Length: 1\r\n\r\n{",
        "POST /v1.47/containers/create HTTP/1.1\r\n\r\n",
        "POST /v1.47/containers/create HTTP/1.1\r\nContent-Length: 2\r\n\r\n\xff\xfe",
        "GET /v1.47/containers/json?all=1&filters=%7B%22label%22%3A%5B%22%C3%A9%22%5D%7D HTTP/1.1\r\nHost: docker\r\n\r\n",
        "GET /v1.47/containers/json?all=\u00e9 HTTP/1.1\r\n\r\n",
        "GET /v1.47/networks/code-sandbox?verbose=1 HTTP/1.1\r\n\r\n",
        f"GET /v1.47/images/{IMAGE}:x/json HTTP/1.1\r\n\r\n",
        "GET /v1.47/containers/abc123/logs?stdout=1&follow=1 HTTP/1.1\r\n\r\n",
        "DELETE /v1.47/containers/abc123?force=1 HTTP/1.1\r\n\r\n",
        "GET /v1.47/containers/abc123/json HTTP/1.1\r\n\r\n",
        "POST /v1.47/containers/eri-code-abc-1/wait?condition=removed HTTP/1.1\r\nContent-Length: 0\r\n\r\n",
        "GET /v1.47/_ping HTTP/1.1\r\nHost: docker\r\n",   # head never completed, then EOF
        "",
    ]:
        add("wire", cfg=W, raw=raw)
    add("wire", cfg=dict(W, max_body=10), raw=req("POST", "/v1.47/containers/create", "x" * 11))
    add("wire", cfg=dict(W, max_body=10), raw="POST /v1.47/containers/create HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n6\r\n123456\r\n5\r\n12345\r\n0\r\n\r\n")
    add("wire", cfg=dict(W, max_body=10), raw=req("POST", "/v1.47/containers/abc123/start", "x" * 10))
    add("wire", cfg=W, raw=req("POST", "/v1.47/containers/abc123/kill?signal=KILL"))
    for m, t in (("POST", "/v1.47/containers/postgres/kill"), ("DELETE", "/v1.47/containers/postgres"),
                 ("GET", "/v1.47/containers/postgres/json"), ("GET", "/v1.47/containers/postgres/logs"),
                 ("POST", "/v1.47/containers/postgres/attach?stream=1&stdout=1")):
        add("wire", cfg=W, raw=req(m, t))
    add("wire", cfg=W, raw=req("POST", "/v1.47/containers/missing/kill"))
    for m, t in (("POST", "/v1.47/containers/abc123/exec"), ("GET", "/v1.47/info"),
                 ("POST", "/v1.47/images/create?fromImage=alpine"), ("GET", "/v1.47/volumes")):
        add("wire", cfg=W, raw=req(m, t))
    add("wire", cfg=W, raw=req("GET", "/v1.47/containers/json?all=1"))
    add("wire", cfg=W,
        raw="POST /v1.47/containers/abc123/attach?stream=1&stdin=1&stdout=1 HTTP/1.1\r\n"
            "Host: docker\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\nhello-stdin")
    add("wire", cfg=W,
        raw="POST /v1.47/containers/abc123/attach?stream=1&stdin=1 HTTP/1.1\r\nContent-Length: 2\r\n\r\nabcdef")
    add("wire", cfg=W, daemon={"down": True}, raw=req("GET", "/_ping"))
    add("wire", cfg=W, daemon={"down": True}, raw=req("POST", "/v1.47/containers/abc123/kill"))
    add("wire", cfg=W, fs_ops=swap, daemon={"inspect": {"abc123": inspect(["{P}/wt-code-demo-1:/work:rw"])}},
        raw=req("POST", "/v1.47/containers/abc123/start"))
    add("wire", cfg=W, daemon={"inspect": {"abc123": inspect(gb)}}, raw=req("POST", "/v1.47/containers/abc123/start"))
    for body in ['{"Id": "' + "a" * 64 + '", "Config": {"Labels": {"eri.code.session": "s1"}}}',
                 '{"Id": "", "Config": {"Labels": {"eri.code.session": "s1"}}}',
                 '{"Id": "a-b", "Config": {"Labels": {"eri.code.session": "s1"}}}',
                 '{"Id": 5, "Config": {"Labels": {"eri.code.session": "s1"}}}',
                 '{"Config": {"Labels": {"eri.code.session": "s1"}}}', "not json", "[1]", ""]:
        add("wire", cfg=W, daemon={"inspect": {"abc123": body}}, raw=req("POST", "/v1.47/containers/abc123/kill"))
    return out


# Declared differences of the Rust port (rust/bins/eri-docker-proxy/DEVIATIONS.md): the case is
# recorded as Python answers it and tagged; tests/golden.rs applies the documented transformation.
LONE_SURROGATE = "\\ud800"


def render() -> str:
    lines = []
    for i, c in enumerate(cases()):
        c = {"id": i, **c}
        if LONE_SURROGATE in c.get("target", "") + c.get("body", ""):
            c["deviation"] = "lone_surrogate"
        c["out"] = H.run(c)
        lines.append(json.dumps(c, sort_keys=True, ensure_ascii=True))
    return "\n".join(lines) + "\n"


def main() -> int:
    text = render()
    if "--check" in sys.argv:
        if not OUT.exists() or OUT.read_text() != text:
            print(f"{OUT.relative_to(ROOT)} is stale: run python3 {Path(__file__).relative_to(ROOT)}", file=sys.stderr)
            return 1
        return 0
    OUT.write_text(text)
    print(f"{OUT.relative_to(ROOT)}: {text.count(chr(10))} cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
