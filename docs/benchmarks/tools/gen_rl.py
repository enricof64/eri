# SPDX-License-Identifier: AGPL-3.0-only
"""Ground-truth fixtures drawn directly with reportlab: forms, slide-like labels,
an OCR'd scan (image + invisible text layer), rotated text, hyphenation."""
import json, sys, io
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
out = sys.argv[1]
pdfmetrics.registerFont(TTFont("DV", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
truth = {}
W, H = A4

# 4. form: label/value pairs laid out at coordinates
c = canvas.Canvas(f"{out}/form.pdf", pagesize=A4); c.setFont("Helvetica", 10)
pairs = [("Cognome", "Rossi"), ("Nome", "Mario"), ("Data di nascita", "12/03/1980"), ("Comune", "Moncalieri"),  # privacy-guard: allow (synthetic form)
         ("Codice fiscale", "RSSMRA80C12F335X"), ("Indirizzo", "Via Po 21"), ("CAP", "10123"), ("Provincia", "TO"),
         ("Telefono", "011 555 0199"), ("Email", "mario.rossi@example.org")]
y = H - 80; lines = []
for i, (k, v) in enumerate(pairs):
    x = 60 if i % 2 == 0 else 320
    c.drawString(x, y, k + ":"); c.drawString(x + 110, y, v)
    lines.append(f"{k}: {v}")
    if i % 2 == 1: y -= 28
c.save(); truth["form"] = "\n".join(lines)

# 5. slide: numbered badges as separate text objects right next to labels
c = canvas.Canvas(f"{out}/slide.pdf", pagesize=(960, 540)); c.setFont("Helvetica", 20)
steps = ["Plan", "Define", "Estimate", "Control", "Close"]
for i, s in enumerate(steps):
    y = 440 - i * 70
    c.circle(390, y + 7, 14); c.drawString(384, y, str(i + 1))
    # label starts 1.5 pt after the badge digit: two text objects, no space glyph
    t = c.beginText(384 + pdfmetrics.stringWidth(str(i + 1), "Helvetica", 20) + 1.5, y); t.setFont("Helvetica", 20); t.textOut(s + " the project scope"); c.drawText(t)
c.save(); truth["slide"] = "\n".join(f"{i+1} {s} the project scope" for i, s in enumerate(steps))

# 6. OCR'd scan: raster image of text + invisible text layer (render mode 3), as Paperless/ocrmypdf produce
from PIL import Image, ImageDraw, ImageFont
txt = ["Verbale di consegna dell'immobile", "Il giorno quindici aprile le parti hanno verificato", "lo stato dei locali, la caldaia e i contatori.",
       "Letture: acqua 1234, gas 5678, elettricità 9012.", "Firmato in data odierna a Moncalieri."]
img = Image.new("L", (1240, 1754), 255); dr = ImageDraw.Draw(img)
fnt = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34)
for i, l in enumerate(txt): dr.text((120, 160 + i * 60), l, font=fnt, fill=0)
b = io.BytesIO(); img.save(b, "PNG"); b.seek(0)
from reportlab.lib.utils import ImageReader
c = canvas.Canvas(f"{out}/scan_ocr.pdf", pagesize=A4)
c.drawImage(ImageReader(b), 0, 0, W, H)
for i, l in enumerate(txt):
    t = c.beginText(120 * W / 1240, H - (160 + i * 60 + 30) * H / 1754); t.setTextRenderMode(3); t.setFont("DV", 34 * W / 1240 * 1.0)
    t.textLine(l); c.drawText(t)
c.save(); truth["scan_ocr"] = "\n".join(txt)

# 7. rotated label + normal paragraph
c = canvas.Canvas(f"{out}/rotated.pdf", pagesize=A4); c.setFont("Helvetica", 12)
c.drawString(80, H - 100, "Allegato tecnico numero tre, pagina unica.")
c.saveState(); c.translate(40, 300); c.rotate(90); c.drawString(0, 0, "Documento riservato uso interno"); c.restoreState()
c.save(); truth["rotated"] = "Allegato tecnico numero tre, pagina unica.\nDocumento riservato uso interno"

# 8. hard hyphenation at line ends (as typeset books do)
c = canvas.Canvas(f"{out}/hyphen.pdf", pagesize=A4); c.setFont("Helvetica", 12)
hy = [("L'amministrazione comunale ha approvato il rendi-", "conto finanziario e la relazione sull'anda-"),
      ("mento della gestione, con particolare atten-", "zione alla manutenzione straordinaria.")]
y = H - 100
for a, b2 in hy:
    c.drawString(80, y, a); y -= 16; c.drawString(80, y, b2); y -= 16
c.save(); truth["hyphen"] = "L'amministrazione comunale ha approvato il rendiconto finanziario e la relazione sull'andamento della gestione, con particolare attenzione alla manutenzione straordinaria."

# 9. typographic ligature glyphs in the text layer (as InDesign/LaTeX emit them)
c = canvas.Canvas(f"{out}/ligature.pdf", pagesize=A4); c.setFont("DV", 12)
lig = ["L'u\ufb03cio \ufb01nanziario ha veri\ufb01cato l'e\ufb03cienza del \ufb02usso di cassa.",
       "The o\ufb03cial \ufb01gures show a\ufb04uent clients and \ufb02exible o\ufb00ers."]
for i, l in enumerate(lig): c.drawString(80, H - 100 - 18 * i, l)
c.save(); truth["ligature"] = "\n".join(lig).replace("\ufb00", "ff").replace("\ufb01", "fi").replace("\ufb02", "fl").replace("\ufb03", "ffi").replace("\ufb04", "ffl")

json.dump(truth, open(f"{out}/truth_rl.json", "w"), ensure_ascii=False, indent=1)
