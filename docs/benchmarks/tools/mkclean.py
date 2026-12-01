# SPDX-License-Identifier: AGPL-3.0-only
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "mem0-ingest"))
import json, sys
from extractors import pdf as pdf_text
d = sys.argv[1]
for l in sys.argv[2].split(","):
    j = json.load(open(f"{d}/{l}.json"))
    for v in j["docs"].values():
        v["pages"] = [pdf_text.clean(p.replace("\x02", "-\n")) for p in v["pages"]]
    j["lib"] = l + "_c"
    json.dump(j, open(f"{d}/{l}_c.json", "w"))
