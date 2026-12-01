# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic Outlook .msg fixtures (OLE compound files with MAPI property
streams, MS-OXMSG). Written with extract-msg's OleWriter at fixture-creation
time only; the files contain nothing but the synthetic text below."""
import struct, sys, datetime as dt
import compressed_rtf
from extract_msg import OleWriter
out = sys.argv[1]

def u(s): return s.encode("utf-16-le")
def props(header_len, entries):
    """entries: list of (tag, ptype, 8-byte value)"""
    b = b"\0" * header_len
    for tag, ptype, val in entries:
        b += struct.pack("<HHI", ptype, tag, 6) + val
    return b
def filetime(d): return struct.pack("<Q", int((d - dt.datetime(1601, 1, 1, tzinfo=dt.timezone.utc)).total_seconds() * 10_000_000))
def long(v): return struct.pack("<iI", v, 0)
SENT = dt.datetime(2024, 3, 15, 9, 30, tzinfo=dt.timezone.utc)

def build(path, top, recips, top_props):
    w = OleWriter()
    w.addEntry("__properties_version1.0", data=props(32, top_props))
    for name, data in top.items():
        w.addEntry(f"__substg1.0_{name}", data=data)
    for i, (rname, raddr, rtype) in enumerate(recips):
        st = f"__recip_version1.0_#{i:08X}"
        w.addEntry(st, storage=True)
        w.addEntry(f"{st}/__properties_version1.0", data=props(8, [(0x0C15, 0x0003, long(rtype))]))
        w.addEntry(f"{st}/__substg1.0_3001001F", data=u(rname))
        w.addEntry(f"{st}/__substg1.0_39FE001F", data=u(raddr))
    w.write(path)

# 1. Unicode properties, plain-text body, To + Cc, sent date
build(f"{out}/plain_unicode.msg", {
    "0037001F": u("Verbale riunione: però è già approvato"),
    "0C1A001F": u("Maria Bianchi"), "5D01001F": u("maria.bianchi@example.org"),
    "0E04001F": u("Luca Verdi"), "1000001F": u("Ciao Luca,\r\nil verbale è approvato; la città ospiterà l'evento a maggio.\r\nMaria"),
}, [("Luca Verdi", "luca.verdi@example.org", 1), ("Anna Neri", "anna.neri@example.org", 2)],
   [(0x0039, 0x0040, filetime(SENT))])

# 2. 8-bit (PT_STRING8) properties in cp1252, HTML body only
build(f"{out}/ansi_html.msg", {
    "0037001E": "Fattura n. 42 – scadenza".encode("cp1252"),
    "0C1A001E": "Ufficio Contabilità".encode("cp1252"), "0C1F001E": b"contabilita@example.org",
    "10130102": "<html><head><style>p{color:red}</style></head><body><p>Gentile cliente,</p><p>la fattura <b>n. 42</b> scade il 30 aprile.</p><table><tr><td>Importo</td><td>1.234,00 €</td></tr></table></body></html>".encode("utf-8"),
}, [("Cliente Rossi", "rossi@example.org", 1)],
   [(0x0039, 0x0040, filetime(SENT)), (0x3FFD, 0x0003, long(1252))])

# 3. Compressed RTF body only (old Outlook / rich-text mails)
rtf = rb"{\rtf1\ansi\ansicpg1252\deff0{\fonttbl{\f0 Calibri;}}\f0 Promemoria: consegna del progetto venerd\'ec alle 10.\par Grazie.\par}"
build(f"{out}/rtf_only.msg", {
    "0037001F": u("Promemoria consegna"), "0C1A001F": u("Paolo Gialli"), "5D01001F": u("paolo@example.org"),
    "10090102": compressed_rtf.compress(rtf, compressed=True),
}, [("Team", "team@example.org", 1)], [(0x0039, 0x0040, filetime(SENT))])
print("ok")
