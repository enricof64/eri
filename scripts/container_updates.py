#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Aggiornamenti dei container — snapshot per la dashboard (Sistema → Aggiornamenti).

Gira sull'HOST (ha il socket Docker), non in un container esposto al web: la
dashboard legge solo il file JSON che questo script scrive, attraverso
mem0-api (GET /v1/system/updates, solo amministratori) che lo monta in sola
lettura. Nessun container web-facing ha bisogno del socket Docker.

Cosa fa, senza mai scaricare un'immagine (niente `docker pull`):

  1. `docker inspect` di tutti i container e delle loro immagini: nome,
     progetto compose, riferimento immagine, stato, digest in esecuzione
     (RepoDigests dell'immagine del container, non del tag), data di build;
  2. chiede a Diun (container `diun`, `diun image inspect --raw`) l'ultimo
     digest che ha visto nel registry per quel nome:tag — Diun controlla già
     ogni 6 ore, qui non si rifà il suo lavoro;
  3. solo per le immagini FISSATE (tag di versione, `sha-<commit>`, digest,
     oppure `diun.enable=false`) e per quelle che Diun non conosce, interroga
     il registry: HEAD del manifest (gratis anche su Docker Hub) e, per i tag
     di versione, l'elenco dei tag. Token anonimo; per i registry in cui
     l'host ha fatto `docker login` (ghcr.io per le nostre immagini private)
     usa quelle credenziali, mai stampate. Risposte in cache su disco
     (CACHE_TTL_S), timeout corti, best effort: un registry che non risponde
     rende la riga «sconosciuto», non fa fallire lo snapshot;
  4. per le nostre immagini `sha-<commit>` confronta con `latest` (= ultima
     build di main) e, se `gh` è disponibile, conta i commit di distanza.

Uso (su un filesystem senza bit di esecuzione: sempre `python3 file`):

    python3 /opt/second-brain/container-updates.py --print     # prova, sola lettura
    python3 /opt/second-brain/container-updates.py \
        --out /srv/second-brain/updates/containers.json

La logica di stato (`assess`, `version_updates`, `is_prerelease`) è pura e ha
i suoi test in tests/test_container_updates.py.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

SCHEMA = 1
HTTP_TIMEOUT_S = 10
CACHE_TTL_S = 5 * 3600          # una corsa ogni 6h: la cache serve alle riesecuzioni
MAX_TAG_PAGES = 30              # Docker Hub: postgres ha migliaia di tag
USER_AGENT = "second-brain-container-updates/1"

# ── Stati ─────────────────────────────────────────────────────────────────────
UPDATED = "aggiornato"
UPDATE = "aggiornamento_disponibile"
PINNED_OK = "fissata_aggiornata"
PINNED_UPDATE = "fissata_nuova_versione"
NIGHTLY = "nightly"
LOCAL = "locale"
UNKNOWN = "sconosciuto"
STATUSES = (UPDATE, PINNED_UPDATE, UPDATED, PINNED_OK, NIGHTLY, LOCAL, UNKNOWN)
NEEDS_UPDATE = (UPDATE, PINNED_UPDATE)

# ── Pre-release / canali di sviluppo ─────────────────────────────────────────
# Un tag che corrisponde a uno di questi NON conta mai come «versione più
# nuova», e un container che gira su uno di questi è «nightly» (badge neutro,
# fuori dal conteggio «da aggiornare»: ogni notte c'è un digest nuovo, non è un
# aggiornamento da fare). Si estende con CONTAINER_UPDATES_PRERELEASE
# (espressioni regolari separate da virgola).
PRERELEASE_PATTERNS: Tuple[str, ...] = (
    r"nightly", r"\bdev(el(op(ment)?)?)?\b", r"edge", r"canary", r"beta", r"alpha",
    r"(^|[-_.])rc[-_.]?\d*($|[-_.])", r"preview", r"snapshot", r"\btest(ing)?\b",
    r"unstable", r"^(main|master|develop|trunk)([-_.].*)?$", r"^latest[-_.]",
    r"[-_.](main|master|develop|trunk)$", r"(^|[-_.])(19|20)\d{6}($|[-_.])",
    r"[-_.]pre\d*($|[-_.])", r"[-_.]b\d+$", r"[-_.]a\d+$", r"\d(a|b|rc)\d+$",
)

# Tag "di canale" su cui gira un container: rolling, nessuna versione da
# confrontare. `latest-*` (es. latest-cuda) qui NON c'è: è l'ultima stabile in
# una variante, si tratta come `latest`.
CHANNEL_PATTERNS: Tuple[str, ...] = tuple(p for p in PRERELEASE_PATTERNS if p != r"^latest[-_.]")


def _patterns(base: Iterable[str]) -> List[re.Pattern]:
    extra = [p.strip() for p in os.environ.get("CONTAINER_UPDATES_PRERELEASE", "").split(",") if p.strip()]
    return [re.compile(p, re.I) for p in list(base) + extra]


def is_prerelease(tag: str, patterns: Optional[Iterable[str]] = None) -> bool:
    """True per nightly/dev/rc/beta/branch/date-stamped: mai «versione stabile»."""
    return any(p.search(tag or "") for p in _patterns(patterns or PRERELEASE_PATTERNS))


def is_channel(tag: str) -> bool:
    """Il container gira su un canale di sviluppo (mealie:nightly, litellm:main-latest)."""
    return any(p.search(tag or "") for p in _patterns(CHANNEL_PATTERNS))


# ── Riferimenti immagine ─────────────────────────────────────────────────────
def parse_ref(ref: str) -> Dict[str, Optional[str]]:
    """`postgres:16-alpine` → registry docker.io, repo library/postgres, tag 16-alpine."""
    ref = (ref or "").strip()
    digest = None
    if "@" in ref:
        ref, digest = ref.split("@", 1)
    tag = None
    last = ref.rsplit("/", 1)[-1]
    if ":" in last:
        ref, tag = ref.rsplit(":", 1)
    parts = ref.split("/")
    if len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        registry, repo = parts[0], "/".join(parts[1:])
    else:
        registry, repo = "docker.io", ref
    if registry in ("docker.io", "index.docker.io") and "/" not in repo:
        repo = "library/" + repo
    if registry == "index.docker.io":
        registry = "docker.io"
    if not tag and not digest:
        tag = "latest"
    return {"registry": registry, "repo": repo, "tag": tag, "digest": digest,
            "name": f"{registry}/{repo}"}


_SHA_TAG = re.compile(r"^sha-[0-9a-f]{7,40}$")
_VERSION = re.compile(r"^(?P<prefix>v?)(?P<nums>\d+(?:\.\d+)+)(?P<suffix>.*)$")


def tag_kind(tag: Optional[str], digest: Optional[str] = None) -> str:
    """digest | sha | version | channel | floating."""
    if digest and not tag:
        return "digest"
    if not tag:
        return "floating"
    if _SHA_TAG.match(tag):
        return "sha"
    if is_channel(tag):
        return "channel"
    if _VERSION.match(tag):
        return "version"
    return "floating"


def _split_version(tag: str) -> Optional[Tuple[str, Tuple[int, ...], str]]:
    m = _VERSION.match(tag or "")
    if not m:
        return None
    return m["prefix"], tuple(int(x) for x in m["nums"].split(".")), m["suffix"]


def version_updates(current: str, tags: Iterable[str]) -> Dict[str, Any]:
    """Versioni stabili più nuove di `current` fra `tags`, stessa forma.

    Stessa forma = stesso prefisso (`v`), stesso numero di componenti, stesso
    suffisso (`-cuda`, `-alpine`): `v3.2.2-cuda` si confronta solo con
    `v3.X.Y-cuda`. La «linea» è la stessa major (per 0.x la stessa 0.minor,
    come vuole semver: lì la minor rompe). Restituisce
    {"line_latest": tag|None, "latest": tag|None, "major_only": bool}.
    """
    out = {"line_latest": None, "latest": None, "major_only": False}
    cur = _split_version(current)
    if not cur or is_prerelease(current):
        return out
    prefix, nums, suffix = cur
    line_len = 2 if nums[0] == 0 else 1
    best_line = best_all = None
    for t in tags:
        if t == current or is_prerelease(t):
            continue
        v = _split_version(t)
        if not v or v[0] != prefix or v[2] != suffix or len(v[1]) != len(nums):
            continue
        # Un tag datato (20261012) accanto a un semver (1.4.2) non è una versione
        # più nuova: è un altro schema di numerazione.
        if (v[1][0] >= 1000) != (nums[0] >= 1000):
            continue
        if v[1] <= nums:
            continue
        if best_all is None or v[1] > best_all[1]:
            best_all = (t, v[1])
        if v[1][:line_len] == nums[:line_len] and (best_line is None or v[1] > best_line[1]):
            best_line = (t, v[1])
    out["line_latest"] = best_line[0] if best_line else None
    out["latest"] = best_all[0] if best_all else None
    out["major_only"] = bool(best_all and not best_line)
    return out


# ── Logica di stato (pura) ───────────────────────────────────────────────────
def assess(c: Dict[str, Any]) -> Dict[str, Any]:
    """Stato di un container da fatti già raccolti. Nessun I/O.

    Chiavi lette da `c`:
      tag_kind, diun_enabled (bool), running_digests (lista sha256:…),
      local_only (bool: immagine senza RepoDigests = build locale),
      tag_digest (digest attuale del tag: Diun o registry, None se ignoto),
      versions ({line_latest, latest, major_only} o None se non controllato),
      build ({latest_digest, running_revision, latest_revision} per sha-).
    Restituisce {status, pinned, pin_reason, reason}.
    """
    kind = c.get("tag_kind") or "floating"
    running = set(c.get("running_digests") or [])
    pinned = kind in ("sha", "version", "digest") or not c.get("diun_enabled", True)
    pin_reason = None
    if kind in ("sha", "version", "digest"):
        pin_reason = kind
    elif pinned:
        pin_reason = "diun_disabled"
    res = {"pinned": pinned, "pin_reason": pin_reason}

    if c.get("local_only"):
        return {**res, "status": LOCAL, "reason": "build_locale"}
    if kind == "channel":
        return {**res, "pinned": False, "pin_reason": None, "status": NIGHTLY, "reason": "canale_sviluppo"}

    tag_digest = c.get("tag_digest")
    same_tag_changed = bool(tag_digest and running and tag_digest not in running)

    if kind == "sha":
        b = c.get("build") or {}
        latest = b.get("latest_digest")
        if not latest:
            return {**res, "status": UNKNOWN, "reason": "nessun_latest"}
        if latest in running:
            return {**res, "status": PINNED_OK, "reason": "ultima_build"}
        rr, lr = b.get("running_revision"), b.get("latest_revision")
        if rr and lr and rr == lr:
            return {**res, "status": PINNED_OK, "reason": "stessa_revisione"}
        return {**res, "status": PINNED_UPDATE, "reason": "nuova_build"}

    if kind == "version":
        v = c.get("versions")
        if v and (v.get("line_latest") or v.get("latest")):
            return {**res, "status": PINNED_UPDATE,
                    "reason": "nuova_major" if v.get("major_only") else "nuova_versione"}
        if same_tag_changed:
            return {**res, "status": PINNED_UPDATE, "reason": "nuova_build_stesso_tag"}
        if v is None and not tag_digest:
            return {**res, "status": UNKNOWN, "reason": "registry_non_raggiungibile"}
        return {**res, "status": PINNED_OK, "reason": "ultima_versione"}

    # floating o digest: si confronta il digest del tag
    if not tag_digest or not running:
        return {**res, "status": UNKNOWN, "reason": "digest_ignoto"}
    if pinned:
        return {**res, "status": PINNED_UPDATE if same_tag_changed else PINNED_OK,
                "reason": "digest_cambiato" if same_tag_changed else "digest_uguale"}
    return {**res, "status": UPDATE if same_tag_changed else UPDATED,
            "reason": "digest_cambiato" if same_tag_changed else "digest_uguale"}


def summarize(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    by = {s: 0 for s in STATUSES}
    for r in rows:
        by[r.get("status", UNKNOWN)] = by.get(r.get("status", UNKNOWN), 0) + 1
    return {
        "total": len(rows),
        "da_aggiornare": by[UPDATE] + by[PINNED_UPDATE],
        "aggiornati": by[UPDATED],
        "fissati": by[PINNED_OK] + by[PINNED_UPDATE],
        "fissati_aggiornati": by[PINNED_OK],
        "nightly": by[NIGHTLY],
        "locali": by[LOCAL],
        "sconosciuti": by[UNKNOWN],
        "by_status": by,
    }


# ── Docker (sola lettura) ────────────────────────────────────────────────────
def _docker_bin() -> str:
    for p in (shutil.which("docker"), "/usr/bin/docker", "/usr/local/bin/docker"):
        if p and os.path.exists(p):
            return p
    raise SystemExit("docker non trovato")


def _run(args: List[str], timeout: int = 120) -> str:
    r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    return r.stdout


def _json_stream(text: str) -> List[Any]:
    dec, i, out = json.JSONDecoder(), 0, []
    while i < len(text):
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            break
        try:
            obj, i = dec.raw_decode(text, i)
        except ValueError:
            break
        out.append(obj)
    return out


def docker_facts(docker: str) -> Tuple[List[dict], Dict[str, dict], Dict[str, dict]]:
    ids = _run([docker, "ps", "-aq", "--no-trunc"]).split()
    containers = json.loads(_run([docker, "inspect", *ids]) or "[]") if ids else []
    img_ids = sorted({c.get("Image") for c in containers if c.get("Image")})
    images = {i["Id"]: i for i in (json.loads(_run([docker, "image", "inspect", *img_ids]) or "[]") if img_ids else [])}
    # Cosa punta OGGI il riferimento (per «già scaricata, basta ricreare»).
    refs = sorted({(c.get("Config") or {}).get("Image") for c in containers} - {None})
    by_ref: Dict[str, dict] = {}
    if refs:
        try:
            found = json.loads(_run([docker, "image", "inspect", *refs]) or "[]")
        except ValueError:
            found = []
        for img in found:
            for t in img.get("RepoTags") or []:
                by_ref[t] = img
    return containers, images, by_ref


def diun_manifests(docker: str, names: List[str], container: str = "diun") -> Dict[str, Dict[str, dict]]:
    """{nome_normalizzato: {tag: {digest, created}}} da `diun image inspect`."""
    if not names:
        return {}
    script = 'for n in "$@"; do diun image inspect --image "$n" --raw 2>/dev/null; echo; done'
    try:
        text = _run([docker, "exec", container, "sh", "-c", script, "sh", *names], timeout=300)
    except Exception:
        return {}
    out: Dict[str, Dict[str, dict]] = {}
    for obj in _json_stream(text):
        img = (obj or {}).get("image") or {}
        name = img.get("name")
        if not name:
            continue
        out[name] = {m["tag"]: {"digest": m.get("digest"), "created": m.get("created")}
                     for m in img.get("manifests") or [] if m.get("tag")}
    return out


# ── Registry (anonimo o con le credenziali di `docker login`) ────────────────
_ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
])


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


class Registry:
    def __init__(self, cache_path: Optional[str] = None, docker_config: str = "/root/.docker/config.json"):
        self.cache_path = cache_path
        self.cache: Dict[str, Any] = {}
        if cache_path and os.path.exists(cache_path):
            try:
                with open(cache_path) as f:
                    self.cache = json.load(f)
            except Exception:
                self.cache = {}
        self.tokens: Dict[str, str] = {}
        self.creds: Dict[str, str] = {}
        try:
            with open(docker_config) as f:
                for k, v in (json.load(f).get("auths") or {}).items():
                    if v.get("auth"):
                        self.creds[urllib.parse.urlparse(k).netloc or k] = v["auth"]
        except Exception:
            pass
        self.errors: List[str] = []

    @staticmethod
    def host(registry: str) -> str:
        return "registry-1.docker.io" if registry == "docker.io" else registry

    def _cached(self, key: str, ttl: int, fn):
        hit = self.cache.get(key)
        if hit and time.time() - hit.get("at", 0) < ttl:
            return hit.get("v")
        v = fn()
        if v is not None:
            self.cache[key] = {"at": time.time(), "v": v}
        return v

    def save(self):
        if not self.cache_path:
            return
        now = time.time()
        keep = {k: v for k, v in self.cache.items() if now - v.get("at", 0) < 24 * 3600}
        try:
            _atomic_write(self.cache_path, json.dumps(keep))
        except Exception:
            pass

    def _token(self, registry: str, repo: str, challenge: str) -> Optional[str]:
        key = f"{registry}/{repo}"
        if key in self.tokens:
            return self.tokens[key]
        params = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        realm = params.pop("realm", None)
        if not realm:
            return None
        params.setdefault("scope", f"repository:{repo}:pull")
        req = urllib.request.Request(realm + "?" + urllib.parse.urlencode(params),
                                     headers={"User-Agent": USER_AGENT})
        cred = self.creds.get(registry) or (self.creds.get("index.docker.io") if registry == "docker.io" else None)
        if cred:
            req.add_header("Authorization", "Basic " + cred)
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:
            d = json.load(r)
        tok = d.get("token") or d.get("access_token")
        self.tokens[key] = tok
        return tok

    def _request(self, registry: str, repo: str, path: str, method: str = "GET",
                 accept: Optional[str] = None):
        url = f"https://{self.host(registry)}/v2/{repo}/{path}"
        retried = False
        for _ in range(4):
            headers = {"User-Agent": USER_AGENT}
            if accept:
                headers["Accept"] = accept
            tok = self.tokens.get(f"{registry}/{repo}")
            if tok and urllib.parse.urlparse(url).netloc == self.host(registry):
                headers["Authorization"] = "Bearer " + tok
            req = urllib.request.Request(url, method=method, headers=headers)
            try:
                return _opener.open(req, timeout=HTTP_TIMEOUT_S)
            except urllib.error.HTTPError as e:
                if e.code == 401 and not retried:
                    # token assente o scaduto a metà paginazione: uno nuovo, una volta
                    retried = True
                    self.tokens.pop(f"{registry}/{repo}", None)
                    ch = e.headers.get("WWW-Authenticate", "")
                    if ch.lower().startswith("bearer") and self._token(registry, repo, ch):
                        continue
                if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                    # redirect (CDN dei blob, lscr.io → ghcr.io): senza credenziali
                    url = urllib.parse.urljoin(url, e.headers["Location"])
                    if urllib.parse.urlparse(url).netloc != self.host(registry):
                        return urllib.request.urlopen(
                            urllib.request.Request(url, headers={"User-Agent": USER_AGENT}),
                            timeout=HTTP_TIMEOUT_S)
                    continue
                raise
        raise RuntimeError("troppi redirect")

    def digest(self, registry: str, repo: str, tag: str) -> Optional[str]:
        def fetch():
            try:
                with self._request(registry, repo, f"manifests/{tag}", "HEAD", _ACCEPT) as r:
                    return r.headers.get("Docker-Content-Digest")
            except Exception as e:
                self.errors.append(f"digest {registry}/{repo}:{tag}: {type(e).__name__}")
                return None
        return self._cached(f"d|{registry}/{repo}:{tag}", 3600, fetch)

    def tags(self, registry: str, repo: str, start_after: str = "") -> Optional[List[str]]:
        """Elenco dei tag. `start_after` sfrutta l'ordine lessicale della
        distribution spec (`last=`): per `v3.2.2` si parte da «v» e si saltano le
        migliaia di `commit-…`/`pr-…` (immich: >20.000 tag). Un registry che
        ignora `last` restituisce semplicemente tutto dall'inizio."""
        def fetch():
            out: List[str] = []
            path = "tags/list?n=1000" + (f"&last={urllib.parse.quote(start_after)}" if start_after else "")
            try:
                for _ in range(MAX_TAG_PAGES):
                    with self._request(registry, repo, path) as r:
                        out += (json.load(r).get("tags") or [])
                        link = r.headers.get("Link", "")
                    m = re.search(r"<([^>]+)>", link)
                    if not m:
                        break
                    nxt = urllib.parse.urlparse(m.group(1))
                    path = "tags/list?" + nxt.query
                return out
            except Exception as e:
                self.errors.append(f"tags {registry}/{repo}: {type(e).__name__}")
                return out or None
        return self._cached(f"t|{registry}/{repo}|{start_after}", CACHE_TTL_S, fetch)

    def labels(self, registry: str, repo: str, ref: str) -> Optional[dict]:
        """Label OCI (revision, created) dell'immagine linux/amd64 di `ref`."""
        def fetch():
            try:
                with self._request(registry, repo, f"manifests/{ref}", accept=_ACCEPT) as r:
                    m = json.load(r)
                if m.get("manifests"):
                    pick = next((x for x in m["manifests"]
                                 if (x.get("platform") or {}).get("architecture") == "amd64"
                                 and (x.get("platform") or {}).get("os") == "linux"), m["manifests"][0])
                    with self._request(registry, repo, f"manifests/{pick['digest']}", accept=_ACCEPT) as r:
                        m = json.load(r)
                cfg = (m.get("config") or {}).get("digest")
                if not cfg:
                    return None
                with self._request(registry, repo, f"blobs/{cfg}") as r:
                    conf = json.load(r)
                return {"labels": (conf.get("config") or {}).get("Labels") or {},
                        "created": conf.get("created")}
            except Exception as e:
                self.errors.append(f"labels {registry}/{repo}@{ref[:19]}: {type(e).__name__}")
                return None
        return self._cached(f"l|{registry}/{repo}@{ref}", 24 * 3600 if ref.startswith("sha256:") else 3600, fetch)


def commits_behind(source: Optional[str], old: Optional[str], new: Optional[str]) -> Optional[int]:
    """Commit fra due revisioni, via `gh` (se c'è e ha accesso). Best effort."""
    if not (source and old and new) or old == new:
        return 0 if (old and old == new) else None
    m = re.match(r"https://github\.com/([^/]+/[^/#?]+)", source)
    gh = shutil.which("gh") or ("/usr/local/bin/gh" if os.path.exists("/usr/local/bin/gh") else None)
    if not m or not gh:
        return None
    try:
        out = _run([gh, "api", f"repos/{m.group(1)}/compare/{old}...{new}", "--jq", ".ahead_by"], timeout=20)
        return int(out.strip())
    except Exception:
        return None


# ── Raccolta ─────────────────────────────────────────────────────────────────
def _short(d: Optional[str]) -> Optional[str]:
    return d[:19] if d else None


def collect(use_registry: bool = True, cache_path: Optional[str] = None,
            diun_container: str = "diun") -> Dict[str, Any]:
    t0 = time.monotonic()
    docker = _docker_bin()
    containers, images, by_ref = docker_facts(docker)

    rows: List[Dict[str, Any]] = []
    for c in containers:
        cfg = c.get("Config") or {}
        labels = cfg.get("Labels") or {}
        ref = cfg.get("Image") or ""
        img = images.get(c.get("Image") or "") or {}
        p = parse_ref(ref)
        # `docker inspect` mette in Config.Image l'ID se il container è nato da un ID.
        if re.fullmatch(r"(sha256:)?[0-9a-f]{12,64}", ref):
            p = {"registry": None, "repo": None, "tag": None, "digest": None, "name": None}
        repo_digests = [d.split("@", 1)[1] for d in img.get("RepoDigests") or []
                        if p["name"] and parse_ref(d)["name"] == p["name"]]
        all_digests = img.get("RepoDigests") or []
        olabels = ((img.get("Config") or {}).get("Labels")) or {}
        cur = by_ref.get(ref) or by_ref.get(f"{ref}:latest")
        rows.append({
            "name": (c.get("Name") or "").lstrip("/"),
            "project": labels.get("com.docker.compose.project") or None,
            "service": labels.get("com.docker.compose.service") or None,
            "image": ref,
            "registry": p["registry"], "repo": p["repo"], "tag": p["tag"],
            "_name": p["name"], "_pin_digest": p["digest"],
            "state": (c.get("State") or {}).get("Status"),
            "diun_enabled": str(labels.get("diun.enable", "true")).lower() != "false",
            "tag_kind": tag_kind(p["tag"], p["digest"]),
            "running_digests": repo_digests,
            "local_only": not all_digests or not p["name"],
            "image_created": img.get("Created"),
            "revision": olabels.get("org.opencontainers.image.revision"),
            "source": olabels.get("org.opencontainers.image.source"),
            "local_newer": bool(cur and img and cur.get("Id") != img.get("Id")),
        })

    # Diun: solo i nomi che ci servono, una exec sola.
    names = sorted({r["_name"] for r in rows if r["_name"] and not r["local_only"]})
    diun = diun_manifests(docker, names, diun_container)
    reg = Registry(cache_path) if use_registry else None

    def enrich(r: Dict[str, Any]):
        if r["local_only"]:
            return
        m = (diun.get(r["_name"]) or {}).get(r["tag"] or "") or {}
        r["tag_digest"], r["update_created"] = m.get("digest"), m.get("created")
        r["digest_source"] = "diun" if r["tag_digest"] else None
        if r["_pin_digest"]:
            # Fissata per digest: il «tag» è quello che il riferimento contiene.
            r["running_digests"] = r["running_digests"] or [r["_pin_digest"]]
        if not reg:
            return
        if not r["tag_digest"] and r["tag"] and r["tag_kind"] != "sha":
            r["tag_digest"] = reg.digest(r["registry"], r["repo"], r["tag"])
            r["digest_source"] = "registry" if r["tag_digest"] else None
        if r["tag_kind"] == "version":
            tags = reg.tags(r["registry"], r["repo"], "u~" if r["tag"].startswith("v") else "")
            r["versions"] = version_updates(r["tag"], tags) if tags is not None else None
        elif r["tag_kind"] == "channel":
            # Facoltativo: l'ultima stabile accanto al nightly, se si riesce a dirla.
            tags = reg.tags(r["registry"], r["repo"]) or []
            stable = [t for t in tags if _VERSION.match(t) and not is_prerelease(t)
                      and _split_version(t)[2] == "" and _split_version(t)[1][0] < 1000]
            if stable:
                r["stable_latest"] = max(stable, key=lambda t: _split_version(t)[1])
        elif r["tag_kind"] == "sha":
            latest = reg.digest(r["registry"], r["repo"], "latest")
            b = {"latest_digest": latest, "running_revision": r["revision"], "latest_revision": None}
            if latest and latest not in r["running_digests"]:
                lab = reg.labels(r["registry"], r["repo"], latest) or {}
                b["latest_revision"] = (lab.get("labels") or {}).get("org.opencontainers.image.revision")
                r["update_created"] = lab.get("created")
                b["commits_behind"] = commits_behind(r["source"], r["revision"], b["latest_revision"])
            r["build"] = b

    for r in rows:
        r.setdefault("versions", None)
    # Il registry si interroga una volta per repo (cache in memoria + disco):
    # thread pochi, per non farsi limitare.
    with ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(enrich, rows))

    out_rows = []
    for r in rows:
        a = assess(r)
        b = r.get("build") or {}
        out_rows.append({
            "name": r["name"], "project": r["project"], "service": r["service"],
            "image": r["image"], "tag": r["tag"], "state": r["state"],
            "status": a["status"], "reason": a["reason"],
            "pinned": a["pinned"], "pin_reason": a["pin_reason"],
            "running_digest": _short((r["running_digests"] or [None])[0]),
            "latest_digest": _short(r.get("tag_digest") or b.get("latest_digest")),
            "digest_source": r.get("digest_source"),
            "image_created": r["image_created"],
            "update_created": r.get("update_created") if a["status"] in NEEDS_UPDATE else None,
            "local_newer": r["local_newer"] and a["status"] in NEEDS_UPDATE,
            "versions": r.get("versions"),
            "stable_latest": r.get("stable_latest"),
            "commits_behind": b.get("commits_behind"),
            "revision": (r["revision"] or "")[:7] or None,
            "latest_revision": (b.get("latest_revision") or "")[:7] or None,
        })
    out_rows.sort(key=lambda x: ((x["project"] or "~"), x["name"]))
    if reg:
        reg.save()
    return {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "duration_s": round(time.monotonic() - t0, 1),
        "sources": {"diun": bool(diun), "registry": bool(reg)},
        "summary": summarize(out_rows),
        "containers": out_rows,
        "errors": (reg.errors[:50] if reg else []),
    }


def _atomic_write(path: str, text: str):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=d)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", help="file JSON da scrivere (atomico)")
    ap.add_argument("--print", action="store_true", help="stampa lo snapshot su stdout")
    ap.add_argument("--no-registry", action="store_true", help="solo Docker + Diun")
    ap.add_argument("--cache", help="cache del registry (default: accanto a --out)")
    ap.add_argument("--diun-container", default="diun")
    a = ap.parse_args(argv)
    if not a.out and not a.print:
        ap.error("serve --out o --print")
    cache = a.cache or (os.path.join(os.path.dirname(os.path.abspath(a.out)), ".registry-cache.json")
                        if a.out else None)
    snap = collect(use_registry=not a.no_registry, cache_path=cache, diun_container=a.diun_container)
    text = json.dumps(snap, ensure_ascii=False, indent=1)
    if a.out:
        _atomic_write(a.out, text)
    if a.print:
        print(text)
    s = snap["summary"]
    print(f"container: {s['total']} · da aggiornare {s['da_aggiornare']} · aggiornati {s['aggiornati']} · "
          f"fissati {s['fissati']} · nightly {s['nightly']} · locali {s['locali']} · sconosciuti {s['sconosciuti']}"
          f" · {snap['duration_s']}s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
