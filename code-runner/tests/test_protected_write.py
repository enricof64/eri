# SPDX-License-Identifier: MPL-2.0
"""The protected-write floor (`host_protected_write`): a write that can change what runs later or what ERI may do asks in EVERY mode,
an administrator in Full-auto included; the check is made on the resolved path, in the runner and again in code-hostd.
Invented paths only."""
import asyncio
import os

import pytest

from code_runner import approval_policy, asklist, config, fullauto, hostd, hostops, protectedwrite
from test_hostops import host  # noqa: F401  (fixture)
from test_semi_auto_policy import WT, _rig

PROTECTED = [
    # read denylist: keys, credentials, CLI settings
    "/root/.ssh/authorized_keys", "/home/u/.ssh/id_ed25519", "/home/u/.aws/credentials", "/root/.claude/settings.json",
    "/root/.claude/hooks/x.py", "/root/.codex/config.toml", "/root/.pi/agent/mcp.json", "/home/u/.gemini/settings.json",
    "/srv/app/secrets/db.txt", "/srv/app/server.pem", "/srv/app/.env", "/root/.claude.json", "/home/u/.config/anything/x",
    # shell, scheduler, boot, units
    "/root/.bashrc", "/home/u/.zshrc", "/home/u/.profile", "/etc/profile.d/x.sh", "/etc/crontab", "/etc/cron.d/job",
    "/var/spool/cron/crontabs/root", "/etc/rc.local", "/etc/init.d/x", "/etc/systemd/system/a.service", "/home/u/x/b.timer",
    "/etc/sudoers.d/u", "/etc/ssh/sshd_config",
    # ERI control files
    "/mnt/cache/appdata/brain-assist/data/approval_policy.json", "/data/safety_settings.json", "/data/mail_profiles.json",
    "/mnt/cache/appdata/brain-assist/data/channel_policy.json",
    # compose files outside a project checkout, env files
    "/mnt/user/appdata/stack/docker-compose.yml", "/boot/config/plugins/compose.manager/projects/x/compose.yaml",
    "/mnt/cache/projects/eri/code-hostd/docker-compose.yml",
    # git hooks and config of any repo, also in a worktree
    "/mnt/cache/projects/x/.git/hooks/pre-commit", "/mnt/cache/projects/x/.git/config", "/mnt/cache/projects/x/.git/worktrees/w/hooks/post-merge",
    "/home/u/.gitconfig",
]
NOT_PROTECTED = [
    "/mnt/cache/projects/x/src/main.py", "/mnt/cache/projects/x/tokens.py", "/mnt/cache/projects/x/docs/secrets-handling.md",
    "/mnt/cache/projects/x/docker-compose.yml", "/tmp/session/out.txt", "/mnt/cache/projects/x/.github/workflows/ci.yml",
    "/mnt/cache/projects/x/README.md", "/mnt/cache/projects/x/.gitignore",
]


@pytest.mark.parametrize("p", PROTECTED)
def test_protected_paths_are_recognised(p):
    assert protectedwrite.write_reason(p), p


@pytest.mark.parametrize("p", NOT_PROTECTED)
def test_ordinary_project_files_are_not_protected(p):
    assert protectedwrite.write_reason(p) == "", p


@pytest.mark.parametrize("p", [
    "/srv/a/../../root/.ssh/authorized_keys", "/ROOT/.SSH/Authorized_Keys", "/Root/.BashRC", "/root/./.ssh//authorized_keys",
    "/root/.ssh\u200b/authorized_keys", "/root/.s\u202esh/x", "/root/．ssh/x", "/root/.\u00adbashrc", "/etc/CRON.D/x",
    "/x/.GIT/HOOKS/pre-push", "/root/.ssh /x", "/root/.ssh./x", "/data/Approval_Policy.JSON",
])
def test_path_tricks_do_not_hide_a_protected_file(p):
    assert protectedwrite.write_reason(p), p


def test_a_symlink_is_resolved_before_matching(host):  # noqa: F811
    (host / "root" / ".ssh").mkdir(parents=True)
    (host / "srv" / "work").mkdir(parents=True)
    os.symlink("/root/.ssh", host / "srv" / "work" / "innocent")
    os.symlink("../../root/.bashrc", host / "srv" / "work" / "rc")
    real = lambda p: hostops._resolve(p, strict=False)  # noqa: E731
    assert protectedwrite.write_reason("/srv/work/innocent/keys.txt") == ""            # the literal form alone does not show it
    assert protectedwrite.write_reason("/srv/work/innocent/keys.txt", real=real)       # resolved: it does
    assert protectedwrite.write_reason("/srv/work/rc", real=real)
    # the broker's preview resolves the target itself and flags it
    prev = hostops.approval_preview({"op": "write", "path": "/srv/work/innocent/keys.txt", "content": "k"})
    assert prev["protected"] and "PROTECTED" in prev["reason"] and prev["target"].endswith("/root/.ssh/keys.txt")
    assert prev["args"].startswith("TARGET: /root/.ssh/keys.txt")
    assert "PROTECTED FILE" in prev["args"]


def test_an_ordinary_preview_shows_the_target_and_no_flag(host):  # noqa: F811
    prev = hostops.approval_preview({"op": "write", "path": "/srv/work/a.txt", "content": "x"})
    assert prev["args"].startswith("TARGET: /srv/work/a.txt") and not prev["protected"] and "PROTECTED" not in prev["reason"]


@pytest.mark.parametrize("cmd", [
    "echo x >> /root/.bashrc", "tee /root/.ssh/authorized_keys", "cp k /root/.ssh/authorized_keys", "sed -i s/a/b/ /etc/crontab",
    "git config core.hooksPath /tmp/h", "crontab /tmp/c", "mv x /etc/systemd/system/a.service", "ln -s /tmp/x /root/.zshrc",
    "install -m 755 x /mnt/cache/projects/x/.git/hooks/pre-commit", "echo x > ~/.profile", "chmod +x /etc/cron.d/job",
    "dd if=/tmp/a of=/root/.ssh/authorized_keys", "cp -t /root/.claude/ x",
])
def test_exec_forms_that_write_a_protected_file(cmd):
    cat, _why = fullauto.host_exec_class(cmd, session="s1", cwd="/srv")
    # whichever floor category names it (a key file is also a protected READ, a `dd` also destructive): it is never plain exec
    assert cat in (asklist.HOST_PROTECTED_WRITE, asklist.HOST_PROTECTED_READ, asklist.HOST_DESTRUCTIVE), cmd


@pytest.mark.parametrize("cmd", ["echo x > /srv/work/out.txt", "git config --get user.name", "crontab -l", "cp a b", "make test"])
def test_ordinary_exec_is_not_flagged(cmd):
    assert fullauto.host_exec_class(cmd, session="s1", cwd="/srv/work")[0] != asklist.HOST_PROTECTED_WRITE, cmd


@pytest.mark.parametrize("mode", ["classic", "semi_auto", "full_auto", "plan"])
@pytest.mark.parametrize("admin", [False, True])
def test_the_floor_asks_in_every_mode_for_everyone(mode, admin):
    tok = approval_policy.use(approval_policy.Policy({m: {asklist.HOST_PROTECTED_WRITE: "allow", asklist.HOST_BOOT: "allow"}
                                                      for m in ("classic", "semi_auto", "full_auto")}, admin))
    try:
        assert asklist.verdict(mode, asklist.HOST_PROTECTED_WRITE) == "ask", (mode, admin)
        assert asklist.verdict(mode, asklist.HOST_BOOT) == "ask", (mode, admin)
    finally:
        approval_policy.restore(tok)


@pytest.mark.parametrize("mode", ["semi_auto", "full_auto"])
def test_the_runner_asks_for_a_protected_write_even_for_an_administrator(env, host, monkeypatch, mode):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, mode)
    sess.meta["approval_policy"] = {"overrides": {}, "admin": True}
    asyncio.run(m._host(sess, {"req": {"op": "write", "path": "/root/.ssh/authorized_keys", "content": "k"}}))
    assert asked and ran == []
    # an ordinary write of the same session is not asked in Full-auto (the owner's opt-in)
    asked.clear()
    if mode == "full_auto":
        asyncio.run(m._host(sess, {"req": {"op": "write", "path": "/srv/work/a.txt", "content": "k"}}))
        assert not asked and len(ran) == 1


def test_the_runner_asks_for_a_protected_exec_in_full_auto_admin(env, host, monkeypatch):  # noqa: F811
    m, sess, asked, ran, snaps = _rig(env, host, monkeypatch, "full_auto")
    sess.meta["approval_policy"] = {"overrides": {}, "admin": True}
    asyncio.run(m._host(sess, {"req": {"op": "exec", "command": "echo x >> /root/.bashrc", "cwd": WT}}))
    assert asked and ran == []


@pytest.mark.parametrize("approval", ["semiauto:a", "fullauto-admin:a", "semiauto-admin:a", "policy-admin:a", "fullauto:a"])
def test_hostd_refuses_a_protected_write_under_an_automatic_id(host, monkeypatch, approval):  # noqa: F811
    monkeypatch.setenv("CODE_HOSTD_KEY", "ab" * 32)
    ran = []
    monkeypatch.setattr(hostops, "execute", lambda req, approved=False: ran.append(req) or {"ok": True, "output": "ok"})

    def call(req, appr):
        return hostd.handle({"action": "execute", "req": req, "meta": hostd.sign(req, {"session": "s1", "approval": appr})})

    bad = call({"op": "write", "path": "/root/.ssh/authorized_keys", "content": "k"}, approval)
    assert bad["ok"] is False and "refused by code-hostd" in bad["error"] and not ran
    # a symlink to it is resolved by the broker
    (host / "root" / ".ssh").mkdir(parents=True)
    (host / "srv" / "work").mkdir(parents=True)
    os.symlink("/root/.ssh", host / "srv" / "work" / "ln")
    bad = call({"op": "write", "path": "/srv/work/ln/authorized_keys", "content": "k"}, approval)
    assert bad["ok"] is False and not ran
    bad = call({"op": "exec", "command": "echo x >> /root/.bashrc", "cwd": "/"}, approval)
    assert bad["ok"] is False and not ran


def test_hostd_still_takes_a_phone_approved_protected_write(host, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CODE_HOSTD_KEY", "ab" * 32)
    req = {"op": "write", "path": "/root/.bashrc", "content": "alias a=b\n"}
    r = hostd.handle({"action": "execute", "req": req, "meta": hostd.sign(req, {"session": "s1", "approval": "rid-123"})})
    assert r["ok"] is True
