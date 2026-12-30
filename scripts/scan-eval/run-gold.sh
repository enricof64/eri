#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Runner for the PRIVATE scanner corpus (photos of real documents, kept outside git).
# Design: docs/dev/eri-files-scanner.md, section "Private corpus runner".
#
#   ERI_SCAN_CORPUS=/path/to/corpus scripts/scan-eval/run-gold.sh [--check] [--device SERIAL] [--out DIR]
#
# Corpus layout (never inside the repository):
#   $ERI_SCAN_CORPUS/photos/<case>.jpg
#   $ERI_SCAN_CORPUS/manifest.json   {"images": [{"file": "<case>.jpg", "truth": [x0,y0,x1,y1,x2,y2,x3,y3]}]}
#                                    truth = corners TL,TR,BR,BL in pixels of the upright photo
# truth is optional per photo: a photo without it still counts for detection, flag rate and latency, not for IoU.
# --check only validates the corpus on the host (no device needed): the folder is outside any git working tree (symlinks resolved),
# every listed photo exists and is a readable JPEG or PNG, each truth has 8 numbers inside the photo (EXIF-upright size), forms a convex
# quadrilateral of a sensible size in TL,TR,BR,BL order, and no photo is listed twice. It prints counts only, never a file name.
# A full run pushes the corpus to /data/local/tmp/eri-scan-gold on a phone with an instrumentation build of :core:scanengine
# (OpenCV runs on a phone, not on the JVM), pulls results.json, and prints aggregates only: detection rate, median and p90 IoU,
# share of cases at or above 0.9, flagged-for-check rate, ms per photo. Per-case numbers and overlays stay in $OUT (private).
# IoU statistics count a miss as 0 ("p90" is the IoU that 90% of the cases reach: the lower tail).
# Gates from the plan: detection >= 0.95, median IoU >= 0.9, no case worse than 0.05 against the previous run.
# How to build the corpus from the folder "Scanner prova" of ERI Files: docs/dev/eri-files-scanner.md, "Private corpus runner".
set -euo pipefail
CHECK=0; DEVICE=""; OUT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --check) CHECK=1; shift ;;
    --device) DEVICE="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
CORPUS="${ERI_SCAN_CORPUS:?set ERI_SCAN_CORPUS to the private corpus folder}"
[ -d "$CORPUS" ] || { echo "no such folder: $CORPUS" >&2; exit 2; }
# the folder must not be inside ANY git working tree (checked from the folder itself, not from where the script runs)
if git -C "$CORPUS" rev-parse --show-toplevel >/dev/null 2>&1; then echo "refusing: the corpus must live outside any git repository" >&2; exit 2; fi
case "$(cd "$CORPUS" && pwd -P)" in "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"/*) echo "refusing: the corpus must live outside the repository" >&2; exit 2 ;; esac
python3 - "$CORPUS" <<'PY'
import json, os, struct, sys
root = sys.argv[1]

def size_and_orientation(path):
    """(width, height) of the UPRIGHT image (EXIF orientation applied) for JPEG and PNG; None if unreadable."""
    with open(path, "rb") as f:
        d = f.read()
    if d[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", d[16:24])
    if d[:2] != b"\xff\xd8":
        return None
    i, orient, wh = 2, 1, None
    while i + 4 <= len(d):
        if d[i] != 0xFF:
            i += 1
            continue
        m = d[i + 1]
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        ln = struct.unpack(">H", d[i + 2:i + 4])[0]
        seg = d[i + 4:i + 2 + ln]
        if m == 0xE1 and seg[:6] == b"Exif\x00\x00":
            t = seg[6:]
            end = "<" if t[:2] == b"II" else ">"
            off = struct.unpack(end + "I", t[4:8])[0]
            n = struct.unpack(end + "H", t[off:off + 2])[0]
            for k in range(n):
                e = t[off + 2 + 12 * k: off + 14 + 12 * k]
                if len(e) == 12 and struct.unpack(end + "H", e[:2])[0] == 0x0112:
                    orient = struct.unpack(end + "H", e[8:10])[0]
        if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack(">HH", seg[1:5])
            wh = (w, h)
            break
        i += 2 + ln
    if wh is None:
        return None
    return (wh[1], wh[0]) if orient in (5, 6, 7, 8) else wh

def convex_ok(t, w, h):
    p = [(t[0], t[1]), (t[2], t[3]), (t[4], t[5]), (t[6], t[7])]
    sign = 0
    for k in range(4):
        a, b, c = p[k], p[(k + 1) % 4], p[(k + 2) % 4]
        cr = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        if cr == 0:
            return False
        s = 1 if cr > 0 else -1
        if sign and s != sign:
            return False
        sign = s
    area = abs(sum(p[k][0] * p[(k + 1) % 4][1] - p[(k + 1) % 4][0] * p[k][1] for k in range(4))) / 2
    return sign > 0 and 0.05 * w * h <= area <= 1.05 * w * h   # clockwise on screen (y down), 5%..105% of the photo

m = json.load(open(os.path.join(root, "manifest.json")))["images"]
names = [e["file"] for e in m]
dup = len(names) - len(set(names))
missing, unreadable, bad, outside, notconvex = 0, 0, 0, 0, 0
for e in m:
    path = os.path.join(root, "photos", e["file"])
    if not os.path.isfile(path):
        missing += 1
        continue
    sz = size_and_orientation(path)
    if sz is None:
        unreadable += 1
        continue
    if "truth" in e:
        t = e["truth"]
        if len(t) != 8 or not all(isinstance(v, (int, float)) for v in t):
            bad += 1
            continue
        if not all(0 <= t[k] <= sz[0] for k in (0, 2, 4, 6)) or not all(0 <= t[k] <= sz[1] for k in (1, 3, 5, 7)):
            outside += 1
        elif not convex_ok(t, sz[0], sz[1]):
            notconvex += 1
print(f"cases: {len(m)}  with truth: {sum('truth' in e for e in m)}  duplicates: {dup}  missing photos: {missing}  unreadable: {unreadable}  bad truth: {bad}  truth outside photo: {outside}  truth not a clockwise convex quad: {notconvex}")
sys.exit(1 if missing or unreadable or bad or outside or notconvex or dup or not m else 0)
PY
[ "$CHECK" = 1 ] && exit 0
ADB="adb${DEVICE:+ -s $DEVICE}"
OUT="${OUT:-$CORPUS/results/run-$(date +%Y%m%d-%H%M%S)}"; mkdir -p "$OUT"
$ADB shell rm -rf /data/local/tmp/eri-scan-gold
$ADB push "$CORPUS" /data/local/tmp/eri-scan-gold >/dev/null
trap '$ADB shell rm -rf /data/local/tmp/eri-scan-gold' EXIT   # the photos never stay on the phone, even when the run fails
# the instrumentation runs as the app, not as the shell: it must be able to read the photos and write results.json
$ADB shell chmod -R a+rwX /data/local/tmp/eri-scan-gold
# GoldCorpusEval (core/scanengine/src/androidTest) reads the folder above, runs ScanPipeline.detectQuad and CaptureRefine.refine per photo,
# scores with QuadIou, writes /data/local/tmp/eri-scan-gold/results.json and prints the aggregate line only. Build the two APKs first:
#   ./gradlew :core:scanengine:assembleDebugAndroidTest   (installs with: adb install -r <apk>; see the doc)
$ADB shell am instrument -w -e corpus /data/local/tmp/eri-scan-gold io.github.enricof64.eri.core.scanengine.test/io.github.enricof64.eri.scanengine.GoldCorpusEval | grep -E "gold|INSTRUMENTATION_CODE" || true
$ADB pull /data/local/tmp/eri-scan-gold/results.json "$OUT/results.json" >/dev/null
python3 - "$OUT/results.json" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))
print(r["aggregate"])
PY
