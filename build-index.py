# SPDX-License-Identifier: AGPL-3.0-only
"""Costruisce graphify-graphs/index.json scandendo i grafi presenti.

Prima l'elenco dei progetti era un dizionario scritto a mano qui dentro, con
etichette, colori e gruppi. Due difetti, e il secondo è quello che conta: un
repo nuovo non compariva finché qualcuno non ricordava di aggiungerlo, e
l'elenco — nomi di clienti compresi — era una fuga di informazioni commerciali
in un file destinato a finire in un repository.

Ora la fonte è la directory: c'è un grafo, c'è una voce. Le etichette e i
colori restano personalizzabili, ma da fuori (`PROJECT_META_JSON`), così le
preferenze locali non stanno nel sorgente.
"""

import json
import os

GRAPHS_DIR = os.getenv("GRAPHS_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "graphify-graphs")
# Base dell'URL del forge per il collegamento "apri il repo". Vuota = nessun link.
FORGE_BASE = os.getenv("GIT_FORGE_BASE", "").rstrip("/")

try:
    PROJECT_META = json.loads(os.getenv("PROJECT_META_JSON", "") or "{}")
except json.JSONDecodeError:
    PROJECT_META = {}

DEFAULT_COLOR = "#6b7280"
DEFAULT_GROUP = "repo"

os.makedirs(GRAPHS_DIR, exist_ok=True)

index = []
for name in sorted(os.listdir(GRAPHS_DIR)):
    if not name.endswith(".json") or name == "index.json":
        continue
    repo_id = name[:-5]
    meta = PROJECT_META.get(repo_id, {})
    nodes = edges = 0
    try:
        with open(os.path.join(GRAPHS_DIR, name)) as f:
            g = json.load(f)
        nodes = len(g.get("nodes", []))
        edges = len(g.get("edges", g.get("links", [])))
    except (OSError, json.JSONDecodeError, AttributeError):
        # Un grafo illeggibile compare comunque, a zero: nasconderlo
        # renderebbe invisibile proprio il repo da sistemare.
        pass
    entry = {
        "id": repo_id,
        "label": meta.get("label") or repo_id.replace("-", " ").title(),
        "color": meta.get("color", DEFAULT_COLOR),
        "group": meta.get("group", DEFAULT_GROUP),
        "has_graph": nodes > 0 or edges > 0,
        "nodes": nodes,
        "edges": edges,
    }
    if FORGE_BASE:
        entry["forge_url"] = f"{FORGE_BASE}/{repo_id}"
    index.append(entry)

with open(os.path.join(GRAPHS_DIR, "index.json"), "w") as f:
    json.dump(index, f, indent=2)
print(f"index.json: {len(index)} progetti, "
      f"{sum(1 for p in index if p['has_graph'])} con grafo")
