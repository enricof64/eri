#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# android-apk-apps.sh CATALOG APP... — the apps among APP... that produce an APK.
# An entry with `"apk": false` is a library-only contract (tests + lint of its
# module, no assembleDebug, no APK to copy, upload or promote). A missing `apk`
# key means true. Prints the apps space-separated, in the order given.
set -uo pipefail
CAT="${1:?usage: android-apk-apps.sh CATALOG APP...}"; shift
out=()
for a in "$@"; do
  jq -e --arg a "$a" 'any(.[]; .app == $a and .apk != false)' "$CAT" > /dev/null && out+=("$a")
done
echo "${out[*]:-}"
