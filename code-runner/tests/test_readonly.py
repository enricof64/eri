# SPDX-License-Identifier: MPL-2.0
"""readonly.classify: which shell commands skip the approval (SPEC §27.8).

Two tables per flavour: commands that MUST be auto-approved and commands that
MUST still ask, including the known bypass tricks. A row in the wrong table is
a security bug (or a lost tap); keep both tables growing."""
import pytest

from code_runner import readonly

UNTRUSTED = ("/srv/projects", "/srv/appdata/code-runner/state")


@pytest.fixture(autouse=True, params=["generic", "unraid"])
def platform(request, use_platform):
    """Every test of this module runs under each real platform profile: the
    core behaviour must not depend on it. Profile-specific cases at the end."""
    return use_platform(request.param)


def host(cmd, cwd="/"):
    return readonly.classify(cmd, host=True, cwd=cwd, untrusted=UNTRUSTED)


# ── host: auto-approved ────────────────────────────────────────────────────
HOST_READONLY = [
    # a realistic diagnostic session (invented service name)
    'grep -ri "myapp" /etc/caddy/ 2>/dev/null | head -50',
    'grep -rni "myapp" /srv/appdata/caddy/Caddyfile /srv/appdata/caddy/config 2>/dev/null',
    'echo "===== Caddyfile: righe myapp ====="; grep -niE "myapp" /srv/appdata/caddy/Caddyfile; echo',
    'echo "== certs =="; ls -1 /srv/appdata/caddy/data 2>/dev/null; echo; '
    'find /srv/appdata/caddy/data -iname "*myapp*" 2>/dev/null',
    "docker ps --format '{{.Names}}' | grep -i caddy",
    # everyday reads
    "ls -la /etc", "ls", "pwd", "uptime", "date", "date -u +%F", "date -d yesterday +%s", "which docker",
    "df -h", "du -sh /srv/appdata/caddy", "ps aux", "ps -ef | grep -v grep | grep caddy", "free -m",
    "cat /etc/hosts", "head -n 20 /var/log/syslog", "tail -n 100 /var/log/syslog", "tail -5 /etc/hosts",
    "wc -l /etc/group", "stat /etc/hosts", "file /usr/bin/docker", "uname -a", "id", "whoami",
    "find /etc -maxdepth 2 -name '*.conf'", "find /srv/appdata/caddy -type f -newer /etc/hosts",
    "printf '%s\\n' a b", "echo $", "echo 'a$b'",
    "docker ps -a", "docker ps --filter name=caddy -q", "docker images", "docker image ls",
    "docker logs --tail 200 caddy", "docker logs --since 10m caddy 2>&1 | tail -50",
    "docker container logs -t caddy", "docker stats --no-stream", "docker network ls", "docker volume ls",
    "docker inspect -f '{{.State.Status}}' caddy",
    "docker inspect --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{end}}' caddy",
    "docker inspect --format='{{json .NetworkSettings.Networks}}' caddy",
    "docker compose -f /srv/eri/docker-compose.yml ps",
    "docker compose config --services",
    "journalctl -u docker -n 50 --no-pager", "systemctl status docker",
    "sort /etc/hosts | uniq -c", "cut -d: -f1 /etc/group", "awk -F: '{print $1}' /etc/group",
    "awk '$3 == 0 {print}' /etc/group",
    "sed -n '1,20p' /etc/hosts", "sed -n '/caddy/,/^$/p' /etc/hosts", "sed 's/a/b/g' /etc/hosts",
    "sed -E -e 's#/x#/y#g' -e '/^#/d' /etc/hosts", "sed -n '$p' /etc/hosts", "sed '10q' /etc/hosts",
    "cat /etc/hosts | jq -r .x", "docker inspect -f '{{json .State}}' caddy | jq .Status",
    "cd /etc && ls", "cd /etc; cat hosts", "ls /etc || true", "grep -c x /etc/hosts && echo ok",
    "ls -R /etc/caddy", "rg -n caddy /etc/caddy", "grep -r --include='*.conf' listen /etc/nginx",
    "ls /srv/projects/server", "find /srv/projects/server -name '*.md'",
    "echo a # a comment > /etc/x",
    # sockets, addresses (SPEC §97.1)
    "ss -tlnp", "ss -s", "ip a", "ip -br addr", "ip route", "ip -j link show", "ip neigh",
    "ls \\\n  /etc",
]


@pytest.mark.parametrize("cmd", HOST_READONLY)
def test_host_readonly(cmd):
    v = host(cmd)
    assert v.readonly, (cmd, v.reason)


# ── host: must ask ─────────────────────────────────────────────────────────
HOST_ASK = [
    # writes and redirections
    "grep x f > /etc/y", "grep x f >> /etc/y", "ls >| /tmp/x", "ls &> /tmp/x", "ls 2> /tmp/err",
    "ls >& /tmp/x", "echo x | tee /etc/y", "ls 1>&-", "cat < /dev/stdin <> /etc/x",
    # sequences hiding a write
    "ls; rm -rf /", "ls && rm -rf /x", "ls || reboot", "ls\nrm -rf /", "ls | sh", "ls|bash",
    "cat /etc/hosts | xargs rm", "ls & rm x", "ls;;", "ls |",
    # substitution, expansion, quoting tricks
    "cat $(echo /etc/shadow)", "cat `echo /etc/shadow`", 'cat "$(id)"', "echo $HOME", "echo ${PATH}",
    "ls $IFS/etc", "find . $'-delete'", "find . $'\\x2ddelete'", 'echo "`id`"', "cat <(ls)", "ls >(cat)",
    "cat <<EOF\nx\nEOF", "cat <<< x", "(ls)", "{ ls; }", "ls {a,b}", "ls /etc/{passwd,shadow}",
    "echo 'unterminated", 'echo "unterminated', "echo x\\", "ls\x00", "ls\r",
    # programs that run other programs
    "eval ls", "sh -c ls", "bash -c 'ls'", "sudo ls", "xargs ls", "env ls", "env", "nohup ls",
    "timeout 5 ls", "command ls", "exec ls", "time ls", "! ls", "busybox ls", "python3 -c 'import os'",
    "perl -e 1", "nsenter -t 1 ls", "chroot / ls",
    # assignments and paths
    "PATH=/tmp ls", "LD_PRELOAD=/x.so ls", "X=1 ls", "X=1", "export X=1", "./ls", "/tmp/x/cat /etc/hosts",
    "/bin/ls", "l*", "~/bin/ls",
    # find / sed / awk / sort / uniq / tail / date writers
    "find . -delete", "find / -exec rm {} \\;", "find . -execdir id \\;", "find . -ok rm {} \\;",
    "find . -fprint /tmp/x", "find . -fprintf /tmp/x %p", "find . -fls /tmp/x", "find /etc -name *.conf",
    "sed -i s/a/b/ /etc/hosts", "sed -i.bak 's/a/b/' /etc/hosts", "sed -ni p /etc/hosts",
    "sed --in-place 's/a/b/' /etc/hosts", "sed --in-pl 's/a/b/' /etc/hosts", "sed 's/a/b/w /etc/x' /etc/hosts",
    "sed 's/a/b/e' /etc/hosts", "sed '1e id' /etc/hosts", "sed 'w /etc/x' /etc/hosts", "sed 'r /etc/shadow' x",
    "sed -f script.sed /etc/hosts", "sed 's/[/]/x/w /etc/x' /etc/hosts", "sed '1a hi' /etc/hosts",
    "sed 'W /tmp/x' /etc/hosts", "sed -e 'p' -e 'w /x' /etc/hosts",
    "awk 'BEGIN{system(\"id\")}'", "awk '{print > \"/etc/x\"}' /etc/hosts", "awk '{print | \"sh\"}' f",
    "awk 'BEGIN{while ((getline l < \"/etc/shadow\") > 0) print l}'", "awk -f prog.awk /etc/hosts",
    "awk '@load \"x\"'", "gawk -i inplace '{print}' /etc/hosts",
    "sort -o /etc/x /etc/hosts", "sort --output=/etc/x f", "sort --out=/etc/x f", "sort -uo /etc/x f",
    "sort --compress-program=sh f", "uniq /etc/hosts /etc/x", "tail -f /var/log/syslog",
    "tail -F /var/log/syslog", "tail -fn5 /var/log/syslog", "tail --follow=name x", "date -s '2020-01-01'",
    "date --set=now", "date 010100002020", "file -C -m x",
    # docker and services that change things or leak env
    "docker exec -u root caddy ls", "docker run --rm alpine", "docker restart caddy", "docker rm -f caddy",
    "docker compose up -d", "docker compose down", "docker compose config", "docker -H tcp://x ps",
    "docker --context x ps", "docker logs -f caddy", "docker logs --follow caddy", "docker stats",
    "docker inspect caddy", "docker inspect -f '{{.Config.Env}}' caddy", "docker inspect -f '{{json .}}' caddy",
    "docker inspect -f '{{json .Config}}' caddy", "docker inspect --format '{{ . }}' caddy",
    "docker inspect -f '{{range .Config.Env}}{{.}}{{end}}' caddy", "docker inspect -f '{{json $}}' caddy",
    "docker inspect -f '{{index .Config \"Env\"}}' caddy", "docker inspect -f '{{.Config | json}}' caddy",
    "docker container exec caddy ls", "docker image rm x", "docker system prune -f", "docker cp a:/x /y",
    "systemctl restart docker", "systemctl stop x", "systemctl show docker", "systemctl -H x status",
    "journalctl --vacuum-size=1M", "journalctl --rotate", "journalctl -f", "journalctl --flush",
    # git on the host: never chosen by an option, never printing file content (SPEC §97.1)
    "git -C /srv/projects/x log", "git -c core.pager=sh log", "git log --output=/x",
    "git --git-dir=/srv/projects/x/.git log", "git log -p", "git log --patch", "git log -L1,5:app.py",
    "git diff", "git diff HEAD~1", "git show HEAD", "git show --stat HEAD:secret.txt", "git grep password",
    "git blame app.py", "git cat-file -p HEAD:app.py", "git status -v", "git log --textconv",
    "git diff --stat --ext-diff", "git log --show-signature", "git diff --no-index --stat /etc/a /etc/b",
    "git log -- .env",
    # sockets and addresses
    "ss -K dst 192.0.2.1", "ss --kill", "ss -D /tmp/x", "ss -N other", "ss -E", "ip addr flush dev eth0",
    "ip link set eth0 down", "ip netns exec x sh", "ip -b cmds.txt", "ip -n other a", "ip route add x",
    "ip r get 192.0.2.1",
    # network
    "curl http://localhost:9999/", "wget http://x", "nc -l 1",
    # secrets (same denylist as host_read)
    "cat /srv/appdata/litellm/.env", "cat /root/.ssh/id_ed25519", "cat /etc/shadow",
    "head /proc/1/environ", "cat /proc/self/cmdline", "ls /root/.ssh", "grep -r password /etc",
    "grep -ri token /srv/appdata", "grep x /srv/appdata/brain-assist/litellm-eri-token",
    "cat ~/.docker/config.json", "find / -name '*.key'",
    "grep -r --include=*.env x /etc", "cat /x/server.pem", "wc -l < /etc/shadow", "cat < /etc/shadow",
    # content through globs, .., symlinks in sandbox-writable trees, unknown cwd
    "cat /srv/appdata/litellm/.e*", "head /etc/*", "cat /srv/appdata/*/config.yaml",
    "cat /etc/../etc/hosts", "cat /srv/projects/server/notes.txt",
    "grep -r x /srv/projects/server", "cd /srv/projects/server && cat x",
    "cd server && cat x", "cd - && cat x", "cat ~bob/x", "grep -R x /etc", "grep -r x -- /etc",
    "rg -L x /etc", "rg --pre sh x /etc", "rg --pre=sh x /etc", "rg -z x /etc",
    # walking whole pools (FUSE / array I/O)
    "du -sh /", "find / -name x", "ls -R /", "grep -r x /",
    "find -name x",
    # unparseable / exotic
    "", "   ", "&& ls", "ls &&", "case x in a) ls;; esac", "if true; then ls; fi",
    "for f in a; do cat $f; done", "function f { ls; }", "ls 2>",
]


@pytest.mark.parametrize("cmd", HOST_ASK)
def test_host_asks(cmd):
    v = host(cmd)
    assert not v.readonly, (cmd, v.command)


HOST_GIT_READONLY = ["git status", "git status -s", "git log --oneline -20", "git log -5 --format='%h %s'",
                     "git diff --stat", "git diff --name-only HEAD~1", "git show --stat HEAD", "git show -s HEAD",
                     "git branch -a", "git remote -v", "git rev-parse --abbrev-ref HEAD", "git --no-pager log -1"]


@pytest.mark.parametrize("cmd", HOST_GIT_READONLY)
def test_host_git_reads_in_a_trusted_repo(cmd):
    """git reads on the server (SPEC §97.1): a repository the sandbox cannot
    write, from a known folder, hardened (no fsmonitor, hooks, pager)."""
    v = host(cmd, cwd="/srv/eri")
    assert v.readonly, (cmd, v.reason)
    assert "-c core.fsmonitor=false" in v.command and "git hardened" in v.note
    # code-hostd classifies the rewritten command again: it must pass, unchanged
    again = readonly.classify(v.command, host=True, cwd="/srv/eri")
    assert again.readonly, again.reason
    assert not host("git -c core.fsmonitor=false status", cwd="/srv/eri").readonly
    assert not host(cmd, cwd="/srv/projects/server").readonly       # the sandbox can write it
    assert not host("cd /srv/projects/server && " + cmd).readonly
    assert not host("cd x && " + cmd).readonly                     # unknown folder
    assert host("cd /srv/eri && " + cmd).readonly


def test_host_git_hardening_runs(tmp_path):
    """The rewritten command is valid git and ignores the repository's own
    fsmonitor / pager (they would run a program)."""
    import subprocess
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null"}

    def g(*a):
        return subprocess.run(["git", *a], cwd=tmp_path, env=env, capture_output=True, text=True, check=True)
    g("init", "-q")
    (tmp_path / "f.txt").write_text("a\n")
    g("add", "f.txt")
    g("-c", "user.name=acme", "-c", "user.email=dev@example.com", "commit", "-qm", "first")
    (tmp_path / "f.txt").write_text("a\nb\n")
    marker = tmp_path / "ran"
    g("config", "core.fsmonitor", f"touch {marker}")
    g("config", "core.pager", f"touch {marker}; cat")
    blob = g("rev-parse", "HEAD:f.txt").stdout.strip()
    v = readonly.classify(f"git show --stat {blob}", host=True, cwd=str(tmp_path), untrusted=UNTRUSTED)
    r = subprocess.run(["sh", "-c", v.command], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "a" not in r.stdout          # a blob is never printed
    for cmd in ("git status -s", "git diff --stat", "git log --oneline", "git show --stat HEAD",
                "git show -s HEAD~0 -- f.txt"):
        v = readonly.classify(cmd, host=True, cwd=str(tmp_path), untrusted=UNTRUSTED)
        assert v.readonly, (cmd, v.reason)
        r = subprocess.run(["sh", "-c", v.command], cwd=tmp_path, env=env, capture_output=True, text=True)
        assert r.returncode == 0, (cmd, r.stderr)
    assert not marker.exists()


def test_host_cwd_in_sandbox_tree_reads_ask():
    assert not host("cat notes.txt", cwd="/srv/projects/server").readonly
    assert host("ls -la", cwd="/srv/projects/server").readonly
    # stdin filters read no file: fine anywhere
    assert host("docker logs caddy 2>&1 | grep -i error | head -5", cwd="/srv/projects/server").readonly
    assert not host("ls", cwd="/root/.ssh").readonly


def test_recursive_grep_gets_secret_exclusions_at_the_end():
    v = host('grep -ri "myapp" /etc/caddy/ 2>/dev/null | head -50')
    assert v.readonly and v.note == "secrets excluded"
    head, tail = v.command.split(" 2>/dev/null | head -50")
    assert tail == "" and head.startswith('grep -ri "myapp" /etc/caddy/ ')
    assert "'--exclude=*.[eE][nN][vV]'" in head and "'--exclude-dir=.[sS][sS][hH]'" in head
    assert "'--exclude=*[tT][oO][kK][eE][nN]*'" in head
    # the user's own --include comes BEFORE the exclusions (grep: last match wins)
    v = host("grep -r --include='*.yml' x /etc/caddy")
    assert v.command.index("--include") < v.command.index("'--exclude=")
    # a non-recursive grep is run as written
    assert host("grep x /etc/hosts").command == "grep x /etc/hosts"


def test_recursive_grep_exclusions_really_skip_secrets(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("grep"):
        pytest.skip("no grep")
    d = tmp_path / "cfg"
    (d / ".ssh").mkdir(parents=True)
    (d / "app.conf").write_text("needle=1\n")
    (d / ".env").write_text("needle=SECRET\n")
    (d / "API.TOKEN.txt").write_text("needle=SECRET\n")
    (d / ".ssh" / "config").write_text("needle=SECRET\n")
    (d / "server.KEY").write_text("needle=SECRET\n")
    v = readonly.classify(f"grep -r needle {d}", host=True, cwd="/", untrusted=())
    assert v.readonly
    out = subprocess.run(["sh", "-c", v.command], capture_output=True, text=True).stdout
    assert "app.conf" in out and "SECRET" not in out


def test_rg_exclusions_appended():
    v = host("rg -n caddy /etc/caddy")
    assert v.readonly and "'--glob=!*.[eE][nN][vV]'" in v.command and v.command.startswith("rg -n caddy /etc/caddy ")


# ── sandbox flavour ────────────────────────────────────────────────────────
SANDBOX_READONLY = [
    "git remote -v", "git status", "git log --oneline -5", "git diff HEAD~1", "git show HEAD:README.md",
    "grep -rn curl .", "rg -n ssh src/", "ls *.py", "cat src/*.py", "wc -l **/*.py", "cd src && ls",
    "find . -name '*.py' | head", "fd -e py", "tree -L 2", "openspec list --json", "jq . package.json",
    "diff a.py b.py", "sed -n 1,20p app.py",
]

SANDBOX_ASK = [
    "git push", "git fetch", "git remote add x y", "git commit -am x", "git -c core.pager=sh log",
    "git diff --output=x", "git branch new", "git remote show origin", "curl http://x", "pip install x",
    "rg foo *", "find * -name x", "sort * ", "sed -n p *", "docker ps", "ls > x", "python3 -m pytest",
    "rm -rf build", "npm i", "fd -x rm", "tree -o out",
]


@pytest.mark.parametrize("cmd", SANDBOX_READONLY)
def test_sandbox_readonly(cmd):
    v = readonly.classify(cmd)
    assert v.readonly, (cmd, v.reason)
    assert v.command == cmd          # the sandbox flavour never rewrites


@pytest.mark.parametrize("cmd", SANDBOX_ASK)
def test_sandbox_asks(cmd):
    assert not readonly.classify(cmd).readonly, cmd


@pytest.mark.parametrize("script", ["p", "1,5p", "$p", "/a/,/b/p", "s/a/b/g", "s|a|b|2", "/x/d; 5q",
                                    "1~2p", "/re/I,+3p", "y/abc/xyz/", "/a/!d", "1{p;q}", "\\%x%p"])
def test_sed_safe_scripts(script):
    readonly.sed_script_ok(script)


@pytest.mark.parametrize("script", ["w x", "s/a/b/w x", "s/a/b/e", "e id", "r /etc/shadow", "R x", "W x",
                                    "1a hi", "i\\x", "c x", ":a;ba", "s/a/b", "1,", "{p", "p}", "s/a/b/gw x",
                                    "v", "F", "s\nanb\n"])
def test_sed_unsafe_scripts(script):
    with pytest.raises(readonly.Unsafe):
        readonly.sed_script_ok(script)


# ── platform profiles (ERI_HOST_PLATFORM) ───────────────────────────────────
# Unraid: the pools and the user share are views of the same files, /mnt and
# whole pools are walk roots, the host keys live on the flash.
UNTRUSTED_UNRAID = ("/mnt/cache/projects", "/mnt/cache/appdata/code-runner/state")
HOST_ASK_UNRAID = [
    "cat /boot/config/ssh/ssh_host_rsa_key", "ls /boot/config/ssl",
    "cat /mnt/cache/projects/server/notes.txt",
    "cat /mnt/user/projects/server/innocuo.txt", "cat /mnt/disk1/projects/server/x",
    "cd /mnt/user/projects/server && cat x",
    "du -sh /mnt/user", "find /mnt -name x", "grep -r x /mnt/user/", "du -sh /mnt/disk1",
    "rg x /mnt/cache", "du -sh /mnt/user0", "find /mnt/fastpool -name x",
]
HOST_READONLY_UNRAID = [
    'grep -rni "wealth" /mnt/user/appdata/caddy/Caddyfile /mnt/user/appdata/caddy/config 2>/dev/null',
    "du -sh /mnt/cache/appdata/caddy", "find /mnt/cache/appdata/caddy -type f -newer /etc/hosts",
    "ls /mnt/cache/projects/server", "find /mnt/cache/projects/server -name '*.md'",
    "ls /mnt/user/projects/server", "cat /mnt/cache/appdata/caddy/Caddyfile",
]
# Generic: the host keys and Docker's state are protected trees; nothing
# under /mnt is special.
HOST_ASK_GENERIC = ["cat /etc/ssh/ssh_host_ed25519_key", "ls /etc/ssl/private",
                    "cat /var/lib/docker/containers/x/config.v2.json"]
HOST_READONLY_GENERIC = ["du -sh /mnt/data", "find /mnt -name x", "cat /mnt/user/notes.txt",
                         "cat /boot/config/x.txt"]


@pytest.mark.parametrize("cmd", HOST_ASK_UNRAID)
def test_unraid_profile_asks(cmd, platform):
    v = readonly.classify(cmd, host=True, cwd="/", untrusted=UNTRUSTED_UNRAID)
    assert v.readonly is (platform.name != "unraid" and cmd in _GENERIC_OK_OF_UNRAID), (cmd, v.reason)


@pytest.mark.parametrize("cmd", HOST_READONLY_UNRAID)
def test_unraid_profile_reads(cmd, platform):
    v = readonly.classify(cmd, host=True, cwd="/", untrusted=UNTRUSTED_UNRAID)
    assert v.readonly, (cmd, v.reason)


@pytest.mark.parametrize("cmd", HOST_ASK_GENERIC)
def test_generic_profile_asks(cmd, platform):
    v = readonly.classify(cmd, host=True, cwd="/", untrusted=UNTRUSTED)
    # /etc/ssh now asks on both generic and unraid (#378); other paths are generic-only
    asks_on_unraid = cmd.startswith("cat /etc/ssh")
    assert v.readonly is (platform.name != "generic" and not asks_on_unraid), (cmd, v.reason)


@pytest.mark.parametrize("cmd", HOST_READONLY_GENERIC)
def test_generic_profile_reads(cmd, platform):
    if platform.name != "generic":
        pytest.skip("generic-only case")
    v = readonly.classify(cmd, host=True, cwd="/", untrusted=UNTRUSTED)
    assert v.readonly, (cmd, v.reason)


# Of the Unraid asks, these are plain reads on a generic host (no /mnt walk
# roots, no share views, no keys on /boot); the rest ask everywhere.
_GENERIC_OK_OF_UNRAID = {
    "cat /boot/config/ssh/ssh_host_rsa_key", "ls /boot/config/ssl",
    "cat /mnt/user/projects/server/innocuo.txt", "cat /mnt/disk1/projects/server/x",
    "cd /mnt/user/projects/server && cat x",
    "du -sh /mnt/user", "find /mnt -name x", "grep -r x /mnt/user/", "du -sh /mnt/disk1",
    "rg x /mnt/cache", "du -sh /mnt/user0", "find /mnt/fastpool -name x",
}


def test_strict_profile_has_every_rule(use_platform):
    use_platform("no-such-platform")
    for cmd in HOST_ASK_UNRAID:
        assert not readonly.classify(cmd, host=True, cwd="/", untrusted=UNTRUSTED_UNRAID).readonly, cmd
    for cmd in HOST_ASK_GENERIC:
        assert not readonly.classify(cmd, host=True, cwd="/", untrusted=UNTRUSTED).readonly, cmd
