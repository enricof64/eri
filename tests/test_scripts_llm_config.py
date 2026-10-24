"""Tests for scripts/_secrets.py LLM configuration functions."""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

import pytest


@pytest.fixture
def repo_root():
    """Return the repository root (parent of tests/)."""
    return Path(__file__).resolve().parents[1]


@pytest.fixture
def scripts_secrets(repo_root, monkeypatch):
    """Load scripts/_secrets.py as a module, with a clean cache."""
    # Set BRAIN_ENV_FILE to a nonexistent path to avoid reading the real config
    with tempfile.TemporaryDirectory() as tmpdir:
        env_file = os.path.join(tmpdir, "nonexistent.env")
        monkeypatch.setenv("BRAIN_ENV_FILE", env_file)

        # Clear any cached module
        spec = importlib.util.spec_from_file_location(
            "scripts_secrets", repo_root / "scripts" / "_secrets.py"
        )
        module = importlib.util.module_from_spec(spec)

        # Reset the module's cache
        if hasattr(module, "_cache"):
            module._cache = None

        spec.loader.exec_module(module)
        yield module

        # Clean up sys.modules if it was added
        if "scripts_secrets" in sys.modules:
            del sys.modules["scripts_secrets"]


def test_llm_chat_url_with_llm_url(scripts_secrets, monkeypatch):
    """LLM_URL wins if set."""
    # Reset cache
    scripts_secrets._cache = None

    monkeypatch.setenv("LLM_URL", "http://example.test/chat/completions")
    result = scripts_secrets.llm_chat_url()
    assert result == "http://example.test/chat/completions"


def test_llm_chat_url_with_llm_base_url(scripts_secrets, monkeypatch):
    """LLM_BASE_URL is used when LLM_URL is not set."""
    # Reset cache
    scripts_secrets._cache = None

    monkeypatch.delenv("LLM_URL", raising=False)
    monkeypatch.setenv("LLM_BASE_URL", "http://llm.example.test/v1/")
    result = scripts_secrets.llm_chat_url()
    assert result == "http://llm.example.test/v1/chat/completions"


def test_llm_chat_url_with_llm_base_url_no_trailing_slash(scripts_secrets, monkeypatch):
    """LLM_BASE_URL without trailing slash is handled correctly."""
    # Reset cache
    scripts_secrets._cache = None

    monkeypatch.delenv("LLM_URL", raising=False)
    monkeypatch.setenv("LLM_BASE_URL", "http://llm.example.test/v1")
    result = scripts_secrets.llm_chat_url()
    assert result == "http://llm.example.test/v1/chat/completions"


def test_llm_chat_url_missing_raises(scripts_secrets, monkeypatch):
    """SystemExit when neither LLM_URL nor LLM_BASE_URL is set."""
    # Reset cache
    scripts_secrets._cache = None

    monkeypatch.delenv("LLM_URL", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)

    with pytest.raises(SystemExit):
        scripts_secrets.llm_chat_url()


def test_llm_model_set(scripts_secrets, monkeypatch):
    """llm_model() returns the configured model."""
    # Reset cache
    scripts_secrets._cache = None

    monkeypatch.setenv("LLM_MODEL", "m1")
    result = scripts_secrets.llm_model()
    assert result == "m1"


def test_llm_model_missing_raises(scripts_secrets, monkeypatch):
    """SystemExit when LLM_MODEL is not set."""
    # Reset cache
    scripts_secrets._cache = None

    monkeypatch.delenv("LLM_MODEL", raising=False)

    with pytest.raises(SystemExit):
        scripts_secrets.llm_model()


def test_hardcoded_values_not_present(repo_root):
    """Static check: 10 scripts must not contain hardcoded endpoint or model."""
    scripts = [
        "consolidate.py",
        "full-consolidation.py",
        "hierarchy.py",
        "memory-hygiene.py",
        "weekly-digest.py",
        "health_insights.py",
        "backfill-categories.py",
        "backfill-rag-categories.py",
        "insights.py",
        "backfill-fact-keys.py",
    ]

    for script in scripts:
        path = repo_root / "scripts" / script
        content = path.read_text(encoding="utf-8")

        # Check for hardcoded localhost:8083
        assert "localhost:8083" not in content, f"{script} contains localhost:8083"

        # Check for hardcoded eri-nothink (as a string literal, not in comments)
        # We need to be careful not to match comments or variable names
        lines = content.split("\n")
        for i, line in enumerate(lines, 1):
            # Skip comment lines
            stripped = line.split("#")[0].strip()
            # Check if "eri-nothink" appears as a string literal
            if '"eri-nothink"' in stripped or "'eri-nothink'" in stripped:
                raise AssertionError(f"{script} line {i} contains 'eri-nothink' as a string literal")
