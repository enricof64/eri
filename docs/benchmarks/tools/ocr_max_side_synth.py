# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic documents with KNOWN text (ground truth) for the OCR_MAX_SIDE benchmark.

  python ocr_max_side_synth.py <outdir>     -> <outdir>/imgs/*.{png,jpg} + <outdir>/truth.json
  python ocr_max_side_synth.py score <truth.json> <run.json>...

Fictional content only (random Italian words, amounts, dates, codes), seeded.
Pages: A4 scans at 300 and 600 dpi (PNG) and phone-like photos 4000x3000 and
8000x6000 (page slightly rotated, blurred, noisy, JPEG), with body text at
6, 8, 10 and 12 pt.
"""
import io
import json
import os
import random
import sys

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
WORDS = ("fattura importo totale cliente fornitore scadenza pagamento banca conto data codice fiscale "
         "partita iva indirizzo via piazza numero ordine consegna merce prezzo unitario quantita sconto "
         "imposta netto lordo saldo residuo contratto durata canone mensile annuale rinnovo disdetta "
         "polizza assicurazione premio sinistro franchigia massimale certificato medico visita esame "
         "referto ricetta farmaco dose giorni settimana mese anno ufficio sportello protocollo allegato "
         "firma timbro copia originale pagina riepilogo dettaglio voce causale riferimento").split()


def line(rng):
    parts = []
    for _ in range(rng.randint(5, 9)):
        r = rng.random()
        if r < 0.12:
            parts.append(f"{rng.randint(1, 9999)},{rng.randint(0, 99):02d}")
        elif r < 0.2:
            parts.append(f"{rng.randint(1, 28):02d}/{rng.randint(1, 12):02d}/{rng.randint(2019, 2026)}")
        elif r < 0.25:
            parts.append("".join(rng.choice("ABCDEFGHJKLMNPRSTUVZ0123456789") for _ in range(8)))
        else:
            w = rng.choice(WORDS)
            parts.append(w.capitalize() if rng.random() < 0.15 else w)
    return " ".join(parts)


def page(dpi, pt, rng):
    from PIL import Image, ImageDraw, ImageFont
    W, H = int(8.27 * dpi), int(11.69 * dpi)
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    size = max(6, round(pt / 72 * dpi))
    font = ImageFont.truetype(FONT, size)
    margin, y, lines = int(0.8 * dpi), int(0.8 * dpi), []
    while y + size * 1.6 < H - margin and len(lines) < 60:
        t = line(rng)
        if d.textlength(t, font=font) > W - 2 * margin:
            continue
        d.text((margin, y), t, fill=0, font=font)
        lines.append(t)
        y += int(size * 1.6)
    return img, lines


def photo(img, size, rng):
    """The page photographed: on a grey desk, slightly rotated, soft, noisy, JPEG."""
    from PIL import Image, ImageFilter
    import random as _r
    W, H = size
    bg = Image.new("L", (W, H), 110)
    ph = int(H * 0.92)
    pw = int(ph * img.width / img.height)
    p = img.resize((pw, ph), Image.LANCZOS).rotate(rng.uniform(-1.5, 1.5), expand=True, fillcolor=110)
    bg.paste(p, ((W - p.width) // 2, (H - p.height) // 2))
    bg = bg.filter(ImageFilter.GaussianBlur(0.8)).convert("RGB")
    px = bg.load()
    nr = _r.Random(rng.random())
    for _ in range(W * H // 40):
        x, y = nr.randrange(W), nr.randrange(H)
        v = max(0, min(255, px[x, y][0] + nr.randint(-25, 25)))
        px[x, y] = (v, v, v)
    out = io.BytesIO()
    bg.save(out, format="JPEG", quality=85)
    return out.getvalue()


def gen(outdir):
    rng = random.Random(20261015)
    os.makedirs(os.path.join(outdir, "imgs"), exist_ok=True)
    truth, n = {}, 0
    for pt in (6, 8, 10, 12):
        for kind in ("scan300", "scan600", "photo12mp", "photo48mp"):
            dpi = 600 if kind == "scan600" else 300
            img, lines = page(dpi, pt, rng)
            name = f"{n:03d}_{kind}_{pt}pt"
            if kind.startswith("scan"):
                path = os.path.join(outdir, "imgs", name + ".png")
                img.save(path)
            else:
                size = (4000, 3000) if kind == "photo12mp" else (8000, 6000)
                path = os.path.join(outdir, "imgs", name + ".jpg")
                # landscape photo of a portrait page, like holding the phone sideways
                open(path, "wb").write(photo(img, size, rng))
            truth[n] = {"kind": kind, "pt": pt, "text": "\n".join(lines)}
            n += 1
    json.dump(truth, open(os.path.join(outdir, "truth.json"), "w"))
    print(f"{n} synthetic pages")


def score(truth_path, runs):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from ocr_max_side import cer, token_f1
    truth = json.load(open(truth_path))
    res = {}
    for rp in runs:
        r = json.load(open(rp))
        by = {}
        for row in r["rows"]:
            t = truth[str(row["i"])]
            key = (t["kind"], t["pt"])
            by[key] = (cer(t["text"], row.get("text", "")), token_f1(t["text"], row.get("text", "")), row.get("ocr_s"))
        res[r["variant"]] = {"peak_rss_mb": r["peak_rss_mb"], "rows": by}
    variants = list(res)
    keys = sorted(next(iter(res.values()))["rows"])
    print("kind      pt | " + " | ".join(f"{v:>16}" for v in variants) + "    (CER vs truth / token F1)")
    for k in keys:
        print(f"{k[0]:9s} {k[1]:2d} | " + " | ".join(
            f"{res[v]['rows'][k][0]:.4f} / {res[v]['rows'][k][1]:.3f}" for v in variants))
    for v in variants:
        rows = res[v]["rows"].values()
        print(v, "mean CER", round(sum(x[0] for x in rows) / len(rows), 4), "mean F1",
              round(sum(x[1] for x in rows) / len(rows), 4), "ocr s", round(sum(x[2] or 0 for x in rows), 1),
              "peak MiB", res[v]["peak_rss_mb"])


if __name__ == "__main__":
    if sys.argv[1] == "score":
        score(sys.argv[2], sys.argv[3:])
    else:
        gen(sys.argv[1])
