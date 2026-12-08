#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# One command to record your coding sessions into your ERI (SPEC §810).
#
#   ./install.sh --url https://eri.example.com --token-file ~/.config/eri/capture-token
#   ./install.sh --url ... --token-file ... --client claude --client codex --yes
#   ./install.sh --uninstall
#
# Detects Claude Code, Codex CLI and Pi, shows the change to each one's hook file (with a backup) and asks
# before writing. Standard library Python only; nothing is installed system-wide. Switch off per project with
# an empty `.eri/no-capture` file, or everywhere with ERI_CAPTURE=off.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
URL=""; TOKEN_FILE=""; YES=""; UNINSTALL=""; CLIENTS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --url) URL="$2"; shift 2 ;;
    --token-file) TOKEN_FILE="$2"; shift 2 ;;
    --client) CLIENTS+=("$2"); shift 2 ;;
    --yes|-y) YES="--yes"; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    -h|--help) sed -n 3,11p "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
# A python that really starts (a wrapper-based runtime can have a binary that does not).
PY="$(command -v python3 || true)"
[ -n "$PY" ] && "$PY" -c 'import sys; assert sys.version_info >= (3, 9)' 2>/dev/null || { echo "Python 3.9+ is required (python3 not found or too old)." >&2; exit 1; }
EC=("$PY" "$HERE/bin/eri-capture")
if [ ${#CLIENTS[@]} -eq 0 ]; then
  [ -d "$HOME/.claude" ] && CLIENTS+=(claude)
  [ -d "$HOME/.codex" ] && CLIENTS+=(codex)
  [ -d "$HOME/.pi" ] && CLIENTS+=(pi)
fi
[ ${#CLIENTS[@]} -gt 0 ] || { echo "No Claude Code, Codex or Pi found. Pass --client claude|codex|pi, or use 'eri-capture ingest' for another CLI." >&2; exit 1; }
target() {
  case "$1" in
    claude) echo "$HOME/.claude/settings.json" ;;
    codex) echo "$HOME/.codex/hooks.json" ;;
    pi) echo "$HOME/.pi/agent/extensions/eri-capture.ts" ;;
  esac
}
if [ -n "$UNINSTALL" ]; then
  for c in "${CLIENTS[@]}"; do "${EC[@]}" uninstall --client "$c" --target "$(target "$c")" $YES; done
  exit 0
fi
[ -n "$URL" ] && [ -n "$TOKEN_FILE" ] || { echo "--url and --token-file are required (mint the token in the ERI dashboard or see docs/install/code-session-capture.md)." >&2; exit 2; }
[ -r "$TOKEN_FILE" ] || { echo "token file not readable: $TOKEN_FILE" >&2; exit 2; }
chmod 600 "$TOKEN_FILE" 2>/dev/null || true
"${EC[@]}" configure --url "$URL" --token-file "$TOKEN_FILE"
for c in "${CLIENTS[@]}"; do
  echo "== $c"; "${EC[@]}" install --client "$c" --target "$(target "$c")" $YES
done
echo "== check"; "${EC[@]}" doctor
echo "Done. Start a new session in a project: the hooks record it and the next session starts with what was learned."
