#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""ERI export: one mechanism, one manifest, for every module.

Each module (files, mail, contacts and calendar, finance, brain...) contributes an exporter that writes
plain, tool-independent files. This script runs them, and writes a `MANIFEST.json` next to the files:
format and module versions, counts, byte sizes and sha256 of every file. The manifest never contains content.

    eri-export.py run     --config export.json [--module NAME ...] [--dest DIR] [--keep N]
    eri-export.py verify  GENERATION_DIR [--max-age-h H]
    eri-export.py restore GENERATION_DIR --module NAME [--apply]
    eri-export.py list    --config export.json

Everything that is specific to an installation (paths, commands, owners) comes from the config file; see
docs/dev/eri-export.md for the format, the exporter kinds and the restore hook contract. Standard library only.
Exit codes: 0 ok, 1 a module failed or a check failed, 2 usage error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

TOOL_VERSION = "1"
FORMAT_VERSION = 1
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
GEN_RE = re.compile(r"^\d{8}-\d{6}$")
DEFAULT_OWNER_KEYS = ("user_id", "owner", "owner_scope", "owner_id")
README = """ERI export: plain files, one folder per module.
MANIFEST.json lists every file with its size and sha256 (no content).
Check this folder with:  eri-export.py verify <this folder>
"""


class ExportError(Exception):
    pass


def log(msg: str) -> None:
    print(f"[eri-export] {msg}", flush=True)


# ------------------------------------------------------------------ files
def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def safe_rel(rel: str) -> bool:
    return bool(rel) and not rel.startswith("/") and "\\" not in rel and ".." not in rel.split("/")


def chmod_tree(root: str) -> None:
    for dirpath, dirs, files in os.walk(root):
        os.chmod(dirpath, 0o700)
        for name in files:
            os.chmod(os.path.join(dirpath, name), 0o600)


def walk_files(root: str) -> list:
    """Regular files under root as sorted relative POSIX paths; symlinks are refused, not followed."""
    out = []
    for dirpath, dirs, files in os.walk(root):
        for name in dirs + files:
            if os.path.islink(os.path.join(dirpath, name)):
                raise ExportError("symbolic link in the export tree")
        for name in files:
            out.append(os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/"))
    return sorted(out)


# ------------------------------------------------------------------ record checks
def count_records(path: str, rel: str) -> int | None:
    """Records in a file whose format we know; None for the rest. Raises ExportError on a malformed file."""
    if rel.endswith(".jsonl"):
        n = 0
        with open(path, encoding="utf-8") as f:
            for i, line in enumerate(f, 1):
                if line.strip():
                    try:
                        json.loads(line)
                    except ValueError:
                        raise ExportError(f"{rel}: line {i} is not JSON") from None
                    n += 1
        return n
    if rel.endswith(".json"):
        try:
            with open(path, encoding="utf-8") as f:
                json.load(f)
        except ValueError:
            raise ExportError(f"{rel}: not valid JSON") from None
        return None
    if rel.endswith(".vcf") or rel.endswith(".ics"):
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        kind = "VCARD" if rel.endswith(".vcf") else "VCALENDAR"
        begins = len(re.findall(rf"^BEGIN:{kind}\s*$", text, re.M))
        ends = len(re.findall(rf"^END:{kind}\s*$", text, re.M))
        if begins != ends:
            raise ExportError(f"{rel}: BEGIN/END {kind} do not match")
        return begins
    return None


def check_scope(path: str, rel: str, scope: dict) -> None:
    """Every .jsonl row that carries an ownership field must belong to scope['owner'] (structural, never a text grep)."""
    if not rel.endswith(".jsonl") or not scope or not scope.get("owner"):
        return
    owner = str(scope["owner"]).lower()
    keys = scope.get("keys") or DEFAULT_OWNER_KEYS
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                continue
            for k in keys:
                v = row.get(k)
                if isinstance(v, str) and v and v.lower() != owner:
                    raise ExportError(f"SCOPING: {rel}: line {i} belongs to another owner")


def is_opaque(rel: str, opaque) -> bool:
    """True for a file under one of the module's `opaque` folders: a person's own files, kept byte for byte. They are
    hashed and counted in bytes, never parsed (a user's own .json or .jsonl may be anything) and never scope-checked."""
    return any(rel == p.rstrip("/") or rel.startswith(p.rstrip("/") + "/") for p in (opaque or ()))


def describe_module(root: str, mod_dir: str, scope: dict, opaque=()) -> tuple[list, dict]:
    """Walk one written module folder -> (file entries, counts). Applies the format and scope checks."""
    entries, records, total = [], 0, 0
    for rel in walk_files(mod_dir):
        full = os.path.join(mod_dir, rel)
        n = None if is_opaque(rel, opaque) else count_records(full, rel)
        if not is_opaque(rel, opaque):
            check_scope(full, rel, scope)
        size = os.path.getsize(full)
        entry = {"path": rel, "bytes": size, "sha256": sha256_file(full)}
        if n is not None:
            entry["records"] = n
            records += n
        entries.append(entry)
        total += size
    return entries, {"files": len(entries), "bytes": total, "records": records}


def content_hash(modules: dict) -> str:
    h = hashlib.sha256()
    for name in sorted(modules):
        for e in modules[name].get("files", []):
            h.update(f"{name}/{e['path']}\0{e['sha256']}\n".encode())
    return h.hexdigest()


# ------------------------------------------------------------------ exporters
# An exporter is a function (out_dir, options) -> dict with optional keys:
#   "records": number of records the SOURCE says it exported (compared with what was written)
#   "version": the module's own data-format version (a string)
def exp_tree(out: str, opts: dict) -> dict:
    """Copy a directory tree of plain files (a mirror a module already keeps)."""
    src = opts.get("source")
    if not src or not os.path.isdir(src):
        raise ExportError("source folder missing")
    for rel in walk_files(src):
        dst = os.path.join(out, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(os.path.join(src, rel), dst)
    return {}


def exp_command(out: str, opts: dict) -> dict:
    """Run an argv (no shell) that writes its files under $ERI_EXPORT_OUT. It reads its own credentials itself."""
    argv = opts.get("command")
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        raise ExportError("'command' must be a non-empty list of strings")
    env = dict(os.environ, ERI_EXPORT_OUT=out)
    try:
        r = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=int(opts.get("timeout", 3600)))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ExportError(f"command failed to run ({type(e).__name__})") from None
    if r.returncode != 0:      # its output is not echoed: it could carry data
        raise ExportError(f"command exited with {r.returncode}")
    info_path = os.path.join(out, ".export-info.json")
    if os.path.exists(info_path):
        with open(info_path, encoding="utf-8") as f:
            info = json.load(f)
        os.remove(info_path)
        return info if isinstance(info, dict) else {}
    return {}


def exp_python(out: str, opts: dict) -> dict:
    """Load a Python file that defines `export(out_dir, options) -> dict`."""
    path = opts.get("path")
    if not path or not os.path.isfile(path):
        raise ExportError("exporter file missing")
    spec = importlib.util.spec_from_file_location("eri_export_plugin", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not callable(getattr(mod, "export", None)):
        raise ExportError("exporter file has no export()")
    info = mod.export(out, opts.get("options") or {})
    return info if isinstance(info, dict) else {}


KINDS = {"tree": exp_tree, "command": exp_command, "python": exp_python}


# ------------------------------------------------------------------ config
def load_config(path: str | None) -> dict:
    path = path or os.environ.get("ERI_EXPORT_CONFIG")
    if not path:
        raise ExportError("no config: use --config or ERI_EXPORT_CONFIG")
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        raise ExportError(f"config unreadable ({type(e).__name__})") from None
    mods = cfg.get("modules")
    if not isinstance(mods, dict) or not mods:
        raise ExportError("config needs a non-empty 'modules' object")
    for name, m in mods.items():
        if not NAME_RE.match(name):
            raise ExportError(f"module name {name!r} is not allowed")
        if m.get("kind") not in KINDS:
            raise ExportError(f"module {name}: kind must be one of {sorted(KINDS)}")
    return cfg


# ------------------------------------------------------------------ run
def export_module(name: str, m: dict, tmp_gen: str) -> dict:
    """Write one module under tmp_gen/<name>; return its manifest entry. Nothing stays on disk when it fails."""
    mod_dir = os.path.join(tmp_gen, name)
    os.makedirs(mod_dir, mode=0o700)
    entry = {"kind": m["kind"], "restore": "hook" if m.get("restore") else "none"}
    scope = m.get("scope") or {}
    if scope:
        entry["scope"] = scope
    opaque = m.get("opaque") or []
    if not (isinstance(opaque, list) and all(isinstance(p, str) and safe_rel(p.rstrip("/")) for p in opaque)):
        raise ExportError(f"module {name}: 'opaque' must be a list of relative folders")
    if opaque:
        entry["opaque"] = opaque
    try:
        info = KINDS[m["kind"]](mod_dir, m)
        files, counts = describe_module(tmp_gen, mod_dir, scope, opaque)
        if not files and not m.get("allow_empty"):
            raise ExportError("the exporter wrote no files")
        declared = info.get("records")
        if declared is not None and declared != counts["records"]:
            raise ExportError(f"records written ({counts['records']}) differ from the source ({declared})")
        if declared is not None:
            counts["records_declared"] = declared
        entry.update(status="ok", version=str(info.get("version", m.get("version", "1"))),
                     counts=counts, files=files)
    except Exception as e:     # one module failing never blocks the others
        shutil.rmtree(mod_dir, ignore_errors=True)
        # a plugin may raise its own exception and mark it `eri_export_public = True`: its text is written by the plugin and
        # never carries data (the same rule as ExportError)
        msg = str(e) if isinstance(e, ExportError) or getattr(e, "eri_export_public", False) else type(e).__name__
        entry.update(status="error", error=msg[:300], files=[])
    return entry


def prune(dest: str, keep: int) -> None:
    gens = sorted(g for g in os.listdir(dest) if GEN_RE.match(g) and os.path.isdir(os.path.join(dest, g)))
    for g in gens[:-keep] if keep > 0 else []:
        shutil.rmtree(os.path.join(dest, g), ignore_errors=True)


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def cmd_run(args) -> int:
    cfg = load_config(args.config)
    dest = args.dest or cfg.get("dest")
    if not dest:
        raise ExportError("no destination: use --dest or 'dest' in the config")
    keep = args.keep if args.keep is not None else int(cfg.get("keep", 4))
    names = args.module or sorted(cfg["modules"])
    for n in names:
        if n not in cfg["modules"]:
            raise ExportError(f"unknown module {n!r}")
    os.makedirs(dest, mode=0o700, exist_ok=True)
    gen = now_utc().strftime("%Y%m%d-%H%M%S")
    tmp_gen = os.path.join(dest, f".tmp-{gen}-{os.getpid()}")
    os.makedirs(tmp_gen, mode=0o700)
    modules = {}
    try:
        for n in names:
            modules[n] = export_module(n, cfg["modules"][n], tmp_gen)
            e = modules[n]
            log(f"{n}: {e['status']}" + (f" ({e['counts']['files']} files, {e['counts']['records']} records)"
                                         if e["status"] == "ok" else f" - {e['error']}"))
        manifest = {"format_version": FORMAT_VERSION, "tool_version": TOOL_VERSION, "generation": gen,
                    "created_at": now_utc().strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "modules": modules, "content_sha256": content_hash(modules)}
        with open(os.path.join(tmp_gen, "MANIFEST.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, sort_keys=True)
        with open(os.path.join(tmp_gen, "README.txt"), "w", encoding="utf-8") as f:
            f.write(README)
        chmod_tree(tmp_gen)
        final = os.path.join(dest, gen)
        if os.path.exists(final):
            raise ExportError("generation already exists (run again in a second)")
        os.rename(tmp_gen, final)
    except BaseException:
        shutil.rmtree(tmp_gen, ignore_errors=True)
        raise
    link = os.path.join(dest, "latest")
    tmp_link = link + ".new"
    try:
        os.remove(tmp_link)
    except OSError:
        pass
    os.symlink(gen, tmp_link)
    os.replace(tmp_link, link)
    prune(dest, keep)
    failed = [n for n, e in modules.items() if e["status"] != "ok"]
    log(f"generation {gen}: {len(modules) - len(failed)} ok, {len(failed)} failed")
    return 1 if failed else 0


# ------------------------------------------------------------------ verify
def verify_generation(gen_dir: str, max_age_h: float | None = None) -> list:
    """List of problems (empty = consistent). Reads only the files; never needs the source or the config."""
    problems = []
    mpath = os.path.join(gen_dir, "MANIFEST.json")
    try:
        with open(mpath, encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, ValueError):
        return ["MANIFEST.json missing or not JSON"]
    if man.get("format_version") != FORMAT_VERSION:
        problems.append(f"unknown format_version {man.get('format_version')!r}")
    mods = man.get("modules")
    if not isinstance(mods, dict):
        return problems + ["manifest has no modules"]
    if content_hash(mods) != man.get("content_sha256"):
        problems.append("content_sha256 does not match the file list")
    known = set()
    for name, e in sorted(mods.items()):
        if e.get("status") != "ok":
            problems.append(f"{name}: module failed at export time ({e.get('error', 'no detail')})")
            continue
        if not NAME_RE.match(name):
            problems.append(f"{name}: bad module name")
            continue
        recs = 0
        for fe in e.get("files", []):
            rel = fe.get("path", "")
            if not safe_rel(rel):
                problems.append(f"{name}: unsafe path in manifest")
                continue
            full = os.path.join(gen_dir, name, rel)
            known.add(f"{name}/{rel}")
            if not os.path.isfile(full) or os.path.islink(full):
                problems.append(f"{name}/{rel}: missing")
                continue
            if os.path.getsize(full) != fe.get("bytes") or sha256_file(full) != fe.get("sha256"):
                problems.append(f"{name}/{rel}: size or sha256 differs")
                continue
            try:
                n = None if is_opaque(rel, e.get("opaque")) else count_records(full, rel)
                if not is_opaque(rel, e.get("opaque")):
                    check_scope(full, rel, e.get("scope") or {})
            except ExportError as ex:
                problems.append(f"{name}: {ex}")
                continue
            if n is not None:
                recs += n
                if n != fe.get("records"):
                    problems.append(f"{name}/{rel}: record count differs")
        if recs != e.get("counts", {}).get("records"):
            problems.append(f"{name}: total records differ from the manifest")
    for name in os.listdir(gen_dir):
        base = os.path.join(gen_dir, name)
        if os.path.isdir(base) and name in mods:
            for rel in walk_files(base):
                if f"{name}/{rel}" not in known and mods[name].get("status") == "ok":
                    problems.append(f"{name}/{rel}: file not in the manifest")
        elif os.path.isdir(base):
            problems.append(f"{name}: folder not in the manifest")
    if max_age_h is not None:
        try:
            created = dt.datetime.strptime(man.get("created_at", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
            age = (dt.datetime.now(dt.timezone.utc) - created).total_seconds() / 3600
            if age > max_age_h:
                problems.append(f"too old: {age:.1f} h (limit {max_age_h} h)")
        except ValueError:
            problems.append("created_at missing or unreadable")
    return problems


def cmd_verify(args) -> int:
    gen_dir = os.path.realpath(args.generation)
    if not os.path.isdir(gen_dir):
        raise ExportError("not a folder")
    problems = verify_generation(gen_dir, args.max_age_h)
    for p in problems:
        print(f"PROBLEM {p}")
    print("verify: " + ("FAILED" if problems else "ok"))
    return 1 if problems else 0


# ------------------------------------------------------------------ restore hook
def cmd_restore(args) -> int:
    """Run the module's restore hook on a verified generation. Dry run unless --apply."""
    gen_dir = os.path.realpath(args.generation)
    problems = verify_generation(gen_dir)
    if problems:
        for p in problems:
            print(f"PROBLEM {p}")
        print("restore refused: the generation does not verify")
        return 1
    cfg = load_config(args.config)
    m = cfg["modules"].get(args.module)
    if m is None:
        raise ExportError(f"unknown module {args.module!r}")
    hook = m.get("restore")
    if not hook:
        print(f"{args.module}: readable but not re-importable (no restore hook configured)")
        return 1
    if not (isinstance(hook, list) and all(isinstance(a, str) for a in hook)):
        raise ExportError("'restore' must be a list of strings")
    with open(os.path.join(gen_dir, "MANIFEST.json"), encoding="utf-8") as f:
        man = json.load(f)
    if man["modules"].get(args.module, {}).get("status") != "ok":
        raise ExportError("that module is not in this generation")
    env = dict(os.environ, ERI_EXPORT_MODULE=args.module,
               ERI_EXPORT_MODULE_DIR=os.path.join(gen_dir, args.module),
               ERI_EXPORT_MANIFEST=os.path.join(gen_dir, "MANIFEST.json"),
               ERI_EXPORT_APPLY="1" if args.apply else "0")
    print(f"{args.module}: running the restore hook ({'APPLY' if args.apply else 'dry run'})")
    return subprocess.run(hook, env=env, stdin=subprocess.DEVNULL).returncode


def cmd_list(args) -> int:
    cfg = load_config(args.config)
    for n, m in sorted(cfg["modules"].items()):
        print(f"{n}\t{m['kind']}\trestore={'hook' if m.get('restore') else 'none'}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="export every module, or the ones named with --module")
    r.add_argument("--config")
    r.add_argument("--dest")
    r.add_argument("--module", action="append")
    r.add_argument("--keep", type=int)
    v = sub.add_parser("verify", help="check a generation against its manifest")
    v.add_argument("generation")
    v.add_argument("--max-age-h", type=float)
    s = sub.add_parser("restore", help="run a module's restore hook (dry run unless --apply)")
    s.add_argument("generation")
    s.add_argument("--config")
    s.add_argument("--module", required=True)
    s.add_argument("--apply", action="store_true")
    li = sub.add_parser("list", help="list the configured modules")
    li.add_argument("--config")
    args = ap.parse_args(argv)
    try:
        return {"run": cmd_run, "verify": cmd_verify, "restore": cmd_restore, "list": cmd_list}[args.cmd](args)
    except ExportError as e:
        print(f"eri-export: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
