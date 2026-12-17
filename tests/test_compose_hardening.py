# SPDX-License-Identifier: MPL-2.0
"""Container hardening guards for the compose files (#380).

Every service built by this project must carry no-new-privileges, the
non-root agents must drop all capabilities, and nothing may run privileged,
add capabilities or mount the Docker socket.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "docker-compose.yml"
COMPOSE_FILES = [COMPOSE, ROOT / "docker-compose.dev.yml"]

# Services whose image runs as a non-root USER and listens on a port >= 1024:
# they need no capability at all, so they drop every one.
CAP_DROP_SERVICES = {"chef-agent", "finance-agent", "health-agent"}

# Services allowed to run privileged, add capabilities or mount the Docker
# socket, each with the reason. Empty on purpose: the services that do need
# the socket (code-docker-proxy, code-runner) are not part of these files.
PRIVILEGE_EXCEPTIONS: dict[str, str] = {
    "attachment-docker-proxy": "profile `attachments` only: the isolated-mode proxy is the sole holder of the socket for the gate; "
                               "no network, read-only, cap_drop ALL, one create shape (docs/design/2026-12-06-mail-attachment-sandbox.md)",
}


class _ComposeLoader(yaml.SafeLoader):
    """Compose's `!override` and `!reset` tags (docker-compose.memory.yml, docker-compose.mcp-split.yml): read the value as is."""


def _tagged(loader, tag_suffix, node):
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_scalar(node)


_ComposeLoader.add_multi_constructor("!", _tagged)


def load_compose(text):
    return yaml.load(text, Loader=_ComposeLoader)


def _services(path=COMPOSE):
    data = load_compose(path.read_text(encoding="utf-8"))
    return data.get("services") or {}


def test_project_services_have_no_new_privileges():
    checked = []
    for name, svc in _services().items():
        if "build" in svc:
            checked.append(name)
            assert "no-new-privileges:true" in (svc.get("security_opt") or []), name
    assert checked, "no project-built services found"


def test_non_root_agents_drop_all_capabilities():
    services = _services()
    for name in CAP_DROP_SERVICES:
        svc = services[name]
        assert "ALL" in (svc.get("cap_drop") or []), name
        assert "user" not in svc, f"{name}: a compose user override could reintroduce root"
        dockerfile = ROOT / svc["build"]["dockerfile"]
        users = re.findall(r"^USER\s+(\S+)", dockerfile.read_text(encoding="utf-8"), re.M)
        assert users and users[-1].split(":")[0] not in {"root", "0"}, f"{name}: image must run non-root"


def test_no_privileged_no_cap_add_and_no_docker_socket():
    for path in COMPOSE_FILES:
        for name, svc in _services(path).items():
            if name in PRIVILEGE_EXCEPTIONS:
                continue
            where = f"{path.name}:{name}"
            assert not svc.get("privileged", False), where
            assert not svc.get("cap_add"), where
            for volume in svc.get("volumes") or []:
                source = volume.get("source", "") if isinstance(volume, dict) else str(volume)
                assert "docker.sock" not in source, where


# Images that run as a non-root USER (security audit 2026-12-04). They keep no state and mount nothing
# writable. The others still run as root and are listed, with the reason, in the owner's host notes
# (they own volumes created by root or need a privileged helper): do not add a name here without a USER line.
NON_ROOT_IMAGES = ("eri-mcp", "eri-rag-api", "browser-agent", "matrix-login-proxy")


def test_stateless_images_run_non_root():
    for d in NON_ROOT_IMAGES:
        users = re.findall(r"^USER\s+(\S+)", (ROOT / d / "Dockerfile").read_text(encoding="utf-8"), re.M)
        assert users and users[-1].split(":")[0] not in {"root", "0"}, f"{d}: image must run non-root"
