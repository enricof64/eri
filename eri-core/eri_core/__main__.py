# SPDX-License-Identifier: MPL-2.0
"""python -m eri_core [--check | --status | --plan]

(no argument)  run the roles ERI_ROLES names under the supervisor (PID 1 of the core container)
--check        exit 0 when every enabled role is running and its probe passes (the HEALTHCHECK); one line per role
--status       the same lines, always exit 0
--plan         print the roles, ports and what is missing, start nothing (exit 2 when the configuration is refused)
"""
from __future__ import annotations

import os
import sys
from typing import List

from . import health, roles
from .supervisor import Supervisor

STATE_DIR = os.environ.get("ERI_CORE_STATE_DIR", "/tmp/eri-core")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def selected() -> List[str]:
    names = roles.parse_roles(os.environ.get("ERI_ROLES"))
    if "auth" in names:
        missing = roles.auth_missing(os.environ)
        if missing:
            raise roles.RoleError("role `auth` needs " + ", ".join(missing) + " (the identity provider's settings); "
                                  "it is a gate, so it is never started half configured")
    return names


def main(argv: List[str]) -> int:
    try:
        names = selected()
    except roles.RoleError as e:
        print(f"eri_core: {e}", file=sys.stderr)
        return 2
    if "--plan" in argv:
        for n in names:
            r = roles.ROLES[n]
            print(f"{n}\t{','.join(str(p) for p in r.ports)}\t{r.what}")
        return 0
    if "--check" in argv or "--status" in argv:
        res = health.check(names, os.environ, STATE_DIR)
        for n, ok, why in res:
            print(f"{n:10s} {'ok' if ok else 'FAIL'}  {why}")
        return 0 if "--status" in argv or all(ok for _, ok, _ in res) else 1
    sup = Supervisor(names, os.environ, state_dir=STATE_DIR,
                     max_restarts=_int("ERI_ROLE_MAX_RESTARTS", 8), window=float(_int("ERI_ROLE_RESTART_WINDOW", 300)),
                     stop_timeout=float(_int("ERI_STOP_TIMEOUT", 25)))
    return sup.run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
