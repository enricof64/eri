#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Render the Quick Actions (Services) from template/ and lib/actions.tsv into OUTDIR (default ./dist).
#   build-workflows.sh [OUTDIR]        -> OUTDIR/<menu name>.workflow
# The shell command of each action is `"$ERI_TEXT" --service <args>`; ERI_TEXT is the installed eri-text.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=${1:-$HERE/dist}
ERI_TEXT=${ERI_TEXT:-'$HOME/.local/share/eri-writing-tools/eri-text'}
mkdir -p "$OUT"
uuid() { if command -v uuidgen >/dev/null 2>&1; then uuidgen; else python3 -c 'import uuid;print(str(uuid.uuid4()).upper())'; fi; }
esc() { sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }   # XML text; also used for sed replacement below
while IFS=$'\t' read -r id menu args _short menu_it; do
  case "$id" in ''|'#'*) continue;; esac
  dir="$OUT/$menu.workflow/Contents"; rm -rf "$OUT/$menu.workflow"; mkdir -p "$dir"
  cmd="\"$ERI_TEXT\" --service $args"
  cmd_x=$(printf '%s' "$cmd" | esc | sed -e 's/[\\&|]/\\&/g')
  menu_x=$(printf '%s' "$menu" | esc | sed -e 's/[\\&|]/\\&/g')
  sed -e "s|__MENU__|$menu_x|g" "$HERE/template/Info.plist.in" > "$dir/Info.plist"
  sed -e "s|__COMMAND__|$cmd_x|" -e "s|__UUID0__|$(uuid)|" -e "s|__UUID1__|$(uuid)|" -e "s|__UUID2__|$(uuid)|" \
      "$HERE/template/document.wflow.in" > "$dir/document.wflow"
  if [ -n "${menu_it:-}" ]; then   # the Services menu shows the name of the system language
    mkdir -p "$dir/Resources/it.lproj"
    printf '"%s" = "%s";\n' "$menu" "$menu_it" > "$dir/Resources/it.lproj/ServicesMenu.strings"
  fi
  echo "built: $OUT/$menu.workflow"
done < "$HERE/lib/actions.tsv"
