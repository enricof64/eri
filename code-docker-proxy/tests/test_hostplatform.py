# SPDX-License-Identifier: MPL-2.0
"""Host platform profiles for the bind checks (apps/eri-cli/core/policy/platforms.json).

`unraid` must forbid EXACTLY the paths that were hard-coded before #378;
`generic` no Unraid path; an unknown value never fewer paths."""
import json
import re
from pathlib import Path

from docker_proxy import hostplatform

DATA_FILE = Path(__file__).resolve().parents[2] / "apps" / "eri-cli" / "core" / "policy" / "platforms.json"
BEFORE = ("/boot", "/mnt/user", "/etc", "/proc", "/sys", "/dev", "/run", "/var/run",
          "/var/lib/docker", "/root", "/usr", "/bin", "/sbin", "/lib", "/lib64")


def test_same_file_as_code_runner():
    assert hostplatform.load_data() == json.loads(DATA_FILE.read_text())


def test_unraid_is_exactly_the_rules_before_the_split():
    name, paths = hostplatform.resolve("unraid")
    assert name == "unraid" and set(paths) == set(BEFORE) and len(paths) == len(BEFORE)


def test_generic_is_default_and_has_no_unraid_path():
    for v in (None, "", " generic "):
        name, paths = hostplatform.resolve(v)
        assert name == "generic"
        assert not [p for p in paths if re.search(r"/mnt|/boot/config", p)]
        assert set(paths) == set(BEFORE) - {"/mnt/user"}


def test_unknown_is_strict_superset():
    name, strict = hostplatform.resolve("unraid ")
    assert name == "unraid"
    name, strict = hostplatform.resolve("unraidd")
    assert name == "strict"
    for prof in hostplatform.load_data()["profiles"]:
        assert set(hostplatform.resolve(prof)[1]) <= set(strict)
