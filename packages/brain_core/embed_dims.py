# SPDX-License-Identifier: AGPL-3.0-only
"""One place that decides the width of the embedding vectors (SPEC §830.1).

The database columns are `vector(1024)` (migration 0001, `eri_rag`,
`mem0_memories`). That width is the contract; this module only helps a model
that does not natively produce 1024 numbers to meet it, and says exactly what to
do when it cannot. It never changes what an existing bge-m3 install sends or
stores: for a model that already answers 1024 numbers nothing happens.

Environment (all optional):

- `EMBED_DIMENSIONS`  the width to ask for; must equal the schema (1024).
  Anything else is refused with a message: other widths need a new database
  and are not supported by this release.
- `EMBED_DIMENSIONS_MODE`
    `auto`      (default) send `dimensions` to the API only for models known to
                accept it (`text-embedding-3-*`, any provider prefix);
    `api`       always send `dimensions` (the provider supports it: OpenAI
                text-embedding-3, Voyage, Cohere v3...: name the model, we do not guess);
    `truncate`  never send it; cut the vector to the first N numbers and
                L2-normalise. ONLY for models trained for it (Matryoshka);
                on any other model this destroys the search;
    `off`       never send it, never cut: the model must answer 1024 itself.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Any, List, Mapping, Optional, Sequence

SCHEMA_DIMENSIONS = 1024
MODES = ("auto", "api", "truncate", "off")
# Models whose API accepts `dimensions` (documented by their provider). The
# list is deliberately short: a model not here needs EMBED_DIMENSIONS_MODE=api.
AUTO_API_PREFIXES = ("text-embedding-3-",)


class EmbedConfigError(ValueError):
    """EMBED_DIMENSIONS / EMBED_DIMENSIONS_MODE has a value we refuse."""


class EmbedDimensionError(ValueError):
    """The embedder answered a width the database cannot store. The message
    is the fix; it never carries a key or a vector."""


@dataclass(frozen=True)
class EmbedDims:
    model: str
    target: int = SCHEMA_DIMENSIONS
    mode: str = "auto"

    @property
    def send_dimensions(self) -> bool:
        if self.mode == "api":
            return True
        if self.mode in ("off", "truncate"):
            return False
        base = self.model.strip().lower().rsplit("/", 1)[-1]
        return base.startswith(AUTO_API_PREFIXES)

    def apply(self, body: dict) -> dict:
        """The request body of /v1/embeddings, with `dimensions` when due."""
        if self.send_dimensions:
            body["dimensions"] = self.target
        return body

    def fit(self, vec: Sequence[float]) -> List[float]:
        """`vec` at the schema width, or EmbedDimensionError saying what to set."""
        n = len(vec)
        if n == self.target:
            return list(vec)
        if self.mode == "truncate" and n > self.target:
            cut = [float(x) for x in vec[: self.target]]
            norm = math.sqrt(sum(x * x for x in cut)) or 1.0
            return [x / norm for x in cut]
        raise EmbedDimensionError(dimension_help(self.model, n, self.target, self.mode))


def dimension_help(model: str, got: int, want: int = SCHEMA_DIMENSIONS, mode: str = "auto") -> str:
    """The one message every service and the installer smoke test show."""
    head = f"embedding model '{model}' answers {got} dimensions, ERI stores {want}. "
    if got > want:
        fix = ("Fix, one of: use a 1024-dimension model (bge-m3: `./install.sh --with-models`, or "
               "any endpoint that serves it); for OpenAI text-embedding-3-* or another provider that accepts "
               "the `dimensions` parameter set EMBED_DIMENSIONS_MODE=api in .env; for a model trained for "
               "truncation (Matryoshka) set EMBED_DIMENSIONS_MODE=truncate. Then ./install.sh. "
               "Do this BEFORE indexing anything: vectors of two models cannot be mixed.")
    else:
        fix = ("It is narrower than the database column and cannot be padded. Use a 1024-dimension "
               "model (bge-m3: `./install.sh --with-models`) or one that can produce 1024 "
               "(EMBED_DIMENSIONS_MODE=api for a provider that accepts `dimensions`).")
    return head + fix + f" (mode now: {mode})"


def load(env: Optional[Mapping[str, str]] = None, model: Optional[str] = None) -> EmbedDims:
    e = os.environ if env is None else env
    raw = (e.get("EMBED_DIMENSIONS") or "").strip()
    try:
        target = int(raw) if raw else SCHEMA_DIMENSIONS
    except ValueError:
        raise EmbedConfigError(f"EMBED_DIMENSIONS must be a number (got '{raw[:20]}').") from None
    if target != SCHEMA_DIMENSIONS:
        raise EmbedConfigError(
            f"EMBED_DIMENSIONS={target}: the database columns are vector({SCHEMA_DIMENSIONS}); "
            f"other widths need a fresh database and are not supported by this release. Remove the variable.")
    mode = (e.get("EMBED_DIMENSIONS_MODE") or "auto").strip().lower()
    if mode not in MODES:
        raise EmbedConfigError(f"EMBED_DIMENSIONS_MODE must be one of {', '.join(MODES)} (got '{mode[:20]}').")
    return EmbedDims(model=(model if model is not None else (e.get("EMBED_MODEL") or "")), target=target, mode=mode)
