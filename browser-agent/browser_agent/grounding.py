# SPDX-License-Identifier: AGPL-3.0-only
"""Pure coordinate arithmetic of the visual fallback (SPEC §223).

The vision model answers a point on the screenshot IT saw, in its own
convention. Two are supported:

- `rel1000`: 0..1000 over the width/height of the picture (the Qwen-VL family;
  measured 15/15 on the synthetic hostile pages, docs/design/2026-11-15-
  vision-action-set-of-marks.md). The picture is the whole viewport, so the
  device pixel ratio and the 896 px downscale cancel out;
- `px`: pixels of the picture sent to the model (`image_w` x `image_h`).

`view` is what the page said when the screenshot was taken (`vw`, `vh` CSS
pixels of the viewport, `dpr`, `sx`, `sy` the scroll). The result of
`to_client` is a CLIENT point (what `elementFromPoint` takes: never add the
scroll before a hit test). If the page scrolled or was resized since, the
point is moved to the new scroll, or refused when it is no longer on screen.
"""
from __future__ import annotations

import math
from typing import Dict, Optional, Tuple

CONVENTIONS = ("rel1000", "px")


def _num(v, name: str, lo: float = -1e9, hi: float = 1e9) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} is not a number")
    if not math.isfinite(f) or not lo <= f <= hi:
        raise ValueError(f"{name} out of range")
    return f


def clean_view(view: Dict) -> Dict[str, float]:
    if not isinstance(view, dict):
        raise ValueError("view missing")
    return {"vw": _num(view.get("vw"), "vw", 1, 20000), "vh": _num(view.get("vh"), "vh", 1, 20000),
            "dpr": _num(view.get("dpr", 1), "dpr", 0.1, 10),
            "sx": _num(view.get("sx", 0), "sx", -1e7, 1e7), "sy": _num(view.get("sy", 0), "sy", -1e7, 1e7)}


def to_client(x, y, convention: str, view: Dict, image_w: float = 0, image_h: float = 0) -> Tuple[float, float]:
    """The model's point -> CSS pixels in the viewport at screenshot time."""
    v = clean_view(view)
    if convention == "rel1000":
        fx, fy = _num(x, "x", 0, 1000) / 1000.0, _num(y, "y", 0, 1000) / 1000.0
    elif convention == "px":
        iw, ih = _num(image_w, "image_w", 1, 20000), _num(image_h, "image_h", 1, 20000)
        fx, fy = _num(x, "x", 0, iw) / iw, _num(y, "y", 0, ih) / ih
    else:
        raise ValueError("unknown convention")
    # the last pixel row/column is still inside the viewport
    return min(fx * v["vw"], v["vw"] - 1), min(fy * v["vh"], v["vh"] - 1)


def to_current(cx: float, cy: float, then: Dict, now: Dict) -> Optional[Tuple[float, float]]:
    """The same spot of the PAGE in the viewport as it is now, or None when
    the viewport changed size or the spot scrolled out of it."""
    a, b = clean_view(then), clean_view(now)
    if abs(a["vw"] - b["vw"]) > 1 or abs(a["vh"] - b["vh"]) > 1:
        return None
    nx, ny = cx + a["sx"] - b["sx"], cy + a["sy"] - b["sy"]
    if not (0 <= nx < b["vw"] and 0 <= ny < b["vh"]):
        return None
    return nx, ny
