# SPDX-License-Identifier: AGPL-3.0-only
"""Diagrammi di architettura di un repository, senza LLM (issue #355).

Due viste, entrambe in Mermaid (`flowchart LR`), deterministiche: stessi
ingressi, stesso testo, byte per byte.

* **servizi** — dai file docker-compose del repository: i servizi, chi parla
  con chi (un URL `http://<servizio>:porta` nelle variabili d'ambiente, un
  `http://<servizio>` nei file di configurazione nginx del servizio), i
  `depends_on`, le porte pubblicate sull'host, i profili. Dei valori delle
  variabili d'ambiente si tiene SOLO il nome host dell'URL: mai il valore,
  che può contenere un segreto.
* **moduli** — dal grafo graphify del repository (`<repo>.json`): i nodi
  raggruppati per cartella, gli archi (import, chiamate, ereditarietà)
  sommati fra cartelle. Una cartella che pesa troppo si apre di un livello;
  sopra il tetto i moduli più piccoli finiscono in «altro».

Il server MCP (`architecture_diagram`) chiama `diagram()`, che tiene in cache
il risultato finché i file d'ingresso non cambiano (mtime e dimensione).

Il clone del repository può non essere leggibile dal container (per esempio
un symlink verso una cartella non montata): allora i servizi si leggono dalla
fotografia `architecture/<repo>.compose.json` che la cron notturna scrive
nella cartella dei grafi (una sottocartella: i `*.json` della radice sono
tutti grafi, per l'indice e il grafo globale):

    python architecture.py compose-snapshot <cartella del repo> <file .json>
"""
from __future__ import annotations

import collections
import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

import yaml

LEVELS = ("services", "modules", "files")
MAX_SERVICES = 80
MAX_SERVICE_EDGES = 200
MAX_MODULES = 24
MAX_MODULE_EDGES = 60
MAX_FILES = 30
MAX_FILE_EDGES = 80
MAX_DETAIL_FILES = 15        # file elencati nel pannello di un modulo
MAX_SYMBOLS = 8
SPLIT_SHARE = 0.35          # una cartella oltre il 35% dei nodi si apre di un livello
MAX_FILE_BYTES = 512 * 1024

_COMPOSE_RE = re.compile(r"^(docker-)?compose(\.[A-Za-z0-9_-]+)*\.ya?ml$")
_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "vendor", "dist", "build", "graphify-out",
              "__pycache__", "tests", "test", "fixtures", "testdata"}
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?[-?])([^}]*))?\}")
_URL_RE = re.compile(r"\b(?:https?|wss?|grpc|redis|rediss|postgres(?:ql)?|mysql|mariadb|mongodb|amqp|nats)"
                     r"://(?:[^@/\s\"']+@)?([A-Za-z0-9_.-]+)")
_HOST_KEY_RE = re.compile(r"(_HOST|_HOSTNAME|_SERVER)$")
_DB_IMAGES = ("postgres", "postgis", "pgvector", "mysql", "mariadb", "redis", "valkey", "mongo",
              "qdrant", "clickhouse", "elasticsearch", "opensearch", "minio", "etcd", "memcached",
              "neo4j", "influxdb", "timescale", "couchdb", "cassandra")
EDGE_RELATIONS = {"imports", "imports_from", "calls", "inherits", "references", "uses", "implements"}


# ── servizi: compose → modello ───────────────────────────────────────────────

def _subst(s: str) -> str:
    """`${VAR:-default}` → default; `${VAR}` e `${VAR:?msg}` → ''."""
    def one(m: re.Match) -> str:
        return m.group(3) if m.group(2) in (":-", "-") else ""
    for _ in range(3):                        # default annidati: ${A:-${B:-x}}
        s2 = _VAR_RE.sub(one, s)
        if s2 == s:
            break
        s = s2
    return s


def find_compose_files(repo_dir: str, max_depth: int = 2) -> List[str]:
    """Percorsi relativi dei file compose (radice e fino a `max_depth` livelli
    sotto), ordinati: prima la radice, poi per percorso."""
    out: List[str] = []
    base = os.path.realpath(repo_dir)
    for cur, dirs, files in os.walk(base):
        rel = os.path.relpath(cur, base)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
        if depth >= max_depth:
            dirs[:] = []
        for f in sorted(files):
            if _COMPOSE_RE.match(f):
                p = os.path.join(cur, f)
                if os.path.isfile(p) and os.path.getsize(p) <= MAX_FILE_BYTES:
                    out.append(os.path.relpath(p, base).replace(os.sep, "/"))
    return sorted(out, key=lambda p: (p.count("/"), p))


def _load_yaml(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as f:
            d = yaml.safe_load(f)
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        return {}
    return d if isinstance(d, dict) else {}


def _env_strings(env: Any) -> List[Tuple[str, str]]:
    if isinstance(env, dict):
        return [(str(k), "" if v is None else str(v)) for k, v in env.items()]
    out = []
    for item in env or []:
        k, _, v = str(item).partition("=")
        out.append((k, v))
    return out


def _published(ports: Any) -> List[str]:
    out = []
    for p in ports or []:
        if isinstance(p, dict):
            pub = p.get("published")
            if pub not in (None, ""):
                out.append(_subst(str(pub)))
            continue
        s = _subst(str(p)).split("/")[0]
        parts = s.split(":")
        if len(parts) >= 2 and parts[-2]:
            out.append(parts[-2])
    return [x for x in out if re.fullmatch(r"[0-9]{1,5}(-[0-9]{1,5})?", x)]


def _conf_texts(repo_dir: str, compose_dir: str, svc: Dict[str, Any]) -> List[str]:
    """Testi dei file di configurazione nginx-like del servizio: quelli nella
    cartella del suo Dockerfile e quelli montati come volume dal repository."""
    base = os.path.realpath(repo_dir)
    cands: List[str] = []
    build = svc.get("build")
    if isinstance(build, (str, dict)):
        ctx = build if isinstance(build, str) else str(build.get("context") or ".")
        dockerfile = "Dockerfile" if isinstance(build, str) else str(build.get("dockerfile") or "Dockerfile")
        bdir = os.path.dirname(os.path.join(base, compose_dir, _subst(ctx), _subst(dockerfile)))
        try:
            for f in sorted(os.listdir(bdir)):
                if f.endswith((".conf", ".conf.template", ".template")):
                    cands.append(os.path.join(bdir, f))
        except OSError:
            pass
    for v in svc.get("volumes") or []:
        src = v.split(":")[0] if isinstance(v, str) else str((v or {}).get("source") or "")
        if src.startswith(".") and src.endswith((".conf", ".conf.template", ".template")):
            cands.append(os.path.join(base, compose_dir, _subst(src)))
    out = []
    for c in dict.fromkeys(cands):
        real = os.path.realpath(c)
        if not real.startswith(base + os.sep) or not os.path.isfile(real) \
                or os.path.getsize(real) > MAX_FILE_BYTES:
            continue
        try:
            with open(real, encoding="utf-8", errors="replace") as f:
                out.append(f.read())
        except OSError:
            pass
    return out


def _code_dir(compose_dir: str, build: Any) -> str:
    """Cartella del codice di un servizio, relativa alla radice del repo: quella
    del suo Dockerfile ('' se non si costruisce o se esce dal repo)."""
    if not isinstance(build, (str, dict)) or not build:
        return ""
    ctx = build if isinstance(build, str) else str(build.get("context") or ".")
    dockerfile = "Dockerfile" if isinstance(build, str) else str(build.get("dockerfile") or "Dockerfile")
    rel = os.path.normpath(os.path.dirname(os.path.join(compose_dir or ".", _subst(ctx), _subst(dockerfile))))
    rel = rel.replace(os.sep, "/")
    return "" if rel in (".", "") or rel.startswith("..") or rel.startswith("/") else rel


def _kind(image: str) -> str:
    name = image.rsplit("/", 1)[-1].split(":")[0].split("@")[0].lower()
    return "db" if any(name.startswith(x) for x in _DB_IMAGES) else "app"


def compose_model(repo_dir: str) -> Optional[Dict[str, Any]]:
    """Il modello dei servizi dai file compose del repository, o None se non
    ce ne sono. Solo nomi, porte pubblicate, profili e archi: nessun valore
    di variabile d'ambiente."""
    files = find_compose_files(repo_dir)
    if not files:
        return None
    stacks: Dict[str, Dict[str, Dict[str, Any]]] = {}
    raw: Dict[Tuple[str, str], List[Tuple[Dict[str, Any], str]]] = collections.defaultdict(list)
    networks: Dict[str, set] = collections.defaultdict(set)
    for rel in files:
        stack = os.path.dirname(rel)
        doc = _load_yaml(os.path.join(repo_dir, rel))
        svcs = doc.get("services")
        if not isinstance(svcs, dict):
            continue
        for nname in (doc.get("networks") or {}):
            networks[stack].add(str(nname))
        st = stacks.setdefault(stack, {})
        for name, svc in svcs.items():
            if not isinstance(svc, dict):
                continue
            name = str(name)
            raw[(stack, name)].append((svc, rel))
            cur = st.setdefault(name, {"name": name, "image": "", "build": False, "profiles": [],
                                       "ports": [], "networks": [], "kind": "app", "files": [],
                                       "code_dir": ""})
            if rel not in cur["files"]:
                cur["files"].append(rel)
            if svc.get("image"):
                cur["image"] = _subst(str(svc["image"]))
                cur["kind"] = _kind(cur["image"])
            if svc.get("build"):
                cur["build"] = True
                cur["code_dir"] = _code_dir(stack, svc["build"]) or cur["code_dir"]
            if svc.get("profiles"):
                cur["profiles"] = sorted({*cur["profiles"], *map(str, svc["profiles"])})
            cur["ports"] = sorted({*cur["ports"], *_published(svc.get("ports"))}, key=lambda x: (len(x), x))
            nets = svc.get("networks")
            nets = list(nets) if isinstance(nets, (list, dict)) else []
            cur["networks"] = sorted({*cur["networks"], *map(str, nets)})
    edges: set = set()
    for stack, st in stacks.items():
        hosts: Dict[str, str] = {n: n for n in st}
        for (stk, name), parts in raw.items():
            if stk != stack:
                continue
            for svc, _rel in parts:
                for k in ("container_name", "hostname"):
                    if svc.get(k):
                        hosts.setdefault(_subst(str(svc[k])), name)
                nets = svc.get("networks")
                if isinstance(nets, dict):
                    for cfg in nets.values():
                        for a in (cfg or {}).get("aliases") or [] if isinstance(cfg, dict) else []:
                            hosts.setdefault(str(a), name)
        for (stk, name), parts in raw.items():
            if stk != stack:
                continue
            for svc, rel in parts:
                for k, v in _env_strings(svc.get("environment")):
                    v = _subst(v)
                    targets = set(_URL_RE.findall(v))
                    if _HOST_KEY_RE.search(k.upper()) and v.strip() in hosts:
                        targets.add(v.strip())
                    for h in targets:
                        if h in hosts and hosts[h] != name:
                            edges.add((stack, name, hosts[h], "http"))
                for text in _conf_texts(repo_dir, os.path.dirname(rel), svc):
                    for h in set(_URL_RE.findall(_subst(text))):
                        if h in hosts and hosts[h] != name:
                            edges.add((stack, name, hosts[h], "proxy"))
                dep = svc.get("depends_on") or []
                for d in (list(dep) if isinstance(dep, (list, dict)) else []):
                    if str(d) in st and str(d) != name:
                        edges.add((stack, name, str(d), "dep"))
    strong = {(s, a, b) for s, a, b, k in edges if k != "dep"}
    edge_rows = sorted([s, a, b, k] for s, a, b, k in edges
                       if k != "dep" or (s, a, b) not in strong)
    return {"version": 1, "files": files,
            "stacks": {s: sorted(st.values(), key=lambda x: x["name"]) for s, st in sorted(stacks.items())},
            "networks": {s: sorted(n) for s, n in sorted(networks.items())},
            "edges": edge_rows}


# ── Mermaid ──────────────────────────────────────────────────────────────────

def _label(s: str) -> str:
    """Testo sicuro dentro `["…"]` di Mermaid."""
    s = re.sub(r"[\x00-\x1f]", " ", str(s))
    return (s.replace("&", "&amp;").replace('"', "#quot;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("[", "(").replace("]", ")").replace("{", "(").replace("}", ")").replace("|", "/"))


class _Ids:
    def __init__(self, prefix: str):
        self.prefix, self.map, self.used = prefix, {}, set()

    def __call__(self, key: Any) -> str:
        if key not in self.map:
            base = self.prefix + (re.sub(r"[^A-Za-z0-9]+", "_", "_".join(map(str, key if isinstance(key, tuple) else (key,)))).strip("_") or "x")
            i, cand = 1, base
            while cand in self.used:
                i += 1
                cand = f"{base}_{i}"
            self.used.add(cand)
            self.map[key] = cand
        return self.map[key]


def services_mermaid(model: Dict[str, Any],
                     details: Optional[Dict[str, Any]] = None) -> Tuple[str, Dict[str, Any]]:
    """Il testo Mermaid e le statistiche; `details` (se dato) si riempie con
    i dettagli di ogni nodo, per id Mermaid (vedi `diagram`)."""
    ids, gid = _Ids("s_"), _Ids("g_")
    total = sum(len(v) for v in model["stacks"].values())
    keep = set()
    for stack, svcs in model["stacks"].items():
        for s in svcs:
            if len(keep) < MAX_SERVICES:
                keep.add((stack, s["name"]))
    multi_net = {s for s, n in model.get("networks", {}).items() if len(n) > 1}
    lines = ["flowchart LR"]

    def node(stack: str, s: Dict[str, Any], indent: str) -> str:
        bits = [s["name"]]
        if s["ports"]:
            bits.append("porta " + ", ".join(s["ports"][:3]) + ("…" if len(s["ports"]) > 3 else ""))
        if stack in multi_net and s["networks"]:
            bits.append("rete " + ", ".join(s["networks"][:2]))
        text = "<br/>".join(_label(b) for b in bits)
        if details is not None:
            details[ids((stack, s["name"]))] = {
                "kind": "service", "label": s["name"], "stack": stack, "image": s.get("image") or "",
                "ports": s["ports"], "profiles": s["profiles"], "compose": s.get("files") or [],
                "path": s.get("code_dir") or ""}
        shape = ('[("', '")]') if s["kind"] == "db" else ('["', '"]')
        return f'{indent}{ids((stack, s["name"]))}{shape[0]}{text}{shape[1]}'

    for stack, svcs in model["stacks"].items():
        svcs = [s for s in svcs if (stack, s["name"]) in keep]
        if not svcs:
            continue
        ind = "  "
        if stack:
            lines.append(f'  subgraph {gid(("stack", stack))}["{_label(stack + "/")}"]')
            ind = "    "
            lines += [node(stack, s, ind) for s in svcs]
            lines.append("  end")
            continue
        groups: Dict[str, List[Dict[str, Any]]] = collections.OrderedDict()
        for s in svcs:
            groups.setdefault(s["profiles"][0] if s["profiles"] else "", []).append(s)
        for prof in sorted(groups, key=lambda x: (x != "", x)):
            if prof and len(groups) > 1:
                lines.append(f'  subgraph {gid(("profile", prof))}["{_label("profilo " + prof)}"]')
                lines += [node(stack, s, "    ") for s in groups[prof]]
                lines.append("  end")
            else:
                lines += [node(stack, s, "  ") for s in groups[prof]]
    arrow = {"http": "-->", "proxy": "==>", "dep": "-.->"}
    shown = [e for e in model["edges"] if (e[0], e[1]) in keep and (e[0], e[2]) in keep][:MAX_SERVICE_EDGES]
    for stack, a, b, k in shown:
        lines.append(f"  {ids((stack, a))} {arrow[k]} {ids((stack, b))}")
    stats = {"nodes": min(total, MAX_SERVICES), "edges": len(shown), "total_nodes": total,
             "total_edges": len(model["edges"]),
             "truncated": total > MAX_SERVICES or len(shown) < len(model["edges"])}
    return "\n".join(lines) + "\n", stats


# ── il grafo del codice: moduli e file chiave ───────────────────────────────

_SCOPE_RE = re.compile(r"^[A-Za-z0-9_@+-][A-Za-z0-9_.@+-]*(/[A-Za-z0-9_@+-][A-Za-z0-9_.@+-]*)*$")
_LOC_RE = re.compile(r"L(\d+)")
ROOT_KEY = "(radice)"


def clean_scope(scope: Any) -> str:
    """Una cartella del repository ('' = tutto il repo); ValueError se non è
    un percorso relativo semplice (niente `..`, niente assoluti)."""
    s = str(scope or "").replace("\\", "/").strip().strip("/")
    if not s:
        return ""
    if len(s) > 300 or not _SCOPE_RE.fullmatch(s) or any(p in (".", "..") for p in s.split("/")):
        raise ValueError("scope must be a folder of the repository, like 'services/api'")
    return s


def _norm(sf: Any) -> str:
    sf = str(sf or "").replace("\\", "/").strip()
    return sf[2:] if sf.startswith("./") else sf


def _node_paths(g: Dict[str, Any], kinds: Optional[set] = None) -> Dict[str, str]:
    """id → percorso relativo del file sorgente. Senza `kinds`: solo i nodi di
    codice, se il grafo li distingue; altrimenti i nodi dei tipi `kinds`."""
    allnodes = [n for n in g.get("nodes") or [] if isinstance(n, dict)]
    if kinds is not None:
        nodes = [n for n in allnodes if n.get("file_type") in kinds]
    elif any(n.get("file_type") == "code" for n in allnodes):
        nodes = [n for n in allnodes if n.get("file_type") == "code"]
    else:
        nodes = allnodes
    absolute = [p for p in (_norm(n.get("source_file")) for n in allnodes) if p.startswith("/")]
    common = ""
    if absolute:
        common = os.path.commonpath(absolute) if len(absolute) > 1 else os.path.dirname(absolute[0])
    paths = {}
    for n in nodes:
        sf = _norm(n.get("source_file"))
        if not sf or n.get("id") is None:
            continue
        if sf.startswith("/") and common:
            sf = os.path.relpath(sf, common).replace(os.sep, "/")
        paths[str(n["id"])] = sf
    return {k: v for k, v in paths.items() if v and not v.startswith("..") and not v.startswith("/")}


def _groups(paths: List[str], cap: int) -> Dict[str, str]:
    """Percorso file → modulo. Si parte dalle cartelle di primo livello e si
    apre la più grande finché supera SPLIT_SHARE dei nodi e il tetto regge."""
    def key(p: str, depth: int) -> str:
        parts = p.split("/")[:-1]
        return "/".join(parts[:depth]) if parts else ROOT_KEY
    depth_of: Dict[str, int] = {}
    total = len(paths) or 1
    while True:
        assign = {}
        for p in paths:
            d = 1
            k = key(p, d)
            while k in depth_of and len(p.split("/")) - 1 > d:
                d += 1
                k = key(p, d)
            assign[p] = k
        size = collections.Counter(assign.values())
        big = [k for k, c in size.most_common() if c / total > SPLIT_SHARE and k != ROOT_KEY
               and k not in depth_of
               and any(len(p.split("/")) - 1 > k.count("/") + 1 for p in paths if assign[p] == k)]
        if not big:
            return assign
        k = big[0]
        children = {key(p, k.count("/") + 2) for p in paths if assign[p] == k}
        if len(size) - 1 + len(children) > cap:
            return assign
        depth_of[k] = k.count("/") + 1


def _clip_text(s: Any, n: int = 200) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _line(n: Dict[str, Any]) -> int:
    m = _LOC_RE.search(str(n.get("source_location") or ""))
    return int(m.group(1)) if m else 10 ** 9


class _Code:
    """Indice di un grafo graphify: file di ogni nodo di codice, descrizione
    (il docstring in testa al file) e simboli di ogni file."""

    def __init__(self, g: Dict[str, Any]):
        self.g = g
        self.paths = _node_paths(g)
        self.size = collections.Counter(self.paths.values())
        by_id = {str(n.get("id")): n for n in g.get("nodes") or [] if isinstance(n, dict)}
        self.symbols: Dict[str, List[Tuple[int, str]]] = collections.defaultdict(list)
        for nid, path in self.paths.items():
            lab = str(by_id.get(nid, {}).get("label") or "")
            if lab and lab != os.path.basename(path):
                self.symbols[path].append((_line(by_id[nid]), lab))
        self.desc: Dict[str, str] = {}
        best: Dict[str, int] = {}
        for nid, path in _node_paths(g, {"rationale"}).items():
            ln = _line(by_id.get(nid, {}))
            if ln <= 10 and ln < best.get(path, 10 ** 9):
                best[path] = ln
                self.desc[path] = _clip_text(by_id[nid].get("label"))

    def under(self, scope: str) -> Dict[str, str]:
        if not scope:
            return dict(self.paths)
        pre = scope + "/"
        return {k: v for k, v in self.paths.items() if v.startswith(pre)}

    def has(self, scope: str) -> bool:
        pre = scope + "/"
        return bool(scope) and any(p.startswith(pre) for p in self.size)

    def file_info(self, path: str) -> Dict[str, Any]:
        out = {"path": path, "nodes": self.size.get(path, 0)}
        if self.desc.get(path):
            out["description"] = self.desc[path]
        return out

    def describe(self, files: List[str]) -> str:
        """La descrizione di un gruppo di file: quella di `__init__.py` /
        `index.*` / `main.*` se c'è, altrimenti del file più grande che ne ha una."""
        def rank(p: str) -> tuple:
            base = os.path.basename(p).split(".")[0]
            return (base not in ("__init__", "index", "main", "server", "app"), -self.size.get(p, 0), p)
        for p in sorted(files, key=rank):
            if self.desc.get(p):
                return self.desc[p]
        return ""

    def edges(self, group: Dict[str, str]) -> collections.Counter:
        agg: collections.Counter = collections.Counter()
        for e in self.g.get("edges") or self.g.get("links") or []:
            if not isinstance(e, dict):
                continue
            rel = str(e.get("relation") or "")
            if rel and rel not in EDGE_RELATIONS:
                continue
            a, b = group.get(str(e.get("source"))), group.get(str(e.get("target")))
            if a and b and a != b:
                agg[(a, b)] += 1
        return agg


def _nodes(n: int) -> str:
    return "1 nodo" if n == 1 else f"{n} nodi"


def _empty_stats() -> Dict[str, Any]:
    return {"nodes": 0, "edges": 0, "total_nodes": 0, "total_edges": 0, "truncated": False}


def modules_mermaid(g: Dict[str, Any], scope: str = "", details: Optional[Dict[str, Any]] = None,
                    code: Optional[_Code] = None) -> Tuple[str, Dict[str, Any]]:
    """I moduli (cartelle) del grafo, o di una sua cartella `scope`."""
    code = code or _Code(g)
    paths = code.under(scope)
    if not paths:
        return "", _empty_stats()
    cut = len(scope) + 1 if scope else 0
    file_group = _groups(sorted({p[cut:] for p in paths.values()}), MAX_MODULES)
    group = {nid: file_group[p[cut:]] for nid, p in paths.items()}
    size = collections.Counter(group.values())
    ranked = sorted(size, key=lambda k: (-size[k], k))
    other = None
    if len(ranked) > MAX_MODULES:
        other = f"altro ({len(ranked) - MAX_MODULES + 1} moduli)"
        for k in ranked[MAX_MODULES - 1:]:
            for nid in [n for n, gk in group.items() if gk == k]:
                group[nid] = other
        size = collections.Counter(group.values())
        ranked = sorted(size, key=lambda k: (k == other, -size[k], k))
    agg = code.edges(group)
    ids = _Ids("m_")
    lines = ["flowchart LR"]
    members: Dict[str, List[str]] = collections.defaultdict(list)
    for nid, k in group.items():
        members[k].append(paths[nid])
    for k in ranked:
        lines.append(f'  {ids(k)}["{_label(k)}<br/>{_nodes(size[k])}"]')
        if details is not None:
            files = sorted(set(members[k]), key=lambda p: (-code.size[p], p))
            full = scope if k == ROOT_KEY else (f"{scope}/{k}" if scope else k)
            d: Dict[str, Any] = {"kind": "other" if k == other else "module", "label": k,
                                 "path": "" if k == other else full, "nodes": size[k],
                                 "files_total": len(files),
                                 "files": [code.file_info(p) for p in files[:MAX_DETAIL_FILES]]}
            desc = code.describe(files)
            if desc:
                d["description"] = desc
            if k not in (other, ROOT_KEY):
                d["drill"] = {"level": "files", "scope": full}
            details[ids(k)] = d
    edges = sorted(agg.items(), key=lambda x: (-x[1], x[0]))
    shown = edges[:MAX_MODULE_EDGES]
    for (a, b), c in shown:
        lines.append(f"  {ids(a)} -->|{c}| {ids(b)}")
    stats = {"nodes": len(ranked), "edges": len(shown), "total_nodes": len(paths),
             "total_edges": len(edges), "truncated": bool(other) or len(shown) < len(edges)}
    return "\n".join(lines) + "\n", stats


def files_mermaid(g: Dict[str, Any], scope: str = "", details: Optional[Dict[str, Any]] = None,
                  code: Optional[_Code] = None) -> Tuple[str, Dict[str, Any]]:
    """I file chiave di una cartella `scope` (o del repo): i più collegati e i
    più grandi, con le chiamate e gli import fra loro."""
    code = code or _Code(g)
    paths = code.under(scope)
    if not paths:
        return "", _empty_stats()
    group = dict(paths)
    agg = code.edges(group)
    degree: collections.Counter = collections.Counter()
    for (a, b), c in agg.items():
        degree[a] += c
        degree[b] += c
    files = sorted(set(paths.values()), key=lambda p: (-(degree[p] + code.size[p]), p))
    other = None
    if len(files) > MAX_FILES:
        rest = set(files[MAX_FILES - 1:])
        other = f"altro ({len(rest)} file)"
        group = {nid: (other if p in rest else p) for nid, p in paths.items()}
        agg = code.edges(group)
        files = files[:MAX_FILES - 1]
    size = collections.Counter(group.values())
    cut = len(scope) + 1 if scope else 0
    ids = _Ids("f_")
    lines = ["flowchart LR"]
    for p in files + ([other] if other else []):
        label = p if p == other else p[cut:]
        lines.append(f'  {ids(p)}["{_label(label)}<br/>{_nodes(size[p])}"]')
        if details is None:
            continue
        if p == other:
            rest_files = sorted(rest, key=lambda x: (-code.size[x], x))
            details[ids(p)] = {"kind": "other", "label": label, "path": "", "nodes": size[p],
                               "files_total": len(rest_files),
                               "files": [code.file_info(x) for x in rest_files[:MAX_DETAIL_FILES]]}
            continue
        d = {"kind": "file", "label": label, **code.file_info(p),
             "symbols": [s for _, s in sorted(code.symbols.get(p, []))[:MAX_SYMBOLS]]}
        details[ids(p)] = d
    edges = sorted(agg.items(), key=lambda x: (-x[1], x[0]))
    shown = edges[:MAX_FILE_EDGES]
    for (a, b), c in shown:
        lines.append(f"  {ids(a)} -->|{c}| {ids(b)}")
    total = len(set(paths.values()))
    stats = {"nodes": len(files) + (1 if other else 0), "edges": len(shown), "total_nodes": total,
             "total_edges": len(edges), "truncated": bool(other) or len(shown) < len(edges)}
    return "\n".join(lines) + "\n", stats


# ── ingresso del server, con cache ───────────────────────────────────────────

_CACHE: Dict[Tuple[str, str, str], Tuple[tuple, Dict[str, Any]]] = {}


def _sig(paths: List[str]) -> tuple:
    out = []
    for p in paths:
        try:
            st = os.stat(p)
            out.append((p, st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((p, None, None))
    return tuple(out)


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _unavailable(repo: str, level: str, reason: str, scope: str = "") -> Dict[str, Any]:
    out = {"repo": repo, "level": level, "available": False, "reason": reason}
    if scope:
        out["scope"] = scope
    return out


def _version(text: str, details: Dict[str, Any]) -> str:
    import hashlib
    raw = json.dumps({"m": text, "d": details}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def diagram(repo: str, level: str, graphs_dir: str, repos_dir: str, scope: str = "") -> Dict[str, Any]:
    """Il diagramma `level` del repository `repo` (slug già validato), per
    tutto il repo o per la cartella `scope` (moduli e file):
    `{repo, level, scope, available, mermaid, details, version, generated_at,
    source, stats, fallback?}` oppure `{available: false, reason}` (`no_graph`,
    `empty_scope`).

    A livello `services`: con file compose → diagramma dei servizi; senza
    compose ma con il grafo del codice → diagramma dei moduli con `fallback:
    code_graph`; senza grafo → `available: false, reason: no_graph`.

    `details`: id Mermaid del nodo → `{kind: service|module|file|other, label,
    path, …, drill?: {level, scope}}`, per il pannello che si apre col clic e
    per scendere di livello (servizi → moduli → file chiave).
    `version`: impronta del contenuto (non dell'ora): cambia solo quando cambia
    il diagramma, così chi lo mostra sa quando ricaricarlo."""
    if level not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}")
    scope = "" if level == "services" else clean_scope(scope)
    gpath = os.path.join(graphs_dir, f"{repo}.json")
    if level != "services":
        inputs = [gpath]
    else:
        rdir = os.path.join(repos_dir, repo)
        files = find_compose_files(rdir) if os.path.isdir(rdir) else []
        snap = os.path.join(graphs_dir, "architecture", f"{repo}.compose.json")
        inputs = ([os.path.join(rdir, f) for f in files] if files else [snap]) + [gpath]
    sig = _sig(inputs)
    hit = _CACHE.get((repo, level, scope))
    if hit and hit[0] == sig:
        return hit[1]
    out = _build(repo, level, scope, inputs, graphs_dir, repos_dir)
    if len(_CACHE) > 200:
        _CACHE.clear()
    _CACHE[(repo, level, scope)] = (sig, out)
    return out


def _load_graph(path: str) -> Optional[Dict[str, Any]]:
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            g = json.load(f)
    except (OSError, ValueError):
        return None
    return g if isinstance(g, dict) else None


def _build(repo: str, level: str, scope: str, inputs: List[str], graphs_dir: str,
           repos_dir: str) -> Dict[str, Any]:
    gpath = inputs[-1]
    details: Dict[str, Any] = {}
    fallback = None
    if level != "services":
        g = _load_graph(gpath)
        if g is None:
            return _unavailable(repo, level, "no_graph", scope)
        code = _Code(g)
        if not code.paths:
            return _unavailable(repo, level, "no_graph", scope)
        fn = modules_mermaid if level == "modules" else files_mermaid
        text, stats = fn(g, scope, details, code)
        if not text:
            return _unavailable(repo, level, "empty_scope", scope)
        source = {"kind": "graphify", "files": [os.path.basename(gpath)]}
        present = [gpath]
    else:
        present = [p for p in inputs[:-1] if os.path.isfile(p)]
        rdir = os.path.join(repos_dir, repo)
        if present and not present[0].endswith(".compose.json"):
            model = compose_model(rdir)
            source = {"kind": "compose", "files": (model or {}).get("files", [])}
        elif present:
            try:
                with open(present[0], encoding="utf-8") as f:
                    model = json.load(f)
            except (OSError, ValueError):
                model = None
            source = {"kind": "compose_snapshot", "files": (model or {}).get("files", [])}
        else:
            model = None
        if not model or not any(model.get("stacks", {}).values()):
            # No compose model: try to fall back to code graph
            g = _load_graph(gpath)
            if g is None or not _Code(g).paths:
                return _unavailable(repo, level, "no_graph")
            code = _Code(g)
            text, stats = modules_mermaid(g, "", details, code)
            if not text:
                return _unavailable(repo, level, "no_graph")
            source = {"kind": "graphify", "files": [os.path.basename(gpath)]}
            present = [gpath]
            fallback = "code_graph"
        else:
            text, stats = services_mermaid(model, details)
            g = _load_graph(gpath)
            code = _Code(g) if g else None
            for d in details.values():
                if code is not None and d.get("path") and code.has(d["path"]):
                    d["drill"] = {"level": "modules", "scope": d["path"]}
                    desc = code.describe(list(code.under(d["path"]).values()))
                    if desc:
                        d["description"] = desc
            if code is not None:
                present = present + [gpath]
    source["updated_at"] = _iso(max(os.path.getmtime(p) for p in present))
    out = {"repo": repo, "level": level, "available": True, "mermaid": text, "details": details,
           "version": _version(text, details), "generated_at": _iso(time.time()),
           "source": source, "stats": stats}
    if scope:
        out["scope"] = scope
    if fallback:
        out["fallback"] = fallback
    return out


def main(argv: List[str]) -> int:
    if len(argv) == 3 and argv[0] == "compose-snapshot":
        model = compose_model(argv[1])
        if model is None:
            print(f"nessun file compose in {argv[1]}", file=sys.stderr)
            if os.path.exists(argv[2]):
                os.unlink(argv[2])
            return 0
        tmp = argv[2] + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(model, f, ensure_ascii=False, sort_keys=True, indent=1)
        os.replace(tmp, argv[2])
        return 0
    print("uso: architecture.py compose-snapshot <cartella del repo> <file .json>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
