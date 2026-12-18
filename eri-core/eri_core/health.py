# SPDX-License-Identifier: MPL-2.0
"""Per-role health: what `python -m eri_core --check` (the container's HEALTHCHECK) and `--status` report."""
from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request
from typing import Dict, List, Mapping, Optional, Tuple

from .roles import ROLES, Role


def probe_http(port: int, paths, timeout: float = 3.0) -> Optional[str]:
    """None when every path answers 200, else why not."""
    for p in paths:
        url = f"http://127.0.0.1:{port}{p}"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:   # nosec - loopback only
                if r.status != 200:
                    return f"{p} answered HTTP {r.status}"
        except urllib.error.HTTPError as e:
            return f"{p} answered HTTP {e.code}"
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            return f"{p}: {getattr(e, 'reason', e)}"
    return None


def probe_role(role: Role, env: Mapping[str, str], timeout: float = 3.0) -> Optional[str]:
    pr = role.probe
    if pr.kind == "http":
        return probe_http(pr.port, pr.paths, timeout)
    if pr.kind == "cmd":
        try:
            r = subprocess.run(list(pr.argv), cwd=role.cwd if os.path.isdir(role.cwd) else None, env=role.env(env),
                               capture_output=True, text=True, timeout=timeout + 7)
        except (OSError, subprocess.TimeoutExpired) as e:
            return str(e)
        return None if r.returncode == 0 else ((r.stderr or r.stdout).strip().splitlines() or ["failed"])[-1]
    return f"unknown probe {pr.kind}"


def read_state(state_dir: str = "/tmp/eri-core") -> Dict[str, dict]:
    try:
        with open(os.path.join(state_dir, "state.json")) as f:
            return json.load(f).get("roles", {})
    except (OSError, ValueError):
        return {}


def check(names: List[str], env: Mapping[str, str], state_dir: str = "/tmp/eri-core",
          table: Optional[Mapping[str, Role]] = None) -> List[Tuple[str, bool, str]]:
    """[(role, ok, detail)] for every enabled role. A role is healthy when its process is `running` AND its probe passes."""
    table = table or ROLES
    state = read_state(state_dir)
    out = []
    for n in names:
        st = state.get(n, {})
        if state and st.get("state") not in (None, "running"):
            out.append((n, False, f"supervisor says {st.get('state')} (restarts: {st.get('restarts', 0)}, last exit {st.get('last_exit')})"))
            continue
        why = probe_role(table[n], env)
        extra = f", restarted {st['restarts']}x" if st.get("restarts") else ""
        out.append((n, why is None, (why or "ok") + extra if why is None else why))
    return out
