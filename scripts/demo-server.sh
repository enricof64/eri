#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Run the ERI DEMO SERVER (docker-compose.demo.yml): one entry point for the operator of the demo host.
#
#   scripts/demo-server.sh init       fill the empty secrets of .env (copy demo/env.demo.example to .env first); mode 600
#   scripts/demo-server.sh up         build and start the stack (project eri_demo)
#   scripts/demo-server.sh seed       the invented household, every module (idempotent)
#   scripts/demo-server.sh files      load the demo documents into ERI Files (profile `files`)
#   scripts/demo-server.sh finance    load the accounts and movements into ERI Finance (profile `finance`, native store)
#   scripts/demo-server.sh reset      NIGHTLY: remove what the seeder made, seed again. Keeps accounts and review tokens
#   scripts/demo-server.sh hard-reset WEEKLY or between review rounds: wipe every volume, seed again, new review credentials
#   scripts/demo-server.sh reviewer [create|rotate|wipe|revoke]   the review account (credentials into a 0600 file, never to the terminal)
#   scripts/demo-server.sh status | down
#
# Run it from the checkout of the DEMO host. It refuses to run where the project is not `eri_demo`, so it cannot touch
# a real install by mistake. Never run it on a machine that holds real data.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(CDPATH= cd -- "$here/.." && pwd)
cd "$root"
[ -f .env ] || { echo "demo-server: no .env here. cp demo/env.demo.example .env, then run: $0 init" >&2; exit 2; }
proj=$(sed -n 's/^COMPOSE_PROJECT_NAME=//p' .env | tail -1)
[ "$proj" = eri_demo ] || { echo "demo-server: COMPOSE_PROJECT_NAME in .env is '$proj', not eri_demo: refusing to run (this script is for the demo host only)." >&2; exit 2; }
export COMPOSE_PROJECT_NAME=eri_demo
dc() { docker compose "$@"; }
core() { dc exec -T eri-core "$@"; }
out_dir=${DEMO_CREDENTIALS_DIR:-$root/demo-credentials}

setenv() {   # setenv NAME VALUE: set only an EMPTY value; never print it
  name=$1; val=$2
  grep -q "^$name=" .env || printf '%s=\n' "$name" >> .env
  if grep -q "^$name=$" .env; then
    umask 077; tmp=$(mktemp .env.XXXXXX)
    sed "s|^$name=\$|$name=$val|" .env > "$tmp" && mv "$tmp" .env
    echo "  generated $name"
  fi
}
gen() { openssl rand -hex 32; }

seed_stream() { { cat scripts/demo_world.py; cat scripts/demo-seed.py; } | core python - "$@"; }

case "${1:-}" in
  init)
    command -v openssl >/dev/null || { echo "demo-server: openssl is needed" >&2; exit 2; }
    chmod 600 .env
    for n in POSTGRES_PASSWORD BRAIN_ADMIN_TOKEN BRAIN_REST_TOKEN; do setenv $n "$(gen)"; done
    setenv LLM_API_KEY "$(gen)"
    mkdir -p demo-secrets
    [ -f demo-secrets/mail-store.key ] || { umask 077; openssl rand -base64 32 > demo-secrets/mail-store.key; echo "  generated demo-secrets/mail-store.key (the demo mail store's key: invented mail only)"; }
    chmod 600 .env
    echo "ok: .env holds the secrets (mode 600). Next: $0 up"
    ;;
  up)
    dc up -d --build --wait
    # a new database needs the versioned migrations and one restart: what install.sh does
    dc exec -T eri-core python /app/packages/brain_core/db/migrate.py >/dev/null    # nothing runs the versioned migrations by itself (install.sh does)
    dc restart eri-core brain-assist >/dev/null
    dc up -d --wait
    echo "ok: the stack is up. The one door listens on $(sed -n 's/^DEMO_PUBLIC_BIND=//p' .env | tail -1); put your TLS proxy in front of it."
    ;;
  seed)
    shift; seed_stream seed --modules all "$@"
    ;;
  finance)     # needs the `finance` profile and its native store (docs/operate/demo-server.md)
    shift; { cat scripts/demo_world.py; cat scripts/demo-seed-finance.py; } | COMPOSE_PROFILES="${COMPOSE_PROFILES:-},finance" dc exec -T finance-agent python - seed --reviewer "$@"
    ;;
  files)
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    python3 scripts/demo-seed-files.py "$tmp/tree" --with-reviewer "$@"
    COMPOSE_PROFILES="${COMPOSE_PROFILES:-},files" dc up -d --build demo-files-init eri-files
    tar -C "$tmp/tree" -cf - . | COMPOSE_PROFILES="${COMPOSE_PROFILES:-},files" dc run --rm -T --no-deps --entrypoint sh demo-files-init \
      -c 'mkdir -p /vol/spaces && tar -xf - -C /vol/spaces --exclude=shares.json && chown -R 10001:10001 /vol'
    for sp in demo-alice demo-bob demo-family demo-reviewer; do
      COMPOSE_PROFILES="${COMPOSE_PROFILES:-},files" dc run --rm -T --no-deps eri-files space-add --name "$sp" --kind personal --scope "$sp" 2>&1 | tail -1 || true
      COMPOSE_PROFILES="${COMPOSE_PROFILES:-},files" dc run --rm -T --no-deps eri-files scan --space "$sp" | tail -1
    done
    ;;
  reviewer)
    shift
    case "${1:-create}" in
      create|rotate)       # the credentials go to a file (mode 600), never to the terminal or the log
        umask 077; mkdir -p "$out_dir"
        cat scripts/demo-reviewer.py | core python - "${1:-create}" > "$out_dir/review-credentials.txt"
        chmod 600 "$out_dir/review-credentials.txt"
        echo "ok: credentials written to $out_dir/review-credentials.txt (mode 600). Copy them into the store review notes, then delete the file."
        ;;
      *) cat scripts/demo-reviewer.py | core python - "$@" ;;
    esac
    ;;
  reset)
    # NIGHTLY. Order matters: the module rows first (their routes need the accounts), then the data, then seed again.
    # a module that fails to seed must not leave the demo empty: carry on, and report it in the exit code at the end
    rc=0
    cat scripts/demo-reviewer.py | core python - wipe || rc=$?      # first: what a reviewer wrote in the shared scope would stop the seeder
    seed_stream reset --modules all || rc=$?
    seed_stream seed --modules all || rc=$?
    exit $rc
    ;;
  hard-reset)
    dc down -v --remove-orphans
    dc up -d --build --wait
    dc exec -T eri-core python /app/packages/brain_core/db/migrate.py >/dev/null    # nothing runs the versioned migrations by itself (install.sh does)
    dc restart eri-core brain-assist >/dev/null
    dc up -d --wait
    rc=0
    seed_stream seed --modules all || rc=$?
    "$0" reviewer rotate || rc=$?
    seed_stream seed --modules all || rc=$?      # again, now that the review account exists: it gets its twin of the data
    exit $rc
    ;;
  status)
    dc ps
    seed_stream status
    ;;
  down)
    dc down
    ;;
  *)
    sed -n '3,13p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
