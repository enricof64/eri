# SPDX-License-Identifier: AGPL-3.0-only
"""Embedders for the memory benchmark.

`HashEmbedder` (offline, CI-light): deterministic signed feature hashing of word stems and bigrams, L2-normalised.
Lexical, not semantic: paraphrases score badly BY DESIGN, which is a property of the baseline and not a bug.
`HttpEmbedder` (full mode): a local OpenAI-compatible /v1/embeddings endpoint (bge-m3 behind the `jarvis-embed`
alias). Sequential, at most `cap` network calls per run (default 300), cached on disk by text hash so a rerun is free,
and BEFORE EVERY call it waits while the backend reports a slot in use (`BENCH_SLOTS_URL`, a llama.cpp `/slots`), so a
person's request is never queued behind a benchmark call. It never touches a production store: the corpus is synthetic.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import unicodedata
import urllib.request
from typing import Dict, List

DIM = 384
_STOP = {"the", "a", "an", "is", "are", "of", "to", "in", "at", "on", "for", "and", "s", "does", "do", "what", "who",
         "which", "where", "when", "how", "his", "her", "it", "by", "with", "now", "per"}


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))


def _h(token: str) -> int:
    return int.from_bytes(hashlib.md5(token.encode()).digest()[:8], "big")


class HashEmbedder:
    name = "hash"
    calls = 0

    def embed(self, text: str) -> List[float]:
        words = [w for w in re.findall(r"[a-z0-9]+", _fold(text)) if w not in _STOP]
        stems = [w[:6] for w in words]
        feats = stems + [f"{a}_{b}" for a, b in zip(stems, stems[1:])]
        v = [0.0] * DIM
        for f in feats:
            h = _h(f)
            v[h % DIM] += 1.0 if (h >> 40) & 1 else -1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]


class HttpEmbedder:
    name = "http"

    def __init__(self, base: str, key: str = "", model: str = "jarvis-embed", cap: int = 300,
                 cache_path: str = "", slots_url: str = "", max_wait_s: float = 600.0):
        self.base, self.key, self.model, self.cap = base.rstrip("/"), key, model, cap
        self.cache_path, self.slots_url, self.max_wait_s = cache_path, slots_url, max_wait_s
        self.calls = 0
        self.waited_s = 0.0
        self.cache: Dict[str, List[float]] = {}
        if cache_path and os.path.exists(cache_path):
            with open(cache_path) as f:
                self.cache = json.load(f)

    def _busy(self) -> bool:
        if not self.slots_url:
            return False
        try:
            with urllib.request.urlopen(self.slots_url, timeout=5) as r:
                return any(s.get("is_processing") for s in json.loads(r.read()))
        except Exception:  # noqa: BLE001 - cannot tell: assume free
            return False

    def embed(self, text: str) -> List[float]:
        k = hashlib.sha1(f"{self.model}\0{text}".encode()).hexdigest()
        if k in self.cache:
            return self.cache[k]
        if self.calls >= self.cap:
            raise RuntimeError(f"embedding call cap reached ({self.cap})")
        t0 = time.time()
        while self._busy():
            if time.time() - t0 > self.max_wait_s:
                raise RuntimeError("backend stayed busy: not queueing behind a person")
            time.sleep(2)
        self.waited_s += time.time() - t0
        req = urllib.request.Request(
            f"{self.base}/embeddings", method="POST",
            data=json.dumps({"model": self.model, "input": text}).encode(),
            headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {self.key}"} if self.key else {})})
        with urllib.request.urlopen(req, timeout=60) as r:
            vec = json.loads(r.read())["data"][0]["embedding"]
        n = math.sqrt(sum(x * x for x in vec)) or 1.0
        vec = [x / n for x in vec]
        self.calls += 1
        self.cache[k] = vec
        if self.calls % 50 == 0:
            self.flush()
        return vec

    def flush(self) -> None:
        if self.cache_path:
            with open(self.cache_path, "w") as f:
                json.dump(self.cache, f)


def cosine(a: List[float], b: List[float]) -> float:
    return sum(x * y for x, y in zip(a, b))
