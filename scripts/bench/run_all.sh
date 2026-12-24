#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# rust-bench: repeat the BASELINE measurements after every phase of the Rust migration (rust-baseline.md §4).
#
#   bash run_all.sh [TAG] [steps...]        TAG default = date (YYYYMMDD-HHMM); results in results/<step>-<TAG>.json
#   steps (default: all, in this order, ONE heavy thing at a time):
#     ram        ram_probe.py            per container/process anon/file/swap of the live ERI services (host read only)
#     imports    baseline_import.sh      interpreter+libraries RSS per image (throw-away containers, network none)
#     floor      framework_floor.py      empty FastAPI route in the brain-assist image (the Python floor) AND the same three
#                                        routes in axum (axum-floor/, key `axum`), same container, same client, one after the other
#     turns      assist_turn_breakdown   chat-turn time split from brain-assist's own traces (copy of history.sqlite)
#     caddy      caddy_latency.py        production p50/p95/p99 per route, last 10 days (Caddy access log)
#     app        http_bench.py           15 read-only app GETs, LAN direct + via Caddy, paced 4 req/s (rate limit!)
#     rag        rag_phases.py           /v1/search split in phases, using the service's own code (shadow process)
#     mcp        mcp_bench.py            Brain MCP initialize / tools/list / 3 read-only tools, LAN + Caddy
#     litellm    litellm_overhead.py     LiteLLM's own cost vs the backend direct
#     extract    ingest_extract_bench    PDF text extraction on the repo fixtures (no network)
#     ingest_cycle ingest_cycle.py       duration of the last nightly ingest cycle, from the log of eri-brain-ingest (read only).
#                                        Reads history: both rounds read the SAME cycle (one measurement, not two)
#     rustpy     rust_vs_python.py       the two Rust finance services (match, engine) against their Python originals on the invented golden cases,
#                                        with a markdown report. Needs BENCH_MATCH_BIN and BENCH_ENGINE_BIN (release binaries; build: docs/dev/rust.md,
#                                        "Night benchmark"), else skipped loudly. Refuses to measure above BENCH_RVP_MAX_LOAD (default 2.0).
#     shadow     shadow/shadow_up.sh + seed_corpus.py + cg_sampler.py + shadow_load.py + chat_only.py: the essential profile on an
#                isolated network with a model stub (TCP_NODELAY, like production), images pinned to BENCH_SB_TAG, a synthetic
#                corpus of BENCH_SEED_CHUNKS chunks (default 50000; 0 = empty database): RAM at rest, scenarios, RAM after, torn down
#
# Rules (shared server): nice, one step at a time, nothing written to live containers, secrets only in 600 temp files.
# Lock: run_all.sh takes the shared heavy lock itself (BENCH_HEAVY_LOCK, default /tmp/eri-bench-heavy.lock; set it in BENCH_CONF to the lock your other heavy jobs use) and
# holds it for the whole run, so a build or another heavy job never overlaps a measurement. A caller that already holds
# it (`flock heavy.lock bash run_all.sh`) must export BENCH_HEAVY_LOCK_HELD=1, or this would wait on itself forever.
# Config: nothing personal lives in this repo. The addresses, public hostnames and the token location of THIS server go in a
# private file (BENCH_CONF, sourced if present): BENCH_LAN (http://host), BENCH_PUBLIC_ASSIST, BENCH_PUBLIC_MCP, BENCH_CLAUDE_JSON,
# BENCH_CADDY_HOST, BENCH_CADDY_LOGDIR, BENCH_ASSIST_DB. A step whose setting is empty is skipped, loudly.
# Tokens: app/MCP steps read the eri-brain bearer of BENCH_CLAUDE_JSON (a personal token: keep --rps low), or BENCH_TOKEN_VALUE.
# Results: BENCH_RESULTS (default ./results). Never commit them.
# To compare a Rust phase: run with the same steps and diff results/*-<old>.json vs results/*-<new>.json
# (compare.py prints the table).
set -uo pipefail
cd "$(dirname "$0")"
TAG=${1:-$(date +%Y%m%d-%H%M)}; shift || true
STEPS=${*:-ram imports floor turns caddy app rag mcp litellm extract ingest_cycle rustpy shadow}
[ -n "${BENCH_CONF:-}" ] && [ -f "$BENCH_CONF" ] && . "$BENCH_CONF"
R=${BENCH_RESULTS:-$PWD/results}; mkdir -p "$R"
BENCH_LAN=${BENCH_LAN:-http://localhost}
export BENCH_SB_TAG=${BENCH_SB_TAG:-sha-f2655f9}
BENCH_SEED_CHUNKS=${BENCH_SEED_CHUNKS:-50000}
BENCH_AXUM_BIN=${BENCH_AXUM_BIN:-$PWD/axum-floor/eri-bench-floor}
# one heavy thing at a time on the shared server (fd 9 = the lock, held until this script ends)
if [ -z "${BENCH_HEAVY_LOCK_HELD:-}" ]; then
  [ -n "${BENCH_HEAVY_LOCK:-}" ] || echo "warning: BENCH_HEAVY_LOCK is not set: using a private lock that builds and other agents do NOT share" >&2
  HL=${BENCH_HEAVY_LOCK:-/tmp/eri-bench-heavy.lock}; mkdir -p "$(dirname "$HL")"
  exec 9>"$HL"; flock 9; export BENCH_HEAVY_LOCK_HELD=1
fi
# temp files on disk, not RAM (on the reference server /tmp is RAM)
export TMPDIR=${TMPDIR_BENCH:-$PWD/.tmp}; mkdir -p "$TMPDIR"; chmod 700 "$TMPDIR"
TMP=$(mktemp -d); chmod 700 "$TMP"
SHADOW_UP=0
cleanup() { rm -rf "$TMP"; [ "$SHADOW_UP" = 1 ] && bash shadow/shadow_up.sh down >/dev/null 2>&1; }
trap cleanup EXIT INT TERM
REPO=${REPO:-$(git -C "$PWD" rev-parse --show-toplevel)}
img() { docker inspect -f '{{.Config.Image}}' "$1"; }
tok() { [ -n "${BENCH_TOKEN_VALUE:-}" ] && { echo "$BENCH_TOKEN_VALUE"; return; }
        python3 -c "import json,os,sys;d=json.load(open(sys.argv[1]));print(d['projects'][os.environ.get('BENCH_CLAUDE_PROJECT','/root')]['mcpServers']['eri-brain']['headers']['Authorization'].split()[-1])" "${BENCH_CLAUDE_JSON:-$HOME/.claude.json}"; }
skip() { echo "step $s skipped: $1 is not set (BENCH_CONF)" >&2; }
envof() { docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" | grep -vE '^(PATH|HOME|PYTHON_|LANG|GPG_)'; }
# meta: load, swap, free memory AND the exact image of every measured container (a comparison must say what it compared)
meta() { python3 - "$TAG" "$1" <<'PY'
import json, subprocess, sys
names = ["brain-assist", "eri-brain-api", "eri-rag-api", "eri-mcp", "eri-mcp-coding", "eri-brain-ingest", "eri-core", "litellm"]
imgs = {}
for n in names:
    try:
        imgs[n] = subprocess.check_output(["docker", "inspect", "-f", "{{.Config.Image}} {{.Image}}", n], stderr=subprocess.DEVNULL).decode().strip()
    except Exception:
        pass
mem = {l.split(":")[0]: int(l.split()[1]) // 1024 for l in open("/proc/meminfo") if l.split(":")[0] in ("MemAvailable", "SwapTotal", "SwapFree")}
print(json.dumps({"tag": sys.argv[1], "step": sys.argv[2], "load": open("/proc/loadavg").read().split()[:3],
                  "mem_avail_mib": mem.get("MemAvailable"), "swap_used_mib": mem.get("SwapTotal", 0) - mem.get("SwapFree", 0),
                  "images": imgs}, indent=1))
PY
}

for s in $STEPS; do
  echo "== $s ($(cut -d' ' -f1-3 /proc/loadavg))" >&2
  meta "$s" > "$R/meta-$s-$TAG.json"
  case $s in
    ram)     python3 ram_probe.py --json "$R/ram-live-$TAG.json" >/dev/null ;;
    imports) bash baseline_import.sh "$R/baseline-import-$TAG.json" 2>/dev/null ;;
    floor)   AX=(); [ -x "$BENCH_AXUM_BIN" ] && AX=(-v "$BENCH_AXUM_BIN:/floor/eri-bench-floor:ro") || echo "floor: no axum binary at $BENCH_AXUM_BIN (build axum-floor/)" >&2
             nice docker run --rm --network none --cpus 2 --memory 512m -v "$PWD:/bench:ro" "${AX[@]}" --entrypoint python \
               "$(img brain-assist)" /bench/framework_floor.py 2>/dev/null > "$R/framework-floor-$TAG.json" ;;
    turns)   [ -n "${BENCH_ASSIST_DB:-}" ] || { skip BENCH_ASSIST_DB; continue; }
             python3 assist_turn_breakdown.py --days 60 --json "$R/turns-$TAG.json" >/dev/null ;;
    caddy)   [ -n "${BENCH_CADDY_HOST:-}" ] || { skip BENCH_CADDY_HOST; continue; }
             nice python3 caddy_latency.py --hosts "$BENCH_CADDY_HOST" --days 10 --min 15 --json "$R/caddy-assist-10d-$TAG.json" >/dev/null ;;
    app)     export BENCH_TOKEN=$(tok)
             nice python3 http_bench.py "$BENCH_LAN:8790" routes-app.txt 15 --label lan-direct --rps 4 > "$R/app-lan-$TAG.json"
             if [ -n "${BENCH_PUBLIC_ASSIST:-}" ]; then
               sleep 30
               nice python3 http_bench.py "$BENCH_PUBLIC_ASSIST" routes-app.txt 15 --label caddy-tls --rps 4 > "$R/app-caddy-$TAG.json"
             else skip BENCH_PUBLIC_ASSIST; fi
             unset BENCH_TOKEN ;;
    rag)     envof eri-rag-api > "$TMP/rag.env"
             nice docker run --rm -i --network container:eri-rag-api --env-file "$TMP/rag.env" -v "$PWD:/bench:ro" --cpus 2 \
               --memory 512m --entrypoint python "$(img eri-rag-api)" /bench/rag_phases.py 41 2>/dev/null > "$R/rag-phases-$TAG.json" ;;
    mcp)     export MCP_TOKEN=$(tok)
             nice python3 mcp_bench.py "$BENCH_LAN:8767/mcp" 10 > "$R/mcp-brain-lan-$TAG.json"
             if [ -n "${BENCH_PUBLIC_MCP:-}" ]; then nice python3 mcp_bench.py "$BENCH_PUBLIC_MCP" 10 > "$R/mcp-brain-caddy-$TAG.json"; else skip BENCH_PUBLIC_MCP; fi
             unset MCP_TOKEN ;;
    litellm) envof brain-assist | grep -E '^LITELLM_(KEY|BASE)=' | sed 's#^LITELLM_BASE=#LITELLM_URL=#' > "$TMP/ll.env"
             nice docker run --rm --network container:brain-assist --env-file "$TMP/ll.env" ${LL_EMBED:+-e LL_EMBED=$LL_EMBED} ${LL_CHAT:+-e LL_CHAT=$LL_CHAT} -v "$PWD:/bench:ro" --cpus 1 \
               --memory 256m --entrypoint python "$(img brain-assist)" /bench/litellm_overhead.py 15 2>/dev/null > "$R/litellm-overhead-$TAG.json" ;;
    extract) nice docker run --rm --network none --cpus 1 --memory 1g -v "$REPO/eri-brain-ingest/fixtures:/fx:ro" -v "$PWD:/bench:ro" \
               --entrypoint python "$(img eri-brain-ingest)" /bench/ingest_extract_bench.py 10 2>/dev/null \
               | python3 -c "import sys;s=sys.stdin.read();print(s[s.index('{'):])" > "$R/ingest-extract-$TAG.json" ;;
    rustpy)  [ -n "${BENCH_MATCH_BIN:-}" ] && [ -n "${BENCH_ENGINE_BIN:-}" ] || { skip "BENCH_MATCH_BIN and BENCH_ENGINE_BIN"; continue; }
             nice python3 rust_vs_python.py --match-bin "$BENCH_MATCH_BIN" --engine-bin "$BENCH_ENGINE_BIN" --rounds 5 \
               --max-load "${BENCH_RVP_MAX_LOAD:-2.0}" --out "$R/rust-vs-python-$TAG.md" --json "$R/rust-vs-python-$TAG.json" >/dev/null ;;
    ingest_cycle) python3 ingest_cycle.py --since "${BENCH_INGEST_SINCE:-30h}" --json "$R/ingest-cycle-$TAG.json" >/dev/null ;;
    shadow)  DCB=(bash shadow/shadow_up.sh dc)   # the SAME project / files / SB_TAG as `up`, including the no-Nagle stub
             # anon peak (not page cache) during start-up + the first scenarios: cg_sampler in the background
             nice python3 cg_sampler.py eribench- 150 > "$R/shadow-startup-peaks-$TAG.json" &
             SHADOW_UP=1; bash shadow/shadow_up.sh up "$REPO" >/dev/null 2>"$TMP/up.err" || { cat "$TMP/up.err" >&2; echo "shadow up failed" >&2; continue; }
             for i in $(seq 1 60); do   # 5 min max, then give up (the trap tears the shadow down)
               [ "$(docker inspect -f '{{.State.Health.Status}}' eribench-brain-assist-1 2>/dev/null)" = healthy ] && break; sleep 5
             done
             [ "$(docker inspect -f '{{.State.Health.Status}}' eribench-brain-assist-1 2>/dev/null)" = healthy ] || { echo "shadow not healthy" >&2; continue; }
             # the result must say what it measured: images (all at BENCH_SB_TAG or this step fails) and which stub source answered
             bash shadow/shadow_up.sh images > "$R/shadow-images-$TAG.txt" || { echo "shadow images not at $BENCH_SB_TAG" >&2; continue; }
             if [ "$BENCH_SEED_CHUNKS" -gt 0 ]; then
               python3 seed_corpus.py --chunks "$BENCH_SEED_CHUNKS" > "$R/shadow-seed-$TAG.json" || { echo "seed failed" >&2; continue; }
             else echo '{"seeded": 0, "synthetic": true}' > "$R/shadow-seed-$TAG.json"; fi
             sleep 60   # settle before the "at rest" sample
             python3 ram_probe.py eribench-postgres-1 eribench-eri-core-1 eribench-brain-assist-1 eribench-eri-brain-ingest-1 \
               --json "$R/shadow-ram-idle-$TAG.json" >/dev/null
             nice "${DCB[@]}" --profile bench run --rm -T bench /bench/shadow_load.py 12 2>/dev/null > "$R/shadow-load-$TAG.json"
             python3 ram_probe.py eribench-postgres-1 eribench-eri-core-1 eribench-brain-assist-1 eribench-eri-brain-ingest-1 \
               --json "$R/shadow-ram-after-$TAG.json" >/dev/null
             nice "${DCB[@]}" --profile bench run --rm -T bench /bench/chat_only.py 300 2>/dev/null > "$R/shadow-chat300-$TAG.json"
             bash shadow/shadow_up.sh down >/dev/null 2>&1; SHADOW_UP=0 ;;
    *) echo "unknown step $s" >&2 ;;
  esac
done
echo "results in $R/*-$TAG.json" >&2
