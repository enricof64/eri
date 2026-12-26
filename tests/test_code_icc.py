# SPDX-License-Identifier: MPL-2.0
"""scripts/code-sandbox-icc.sh: the rule set keeps the gateway and the egress proxy reachable and drops the rest of the
bridge, in that order; the compose option defaults to Docker's own behaviour. Nothing is run against a firewall."""
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "code-sandbox-icc.sh"


def printed(**env):
    e = {**os.environ, "CODE_ICC_BRIDGE": "br-test0001", **env}
    r = subprocess.run(["bash", str(SCRIPT), "print"], capture_output=True, text=True, env=e, check=True)
    return r.stdout.strip().splitlines()


def test_gateway_and_egress_are_accepted_before_the_drop():
    lines = printed()
    accept_gw = next(i for i, ln in enumerate(lines) if "-d 172.29.240.2 -j ACCEPT" in ln)
    accept_eg = next(i for i, ln in enumerate(lines) if "-d 172.29.240.3 -j ACCEPT" in ln)
    drop = next(i for i, ln in enumerate(lines) if ln.endswith("-j DROP"))
    assert accept_gw < drop and accept_eg < drop
    # the replies of the gateway and the egress proxy to the sandboxes are accepted too
    assert any("-s 172.29.240.2 -d 172.29.240.0/24 -j ACCEPT" in ln for ln in lines[:drop])
    assert any("-s 172.29.240.3 -d 172.29.240.0/24 -j ACCEPT" in ln for ln in lines[:drop])


def test_only_the_sandbox_bridge_is_touched():
    lines = printed()
    body = [ln for ln in lines if ln.startswith("-A ")]
    assert body and all(("-i br-test0001 -o br-test0001" in ln) or ln.endswith("-j RETURN") for ln in body)
    assert lines[0] == "-N ERI-CODE-ICC" and lines[-1] == "-I DOCKER-USER 1 -j ERI-CODE-ICC"


def test_addresses_follow_the_environment():
    lines = printed(CODE_GATEWAY_SUBNET="10.99.0.0/24", CODE_GATEWAY_IP="10.99.0.2", CODE_GATEWAY_EGRESS_IP="10.99.0.3")
    text = "\n".join(lines)
    assert "10.99.0.2" in text and "10.99.0.3" in text and "172.29.240" not in text


def test_compose_option_defaults_to_dockers_own_behaviour():
    text = (ROOT / "docker-compose.code.yml").read_text()
    m = re.search(r'com\.docker\.network\.bridge\.enable_icc:\s*"\$\{CODE_GATEWAY_ICC:-true\}"', text)
    assert m, "code-sandbox-gw needs the CODE_GATEWAY_ICC option with default true"
    assert text.index("enable_icc") > text.index("code-sandbox-gw:\n    name: code-sandbox-gw")


def test_script_is_documented():
    doc = (ROOT / "docs" / "operate" / "code-gateway.md").read_text()
    assert "code-sandbox-icc.sh" in doc and "CODE_GATEWAY_ICC" in doc
