#!/bin/bash
# Nightly graphify update — run from the host crontab (03:00)
# graphify (pypi: graphifyy) is NOT installed on the host (RAM-rooted /root gets
# wiped on reboot, which is how the June install silently disappeared). Instead
# the extraction runs in a throwaway container from the coding MCP image
# (GRAPHIFY_IMAGE, default second-brain-eri-coding-mcp:local), which ships the
# same graphifyy dependency the MCP server uses.
set -e

# Cartella dell'installazione: BRAIN_DIR, altrimenti quella di questo script.
BASE="${BRAIN_DIR:-$(cd "$(dirname "$0")" && pwd)}"
REPOS_DIR="$BASE/repos"

echo "=== Graphify update start: $(date) ==="

# 1. Git pull all repos (host has git; the image doesn't)
cd "$REPOS_DIR"
for d in */; do
  repo="${d%/}"
  [ -d "$repo/.git" ] || continue
  git -C "$repo" pull --quiet --ff-only 2>/dev/null && echo "Pulled: $repo" || echo "Pull skipped: $repo"
done

# 2. Graphify extract + graph copy + global graph + index.json, inside the image
# LLM key comes from the compose .env (GRAPHIFY_LLM_KEY) — never hardcoded here.
SECOND_BRAIN_ENV_FILE="${SECOND_BRAIN_ENV_FILE:-/etc/second-brain/second_brain.env}"
GRAPHIFY_LLM_KEY=$(grep -m1 '^GRAPHIFY_LLM_KEY=' "$SECOND_BRAIN_ENV_FILE" | cut -d= -f2-)
# I repo in repos/ possono essere symlink fuori da $BASE (second-brain ->
# appdata/second-brain-public): senza montare anche la destinazione, dentro il
# container il link e' rotto e graphify fallisce in silenzio (2>/dev/null),
# lasciando il grafo fermo per settimane senza che nessuno se ne accorga.
LINK_MOUNTS=()
for l in "$REPOS_DIR"/*; do
  [ -L "$l" ] || continue
  t=$(readlink -f "$l")
  [ -d "$t" ] && LINK_MOUNTS+=(-v "$t":"$t")
done
docker run --rm -i \
  -v "$BASE":"$BASE" \
  "${LINK_MOUNTS[@]}" \
  -e BASE="$BASE" \
  -e OLLAMA_BASE_URL="${LLM_BASE_URL:-http://host.docker.internal:8083/v1}" \
  -e OLLAMA_API_KEY="$GRAPHIFY_LLM_KEY" \
  -w "$REPOS_DIR" \
  "${GRAPHIFY_IMAGE:-second-brain-eri-coding-mcp:local}" \
  bash -s <<'INNER'
set -e
# BASE arriva dall'host (-e BASE): stesso percorso montato dentro.
REPOS_DIR="$BASE/repos"
GRAPHS_DIR="$BASE/graphify-graphs"
GLOBAL_DIR="$BASE/graphify-global"
cd "$REPOS_DIR"
FALLITI=""

# Incremental extract (only changed files)
for d in */; do
  repo="${d%/}"
  [ -d "$repo" ] || continue
  echo "--- graphify: $repo"
  graphify extract "./$repo" \
    --backend ollama --update --max-concurrency 1 \
    --token-budget 3000 --no-viz --no-cluster 2>&1 \
    | grep -v "AST extraction:" | tee /tmp/graphify-$repo.log
  # graphify esce 0 anche quando tutta la parte semantica fallisce (es. il
  # pacchetto openai mancante nell'immagine): l'errore si legge dall'output.
  # Con stderr in /dev/null il grafo resterebbe fermo senza un avviso.
  if [ "${PIPESTATUS[0]}" -ne 0 ] || grep -q "all semantic chunks failed\|error: path not found" /tmp/graphify-$repo.log; then
    echo "ERRORE graphify: $repo" >&2
    FALLITI="$FALLITI $repo"
  fi
done

# Copy updated graphs
mkdir -p "$GRAPHS_DIR" "$GLOBAL_DIR"
for d in */; do
  repo="${d%/}"
  src="./$repo/graphify-out/graph.json"
  [ -f "$src" ] && cp "$src" "$GRAPHS_DIR/${repo}.json" && echo "Graph updated: $repo"
done

# Fotografia dei servizi docker-compose di ogni repo per la vista
# «Architettura» del progetto (#355): il server MCP legge i compose dal clone,
# ma un clone che e' un symlink fuori da /repos li' dentro non si apre. Solo
# nomi, porte e archi, mai i valori delle variabili. In una sottocartella:
# ogni *.json della radice viene preso per un grafo (indice, grafo globale).
if [ -f /app/architecture.py ]; then
  mkdir -p "$GRAPHS_DIR/architecture"
  for d in */; do
    repo="${d%/}"
    python3 /app/architecture.py compose-snapshot "./$repo" "$GRAPHS_DIR/architecture/${repo}.compose.json" \
      || echo "Fotografia compose non riuscita: $repo" >&2
  done
fi

# Rebuild global graph (registry is ephemeral in this container — re-add all)
for f in "$GRAPHS_DIR"/*.json; do
  [ "$f" = "$GRAPHS_DIR/index.json" ] && continue
  repo=$(basename "$f" .json)
  graphify global add "$f" "$repo" 2>/dev/null || true
done
GLOBAL_PATH=$(graphify global path 2>/dev/null)
[ -n "$GLOBAL_PATH" ] && [ -f "$GLOBAL_PATH" ] && cp "$GLOBAL_PATH" "$GLOBAL_DIR/global.json"

# Regenerate index.json — un solo generatore, in build-index.py.
# Qui ce n'era una copia verbatim, con dentro l'elenco dei repo
# (clienti compresi): due sorgenti destinate a divergere, e una fuga
# di informazioni in un file versionato.
GRAPHS_DIR="$GRAPHS_DIR" python3 "$BASE/build-index.py"

# Fallimento visibile: ntfy-run avvisa se lo script esce diverso da 0.
[ -z "$FALLITI" ] || { echo "Grafo NON aggiornato per:$FALLITI" >&2; exit 1; }
INNER

echo "=== Graphify update complete: $(date) ==="
