"""Set-of-Marks, drawing side: badges and grids on a screenshot (Pillow only)."""
import io
from PIL import Image, ImageDraw, ImageFont

COLORS = [(230, 30, 30), (20, 110, 230), (20, 150, 60), (200, 90, 0), (150, 40, 200), (0, 140, 150)]


def _font(sz):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(p, sz)
        except OSError:
            pass
    return ImageFont.load_default(size=sz)


def render(png: bytes, marks, scale: float, labels=None, font_px=15):
    """Draw outlines + number badges on the screenshot. scale = screenshot px per CSS px.
    Badges avoid each other (4 candidate corners); the box outline keeps the mark's identity."""
    im = Image.open(io.BytesIO(png)).convert("RGB")
    d = ImageDraw.Draw(im); f = _font(font_px); placed = []
    for i, m in enumerate(marks):
        x, y, w, h = [v * scale for v in m["bbox"]]
        col = COLORS[i % len(COLORS)]
        d.rectangle([x, y, x + w, y + h], outline=col, width=2)
        t = str(labels[i] if labels else m["n"])
        tw = d.textlength(t, font=f); bw, bh = tw + 8, font_px + 6
        small = h < bh + 4 or w < bw + 4      # a badge bigger than its target must sit BESIDE it, centred on it,
        cy = y + h / 2 - bh / 2               # or it reads as belonging to the neighbouring row
        cands = ((x - bw - 1, cy), (x + w + 1, cy), (x, y - bh), (x, y + h)) if small else \
                ((x, y - bh), (x, y), (x + w - bw, y), (x, y + h - bh), (x + w, y), (x - bw, y))
        for bx, by in cands:
            r = (bx, by, bx + bw, by + bh)
            if r[0] >= 0 and r[1] >= 0 and r[2] <= im.width and r[3] <= im.height and \
               not any(r[0] < p[2] and p[0] < r[2] and r[1] < p[3] and p[1] < r[3] for p in placed):
                break
        placed.append(r)
        d.rectangle(r, fill=col); d.text((r[0] + 4, r[1] + 2), t, fill=(255, 255, 255), font=f)
    return im


def grid(png: bytes, region, cols, rows, scale: float, font_px=20):
    """Canvas/Flash-style UIs have no DOM to mark: overlay a labelled grid on `region` (CSS px x,y,w,h).
    Labels A1.. (column letter, row number). Returns image + cell centres in CSS px."""
    im = Image.open(io.BytesIO(png)).convert("RGB"); d = ImageDraw.Draw(im); f = _font(font_px)
    rx, ry, rw, rh = region; cells = {}
    for c in range(cols):
        for r in range(rows):
            x0, y0 = rx + rw * c / cols, ry + rh * r / rows; x1, y1 = rx + rw * (c + 1) / cols, ry + rh * (r + 1) / rows
            lab = f"{chr(65 + c)}{r + 1}"
            d.rectangle([x0 * scale, y0 * scale, x1 * scale, y1 * scale], outline=(230, 30, 30), width=1)
            d.text((x0 * scale + 3, y0 * scale + 1), lab, fill=(230, 30, 30), font=f)
            cells[lab] = [(x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0]
    return im, cells
