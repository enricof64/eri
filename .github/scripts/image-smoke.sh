#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# ──────────────────────────────────────────────────────────────────────────────
# image-smoke.sh SERVICE IMAGE — does the BUILT image actually start?
#
# Runs in images.yml after the build and BEFORE anything is pushed, so a
# broken image never gets a tag on GHCR (and so can never be promoted or
# deployed). Also usable by hand on any machine with docker:
#
#     .github/scripts/image-smoke.sh eri-brain-api ghcr.io/enricof64/eri/eri-brain-api:sha-f748dd3
#
# Why it exists: on 2026-10-20 PR #346 added eri-brain-api/app_login.py, the
# Dockerfile (which then COPYed files one by one) did not copy it, every test
# was green because tests run the SOURCE tree, and the image crash-looped in
# production on ModuleNotFoundError. Tests can't see what the Dockerfile
# leaves out; only the image can.
#
# Every container runs with --network none and no secrets: nothing here may
# reach a database, a registry or the internet. Three levels, as deep as each
# service allows offline:
#
#   imports  image-imports.py follows the entry module's imports INSIDE the
#            image without executing them (catches a missing COPY even where
#            importing for real needs a database: eri-brain-api);
#   import   `python -c 'import <entry>'` for real, as the image's USER
#            (catches syntax errors, missing deps in the lock, import-time
#            crashes);
#   start    the real CMD/ENTRYPOINT, detached, then its own health check
#            (HEALTHCHECK re-timed to 2 s, or an exec) must pass.
#
# A service without a case below FAILS: a new image must come with its smoke.
# ──────────────────────────────────────────────────────────────────────────────
set -euo pipefail

SVC="${1:?usage: image-smoke.sh SERVICE IMAGE}"
IMG="${2:?usage: image-smoke.sh SERVICE IMAGE}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
T="${SMOKE_TIMEOUT:-90}"
NAME="smoke-${SVC}-$$"

say() { echo "[smoke $SVC] $*"; }
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT

# Static import resolution inside the image (see image-imports.py).
imports() {
  say "imports: $*"
  timeout "$T" docker run -i --rm --network none --entrypoint python "$IMG" - "$@" \
    < "$HERE/image-imports.py"
}

# A real import of the entry module(s), with optional `-e K=V` before `--`.
import_() {
  local envs=()
  while [ "$1" != "--" ]; do envs+=("$1"); shift; done; shift
  local code="import $*; print('import ok: $*')"
  say "import: $*"
  timeout "$T" docker run --rm --network none "${envs[@]}" --entrypoint python "$IMG" -c "$code"
}

# Any command in the image.
cmd() {
  say "cmd: $*"
  timeout "$T" docker run --rm --network none --entrypoint "$1" "$IMG" "${@:2}"
}

# Start the image as it runs in production (its own CMD/ENTRYPOINT), then wait
# until it is healthy: its HEALTHCHECK re-run every 2 s, or — when the image
# has none — `exec` the given probe. Fails if it exits or restarts.
start() {
  local args=() probe=()
  while [ $# -gt 0 ] && [ "$1" != "--probe" ]; do args+=("$1"); shift; done
  [ "${1:-}" = "--probe" ] && { shift; probe=("$@"); }
  say "start${probe[*]:+ (probe: ${probe[*]})}"
  docker run -d --name "$NAME" --network none \
    --health-interval 2s --health-timeout 5s --health-retries 3 --health-start-period 0s \
    "${args[@]}" "$IMG" > /dev/null
  local deadline=$((SECONDS + T)) st health
  while [ $SECONDS -lt $deadline ]; do
    st=$(docker inspect -f '{{.State.Status}}' "$NAME")
    if [ "$st" != running ]; then
      say "the container stopped ($st) — last log lines:"; docker logs --tail 30 "$NAME" 2>&1 | sed 's/^/    /'
      return 1
    fi
    if [ ${#probe[@]} -gt 0 ]; then
      if docker exec "$NAME" "${probe[@]}" > /dev/null 2>&1; then say "start ok (probe passed)"; return 0; fi
    else
      health=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$NAME")
      case "$health" in
        healthy) say "start ok (healthy)"; return 0 ;;
        unhealthy) break ;;
        none) say "BUG in this script: $SVC has no HEALTHCHECK, give start() a --probe"; return 1 ;;
      esac
    fi
    sleep 1
  done
  say "not healthy within ${T}s — last log lines:"; docker logs --tail 30 "$NAME" 2>&1 | sed 's/^/    /'
  return 1
}

# Placeholders only: shaped like the real thing, valid nowhere.
FAKE=(-e BRAIN_REST_TOKEN=smoke -e BRAIN_ADMIN_TOKEN=smoke -e REST_AUTH_MODE=enforce)

case "$SVC" in
  eri-brain-api)
    imports --path /app/packages server
    # Importing server.py builds mem0's Memory, which connects to Postgres:
    # stub only that constructor, everything else is imported for real.
    say "import: server (mem0.Memory stubbed)"
    timeout "$T" docker run --rm --network none "${FAKE[@]}" --entrypoint python "$IMG" -c \
      "from unittest import mock; import mem0; mem0.Memory.from_config = classmethod(lambda c, cfg: mock.MagicMock()); import server; print('import ok: server')"
    ;;
  eri-mcp)
    # One image, two servers: both are imported for real through the entrypoint's own loader, and the
    # entrypoint's health check must pass with the default listeners up (run offline, placeholders only).
    imports --path /app eri_mcp.__main__ brain_auth brain_oauth mcp_factory brain_modules
    say "import: both servers through python -m eri_mcp --plan"
    timeout "$T" docker run --rm --network none "${FAKE[@]}" --entrypoint python "$IMG" -m eri_mcp --plan
    timeout "$T" docker run --rm --network none "${FAKE[@]}" --entrypoint python "$IMG" -c \
      "from eri_mcp import __main__ as m, config, gating; ls,_=config.listeners(); s=m.build_all(ls, gating.enabled_fn()); print('built', sorted(s))"
    # the real CMD: both bearer listeners up, then the image's own health check (every listener accepts a connection)
    start "${FAKE[@]}"
    ;;
  eri-core)
    # One image, five roles. Offline, each role is checked as far as it can go without a database:
    #  api   statically (it connects to Postgres at import) and imported for real with mem0.Memory stubbed;
    #  rag   statically and imported for real;
    #  mcp + dashboard   the real CMD: the supervisor starts both, nginx renders its configuration and listens, the
    #        MCP listeners accept connections, and the image's own health check (`python -m eri_core --check`) passes;
    #  auth  refused without its settings (a gate is never started half configured).
    imports --path /app/packages --path /opt/eri/api --path /app server
    imports --path /app/packages --path /opt/eri/rag --path /app server
    imports --path /app eri_core.__main__ eri_mcp.__main__ brain_auth brain_oauth mcp_factory brain_modules
    say "import: api (mem0.Memory stubbed) and rag, each from its own directory"
    timeout "$T" docker run --rm --network none -w /opt/eri/api "${FAKE[@]}" --entrypoint python "$IMG" -c \
      "from unittest import mock; import mem0; mem0.Memory.from_config = classmethod(lambda c, cfg: mock.MagicMock()); import server; print('import ok: api server')"
    timeout "$T" docker run --rm --network none -w /opt/eri/rag "${FAKE[@]}" --entrypoint python "$IMG" -c "import server; print('import ok: rag server')"
    say "plan: the default roles, and auth refused without OIDC settings"
    timeout "$T" docker run --rm --network none --entrypoint python "$IMG" -m eri_core --plan
    if timeout "$T" docker run --rm --network none -e ERI_ROLES=auth --entrypoint python "$IMG" -m eri_core --plan; then
      say "role auth started without its settings"; exit 1
    fi
    timeout "$T" docker run --rm --network none --entrypoint sh "$IMG" -c 'oauth2-proxy --version && id eri-rag && id eri-mcp && id eri-web && id eri-auth'
    start -e ERI_ROLES=dashboard,mcp -e ASSIST_URL=http://127.0.0.1:9 -e VOICE_URL=http://127.0.0.1:9 "${FAKE[@]}"
    ;;
  eri-rag-api)
    imports --path /app/packages server
    import_ "${FAKE[@]}" -- server
    ;;
  eri-brain-ingest)
    # extract_msg (GPL) is an opt-in extra: INGEST_EXTRAS in the Dockerfile.
    imports --path /app/packages --optional extract_msg --optional pymupdf --optional fitz ingest
    import_ "${FAKE[@]}" -- ingest
    ;;
  brain-assist)
    imports assist.main
    import_ "${FAKE[@]}" -- assist.main
    ;;
  chef-agent | finance-agent | health-agent)
    mod="${SVC%-agent}_agent.app"
    imports "$mod"
    start "${FAKE[@]}"
    ;;
  code-runner)
    imports code_runner.api
    import_ -- code_runner.api
    cmd docker --version
    cmd git --version
    ;;
  code-hostd)
    # The root broker's own image: standard library + nsenter + the hostd modules of code_runner, nothing else
    # (tests/test_hostd_image.py keeps the module list in step with hostd's imports, lazy ones included).
    imports code_runner.hostd code_runner.fullauto code_runner.readonly code_runner.asklist
    import_ -- code_runner.hostd
    cmd nsenter --version
    say "no pip packages, no docker CLI, no git"
    timeout "$T" docker run --rm --network none --entrypoint python "$IMG" -c \
      'import importlib.metadata as m, shutil, sys; d=[x.metadata["Name"] for x in m.distributions()]; b=[x for x in ("docker","git","pip") if shutil.which(x)]; sys.exit(f"unexpected: {d} {b}" if d or b else 0)'
    # The broker for real, WITHOUT privileges: local exec mode on a fake server root in a tmpfs, the socket protocol,
    # signed and unsigned approvals, and the lazily imported policy modules (hostd-selftest.py).
    say "broker selftest (unprivileged, read-only root, no network)"
    timeout "$T" docker run -i --rm --network none --read-only --tmpfs /tmp --cap-drop ALL \
      --security-opt no-new-privileges -e CODE_SERVER_ROOT=/tmp/root -e CODE_HOST_EXEC=local \
      -e CODE_HOSTD_SOCKET=/tmp/run/hostd.sock -e CODE_HOSTD_KEY="$(printf 'ab%.0s' $(seq 32))" \
      --entrypoint python "$IMG" - < "$HERE/hostd-selftest.py"
    # The real CMD starts (socket bound, start line logged) and answers a ping.
    start --read-only --tmpfs /tmp --cap-drop ALL -e CODE_SERVER_ROOT=/proc/1/root -e CODE_HOST_EXEC=nsenter \
      -e CODE_HOSTD_SOCKET=/tmp/run/hostd.sock \
      --probe python -c "from code_runner import hostd; assert hostd.call('/tmp/run/hostd.sock', 'ping', {})['ok']"
    ;;
  browser-agent)
    # SPEC §157.9: the real Chromium, offline — a local fixture site, the
    # in-process egress proxy, a form filled and submitted, a search, a PDF
    # downloaded, an executable refused, private addresses blocked; then the
    # API's real CMD and its health check (Chromium launched in the lifespan).
    imports browser_agent.app browser_agent.proxy browser_agent.selftest
    cmd python -m browser_agent.selftest
    # SPEC §232: the credential hand-off end to end in the real browser (reference phone, synthetic
    # login site, hostile pages, the canary grep with its positive control) and its negative control
    imports browser_agent.credentials browser_agent.pairing browser_agent.credential_selftest
    cmd python -m browser_agent.credential_selftest
    cmd python -m browser_agent.credential_selftest --mutation-control
    # SPEC §953: the external-crawler CDP endpoint (off by default) end to end: token, lazy start, egress with
    # its secret, the CDP allowlist, per-client targets, egress down = no page, idle stop, no URL in the logs
    imports browser_agent.crawler_cdp browser_agent.crawler_selftest
    cmd python -m browser_agent.crawler_selftest
    start -e BROWSER_AGENT_TOKEN=smoke-not-a-real-token
    ;;
  attachment-gate)
    # The gate parses nothing itself (the static scan below proves it imports no Pillow/pypdf/PyYAML): the real CMD
    # must start (token set, a sandbox image NAME only, no Docker endpoint needed until a scan) and answer its
    # health check (clamd is absent here, so "degraded" is a 200 all the same).
    imports attachment_gate.server brain_core.attachments.pipeline
    cmd docker --version
    start -e ATTACH_GATE_TOKEN=smoke-not-a-real-token -e ATTACH_SANDBOX_IMAGE=smoke/attachment-sandbox:none -e ATTACH_STATE_DIR=/tmp
    ;;
  attachment-sandbox)
    # The real worker, offline, as the gate runs it (no network, read-only root, unprivileged user): a header
    # line + bytes in, one JSON line out, for a text file, a PNG and a PDF.
    imports brain_core.attachments.worker brain_core.attachments.extractors
    say "worker: one JSON line per attachment"
    out=$(printf '{"v":1,"name":"n.txt"}\nhello' | timeout "$T" docker run -i --rm --network none --read-only \
      --tmpfs /tmp:rw,noexec,nosuid,nodev,size=16m --user 65532:65532 --cap-drop ALL "$IMG")
    echo "$out"
    echo "$out" | grep -q '"ok": true' || { say "worker did not accept a plain text file"; exit 1; }
    echo "$out" | grep -q '"text": "hello"' || { say "worker did not return the text"; exit 1; }
    timeout "$T" docker run --rm --network none --read-only --user 65532:65532 --cap-drop ALL --entrypoint python "$IMG" -c \
      'import io,json,PIL.Image as I; from brain_core.attachments import worker, policy; b=io.BytesIO(); I.new("RGB",(4,4)).save(b,"PNG"); r=json.loads(worker.run_job("a.png",b.getvalue(),policy.Limits())); assert r["ok"] and r["images"], r; print("png ok")'
    ;;
  code-gateway)
    # The egress gateway's own image: standard library only (tests/test_gateway_image.py keeps the module list in step
    # with its imports). Imports for real as the image's USER, then the real CMD (placeholder key, DNS off: port 53
    # needs the sysctl the compose file sets) must pass its own HEALTHCHECK, with no capability and a read-only root.
    imports code_runner.gateway code_runner.gateway_dns
    import_ -- code_runner.gateway
    start --read-only --cap-drop ALL -e "CODE_GATEWAY_KEY=$(printf 'k%.0s' $(seq 1 40))" -e CODE_GATEWAY_DNS_PORT=0
    ;;
  code-docker-proxy)
    imports docker_proxy.server
    import_ -- docker_proxy.server
    ;;
  eri-docker-proxy)
    # The Rust proxy (scratch image: no shell, no python). Offline, in isolated
    # mode (no bind root needed), unprivileged, read-only root, its socket on a
    # tmpfs: it must start and pass its own HEALTHCHECK (`--health`).
    cmd /eri-docker-proxy --version
    start --read-only --cap-drop ALL --tmpfs /run/docker-proxy:uid=10001,gid=10001,mode=0755 \
      -e DOCKER_PROXY_ISOLATED=1 -e "DOCKER_PROXY_IMAGES=registry.example/smoke@sha256:$(printf '%064d' 0)" \
      -e DOCKER_PROXY_PINNED_ARGV=true
    ;;
  eri-files)
    # The Rust server (scratch image: no shell). Offline, unprivileged, no capabilities: it must start on one
    # empty volume (a tmpfs owned by its uid; invented name and path) with the pipeline and the RAG off, and pass
    # its own HEALTHCHECK (`/eri-files health`). The reserve is lowered so a small runner disk is not "full".
    cmd /eri-files --version
    start --cap-drop ALL --tmpfs /data:uid=10001,gid=10001,mode=0755 --tmpfs /tmp:uid=10001,gid=10001,mode=1777 \
      -e ERI_FILES_VOLUMES=smoke=/data -e ERI_FILES_RESERVE_MB=1
    ;;
  eri-mail)
    # The Rust mail service (scratch image: no shell). Switched OFF (the default, no store, no key, no secret): it must start
    # read-only, with no capability, serve only /health and pass its own HEALTHCHECK (`/eri-mail health`).
    cmd /eri-mail --version
    start --read-only --cap-drop ALL --security-opt no-new-privileges:true
    ;;
  eri-search)
    # The search gateway (scratch image: no shell). Offline, unprivileged, no capability, read-only root, its config a READ-ONLY
    # bind mount (the one the compose file mounts: a minimal file with no provider key), state on a tmpfs owned by its uid: it
    # must start and pass its own HEALTHCHECK (`/eri-search health`).
    ESR_CFG="$(mktemp -d)"; chmod 755 "$ESR_CFG"
    printf '[server]\nlisten = "0.0.0.0:8811"\ndata_dir = "/data"\n[providers.searxng]\nbase_url = "http://127.0.0.1:9"\n' > "$ESR_CFG/config.toml"
    chmod 644 "$ESR_CFG/config.toml"
    trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true; rm -rf "$ESR_CFG"' EXIT
    start --read-only --cap-drop ALL --security-opt no-new-privileges:true -v "$ESR_CFG:/etc/eri-search:ro" \
      --tmpfs /data:uid=10005,gid=10005,mode=0750
    ;;
  eri-pim)
    # The PIM service (scratch image: no shell). It needs a Postgres with schema `pim` to serve, and this smoke runs offline with
    # no database, so the service itself cannot start here. What this CAN prove: both static binaries are in the image and run as the
    # image's non-root USER on a read-only root with no capability, the owner of /data is that USER, and the HEALTHCHECK command
    # fails cleanly (non-zero, no hang) when no listener is up. The full start is the realdb/PIM tests, not this script.
    for B in /eri-pim /eri-pim-sync-run; do
      timeout "$T" docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges:true \
        --tmpfs /data:uid=10006,gid=10006,mode=0750 --entrypoint "$B" "$IMG" --version
    done
    say "health command fails when nothing listens"
    if timeout "$T" docker run --rm --network none --read-only --cap-drop ALL --entrypoint /eri-pim "$IMG" health >/dev/null 2>&1; then
      say "health passed with no service running"; exit 1
    fi
    ;;
  eri-share)
    # The public gateway (scratch image: no shell), run the way the publication profile says (docs/dev/public-exposure.md): read-only
    # root, no capability, no-new-privileges, the bundle area a READ-ONLY bind mount (so the start-up self-check passes for real, with no
    # test switch), state on tmpfs. It must start, pass its own self-check and its own HEALTHCHECK.
    ES_BUNDLES="$(mktemp -d)"; chmod 755 "$ES_BUNDLES"
    trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true; rm -rf "$ES_BUNDLES"' EXIT
    start --read-only --cap-drop ALL --security-opt no-new-privileges:true -v "$ES_BUNDLES:/bundles:ro" \
      --tmpfs /state:uid=10002,gid=10003,mode=0750 -e ERI_SHARE_SELF_CHECK=enforce
    ;;
  eri-finance-engine)
    # Scratch image, pure compute: it must start with no network (the loopback
    # of the container is enough), a read-only root and no capability, and pass
    # its own HEALTHCHECK (`--health` asks the listener for /health).
    cmd /eri-finance-engine --version
    start --read-only --cap-drop ALL
    ;;
  matrix-login-proxy)
    # No env needed to start: MATRIX_LOGIN_PROXY_PG_DSN_FILE/_TOKEN/OWNER_MXID
    # are only read per-request (app.py's own `_check_auth`/`_source`), same
    # "import-time never touches config it doesn't have yet" shape as the
    # other FastAPI services above. The Dockerfile's own HEALTHCHECK hits
    # GET /health, which needs none of them either.
    imports login_proxy.app
    start
    ;;
  noop-bridge)
    # `python -m noop_bridge` starts the polling loop: check, don't run it.
    imports noop_bridge noop_bridge.__main__
    import_ -- noop_bridge
    ;;
  eri-brain-dashboard)
    # The real CMD: envsubst the template, then nginx. Upstreams are
    # variables resolved per request, so nginx starts with no network.
    start -e ASSIST_URL=http://127.0.0.1:9 -e VOICE_URL=http://127.0.0.1:9 \
      --probe wget -q -O /dev/null http://127.0.0.1:8769/
    ;;
  wa-bridge)
    start --tmpfs /data:uid=10001 -e BRIDGE_TOKEN=smoke-not-a-real-token
    ;;
  vdirsyncer)
    cmd vdirsyncer --version
    cmd sh -n /entrypoint.sh
    ;;
  codegraph)
    cmd codegraph --version
    ;;
  code-sandbox)
    cmd sh -c 'pi --version && openspec --version && codegraph --version && node --version && python3 --version && git --version && rg --version && fd --version && test -f /opt/eri/eri-pi/package.json'
    # The C toolchain (gcc/g++/make/libc6-dev): without it `cargo build`/
    # `cargo test` fail at link time once the shared Rust toolchain (SPEC
    # §135) is mounted, since rustup ships no linker of its own. Compile and
    # run a tiny program for real; a bare `cc --version` would pass even with
    # a compiler that cannot actually link.
    cmd sh -c 'echo "int main(void){return 0;}" > /tmp/t.c && cc /tmp/t.c -o /tmp/t && /tmp/t && echo "cc link ok"'
    # Swift runtime libraries: the toolchain itself is mounted from the shared cache and is
    # not in CI, so check it only when present (ERI_TOOLCHAINS or /opt/eri-toolchains, swift/root/usr/bin): no
    # "not found" in ldd of its binaries. Without a mounted toolchain this passes trivially.
    cmd sh -c 'tc="${ERI_TOOLCHAINS:-/opt/eri-toolchains/current}"; b="$tc/swift/root/usr/bin"; if [ -x "$b/swift-frontend" ]; then for f in "$b/swift-frontend" "$b/swift-driver"; do ! ldd "$f" | grep "not found" || exit 1; done; echo "swift ldd clean"; else echo "swift not mounted, ldd check skipped"; fi'
    ;;
  *)
    echo "::error::no smoke test for image '$SVC': add a case to .github/scripts/image-smoke.sh" >&2
    exit 1
    ;;
esac
say "OK"
