# SPDX-License-Identifier: MPL-2.0
"""/v1/health/services probes only what this install has configured: an optional
service that is not set up is not listed, so it can never show red."""
import pytest

from conftest import srv  # noqa: F401  (puts the package on the path)
import brain_api.overview as ov

OPTIONAL = ("SIYUAN_TOKEN", "ASSIST_URL", "MONICA_URL", "MONICA_TOKEN")


@pytest.fixture
def clean(monkeypatch):
    for k in OPTIONAL + ("RERANK_URL",):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def names():
    return [n for n, _ in ov._health_targets()]


def test_bare_install_probes_the_core_and_the_stack_reranker(clean):
    assert names() == ["eri-brain-api", "eri-rag-api", "postgres", "reranker"]
    assert dict(ov._health_targets())["reranker"] == "http://reranker:7997/health"


def test_empty_rerank_url_means_no_reranker_probe(clean):
    clean.setenv("RERANK_URL", "")
    assert "reranker" not in names()


def test_optional_services_appear_only_when_configured(clean):
    clean.setenv("RERANK_URL", "")
    clean.setenv("SIYUAN_TOKEN", "t")
    clean.setenv("ASSIST_URL", "http://assist:8000")
    clean.setenv("MONICA_TOKEN", "t")
    assert names() == ["eri-brain-api", "eri-rag-api", "postgres", "siyuan", "brain-assist", "monica"]
