# SPDX-License-Identifier: MPL-2.0
"""Guard against published ports and secret defaults that reach the LAN (issue #380).

When the manual path (cp .env.example .env) is used, the dashboard admin port
8769 used to be published on all interfaces, so any LAN client got admin rights.
Docker-published ports also bypass host firewalls such as ufw. These tests check
the compose defaults: every published port must bind loopback unless it is public
by design, the dashboard must default to loopback, and .env.example must not ship
non-empty passwords, secrets or tokens.
"""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
# Nothing is public by design any more (SPEC §788): the `auth` profile ports bind loopback too, and a
# proxy on another host sets SB_AUTH_PORT & co. on purpose (docs/operate/hardening.md).
PUBLIC_BY_DESIGN = set()
VAR = re.compile(r"\$\{(\w+)(?::([-?])([^{}]*))?\}")


def _expand(text):
    """Resolve ${NAME:-DEFAULT} to DEFAULT, and ${NAME} / ${NAME:?msg} to empty."""
    def repl(m):
        return (m.group(3) or "") if m.group(2) == "-" else ""
    previous = None
    while previous != text:
        previous, text = text, VAR.sub(repl, text)
    return text


# The main file and the optional overlays a clean install may add with -f.
COMPOSE_FILES = ("docker-compose.yml", "docker-compose.code.yml", "docker-compose.contacts.yml")


def _compose(name="docker-compose.yml"):
    return yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))


def _all_services():
    for name in COMPOSE_FILES:
        yield from _compose(name)["services"].items()


def test_published_ports_are_loopback_unless_public_by_design():
    problems = []
    for service, spec in _all_services():
        for raw in spec.get("ports", []) or []:
            assert isinstance(raw, str), f"service '{service}': port must be a string, got {raw!r}"
            resolved = _expand(raw)
            parts = resolved.split(":")
            if len(parts) == 2:
                host_ip, container_port = None, parts[1]
            elif len(parts) == 3:
                host_ip, container_port = parts[0], parts[2]
            else:
                problems.append(f"service '{service}': cannot parse port '{raw}' -> '{resolved}'")
                continue
            if host_ip in ("127.0.0.1", "localhost"):
                continue
            if (service, container_port) in PUBLIC_BY_DESIGN:
                continue
            problems.append(
                f"service '{service}': port '{raw}' (default '{resolved}') is published on all "
                "interfaces; default it to 127.0.0.1 or add it to PUBLIC_BY_DESIGN"
            )
    assert not problems, "\n".join(problems)


def test_dashboard_admin_port_defaults_to_loopback():
    ports = [_expand(p) for p in _compose()["services"]["eri-brain-dashboard"]["ports"]]
    assert any(p.startswith("127.0.0.1:") and p.endswith(":8769") for p in ports), (
        f"eri-brain-dashboard (admin port 8769) must default to 127.0.0.1, got {ports}"
    )


def test_env_example_has_no_secret_defaults():
    leaks = []
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.strip().endswith(("PASSWORD", "SECRET", "TOKEN")) and value.strip():
            leaks.append(key.strip())
    assert not leaks, f".env.example ships non-empty secret defaults: {leaks}"
