# SPDX-License-Identifier: AGPL-3.0-only
"""Builds graphify-graphs/index.json by scanning the graphs present.

The project list used to be a hand-written dictionary in here, with labels,
colors and groups. Two defects, and the second is the one that matters: a new
repo did not show up until someone remembered to add it, and the list —
customer names included — leaked commercial information in a file meant to end
up in a repository.

Now the source is the directory: one graph, one entry. Labels and colors
remain customizable, but from outside (`PROJECT_META_JSON`), so local
preferences do not live in the source.
"""

import json
import os

GRAPHS_DIR = os.getenv("GRAPHS_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "graphify-graphs")
# Base URL of the forge for the "open the repo" link. Empty = no link.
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
        # An unreadable graph still shows up, at zero: hiding it would make
        # the very repo that needs fixing invisible.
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
print(f"index.json: {len(index)} projects, "
      f"{sum(1 for p in index if p['has_graph'])} with graph")
