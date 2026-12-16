# SPDX-License-Identifier: MPL-2.0
"""Level 3 of the setup chat: typed, propose-and-approve host changes (docs/design/2026-11-17-conversational-setup.md §19.2, §19.2.1).

NOTHING here runs a shell the model wrote. The model proposes a typed change (`kind` + closed parameters); this module VALIDATES it,
builds the EXACT preview (the lines that will change, the file, the commands), and the person approves it in the chat. Approved
proposals leave as a change-set file that the PERSON applies on the host with `./install.sh --apply-changes FILE`
(install/apply_changes.py loads THIS module, re-validates every proposal, shows the diff again and asks for a second yes). There is
no privileged container and no standing access: the host is touched only by a command its owner types.

Stdlib only and free of package-relative imports on purpose: brain-assist imports it as `assist.hostchanges` and the host applier
loads the same file by path, so there is exactly one allow-list.

Rules, each with a test:
- the only compose file ever written is `docker-compose.override.yml` (the base compose, other containers, `docker.sock`, a
  read-write mount, `network_mode: host`, a privileged port without a second confirmation are impossible by construction);
- the override is rendered from a small STATE kept in its own header, so «apply twice» is a no-op and a rollback is a state change;
  a file edited by hand is refused, not overwritten;
- `.env` is touched only to add a compose profile from a short list;
- non-secret env values only: a key the allow-list flags secret, or a value the detector flags, is refused (keys go through cards).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

HEADER = ("# Written by the ERI setup chat (docs/design/2026-11-17-conversational-setup.md §19.2). Edit through the chat or\n"
          "# `./install.sh --apply-changes`; a file edited by hand is left alone and refused.\n")
STATE_PREFIX = "# eri-state: "
TTL_S = 1800
OVERRIDE = "docker-compose.override.yml"

# The ERI services a change may name: the base compose's own (a test pins this list to docker-compose.yml).
ERI_SERVICES = frozenset({
    "postgres", "eri-brain-api", "eri-rag-api", "reranker", "eri-brain-mcp", "brain-assist", "eri-coding-mcp", "eri-brain-dashboard", "eri-brain-ingest",
    "brain-auth", "brain-mcp-oauth", "coding-mcp-oauth", "codegraph", "chef-agent", "finance-agent", "health-agent", "gotenberg",
    "radicale", "caldav", "searxng", "browser-agent", "browser-egress", "wa-bridge", "radicale-config", "caldav-proxy",
    "searxng-settings", "browser", "attachment-gate", "attachment-clamav", "attachment-freshclam", "attachment-docker-proxy", "attachment-sandbox",
    "attachments"})
# Never published on a host port (databases and internal buses), never given a new mount.
NEVER_PUBLISH = frozenset({"attachment-gate", "attachment-clamav", "attachment-freshclam", "attachment-docker-proxy", "postgres", "radicale-config", "searxng-settings", "browser-egress", "caldav-proxy", "eri-brain-mcp",
                           "eri-coding-mcp", "brain-mcp-oauth", "coding-mcp-oauth"})
MOUNT_SERVICES = frozenset({"eri-brain-ingest"})                    # the folder-of-notes connector reads /data/folders
PUBLISH_SERVICES = frozenset({"eri-brain-dashboard"})
PROFILES = frozenset({"search", "calendar", "convert", "rerank"})     # `code-host` and every host profile are NEVER here
# The non-secret settings a setup may change (names of the env reference); a value is a short, plain token.
ENV_ALLOW = frozenset({"ERI_LOCAL_FOLDERS_USERS", "INGEST_SIYUAN", "TZ", "REPLY_LANGUAGE", "ERI_ASSISTANT_NAME", "BRAIN_DEFAULT_USER"})
SECRETISH = re.compile(r"(secret|token|key|passw|credential|auth)", re.I)
VALUE_OK = re.compile(r"^[A-Za-z0-9 _.,:/@+-]{0,120}$")
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
NET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
DENY_PATH = ("/", "/etc", "/boot", "/root", "/proc", "/sys", "/dev", "/var/run", "/run", "/usr", "/bin", "/sbin", "/lib", "/var/lib/docker")
DENY_NAMES = (".env*", ".ssh", ".gnupg", ".aws", "*key*", "*secret*", "*token*", "*credential*", "*.pem", "*backup*")
NOT_YET = ("add_healthcheck", "create_named_volume", "add_proxy_route", "enable_jobs_timer")
KINDS = ("add_bind_mount", "attach_network", "set_env_nonsecret", "publish_port", "enable_profile", "create_path",
         "recreate_service", "pull_image") + NOT_YET


class Refused(ValueError):
    """A closed reason; the message never carries a value."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _s(v: Any, what: str, rx: Optional["re.Pattern[str]"] = None, n: int = 200) -> str:
    if not isinstance(v, str) or not v or len(v) > n or re.search(r"[\x00-\x1f]", v) or (rx and not rx.match(v)):
        raise Refused("param.invalid", f"{what}: invalid")
    return v


def _service(v: Any, allowed: Iterable[str]) -> str:
    s = _s(v, "service", NET)
    if s not in ERI_SERVICES:
        raise Refused("service.not_eri", "only a service of ERI's own stack can be changed")
    if s not in set(allowed):
        raise Refused("service.not_allowed", f"this change is not offered for {s}")
    return s


def _path(v: Any, roots: Iterable[str], what: str = "path") -> str:
    p = os.path.normpath(_s(v, what, n=300))
    if not os.path.isabs(p) or p in DENY_PATH or any(p == d or p.startswith(d + "/") for d in DENY_PATH if d != "/"):
        raise Refused("path.denied", f"{what}: not allowed")
    import fnmatch
    if any(fnmatch.fnmatch(part.lower(), pat) for part in p.split("/") for pat in DENY_NAMES):
        raise Refused("path.denied", f"{what}: not allowed")
    if not any(p == os.path.normpath(r) or p.startswith(os.path.normpath(r).rstrip("/") + "/") for r in roots):
        raise Refused("path.outside_root", f"{what}: outside the folder chosen at discovery")
    return p


# ── validation: a proposal is {kind, params} with CLOSED params ─────────────

def validate(kind: str, params: Any, known_networks: Iterable[str] = (), roots: Iterable[str] = ()) -> Dict[str, Any]:
    if kind not in KINDS:
        raise Refused("kind.unknown", "unknown change")
    if kind in NOT_YET:
        raise Refused("kind.not_implemented", f"{kind} is in the design but not offered yet")
    if not isinstance(params, dict):
        raise Refused("param.invalid", "params must be an object")
    allowed = {"add_bind_mount": {"service", "source", "name"}, "attach_network": {"service", "network"},
               "set_env_nonsecret": {"service", "key", "value"}, "publish_port": {"service", "host_port", "container_port", "lan"},
               "enable_profile": {"profile"}, "create_path": {"path"}, "recreate_service": {"service"}, "pull_image": {"service"}}[kind]
    if set(params) - allowed:
        raise Refused("param.unknown", "unexpected parameter")
    if kind == "add_bind_mount":
        return {"service": _service(params.get("service"), MOUNT_SERVICES), "source": _path(params.get("source"), roots, "source"),
                "name": _s(params.get("name"), "name", SLUG)}
    if kind == "attach_network":
        net = _s(params.get("network"), "network", NET)
        if net not in set(known_networks):
            raise Refused("network.unknown", "that network was not found by discovery")
        if net in ("host", "none"):
            raise Refused("network.denied", "this network cannot be attached")
        return {"service": _service(params.get("service"), ERI_SERVICES), "network": net}
    if kind == "set_env_nonsecret":
        key, val = _s(params.get("key"), "key", re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")), _s(params.get("value"), "value", VALUE_OK, 120)
        if key not in ENV_ALLOW or SECRETISH.search(key):
            raise Refused("env.not_allowed", "this setting cannot be changed from the chat (keys go through cards)")
        if len(val) >= 20 and re.fullmatch(r"[A-Za-z0-9_+/=.-]+", val) and not re.search(r"[./ ]", val) and re.search(r"\d", val) and re.search(r"[A-Za-z]", val):
            raise Refused("env.looks_secret", "the value looks like a secret")
        return {"service": _service(params.get("service"), ERI_SERVICES), "key": key, "value": val}
    if kind == "publish_port":
        svc = _service(params.get("service"), PUBLISH_SERVICES)
        if svc in NEVER_PUBLISH:
            raise Refused("service.not_allowed", "never published")
        hp, cp = params.get("host_port"), params.get("container_port")
        if not (isinstance(hp, int) and not isinstance(hp, bool) and isinstance(cp, int) and not isinstance(cp, bool)
                and 1024 <= hp <= 65535 and 1 <= cp <= 65535):
            raise Refused("param.invalid", "ports: host port 1024-65535, container port 1-65535")
        if params.get("lan") not in (None, False, True):
            raise Refused("param.invalid", "lan: true or false")
        return {"service": svc, "host_port": hp, "container_port": cp, "lan": params.get("lan") is True}
    if kind == "enable_profile":
        p = _s(params.get("profile"), "profile", NET)
        if p not in PROFILES:
            raise Refused("profile.not_allowed", "that profile cannot be enabled from the chat")
        return {"profile": p}
    if kind == "create_path":
        return {"path": _path(params.get("path"), roots)}
    return {"service": _service(params.get("service"), ERI_SERVICES)}          # recreate_service, pull_image


# ── state, rendering, preview ───────────────────────────────────────────────

def empty_state() -> Dict[str, Any]:
    return {"services": {}}


def _svc(state: Dict[str, Any], name: str) -> Dict[str, Any]:
    return state["services"].setdefault(name, {})


def apply_state(state: Dict[str, Any], kind: str, p: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    """Pure: the new state and `applied` | `already_applied`."""
    st = json.loads(json.dumps(state))
    if kind == "add_bind_mount":
        line = f"{p['source']}:/data/folders/{p['name']}:ro"
        v = _svc(st, p["service"]).setdefault("volumes", [])
        if line in v:
            return state, "already_applied"
        v.append(line)
    elif kind == "attach_network":
        n = _svc(st, p["service"]).setdefault("networks", [])
        if p["network"] in n:
            return state, "already_applied"
        n.append(p["network"])
        st.setdefault("networks", {})[p["network"]] = {"external": True}
    elif kind == "set_env_nonsecret":
        e = _svc(st, p["service"]).setdefault("environment", {})
        if e.get(p["key"]) == p["value"]:
            return state, "already_applied"
        e[p["key"]] = p["value"]
    elif kind == "publish_port":
        bind = "" if p["lan"] else "127.0.0.1:"
        line = f"{bind}{p['host_port']}:{p['container_port']}"
        v = _svc(st, p["service"]).setdefault("ports", [])
        if line in v:
            return state, "already_applied"
        v.append(line)
    else:
        return state, "no_state"
    return st, "applied"


def _q(s: str) -> str:
    return json.dumps(s)


def render(state: Dict[str, Any]) -> str:
    """Deterministic YAML for the small schema above, with the state in the header."""
    out = [HEADER + STATE_PREFIX + json.dumps(state, sort_keys=True), "services:"]
    for name in sorted(state.get("services", {})):
        s = state["services"][name]
        out.append(f"  {name}:")
        if s.get("volumes"):
            out += ["    volumes:"] + [f"      - {_q(v)}" for v in s["volumes"]]
        if s.get("ports"):
            out += ["    ports:"] + [f"      - {_q(v)}" for v in s["ports"]]
        if s.get("environment"):
            out += ["    environment:"] + [f"      {k}: {_q(v)}" for k, v in sorted(s["environment"].items())]
        if s.get("networks"):
            out += ["    networks:", "      - default"] + [f"      - {n}" for n in s["networks"]]
    if state.get("networks"):
        out += ["networks:"] + [f"  {n}:\n    external: true" for n in sorted(state["networks"])]
    return "\n".join(out) + "\n"


def read_state(text: Optional[str]) -> Dict[str, Any]:
    """The state of an override this module wrote. A file edited by hand (its body no longer equals the rendering of its own
    header) is refused, never overwritten."""
    if not text:
        return empty_state()
    line = next((ln for ln in text.splitlines() if ln.startswith(STATE_PREFIX)), None)
    if line is None:
        raise Refused("override.foreign", f"{OVERRIDE} was not written by ERI: it is left alone")
    state = json.loads(line[len(STATE_PREFIX):])
    if render(state) != text:
        raise Refused("override.edited", f"{OVERRIDE} was edited by hand: it is left alone")
    return state


def preview(kind: str, params: Dict[str, Any], override_text: Optional[str] = None, env_text: str = "") -> Dict[str, Any]:
    """What the person is shown before approving: the file, the exact added lines, the commands, the rollback."""
    p = params          # already validated by `make_proposal` (the only caller that builds one)
    if kind in ("add_bind_mount", "attach_network", "set_env_nonsecret", "publish_port"):
        old = read_state(override_text)
        new, status = apply_state(old, kind, p)
        before, after = render(old).splitlines(), render(new).splitlines()
        added = [ln for ln in after if ln not in before and not ln.startswith(STATE_PREFIX)]
        risk = "LAN: reachable from your network" if kind == "publish_port" and p.get("lan") else "read-only" if kind == "add_bind_mount" else "low"
        return {"file": OVERRIDE, "status": status, "added": added, "commands": [], "risk": risk,
                "rollback": "remove the added lines (or ask the setup chat to undo) and recreate the service"}
    if kind == "enable_profile":
        cur = _env_get(env_text, "COMPOSE_PROFILES")
        have = [x for x in cur.split(",") if x]
        return {"file": ".env", "status": "already_applied" if p["profile"] in have else "applied",
                "added": [f"COMPOSE_PROFILES={','.join(have + ([] if p['profile'] in have else [p['profile']]))}"], "commands": [],
                "risk": "starts more containers", "rollback": "remove the profile from COMPOSE_PROFILES and `docker compose up -d`"}
    if kind == "create_path":
        return {"file": p["path"], "status": "applied", "added": [f"mkdir {p['path']}"], "commands": [], "risk": "low",
                "rollback": "remove the folder if it is still empty"}
    argv = ["docker", "compose", "up", "-d", p["service"]] if kind == "recreate_service" else ["docker", "compose", "pull", p["service"]]
    return {"file": "", "status": "applied", "added": [], "commands": [" ".join(argv)], "risk": "restarts the service" if kind == "recreate_service" else "downloads the pinned image",
            "rollback": "none needed: the service returns to what the compose file says"}


def make_proposal(kind: str, params: Any, known_networks: Iterable[str] = (), roots: Iterable[str] = (),
                  override_text: Optional[str] = None, env_text: str = "") -> Dict[str, Any]:
    """Validate, canonicalise, preview. The id is a hash of what will be applied: the approval is of THIS change."""
    p = validate(kind, params, known_networks, roots)
    body = {"kind": kind, "params": p}
    pid = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
    return {"id": pid, **body, "preview": preview(kind, p, override_text, env_text)}


# ── env helper (`.env`, COMPOSE_PROFILES only) ──────────────────────────────

def _env_get(text: str, key: str) -> str:
    for ln in text.splitlines():
        if ln.startswith(key + "="):
            return ln.split("=", 1)[1].strip().strip('"')
    return ""


def _env_set(text: str, key: str, value: str) -> str:
    lines, done = [], False
    for ln in text.splitlines():
        if ln.startswith(key + "="):
            lines.append(f"{key}={value}")
            done = True
        else:
            lines.append(ln)
    if not done:
        lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


# ── the change set and the host side ────────────────────────────────────────

def changeset(proposals: List[Dict[str, Any]], now: Optional[float] = None) -> Dict[str, Any]:
    return {"v": 1, "exp": int((now or time.time()) + TTL_S), "proposals": [{"kind": p["kind"], "params": p["params"]} for p in proposals]}


def apply_changeset(cs: Any, workdir: str, known_networks: Iterable[str], roots: Iterable[str],
                    run: Optional[Callable[[List[str]], int]] = None, now: Optional[float] = None, dry: bool = False) -> List[Dict[str, Any]]:
    """HOST SIDE (install/apply_changes.py). Re-validates every proposal, then applies it. `dry`: only the report."""
    if not isinstance(cs, dict) or cs.get("v") != 1 or not isinstance(cs.get("proposals"), list) or len(cs["proposals"]) > 20:
        raise Refused("changeset.invalid", "not a change set")
    if (now or time.time()) > float(cs.get("exp") or 0):
        raise Refused("changeset.expired", "this change set expired: ask the setup chat again")
    ov_path, env_path = os.path.join(workdir, OVERRIDE), os.path.join(workdir, ".env")
    ov = open(ov_path).read() if os.path.exists(ov_path) else None
    env = open(env_path).read() if os.path.exists(env_path) else ""
    state = read_state(ov)
    run = run or (lambda argv: subprocess.run(argv, cwd=workdir, check=False).returncode)
    report: List[Dict[str, Any]] = []
    for raw in cs["proposals"]:
        entry: Dict[str, Any] = {"kind": raw.get("kind") if isinstance(raw, dict) else ""}
        try:
            kind = str(entry["kind"])
            p = validate(kind, raw.get("params"), known_networks, roots)
            if kind in ("add_bind_mount", "attach_network", "set_env_nonsecret", "publish_port"):
                state, status = apply_state(state, kind, p)
            elif kind == "enable_profile":
                have = [x for x in _env_get(env, "COMPOSE_PROFILES").split(",") if x]
                status = "already_applied" if p["profile"] in have else "applied"
                if status == "applied":
                    env = _env_set(env, "COMPOSE_PROFILES", ",".join(have + [p["profile"]]))
            elif kind == "create_path":
                status = "already_applied" if os.path.isdir(p["path"]) else "applied"
                if status == "applied" and not dry:
                    os.makedirs(p["path"], mode=0o755, exist_ok=False)
            else:
                argv = ["docker", "compose", "up", "-d", p["service"]] if kind == "recreate_service" else ["docker", "compose", "pull", p["service"]]
                status = "applied"
                if not dry:
                    status = "applied" if run(argv) == 0 else "failed"
            entry["status"] = status
        except Refused as e:
            entry.update(status="refused", reason=e.code)
        report.append(entry)
    if not dry:
        if state != read_state(ov) or ov is None and state != empty_state():
            tmp = ov_path + ".tmp"
            with open(tmp, "w") as f:
                f.write(render(state))
            os.replace(tmp, ov_path)
        if env != (open(env_path).read() if os.path.exists(env_path) else ""):
            with open(env_path + ".tmp", "w") as f:
                f.write(env)
            os.replace(env_path + ".tmp", env_path)
    return report
