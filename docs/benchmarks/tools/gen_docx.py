# SPDX-License-Identifier: AGPL-3.0-only
"""Ground-truth fixtures written as DOCX then converted to PDF by LibreOffice
(the same way Word/LibreOffice PDFs in a real corpus are produced)."""
import json, sys
from docx import Document
from docx.shared import Pt
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

out = sys.argv[1]
IT = [
    "La città di Torino è famosa perché ospitò la prima capitale d'Italia; più tardi divenne il cuore dell'industria automobilistica.",
    "Perciò l'università offrì borse di studio a ventitré studenti: però solo così la qualità dell'offerta formativa crebbe davvero.",
    "È necessario verificare l'identità del richiedente, la validità del documento e l'unicità del codice fiscale entro trenta giorni.",
    "Il caffè è servito alle otto; il tè e la cioccolata calda arrivano più tardi, insieme alle brioches e al pane tostato.",
    "Gli efficienti uffici finanziari firmarono l'affidamento: la fiducia fluiva tra le filiali, e il flusso di cassa era sufficiente.",
]
FR = [
    "Le délégué régional a présenté le budget prévisionnel de l'année; les élèves ont célébré la fête à côté de l'église.",
    "Où est la bibliothèque? Près du théâtre, derrière le marché couvert, à droite après la deuxième rue piétonne.",
]
EN = [
    "The official financial efficiency review flagged five affiliated offices; the firm's fluid workflow was the first finding.",
    "Retrieval quality depends on clean text: broken ligatures, lost accents and glued table cells all degrade the embedding.",
]

def two_cols(section, n=2):
    sectPr = section._sectPr
    cols = sectPr.find(qn('w:cols'))
    if cols is None:
        cols = OxmlElement('w:cols'); sectPr.append(cols)
    cols.set(qn('w:num'), str(n)); cols.set(qn('w:space'), '720')

truth = {}

# 1. prose, Italian + accents + ligatures
d = Document(); paras = IT * 3 + FR + EN
for p in paras: d.add_paragraph(p)
d.save(f"{out}/prose_it.docx"); truth["prose_it"] = "\n".join(paras)

# 2. two-column article
d = Document(); two_cols(d.sections[0])
paras = [f"Paragrafo {i+1}. " + IT[i % len(IT)] + " " + EN[i % len(EN)] for i in range(14)]
for p in paras: d.add_paragraph(p)
d.save(f"{out}/twocol.docx"); truth["twocol"] = "\n".join(paras)

# 3. table
d = Document(); d.add_paragraph("Riepilogo spese trimestrali")
rows = [["Voce", "Gennaio", "Febbraio", "Marzo", "Totale"],
        ["Affitto", "850,00", "850,00", "850,00", "2.550,00"],
        ["Elettricità", "72,15", "68,90", "61,40", "202,45"],
        ["Assicurazione", "120,00", "0,00", "0,00", "120,00"],
        ["Spesa alimentare", "412,37", "389,02", "430,11", "1.231,50"],
        ["Trasporti", "35,00", "35,00", "35,00", "105,00"]]
t = d.add_table(rows=len(rows), cols=5); t.style = "Table Grid"
for i, r in enumerate(rows):
    for j, v in enumerate(r): t.cell(i, j).text = v
d.add_paragraph("Totale complessivo: 4.208,95 euro. Pagamento entro il 30 aprile.")
d.save(f"{out}/table.docx")
truth["table"] = "Riepilogo spese trimestrali\n" + "\n".join(" ".join(r) for r in rows) + "\nTotale complessivo: 4.208,95 euro. Pagamento entro il 30 aprile."

json.dump(truth, open(f"{out}/truth_docx.json", "w"), ensure_ascii=False, indent=1)
