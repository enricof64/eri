#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Install / drift check of the Hermes plugin.
#
# Hermes loads user plugins from $HERMES_HOME/plugins/<name>/. This script
# copies the versioned plugin there (--deploy) or compares the two copies
# (default). Two copies of the same code drift silently, and the drift is found
# when the program does something other than what the code you are reading says.
#
# DEFAULT: detect and report, never fix. Overwriting the plugin while Hermes has
# a conversation open is worse than the drift: reconciliation is a person's
# call, who knows on which side the change happened.
#
#   ./sync.sh            compare and report (exit 1 when they differ)
#   ./sync.sh --deploy   copy repo -> installed plugin, then compare again
#
# Where the installed copy lives: HERMES_PLUGIN_DIR, else
# $HERMES_HOME/plugins/second-brain, else ~/.hermes/plugins/second-brain.
# After --deploy restart Hermes: the Python modules are already imported.

set -Eeuo pipefail
export LC_ALL=C

QUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_PLUGIN="$QUI/second-brain"
VIVO="${HERMES_PLUGIN_DIR:-${HERMES_HOME:-$HOME/.hermes}/plugins/second-brain}"

# The file set is declared here, NOT derived from the installed directory:
# anything else found there is reported, never copied in either direction.
FILE=(__init__.py client.py context.py distill.py envfile.py identity.py spool.py plugin.yaml)

deploy=0
[ "${1:-}" = "--deploy" ] && deploy=1

if [ "$deploy" -eq 1 ]; then
  mkdir -p "$VIVO"
  for f in "${FILE[@]}"; do
    cp -p "$REPO_PLUGIN/$f" "$VIVO/$f"
    echo "copied: $f"
  done
  echo "--- now restart Hermes so it re-imports the plugin"
fi

if [ ! -d "$VIVO" ]; then
  echo "ERROR: installed plugin directory not found: $VIVO"
  echo "       (set HERMES_PLUGIN_DIR or HERMES_HOME, or run with --deploy)"
  exit 1
fi

diversi=0
mancanti=0
for f in "${FILE[@]}"; do
  a="$REPO_PLUGIN/$f"
  b="$VIVO/$f"
  if [ ! -f "$a" ]; then echo "NOT IN GIT: $f"; mancanti=$((mancanti + 1)); continue; fi
  if [ ! -f "$b" ]; then echo "MISSING from the installed copy: $f"; mancanti=$((mancanti + 1)); continue; fi
  if ! cmp -s "$a" "$b"; then
    echo "DIFFERS from git: $f"
    diff -u "$a" "$b" | head -40 || true
    diversi=$((diversi + 1))
  fi
done

# Older versions wrote spool.jsonl / trace.log next to the code. They hold raw
# conversations and platform ids: say so, so they get moved, not committed.
while IFS= read -r estraneo; do
  nome="$(basename "$estraneo")"
  case " ${FILE[*]} " in *" $nome "*) continue ;; esac
  case "$nome" in __pycache__) continue ;; esac
  echo "NOTE: unmanaged file in the installed copy: $nome (not versioned, not copied)"
done < <(find "$VIVO" -maxdepth 1 -mindepth 1 2>/dev/null)

if [ "$diversi" -eq 0 ] && [ "$mancanti" -eq 0 ]; then
  echo "OK: ${#FILE[@]} files in sync between git ($(git -C "$QUI" rev-parse --short HEAD 2>/dev/null || echo '?')) and $VIVO"
  exit 0
fi

echo "DRIFT: $diversi different, $mancanti missing — reconcile by hand, then ./sync.sh --deploy"
exit 1
