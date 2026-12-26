# SPDX-License-Identifier: MPL-2.0
"""Sandbox containers: the `docker run` argv (pure, unit-tested) and a thin
async wrapper around the docker CLI.

The CLI reaches Docker through code-docker-proxy (DOCKER_HOST), which
re-checks every flag below on the create body and lets the runner touch only
containers carrying `LABEL`. Changing the template here (a new flag, mount or
API call) usually needs the matching allowlist entry in
`code-docker-proxy/docker_proxy/rules.py`, or the proxy answers 403.

One container per running prompt (the engine's session state persists in a
per-session agent dir, so a follow-up starts a fresh container and resumes).
Hardening, all on by construction:

- `--user <file uid>:<gid>` (files usable from the share), `--cap-drop ALL`,
  `--security-opt no-new-privileges`, `--read-only` root fs + tmpfs /tmp and
  $HOME, `--memory` = `--memory-swap` (no swap), `--cpus`, `--pids-limit`;
- network = CODE_SANDBOX_NETWORK: a Docker `internal` network (no gateway,
  no route to the internet; the only peer is the egress proxy, LLM only)
  in the default regime, or a normal network in full access (SPEC §83),
  where egress is gated by the policy matrix (phone for what matters).
  The runner refuses to start a sandbox if the network has the wrong
  posture for the regime;
- mounts: ONLY the session workspace rw at /work (+ for worktrees the repo's
  .git read-only and the worktree admin dir rw, at their own paths so git's
  absolute gitdir pointers resolve), the per-session agent dir; when the
  operator set up the shared toolchains (SPEC §135), their directory
  READ-ONLY at /opt/eri-toolchains and a per-session writable cache at
  ~/.cache (`toolchains.docker_args`, passed in as `toolchains`);
- no credentials: env carries nothing secret; the only secret in the agent
  dir is the session token, valid only at the egress proxy, for this
  session's models (+ in full access the owner's MCP servers, whose bearer
  the PROXY adds), until expiry. GitHub pushes run in the runner (SPEC §83.3).
"""
from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Dict, List, Optional, Sequence

from . import freeze, gateway, hostplatform
from .config import Settings, settings
from .workspace import Workspace

LABEL = "eri.code.session"
HOME = "/home/agent"
AGENT_DIR = f"{HOME}/.pi/agent"


def gateway_on(s: Settings) -> bool:
    """The egress gateway regime: full access AND CODE_GATEWAY=1 (docs/dev/eri-code-egress-gateway.md)."""
    return bool(s.full_access and s.gateway)


def sandbox_net(s: Settings) -> str:
    """The network the engine sandboxes join: the gateway's INTERNAL one in the gateway regime."""
    return s.gateway_network if gateway_on(s) else s.sandbox_network


def egress_url_for(s: Settings) -> str:
    """The egress proxy as the SANDBOX reaches it: in the gateway regime by address (its DNS is the gateway,
    which answers allowlisted names only)."""
    return (s.gateway_egress_url or s.egress_url) if gateway_on(s) else s.egress_url


def gateway_args(s: Settings, token: str) -> List[str]:
    """`docker run` flags that point a sandbox at the gateway: proxy variables (both spellings: curl reads only
    the lower-case `http_proxy`), the egress proxy kept direct, the gateway as DNS server."""
    if not (gateway_on(s) and token and s.gateway_ip):
        return []
    from urllib.parse import urlsplit
    purl = gateway.proxy_url(s.gateway_ip, s.gateway_port, token)
    host = urlsplit(egress_url_for(s)).hostname or ""
    no_proxy = ",".join(x for x in (host, "localhost", "127.0.0.1") if x)
    out = ["--dns", s.gateway_ip]
    for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        out += ["-e", f"{k}={purl}"]
    out += ["-e", f"NO_PROXY={no_proxy}", "-e", f"no_proxy={no_proxy}", "-e", "NODE_USE_ENV_PROXY=1"]
    return out


def container_name(sid: str, run: int) -> str:
    return f"eri-code-{sid[:12]}-{run}"


def base_args(s: Settings, name: str, sid: str, network: str) -> List[str]:
    return [s.docker_bin, "run", "--rm", "--name", name, "--label", f"{LABEL}={sid}",
            "--user", f"{s.file_uid}:{s.file_gid}",
            "--memory", s.mem, "--memory-swap", s.mem, "--cpus", str(s.cpus),
            "--pids-limit", str(s.pids),
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
            "--tmpfs", "/tmp:rw,nosuid,nodev,size=1g",
            "--tmpfs", f"{HOME}:rw,nosuid,nodev,size=512m,uid={s.file_uid},gid={s.file_gid},mode=0700",
            "--network", network,
            "-e", f"HOME={HOME}", "-e", "LANG=C.UTF-8", "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-e", "GIT_CONFIG_COUNT=1", "-e", "GIT_CONFIG_KEY_0=safe.directory",
            "-e", "GIT_CONFIG_VALUE_0=*"]


def workspace_mounts(s: Settings, ws: Workspace) -> List[str]:
    out = ["-v", f"{s.host_path(ws.path)}:/work:rw"]
    if ws.mode == "worktree" and ws.repo and ws.admin_dir:
        gitdir = os.path.join(ws.repo, ".git")
        out += ["-v", f"{s.host_path(gitdir)}:{gitdir}:ro",
                "-v", f"{s.host_path(ws.admin_dir)}:{ws.admin_dir}:rw"]
    return out


REGISTRY_ENV = ["-e", f"PIP_CONFIG_FILE={AGENT_DIR}/pip.conf", "-e", f"NPM_CONFIG_USERCONFIG={AGENT_DIR}/npmrc"]


def engine_argv(s: Settings, ws: Workspace, sid: str, run: int, agent_dir: str,
                engine_cmd: List[str], registries: bool = False,
                full_access: bool = False, toolchains: Sequence[str] = (),
                gateway_token: str = "") -> List[str]:
    """`docker run -i …` for the engine (stdin/stdout = the RPC pipe).
    `registries`: pip/npm read their config (the egress registry routes, with
    the session token) from the agent dir (Auto mode, SPEC §25.16).
    `full_access`: git reads its identity from the agent-dir gitconfig
    (SPEC §83); it holds no credential.
    `toolchains`: the shared read-only toolchain mount + env (SPEC §135).
    `gateway_token`: in the gateway regime, the session's token for the egress gateway (proxy + DNS flags)."""
    argv = base_args(s, container_name(sid, run), sid, sandbox_net(s))
    argv.insert(2, "-i")
    argv += ["-e", f"PI_CODING_AGENT_DIR={AGENT_DIR}"]
    # the host tools' wording follows the host platform profile (eri-pi gate.ts)
    argv += ["-e", f"ERI_HOST_PLATFORM={hostplatform.PROFILE.name}"]
    if s.project_secrets:
        argv += ["-e", "ERI_PROJECT_SECRETS=1"]      # the gate scrubs every tool result through the runner (design §13.2)
    if full_access:
        argv += ["-e", f"GIT_CONFIG_GLOBAL={AGENT_DIR}/gitconfig"]
    if registries:
        argv += REGISTRY_ENV
    argv += gateway_args(s, gateway_token)
    argv += workspace_mounts(s, ws)
    argv += list(toolchains)
    argv += ["-v", f"{s.host_path(agent_dir)}:{AGENT_DIR}:rw", "-w", "/work", s.sandbox_image]
    return argv + engine_cmd


def check_argv(s: Settings, ws: Workspace, sid: str, command: str, name: str = "check",
               toolchains: Sequence[str] = ()) -> List[str]:
    """The oracle: the check command in a fresh container with NO network.
    Also the OpenSpec CLI operations of the runner (`name="openspec"`).
    `toolchains`: as in `engine_argv` (a Gradle/npm check runs offline)."""
    argv = base_args(s, f"eri-code-{name}-{sid[:12]}", sid, "none")
    argv += workspace_mounts(s, ws)
    argv += list(toolchains)
    return argv + ["-w", "/work", s.sandbox_image, "sh", "-c", command]


def selftest_argv(s: Settings, token: str, blocked: List[str],
                  expect_blocked: bool = True, gateway_token: str = "") -> List[str]:
    """A throwaway sandbox that tries the internet and the egress proxy.
    `expect_blocked` (default regime): the internet must FAIL; in full access
    it must succeed (the policy matrix, not the network, is the gate).
    Gateway regime (`gateway_token`): direct internet must FAIL, a tunnel to an allowlisted host must open,
    a tunnel to an unlisted host and to a private address must be refused by the gateway.
    Prints one JSON line."""
    script = (
        "import json,os,sys,urllib.request\n"
        "out={}\n"
        "for u in json.loads(os.environ['BLOCKED']):\n"
        "  try:\n"
        "    urllib.request.urlopen(u,timeout=6); out[u]='REACHABLE'\n"
        "  except Exception as e: out[u]='blocked: '+type(e).__name__\n"
        "r=urllib.request.Request(os.environ['EGRESS']+'/models',"
        "headers={'Authorization':'Bearer '+os.environ['TOK']})\n"
        "try:\n"
        "  out['egress']=urllib.request.urlopen(r,timeout=15).status\n"
        "except Exception as e: out['egress']='error: '+type(e).__name__+' '+str(e)[:80]\n"
        "print(json.dumps(out))\n")
    if gateway_token:
        script = (
            "import base64,json,os,socket,urllib.request\n"
            "out={}\n"
            "op=urllib.request.build_opener(urllib.request.ProxyHandler({}))\n"
            "for u in json.loads(os.environ['BLOCKED']):\n"
            "  try:\n"
            "    op.open(u,timeout=6); out[u]='REACHABLE'\n"
            "  except Exception as e: out[u]='blocked: '+type(e).__name__\n"
            "def via(t):\n"
            "  try:\n"
            "    c=socket.create_connection((os.environ['GW_IP'],int(os.environ['GW_PORT'])),timeout=15)\n"
            "    a=base64.b64encode(('eri:'+os.environ['GW_TOK']).encode()).decode()\n"
            "    c.sendall(('CONNECT %s HTTP/1.1\\r\\nHost: %s\\r\\nProxy-Authorization: Basic %s\\r\\n\\r\\n'%(t,t,a)).encode())\n"
            "    l=c.recv(300).split(b'\\r\\n')[0].decode(); c.close(); return l\n"
            "  except Exception as e: return 'error: '+type(e).__name__\n"
            "out['gw_allowed']=via(os.environ['GW_PROBE'])\n"
            "out['gw_unlisted']=via('unlisted.example.org:443')\n"
            "out['gw_private']=via('192.0.2.1:443')\n"
            "r=urllib.request.Request(os.environ['EGRESS']+'/models',"
            "headers={'Authorization':'Bearer '+os.environ['TOK']})\n"
            "try:\n"
            "  out['egress']=op.open(r,timeout=15).status\n"
            "except Exception as e: out['egress']='error: '+type(e).__name__+' '+str(e)[:80]\n"
            "print(json.dumps(out))\n")
    argv = base_args(s, f"eri-code-selftest-{os.getpid()}", "selftest", sandbox_net(s))
    extra: List[str] = []
    if gateway_token:
        extra = ["--dns", s.gateway_ip] if s.gateway_ip else []
        extra += ["-e", f"GW_IP={s.gateway_ip}", "-e", f"GW_PORT={s.gateway_port}", "-e", f"GW_TOK={gateway_token}",
                  "-e", f"GW_PROBE={s.gateway_probe}"]
    return argv + extra + ["-e", f"BLOCKED={json.dumps(blocked)}", "-e", f"EGRESS={egress_url_for(s)}",
                           "-e", f"TOK={token}", s.sandbox_image, "python3", "-c", script]


# ── docker CLI ──────────────────────────────────────────────────────────────

async def exec_cmd(argv: List[str], timeout: float = 60.0) -> Dict[str, Any]:
    proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return {"rc": -1, "out": "", "err": "timeout"}
    return {"rc": proc.returncode, "out": out.decode(errors="replace"),
            "err": err.decode(errors="replace")}


async def network_internal(s: Optional[Settings] = None, name: str = "") -> Optional[bool]:
    """True/False = the sandbox network is/isn't `internal`; None = missing."""
    s = s or settings()
    r = await exec_cmd([s.docker_bin, "network", "inspect", "-f", "{{.Internal}}", name or s.sandbox_network])
    if r["rc"] != 0:
        return None
    return r["out"].strip() == "true"


async def gateway_healthy(s: Settings) -> bool:
    """The gateway answers /health with 200 (it has its key and is up). Tests replace this."""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=3.0) as c:
            return (await c.get(s.gateway_health_url)).status_code == 200
    except (httpx.HTTPError, OSError):
        return False


async def network_ok(s: Optional[Settings] = None) -> Optional[bool]:
    """True = the sandbox network exists with the right egress posture for the
    regime: `internal` in the default regime, NOT internal in full access
    (SPEC §83); in full access WITH the gateway: the gateway network is
    `internal` AND the gateway is healthy AND the runner holds its key. Never
    a fallback to the open network. None = the network is missing."""
    s = s or settings()
    if gateway_on(s):
        internal = await network_internal(s, s.gateway_network)
        if internal is None:
            return None
        if not internal or len(s.gateway_key) < 32 or not s.gateway_ip:
            return False
        return await gateway_healthy(s)
    internal = await network_internal(s)
    if internal is None:
        return None
    return (not internal) if s.full_access else internal


async def unpause(name: str, s: Optional[Settings] = None) -> None:
    s = s or settings()
    await exec_cmd([s.docker_bin, "unpause", name], timeout=10)       # fails harmlessly when not paused


async def unpause_labelled(s: Optional[Settings] = None) -> int:
    """Sandboxes a crashed runner left paused (startup recovery, before they are killed)."""
    s = s or settings()
    r = await exec_cmd([s.docker_bin, "ps", "-q", "--filter", f"label={LABEL}", "--filter", "status=paused"])
    ids = [x for x in r["out"].split() if x]
    for cid in ids:
        await exec_cmd([s.docker_bin, "unpause", cid], timeout=10)
    return len(ids)


async def kill(name: str, s: Optional[Settings] = None) -> None:
    s = s or settings()
    await exec_cmd([s.docker_bin, "kill", name], timeout=20)


async def list_labelled(s: Optional[Settings] = None) -> Optional[List[Dict[str, str]]]:
    """Running sandboxes: [{id, session, name}]; None when Docker cannot be
    asked (never treat that as "no containers")."""
    s = s or settings()
    r = await exec_cmd([s.docker_bin, "ps", "--filter", f"label={LABEL}", "--format",
                        "{{.ID}}\t{{.Label \"" + LABEL + "\"}}\t{{.Names}}"], timeout=30)
    if r["rc"] != 0:
        return None
    out = []
    for line in r["out"].splitlines():
        parts = (line.split("\t") + ["", "", ""])[:3]
        if parts[0]:
            out.append({"id": parts[0], "session": parts[1], "name": parts[2]})
    return out


async def kill_labelled(s: Optional[Settings] = None) -> int:
    """Sandboxes left behind by a previous runner process."""
    s = s or settings()
    r = await exec_cmd([s.docker_bin, "ps", "-q", "--filter", f"label={LABEL}"])
    ids = [x for x in r["out"].split() if x]
    for cid in ids:
        await exec_cmd([s.docker_bin, "kill", cid], timeout=20)
    return len(ids)


class Pipe:
    """A `docker run -i` process speaking JSON lines on stdin/stdout."""

    def __init__(self, argv: List[str], name: str):
        self.argv = argv
        self.name = name
        self.proc: Optional[asyncio.subprocess.Process] = None
        self.stderr_tail = ""

    async def start(self) -> None:
        self.proc = await asyncio.create_subprocess_exec(
            *self.argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, limit=16 * 1024 * 1024)
        asyncio.get_running_loop().create_task(self._drain_stderr())

    async def _drain_stderr(self) -> None:
        assert self.proc and self.proc.stderr
        while True:
            line = await self.proc.stderr.readline()
            if not line:
                return
            self.stderr_tail = (self.stderr_tail + line.decode(errors="replace"))[-2000:]

    async def send(self, obj: Dict[str, Any]) -> None:
        assert self.proc and self.proc.stdin
        self.proc.stdin.write((json.dumps(obj) + "\n").encode())
        await self.proc.stdin.drain()

    async def readline(self) -> Optional[bytes]:
        assert self.proc and self.proc.stdout
        line = await self.proc.stdout.readline()
        return line or None

    async def stop(self, s: Optional[Settings] = None) -> None:
        freeze.unregister(self.name)
        await unpause(self.name, s)             # a paused container cannot be left behind by a runner git call
        await kill(self.name, s)
        if self.proc is not None:
            try:
                await asyncio.wait_for(self.proc.wait(), 20)
            except asyncio.TimeoutError:
                self.proc.kill()
