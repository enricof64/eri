# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for vision capability in the model registry."""
import os

import pytest

from assist import model_registry


@pytest.fixture
def clean_vision_env(monkeypatch):
    """Ensure MODEL_VISION_IDS is not set before the test."""
    monkeypatch.delenv("MODEL_VISION_IDS", raising=False)


class TestModelVision:
    """Test vision capability in Model dataclass and registry."""

    def test_model_dataclass_vision_field(self):
        """Model dataclass should have vision field with default False."""
        m = model_registry.Model(
            "test", "litellm", "test", "Test Model",
            uses=("chat",), code_roles=(),
        )
        assert hasattr(m, "vision")
        assert m.vision is False

    def test_model_dataclass_vision_true(self):
        """Model with vision=True should preserve it."""
        m = model_registry.Model(
            "test", "litellm", "test", "Test Model",
            uses=("chat",), code_roles=(),
            vision=True,
        )
        assert m.vision is True


class TestParseVision:
    """Test vision parsing in registry documents."""

    def test_parse_vision_from_raw(self, clean_vision_env):
        """Model with "vision": true in raw data should have vision=True."""
        doc = {
            "providers": [{"id": "test-provider", "kind": "litellm"}],
            "models": [
                {"id": "vision-model", "provider": "test-provider", "vision": True},
                {"id": "text-model", "provider": "test-provider", "vision": False},
            ],
            "defaults": {"chat": "text-model"},
        }
        reg, warnings = model_registry.parse(doc)

        assert reg.models["vision-model"].vision is True
        assert reg.models["text-model"].vision is False

    def test_parse_vision_from_env(self, monkeypatch, clean_vision_env):
        """Models listed in MODEL_VISION_IDS env should have vision=True."""
        monkeypatch.setenv("MODEL_VISION_IDS", "vision-model, other-vision")

        doc = {
            "providers": [{"id": "test-provider", "kind": "litellm"}],
            "models": [
                {"id": "vision-model", "provider": "test-provider"},
                {"id": "text-model", "provider": "test-provider"},
                {"id": "other-vision", "provider": "test-provider"},
            ],
            "defaults": {"chat": "text-model"},
        }
        reg, warnings = model_registry.parse(doc)

        assert reg.models["vision-model"].vision is True
        assert reg.models["text-model"].vision is False
        assert reg.models["other-vision"].vision is True

    def test_parse_vision_env_case_insensitive(self, monkeypatch, clean_vision_env):
        """MODEL_VISION_IDS should be case-insensitive."""
        monkeypatch.setenv("MODEL_VISION_IDS", "Vision-Model, UPPER-ID")

        doc = {
            "providers": [{"id": "test-provider", "kind": "litellm"}],
            "models": [
                {"id": "vision-model", "provider": "test-provider"},
                {"id": "upper-id", "provider": "test-provider"},
            ],
            "defaults": {"chat": "upper-id"},
        }
        reg, warnings = model_registry.parse(doc)

        assert reg.models["vision-model"].vision is True
        assert reg.models["upper-id"].vision is True


class TestVisibleVision:
    """Test vision in visible() output."""

    def test_visible_includes_vision(self, clean_vision_env):
        """visible() should include vision field in each row."""
        doc = {
            "providers": [{"id": "test-provider", "kind": "litellm"}],
            "models": [
                {"id": "vision-model", "provider": "test-provider", "vision": True},
                {"id": "text-model", "provider": "test-provider", "vision": False},
            ],
            "defaults": {"chat": "text-model"},
        }
        reg, _ = model_registry.parse(doc)
        rows = model_registry.visible("user", "chat", reg)

        vision_row = next((r for r in rows if r["id"] == "vision-model"), None)
        text_row = next((r for r in rows if r["id"] == "text-model"), None)

        assert vision_row is not None
        assert vision_row["vision"] is True
        assert text_row is not None
        assert text_row["vision"] is False
