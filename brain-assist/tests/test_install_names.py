# SPDX-License-Identifier: AGPL-3.0-only
"""Names that belong to the install, not to the code (#378): the defaults are
the project's, an older install keeps its own through the environment."""
from assist import approvals, config
from assist.tools import ops


def test_agent_scope_defaults_to_the_seeded_agent(monkeypatch):
    monkeypatch.delenv("BRAIN_AGENT_USER", raising=False)
    assert config.agent_user_ids() == {"assistant"}


def test_agent_scope_of_an_older_install(monkeypatch):
    monkeypatch.setenv("BRAIN_AGENT_USER", "Jarvis, other ")
    assert config.agent_user_ids() == {"jarvis", "other"}


def test_rag_container_default_is_the_compose_service():
    assert approvals.RAG_CONTAINER == ops.RAG_CONTAINER == "eri-rag-api"
    assert "eri-rag-api" in approvals.RESTARTABLE and "eri-rag-api" in ops.CONTAINERS


def test_rag_url_default(monkeypatch):
    monkeypatch.delenv("RAG_API_URL", raising=False)
    config.reset()
    try:
        assert config.settings().rag_api == "http://eri-rag-api:8771"
    finally:
        config.reset()
