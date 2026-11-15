"""Host side: build the three prompts per task, ask the local vision model, write answers.json.
usage: run_eval.py PREP_DIR ANSWERS_JSON [BASE_URL] [MODEL]   (worker.py act then scores the answers)
Images are prepared the way brain-assist/assist/vision.py does it: long side > 1024 -> 896 px wide JPEG q80."""
import base64, io, json, re, sys, time, urllib.request
from pathlib import Path
from PIL import Image
import render

PREP, OUT = Path(sys.argv[1]), Path(sys.argv[2])
BASE = sys.argv[3] if len(sys.argv) > 3 else "http://localhost:9292/v1"
MODEL = sys.argv[4] if len(sys.argv) > 4 else "qwen38-27b"
TASKS = json.loads((Path(__file__).parent / "tasks.json").read_text())
STATS = []


def jpeg896(im):
    if max(im.size) > 1024:
        im = im.resize((896, round(im.height * 896 / im.width)), Image.LANCZOS)
    b = io.BytesIO(); im.convert("RGB").save(b, "JPEG", quality=80)
    return b.getvalue(), im.size


def ask(prompt, jpg=None):
    content = [{"type": "text", "text": prompt}]            # instruction BEFORE the image
    if jpg:
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpg).decode()}})
    body = {"model": MODEL, "messages": [{"role": "user", "content": content}], "temperature": 0, "max_tokens": 40,
            "chat_template_kwargs": {"enable_thinking": False}}
    t0 = time.perf_counter()
    req = urllib.request.Request(BASE + "/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    r = json.load(urllib.request.urlopen(req, timeout=120))
    dt = time.perf_counter() - t0
    STATS.append(dt)
    txt = r["choices"][0]["message"]["content"] or ""
    m = re.search(r"\{.*?\}", txt, re.S)
    try:
        val = json.loads(m.group(0)) if m else {}
    except ValueError:
        val = {}
    return val, {"s": round(dt, 2), "prompt_tokens": r["usage"]["prompt_tokens"], "out_tokens": r["usage"]["completion_tokens"],
                 "bytes": len(jpg) if jpg else 0}


def dom_text(dom):
    lines = []
    for e in dom["elements"]:
        s = f"[{e['ref']}] {e.get('role') or e['tag']} «{e.get('name') or ''}»"
        if e.get("frame"): s += " [in frame]"
        lines.append(s)
    return ("Interactive elements:\n" + "\n".join(lines) if lines else "No interactive elements found.") + \
           "\nVisible text:\n" + (dom["text"] or "")


ans, cost = {}, {}
for t in TASKS:
    d = PREP / t["id"]; png = (d / "plain.png").read_bytes()
    marks = json.loads((d / "marks.json").read_text()); dom = json.loads((d / "dom.json").read_text())
    a, c = {}, {}
    plain = Image.open(io.BytesIO(png)); sx = plain.width / 1280
    # A: coordinates only
    jpg, (w, h) = jpeg896(plain)
    v, c["coords"] = ask(f'You control a web browser. The screenshot is {w}x{h} pixels. Task: {t["text"]} '
                         'Reply ONLY with JSON {"x": int, "y": int}: the pixel to click, in this screenshot\'s coordinates.', jpg)
    if isinstance(v.get("x"), (int, float)) and isinstance(v.get("y"), (int, float)):
        a["coords"] = {"kind": "xy", "x": v["x"] * 1280 / w, "y": v["y"] * 1280 / w}
    jpg_plain, (w, h) = jpg, (w, h)
    jpg = jpg_plain
    # A2: coordinates in the model's own grounding convention (Qwen-VL family: 0-1000 relative), found by A's failure
    v, c["coords_norm"] = ask(f'You control a web browser. Task: {t["text"]} Reply ONLY with JSON {{"x": int, "y": int}}: the point '
                              'to click, as relative coordinates from 0 to 1000 (0,0 = top-left, 1000,1000 = bottom-right of the screenshot).', jpg)
    if isinstance(v.get("x"), (int, float)) and isinstance(v.get("y"), (int, float)):
        a["coords_norm"] = {"kind": "xy", "x": v["x"] * 1280 / 1000, "y": v["y"] * 800 / 1000}
    # B: marks (DOM-derived), or two-level grid when the page is a canvas with no DOM marks
    if marks["marks"]:
        im = render.render(png, marks["marks"], sx, font_px=18); jpg, _ = jpeg896(im)
        v, c["marks"] = ask(f'You control a web browser. Interactive elements are outlined and tagged with a numbered badge. '
                            f'Task: {t["text"]} Reply ONLY with JSON {{"mark": n}}: the badge number of the element to click, '
                            'or {"mark": null} if no badge fits.', jpg)
        if isinstance(v.get("mark"), int): a["marks"] = {"kind": "mark", "n": v["mark"]}
        # B2: the same marked image + the marks' names as text (what the DOM knows, for the cases the picture cannot settle)
        names = "\n".join(f"{x['n']}: {x['name'] or '(no name)'}" for x in marks["marks"])
        v, c["marks_text"] = ask(f'You control a web browser. Interactive elements are outlined and tagged with a numbered badge. '
                                 f'Their DOM names:\n{names}\nTask: {t["text"]} Reply ONLY with JSON {{"mark": n}}: the badge number '
                                 'of the element to click, or {"mark": null} if no badge fits.', jpg)
        if isinstance(v.get("mark"), int): a["marks_text"] = {"kind": "mark", "n": v["mark"]}
    elif marks["canvases"]:
        im, cells = render.grid(png, [0, 0, 1280, 800], 8, 5, sx, font_px=22); jpg, _ = jpeg896(im)
        v, c1 = ask(f'You control a web browser. The page is a canvas with no DOM; a labelled grid is drawn over it. '
                    f'Task: {t["text"]} Reply ONLY with JSON {{"cell": "A1"}}: the grid cell that contains the target.', jpg)
        cell = cells.get(str(v.get("cell")).upper())
        if cell:
            cx, cy, cw, ch = cell; box = (int((cx - cw / 2) * sx), int((cy - ch / 2) * sx), int((cx + cw / 2) * sx), int((cy + ch / 2) * sx))
            crop = plain.crop(box).resize((640, 640), Image.LANCZOS); b = io.BytesIO(); crop.save(b, "PNG")
            im2, sub = render.grid(b.getvalue(), [0, 0, 640, 640], 4, 4, 1.0, font_px=28); jpg2, _ = jpeg896(im2)
            v2, c2 = ask(f'This is a zoomed crop of the page. Task: {t["text"]} Reply ONLY with JSON {{"cell": "A1"}}: '
                         'the grid cell that is on the target.', jpg2)
            s = sub.get(str(v2.get("cell")).upper())
            if s:
                a["marks"] = {"kind": "xy", "x": cx - cw / 2 + s[0] * cw / 640, "y": cy - ch / 2 + s[1] * ch / 640}
            c["marks"] = {k: c1[k] + c2[k] for k in c1}
        else:
            c["marks"] = c1
    # C: DOM / accessibility reading only (the real snapshot script), text-only call
    v, c["dom"] = ask(f'You control a web browser. Here is the page as text.\n{dom_text(dom)}\n\nTask: {t["text"]} '
                      'Reply ONLY with JSON {"ref": n}: the [number] of the element to click, or {"ref": null} if none fits.')
    if isinstance(v.get("ref"), int): a["dom"] = {"kind": "dom", "ref": v["ref"]}
    ans[t["id"]] = a; cost[t["id"]] = c
    print(t["id"], {k: (x.get("n") or x.get("ref") or (round(x["x"]), round(x["y"]))) for k, x in a.items()}, {k: v["s"] for k, v in c.items()}, flush=True)
OUT.write_text(json.dumps(ans, indent=1)); OUT.with_suffix(".cost.json").write_text(json.dumps(cost, indent=1))
