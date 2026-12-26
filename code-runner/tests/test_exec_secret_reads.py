# SPDX-License-Identifier: MPL-2.0
"""Secret-bearing READS through host_exec ask in Semi-auto (the docs promise it): the environment of the process, a word of the
secrets denylist, the Unraid keys under /boot. Before: `env`, `grep -r token /mnt/user/appdata` and `cat /boot/config/wireguard/…`
fell through to plain `host_exec` / read-only and ran with no tap."""
import pytest

from code_runner import asklist, fullauto, readonly

CWD = "/mnt/cache/projects/x"


@pytest.mark.parametrize("cmd", ["env", "printenv", "printenv HOME", "export -p", "declare -p", "set",
                                 "grep -r token /mnt/user/appdata", "cat x < /mnt/a/.env", "ls; env", "env | sort"])
def test_secret_bearing_exec_is_a_protected_read(cmd):
    cat, _ = fullauto.host_exec_class(cmd, cwd=CWD)
    assert cat == asklist.HOST_PROTECTED_READ, cmd
    assert asklist.verdict("semi_auto", cat) == "ask"


@pytest.mark.parametrize("cmd", ["ls", "mkdir x", "git status", "curl -sS -o /dev/null http://localhost:8080/", "env FOO=1 true", "set -e", "grep -r needle ."])
def test_ordinary_commands_are_not_protected_reads(cmd):
    assert fullauto.host_exec_class(cmd, cwd=CWD)[0] != asklist.HOST_PROTECTED_READ, cmd


@pytest.mark.parametrize("cmd", ["cat /boot/config/wireguard/wg0.conf", "ls /boot/config/wireguard",
                                 "cat /boot/config/plugins/dynamix.my.servers/myservers.cfg"])
def test_unraid_keys_under_boot_are_not_a_plain_read(cmd, monkeypatch):
    monkeypatch.setenv("ERI_HOST_PLATFORM", "unraid")
    import importlib
    from code_runner import hostops, hostplatform
    importlib.reload(hostplatform)
    importlib.reload(hostops)
    importlib.reload(readonly)
    try:
        assert not readonly.classify(cmd, host=True, cwd="/").readonly
    finally:
        monkeypatch.undo()
        importlib.reload(hostplatform)
        importlib.reload(hostops)
        importlib.reload(readonly)
