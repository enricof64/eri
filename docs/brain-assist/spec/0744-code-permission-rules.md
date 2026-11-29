## 744. ERI Code: what a server command may do without a tap (2026-11-29, branch `feat/code-perm-rules`)

The Jellyfin session of 2026-11-29 asked 34 times, about 70% for pure reads, while a stop of a service and a write to its
database ran with no tap at all: the classifier looked at the syntax it could not parse, not at the effect. This section
fixes both directions. Decided with the owner; the rules below are all **host-only** (`readonly.classify(host=True)`,
`fullauto.host_exec_class`): the sandbox flavour of `readonly` is shared with the `eri` CLI (ADR 0004/0006, golden
`readonly_golden.jsonl`) and is unchanged. Not done on purpose: Full-auto still asks only for exfiltration (§25.22), `sqlite3`/`psql`
CLIs are not made «read-only» for the auto path (R4 of the analysis), Android has no label for the three new categories yet
(the card shows the category id).

### 744.1 Without a tap (Semi-auto and Classic's «read-only» path)

- **R1** `python3 - <<'TAG'` (quoted tag) and `python3 [-I] -c CODE`, only if `pyreadonly` accepts the snippet: an **allowlist**
  over the `ast` (no `def`/`class`/`while`, no `open`/`exec`/`eval`/`getattr`/`__import__`, no name or attribute starting with `_`,
  modules sqlite3/json/re/datetime/collections/itertools/statistics/math/sys only, `connect` and `execute` only when directly
  called). `sqlite3.connect` takes a **literal** `file:/abs/path?mode=ro` URI with `uri=True` (no `%`, `..`, repeated parameter, path
  on the secrets denylist); `execute` takes a **literal** single SELECT/WITH or an introspection PRAGMA, never `SELECT *` or an
  identifier like token/password/hash/secret/key (those stay a question). A source-encoding cookie is refused (the server's python would
  read other text than the one checked). The command is rewritten to `python3 -I -S …` (no cwd, user site, `.pth` or
  `sitecustomize` in `sys.path`: a module planted by the sandbox next to the command is never imported) and a cwd the sandbox can
  write is refused. Narrower than the first proposal on purpose: no `os.path`, `pathlib`, `csv` (attributes are allowlisted by name,
  so they would admit `os.replace`, `Path.write_text`).
- **R2** `$?`; `$(…)` only as an argument of `echo`, with a body that is itself read-only and unchanged by the classifier (depth 2).
- **R3** `awk` with `<` (`getline`, `>`, `|`, `system` still ask).
- **R5** a read of `/boot` is not a «modification of /boot» (only a command that is not read-only on it is); `cut -d= -f1 -s FILE.env`
  prints only the names of the variables.
- **R6** the session's scratch folder `/tmp/eri-code/<session id>/` (root, 0700, made by code-hostd): `rm` and `mv` of files inside need
  no tap (`..` is refused; code-hostd resolves symlinks and gives no exemption at all if the folder itself became a link).
  `enable_host_tools` tells the agent the exact path.
- **R7** `curl` GET/HEAD to localhost, `127.0.0.0/8` or `192.168.1.0/24` on a known port (`CODE_CURL_PORTS` overrides the default list);
  no body, file, redirect following, proxy; the command is rewritten to `curl -q …` (no `~/.curlrc`); a header that carries a
  credential (Authorization, Cookie, `*token*`, `*key*`, …) asks.
- **R9** «approva per questa sessione» is offered for HOST_UNCHECKED and HOST_EXEC commands: the rule is the whole command (hash,
  whitespace aside), so only a repeat is covered; never for a command with `rm`, `dd`, `kill`, `docker`, `systemctl`, `mv`/`cp`/`tee`/`ln`/`chmod`,
  a database CLI, `ssh`/`wget`, a redirection to a file, `git push`, `/boot`.
- The end-of-run summary no longer lists server commands that ran by themselves and only read (`fullauto.plain_read`: read-only
  commands, `sqlite3 -readonly`, `psql -c select`…); `sed -i`, `docker run`, scripts stay listed.

### 744.2 Always a tap in Semi-auto (three new categories)

`host_service` (docker stop/restart/kill/pause/up/create, systemctl stop/restart/…, `service`, `kill`/`pkill`), `host_data` (`sqlite3`
without `-readonly` or with DML/dot-commands, `psql`/`mysql`/`mongosh`/`redis-cli` that write or read their commands from the input, also
inside `docker exec` and `sh -c`; any `-cmd`/`-init` of sqlite3), `host_move` (`mv` in a service folder, `cp` over a file there unless `-n` or a
backup name; relative operands are resolved against the cwd of the request and `cd`). A service verb is found past option values
(`docker --log-level debug stop x`). Still asked
as before: `rm -rf` and `dd`, `/boot` `/etc` compose, secrets, exfiltration after a private read, `git push` to main, installs.
code-hostd checks every category again for `semiauto:` approvals, with the session id (scratch) and a symlink resolver.

### 744.3 Tests and what is verified

`tests/test_code_perm_rules.py` (about 520 cases, 190+ fail on the previous code): an adversarial corpus of ~160 snippets for the
python parser (exec, eval, `__import__`, getattr, open for writing, os.system, subprocess, concatenated/f-string/`%`/variable SQL,
rw URIs, aliases of `connect`/`execute`, encoding cookie, unicode names, resource bombs), the shell shapes, the three categories, the
scratch rules, hostd's second check, R9, the quieter summary, and the sandbox flavour unchanged. Existing matrix tests updated: a plain
`docker restart` now asks in Semi-auto.

### 744.4 NOT verified / known limits

Nothing ran on the server or against a real SQLite file through code-hostd. The snippet is parsed by the runner's python, run by the
server's python: a difference between the two parser versions is not covered. Memory bombs through a name multiplied by a name are
not caught (the exec timeout of hostd is the limit). `mode=ro` is trusted to stop a write; a path on a symlink is only checked by name.
Opening a WAL database with `mode=ro` as root may leave a root-owned `-shm` file beside a stopped service's database. The scratch
check is not atomic with the command (check, then run).
Android shows the raw id for `host_service`/`host_data`/`host_move` until its strings are added.
