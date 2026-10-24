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
])
def test_deny_reason_blocks(path):
    assert hostops.deny_reason(path), path


@pytest.mark.parametrize("path", [
    "/", "/etc/hosts", "/srv/appdata/litellm/config.yaml",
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
    assert "model_list" in ok(hostops.execute({"op": "read", "path": "/srv/projects/demo/cfg/config.yaml"}))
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


# ── approval preview ───────────────────────────────────────────────────────
def test_preview_diff(host):
    (host / "etc" / "big.conf").write_text("".join(f"line {i}\n" for i in range(100)))
    new = "".join(f"line {i}\n" if i != 50 else "CHANGED\n" for i in range(100))
    pv = hostops.approval_preview({"op": "write", "path": "/etc/big.conf", "content": new})
    assert pv["reason"] == "write a file on the server: /etc/big.conf"
    assert pv["target"] == "/etc/big.conf"
    a = pv["args"].splitlines()
    assert a[0] == "/etc/big.conf" and a[1] == "+1 -1 lines:"
    assert "-line 50" in a and "+CHANGED" in a and "line 0" not in pv["args"]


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
    assert "-> /etc/hosts" in pv["args"] and "no change" in pv["args"]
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
    assert len(hostops.approval_preview({"op": "exec", "command": long})["args"]) == hostops.EXEC_PREVIEW_CHARS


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
