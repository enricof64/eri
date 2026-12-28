#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Throwaway Android emulator for smoke tests of the ERI apps (no phone needed).
#
#   ERI_LAB_OUT=<dir for screenshots>  scripts/dev/emulator-lab.sh <command> [args]
#
#   up                     start the emulator container (KVM, headless) and wait for boot
#   down                   remove the container
#   release <tag> [<tag>]  download the APK of GitHub release(s), e.g. files-v0.1.6 (checksum verified)
#   install <apk>...       adb install -r
#   smoke <package>        launch the app, screenshot, dump the visible texts, count crashes in logcat
#   revoke <package> <permission>   e.g. android.permission.CAMERA (to test a permission flow)
#   shot <name>            screenshot to $ERI_LAB_OUT/<name>.png
#   ui                     visible texts and their bounds (uiautomator)
#   tap <text>             tap the first visible element whose text contains <text>
#   crashes                FATAL EXCEPTION lines of the logcat since the last `smoke`
#
# Settings (environment): ERI_LAB_OUT (required for shot/smoke), ERI_LAB_SCRATCH (APK download dir, default a temp dir),
# ERI_LAB_IMAGE (default budtmo/docker-android:emulator_14.0; the apps need Android 12 or later),
# ERI_LAB_NETWORK (default `none`: a docker network name to reach a throwaway server), ERI_LAB_RAM_MB (4096), ERI_LAB_CORES (4).
# Rules of the host: one emulator at a time, `nice`, no real credentials, the container is named tmp-eri-emulator and is
# started with --rm. The apps sign in over https only: a test server needs a CA trusted by the emulator (see docs/dev/emulator-lab.md).
set -euo pipefail

NAME=tmp-eri-emulator
IMAGE=${ERI_LAB_IMAGE:-budtmo/docker-android:emulator_14.0}
NET=${ERI_LAB_NETWORK:-none}
RAM=${ERI_LAB_RAM_MB:-4096}
CORES=${ERI_LAB_CORES:-4}
REPO=${ERI_LAB_REPO:-enricof64/eri}
SCRATCH=${ERI_LAB_SCRATCH:-${TMPDIR:-/tmp}/eri-emulator-lab}

adb() { docker exec "$NAME" adb "$@"; }
need_out() { [ -n "${ERI_LAB_OUT:-}" ] || { echo "set ERI_LAB_OUT to a directory for screenshots" >&2; exit 2; }; mkdir -p "$ERI_LAB_OUT"; }

ui_nodes() {
  adb shell uiautomator dump /sdcard/u.xml >/dev/null 2>&1 || true
  adb exec-out cat /sdcard/u.xml | python3 -I -c '
import sys, re
x = sys.stdin.read()
for m in re.finditer(r"<node[^>]*?text=\"([^\"]*)\"[^>]*?content-desc=\"([^\"]*)\"[^>]*?bounds=\"\[(\d+),(\d+)\]\[(\d+),(\d+)\]\"", x):
    t, d, a, b, c, e = m.groups()
    if t or d:
        print((int(a) + int(c)) // 2, (int(b) + int(e)) // 2, repr(t or d))
'
}

cmd=${1:-}; shift || true
case "$cmd" in
  up)
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    nice -n 10 docker run -d --rm --name "$NAME" --device /dev/kvm --cpus "$CORES" --cpu-shares 128 --memory 6g \
      --network "$NET" -e EMULATOR_DEVICE="Samsung Galaxy S10" -e WEB_VNC=false \
      -e EMULATOR_ADDITIONAL_ARGS="-no-window -memory $RAM -cores $CORES -no-boot-anim -no-audio -camera-back virtualscene -camera-front emulated" \
      "$IMAGE" >/dev/null
    timeout 400 bash -c "until [ \"\$(docker exec $NAME adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')\" = 1 ]; do sleep 5; done" \
      || { echo "the emulator did not boot in 400 s" >&2; exit 1; }
    echo "booted: Android API $(adb shell getprop ro.build.version.sdk | tr -d '\r')"
    ;;
  down)
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    ;;
  release)
    mkdir -p "$SCRATCH"
    for tag in "$@"; do
      d="$SCRATCH/$tag"; mkdir -p "$d"
      gh release download "$tag" -R "$REPO" -D "$d" -p '*.apk' -p SHA256SUMS --clobber
      (cd "$d" && sha256sum -c --ignore-missing SHA256SUMS)
      ls "$d"/*.apk
    done
    ;;
  install)
    for f in "$@"; do
      docker cp "$f" "$NAME:/tmp/$(basename "$f")"
      adb install -r "/tmp/$(basename "$f")"
    done
    ;;
  smoke)
    need_out
    pkg=${1:?package}
    adb logcat -c
    adb shell monkey -p "$pkg" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
    timeout 60 bash -c 'sleep 9'
    adb exec-out screencap -p > "$ERI_LAB_OUT/smoke-$pkg.png"
    ui_nodes | head -25
    n=$(adb logcat -d | grep -c 'FATAL EXCEPTION' || true)
    echo "crashes in logcat: $n (screenshot: $ERI_LAB_OUT/smoke-$pkg.png)"
    adb shell am force-stop "$pkg"
    [ "$n" = 0 ]
    ;;
  revoke) adb shell pm revoke "${1:?package}" "${2:?permission}" ;;
  shot) need_out; adb exec-out screencap -p > "$ERI_LAB_OUT/${1:?name}.png" ;;
  ui) ui_nodes ;;
  tap)
    t=${1:?text}
    xy=$(ui_nodes | python3 -I -c '
import sys
t = sys.argv[1].lower()
for line in sys.stdin:
    x, y, s = line.split(" ", 2)
    if t in s.lower():
        print(x, y); break
' "$t")
    [ -n "$xy" ] || { echo "no element with text: $t" >&2; exit 1; }
    # shellcheck disable=SC2086
    adb shell input tap $xy
    ;;
  crashes) adb logcat -d | grep -E 'FATAL EXCEPTION|SecurityException' | head -20 ;;
  *) sed -n 3,25p "$0"; exit 2 ;;
esac
