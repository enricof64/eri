#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# RAM of "interpreter + imported libraries" per ERI service, measured in a throw-away container of the
# SAME image (network none, 1 CPU, 1 GiB cap), never inside the live container (that would add to its cgroup).
#   bash baseline_import.sh [out.json]
# For each service, three numbers (RssAnon / RssFile, MiB, of a fresh python process):
#   bare    = `python -c pass` in that image (the interpreter alone)
#   web     = + import fastapi, uvicorn, pydantic, httpx/requests if present (the generic web stack)
#   app     = + import of the service's own entry module (all its dependencies, app object built)
# The live process's anon+swap minus `app` = the part that is DATA (caches, buffers, sessions, fragmentation).
# The env of the live container is passed (copied to a 600 file in $TMPDIR, deleted at the end) because some
# modules read settings at import; with --network none nothing can be reached.
set -u
OUT=${1:-/dev/stdout}
TMPD=$(mktemp -d); trap 'rm -rf "$TMPD"' EXIT; chmod 700 "$TMPD"
# container | import statement for the app (run with cwd = image WORKDIR)
SERVICES=(
  "brain-assist|import assist.main"
  "eri-brain-api|import server"
  "eri-rag-api|import server"
  "eri-mcp|import eri_mcp.__main__ as m; m.load_server(\"brain\"); m.load_server(\"coding\")"
  "eri-brain-ingest|import ingest"
  "code-runner|import code_runner.api"
  "finance-agent|import finance_agent.app"
  "chef-agent|import chef_agent.app"
  "health-agent|import health_agent.app"
  "noop-bridge|import noop_bridge.bridge, noop_bridge.store"
  "eri-attachments-attachment-gate-1|import attachment_gate.server"
  "code-docker-proxy|import docker_proxy.server"
  "browser-egress|import browser_agent.proxy"
)
PROBE='
import sys, json, importlib, time
def rss():
    d = {}
    for l in open("/proc/self/status"):
        if l.startswith(("RssAnon", "RssFile")):
            k, v = l.split(":"); d[k] = int(v.split()[0]) // 1024
    return d
r = {"bare": rss()}
t = time.perf_counter()
for m in ("fastapi", "uvicorn", "pydantic", "httpx", "requests"):
    try: importlib.import_module(m)
    except Exception: pass
r["web"] = rss()
sys.path.insert(0, ".")
try:
    exec(sys.argv[1]); r["app_ok"] = True
except BaseException as e:
    r["app_ok"] = False; r["app_err"] = type(e).__name__ + ": " + str(e)[:120]
r["app"] = rss(); r["import_s"] = round(time.perf_counter() - t, 2)
print(json.dumps(r))
'
echo "{" > "$TMPD/out"
first=1
for s in "${SERVICES[@]}"; do
  c=${s%%|*}; imp=${s#*|}
  img=$(docker inspect -f '{{.Config.Image}}' "$c" 2>/dev/null) || continue
  docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$c" | grep -vE '^(PATH|HOME|PYTHON_|LANG|GPG_)' > "$TMPD/env"
  py=python; docker run --rm --entrypoint sh "$img" -c 'command -v python' >/dev/null 2>&1 || py=python3
  res=$(nice -n 10 docker run --rm --network none --cpus 1 --memory 1g --env-file "$TMPD/env" --entrypoint "$py" "$img" -c "$PROBE" "$imp" 2>/dev/null | tail -1)
  [ -z "$res" ] && res='{"error":"no output"}'
  [ $first = 1 ] || echo "," >> "$TMPD/out"; first=0
  printf '"%s": %s\n' "$c" "$res" >> "$TMPD/out"
  echo "$c $res" >&2
done
echo "}" >> "$TMPD/out"
cat "$TMPD/out" > "$OUT"
