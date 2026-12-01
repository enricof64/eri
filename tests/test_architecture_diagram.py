# SPDX-License-Identifier: AGPL-3.0-only
"""Diagrammi di architettura senza LLM (issue #355): eri-coding-mcp/architecture.py
e il tool `architecture_diagram`.

* servizi dai file compose: chi chiama chi (URL nelle env, config nginx),
  depends_on, porte pubblicate, profili, overlay e stack in sottocartelle;
  dei valori delle env non esce mai nulla oltre al nome host;
* moduli dal grafo graphify: raggruppati per cartella, una cartella troppo
  grande si apre, oltre il tetto «altro»;
* deterministici, in cache finché i file non cambiano, fotografia del compose
  quando il clone non è leggibile.
Dati di fantasia (acme-shop)."""
import asyncio
import json
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "eri-coding-mcp"))

import architecture as A  # noqa: E402
from test_mcp_owner_gate import _load, CALLERS  # noqa: E402

COMPOSE = """
services:
  web:
    build:
      context: .
      dockerfile: web/Dockerfile
    ports: ["${WEB_PORT:-8080}:80"]
    depends_on: [api]
  api:
    image: ghcr.io/acme/api:1.2
    environment:
      DATABASE_URL: postgres://shop:s3cr3t-pw@db:5432/shop
      SEARCH_URL: ${SEARCH_URL:-http://search:9200}
      API_TOKEN: tok_must_not_leak
      CACHE_HOST: cache
    ports:
      - "127.0.0.1:8000:8000"
    depends_on:
      db: {condition: service_healthy}
  db:
    image: postgres:16-alpine
  cache:
    image: redis:7
  search:
    image: opensearch:2
    profiles: [search]
  worker:
    image: ghcr.io/acme/worker:1.2
    profiles: [jobs]
    environment: ["API=http://api:8000/v1"]
"""

OVERLAY = """
services:
  api:
    ports: ["9000:8000"]
"""

NGINX = """
server {
  location /api/ { set $up http://api:8000; proxy_pass $up; }
  location /ext/ { proxy_pass https://example.org; }
}
"""


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repos" / "acme-shop"
    (r / "web").mkdir(parents=True)
    (r / "docker-compose.yml").write_text(COMPOSE)
    (r / "docker-compose.dev.yml").write_text(OVERLAY)
    (r / "web" / "nginx.conf").write_text(NGINX)
    (r / "mailer").mkdir()
    (r / "mailer" / "compose.yaml").write_text("services:\n  mailer:\n    image: acme/mailer\n")
    (r / "node_modules" / "x").mkdir(parents=True)
    (r / "node_modules" / "x" / "docker-compose.yml").write_text("services: {ignored: {image: x}}\n")
    (tmp_path / "graphs").mkdir()
    A._CACHE.clear()
    return r


def _diag(tmp_path, level, repo="acme-shop"):
    return A.diagram(repo, level, str(tmp_path / "graphs"), str(tmp_path / "repos"))


def test_compose_files_root_first_and_skip_vendored(repo):
    assert A.find_compose_files(str(repo)) == ["docker-compose.dev.yml", "docker-compose.yml",
                                               "mailer/compose.yaml"]


def test_services_edges_ports_profiles(repo, tmp_path):
    d = _diag(tmp_path, "services")
    assert d["available"] and d["source"]["kind"] == "compose"
    m = d["mermaid"]
    assert m.startswith("flowchart LR\n")
    # HTTP / connection strings in env (default of ${VAR:-…} too), *_HOST names
    assert "s_api --> s_db" in m and "s_api --> s_search" in m and "s_api --> s_cache" in m
    assert "s_worker --> s_api" in m
    # nginx config of the service's build folder: a proxy edge, outside hosts ignored
    assert "s_web ==> s_api" in m and "example" not in m
    # depends_on only where no stronger edge exists
    assert "s_web -.-> s_api" not in m and "s_api -.-> s_db" not in m
    # published ports: variable default, bound address, overlay merged
    assert "web<br/>porta 8080" in m and "api<br/>porta 8000, 9000" in m
    # databases as cylinders, profiles as subgraphs, sub-folder stacks apart
    assert 's_db[("postgres' not in m and 's_db[("db")]' in m and 's_cache[("cache")]' in m
    assert 'subgraph g_profile_jobs["profilo jobs"]' in m
    assert 'subgraph g_stack_mailer["mailer/"]' in m and "ignored" not in m
    # never a value of an env variable: no password, no token, no user
    for secret in ("s3cr3t", "tok_must_not_leak", "shop:"):
        assert secret not in json.dumps(d)


def test_deterministic_and_cached_until_a_file_changes(repo, tmp_path):
    a = _diag(tmp_path, "services")
    A._CACHE.clear()
    b = _diag(tmp_path, "services")
    assert a["mermaid"] == b["mermaid"]
    c = _diag(tmp_path, "services")
    assert c is b                                   # cache hit
    (repo / "docker-compose.yml").write_text(COMPOSE.replace("search:9200", "search:9300")
                                             + "  extra:\n    image: acme/extra\n")
    os.utime(repo / "docker-compose.yml", (time.time() + 5, time.time() + 5))
    d = _diag(tmp_path, "services")
    assert d is not c and "s_extra" in d["mermaid"]


def test_snapshot_when_the_clone_is_not_readable(repo, tmp_path):
    (tmp_path / "graphs" / "architecture").mkdir()
    snap = tmp_path / "graphs" / "architecture" / "acme-shop.compose.json"
    assert A.main(["compose-snapshot", str(repo), str(snap)]) == 0
    assert "tok_must_not_leak" not in snap.read_text()
    live = _diag(tmp_path, "services")["mermaid"]
    os.rename(repo, tmp_path / "moved")
    A._CACHE.clear()
    d = _diag(tmp_path, "services")
    assert d["source"]["kind"] == "compose_snapshot" and d["mermaid"] == live


def test_unavailable_reasons(tmp_path):
    (tmp_path / "graphs").mkdir()
    (tmp_path / "repos" / "empty").mkdir(parents=True)
    A._CACHE.clear()
    # No compose and no graph: return no_graph
    assert _diag(tmp_path, "services", "empty") == {"repo": "empty", "level": "services",
                                                    "available": False, "reason": "no_graph"}
    assert _diag(tmp_path, "modules", "empty")["reason"] == "no_graph"
    with pytest.raises(ValueError):
        _diag(tmp_path, "everything", "empty")


def _graph(files, edges):
    nodes = [{"id": f"n{i}", "label": os.path.basename(f), "file_type": "code", "source_file": f}
             for i, f in enumerate(files)]
    nodes.append({"id": "doc", "file_type": "document", "source_file": "docs/README.md"})
    return {"nodes": nodes, "edges": [{"source": f"n{a}", "target": f"n{b}", "relation": r}
                                      for a, b, r in edges]}


def test_modules_by_folder_with_weighted_edges(tmp_path):
    (tmp_path / "graphs").mkdir()
    files = ["api/app.py", "api/db.py", "web/main.js", "web/api.js", "jobs/run.py", "setup.py"]
    g = _graph(files, [(2, 0, "calls"), (3, 0, "calls"), (3, 1, "imports"), (4, 1, "imports"),
                       (0, 1, "calls"), (2, 3, "contains"), (4, 0, "rationale_for")])
    (tmp_path / "graphs" / "acme-shop.json").write_text(json.dumps(g))
    A._CACHE.clear()
    d = _diag(tmp_path, "modules")
    m = d["mermaid"]
    assert d["source"] == {"kind": "graphify", "files": ["acme-shop.json"],
                           "updated_at": d["source"]["updated_at"]}
    assert "m_web -->|3| m_api" in m and "m_jobs -->|1| m_api" in m
    assert "(radice)" in m and "docs" not in m          # code only, root files grouped
    assert "rationale" not in m and "m_api -->" not in m  # no self loops, no non-code relations


def test_modules_open_a_dominant_folder(tmp_path):
    (tmp_path / "graphs").mkdir()
    files = [f"packages/core/f{i}.py" for i in range(6)] + [f"packages/ui/f{i}.py" for i in range(5)] \
        + ["tools/a.py", "tools/b.py"]
    g = _graph(files, [(7, 0, "imports"), (11, 6, "calls")])
    (tmp_path / "graphs" / "acme-shop.json").write_text(json.dumps(g))
    A._CACHE.clear()
    m = _diag(tmp_path, "modules")["mermaid"]
    assert '"packages/core<br/>6 nodi"' in m and '"packages/ui<br/>5 nodi"' in m
    assert "m_packages_ui -->|1| m_packages_core" in m


def test_modules_capped_with_altro(tmp_path, monkeypatch):
    (tmp_path / "graphs").mkdir()
    monkeypatch.setattr(A, "MAX_MODULES", 4)
    files = [f"mod{i}/x.py" for i in range(10)]
    (tmp_path / "graphs" / "acme-shop.json").write_text(json.dumps(_graph(files, [(1, 0, "calls")])))
    A._CACHE.clear()
    d = _diag(tmp_path, "modules")
    assert d["stats"]["nodes"] == 4 and d["stats"]["truncated"]
    assert "altro (7 moduli)" in d["mermaid"]


def test_labels_cannot_break_the_diagram():
    assert A._label('a"b<script>[x]|{y}') == "a#quot;b&lt;script&gt;(x)/(y)"


# ── the MCP tool ─────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def coding():
    return _load("coding_mcp_server_arch", "eri-coding-mcp/server.py")


def test_tool_json_and_mermaid(coding, repo, tmp_path, monkeypatch):
    from types import SimpleNamespace
    tok = SimpleNamespace(claims=dict(CALLERS["alice"]))
    import brain_auth
    monkeypatch.setattr(brain_auth, "get_access_token", lambda: tok)
    monkeypatch.setattr(coding, "get_access_token", lambda: tok)
    monkeypatch.setattr(coding, "GRAPHS_DIR", str(tmp_path / "graphs"))
    monkeypatch.setattr(coding, "REPOS_DIR", str(tmp_path / "repos"))
    d = json.loads(asyncio.run(coding.architecture_diagram(repo="acme-shop")))
    assert d["available"] and d["level"] == "services"
    text = asyncio.run(coding.architecture_diagram(repo="acme-shop", format="mermaid"))
    assert text == d["mermaid"]
    assert "no_graph" in asyncio.run(coding.architecture_diagram(repo="acme-shop", level="modules",
                                                                 format="mermaid"))
    with pytest.raises(ValueError):
        asyncio.run(coding.architecture_diagram(repo="acme-shop", level="nope"))


# ── ticket #10: three layers (services → modules → key files), node details ──

def _layered(tmp_path):
    """acme-shop: the `web` service is built from web/Dockerfile, and the code
    graph has web/ (two sub-folders) and api/."""
    files = ["web/app/main.py", "web/app/routes.py", "web/lib/db.py", "web/lib/cache.py",
             "api/server.py", "setup.py"]
    g = _graph(files, [(0, 1, "calls"), (1, 2, "calls"), (1, 3, "imports"), (0, 2, "calls"),
                       (4, 2, "imports")])
    g["nodes"] += [
        {"id": "sym_index", "label": "index()", "file_type": "code", "source_file": "web/app/routes.py",
         "source_location": "L12"},
        {"id": "sym_get", "label": "get_user()", "file_type": "code", "source_file": "web/app/routes.py",
         "source_location": "L4"},
        {"id": "r1", "label": "HTTP routes of the   acme shop.", "file_type": "rationale",
         "source_file": "web/app/routes.py", "source_location": "L1"},
        {"id": "r2", "label": "A function docstring, not the file's", "file_type": "rationale",
         "source_file": "web/lib/db.py", "source_location": "L40"},
        {"id": "r3", "label": "The acme web front end.", "file_type": "rationale",
         "source_file": "web/app/main.py", "source_location": "L2"},
    ]
    (tmp_path / "graphs" / "acme-shop.json").write_text(json.dumps(g))
    A._CACHE.clear()


def test_service_details_and_drill_into_its_code(repo, tmp_path):
    _layered(tmp_path)
    d = _diag(tmp_path, "services")
    web, api = d["details"]["s_web"], d["details"]["s_api"]
    assert web["kind"] == "service" and web["path"] == "web" and web["ports"] == ["8080"]
    assert web["drill"] == {"level": "modules", "scope": "web"}
    assert web["description"] == "The acme web front end."
    assert api["image"] == "ghcr.io/acme/api:1.2" and "drill" not in api      # pulled, no code folder
    assert set(d["details"]) == {line.split("[")[0].strip() for line in d["mermaid"].splitlines()
                                 if "[" in line and "subgraph" not in line}
    for secret in ("s3cr3t", "tok_must_not_leak"):
        assert secret not in json.dumps(d)


def test_modules_inside_a_scope_then_key_files(repo, tmp_path):
    _layered(tmp_path)
    m = A.diagram("acme-shop", "modules", str(tmp_path / "graphs"), str(tmp_path / "repos"), "web/")
    assert m["scope"] == "web"
    assert m["mermaid"] == ('flowchart LR\n'
                            '  m_app["app<br/>4 nodi"]\n'
                            '  m_lib["lib<br/>2 nodi"]\n'
                            '  m_app -->|3| m_lib\n')
    app = m["details"]["m_app"]
    assert app["path"] == "web/app" and app["drill"] == {"level": "files", "scope": "web/app"}
    assert app["description"] == "The acme web front end."            # main.py first
    assert [f["path"] for f in app["files"]] == ["web/app/routes.py", "web/app/main.py"]
    f = A.diagram("acme-shop", "files", str(tmp_path / "graphs"), str(tmp_path / "repos"), "web")
    assert f["mermaid"] == ('flowchart LR\n'
                            '  f_web_app_routes_py["app/routes.py<br/>3 nodi"]\n'
                            '  f_web_app_main_py["app/main.py<br/>1 nodo"]\n'
                            '  f_web_lib_db_py["lib/db.py<br/>1 nodo"]\n'
                            '  f_web_lib_cache_py["lib/cache.py<br/>1 nodo"]\n'
                            '  f_web_app_main_py -->|1| f_web_app_routes_py\n'
                            '  f_web_app_main_py -->|1| f_web_lib_db_py\n'
                            '  f_web_app_routes_py -->|1| f_web_lib_cache_py\n'
                            '  f_web_app_routes_py -->|1| f_web_lib_db_py\n')
    routes = f["details"]["f_web_app_routes_py"]
    assert routes == {"kind": "file", "label": "app/routes.py", "path": "web/app/routes.py", "nodes": 3,
                      "description": "HTTP routes of the acme shop.", "symbols": ["get_user()", "index()"]}
    assert "description" not in f["details"]["f_web_lib_db_py"]       # L40 is a function's docstring


def test_version_is_stable_and_follows_the_content(repo, tmp_path):
    _layered(tmp_path)
    a = A.diagram("acme-shop", "files", str(tmp_path / "graphs"), str(tmp_path / "repos"), "web")
    A._CACHE.clear()
    b = A.diagram("acme-shop", "files", str(tmp_path / "graphs"), str(tmp_path / "repos"), "web")
    assert a["version"] == b["version"] and len(a["version"]) == 16
    gp = tmp_path / "graphs" / "acme-shop.json"
    g = json.loads(gp.read_text())
    g["nodes"].append({"id": "new", "label": "x.py", "file_type": "code", "source_file": "web/lib/x.py"})
    gp.write_text(json.dumps(g))
    os.utime(gp, (time.time() + 5, time.time() + 5))
    c = A.diagram("acme-shop", "files", str(tmp_path / "graphs"), str(tmp_path / "repos"), "web")
    assert c["version"] != a["version"] and "lib/x.py" in c["mermaid"]


def test_files_capped_with_altro_and_bad_scopes(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(A, "MAX_FILES", 3)
    files = [f"core/f{i}.py" for i in range(6)]
    (tmp_path / "graphs" / "acme-shop.json").write_text(json.dumps(_graph(files, [(1, 0, "calls")])))
    A._CACHE.clear()
    d = _diag(tmp_path, "files")
    assert d["stats"]["nodes"] == 3 and d["stats"]["truncated"] and "altro (4 file)" in d["mermaid"]
    other = d["details"]["m_altro_4_file".replace("m_", "f_")]
    assert other["kind"] == "other" and other["files_total"] == 4 and "drill" not in other
    assert A.diagram("acme-shop", "files", str(tmp_path / "graphs"), str(tmp_path / "repos"),
                     "nowhere")["reason"] == "empty_scope"
    for bad in ("../etc", "/abs/../x", "a/./b", "a b"):
        with pytest.raises(ValueError):
            A.clean_scope(bad)
    assert A.clean_scope("/core/") == "core"


def test_tool_files_level_with_scope(coding, repo, tmp_path, monkeypatch):
    from types import SimpleNamespace
    tok = SimpleNamespace(claims=dict(CALLERS["alice"]))
    import brain_auth
    monkeypatch.setattr(brain_auth, "get_access_token", lambda: tok)
    monkeypatch.setattr(coding, "get_access_token", lambda: tok)
    monkeypatch.setattr(coding, "GRAPHS_DIR", str(tmp_path / "graphs"))
    monkeypatch.setattr(coding, "REPOS_DIR", str(tmp_path / "repos"))
    _layered(tmp_path)
    d = json.loads(asyncio.run(coding.architecture_diagram(repo="acme-shop", level="files", scope="web/lib")))
    assert d["available"] and d["scope"] == "web/lib" and set(d["details"]) == {"f_web_lib_db_py",
                                                                                "f_web_lib_cache_py"}
    with pytest.raises(ValueError):
        asyncio.run(coding.architecture_diagram(repo="acme-shop", level="files", scope="../x"))


def test_services_level_fallback_to_code_graph(tmp_path):
    """When there is no compose model but a code graph exists, level=services
    falls back to showing modules from the code graph with fallback flag."""
    (tmp_path / "graphs").mkdir()
    (tmp_path / "repos" / "no-compose").mkdir(parents=True)
    # Create a code graph with modules
    files = ["api/server.py", "web/main.js", "worker/task.py"]
    g = _graph(files, [(0, 1, "calls"), (2, 0, "imports")])
    (tmp_path / "graphs" / "no-compose.json").write_text(json.dumps(g))
    A._CACHE.clear()
    d = _diag(tmp_path, "services", "no-compose")
    assert d["available"] and d["level"] == "services"
    assert d["fallback"] == "code_graph"
    assert d["source"]["kind"] == "graphify"
    assert "api" in d["mermaid"] and "web" in d["mermaid"]
    assert "m_api" in d["mermaid"]  # modules prefix


def test_services_fallback_no_compose_no_graph(tmp_path):
    """No compose and no graph → available False with reason no_graph."""
    (tmp_path / "graphs").mkdir()
    (tmp_path / "repos" / "nothing").mkdir(parents=True)
    A._CACHE.clear()
    d = _diag(tmp_path, "services", "nothing")
    assert not d["available"] and d["reason"] == "no_graph"
    assert "fallback" not in d


def test_services_with_compose_no_fallback(repo, tmp_path):
    """When compose exists, no fallback key is present."""
    d = _diag(tmp_path, "services")
    assert d["available"] and d["level"] == "services"
    assert "fallback" not in d
    assert d["source"]["kind"] == "compose"
