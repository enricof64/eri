#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Bundled models (compose profile `models`): fetch, verify, generate the llama-swap config.

Standard library only: it runs inside the already-built mem0-api image, as a
one-shot service (`models-init`), and on the host in the tests.

    eri_models.py init     download what the tier needs (+ extras), verify, write config.yaml
    eri_models.py config   print the llama-swap config for what is installed
    eri_models.py list     the catalog, with the fit for ERI_MODELS_BUDGET_GB

Environment (all optional except where stated):
    MODELS_DIR           volume mount point (default /models)
    ERI_MODELS_CATALOG   catalog.json (default: next to this file)
    ERI_MODELS_TIER      tiny | cpu | cpu-moe | 8gb | 16gb | 24gb | 32gb  (required for init)
    ERI_MODELS_EXTRA     comma list of catalog ids added on top of the tier
    ERI_MODELS_ACCEPT    comma list of ids whose licence you accept (needed
                         only for entries with licence_accept=true)
    ERI_MODELS_GPU       1 = offload layers to the GPU (default 0)
    ERI_MODELS_MIN_FREE_GB  headroom kept free after the download (default 2)

Not in scope on purpose: arbitrary URLs, repositories outside the catalog.
"""
import hashlib
import json
import os
import re
import shutil
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHAT_ALIAS = "local-chat"
THINK_ALIAS = "local-think"
HF = "https://huggingface.co"
_SAFE = re.compile(r"^[A-Za-z0-9._-]+$")
_REPO = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")


class ModelsError(Exception):
    pass


def load_catalog(path=None):
    p = Path(path or os.environ.get("ERI_MODELS_CATALOG") or HERE / "catalog.json")
    cat = json.loads(p.read_text(encoding="utf-8"))
    ids = set()
    for m in cat["models"]:
        if m["id"] in ids:
            raise ModelsError(f"duplicate catalog id {m['id']}")
        ids.add(m["id"])
        if not _REPO.match(m["repo"]) or not _SAFE.match(m["file"]) or not m["file"].endswith(".gguf"):
            raise ModelsError(f"{m['id']}: unsafe repo/file")
        if not re.fullmatch(r"[0-9a-f]{64}", m["sha256"]):
            raise ModelsError(f"{m['id']}: bad sha256")
        if m["role"] not in ("chat", "embed", "vision"):
            raise ModelsError(f"{m['id']}: bad role")
    return cat


EMBED_ONLY_TIER = "embed"


def by_id(cat):
    return {m["id"]: m for m in cat["models"]}


def selection(cat, tier, extra=()):
    """Ordered, de-duplicated list of catalog entries for a tier + extras."""
    ids = by_id(cat)
    t = next((x for x in cat["tiers"] if x["id"] == tier), None)
    if tier == EMBED_ONLY_TIER:
        # `./install.sh --with-embeddings` (SPEC §830.1): the embedder alone, no chat
        # model; every hardware tier names the same embedder.
        t = {"chat": None, "embed": cat["tiers"][0]["embed"]}
    if t is None:
        raise ModelsError(f"unknown tier '{tier}' (one of: {', '.join(x['id'] for x in cat['tiers'])}, {EMBED_ONLY_TIER})")
    want = [t["chat"], t["embed"]] + [e for e in extra if e]
    want = [w for w in want if w]
    out = []
    for i in want:
        if i not in ids:
            raise ModelsError(f"unknown model id '{i}' (see: eri_models.py list)")
        if ids[i] not in out:
            out.append(ids[i])
    return out


def check_licences(models, accepted):
    pending = [m for m in models if m.get("licence_accept") and m["id"] not in accepted]
    if pending:
        lines = ", ".join(f"{m['id']} ({m['licence']})" for m in pending)
        raise ModelsError(
            f"licence not accepted for: {lines}. Read the licence in the model repository, "
            "then list the id in ERI_MODELS_ACCEPT (install.sh --accept-licence ID)."
        )


def needed_bytes(models, mdir):
    n = 0
    for m in models:
        f = Path(mdir) / m["file"]
        if f.exists() and f.stat().st_size == m["size"]:
            continue
        part = Path(str(f) + ".part")
        have = part.stat().st_size if part.exists() else 0
        n += max(m["size"] - have, 0)
    return n


def disk_guard(models, mdir, min_free_gb, free_bytes=None):
    free = shutil.disk_usage(mdir).free if free_bytes is None else free_bytes
    need = needed_bytes(models, mdir) + int(min_free_gb * 1024**3)
    if free < need:
        raise ModelsError(
            f"not enough disk space: {free / 1024**3:.1f} GB free, "
            f"{need / 1024**3:.1f} GB needed (download + {min_free_gb} GB headroom). Nothing was downloaded."
        )


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def download(m, mdir, opener=urllib.request.urlopen, log=print):
    dest = Path(mdir) / m["file"]
    mark = Path(str(dest) + ".verified")
    if dest.exists() and dest.stat().st_size == m["size"]:
        if (mark.exists() and mark.read_text().strip() == m["sha256"]) or sha256_of(dest) == m["sha256"]:
            mark.write_text(m["sha256"])
            log(f"  {m['id']}: already present, hash ok")
            return
    part = Path(str(dest) + ".part")
    have = part.stat().st_size if part.exists() else 0
    if have > m["size"]:
        part.unlink()
        have = 0
    url = f"{HF}/{m['repo']}/resolve/main/{m['file']}"
    if have < m["size"]:
        req = urllib.request.Request(url, headers={"User-Agent": "eri-models/1"})
        if have:
            req.add_header("Range", f"bytes={have}-")
        log(f"  {m['id']}: {m['size'] / 1024**3:.2f} GB from {m['repo']} (resume at {have / 1024**2:.0f} MB)")
        with opener(req, timeout=60) as r:
            if have and getattr(r, "status", 200) != 206:
                have = 0  # server ignored Range: start over
            with open(part, "ab" if have else "wb") as fh:
                done, last = have, 0
                while True:
                    blk = r.read(1 << 20)
                    if not blk:
                        break
                    fh.write(blk)
                    done += len(blk)
                    if done - last >= 256 * 1024**2:
                        last = done
                        log(f"    {done * 100 // m['size']}%")
    if part.stat().st_size != m["size"]:
        raise ModelsError(f"{m['id']}: incomplete download ({part.stat().st_size} of {m['size']} bytes); run again to resume")
    if sha256_of(part) != m["sha256"]:
        part.unlink()
        raise ModelsError(f"{m['id']}: sha256 mismatch: the file was removed, nothing was installed")
    os.replace(part, dest)
    os.chmod(dest, 0o644)
    mark.write_text(m["sha256"])
    log(f"  {m['id']}: hash ok")


def gen_config(models, gpu, mdir="/models"):
    """llama-swap config (YAML written by hand: no dependency).

    Qwen3.5/3.6/3.8 think by default. Each chat model is served twice with the
    same weights: `<id>` (alias local-chat for the first one) with thinking OFF
    for the assistant, and `<id>-think` (alias local-think) with thinking ON.
    The two never run together (group `chat`, swap): switching reloads the model,
    which the host page cache makes a matter of seconds."""
    ngl = 99 if gpu else 0
    lines = ["# Generated by models/eri_models.py - edit the catalog/env, not this file.",
             "healthCheckTimeout: 300", "logLevel: info", "models:"]
    chat = [m for m in models if m["role"] == "chat"]
    embed = [m for m in models if m["role"] == "embed"]
    members = []
    for i, m in enumerate(chat):
        base = (f'/app/llama-server --host 127.0.0.1 --port ${{PORT}} -m {mdir}/{m["file"]} '
                f'-c {m.get("ctx", 16384)} -ngl {ngl} --jinja -np 1 -fa on --cache-type-k q8_0 --cache-type-v q8_0')
        for suffix, think, alias in (("", "false", CHAT_ALIAS), ("-think", "true", THINK_ALIAS)):
            mid = m["id"] + suffix
            members.append(mid)
            lines += [f'  "{mid}":',
                      f"    cmd: {base} --chat-template-kwargs '{{\"enable_thinking\":{think}}}'",
                      "    ttl: 0"]
            if i == 0:
                lines += [f'    aliases: ["{alias}"]']
    for m in embed[:1]:
        lines += [f'  "{m["id"]}":',
                  f'    cmd: /app/llama-server --host 127.0.0.1 --port ${{PORT}} -m {mdir}/{m["file"]} '
                  f'--embeddings --pooling cls -c 8192 -b 8192 -ub 8192 -ngl 0',
                  "    ttl: 0",
                  f'    aliases: ["{m.get("alias", "bge-m3")}"]']
    lines += ["groups:"]
    if members:   # an embeddings-only install has no chat model: llama-swap must not see an empty group
        lines += ["  chat:", "    swap: true", "    exclusive: false",
                  "    members: [" + ", ".join(f'"{x}"' for x in members) + "]"]
    lines += ["  embed:", "    swap: false", "    exclusive: false", "    persistent: true",
              "    members: [" + ", ".join(f'"{m["id"]}"' for m in embed[:1]) + "]"]
    return "\n".join(lines) + "\n"


def _csv(name):
    return [x.strip() for x in os.environ.get(name, "").split(",") if x.strip()]


def cmd_init():
    mdir = Path(os.environ.get("MODELS_DIR", "/models"))
    mdir.mkdir(parents=True, exist_ok=True)
    cat = load_catalog()
    models = selection(cat, os.environ.get("ERI_MODELS_TIER", ""), _csv("ERI_MODELS_EXTRA"))
    check_licences(models, set(_csv("ERI_MODELS_ACCEPT")))
    disk_guard(models, mdir, float(os.environ.get("ERI_MODELS_MIN_FREE_GB", "2")))
    print(f"models: {', '.join(m['id'] for m in models)}")
    for m in models:
        download(m, mdir)
    gpu = os.environ.get("ERI_MODELS_GPU", "0") == "1"
    cfg = mdir / "config.yaml"
    tmp = Path(str(cfg) + ".tmp")
    tmp.write_text(gen_config(models, gpu, str(mdir)), encoding="utf-8")
    os.replace(tmp, cfg)
    os.chmod(cfg, 0o644)
    print("models: ready")


def cmd_list():
    cat = load_catalog()
    budget = float(os.environ.get("ERI_MODELS_BUDGET_GB", "0") or 0)
    for m in cat["models"]:
        fit = "" if not budget else ("fits" if budget >= m["min_mem_gb"] else "too big")
        print(f"{m['id']:22} {m['role']:6} {m['size'] / 1024**3:6.1f} GB  {m['licence']:11} min {m['min_mem_gb']:>2} GB  {fit}")


def main(argv):
    try:
        if len(argv) > 1 and argv[1] == "init":
            cmd_init()
        elif len(argv) > 1 and argv[1] == "config":
            cat = load_catalog()
            print(gen_config(selection(cat, os.environ["ERI_MODELS_TIER"], _csv("ERI_MODELS_EXTRA")),
                             os.environ.get("ERI_MODELS_GPU", "0") == "1"), end="")
        elif len(argv) > 1 and argv[1] == "list":
            cmd_list()
        else:
            print(__doc__)
            return 2
    except (ModelsError, OSError, KeyError) as e:
        print(f"models: STOP: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
