# SPDX-License-Identifier: MPL-2.0
"""The brain-assist image carries ONLY ``packages/brain_core/{instance,netguard,dav,crm_facts}.py``
(Dockerfile: ``COPY packages/brain_core/instance.py /app/brain_core/instance.py``).
The test environment puts the whole of ``packages/`` on the path, so an import
of ``brain_core.scopes`` (or anything else of brain_core) passes every test and
crash-loops the container at start (the SPEC §85 incident). These two guards
fail in CI instead:

* a static scan: no module under ``assist/`` imports brain_core beyond ``instance``;
* the real thing: ``import assist.main`` in a fresh interpreter whose path holds
  brain-assist and a ``brain_core`` folder with only ``instance.py``, like ``/app``.
"""
import ast
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASSIST = HERE.parent / "assist"
CORE = HERE.parent.parent / "packages" / "brain_core"
# The files the Dockerfile copies into /app/brain_core/ (one COPY line): keep this list equal to it.
IMAGE_CORE = ("instance", "netguard", "dav", "crm_facts", "retention", "rawpaths", "sqlite_migrate")

IMAGE_CORE += ("model_roles",)   # its own COPY line in the Dockerfile (SPEC 826.6)
IMAGE_CORE += ("job_models",)    # its own COPY line too (SPEC 840)
IMAGE_CORE += ("llm_text",)      # its own COPY line too: the one reading of a completion answer
IMAGE_CORE += ("prom",)          # its own COPY line too (/metrics, reliability audit 2026-12-04)
IMAGE_CORE += ("llm_guard",)     # and this one (audit Q4-1)
IMAGE_CORE += ("compat_env",)    # and this one (SPEC 947.2.1: old env names, stdlib only)
IMAGE_CORE += ("categories", "modules", "addons")   # SPEC 950: the category list, the module table, the add-on manifest reader (stdlib only)
IMAGE_CORE += ("sqlite_migrate",)   # the versioned SQLite runner of the per-feature stores (own COPY line, stdlib only)
IMAGE_CORE += ("files_session",)   # the short-lived ERI Files session token reference (own COPY line, stdlib only)
IMAGE_CORE += ("assistant_name",)  # the assistant-name validator instance.py imports (stdlib only, in the instance.py COPY line)
IMAGE_CORE_SUBFILES = {"auth": ("actorsig",)}   # single files of a sub-package (`COPY packages/brain_core/auth/actorsig.py ...`, stdlib only)
IMAGE_CORE_PACKAGES = ("files",)     # whole directories the Dockerfile copies (`COPY packages/brain_core/files/ ...`)


def _brain_core_imports(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "brain_core" or a.name.startswith("brain_core."):
                    yield a.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module \
                and (node.module == "brain_core" or node.module.startswith("brain_core.")):
            if node.module == "brain_core":
                yield from ("brain_core." + a.name for a in node.names)
            else:
                yield node.module


def test_assist_imports_only_the_brain_core_files_of_the_image():
    bad = []
    for f in sorted(ASSIST.rglob("*.py")):
        for name in _brain_core_imports(ast.parse(f.read_text(encoding="utf-8"), str(f))):
            parts = name.split(".")
            top = parts[1]
            if top in IMAGE_CORE_SUBFILES and len(parts) > 2 and parts[2] in IMAGE_CORE_SUBFILES[top]:
                continue
            if top not in IMAGE_CORE and top not in IMAGE_CORE_PACKAGES:
                bad.append(f"{f.relative_to(ASSIST.parent)}: {name}")
    assert not bad, ("the brain-assist image has only brain_core/{instance,netguard,dav,retention,rawpaths,sqlite_migrate}.py: copy what you need "
                     "(see assist/tickets/sync/rules.py) instead of importing it: " + "; ".join(bad))


def test_assist_main_imports_with_the_image_layout(tmp_path):
    app = tmp_path / "app"
    (app / "brain_core").mkdir(parents=True)
    for mod in IMAGE_CORE:
        shutil.copy(CORE / f"{mod}.py", app / "brain_core" / f"{mod}.py")
    for sub, mods in IMAGE_CORE_SUBFILES.items():
        (app / "brain_core" / sub).mkdir()
        for mod in mods:
            shutil.copy(CORE / sub / f"{mod}.py", app / "brain_core" / sub / f"{mod}.py")
    for pkg in IMAGE_CORE_PACKAGES:
        shutil.copytree(CORE / pkg, app / "brain_core" / pkg, ignore=shutil.ignore_patterns("test_*", "testdata", "__pycache__"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env.update(PYTHONPATH=f"{app}{os.pathsep}{HERE.parent}", PYTHONDONTWRITEBYTECODE="1",
               CHAT_HISTORY_STORE=str(tmp_path / "history.sqlite"))
    r = subprocess.run([sys.executable, "-c", "import assist.main"], cwd=str(app), env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-3000:]


def test_the_files_package_imports_only_what_the_image_has():
    """`brain_core/files/` is copied whole into the image: it may import the stdlib, httpx and `brain_core.netguard`, and
    nothing else of brain_core (no connectors, no scopes)."""
    bad = []
    for f in sorted((CORE / "files").glob("*.py")):
        if f.name.startswith("test_") or f.name == "testing.py":
            continue
        tree = ast.parse(f.read_text(encoding="utf-8"), str(f))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level >= 2:      # `from .. import x` / `from ..mod import x`
                mods = {a.name for a in node.names} if not node.module else {node.module.split(".")[0]}
                bad += [f"{f.name}: {m}" for m in mods if m not in ("netguard",)]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module and node.module.startswith("brain_core"):
                bad.append(f"{f.name}: {node.module}")
    assert not bad, "brain_core/files may import only netguard from the rest of brain_core: " + "; ".join(bad)
