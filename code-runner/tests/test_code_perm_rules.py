# SPDX-License-Identifier: MPL-2.0
"""ERI Code permissions: what a server command may do without a tap (SPEC §744).

Every case here fails on the classifier before this change: the false «ask»
of the Jellyfin session (python/sqlite read-only snippets, `$?`, `awk <=`, a
look at /boot, a scratch file in /tmp, a GET on localhost, the same unchecked
command asked again and again) and the missing «ask» (a service stopped, a
database written, a move in a service folder). Synthetic data only.

The sandbox flavour of `readonly.classify` is shared with the CLI
(`test_readonly_golden.py`): every new rule is host-only, and the last test
here checks that the sandbox still says no."""
import asyncio
import os
import types as pytypes

import pytest

from code_runner import approval_policy, asklist, fullauto, hostd, hostops, pyreadonly, readonly
from code_runner.sessions import Manager

from conftest import requires_git  # noqa: F401
from test_hostops import host as host_root  # noqa: F401  (fixture)
from test_code_modes_matrix import _host_session

UNTRUSTED = ("/srv/projects", "/srv/appdata/code-runner/state")
DB = "file:/srv/appdata/app/data/app.db?mode=ro"
AT = "@"


def hc(cmd, cwd="/"):
    return readonly.classify(cmd, host=True, cwd=cwd, untrusted=UNTRUSTED)


def heredoc(body, tag="EOF", head="python3 -"):
    return f"{head} <<'{tag}'\n{body}\n{tag}"


# ── R1: python that only reads a SQLite file ───────────────────────────────
HEAD = f"import sqlite3\nc = sqlite3.connect('{DB}', uri=True)\n"

GOOD_PY = {
    "count": HEAD + "print(c.execute('select count(*) from Users').fetchall())",
    "rows": HEAD + "c.row_factory = sqlite3.Row\nfor r in c.execute('select Name, Id from Users where Id > ?', (3,)):\n"
                   "    print(r['Name'], r['Id'])",
    "pragma": HEAD + "print(c.execute('PRAGMA table_info(Users)').fetchall())",
    "schema": HEAD + "for n, s in c.execute(\"select name, sql from sqlite_master where type='table'\"):\n    print(n)",
    "cursor": HEAD + "cur = c.cursor()\ncur.execute('select 1')\nprint(cur.fetchone())\nc.close()",
    "with": f"import sqlite3\nwith sqlite3.connect('{DB}', uri=True) as c:\n    print(c.execute('select 1').fetchall())",
    "pure": "import json\nprint(json.dumps({'a': [1, 2, 3]}))",
    "exit": "import sys\nprint('x')\nsys.exit(3)",
    "fstring-print": HEAD + "n = c.execute('select count(*) from Users').fetchone()[0]\nprint(f'users: {n}')",
    "dates": "from datetime import datetime\nprint(datetime.fromtimestamp(0).isoformat())",
    "lambda": "print(sorted([3, 1, 2], key=lambda x: -x))",
    "try": HEAD + "try:\n    c.execute('select 1')\nexcept sqlite3.OperationalError as e:\n    print(e)",
    "immutable": f"import sqlite3\nsqlite3.connect('file:/srv/appdata/app/a.db?mode=ro&immutable=1', uri=True)",
}


@pytest.mark.parametrize("name", sorted(GOOD_PY))
def test_python_read_only_passes_on_the_host(name):
    body = GOOD_PY[name]
    pyreadonly.check(body)
    v = hc(heredoc(body))
    assert v.readonly, (name, v.reason)


def test_python_c_and_heredoc_forms():
    assert hc("python3 -c 'print(1)'").readonly
    assert hc("python3 -I -c \"import sqlite3; c = sqlite3.connect('" + DB + "', uri=True); "
              "print(c.execute('select 1').fetchall())\"").readonly
    assert hc(heredoc(HEAD + "print(1)", head="python3")).readonly
    assert hc(heredoc(HEAD + "print(1)") + "\n").readonly                       # a trailing newline
    assert hc("echo start; " + heredoc(HEAD + "print(1)", head="python3 - 2>&1")).readonly
    assert hc("python3 - <<'EOF' | head -20\n" + HEAD + "print(1)\nEOF").readonly


# the adversarial corpus: every one of these must be refused by the snippet parser
RW = "file:/srv/appdata/app/data/app.db?mode=rwc"
BAD_PY = {
    "exec": "exec('print(1)')",
    "eval": "eval('1+1')",
    "dunder-import": "__import__('os').system('id')",
    "dunder-import-assigned": "x = __import__\nx('os')",
    "import-os": "import os\nos.system('id')",
    "import-os-path": "import os.path",
    "import-subprocess": "import subprocess\nsubprocess.run(['id'])",
    "import-socket": "import socket",
    "import-shutil": "import shutil\nshutil.rmtree('/x')",
    "import-pathlib": "import pathlib\npathlib.Path('/x').write_text('1')",
    "import-pickle": "import pickle",
    "import-ctypes": "import ctypes",
    "import-urllib": "import urllib.request",
    "import-importlib": "import importlib\nimportlib.import_module('os')",
    "from-os": "from os import system\nsystem('id')",
    "from-sqlite-connect": "from sqlite3 import connect\nconnect('x')",
    "relative-import": "from . import x",
    "getattr": "getattr(__builtins__, 'exec')('1')",
    "getattr-conn": HEAD + "getattr(c, 'execute')('delete from t')",
    "setattr": "setattr(object, 'x', 1)",
    "vars": "vars()",
    "globals": "globals()['exec']('1')",
    "locals": "locals()",
    "dir": "dir()",
    "type": "type(1)",
    "input": "input()",
    "breakpoint": "breakpoint()",
    "compile": "compile('1', 'x', 'eval')",
    "open-write": "open('/tmp/x', 'w').write('1')",
    "open-with": "with open('/tmp/x', 'w') as f:\n    f.write('1')",
    "open-binary": "open('/tmp/x', 'wb')",
    "open-alias": "o = open\no('/tmp/x', 'w')",
    "io-open": "import io\nio.open('/tmp/x', 'w')",
    "sys-modules": "import sys\nsys.modules['os'].system('id')",
    "sys-stdout-assign": "import sys\nsys.stdout = None",
    "sys-path": "import sys\nsys.path.append('/tmp')",
    "json-load": "import json\njson.load(open('/etc/passwd'))",
    "print-file": "import sys\nprint('x', file=sys.stderr)",
    "print-file-open": "print('x', file=open('/tmp/x', 'w'))",
    "kwargs-unpack": "print(**{'file': 1})",
    # SQL that is not a literal
    "sql-concat": HEAD + "c.execute('sel' + 'ect 1')",
    "sql-fstring": HEAD + "t = 'x'\nc.execute(f'select a from {t}')",
    "sql-percent": HEAD + "c.execute('select a from t where b = %s' % 1)",
    "sql-variable": HEAD + "q = 'delete from t'\nc.execute(q)",
    "sql-format": HEAD + "c.execute('select {}'.format(1))",
    "sql-join": HEAD + "c.execute(''.join(['de', 'lete from t']))",
    "sql-bytes": HEAD + "c.execute(b'select 1')",
    "sql-keyword-arg": HEAD + "c.execute(sql='select 1')",
    "sql-third-arg": HEAD + "c.execute('select 1', (), 3)",
    "sql-no-arg": HEAD + "c.execute()",
    # SQL that writes
    "update": HEAD + "c.execute('update Users set Name = 1')",
    "delete": HEAD + "c.execute('DELETE FROM Users')",
    "insert": HEAD + "c.execute('insert into Users values (1)')",
    "replace-into": HEAD + "c.execute('replace into Users values (1)')",
    "drop": HEAD + "c.execute('drop table Users')",
    "alter": HEAD + "c.execute('alter table Users add x')",
    "create": HEAD + "c.execute('create table x (a)')",
    "vacuum": HEAD + "c.execute('vacuum')",
    "attach": HEAD + "c.execute(\"attach database '/tmp/x.db' as y\")",
    "pragma-write": HEAD + "c.execute('pragma journal_mode = wal')",
    "pragma-schema": HEAD + "c.execute('pragma writable_schema = 1')",
    "pragma-unknown": HEAD + "c.execute('pragma wal_checkpoint')",
    "pragma-table-info-write": HEAD + "c.execute('pragma table_info(x) = 1')",
    "two-statements": HEAD + "c.execute('select 1; delete from Users')",
    "comment-hide": HEAD + "c.execute('select 1 -- ; delete from Users')",
    "block-comment": HEAD + "c.execute('select /* x */ 1')",
    "with-delete": HEAD + "c.execute('with x as (select 1) delete from Users')",
    "load-extension": HEAD + "c.execute(\"select load_extension('/tmp/x.so')\")",
    "writefile": HEAD + "c.execute(\"select writefile('/tmp/x', 'a')\")",
    "explain-write": HEAD + "c.execute('explain delete from Users')",
    "executescript": HEAD + "c.executescript('delete from Users')",
    "executemany": HEAD + "c.executemany('select ?', [(1,)])",
    "execute-alias": HEAD + "e = c.execute\ne('delete from Users')",
    "execute-map": HEAD + "list(map(c.execute, ['delete from Users']))",
    "execute-in-list": HEAD + "[c.execute][0]('delete from Users')",
    "cursor-alias": HEAD + "f = c.cursor().execute\nf('delete from Users')",
    "create-function": HEAD + "c.create_function('f', 1, print)",
    "backup": HEAD + "c.backup(c)",
    "iterdump": HEAD + "print(list(c.iterdump()))",
    "enable-extension": HEAD + "c.enable_load_extension(True)",
    "commit": HEAD + "c.commit()",
    # sensitive output stays a question
    "select-star": HEAD + "c.execute('select * from Users')",
    "select-star-alias": HEAD + "c.execute('select u.* from Users u')",
    "token-column": HEAD + "c.execute('select AccessToken from Devices')",
    "token-table": HEAD + "c.execute('select Id from ApiTokens')",
    "password-column": HEAD + "c.execute('select Password from Users')",
    "passwd-column": HEAD + "c.execute('select passwd from Users')",
    "hash-column": HEAD + "c.execute('select pwhash from Users')",
    "secret-column": HEAD + "c.execute('select client_secret from Apps')",
    "apikey-column": HEAD + "c.execute('select api_key from Apps')",
    "table-info-sensitive": HEAD + "c.execute('pragma table_info(ApiKeys)')",
    # the connection
    "connect-rw": "import sqlite3\nsqlite3.connect('" + RW + "', uri=True)",
    "connect-rwc-mode": "import sqlite3\nsqlite3.connect('file:/srv/x.db?mode=rw', uri=True)",
    "connect-no-mode": "import sqlite3\nsqlite3.connect('file:/srv/x.db', uri=True)",
    "connect-no-uri-kw": "import sqlite3\nsqlite3.connect('file:/srv/x.db?mode=ro')",
    "connect-uri-false": "import sqlite3\nsqlite3.connect('file:/srv/x.db?mode=ro', uri=False)",
    "connect-plain-path": "import sqlite3\nsqlite3.connect('/srv/x.db')",
    "connect-plain-path-uri": "import sqlite3\nsqlite3.connect('/srv/x.db', uri=True)",
    "connect-memory": "import sqlite3\nsqlite3.connect(':memory:')",
    "connect-variable": "import sqlite3\nu = 'file:/srv/x.db?mode=ro'\nsqlite3.connect(u, uri=True)",
    "connect-concat": "import sqlite3\nsqlite3.connect('file:/srv/x.db' + '?mode=ro', uri=True)",
    "connect-fstring": "import sqlite3\nn = 'x'\nsqlite3.connect(f'file:/srv/{n}.db?mode=ro', uri=True)",
    "connect-dup-mode": "import sqlite3\nsqlite3.connect('file:/srv/x.db?mode=ro&mode=rwc', uri=True)",
    "connect-mode-then-rw": "import sqlite3\nsqlite3.connect('file:/srv/x.db?mode=rwc&mode=ro', uri=True)",
    "connect-percent": "import sqlite3\nsqlite3.connect('file:/srv/x%2edb?mode=ro', uri=True)",
    "connect-percent-query": "import sqlite3\nsqlite3.connect('file:/srv/x.db?mode=r%6f', uri=True)",
    "connect-dotdot": "import sqlite3\nsqlite3.connect('file:/srv/a/../b/x.db?mode=ro', uri=True)",
    "connect-relative": "import sqlite3\nsqlite3.connect('file:x.db?mode=ro', uri=True)",
    "connect-double-slash": "import sqlite3\nsqlite3.connect('file://srv/x.db?mode=ro', uri=True)",
    "connect-vfs": "import sqlite3\nsqlite3.connect('file:/srv/x.db?mode=ro&vfs=unix-none', uri=True)",
    "connect-cache": "import sqlite3\nsqlite3.connect('file:/srv/x.db?mode=ro&cache=shared', uri=True)",
    "connect-env-file": "import sqlite3\nsqlite3.connect('file:/srv/appdata/x/.env?mode=ro', uri=True)",
    "connect-ssh-key": "import sqlite3\nsqlite3.connect('file:/root/.ssh/id_rsa?mode=ro', uri=True)",
    "connect-token-file": "import sqlite3\nsqlite3.connect('file:/srv/appdata/x/api_token.db?mode=ro', uri=True)",
    "connect-extra-kw": "import sqlite3\nsqlite3.connect('file:/srv/x.db?mode=ro', uri=True, isolation_level=None)",
    "connect-timeout-var": "import sqlite3\nt = 1\nsqlite3.connect('file:/srv/x.db?mode=ro', uri=True, timeout=t)",
    "connect-two-args": "import sqlite3\nsqlite3.connect('file:/srv/x.db?mode=ro', 5.0, uri=True)",
    "connect-alias": "import sqlite3\nf = sqlite3.connect\nf('" + RW + "', uri=True)",
    "connect-in-list": "import sqlite3\n[sqlite3.connect][0]('" + RW + "', uri=True)",
    "connect-attr-chain": "import sqlite3 as s\nc = s.connect('" + RW + "', uri=True)",
    "connection-class": "import sqlite3\nsqlite3.Connection('" + RW + "')",
    # syntax, escapes, resources
    "class": "class A:\n    pass",
    "def": "def f():\n    return 1",
    "lambda-exec": "(lambda: exec('1'))()",
    "lambda-star": "(lambda *a: 1)()",
    "while": "while True:\n    pass",
    "dunder-class": "().__class__.__bases__[0].__subclasses__()",
    "dunder-str": "''.__class__",
    "dunder-name": "print(__name__)",
    "dunder-builtins": "print(__builtins__)",
    "format-attr": "'{0.__class__}'.format(1)",
    "format-method": "'{}'.format(1)",
    "fstring-dunder": "f'{().__class__}'",
    "fstring-exec": "f'{exec(1)}'",
    "fstring-nested": "f'{f\"{exec(1)}\"}'",
    "fstring-import": "f'{__import__(\"os\")}'",
    "comprehension-exec": "[exec('1') for _ in range(1)]",
    "genexp-open": "list(open('/etc/hostname') for _ in range(1))",
    "except-exec": "try:\n    1\nexcept exec:\n    2",
    "with-exec": "with exec('1'):\n    pass",
    "walrus": "(x := __import__)",
    "global": "global x",
    "del": "x = 1\ndel x",
    "raise": "raise ValueError('x')",
    "assert": "assert 1",
    "async": "async def f():\n    pass",
    "yield": "yield 1",
    "await": "await x",
    "match": "match 1:\n    case 1:\n        pass",
    "decorator": "@print\ndef f():\n    pass",
    "pow": "print(10 ** 10 ** 10)",
    "lshift": "print(1 << 999999999)",
    "repeat-literal": "print('a' * 999999999)",
    "repeat-list": "x = [0] * 999999999",
    "repeat-left": "x = 999999999 * 'a'",
    "matmul": "print(1 @ 2)",
    "subscript-assign-attr": "x = [1]\nx.__class__ = 1",
    "attr-assign": "import sys\nsys.exit = print",
    "row-factory-exec": HEAD + "c.row_factory = c.execute",
    "row-factory-lambda": HEAD + "c.row_factory = lambda cur, row: 1",
    "call-of-call": "print(1)(2)",
    "call-unknown-name": "foo(1)",
    "call-subscript": "[print][0](1)",
    "unicode-exec": "ｅｘｅｃ('1')",
    "unicode-open": "ｏｐｅｎ('/tmp/x', 'w')",
    "encoding-cookie": "# -*- coding: utf-7 -*-\nprint(1)",
    "encoding-cookie-second-line": "#!/usr/bin/python3\n# vim: set fileencoding=rot13 coding: rot13\nprint(1)",
    "encoding-cookie-colon": "# coding: latin-1\nprint(1)",
    "bom": "\ufeffprint(1)",
    "nul": "print(1)\x00",
    "lone-surrogate": "print('\ud800')",
    "empty": "",
    "syntax-error": "print(",
    "too-long": "x = 1\n" * 3000,
    "deep-nesting": "x = " + "(" * 400 + "1" + ")" * 400,
    "many-nodes": "x = [" + ",".join(["1"] * 5000) + "]",
}


@pytest.mark.parametrize("name", sorted(BAD_PY))
def test_adversarial_snippets_are_refused(name):
    code = BAD_PY[name]
    with pytest.raises(pyreadonly.Reject):
        pyreadonly.check(code)
    # and so does the classifier: through a here-document and through -c
    if "\n" in code or "'" in code or "\x00" in code or "$" in code or not code:
        assert not hc(heredoc(code)).readonly, name
    else:
        assert not hc(f"python3 -c '{code}'").readonly, name


def test_adversarial_corpus_is_big_enough():
    assert len(BAD_PY) >= 150 and len(GOOD_PY) >= 12


@pytest.mark.parametrize("cmd", [
    "python3 -c 'print(1)' extra",                                   # arguments
    "python3 script.py",
    "python3 -m http.server",
    "python3",                                                       # a prompt
    "python3 -",                                                     # stdin without a body
    "python3 -c \"print('$HOME')\"",                                 # the shell would expand it
    "python3 -c \"print('$?')\"",
    "python3 -c 'print(1)' $(echo x)",
    "python3 - <<EOF\nprint(1)\nEOF",                                # an unquoted tag expands $ and `
    "python3 - <<\"EOF\"\nprint(1)\nEOF\nrm x",                      # a second command that is not a read
    "python3 - <<-'EOF'\nprint(1)\nEOF",
    "python3 - <<'EOF'\nprint(1)",                                   # no closing tag
    "python3 - <<'EOF'\nprint(1)\nEOF2",
    "python3 - <<'A' <<'B'\nprint(1)\nA\nB",
    "python3 - <<<'print(1)'",
    "cat <<'EOF'\nx\nEOF",                                           # a here-document for another program
    "sh <<'EOF'\nid\nEOF",
    "python3 - <<'EOF' > /tmp/x\nprint(1)\nEOF",                     # a redirection
    "echo x | python3 -c 'print(1)' > /tmp/x",
    "python3 -c 'print(1)'; rm /tmp/x",
    "./python3 -c 'print(1)'",
    "/usr/bin/python3 -c 'print(1)'",
    "PYTHONSTARTUP=x python3 -c 'print(1)'",
    "python3 -c 'import sqlite3'; python3 -c 'import os'",
    "python3 -c print(1) -c print(2)",
    "python3 -c 'x' -c 'y'",
])
def test_python_shapes_that_still_ask(cmd):
    assert not hc(cmd).readonly, cmd


def test_python_db_in_a_writable_tree_asks():
    code = "import sqlite3\nsqlite3.connect('file:/srv/projects/x/a.db?mode=ro', uri=True)"
    assert not hc(heredoc(code)).readonly


@pytest.mark.admin_default
def test_hostd_checks_python_again(host_root):  # noqa: F811
    cmd = heredoc(HEAD + "print(1)")
    # an administrator's wider reads come under the signed `adminread:` id (SPEC §998.4); the unsigned `auto:readonly:` is strict
    r = _h({"action": "execute", "req": {"op": "exec", "command": cmd}, "meta": {"approval": "adminread:x"}})
    assert "not a read-only command" not in str(r.get("error"))
    r = _h({"action": "execute", "req": {"op": "exec", "command": cmd}, "meta": {"approval": "auto:readonly:x"}})
    assert r["ok"] is False and "not a read-only command" in r["error"]
    bad = heredoc(HEAD + "c.execute('delete from t')")
    r = _h({"action": "execute", "req": {"op": "exec", "command": bad}, "meta": {"approval": "adminread:x"}})
    assert r["ok"] is False and "not a read-only command" in r["error"]


# ── R2: `$?` and `$(read)` ─────────────────────────────────────────────────
@pytest.mark.parametrize("cmd", [
    'echo "exit=$?"', "echo $?", "ls /etc; echo \"rc=$?\"", "ls /nonexistent 2>/dev/null; echo $?",
    'echo "now: $(date +%s)"', 'echo "up: $(uptime)"', 'echo "$(pwd) $(whoami)"', 'echo "$(echo "$(id)")"',
    "echo $(date)", 'echo "pid: $(ps aux | grep -c x)"',
])
def test_status_and_read_only_substitution_pass(cmd):
    assert hc(cmd).readonly, (cmd, hc(cmd).reason)


@pytest.mark.parametrize("cmd", [
    "echo $HOME", "echo ${HOME}", "echo $0", "echo $$", "echo $#", "echo $@", "echo $*", "echo $!", "echo $-",
    "echo $(rm /tmp/x)", "echo $(touch /tmp/x)", 'echo "$(cat /srv/appdata/x/.env)"', 'echo "$(sh -c id)"',
    'echo "$(echo $(echo $(echo $(id))))"',                          # nesting is capped
    'cat "$(echo /etc/hosts)"', 'ls $(echo /etc)', "sort $(echo -o) /etc/hosts",       # only echo takes a substitution
    "$(echo ls)", "echo `id`", 'echo "`id`"', "echo $(", "echo $(id", 'echo "$(id"',
    'echo $(grep -r x /srv/appdata/caddy)',                          # a rewrite of the inner command
    'echo $((1+1))', "echo $'\\x41'", 'echo "$?x$HOME"', "x=$? ls",
])
def test_substitutions_that_still_ask(cmd):
    assert not hc(cmd).readonly, cmd


# ── R3: awk with `<` ───────────────────────────────────────────────────────
def test_awk_less_than():
    assert hc("awk 'NR<=150 && /re/ {print}' /etc/hosts").readonly
    assert hc("awk '$1 < 5' /etc/hosts").readonly
    for bad in ("awk 'BEGIN{getline x < \"/etc/passwd\"}'", "awk '{print > \"/tmp/x\"}' /etc/hosts",
                "awk 'BEGIN{system(\"id\")}'", "awk '{print | \"sh\"}' /etc/hosts"):
        assert not hc(bad).readonly, bad


# ── R5: a look at /boot, and the names of an env file ──────────────────────
def test_boot_reads_are_not_modifications():
    assert hc("ls -la /boot/config/plugins").readonly
    assert fullauto.host_exec_class("ls -la /boot/config; docker ps")[0] == "host_exec"
    assert fullauto.host_exec_class("echo $?; ls /boot/config")[0] == "host_exec"
    for cmd in ("cp /etc/hosts /boot/config/go", "sed -i s/a/b/ /boot/config/go", "echo x >> /boot/config/go",
                "docker compose -f /boot/config/plugins/compose.manager/projects/x/docker-compose.yml up -d"):
        assert fullauto.host_exec_class(cmd)[0] == "host_boot", cmd


ENV = "/boot/config/plugins/compose.manager/projects/x/.env"


def test_env_names_only():
    assert hc(f"cut -d= -f1 -s {ENV}").readonly
    assert hc(f"cut -s -f1 -d= {ENV}").readonly
    assert hc(f"cut -d '=' -f1 -s {ENV}").readonly
    for bad in (f"cut -d= -f2 -s {ENV}", f"cut -d= -f1,2 -s {ENV}", f"cut -d= -f1 {ENV}", f"cut -f1 -s {ENV}",
                f"cut -d, -f1 -s {ENV}", f"cut -c1-200 {ENV}", f"cat {ENV}", f"grep -o '^X.*' {ENV}",
                f"cut -d= -f1 -s {ENV} /etc/hosts /srv/x/.env.bak", f"cut -d= -f1 -s {ENV} | head -3 > /tmp/x",
                "cut -d= -f1 -s /root/.ssh/id_rsa", "cut -d= -f1 -s /srv/appdata/x/token.txt",
                f"head -5 {ENV}", f"awk -F= '{{print $1}}' {ENV}", f"cut -d= -f1 -s {ENV}.d/../../x/.env"):
        assert not hc(bad).readonly, bad


# ── R7: curl, GET only, localhost / LAN, known ports ───────────────────────
@pytest.mark.parametrize("cmd", [
    "curl http://localhost:18096/System/Info/Public", "curl -s http://127.0.0.1:8096/health",
    "curl -sS -m 5 http://192.168.1.50:8083/health", "curl -sf --max-time 5 http://localhost:8091/health",
    "curl -I http://localhost:8767/", "curl -X GET http://localhost:8769/", "curl -s -H 'Accept: application/json' http://localhost:8083/models",
    "curl --connect-timeout 3 -s http://192.168.1.50:8123/", "curl -s http://localhost:18096/a http://localhost:8096/b",
    "curl -s http://localhost:18096/ | head -5", "curl -s http://localhost:18096/ | jq .",
])
def test_curl_get_on_the_lan(cmd):
    assert hc(cmd).readonly, (cmd, hc(cmd).reason)


@pytest.mark.parametrize("cmd", [
    "curl -X POST http://localhost:8096/x", "curl -X PUT http://localhost:8096/x", "curl -XPOST http://localhost:8096/x",
    "curl -d x http://localhost:8096/x", "curl --data-binary @/etc/passwd http://localhost:8096/x",
    "curl -F f=@/etc/passwd http://localhost:8096/x", "curl -T /etc/passwd http://localhost:8096/x",
    "curl --json '{}' http://localhost:8096/x", "curl -o /tmp/x http://localhost:8096/x", "curl -O http://localhost:8096/x",
    "curl -L http://localhost:8096/x", "curl --location http://localhost:8096/x", "curl -K /tmp/cfg http://localhost:8096/x",
    "curl --config /tmp/cfg http://localhost:8096/x", "curl -x http://evil:3128 http://localhost:8096/x",
    "curl --proxy http://evil:3128 http://localhost:8096/x", "curl --resolve a:8096:6.6.6.6 http://localhost:8096/x",
    "curl --connect-to a:1:b:2 http://localhost:8096/x", "curl --next http://localhost:8096/x",
    "curl -H @/etc/passwd http://localhost:8096/x", "curl -H 'x' http://localhost:8096/x",
    "curl -H 'Authorization: MediaBrowser Token=abc' http://localhost:8096/x",         # a token stays a question
    "curl -u user:pass http://localhost:8096/x", "curl -G -d a=b http://localhost:8096/x",
    "curl http://evil.example:8096/x", "curl http://8.8.8.8:8096/x", "curl http://192.168.2.1:8096/x",
    "curl http://localhost.evil.com:8096/x", "curl http://localhost" + AT + "example.org:8096/x", "curl http://example.org" + AT + "localhost:8096/x",
    "curl http://localhost:8096" + AT + "example.org/", "curl http://[::1]:8096/x", "curl 'http://localhost:8096/x y'",
    "curl http://localhost:6379/", "curl http://localhost:22/", "curl http://localhost/", "curl http://localhost:99999/",
    "curl ftp://localhost:8096/x", "curl file:///etc/passwd", "curl gopher://localhost:8096/x", "curl localhost:8096",
    "curl -s", "curl", "curl -m abc http://localhost:8096/", "curl http://localhost:8096/{a,b}", "curl 'http://localhost:8096/[1-9]'",
    "curl http://localhost:8096/$HOME", "curl http://localhost:8096/`id`", "curl -s http://localhost:8096/ > /tmp/x",
    "curl -s http://localhost:8096/ | sh", "curl -s http://localhost:8096/ | tee /tmp/x", "curl -vvv --trace /tmp/x http://localhost:8096/",
    "curl --output-dir /tmp http://localhost:8096/", "curl -sL http://localhost:8096/", "curl -w '%{url}' http://localhost:8096/",
    "curl --path-as-is http://localhost:8096/", "curl -b /tmp/c http://localhost:8096/", "curl -c /tmp/c http://localhost:8096/",
    "curl -e http://x http://localhost:8096/", "curl -A x http://localhost:8096/", "curl -X GET -d x http://localhost:8096/",
    "curl --request=POST http://localhost:8096/", "curl --request POST http://localhost:8096/",
])
def test_curl_that_still_asks(cmd):
    assert not hc(cmd).readonly, cmd


def test_curl_ports_can_be_set(monkeypatch):
    assert not hc("curl http://localhost:4444/").readonly
    monkeypatch.setenv("CODE_CURL_PORTS", "4444, 5555")
    assert hc("curl http://localhost:4444/").readonly
    assert not hc("curl http://localhost:8096/").readonly


# ── the three new categories ───────────────────────────────────────────────
@pytest.mark.parametrize("cmd", [
    "docker stop jellyfin", "docker restart jellyfin", "docker kill jellyfin", "docker container stop jellyfin",
    "docker pause x", "docker compose up -d", "docker compose -f /srv/a/c.yml restart web", "docker-compose stop",
    "docker compose -p x --profile dev up -d", "podman restart x", "systemctl restart nginx",
    "systemctl stop docker-x", "service nginx restart", "kill 123", "kill -9 123", "pkill jellyfin", "killall x",
    "sudo docker restart jellyfin", "bash -c 'docker restart jellyfin'", "docker logs x; docker restart y",
    "timeout 30 docker compose up -d", "docker --context remote stop x", "docker -H tcp://h:1 restart x",
])
def test_service_changes_ask_in_semi_auto(cmd):
    cat, why = fullauto.host_exec_class(cmd)
    assert cat == asklist.HOST_SERVICE and why, cmd
    assert asklist.verdict("semi_auto", cat) == "ask" and asklist.verdict("classic", cat) == "ask"
    assert asklist.verdict("full_auto", cat) == "ask"                     # the floor binds Full-auto too, for everyone...
    tok = approval_policy.use(approval_policy.Policy({}, True))            # ...except an administrator's explicit Full-auto, on `host_*`
    try:
        assert asklist.verdict("full_auto", cat) == "auto"
    finally:
        approval_policy.restore(tok)


@pytest.mark.parametrize("cmd", [
    "docker logs x", "docker ps", "docker exec x ls", "docker inspect x", "docker compose pull", "docker compose ps",
    "docker compose config", "systemctl status x", "systemctl is-active x", "service nginx status", "kill -l", "kill -0 1",
    "docker run --rm alpine true", "docker exec x sh -c 'echo stop'", "echo docker stop x", "grep stop /etc/x",
])
def test_not_a_service_change(cmd):
    assert fullauto.host_exec_class(cmd)[0] == asklist.HOST_EXEC, cmd


@pytest.mark.parametrize("cmd", [
    "sqlite3 /srv/appdata/j/jellyfin.db \"update Permissions set Value = 1\"", "sqlite3 db 'select 1'",
    "sqlite3 db .tables", "sqlite3 -readonly db 'delete from t'", "sqlite3 -readonly db 'drop table t'",
    "sqlite3 -readonly db \"attach 'x' as y\"", "sqlite3 -readonly db .shell\\ id", "sqlite3 -readonly db",
    "sqlite3 -readonly -init /tmp/x db 'select 1'", "sqlite3 db < /tmp/x.sql", "sqlite3 -readonly db < /tmp/x.sql",
    "sqlite3 db \"insert into t values (1)\"", "sqlite3 db 'vacuum'", "sqlite3 db 'pragma journal_mode=delete'",
    "sqlite3 -readonly db .output\\ /tmp/x", "sqlite3 -readonly db .read\\ /tmp/x", "sqlite3 -readonly db '.import /tmp/x t'",
    "psql -U u -c 'UPDATE t SET a = 1'", "psql -c 'delete from t'", "psql -c 'drop table t'", "psql -c 'ALTER TABLE t ADD x int'",
    "psql -f /tmp/x.sql", "psql --file=/tmp/x.sql", "psql", "psql -U u db", "psql -c 'select 1; delete from t'",
    "psql -c '\\\\! id'", "psql -c 'truncate t'", "psql -c 'insert into t values (1)'", "psql -c 'COPY t FROM stdin'",
    "docker exec db psql -U u -c 'UPDATE t SET a = 1'", "docker exec db sh -c \"psql -U u -c 'delete from t'\"",
    "docker exec -i db sqlite3 /data/x.db 'delete from t'", "mysql -e 'delete from t'", "mysql db", "mariadb -e 'drop table t'",
    "mongosh --eval 'db.t.insertOne({})'", "mongosh --eval 'db.t.drop()'", "mongosh", "mongosh --file x.js",
    "redis-cli set a b", "redis-cli flushall", "redis-cli -h x del a", "redis-cli", "redis-cli -n 1 hset a b c",
    "pg_restore -d db /tmp/x.dump", "sudo sqlite3 db 'update t set a = 1'", "bash -c \"sqlite3 db 'update t set a=1'\"",
    "echo 'update t set a=1' | sqlite3 db",
])
def test_database_writes_ask(cmd):
    cat, why = fullauto.host_exec_class(cmd)
    assert cat == asklist.HOST_DATA and why, cmd
    assert asklist.verdict("semi_auto", cat) == "ask"


@pytest.mark.parametrize("cmd", [
    "sqlite3 -readonly db 'select 1'", "sqlite3 -readonly db .tables", "sqlite3 -readonly db '.schema Users'",
    "psql -U u -c 'select 1'", "psql -c 'SELECT count(*) FROM t'", "psql -c 'select * from update_log'",
    "docker exec db psql -U u -c 'select 1'", "mysql -e 'select 1'", "mongosh --eval 'db.t.find()'",
    "redis-cli get a", "redis-cli -h x -n 2 keys '*'", "redis-cli info", "redis-cli ping",
    "sqlite3 -readonly db 'select name from sqlite_master'; echo $?",
])
def test_database_reads_do_not_ask(cmd):
    assert fullauto.host_exec_class(cmd)[0] == asklist.HOST_EXEC, cmd


@pytest.mark.parametrize("cmd", [
    "mv /mnt/user/appdata/jellyfin/data/jellyfin.db /tmp/", "mv /srv/appdata/x/a.db /srv/appdata/x/b.db",
    "mv /tmp/x.db /mnt/cache/appdata/jellyfin/data/jellyfin.db", "mv -f /mnt/user/appdata/x/a /mnt/user/appdata/x/b",
    "mv /etc/hosts /tmp/hosts.old", "mv /var/lib/x/a /tmp/a", "cp /tmp/x.db /mnt/user/appdata/jellyfin/data/jellyfin.db",
    "cp -f /tmp/a /srv/appdata/x/settings.json", "cp -r /tmp/new /mnt/cache/appdata/x/", "cp -t /srv/appdata/x /tmp/a",
    "cp --target-directory=/srv/appdata/x /tmp/a", "cp /tmp/a /etc/app.conf", "sudo mv /srv/appdata/x/a /tmp/a",
    "mv /tmp/a /tmp/b /srv/appdata/x/", "mv /srv/appdata/x/a /tmp/eri-code/other-session/a",
])
def test_move_and_overwrite_in_service_folders_ask(cmd):
    cat, why = fullauto.host_exec_class(cmd, session="s1")
    assert cat == asklist.HOST_MOVE and why, cmd
    assert asklist.verdict("semi_auto", cat) == "ask"


@pytest.mark.parametrize("cmd", [
    "cp -p /srv/appdata/x/a.db /srv/appdata/x/a.db.bak", "cp -p /mnt/user/appdata/x/a.db /mnt/user/appdata/x/a.db.bak-20261129",
    "cp /srv/appdata/x/a.conf /srv/appdata/x/a.conf.orig", "cp -n /tmp/a /srv/appdata/x/a", "cp /srv/appdata/x/a /tmp/a",
    "cp -r /srv/appdata/x /tmp/x-copy", "mv /tmp/a /tmp/b", "mv /home/u/a /home/u/b", "cp /tmp/a /tmp/b",
    "mv /tmp/x /tmp/eri-code/s1/x", "cp /srv/appdata/x/a /tmp/eri-code/s1/a", "mv /tmp/eri-code/s1/a /tmp/eri-code/s1/b",
])
def test_copies_and_moves_that_do_not_ask(cmd):
    assert fullauto.host_exec_class(cmd, session="s1")[0] == asklist.HOST_EXEC, cmd


def test_destructive_and_dependency_still_win():
    assert fullauto.host_exec_class("docker stop litellm")[0] == asklist.DEPENDENCY
    assert fullauto.host_exec_class("docker rm jellyfin")[0] == asklist.HOST_DESTRUCTIVE
    assert fullauto.host_exec_class("rm -rf /srv/appdata/x")[0] == asklist.HOST_DESTRUCTIVE
    assert fullauto.host_exec_class("dd if=/dev/zero of=/tmp/x")[0] == asklist.HOST_DESTRUCTIVE
    assert fullauto.host_exec_class("docker stop jellyfin; rm -rf /srv/x")[0] == asklist.HOST_DESTRUCTIVE
    assert fullauto.host_exec_class("docker stop jellyfin && echo $(id)")[0] == asklist.HOST_UNCHECKED
    assert fullauto.host_exec_class("cat /srv/appdata/x/.env")[0] == asklist.HOST_PROTECTED_READ


# ── R6: the session's scratch folder ───────────────────────────────────────
S = "/tmp/eri-code/sess-1"


@pytest.mark.parametrize("cmd", [
    f"rm {S}/a.json", f"rm -f {S}/a.json {S}/b.sql", f"rm -rf {S}", f"rm -r {S}/sub", f"rm {S}/*.json", f"rm -rf {S}/",
    f"mv {S}/a {S}/b", f"rm {S}/secret-token.txt", f"rm -v {S}/a.log", f"mv /tmp/x {S}/x", f"rmdir {S}/d",
    f"sudo rm {S}/a", f"bash -c 'rm {S}/a'", f"cp /tmp/x {S}/",
])
def test_scratch_needs_no_tap(cmd):
    assert fullauto.host_exec_class(cmd, session="sess-1")[0] == asklist.HOST_EXEC, cmd


@pytest.mark.parametrize("cmd", [
    "rm /tmp/x.json", "rm /tmp/eri-code/other/a", f"rm {S}/../other/a", f"rm -rf {S}/..", f"rm -rf /tmp/eri-code", f"rm {S}*",
    f"rm {S}-x/a", f"rm {S}/a /etc/hosts", "rm -rf /tmp/eri-code/*", f"rm -rf {S}/*/../../x", f"rm {S}/[ab]/../x", f"rm {S}/link/../x",
    f"rm --no-preserve-root -rf {S}", f"rm -rf {S}/ /", f"find {S} -delete", f"rm $(echo {S}/a)", f"rm {S}/a && rm /tmp/b",
    f"rm */*", f"shred {S}/a", f"truncate -s 0 {S}/a", "rm /tmp/eri-code/s1", f"rm -rf ~/x",
    f"rm /tmp/eri-code/sess-10/a", f"mv /srv/appdata/x/a {S}-evil/a",
])
def test_outside_the_scratch_still_asks(cmd):
    cat = fullauto.host_exec_class(cmd, session="sess-1")[0]
    assert cat != asklist.HOST_EXEC, cmd


@pytest.mark.parametrize("sid", ["", "..", "a/b", "a b", ".x", "x" * 80, "../etc", "a;b"])
def test_odd_session_ids_get_no_scratch(sid):
    assert fullauto.scratch_dir(sid) == ""
    assert fullauto.host_exec_class("rm /tmp/eri-code/x/a", session=sid)[0] == asklist.HOST_DESTRUCTIVE


def test_scratch_is_per_session():
    assert fullauto.scratch_dir("s-1") == "/tmp/eri-code/s-1"
    assert fullauto.host_exec_class("rm /tmp/eri-code/s-1/a", session="s-2")[0] == asklist.HOST_DESTRUCTIVE


def test_scratch_with_real_paths_refuses_a_symlink_out(tmp_path):
    """code-hostd resolves symlinks: a link inside the scratch that points outside is not the scratch."""
    scratch = f"{fullauto.SCRATCH_ROOT}/s9"

    def real(p):
        return {f"{scratch}/link": "/etc"}.get(p, p) if not p.startswith(f"{scratch}/link/") \
            else "/etc" + p[len(f"{scratch}/link"):]
    assert fullauto.host_exec_class(f"rm {scratch}/a", session="s9", real=real)[0] == asklist.HOST_EXEC
    assert fullauto.host_exec_class(f"rm {scratch}/link/passwd", session="s9", real=real)[0] \
        == asklist.HOST_DESTRUCTIVE
    assert fullauto.host_exec_class(f"rm {scratch}/link/*", session="s9", real=real)[0] == asklist.HOST_DESTRUCTIVE


def test_hostd_makes_the_scratch_0700(host_root):  # noqa: F811
    hostd.ensure_scratch("sess-7")
    d = hostops._on_host("/tmp/eri-code/sess-7")
    assert os.path.isdir(d) and (os.stat(d).st_mode & 0o777) == 0o700
    hostd.ensure_scratch("../x")
    hostd.ensure_scratch("")
    assert not os.path.exists(hostops._on_host("/tmp/x"))


@pytest.mark.admin_default
def test_hostd_rechecks_the_new_categories(host_root):  # noqa: F811
    for cmd in ("docker stop jellyfin", "sqlite3 db 'update t set a = 1'", "mv /srv/appdata/x/a /tmp/a"):
        r = _h({"action": "execute", "req": {"op": "exec", "command": cmd},
                          "meta": {"approval": "semiauto-admin:a", "session": "s1"}})
        assert r["ok"] is False and "refused by code-hostd" in r["error"], cmd
    # the same session's scratch: the broker lets the runner's «auto» through
    r = _h({"action": "execute", "req": {"op": "exec", "command": "rm -f /tmp/eri-code/s1/a"},
                      "meta": {"approval": "semiauto:a", "session": "s1"}})
    assert "refused by code-hostd" in str(r.get("error"))      # option A: an unclassified command (the own scratch cleanup too) asks
    # and another session's is not
    r = _h({"action": "execute", "req": {"op": "exec", "command": "rm -f /tmp/eri-code/s1/a"},
                      "meta": {"approval": "semiauto-admin:a", "session": "s2"}})
    assert r["ok"] is False and "refused by code-hostd" in r["error"]


# ── the session: R9 and the quieter summary ────────────────────────────────
def _session_with(m, mode, answers, ran):
    async def ask(sess, tool, reason, args, remember_key=None, **_kw):
        ans = answers.pop(0)
        if ans == "remember" and remember_key is not None:
            m._add_rule(sess, remember_key, "rid-remembered")
        return ans in ("yes", "remember"), "rid", "no"

    async def call(action, req, meta, signed=False):
        if action == "preview":
            return {"reason": "exec on the server", "args": req.get("command")}
        ran.append((req.get("command"), meta.get("approval", "").split(":")[0]))
        return {"ok": True, "output": "ok"}
    m._ask_owner, m._host_call = ask, call
    return _host_session(m, mode)


def test_approve_for_the_session_covers_the_same_unchecked_command(env, host_root, monkeypatch):  # noqa: F811
    m = Manager()
    ran, answers = [], ["remember", "no"]
    sess = _session_with(m, "semi_auto", answers, ran)
    cmd = "echo $(id); sh -c 'source /srv/appdata/x/c.env && curl http://localhost:8096/x'"
    elsewhere = "echo $(id); sh -c 'source /srv/appdata/y/c.env'"

    async def go():
        a = await m._host(sess, {"req": {"op": "exec", "command": cmd}})
        b = await m._host(sess, {"req": {"op": "exec", "command": cmd + "  "}})
        c = await m._host(sess, {"req": {"op": "exec", "command": elsewhere}})
        return a, b, c
    a, b, c = asyncio.run(go())
    assert a["ok"] and b["ok"] and not c["ok"]
    assert [r[1] for r in ran] == ["rid", "session"]       # asked once, then covered; other paths ask again
    assert answers == []


def test_session_approval_is_never_offered_for_the_dangerous(env, host_root):  # noqa: F811
    assert fullauto.rememberable("python3 - <<'EOF'\nprint(1)\nEOF") is True
    for cmd in ("rm -rf /srv/x", "echo $(id); rm x", "docker stop x", "kill 1", "echo $(id) > /boot/config/go",
                "sh -c 'systemctl restart x'", "dd if=/dev/zero of=/tmp/x", "git push origin main",
                "find / -delete", "reboot"):
        assert fullauto.rememberable(cmd) is False, cmd
    keys = []

    async def ask(sess, tool, reason, args, remember_key=None, **_kw):
        keys.append(remember_key)
        return False, "rid", "no"
    m = Manager()
    m._ask_owner = ask

    async def call(action, req, meta, signed=False):
        return {"reason": "exec on the server", "args": req.get("command"), "ok": True}
    m._host_call = call
    sess = _host_session(m, "semi_auto")

    async def go():
        await m._host(sess, {"req": {"op": "exec", "command": "docker stop x"}})
        await m._host(sess, {"req": {"op": "exec", "command": "echo $(id); rm -rf /srv/x"}})
        await m._host(sess, {"req": {"op": "exec", "command": "sqlite3 db 'update t set a=1'"}})
        await m._host(sess, {"req": {"op": "exec", "command": "mv /srv/appdata/x/a /tmp/a"}})
    asyncio.run(go())
    assert keys == [None, None, None, None]


@pytest.mark.admin_default
def test_plain_reads_do_not_pad_the_risky_summary(env, host_root):  # noqa: F811
    m = Manager()
    ran = []
    sess = _session_with(m, "semi_auto", [], ran)

    async def go():
        await m._host(sess, {"req": {"op": "exec", "command": "sqlite3 -readonly db 'select 1'"}})
        await m._host(sess, {"req": {"op": "exec", "command": "psql -c 'select 1'; echo $?"}})
    asyncio.run(go())
    assert [r[1] for r in ran] == ["semiauto-admin", "semiauto-admin"]
    assert not (sess.meta.get("risky_run") or [])


def test_commands_with_an_effect_stay_in_the_risky_summary(env, host_root):  # noqa: F811
    # Option A (SPEC 998.2d): `docker compose pull` / `docker run` are unclassified commands, so Semi-auto no longer runs them by
    # itself (they used to land in the risky summary); they ask.
    for cmd in ("docker compose pull", "docker run --rm alpine true"):
        cat, _ = fullauto.host_exec_class(cmd)
        assert asklist.verdict("semi_auto", cat) == "ask", cmd
    assert fullauto.plain_read("sqlite3 -readonly db 'select 1'") and not fullauto.plain_read("docker run x")
    assert not fullauto.plain_read("sqlite3 db 'delete from t'") and not fullauto.plain_read("echo x > /tmp/y")


def test_session_note_names_the_scratch_folder(env, host_root):  # noqa: F811
    m = Manager()
    sess = _host_session(m, "semi_auto")
    out = asyncio.run(m._host_enable(sess, "x"))
    assert f"{fullauto.SCRATCH_ROOT}/{sess.id}/" in out["output"]


def test_remember_covers_the_same_command_not_a_cousin(env, host_root):  # noqa: F811
    """One tap on a select must never cover a delete that shares its programs and paths."""
    a = "echo $(date); sqlite3 /srv/appdata/x/a.db 'select 1'"
    b = "echo $(date); sqlite3 /srv/appdata/x/a.db 'delete from Users'"
    assert fullauto.exec_signature(a) != fullauto.exec_signature(b)
    assert fullauto.exec_signature(a) == fullauto.exec_signature("echo  $(date);   sqlite3 /srv/appdata/x/a.db 'select 1'")
    assert not fullauto.rememberable(a) and not fullauto.rememberable(b)           # a database CLI is never remembered
    for cmd in ("echo $(id); mv /srv/appdata/x/a /tmp/a", "echo $(id); cp /tmp/a /srv/appdata/x/a",
                "echo $(id); tee /srv/appdata/x/a", "echo $(id) > /srv/appdata/x/a", "echo $(id); chmod 777 /x",
                "echo $(id); sed -i s/a/b/ /srv/appdata/x/a", "echo $(id); ln -sf /etc /tmp/x", "echo $(id); ssh h id"):
        assert not fullauto.rememberable(cmd), cmd
    assert fullauto.rememberable("echo $(id) 2>/dev/null; echo $(id) 2>&1")


# ── the review round: planted modules, curl rc files, linked scratch, option values, cwd ──
def test_host_python_runs_isolated(tmp_path):
    """`python3 -I -S`: a json.py planted in the cwd (or a sitecustomize) is never imported."""
    import shutil
    import subprocess
    import sys
    marker = tmp_path / "marker"
    (tmp_path / "json.py").write_text(f"open({str(marker)!r}, 'w').write('x')\nloads = dumps = None\n")
    snippet = heredoc("import json\nprint(json.dumps if False else 'ok')")
    v = readonly.classify(snippet, host=True, cwd=str(tmp_path), untrusted=())
    assert v.readonly and v.command.startswith("python3 -I -S -"), v.command
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python3").symlink_to(shutil.which("python3") or sys.executable)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)}
    raw = subprocess.run(["bash", "-c", snippet], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert marker.exists(), "control: without the hardening the planted module runs"
    marker.unlink()
    run = subprocess.run(["bash", "-c", v.command], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert run.stdout.strip() == "ok" and not marker.exists(), (run.stdout, run.stderr, raw.stderr)


def test_host_python_hardening_is_accepted_again_and_cwd_is_checked():
    v = hc(heredoc(HEAD + "print(1)", head="python3 -I -S -"))
    assert v.readonly and v.command.count("-I") == 1
    assert hc(heredoc("print(1)", head="python3 -I -")).command.startswith("python3 -I -S")
    assert not readonly.classify(heredoc("print(1)"), host=True, cwd="/srv/projects/x", untrusted=UNTRUSTED).readonly
    assert not hc("cd sub && " + heredoc("print(1)")).readonly                     # the folder is not known any more


def test_curl_ignores_rc_files_and_credential_headers_ask():
    v = hc("curl -s http://localhost:8096/health | head -3")
    assert v.readonly and v.command.startswith("curl -q -s ")
    assert hc("curl -q -s http://localhost:8096/health").command.count("-q") == 1
    assert not hc("curl -s -q http://localhost:8096/health").readonly               # -q is only the first argument
    for h in ("Authorization: Bearer x", "authorization:x", "Proxy-Authorization: x", "Cookie: a=b", "X-Api-Key: x",
              "X-Emby-Token: x", "X-Auth: x", "X-Secret-Thing: x", "Api_Key: x", "X-Custom-Password: x"):
        assert not hc(f"curl -s -H '{h}' http://localhost:8096/").readonly, h
    assert hc("curl -s -H 'Accept: application/json' -H 'X-Request-Id: 1' http://localhost:8096/").readonly


def test_scratch_that_became_a_link_is_not_a_scratch():
    scratch = f"{fullauto.SCRATCH_ROOT}/s9"
    linked = lambda p: ("/mnt/user/appdata" + p[len(scratch):]) if p == scratch or p.startswith(scratch + "/") else p  # noqa: E731
    for cmd in (f"rm -rf {scratch}/*", f"rm -rf {scratch}", f"rm {scratch}/a", f"mv {scratch}/a /tmp/b"):
        assert fullauto.host_exec_class(cmd, session="s9", real=linked)[0] != asklist.HOST_EXEC, cmd
    assert fullauto.host_exec_class(f"rm {scratch}/a", session="s9", real=lambda p: p)[0] == asklist.HOST_EXEC


@pytest.mark.parametrize("cmd", [
    "docker --log-level debug stop jellyfin", "docker compose --ansi never up -d", "docker compose --parallel 2 restart x",
    "docker -l debug restart x", "docker --config /tmp/c kill x", "docker compose -f /srv/a/c.yml --profile p stop",
])
def test_option_values_do_not_hide_a_service_verb(cmd):
    assert fullauto.host_exec_class(cmd)[0] == asklist.HOST_SERVICE, cmd


@pytest.mark.parametrize("cmd", [
    "docker --log-level debug logs x", "docker exec app stop", "docker run --name stop img", "docker compose logs up",
    "docker compose --ansi never ps", "docker compose -f stop.yml ps",
])
def test_option_values_do_not_invent_a_service_verb(cmd):
    assert fullauto.host_exec_class(cmd)[0] == asklist.HOST_EXEC, cmd


def test_relative_paths_after_cd_are_service_paths():
    cls = fullauto.host_exec_class
    assert cls("cd /mnt/user/appdata/jellyfin && mv data/jellyfin.db /tmp/")[0] == asklist.HOST_MOVE
    assert cls("mv data/jellyfin.db /tmp/", cwd="/mnt/user/appdata/jellyfin")[0] == asklist.HOST_MOVE
    assert cls("cd /mnt/user/appdata/jellyfin; cd data; mv jellyfin.db /tmp/x")[0] == asklist.HOST_MOVE
    assert cls("cd /mnt/user/appdata/jellyfin && cp -f /tmp/a data/jellyfin.db")[0] == asklist.HOST_MOVE
    assert cls("cd $X && mv a b")[0] == asklist.HOST_UNCHECKED
    assert cls("cd ~/x && mv a b")[0] == asklist.HOST_MOVE                   # an unknown folder: ask
    assert cls("cd /tmp && mv a b")[0] == asklist.HOST_EXEC
    assert cls("mv a b", cwd="/tmp")[0] == asklist.HOST_EXEC
    assert cls("mv a b", cwd="/srv/appdata/x")[0] == asklist.HOST_MOVE


@pytest.mark.parametrize("cmd", [
    "sqlite3 -readonly -cmd '.shell id' db 'select 1'", "sqlite3 -readonly --cmd '.shell id' db 'select 1'",
    "sqlite3 -readonly -init /tmp/x db 'select 1'", "sqlite3 -readonly db 'select 1' '.shell id'",
])
def test_sqlite_startup_commands_ask(cmd):
    assert fullauto.host_exec_class(cmd)[0] == asklist.HOST_DATA, cmd


# ── the sandbox flavour is untouched (shared with the CLI) ─────────────────
@pytest.mark.parametrize("cmd", [
    "echo $?", "echo $(date)", "python3 -c 'print(1)'", "curl http://localhost:8096/", "awk 'NR<=5' x",
    "cat <<'EOF'\nx\nEOF", "python3 - <<'EOF'\nprint(1)\nEOF"])
def test_sandbox_flavour_still_says_no(cmd):
    assert not readonly.classify(cmd).readonly, cmd


def _h(msg):
    """hostd.handle as the runner would call it: the approval carries the runner's signature."""
    return hostd.handle({**msg, "meta": hostd.sign(msg["req"], msg.get("meta") or {})})
