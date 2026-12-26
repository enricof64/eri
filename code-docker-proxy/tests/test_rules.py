# SPDX-License-Identifier: MPL-2.0
"""Every policy rule, positive and negative."""
import json
import os
from urllib.parse import parse_qs

import pytest
from conftest import DELETE, IMAGE, LABEL, good_body

from docker_proxy import config as config_mod
from docker_proxy.config import Config, forbidden, parse_size
from docker_proxy.rules import Denied, check_create, image_allowed, labelled, route


def denied(fn, *a, match=""):
    with pytest.raises(Denied) as ei:
        fn(*a)
    assert match.lower() in ei.value.reason.lower(), ei.value.reason
    return ei.value


# ── endpoints ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("method,target,action", [
    ("HEAD", "/_ping", "forward"),
    ("GET", "/v1.47/_ping", "forward"),
    ("GET", "/v1.47/version", "forward"),
    ("POST", "/v1.47/containers/create?name=eri-code-abc-1", "create"),
    ("POST", "/v1.47/containers/create", "create"),
    ("POST", "/v1.47/containers/abc123/start", "labelled"),
    ("POST", "/v1.47/containers/abc123/attach?stream=1&stdin=1&stdout=1&stderr=1", "labelled"),
    ("POST", "/v1.47/containers/abc123/wait?condition=removed", "labelled"),
    ("POST", "/v1.47/containers/eri-code-abc-1/kill?signal=KILL", "labelled"),
    ("POST", "/v1.47/containers/abc123/resize?h=24&w=80", "labelled"),
    ("GET", "/v1.47/containers/abc123/json", "labelled"),
    ("GET", "/v1.47/containers/abc123/logs?stdout=1&stderr=1&tail=100", "labelled"),
    ("DELETE", "/v1.47/containers/abc123?force=1", "labelled"),
    ("GET", "/v1.47/containers/json", "list"),
    ("GET", "/v1.47/networks/code-sandbox", "forward"),
    ("GET", f"/v1.47/images/{IMAGE}:sha-abc/json", "forward"),
    ("GET", "/v1.47/images/code-sandbox:latest/json", "forward"),
])
def test_allowed_endpoints(cfg, method, target, action):
    rt = route(method, target, cfg)
    assert rt.action == action
    if action == "labelled":
        assert rt.container in ("abc123", "eri-code-abc-1")
    assert rt.upgrade == ("/attach" in target)


@pytest.mark.parametrize("method,target", [
    ("POST", "/v1.47/containers/abc123/exec"),
    ("POST", "/v1.47/exec/abc/start"),
    ("POST", "/v1.47/build"),
    ("POST", "/v1.47/images/create?fromImage=alpine"),
    ("POST", "/v1.47/images/alpine/push"),
    ("POST", "/v1.47/images/alpine/tag?repo=code-sandbox"),
    ("POST", "/v1.47/images/load"),
    ("DELETE", "/v1.47/images/code-sandbox:latest"),
    ("GET", "/v1.47/volumes"),
    ("POST", "/v1.47/volumes/create"),
    ("GET", "/v1.47/info"),
    ("GET", "/v1.47/events"),
    ("GET", "/v1.47/system/df"),
    ("POST", "/v1.47/swarm/init"),
    ("GET", "/v1.47/services"),
    ("GET", "/v1.47/secrets"),
    ("GET", "/v1.47/plugins"),
    ("POST", "/v1.47/networks/create"),
    ("POST", "/v1.47/networks/code-sandbox/connect"),
    ("DELETE", "/v1.47/networks/code-sandbox"),
    ("GET", "/v1.47/networks/bridge"),
    ("GET", "/v1.47/networks"),
    ("POST", "/v1.47/containers/abc/update"),
    ("POST", "/v1.47/containers/abc/rename?name=x"),
    ("POST", "/v1.47/containers/abc/restart"),
    ("POST", "/v1.47/containers/abc/freeze"),
    ("PUT", "/v1.47/containers/abc/archive?path=/"),
    ("GET", "/v1.47/containers/abc/archive?path=/etc"),
    ("GET", "/v1.47/containers/abc/export"),
    ("POST", "/v1.47/commit?container=abc"),
    ("POST", "/v1.47/containers/prune"),
    ("GET", "/v1.47/images/alpine:latest/json"),
    ("GET", "/v1.47/images/json"),
    ("POST", "/v1.47/session"),
    ("POST", "/v1.47/auth"),
    ("GET", "/v1.47/containers/create"),
    ("POST", "/v1.47/containers/json"),
])
def test_denied_endpoints(cfg, method, target):
    denied(route, method, target, cfg)


@pytest.mark.parametrize("target", [
    "/v1.47/containers/abc/../../build",
    "/v1.47/containers/./abc/start",
    "/v1.47//containers/abc/start",
    "/v1.47/containers/abc%2fstart",
    "/v1.47/containers/abc/start%00",
    "http://docker/v1.47/containers/abc/start",
    "/v1.47/containers/abc\\start",
    "/v1.47/containers/abc/start/extra",
    "/v1.47/containers/-abc/start",
    "/v1.47/Containers/abc/start",
])
def test_path_tricks(cfg, target):
    denied(route, "POST", target, cfg)


def test_query_rules(cfg):
    denied(route, "POST", "/v1.47/containers/abc/kill?signal=KILL&signal=TERM", cfg, match="duplicate")
    denied(route, "POST", "/v1.47/containers/abc/start?detachKeys=ctrl-x&x=1", cfg)
    denied(route, "POST", "/v1.47/containers/create?name=../evil", cfg, match="name")
    denied(route, "POST", "/v1.47/containers/abc/attach?stream=1&privileged=1", cfg)


def test_list_forces_the_label_filter(cfg):
    for q in ("", "?all=1", '?filters={"label":["x=y"]}', '?filters={"label":{"x=y":true}}',
              '?filters={"name":["eri"]}'):
        rt = route("GET", "/v1.47/containers/json" + q, cfg)
        f = json.loads(parse_qs(rt.query)["filters"][0])
        assert LABEL in f["label"] or any(x.startswith(LABEL + "=") for x in f["label"])
    rt = route("GET", f'/v1.47/containers/json?filters={{"label":["{LABEL}=s1"]}}', cfg)
    assert json.loads(parse_qs(rt.query)["filters"][0])["label"] == [f"{LABEL}=s1"]
    denied(route, "GET", '/v1.47/containers/json?filters=[1]', cfg)
    # what the docker CLI really sends: the filters JSON percent-encoded
    rt = route("GET", "/v1.47/containers/json?filters=%7B%22label%22%3A%7B%22x%3Dy%22%3Atrue%7D%7D", cfg)
    assert json.loads(parse_qs(rt.query)["filters"][0])["label"] == ["x=y", LABEL]
    denied(route, "GET", '/v1.47/containers/json?filters={"label":[1]}', cfg)


def test_network_inspect_only_sandbox_network(cfg):
    route("GET", "/v1.47/networks/code-sandbox?verbose=false", cfg)
    for n in ("none", "host", "bridge", "Code-Sandbox", "code-sandbox2"):
        denied(route, "GET", f"/v1.47/networks/{n}", cfg)


# ── images ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("image,ok", [
    (IMAGE + ":sha-abc1234", True),
    (IMAGE + ":latest", True),
    ("code-sandbox:latest", True),
    (IMAGE, False),                              # no tag: Docker would mean :latest of ANY registry? refuse
    (IMAGE + ":", False),
    (IMAGE + "-evil:latest", False),
    (IMAGE + ":x/../../alpine", False),
    ("registry.example/acme/code-sandboxx:latest", False),
    ("REGISTRY.EXAMPLE/acme/code-sandbox:latest", False),
    ("code-sandbox:latest2", False),
    ("code-sandbox", False),
    ("alpine:latest", False),
    ("evil.example/" + IMAGE + ":latest", False),
    (" code-sandbox:latest", False),
    ("", False), (None, False), (["code-sandbox:latest"], False),
])
def test_image_allowlist(cfg, image, ok):
    assert image_allowed(image, cfg) is ok


def test_image_digest_prefix(roots):
    c = Config(images=(IMAGE + "@sha256:",), bind_roots=(roots["projects"],))
    assert image_allowed(IMAGE + "@sha256:" + "a" * 64, c)
    assert not image_allowed(IMAGE + ":latest", c)


# ── container create ────────────────────────────────────────────────────────

def test_good_bodies_pass(cfg, roots):
    check_create(good_body(roots), cfg)
    # the oracle check: --network none, no -i, only /work
    check_create(good_body(roots, hc_NetworkMode="none", NetworkingConfig={"EndpointsConfig": {"none": {}}},
                           hc_Binds=[f"{roots['projects']}/notes:/work:rw"], AttachStdin=False,
                           OpenStdin=False, StdinOnce=False), cfg)
    check_create(good_body(roots, Image="code-sandbox:latest", User="99:100"), cfg)


@pytest.mark.parametrize("over,match", [
    ({"hc_Privileged": True}, "Privileged"),
    ({"hc_CapAdd": ["SYS_ADMIN"]}, "CapAdd"),
    ({"hc_CapDrop": ["NET_RAW"]}, "CapDrop must include ALL"),
    ({"hc_CapDrop": DELETE}, "CapDrop must include ALL"),
    ({"hc_PidMode": "host"}, "PidMode"),
    ({"hc_IpcMode": "host"}, "IpcMode"),
    ({"hc_IpcMode": "container:abc"}, "IpcMode"),
    ({"hc_UTSMode": "host"}, "UTSMode"),
    ({"hc_UsernsMode": "host"}, "UsernsMode"),
    ({"hc_CgroupnsMode": "host"}, "CgroupnsMode"),
    ({"hc_NetworkMode": "host"}, "network"),
    ({"hc_NetworkMode": "bridge"}, "network"),
    ({"hc_NetworkMode": "container:egress"}, "network"),
    ({"hc_NetworkMode": DELETE}, "NetworkMode"),
    ({"hc_Devices": [{"PathOnHost": "/dev/sda", "PathInContainer": "/dev/sda",
                      "CgroupPermissions": "rwm"}]}, "Devices"),
    ({"hc_DeviceRequests": [{"Driver": "nvidia", "Count": -1}]}, "DeviceRequests"),
    ({"hc_DeviceCgroupRules": ["c 1:3 mr"]}, "DeviceCgroupRules"),
    ({"hc_SecurityOpt": ["no-new-privileges", "apparmor=unconfined"]}, "security option"),
    ({"hc_SecurityOpt": ["no-new-privileges", "seccomp=unconfined"]}, "security option"),
    ({"hc_SecurityOpt": ["no-new-privileges", "seccomp:unconfined"]}, "security option"),
    ({"hc_SecurityOpt": ["no-new-privileges", "label=disable"]}, "security option"),
    ({"hc_SecurityOpt": ["no-new-privileges", "systempaths=unconfined"]}, "security option"),
    ({"hc_SecurityOpt": ["no-new-privileges:false"]}, "security option"),
    ({"hc_SecurityOpt": []}, "no-new-privileges"),
    ({"hc_ReadonlyRootfs": False}, "ReadonlyRootfs"),
    ({"hc_ReadonlyRootfs": DELETE}, "ReadonlyRootfs"),
    ({"hc_ReadonlyRootfs": 1}, "ReadonlyRootfs"),
    ({"hc_Memory": 0}, "Memory"),
    ({"hc_Memory": 9 * 1024 ** 3, "hc_MemorySwap": 9 * 1024 ** 3}, "Memory"),
    ({"hc_MemorySwap": -1}, "MemorySwap"),
    ({"hc_MemorySwap": 12 * 1024 ** 3}, "MemorySwap"),
    ({"hc_PidsLimit": 0}, "PidsLimit"),
    ({"hc_PidsLimit": -1}, "PidsLimit"),
    ({"hc_PidsLimit": 4096}, "PidsLimit"),
    ({"hc_PidsLimit": DELETE}, "PidsLimit"),
    ({"hc_NanoCpus": 0}, "NanoCpus"),
    ({"hc_NanoCpus": 16 * 10 ** 9}, "NanoCpus"),
    ({"hc_Memory": "6g"}, "integer"),
    ({"hc_MaskedPaths": []}, "MaskedPaths"),
    ({"hc_ReadonlyPaths": []}, "ReadonlyPaths"),
    ({"hc_Mounts": [{"Type": "bind", "Source": "/", "Target": "/host"}]}, "Mounts"),
    ({"hc_Mounts": [{"Type": "volume", "Source": "x", "Target": "/x"}]}, "Mounts"),
    ({"hc_VolumesFrom": ["other"]}, "VolumesFrom"),
    ({"hc_Links": ["other:o"]}, "Links"),
    ({"hc_PortBindings": {"22/tcp": [{"HostPort": "2222"}]}}, "PortBindings"),
    ({"hc_PublishAllPorts": True}, "PublishAllPorts"),
    ({"hc_ExtraHosts": ["host.docker.internal:host-gateway"]}, "ExtraHosts"),
    ({"hc_Sysctls": {"net.ipv4.ip_forward": "1"}}, "Sysctls"),
    ({"hc_GroupAdd": ["281"]}, "GroupAdd"),
    ({"hc_CgroupParent": "/"}, "CgroupParent"),
    ({"hc_OomKillDisable": True}, "OomKillDisable"),
    ({"hc_OomScoreAdj": -1000}, "OomScoreAdj"),
    ({"hc_Ulimits": [{"Name": "nofile", "Soft": 1, "Hard": 1}]}, "Ulimits"),
    ({"hc_Runtime": "nvidia"}, "runtime"),
    ({"hc_VolumeDriver": "local"}, "VolumeDriver"),
    ({"hc_RestartPolicy": {"Name": "always"}}, "restart"),
    ({"hc_LogConfig": {"Type": "syslog", "Config": {}}}, "log driver"),
    ({"hc_LogConfig": {"Type": "", "Config": {"path": "/etc"}}}, "log driver"),
    ({"hc_Dns": ["8.8.8.8"]}, "Dns"),
    ({"hc_Annotations": {"x": "y"}}, "Annotations"),
    ({"hc_SomeFutureOption": True}, "SomeFutureOption"),
    ({"hc_Tmpfs": {"relative": "rw"}}, "tmpfs"),
    ({"hc_Tmpfs": {"/tmp": "rw,exec,size=64m"}}, "tmpfs option"),
    ({"hc_Tmpfs": {"/tmp": "rw,suid"}}, "tmpfs option"),
    ({"hc_Tmpfs": {"/tmp": "rw,dev"}}, "tmpfs option"),
    ({"hc_Tmpfs": {"/tmp": "rw,exec,suid,dev"}}, "tmpfs option"),
    ({"hc_Tmpfs": {"/tmp": "rw,size=64g"}}, "tmpfs size"),
    ({"hc_Tmpfs": {"/tmp": "size=1099511627776"}}, "tmpfs size"),
    ({"hc_Tmpfs": {"/tmp": "rw,mpol=bind:0"}}, "tmpfs option"),
    ({"hc_Tmpfs": {"/tmp": "rw,size=64m;exec"}}, "tmpfs option"),
    ({"hc_Tmpfs": {"/tmp": "rw,size=6g", "/home/agent": "rw,size=6g"}}, "tmpfs sizes together"),
    ({"HostConfig": DELETE}, "HostConfig"),
    ({"Image": "alpine:latest"}, "image"),
    ({"Image": DELETE}, "image"),
    ({"User": ""}, "User"),
    ({"User": DELETE}, "User"),
    ({"User": "0"}, "root"),
    ({"User": "0:0"}, "root"),
    ({"User": "1000:0"}, "root"),
    ({"User": "root"}, "numeric"),
    ({"User": "agent"}, "numeric"),
    ({"Labels": {}}, "label"),
    ({"Labels": {LABEL: ""}}, "label"),
    ({"Labels": DELETE}, "label"),
    ({"Volumes": {"/data": {}}}, "Volumes"),
    ({"ExposedPorts": {"22/tcp": {}}}, "ExposedPorts"),
    ({"MacAddress": "02:42:ac:11:00:02"}, "MacAddress"),
    ({"OnBuild": ["RUN x"]}, "OnBuild"),
    ({"Cmd": "sh -c x"}, "Cmd"),
    ({"NetworkingConfig": {"EndpointsConfig": {"bridge": {}}}}, "NetworkingConfig"),
    ({"NetworkingConfig": {"EndpointsConfig": {"code-sandbox": {}, "egress": {}}}}, "NetworkingConfig"),
    ({"NetworkingConfig": {"EndpointsConfig": {"code-sandbox": {"IPAddress": "10.0.0.2"}}}}, "IPAddress"),
])
def test_create_denials(cfg, roots, over, match):
    denied(check_create, good_body(roots, **over), cfg, match=match)


def test_create_body_types(cfg):
    denied(check_create, [], cfg)
    denied(check_create, None, cfg)
    denied(check_create, "x", cfg)


# ── bind mounts ─────────────────────────────────────────────────────────────

def _bind(roots, spec):
    return good_body(roots, hc_Binds=[spec])


@pytest.mark.parametrize("spec_fn,match", [
    (lambda p, s, b: "/:/host:rw", "forbidden"),
    (lambda p, s, b: "/:/host:ro", "forbidden"),
    (lambda p, s, b: "/var/run/docker.sock:/var/run/docker.sock", "forbidden"),
    (lambda p, s, b: "/run/docker.sock:/d.sock", "forbidden"),
    (lambda p, s, b: f"{p}/docker.sock:/d.sock", "forbidden"),
    (lambda p, s, b: "/boot:/b:ro", "forbidden"),
    (lambda p, s, b: "/BOOT/config:/b:ro", "forbidden"),
    (lambda p, s, b: "/etc:/etc2:ro", "forbidden"),
    (lambda p, s, b: f"{p}:/work:rw", "outside"),                 # the root itself
    (lambda p, s, b: f"{b}/outside:/work:rw", "outside"),
    (lambda p, s, b: f"{p}/../outside:/work:rw", "dot segment"),
    (lambda p, s, b: f"{p}/./notes:/work:rw", "dot segment"),
    (lambda p, s, b: f"{p}//notes:/work:rw", "canonical"),
    (lambda p, s, b: f"{p}/notes/:/work:rw", "canonical"),
    (lambda p, s, b: f"{p}/escape:/work:rw", "symlink"),          # symlink to outside the root
    (lambda p, s, b: f"{p}/escape/x:/work:rw", "symlink"),
    (lambda p, s, b: f"{p}/missing:/work:rw", "existing directory"),
    (lambda p, s, b: f"{p.upper()}/notes:/work:rw", "outside"),
    (lambda p, s, b: f"{p}x/notes:/work:rw", "outside"),          # prefix without a separator
    (lambda p, s, b: f"notes:/work:rw", "absolute"),
    (lambda p, s, b: f"named-volume:/work:rw", "absolute"),
    (lambda p, s, b: f"{p}/notes:/work:rw,shared", "options"),
    (lambda p, s, b: f"{p}/notes:/work:rshared", "options"),
    (lambda p, s, b: f"{p}/notes:/work:z", "options"),
    (lambda p, s, b: f"{p}/notes:/work:ro,rw", "options"),
    (lambda p, s, b: f"{p}/notes:/work:rw:extra", "src:dst"),
    (lambda p, s, b: f"{p}/notes", "src:dst"),
    (lambda p, s, b: f"{p}/notes:/", "destination"),
    (lambda p, s, b: f"{p}/notes:work", "absolute"),
    (lambda p, s, b: f"{p}/notes:/a/../b", "dot segment"),
    (lambda p, s, b: f"{p}/demo/.git:/repo.git:rw", ".git"),       # .git must be ro
    (lambda p, s, b: f"{p}/demo/.git:/repo.git", ".git"),
    (lambda p, s, b: f"{p}/demo/.GIT:/repo.git", "existing directory"),
    (lambda p, s, b: f"{p}/demo/.git/worktrees:/x:rw", ".git"),
    (lambda p, s, b: f"{p}/notes:/work/.git:rw", ".git path"),     # a writable bind onto a .git destination
    (lambda p, s, b: f"{p}/notes:/work/.GIT/hooks:rw", ".git path"),
])
def test_bind_denials(cfg, roots, spec_fn, match):
    spec = spec_fn(roots["projects"], roots["state"], roots["base"])
    denied(check_create, _bind(roots, spec), cfg, match=match)


def test_bind_allowed(cfg, roots):
    p, s = roots["projects"], roots["state"]
    for spec in (f"{p}/notes:/work:rw", f"{p}/notes:/work", f"{p}/notes:/work:ro",
                 f"{p}/demo/.git:{p}/demo/.git:ro",
                 f"{p}/demo/.git/worktrees/wt-code-demo-1:/admin:rw",
                 f"{s}/sessions/s1/agent:/home/agent/.pi/agent:rw"):
        check_create(_bind(roots, spec), cfg)


def test_bind_bad_type(cfg, roots):
    denied(check_create, good_body(roots, hc_Binds="x:/y"), cfg, match="list")
    denied(check_create, good_body(roots, hc_Binds=[{"src": "/"}]), cfg, match="string")


def test_bind_root_symlink_inside_roots(cfg, roots):
    """A symlink that stays inside the root is still refused: the daemon would
    follow it at mount time, after our check."""
    os.symlink(os.path.join(roots["projects"], "notes"), os.path.join(roots["projects"], "alias"))
    denied(check_create, _bind(roots, f"{roots['projects']}/alias:/work"), cfg, match="symlink")


# ── labels ──────────────────────────────────────────────────────────────────

def test_labelled(cfg):
    assert labelled({"Id": "a", "Config": {"Labels": {LABEL: "s1"}}}, cfg)
    assert not labelled({"Id": "a", "Config": {"Labels": {LABEL: ""}}}, cfg)
    assert not labelled({"Id": "a", "Config": {"Labels": {"other": "x"}}}, cfg)
    assert not labelled({"Id": "a", "Config": {"Labels": None}}, cfg)
    assert not labelled({"Id": "a"}, cfg)
    assert not labelled(None, cfg)


# ── config ──────────────────────────────────────────────────────────────────

def test_config_from_env_and_problems(roots):
    c = Config.from_env({"DOCKER_PROXY_IMAGES": f"{IMAGE}:, code-sandbox:latest",
                         "DOCKER_PROXY_BIND_ROOTS": f"{roots['projects']}/,{roots['state']}",
                         "DOCKER_PROXY_MAX_MEMORY": "6g", "DOCKER_PROXY_MAX_CPUS": "2.5",
                         "DOCKER_PROXY_SOCKET_MODE": "660", "DOCKER_PROXY_SOCKET_GID": "1000"})
    assert c.images == (f"{IMAGE}:", "code-sandbox:latest")
    assert c.bind_roots == (roots["projects"], roots["state"])
    assert c.max_memory == 6 * 1024 ** 3 and c.max_nano_cpus == 2_500_000_000
    assert c.socket_mode == 0o660 and c.socket_gid == 1000
    assert c.problems() == []


@pytest.mark.parametrize("env,match", [
    ({"DOCKER_PROXY_IMAGES": ""}, "IMAGES is empty"),
    ({"DOCKER_PROXY_IMAGES": ":"}, "without a repository"),
    ({"DOCKER_PROXY_BIND_ROOTS": ""}, "BIND_ROOTS is empty"),
    ({"DOCKER_PROXY_BIND_ROOTS": "/"}, "other than /"),
    ({"DOCKER_PROXY_BIND_ROOTS": "relative"}, "absolute"),
    ({"DOCKER_PROXY_BIND_ROOTS": "/nonexistent-root-xyz"}, "not visible"),
    ({"DOCKER_PROXY_NETWORKS": "none"}, "no sandbox network"),
    ({"DOCKER_PROXY_NETWORKS": "code-sandbox,host"}, "not allowed"),
    ({"DOCKER_PROXY_LABEL": ""}, "LABEL"),
    ({"DOCKER_PROXY_LABEL": "a=b"}, "LABEL"),
])
def test_config_problems(roots, env, match):
    base = {"DOCKER_PROXY_IMAGES": "code-sandbox:latest", "DOCKER_PROXY_BIND_ROOTS": roots["projects"]}
    base.update(env)
    probs = Config.from_env(base).problems()
    assert any(match.lower() in p.lower() for p in probs), probs


def test_config_symlinked_root(roots):
    link = os.path.join(roots["base"], "link")
    os.symlink(roots["projects"], link)
    probs = Config.from_env({"DOCKER_PROXY_IMAGES": "x:", "DOCKER_PROXY_BIND_ROOTS": link}).problems()
    assert any("canonical" in p for p in probs)


def test_parse_size_and_forbidden():
    assert parse_size("512m") == 512 * 1024 ** 2 and parse_size("1g") == 1024 ** 3 and parse_size("100") == 100
    with pytest.raises(ValueError):
        parse_size("lots")
    assert forbidden("/") and forbidden("/boot") and forbidden("/Boot/x") and forbidden("/var/lib/docker/x")
    assert forbidden("/srv/docker.sock") and forbidden("/srv/x.sock")
    assert not forbidden("/srv/projects") and not forbidden("/etcetera")
    assert "/etc" in config_mod.FORBIDDEN_PATHS


# ── platform profiles (ERI_HOST_PLATFORM) ───────────────────────────────────
@pytest.mark.parametrize("spec", ["/mnt/user/projects:/w", "/mnt/USER/projects:/w"])
def test_unraid_user_share_never_bound(cfg, roots, spec, use_platform):
    use_platform("unraid")
    denied(check_create, _bind(roots, spec), cfg, match="forbidden")


def test_unraid_user_share_never_a_bind_root(roots, use_platform):
    use_platform("unraid")
    probs = Config.from_env({"DOCKER_PROXY_IMAGES": "code-sandbox:latest",
                             "DOCKER_PROXY_BIND_ROOTS": "/mnt/user/projects"}).problems()
    assert any("forbidden" in p for p in probs), probs


@pytest.mark.parametrize("name,expect", [("generic", False), ("unraid", True), ("typo", True)])
def test_user_share_forbidden_per_profile(name, expect, use_platform):
    use_platform(name)
    assert forbidden("/mnt/user") is expect and forbidden("/mnt/user/projects") is expect
    assert not forbidden("/mnt/cache/projects") and not forbidden("/mnt/userdata")


def test_tmpfs_options_that_real_callers_send_are_accepted(cfg, roots):
    for opts in ("", "rw", "rw,size=8m", "rw,nosuid,nodev,size=1g", "rw,noexec,nosuid,nodev,size=512m",
                 "rw,nosuid,nodev,size=64m,uid=1000,gid=1000,mode=0700", "RW,NOSUID,SIZE=8M"):
        check_create(good_body(roots, hc_Tmpfs={"/tmp": opts}), cfg)


def test_name_patterns_do_not_accept_a_trailing_newline():
    from docker_proxy import rules
    assert rules._NAME.match("eri-attach-1\n") is None and rules._REF.match("x\n") is None
    assert rules._NUM_USER.match("1000\n") is None


# ── Dns (the egress gateway's address only) ─────────────────────────────────

def test_dns_only_the_configured_gateway_address(roots, cfg):
    import dataclasses
    gw = "192.0.2.53"
    c = dataclasses.replace(cfg, dns=(gw,), networks=("code-sandbox", "code-sandbox-gw"))
    check_create(good_body(roots, hc_Dns=[gw], hc_NetworkMode="code-sandbox-gw",
                           NetworkingConfig={"EndpointsConfig": {"code-sandbox-gw": {}}}), c)
    for bad in (["192.0.2.54"], [gw, "192.0.2.54"], [gw, gw], gw, ["8.8.8.8"]):
        denied(check_create, good_body(roots, hc_Dns=bad), c, match="dns")
    denied(check_create, good_body(roots, hc_Dns=[gw], hc_DnsSearch=["evil.test"]), c, match="dnssearch")
    denied(check_create, good_body(roots, hc_Dns=[gw]), cfg, match="dns")        # not configured: refused as before


def test_dns_config_from_env():
    assert Config.from_env({"DOCKER_PROXY_DNS": "192.0.2.53, 192.0.2.54"}).dns == ("192.0.2.53", "192.0.2.54")
    assert Config.from_env({}).dns == ()


def test_pause_and_unpause_are_labelled_only(cfg):
    from docker_proxy.rules import route
    for verb in ("pause", "unpause"):
        r = route("POST", f"/containers/eri-code-abc-1/{verb}", cfg)
        assert r.action == "labelled" and r.suffix == "/" + verb
    denied(route, "GET", "/containers/eri-code-abc-1/pause", cfg, match="not allowed")


def test_bind_onto_a_git_destination_is_fine_read_only(cfg, roots):
    check_create(_bind(roots, f"{roots['projects']}/notes:/work/.git:ro"), cfg)


def test_require_digest_flags_tag_prefixes():
    from docker_proxy.config import Config as C
    d = "sha256:" + "a" * 64
    bad = C(images=(IMAGE + ":",), bind_roots=("/srv/p",), require_digest=True)
    assert any("DIGEST" in p for p in bad.problems())
    good = C(images=(f"{IMAGE}@{d}",), bind_roots=("/srv/p",), require_digest=True)
    assert not any("DIGEST" in p for p in good.problems())
    assert not any("DIGEST" in p for p in C(images=(IMAGE + ":",), bind_roots=("/srv/p",)).problems())


def test_require_digest_from_env():
    from docker_proxy.config import Config as C
    assert C.from_env({"DOCKER_PROXY_REQUIRE_DIGEST": "1"}).require_digest is True
    assert C.from_env({}).require_digest is False
