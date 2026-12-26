# SPDX-License-Identifier: MPL-2.0
"""Host platform profiles (ERI_HOST_PLATFORM, apps/eri-cli/core/policy/platforms.json).

The `unraid` profile is the reference installation: its effective rules must
be EXACTLY the rules that were hard-coded before the split (#378), so the
production host notices nothing. `generic` must carry no Unraid path. An
unknown value must never yield fewer rules than any real profile."""
import json
import re
from pathlib import Path

import pytest

from code_runner import hostplatform, readonly

DATA_FILE = Path(__file__).resolve().parents[2] / "apps" / "eri-cli" / "core" / "policy" / "platforms.json"

# The rules as they were hard-coded before #378 (hostops.DENY_TREES,
# readonly.BROAD_ROOTS_RX, config.FORBIDDEN_ROOTS, the /mnt/*/ share views).
BEFORE_DENY_TREES = ("/proc", "/sys", "/dev", "/boot/config/ssh", "/boot/config/ssl", "/etc/ssh")
BEFORE_BROAD_RX = re.compile(r"^/(mnt(/(user0?|disk\d+|cache|[a-z0-9_-]+pool))?)?/?$")
BEFORE_WORKSPACE_FORBIDDEN = ("/mnt/user",)
UNRAID_MARKERS = re.compile(r"/mnt|/boot/config|unraid", re.I)

SAMPLE_PATHS = [
    "/", "//", "/mnt", "/mnt/", "/mnt/user", "/mnt/user/", "/mnt/user0", "/mnt/user1",
    "/mnt/disk1", "/mnt/disk12", "/mnt/disk", "/mnt/cache", "/mnt/cache/", "/mnt/cache/appdata",
    "/mnt/fastpool", "/mnt/fast_pool", "/mnt/Pool", "/mnt/userdata", "/mnt/remotes",
    "/mnt/user/projects", "/etc", "/srv", "/home", "/Users", "/mntx", "/mnt/disk1/x",
]


def test_data_file_is_the_one_loaded():
    assert hostplatform.load_data() == json.loads(DATA_FILE.read_text())


def test_unset_or_empty_is_generic():
    for v in (None, "", "  "):
        assert hostplatform.resolve(v).name == "generic"
    assert hostplatform.resolve(" UNRAID ").name == "unraid"


def test_unraid_profile_is_exactly_the_rules_before_the_split():
    p = hostplatform.resolve("unraid")
    # the rules before the split, plus the Unraid keys the docs promise ask (WireGuard, the Unraid connect API key; 2026-12-24)
    assert set(p.read_deny_trees) == set(BEFORE_DENY_TREES) | {"/boot/config/wireguard", "/boot/config/plugins/dynamix.my.servers"}
    assert p.workspace_forbidden_roots == BEFORE_WORKSPACE_FORBIDDEN
    assert readonly.share_views(p) == ("/mnt",)
    rx = readonly.broad_roots_rx(p)
    for path in SAMPLE_PATHS:
        assert bool(rx.match(path)) == bool(BEFORE_BROAD_RX.match(path)), path


def test_generic_profile_has_no_unraid_path():
    p = hostplatform.resolve("generic")
    for v in p.read_deny_trees + p.walk_deny_roots + p.workspace_forbidden_roots + p.bind_forbidden:
        assert not UNRAID_MARKERS.search(v), v
    assert p.share_views_roots == ()
    rx = readonly.broad_roots_rx(p)
    assert rx.match("/") and not rx.match("/mnt") and not rx.match("/mnt/user")
    profile = hostplatform.load_data()["profiles"]["generic"]
    assert not UNRAID_MARKERS.search(json.dumps(profile["hints"]))


@pytest.mark.parametrize("value", ["unriad", "linux", "none", "*", "generic,unraid"])
def test_unknown_value_is_strict_superset_of_every_profile(value):
    strict = hostplatform.resolve(value)
    assert strict.name == "strict" and strict.requested == value
    for name in hostplatform.load_data()["profiles"]:
        p = hostplatform.resolve(name)
        for key in ("read_deny_trees", "walk_deny_roots", "workspace_forbidden_roots", "bind_forbidden",
                    "share_views_roots"):
            assert set(getattr(p, key)) <= set(getattr(strict, key)), (name, key)


def test_core_is_in_every_profile():
    core = hostplatform.load_data()["core"]
    for name in list(hostplatform.load_data()["profiles"]) + ["strict-typo"]:
        p = hostplatform.resolve(name)
        assert set(core["read_deny_trees"]) <= set(p.read_deny_trees)
        assert set(core["bind_forbidden"]) <= set(p.bind_forbidden)


def test_walk_regexes_are_portable():
    """The same regexes are read by eri-pi (JavaScript): no Python-only syntax."""
    data = hostplatform.load_data()
    rxs = list(data["core"]["walk_deny_roots"])
    for p in data["profiles"].values():
        rxs += p["walk_deny_roots"]
    for r in rxs:
        re.compile(r)
        assert "(?P" not in r and "(?<" not in r and "\\Z" not in r and "\\A" not in r, r


def test_missing_data_file_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(hostplatform, "_candidates", lambda: (tmp_path / "nope.json",))
    with pytest.raises(RuntimeError):
        hostplatform.load_data()
    bad = tmp_path / "bad.json"
    bad.write_text("{")
    monkeypatch.setattr(hostplatform, "_candidates", lambda: (bad,))
    with pytest.raises(RuntimeError):
        hostplatform.load_data()


def test_env_selects_the_profile(monkeypatch, capsys):
    monkeypatch.setenv("ERI_HOST_PLATFORM", "unraid")
    assert hostplatform.current().name == "unraid"
    monkeypatch.setenv("ERI_HOST_PLATFORM", "unraid-typo")
    assert hostplatform.current().name == "strict"
    assert "not a known platform profile" in capsys.readouterr().err
