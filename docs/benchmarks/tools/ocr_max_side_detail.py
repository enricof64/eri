# SPDX-License-Identifier: AGPL-3.0-only
"""Per-image numbers (no names, no text): orientation, size, conf and CER per variant."""
import json
import os
import sys

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ocr_max_side import cer, token_f1  # noqa: E402

out, imgs = sys.argv[1], sys.argv[2]
runs = {json.load(open(os.path.join(out, f)))["variant"]: json.load(open(os.path.join(out, f)))
        for f in os.listdir(out) if f.endswith(".json")}
rows = {v: {r["i"]: r for r in run["rows"]} for v, run in runs.items()}
files = sorted(os.listdir(imgs))
V = ["noise", "cap3000", "cap2500", "cap2000"]
print("i  side  orient chars_o conf_o | " + " | ".join(f"{v}:cer/f1/conf" for v in V))
agg = {v: {"cer": [], "f1": []} for v in V}
agg_noise_on = {v: [] for v in V}
for i, f in enumerate(files):
    with Image.open(os.path.join(imgs, f)) as im:
        side = max(im.size)
        try:
            o = im.getexif().get(0x0112, 1)
        except Exception:  # noqa: BLE001
            o = "?"
    ref = rows["orig"][i]["text"]
    cells = []
    for v in V:
        r = rows[v][i]
        c, t = cer(ref, r["text"]), token_f1(ref, r["text"])
        cells.append(f"{c:.3f}/{t:.3f}/{r['conf']:.3f}")
        if v.startswith("cap") and r.get("resized_to"):
            agg[v]["cer"].append(c)
            agg_noise_on[v].append(cer(ref, rows["noise"][i]["text"]))
    print(f"{i:02d} {side:5d} {o!s:>3} {len(ref):6d} {rows['orig'][i]['conf']:.3f} | " + " | ".join(cells))
for v in V[1:]:
    a, b = agg[v]["cer"], agg_noise_on[v]
    print(v, "resized n=", len(a), "mean CER cap=", round(sum(a) / len(a), 4), "mean CER noise on same images=",
          round(sum(b) / len(b), 4))
