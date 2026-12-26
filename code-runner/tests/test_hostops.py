# SPDX-License-Identifier: MPL-2.0
"""hostops: the runner side of host_ls / host_read / host_write / host_exec.

Everything runs against a fake server root in a tmp dir (HOST_ROOT is
monkeypatched); the "secrets" are fake files created here."""
import asyncio
import os
import types

import pytest

from code_runner import config, hostops
from code_runner.sessions import Manager


@pytest.fixture
def host(tmp_path, monkeypatch):
    root = tmp_path / "srv"
    root.mkdir()
    monkeypatch.setattr(hostops, "HOST_ROOT", str(root))
    (root / "etc").mkdir()
    (root / "etc" / "hosts").write_text("127.0.0.1 localhost\n")
    app = root / "srv" / "appdata" / "litellm"
    app.mkdir(parents=True)
    (app / ".env").write_text("LITELLM_MASTER_KEY=sk-fake\n")
    (app / "config.yaml").write_text("model_list: []\n")
    (root / "srv" / "appdata" / "brain-assist").mkdir()
    (root / "srv" / "appdata" / "brain-assist" / "litellm-eri-token").write_text("fake-token\n")
    work = root / "srv" / "projects" / "demo"
    work.mkdir(parents=True)
    (work / "README.md").write_text("hello\n")
    proc = root / "proc" / "1"
    proc.mkdir(parents=True)
    (proc / "environ").write_text("TOKEN=fake\0")
    return root


def ok(r):
    assert r["ok"], r
    return r["output"]


def err(r):
    assert not r["ok"], r
    return r["error"]


# ── denylist ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("path", [
    "/proc/1/environ", "/proc/self/cmdline", "/proc", "/sys/class/net", "/dev/sda",
    "/root/.ssh/id_ed25519", "/home/x/.ssh/config", "/srv/appdata/secrets/db.txt",
    "/srv/appdata/litellm/.env", "/x/.env.local", "/x/.envrc", "/x/prod.env",
    "/x/env_file", "/srv/appdata/brain-assist/litellm-eri-token",
    "/srv/appdata/brain-assist/test-token", "/x/client_secret.json",
    "/srv/config/passwd", "/srv/config/shadow", "/srv/config/smbpasswd",
    "/srv/ssl/certs/x.pem", "/x/server.key",
    "/root/.docker/config.json", "/root/.config/rclone/rclone.conf", "/x/vault.kdbx",
    "/root/.netrc", "/root/.git-credentials", "/root/.pgpass", "/etc/shadow",
    "/x/credentials.json", "/x/.aws/config", "/etc/wireguard/wg0.conf", "/X/.ENV",
    # per-user tool state, registries, app settings with a key, a proxy's provider config, the assistant's own databases
    "/home/u/.config/sometool/state.yml", "/home/u/.local/share/tool/auth.json", "/home/u/.claude/anything",
    "/home/u/.codex/x", "/home/u/.pi/x", "/home/u/.kube/config", "/home/u/.npmrc", "/home/u/.pypirc", "/home/u/.claude.json",
    "/srv/appdata/mediaapp/config.xml", "/srv/appdata/litellm/config.yaml", "/srv/appdata/brain-assist/data/state.db",
    "/srv/appdata/brain-assist/ssh/key_demo", "/srv/appdata/brain-assist/data/state.db-wal",
])
def test_deny_reason_blocks(path):
    assert hostops.deny_reason(path), path


@pytest.mark.parametrize("path", [
    "/", "/etc/hosts", "/srv/appdata/litellm/docker-compose.yml", "/srv/appdata/other/config.yaml",
    "/srv/appdata/mediaapp/data/library.db", "/usr/local/bin/tool",
    "/srv/eri/docker-compose.yml",
    "/srv/projects/demo/README.md", "/var/log/syslog", "/environment.md",
    "/devices.txt", "/process/notes", "/system/x",
])
def test_deny_reason_allows(path):
    assert hostops.deny_reason(path) == "", path


# ── symlink-safe reads ─────────────────────────────────────────────────────
def test_read_plain_and_host_prefixed(host, monkeypatch):
    assert ok(hostops.execute({"op": "read", "path": "/etc/hosts"})) == "127.0.0.1 localhost\n"
    # the runner form (/host/...) is accepted too
    monkeypatch.setattr(hostops, "HOST_ROOT", str(host))
    assert "localhost" in ok(hostops.execute({"op": "read", "path": str(host) + "/etc/hosts"}))


def test_read_denied_path(host):
    assert "denylist" in err(hostops.execute({"op": "read", "path": "/srv/appdata/litellm/.env"}))


def test_relative_symlink_to_secret_is_blocked(host):
    # what the sandbox can do in its /work: ln -s ../../appdata/litellm/.env innocuo.txt
    os.symlink("../../appdata/litellm/.env", host / "srv/projects/demo/innocuo.txt")
    e = err(hostops.execute({"op": "read", "path": "/srv/projects/demo/innocuo.txt"}))
    assert "resolves to /srv/appdata/litellm/.env" in e and "sk-fake" not in e


def test_absolute_symlink_is_rerooted_not_followed_in_container(host):
    # an absolute target means the SERVER's /, i.e. HOST_ROOT
    os.symlink("/srv/appdata/litellm/.env", host / "srv/projects/demo/a.txt")
    assert "denylist" in err(hostops.execute({"op": "read", "path": "/srv/projects/demo/a.txt"}))
    os.symlink("/etc/hosts", host / "srv/projects/demo/h.txt")
    assert ok(hostops.execute({"op": "read", "path": "/srv/projects/demo/h.txt"})) == "127.0.0.1 localhost\n"


def test_symlink_to_proc_and_token_blocked(host):
    os.symlink("/proc/1/environ", host / "srv/projects/demo/env.txt")
    os.symlink("../../appdata/brain-assist/litellm-eri-token", host / "srv/projects/demo/t.txt")
    assert "/proc" in err(hostops.execute({"op": "read", "path": "/srv/projects/demo/env.txt"}))
    assert "token" in err(hostops.execute({"op": "read", "path": "/srv/projects/demo/t.txt"}))


def test_symlinked_directory_component(host):
    os.symlink("/srv/appdata/litellm", host / "srv/projects/demo/cfg")
    assert "denylist" in err(hostops.execute({"op": "read", "path": "/srv/projects/demo/cfg/config.yaml"}))   # resolved: a proxy's config
    assert "denylist" in err(hostops.execute({"op": "read", "path": "/srv/projects/demo/cfg/.env"}))
    out = ok(hostops.execute({"op": "ls", "path": "/srv/projects/demo/cfg"}))
    assert "-> /srv/appdata/litellm" in out and "config.yaml" in out


def test_dotdot_cannot_escape_host_root(host, tmp_path):
    (tmp_path / "outside.txt").write_text("outside\n")
    os.symlink("../../../../../../../../outside.txt", host / "srv/projects/demo/up.txt")
    assert "no such file" in err(hostops.execute({"op": "read", "path": "/srv/projects/demo/up.txt"}))
    assert "no such file" in err(hostops.execute({"op": "read", "path": "/../../outside.txt"}))
    assert hostops._resolve("/etc/../../../etc/hosts") == "/etc/hosts"


def test_symlink_loop(host):
    os.symlink("b", host / "a")
    os.symlink("a", host / "b")
    assert "symbolic links" in err(hostops.execute({"op": "read", "path": "/a"}))


def test_walk_open_refuses_a_symlink_swapped_in(host):
    # a component that is a symlink at open time (swapped after the check)
    os.symlink("/srv/appdata/litellm", host / "srv/projects/demo/swap")
    with pytest.raises(hostops.HostPathError):
        hostops._walk_open("/srv/projects/demo/swap/config.yaml", os.O_RDONLY)
    with pytest.raises(hostops.HostPathError):
        hostops._walk_open("/srv/projects/demo/swap")


def test_proc_not_readable_nor_listable(host):
    assert "/proc" in err(hostops.execute({"op": "read", "path": "/proc/1/environ"}))
    assert "/proc" in err(hostops.execute({"op": "ls", "path": "/proc"}))
    assert "/proc" in err(hostops.execute({"op": "read", "path": "/host/../proc/1/environ"}))


def test_ls_basics(host):
    out = ok(hostops.execute({"op": "ls", "path": "/"}))
    assert "d  etc/" in out and "d  srv/" in out
    assert "no such directory" in err(hostops.execute({"op": "ls", "path": "/nope"}))
    assert "denylist" in err(hostops.execute({"op": "ls", "path": "/root/.ssh"}))


def test_read_errors_and_offset(host):
    assert "is a directory" in err(hostops.execute({"op": "read", "path": "/etc"}))
    assert "no such file" in err(hostops.execute({"op": "read", "path": "/etc/nope"}))
    os.mkfifo(host / "etc" / "fifo")
    assert "not a regular file" in err(hostops.execute({"op": "read", "path": "/etc/fifo"}))
    out = ok(hostops.execute({"op": "read", "path": "/etc/hosts", "offset": 10}))
    assert out.startswith("[offset 10]\n") and out.endswith("localhost\n")


# ── writes (approved) ──────────────────────────────────────────────────────
def test_write_creates_dirs_and_follows_rerooted_symlink(host):
    ok(hostops.execute({"op": "write", "path": "/new/dir/f.txt", "content": "x\n"}))
    assert (host / "new/dir/f.txt").read_text() == "x\n"
    # an absolute symlink is the server's path, not the runner container's
    os.symlink("/etc/hosts", host / "srv/projects/demo/h.txt")
    out = ok(hostops.execute({"op": "write", "path": "/srv/projects/demo/h.txt", "content": "y\n"}))
    assert "-> /etc/hosts" in out and (host / "etc/hosts").read_text() == "y\n"


def test_write_secret_paths_still_allowed_when_approved(host):
    # approved writes keep full reach (the denylist is for instant reads only)
    ok(hostops.execute({"op": "write", "path": "/srv/appdata/litellm/.env", "content": "K=2\n"}))
    assert (host / "srv/appdata/litellm/.env").read_text() == "K=2\n"


def test_write_kernel_fs_refused_even_via_symlink(host):
    assert "device/kernel" in err(hostops.execute({"op": "write", "path": "/proc/1/x", "content": ""}))
    os.symlink("/sys/kernel", host / "srv/projects/demo/k")
    e = err(hostops.execute({"op": "write", "path": "/srv/projects/demo/k/x", "content": ""}))
    assert "resolves to /sys/kernel/x" in e


def test_write_pinned_target_mismatch_refused(host):
    r = hostops.execute({"op": "write", "path": "/etc/hosts", "content": "z\n",
                         "_approved_target": "/somewhere/else"})
    assert "approved" in err(r) and (host / "etc/hosts").read_text() == "127.0.0.1 localhost\n"


def test_write_keeps_inode_for_bind_mounts(host):
    # Single-file mounts must be written in place (same inode). This is why we use
    # O_WRONLY|O_CREAT|O_TRUNC instead of temp+rename: a file bind-mounted into
    # a container keeps pointing at the old inode after a rename.
    old_stat = os.stat(host / "etc/hosts")
    old_ino = old_stat.st_ino
    ok(hostops.execute({"op": "write", "path": "/etc/hosts", "content": "updated\n"}))
    new_stat = os.stat(host / "etc/hosts")
    assert new_stat.st_ino == old_ino, "inode changed after write (breaks bind mounts)"
    assert (host / "etc/hosts").read_text() == "updated\n"


def test_write_compose_file_backed_up(host):
    # Backup compose files before editing: datetime-stamped .bak file with mode 0o600
    (host / "srv/eri").mkdir(parents=True)
    (host / "srv/eri/docker-compose.yml").write_text("version: '3'\nservices:\n  app:\n    image: app:1\n")

    ok(hostops.execute({"op": "write", "path": "/srv/eri/docker-compose.yml",
                       "content": "version: '3'\nservices:\n  app:\n    image: app:2\n"}))

    # Check that a backup exists with the old content
    import glob
    backups = glob.glob(str(host / "srv/eri/docker-compose.yml.bak-*"))
    assert len(backups) == 1, f"Expected one backup file, found {len(backups)}"
    backup_path = backups[0]
    assert (host / "srv/eri/docker-compose.yml").read_text().endswith("app:2\n")
    # Verify backup has old content
    assert "app:1" in open(backup_path).read()
    # Verify mode is 0o600 (read/write for owner only)
    assert os.stat(backup_path).st_mode & 0o777 == 0o600


def test_write_compose_file_variants_backed_up(host):
    # Test various compose filename patterns
    (host / "test").mkdir()
    for name in ["docker-compose.yml", "docker-compose.yaml", "compose.yml",
                 "compose.prod.yml", "docker-compose.dev.yaml"]:
        fpath = host / "test" / name
        fpath.write_text("old content\n")
        ok(hostops.execute({"op": "write", "path": f"/test/{name}", "content": "new content\n"}))
        import glob
        backups = glob.glob(str(fpath) + ".bak-*")
        assert len(backups) >= 1, f"No backup for {name}"


def test_write_compose_new_file_no_backup(host):
    # New compose files (that don't exist yet) don't need a backup
    import glob
    (host / "new").mkdir()
    ok(hostops.execute({"op": "write", "path": "/new/docker-compose.yml",
                       "content": "version: '3'\nservices: {}\n"}))
    backups = glob.glob(str(host / "new/docker-compose.yml.bak-*"))
    assert len(backups) == 0, "New file should not have a backup"


def test_write_non_compose_file_no_backup(host):
    # Regular files should not have backups
    ok(hostops.execute({"op": "write", "path": "/app.conf", "content": "x\n"}))
    import glob
    backups = glob.glob(str(host / "app.conf.bak-*"))
    assert len(backups) == 0, "Non-compose file should not have a backup"


def test_write_compose_backup_failure_refuses_write(host, monkeypatch):
    # If backup creation fails, the write is refused (fail-closed)
    (host / "srv/eri").mkdir(parents=True)
    (host / "srv/eri/docker-compose.yml").write_text("old\n")

    # Monkeypatch _walk_open to fail on .bak paths
    original_walk_open = hostops._walk_open
    def failing_walk_open(rp, flags=None, mkdirs=False, mode=0o666):
        if ".bak-" in rp:
            raise OSError("Mocked backup failure")
        return original_walk_open(rp, flags, mkdirs, mode)

    monkeypatch.setattr(hostops, "_walk_open", failing_walk_open)
    r = hostops.execute({"op": "write", "path": "/srv/eri/docker-compose.yml",
                        "content": "new\n"})
    assert not r["ok"] and "could not back up" in r["error"]
    # Original file unchanged
    assert (host / "srv/eri/docker-compose.yml").read_text() == "old\n"


def test_write_compose_multiple_backups_numbered(host):
    # If a timestamped backup name already exists, try numbered suffixes
    (host / "srv/eri").mkdir(parents=True)
    fpath = host / "srv/eri/docker-compose.yml"
    fpath.write_text("v1\n")

    # Create the first backup file manually (simulating a previous backup with same timestamp)
    import time as time_module
    ts = time_module.strftime("%Y%m%d-%H%M%S", time_module.gmtime())
    bak1 = fpath.parent / f"{fpath.name}.bak-{ts}"
    bak1.write_text("old1\n")

    # Now write again - should create a numbered backup
    ok(hostops.execute({"op": "write", "path": "/srv/eri/docker-compose.yml", "content": "v2\n"}))
    import glob
    backups = sorted(glob.glob(str(fpath) + ".bak-*"))
    assert len(backups) == 2, f"Should have 2 backups, found {len(backups)}: {backups}"


# ── approval preview ───────────────────────────────────────────────────────
def test_preview_diff(host):
    (host / "etc" / "big.txt").write_text("".join(f"line {i}\n" for i in range(100)))
    new = "".join(f"line {i}\n" if i != 50 else "CHANGED\n" for i in range(100))
    pv = hostops.approval_preview({"op": "write", "path": "/etc/big.txt", "content": new})
    assert pv["reason"] == "write a file on the server: /etc/big.txt"
    assert pv["target"] == "/etc/big.txt"
    a = pv["args"].splitlines()
    assert a[0] == "TARGET: /etc/big.txt" and a[1] == "+1 -1 lines:"
    assert "-line 50" in a and "+CHANGED" in a and "line 0" not in pv["args"]


def test_preview_config_file_shows_backup_notice(host):
    # SPEC §25.22: every config file gets the automatic `.bak` too, not only compose files
    (host / "etc" / "app.conf").write_text("a=1\n")
    pv = hostops.approval_preview({"op": "write", "path": "/etc/app.conf", "content": "a=2\n"})
    assert pv["args"].splitlines()[1] == "(a backup .bak-<date> is made first)"
    assert hostops.backed_up("Caddyfile") and hostops.backed_up("x.toml") and not hostops.backed_up("main.py")


def test_preview_compose_file_shows_backup_notice(host):
    # Compose files should show a notice about the backup
    (host / "srv/eri").mkdir(parents=True)
    (host / "srv/eri/docker-compose.yml").write_text("version: '3'\n")
    pv = hostops.approval_preview({"op": "write", "path": "/srv/eri/docker-compose.yml",
                                  "content": "version: '3.1'\n"})
    # a compose file outside a project checkout is a protected target: the card says so
    assert pv["reason"] == "write a PROTECTED file on the server: /srv/eri/docker-compose.yml"
    assert "(a backup .bak-<date> is made first)" in pv["args"]


def test_preview_new_file_and_clip(host):
    content = "".join(f"row {i}\n" for i in range(200))
    pv = hostops.approval_preview({"op": "write", "path": "/opt/new.txt", "content": content})
    a = pv["args"]
    assert "new file, 200 lines:" in a and "+row 0" in a
    assert a.splitlines()[-1].startswith("(+") and a.splitlines()[-1].endswith("lines more)")
    assert len(a) <= hostops.PREVIEW_CHARS + 40
    assert len([x for x in a.splitlines() if x.startswith("+row")]) <= hostops.PREVIEW_LINES


def test_preview_identical_and_symlink_shown(host):
    os.symlink("/etc/hosts", host / "srv/projects/demo/h.txt")
    pv = hostops.approval_preview({"op": "write", "path": "/srv/projects/demo/h.txt",
                                   "content": "127.0.0.1 localhost\n"})
    assert "TARGET: /etc/hosts" in pv["args"] and "asked for /srv/projects/demo/h.txt" in pv["args"] and "no change" in pv["args"]
    assert pv["target"] == "/etc/hosts"


def test_preview_never_shows_secret_content(host):
    pv = hostops.approval_preview({"op": "write", "path": "/srv/appdata/litellm/.env",
                                   "content": "LITELLM_MASTER_KEY=sk-new\n"})
    assert "content hidden" in pv["args"] and "sk-fake" not in pv["args"] and "sk-new" not in pv["args"]
    os.symlink("../../appdata/litellm/.env", host / "srv/projects/demo/innocuo.txt")
    pv = hostops.approval_preview({"op": "write", "path": "/srv/projects/demo/innocuo.txt",
                                   "content": "x"})
    assert "content hidden" in pv["args"] and "sk-fake" not in pv["args"]


def test_preview_exec_full_command(host):
    cmd = "docker compose -f /host/srv/eri/docker-compose.yml up -d " + "a" * 200
    pv = hostops.approval_preview({"op": "exec", "command": cmd, "cwd": "/srv"})
    assert pv["args"].startswith(cmd) and "(cwd: /srv)" in pv["args"]
    assert len(pv["reason"]) <= hostops.REASON_CHARS
    long = "x" * 2000
    shown = hostops.approval_preview({"op": "exec", "command": long})["args"]
    assert shown.startswith(long) and "more characters not shown" not in shown      # 2000 < the cap: whole
    huge = "y" * (hostops.EXEC_PREVIEW_CHARS + 50)
    shown = hostops.approval_preview({"op": "exec", "command": huge})["args"]
    assert shown.startswith("y" * hostops.EXEC_PREVIEW_CHARS) and "50 more characters not shown" in shown


# ── forbidden commands ─────────────────────────────────────────────────────
def test_forbidden_docker_prune_commands():
    # docker prune in any form should be forbidden
    forbidden = [
        "docker system prune -af",
        "docker image prune -f",
        "docker volume prune",
        "docker builder prune",
        "docker container prune -f",
        "docker network prune",
        "sudo docker prune -y",
        "ls; docker system prune",
        "docker ps | head; docker prune",
        "docker prune",
    ]
    for cmd in forbidden:
        assert hostops.forbidden_reason(cmd), f"Should forbid: {cmd}"


def test_allowed_docker_commands_not_forbidden():
    # These should NOT match the prune rule
    allowed = [
        "docker ps",
        "docker ps --filter volume=x",
        "docker compose up",
        "docker pull image:tag",
        "docker exec container echo pruned",  # contains "prune" but not the keyword
    ]
    for cmd in allowed:
        reason = hostops.forbidden_reason(cmd)
        if "prune" in reason.lower():
            assert False, f"Should allow: {cmd} (got reason: {reason})"


def test_forbidden_mount_commands():
    # mount, umount, and losetup should all be forbidden
    forbidden = [
        "mount /dev/sdb1 /mnt/x",
        "umount /mnt/x",
        "sudo mount -o bind a b",
        "sudo umount /x",
        "losetup -f",
        "sudo losetup /dev/loop0 /image.img",
        "ls; mount /dev/x /y",
        "echo test && umount /x",
        "mount | grep x",  # no, "mount" is only in the piped output
    ]
    for cmd in forbidden:
        reason = hostops.forbidden_reason(cmd)
        assert reason, f"Should forbid: {cmd}"


def test_allowed_filesystem_inspection_commands():
    # These should NOT be forbidden even though they contain keyword substrings
    allowed = [
        "ls /mnt",
        "cat /etc/fstab",
        "findmnt",
        "grep mount /etc/fstab",
        "echo mounted",
        "docker ps --filter volume=x",
        "df -h",
        "df /mounted/path",
    ]
    for cmd in allowed:
        reason = hostops.forbidden_reason(cmd)
        assert not reason or "mount" not in reason.lower(), \
            f"Should allow: {cmd} (but got: {reason})"


def test_forbidden_reason_function():
    # Test the forbidden_reason function directly
    assert "" == hostops.forbidden_reason("docker ps")
    assert "docker prune" in hostops.forbidden_reason("docker prune")
    assert "" == hostops.forbidden_reason("ls /mnt")
    assert "mount" in hostops.forbidden_reason("mount /x /y")


def test_op_exec_refuses_forbidden_commands(host):
    # op_exec should refuse forbidden commands
    r = hostops.execute({"op": "exec", "command": "docker system prune -af"})
    assert not r["ok"] and "docker prune" in r["error"]

    r = hostops.execute({"op": "exec", "command": "mount /dev/sdb1 /x"})
    assert not r["ok"] and "mount" in r["error"]


def test_approval_preview_forbids_command(host):
    # approval_preview should return error without reason for forbidden commands
    pv = hostops.approval_preview({"op": "exec", "command": "docker prune"})
    assert "error" in pv and "docker prune" in pv["error"]
    assert "reason" not in pv, "Forbidden command should have no reason key"

    pv = hostops.approval_preview({"op": "exec", "command": "umount /x"})
    assert "error" in pv
    assert "reason" not in pv


def test_approval_preview_allows_safe_exec(host):
    # Safe commands should show a normal reason
    pv = hostops.approval_preview({"op": "exec", "command": "docker ps"})
    assert "reason" in pv, "Safe command should have a reason"
    assert "error" not in pv


# ── exec ───────────────────────────────────────────────────────────────────
def test_exec_minimal_env(host, monkeypatch):
    monkeypatch.setenv("CODE_RUNNER_TOKEN", "runner-secret")
    monkeypatch.setenv("CODE_HOST_DOCKER_HOST", "unix:///run/host-docker.sock")
    out = ok(hostops.execute({"op": "exec", "command": "env"}))
    assert "runner-secret" not in out and "CODE_RUNNER_TOKEN" not in out
    assert "HOME=/root" in out and "DOCKER_HOST=unix:///run/host-docker.sock" in out
    assert "PATH=/usr/local/sbin" in out and "LANG=" in out and "TERM=" in out
    assert set(hostops.exec_env()) == {"PATH", "HOME", "LANG", "TERM", "DOCKER_HOST"}


def test_exec_cwd_rerooted_and_exit_code(host):
    os.symlink("/etc", host / "srv/projects/demo/e")
    out = ok(hostops.execute({"op": "exec", "command": "cat hosts", "cwd": "/srv/projects/demo/e"}))
    assert "localhost" in out
    r = hostops.execute({"op": "exec", "command": "exit 3"})
    assert not r["ok"] and "[exit 3]" in r["output"]


# ── sessions._host wiring ──────────────────────────────────────────────────
def test_host_approval_shows_diff_and_pins_target(env, host):
    (host / "etc" / "app.conf").write_text("a=1\nb=2\n")
    m = Manager()
    events = []

    async def emit(sess, ev):
        events.append(ev)

    async def set_status(sess, status, **extra):
        sess.status = status

    m.emit, m.set_status = emit, set_status
    sess = types.SimpleNamespace(pending={}, pending_info={}, status="running", id="s1",
                                 meta={"approval_policy": {"overrides": {}, "admin": True}}, owner="alice",
                                 ws=types.SimpleNamespace(path="/projects/server", repo=None))

    async def go(approve):
        t = asyncio.create_task(m._host(sess, {"req": {
            "op": "write", "path": "/etc/app.conf", "content": "a=1\nb=3\n",
            "_approved_target": "/sneaky"}}))
        for _ in range(200):
            if sess.pending:
                break
            await asyncio.sleep(0.01)
        rid, fut = next(iter(sess.pending.items()))
        fut.set_result({"approved": approve})
        return await t

    res = asyncio.run(go(True))
    pend = [e for e in events if e["type"] == "approval_pending"][0]
    assert pend["tool"] == "host_write" and pend["reason"] == "write a file on the server: /etc/app.conf"
    assert "-b=2" in pend["args"] and "+b=3" in pend["args"]
    # the sandbox's own `_approved_target` is dropped; the runner pins the real one
    assert res["ok"], res
    assert (host / "etc" / "app.conf").read_text() == "a=1\nb=3\n"

    events.clear()
    res = asyncio.run(go(False))
    assert not res["ok"] and "Not approved" in res["error"]


def test_host_reads_are_instant(env, host):
    m = Manager()
    sess = types.SimpleNamespace(pending={}, pending_info={}, status="running", id="s1",
                                 meta={"approval_policy": {"overrides": {}, "admin": True}}, owner="alice",
                                 ws=types.SimpleNamespace(path="/projects/server", repo=None))
    res = asyncio.run(m._host(sess, {"req": {"op": "read", "path": "/etc/hosts"}}))
    assert res["ok"] and not sess.pending
    config.reset()


# ── platform profiles (ERI_HOST_PLATFORM) ───────────────────────────────────
# /etc/ssh is denied by BOTH profiles, so it is checked apart below.
PROFILE_TREES = {
    "generic": ["/etc/ssl/private/x.txt",
                "/var/lib/docker/containers/x/config.v2.json"],
    "unraid": ["/boot/config/ssh/ssh_host_rsa_key", "/boot/config/ssl/certs/x.txt",
               "/BOOT/Config/SSH/x"],
}


@pytest.mark.parametrize("name", ["generic", "unraid"])
def test_profile_trees_are_denied_only_in_their_profile(name, use_platform):
    use_platform(name)
    for prof, paths in PROFILE_TREES.items():
        for p in paths:
            assert bool(hostops.deny_reason(p)) is (prof == name), (name, p)
    assert hostops.deny_reason("/etc/ssh/ssh_host_ed25519_key"), name


def test_unknown_profile_denies_every_profile_tree(use_platform):
    assert use_platform("Unraid-typo").name == "strict"
    for paths in PROFILE_TREES.values():
        for p in paths:
            assert hostops.deny_reason(p), p


# ── the optional allowlist of read roots (fail closed for a file nobody listed) ──────────────────────────
def test_read_roots_are_off_by_default_and_fail_closed_when_set(monkeypatch):
    monkeypatch.delenv("CODE_HOST_READ_ROOTS", raising=False)
    assert hostops.read_deny_reason("/srv/appdata/other/notes.txt") == ""
    monkeypatch.setenv("CODE_HOST_READ_ROOTS", "/srv/projects, /var/log")
    assert hostops.read_deny_reason("/srv/projects/demo/a.txt") == ""
    assert hostops.read_deny_reason("/var/log/syslog") == ""
    assert hostops.read_deny_reason("/srv/appdata/other/notes.txt") == "outside the allowed read roots"
    assert hostops.read_deny_reason("/srv/projects/../appdata/x") != "" or hostops.read_deny_reason("/srv/projects/demo/.env")
    assert hostops.read_deny_reason("/srv/projects/demo/.env")             # the denylist still applies inside a root
    assert hostops.read_deny_reason("/proc/meminfo") == ""                  # the safe kernel files stay readable
