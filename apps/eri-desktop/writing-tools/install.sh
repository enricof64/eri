#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Install ERI Writing Tools level 1 on this Mac: eri-text + the Quick Actions (Services).
#   ./install.sh [--shortcuts] [--no-token] | --uninstall
# Nothing needs administrator rights; everything goes under your home folder.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
SHARE="$HOME/.local/share/eri-writing-tools"
BIN="$HOME/.local/bin"
SERV="$HOME/Library/Services"
MARK="$SHARE/.installed-workflows"
SHORTCUTS=0 ASKTOKEN=1 UNINSTALL=0
for a in "$@"; do case "$a" in
  --shortcuts) SHORTCUTS=1;; --no-token) ASKTOKEN=0;; --uninstall) UNINSTALL=1;;
  -h|--help) sed -n '2,5p' "$0"; exit 0;; *) echo "unknown option $a" >&2; exit 64;; esac; done
[ "$(uname)" = Darwin ] || { echo "install.sh is for macOS" >&2; exit 1; }
refresh() { /System/Library/CoreServices/pbs -update >/dev/null 2>&1 || true; }

if [ "$UNINSTALL" = 1 ]; then
  if [ -f "$MARK" ]; then while IFS= read -r n; do rm -rf "$SERV/$n.workflow"
    /usr/libexec/PlistBuddy -c "Delete :NSServicesStatus:(null) - $n - runWorkflowAsService" \
      "$HOME/Library/Preferences/pbs.plist" >/dev/null 2>&1 || true; done < "$MARK"; fi
  rm -rf "$SHARE"; rm -f "$BIN/eri-text"; refresh
  echo "Removed. The Keychain item stays: security delete-generic-password -s eri-writing-tools"; exit 0
fi

mkdir -p "$SHARE/lib" "$BIN" "$SERV"
cp "$HERE/eri-text" "$SHARE/eri-text"; cp "$HERE/lib/prompts.sh" "$SHARE/lib/prompts.sh"
chmod 755 "$SHARE/eri-text"; ln -sf "$SHARE/eri-text" "$BIN/eri-text"

TMPD=$(mktemp -d); trap 'rm -rf "$TMPD"' EXIT
"$HERE/build-workflows.sh" "$TMPD" >/dev/null
: > "$MARK"
for w in "$TMPD"/*.workflow; do
  n=$(basename "$w" .workflow); rm -rf "$SERV/$n.workflow"; cp -R "$w" "$SERV/$n.workflow"
  plutil -lint "$SERV/$n.workflow/Contents/Info.plist" "$SERV/$n.workflow/Contents/document.wflow" >/dev/null
  echo "$n" >> "$MARK"
done
echo "Installed $(wc -l < "$MARK" | tr -d ' ') Quick Actions in $SERV"

if [ "$SHORTCUTS" = 1 ]; then
  # Optional: suggested shortcuts (Ctrl+Option+Cmd + letter) written into the Services preferences.
  while IFS=$'\t' read -r id menu _args key _it; do
    case "$id" in ''|'#'*) continue;; esac
    defaults write pbs NSServicesStatus -dict-add "(null) - $menu - runWorkflowAsService" \
      "{ \"enabled_context_menu\" = 1; \"enabled_services_menu\" = 1; \"key_equivalent\" = \"$key\"; \"presentation_modes\" = { ContextMenu = 1; ServicesMenu = 1; }; }"
  done < "$HERE/lib/actions.tsv"
  echo "Suggested shortcuts registered (Ctrl+Option+Cmd + C R F S L M E I)."
fi
refresh
echo "Done. Check them in System Settings > Keyboard > Keyboard Shortcuts > Services > Text."
if [ "$ASKTOKEN" = 1 ] && ! security find-generic-password -s eri-writing-tools >/dev/null 2>&1; then
  echo; "$SHARE/eri-text" --set-token || echo "(skipped: run  eri-text --set-token  later)"
fi
"$SHARE/eri-text" --check || true
