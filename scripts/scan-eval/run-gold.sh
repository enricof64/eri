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
# --check only validates the corpus (counts, every file present, truth shape) and needs no device.
# A full run pushes the corpus to /data/local/tmp/eri-scan-gold on a phone with an instrumentation build of :core:scanengine
# (OpenCV runs on a phone, not on the JVM), pulls results.json, and prints aggregates only: detection rate, median and p90 IoU,
# share of cases at or above 0.9, flagged-for-check rate, ms per photo. Per-case numbers and overlays stay in $OUT (private).
# Gates from the plan: detection >= 0.95, median IoU >= 0.9, no case worse than 0.05 against the previous run.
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
case "$(cd "$CORPUS" && pwd)" in "$(git rev-parse --show-toplevel)"/*) echo "refusing: the corpus must live outside the repository" >&2; exit 2 ;; esac
python3 - "$CORPUS" <<'PY'
import json, os, sys
root = sys.argv[1]
m = json.load(open(os.path.join(root, "manifest.json")))["images"]
missing = [e["file"] for e in m if not os.path.isfile(os.path.join(root, "photos", e["file"]))]
bad = [e["file"] for e in m if "truth" in e and len(e["truth"]) != 8]
print(f"cases: {len(m)}  with truth: {sum('truth' in e for e in m)}  missing photos: {len(missing)}  bad truth: {len(bad)}")
sys.exit(1 if missing or bad else 0)
PY
[ "$CHECK" = 1 ] && exit 0
ADB="adb${DEVICE:+ -s $DEVICE}"
OUT="${OUT:-$CORPUS/results/run-$(date +%Y%m%d-%H%M%S)}"; mkdir -p "$OUT"
$ADB shell rm -rf /data/local/tmp/eri-scan-gold
$ADB push "$CORPUS" /data/local/tmp/eri-scan-gold >/dev/null
# The instrumentation class (GoldCorpusEval) is not in the repository yet: it reads the folder above, runs ScanPipeline.detectQuad and
# CaptureRefine.refine per photo, scores with QuadIou, and writes /data/local/tmp/eri-scan-gold/results.json (aggregates + per case).
$ADB shell am instrument -w -e class io.github.enricof64.eri.scanengine.GoldCorpusEval io.github.enricof64.eri.core.scanengine.test/androidx.test.runner.AndroidJUnitRunner
$ADB pull /data/local/tmp/eri-scan-gold/results.json "$OUT/results.json" >/dev/null
python3 - "$OUT/results.json" <<'PY'
import json, statistics, sys
r = json.load(open(sys.argv[1]))["cases"]
ious = [c["iou"] for c in r if c.get("iou") is not None]
det = len(ious) / max(1, len(r))
ious.sort()
print(f"detection {det:.3f}  median IoU {statistics.median(ious):.3f}  p90 {ious[int(0.1*len(ious))]:.3f}  >=0.9: {sum(i>=0.9 for i in ious)}/{len(r)}  ms/photo {statistics.mean(c['ms'] for c in r):.0f}")
PY
