# SPDX-License-Identifier: AGPL-3.0-only
"""Client for an OpenAI-compatible embeddings endpoint (LiteLLM `eri-embed` -> llama-swap bge-m3)."""
from __future__ import annotations

import time
from typing import Optional, Sequence

import httpx
import numpy as np

from . import EMBED_DIM


class EmbedError(RuntimeError):
    pass


class Embedder:
    def __init__(self, base_url: str, model: str, api_key: str = "none", *, batch: int = 32,
                 max_chars: int = 2000, max_units_per_s: float = 0.0, timeout: float = 120.0,
                 embed_id: str = "bge-m3-fp16", retries: int = 4):
        self.base_url = base_url.rstrip("/")
        self.model, self.batch, self.max_chars = model, batch, max_chars
        self.max_units_per_s, self.retries = max_units_per_s, retries
        # the identity of the VECTOR SPACE, not of the endpoint alias: a build straight on llama-swap (`bge-m3`)
        # and a query through LiteLLM (`eri-embed`) produce the same vectors and must carry the same name
        self.name = embed_id
        self._c = httpx.Client(timeout=timeout, headers={"Authorization": f"Bearer {api_key}"})
        self._next_ok = 0.0
        self.units = 0
        self.seconds = 0.0

    def _call(self, texts: Sequence[str]) -> np.ndarray:
        last: Optional[Exception] = None
        for attempt in range(self.retries):
            try:
                r = self._c.post(f"{self.base_url}/embeddings", json={"model": self.model, "input": list(texts)})
                if r.status_code == 429 or r.status_code >= 500:
                    raise EmbedError(f"HTTP {r.status_code}")
                r.raise_for_status()
                data = sorted(r.json()["data"], key=lambda d: d["index"])
                arr = np.asarray([d["embedding"] for d in data], dtype=np.float32)
                if arr.shape != (len(texts), EMBED_DIM):
                    raise EmbedError(f"unexpected embedding shape {arr.shape}")
                return arr
            except (httpx.HTTPError, EmbedError, KeyError, ValueError) as e:
                last = e
                time.sleep(min(60, 2 ** attempt * 3))
        raise EmbedError(f"embedder unavailable: {last}")

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        """Embed texts in batches, honouring the units/s cap. Raises EmbedError after the retries."""
        out = []
        texts = [t[: self.max_chars] for t in texts]
        for i in range(0, len(texts), self.batch):
            part = texts[i:i + self.batch]
            if self.max_units_per_s > 0:
                wait = self._next_ok - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
            t0 = time.monotonic()
            out.append(self._call(part))
            dt = time.monotonic() - t0
            self.units += len(part)
            self.seconds += dt
            if self.max_units_per_s > 0:
                self._next_ok = time.monotonic() + len(part) / self.max_units_per_s - 0.0
        return np.vstack(out) if out else np.zeros((0, EMBED_DIM), np.float32)

    def embed_one(self, text: str) -> np.ndarray:
        return self.embed([text])[0]

    def alive(self) -> bool:
        try:
            self._call(["ping"])
            return True
        except EmbedError:
            return False
