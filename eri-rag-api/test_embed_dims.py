# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §830.1: `dimensions` only for models that accept it, and a vector of
the wrong width is refused with the fix instead of reaching the vector(1024) column."""
import pytest

import test_isolation as ti
from brain_core import embed_dims

srv = ti.srv


class _Resp:
    def __init__(self, n):
        self.n = n

    def raise_for_status(self):
        pass

    def json(self):
        return {"data": [{"index": 0, "embedding": [0.1] * self.n}]}


def _patch(monkeypatch, model, mode, answer_width):
    seen = []
    monkeypatch.setattr(srv, "EMBED_MODEL", model)
    monkeypatch.setattr(srv, "EMBED_DIMS", embed_dims.load({"EMBED_DIMENSIONS_MODE": mode}, model=model))
    monkeypatch.setattr(srv.requests, "post", lambda url, json=None, **k: (seen.append(json), _Resp(answer_width))[1])
    return seen


def test_bge_m3_request_is_unchanged(monkeypatch):
    seen = _patch(monkeypatch, "bge-m3", "auto", 1024)
    assert len(srv.embed("x")) == 1024 and "dimensions" not in seen[0]


def test_openai_3_small_gets_dimensions(monkeypatch):
    seen = _patch(monkeypatch, "text-embedding-3-small", "auto", 1024)
    assert len(srv.embed("x")) == 1024 and seen[0]["dimensions"] == 1024


def test_wrong_width_is_refused_with_the_fix_and_not_retried(monkeypatch):
    seen = _patch(monkeypatch, "some-model", "auto", 1536)
    with pytest.raises(embed_dims.EmbedDimensionError) as e:
        srv.embed("x")
    assert "EMBED_DIMENSIONS_MODE=api" in str(e.value)
    assert len(seen) == 1          # no sequential fallback for a wrong model


def test_truncate_mode(monkeypatch):
    _patch(monkeypatch, "some-matryoshka", "truncate", 3072)
    assert len(srv.embed("x")) == 1024
