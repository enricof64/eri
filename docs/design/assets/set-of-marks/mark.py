"""Set-of-Marks, browser side: find the marks. No page is modified except one random data attribute per
marked element. Needs only Playwright (the drawing is render.py, Pillow)."""
import secrets
from pathlib import Path

JS = (Path(__file__).parent / "som.js").read_text()


async def _offset(frame):
    """Top-left of a frame's content in main-frame viewport coordinates."""
    if frame.parent_frame is None:
        return 0.0, 0.0
    fe = await frame.frame_element()
    bb = await fe.bounding_box()
    cl = await fe.evaluate("e => [e.clientLeft, e.clientTop]")
    return bb["x"] + cl[0], bb["y"] + cl[1]  # bounding_box() is already relative to the main frame viewport


async def collect(page, attr=None, max_frames=12):
    """Marks for the visible viewport, numbered 1..N across frames. bbox/pt in main-viewport CSS px."""
    attr = attr or "data-som-" + secrets.token_hex(6)
    marks, n, canvases = [], 1, []
    for fr in page.frames[:max_frames]:
        try:
            r = await fr.evaluate(JS, {"attr": attr, "start": n})
            ox, oy = await _offset(fr)
        except Exception:
            continue  # detached frame
        for m in r["items"]:
            b = m["bbox"]; m["bbox"] = [b[0] + ox, b[1] + oy, b[2], b[3]]
            m["pt"] = [m["pt"][0] + ox, m["pt"][1] + oy]
            m["frame"] = page.frames.index(fr)
            marks.append(m)
        canvases += [[c[0] + ox, c[1] + oy, c[2], c[3]] for c in r["canvases"]]
        n = r["next"]
    return {"attr": attr, "marks": marks, "canvases": canvases}
