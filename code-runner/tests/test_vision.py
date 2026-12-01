# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for image vision capability in models and egress."""
import json

import pytest

from code_runner import engine, egress, sessions


class TestVisionConfig:
    """Test vision capability in model configuration."""

    def test_config_files_vision_true(self):
        """Models with vision: true should have ["text", "image"] input."""
        models = [
            {"id": "vision-model", "vision": True, "context_window": 128000, "max_tokens": 4096},
            {"id": "text-model", "vision": False, "context_window": 128000, "max_tokens": 4096},
        ]
        files = engine.PiEngine.config_files(models, "http://example.com/v1", "token", "vision-model")
        cfg = json.loads(files["models.json"])

        vision_m = next(m for m in cfg["providers"]["eri"]["models"] if m["id"] == "vision-model")
        text_m = next(m for m in cfg["providers"]["eri"]["models"] if m["id"] == "text-model")

        assert vision_m["input"] == ["text", "image"]
        assert text_m["input"] == ["text"]

    def test_config_files_settings_autoresize(self):
        """settings.json should have images.autoResize: true."""
        models = [{"id": "test", "vision": False}]
        files = engine.PiEngine.config_files(models, "http://example.com/v1", "token", "test")
        settings = json.loads(files["settings.json"])

        assert "images" in settings
        assert settings["images"]["autoResize"] is True

    def test_command_includes_vision_note(self):
        """Pi command should always append VISION_NOTE."""
        cmd = engine.PiEngine.command("test", "sid")

        assert "--append-system-prompt" in cmd
        idx = cmd.index("--append-system-prompt")
        # Find the VISION_NOTE among the appended prompts
        vision_found = False
        while idx < len(cmd) - 1:
            if cmd[idx] == "--append-system-prompt" and idx + 1 < len(cmd):
                if "Images:" in cmd[idx + 1] and "read tool" in cmd[idx + 1]:
                    vision_found = True
                    break
            idx += 2 if idx < len(cmd) - 1 else 1
        assert vision_found, "VISION_NOTE not found in command"


class TestImageProblem:
    """Test image problem detection in egress."""

    def test_image_problem_ok(self):
        """Small image within limits should return empty string."""
        # Small 100-byte base64 image
        body = {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "what is this?"},
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * 100}},
                    ]
                }
            ]
        }
        problem = egress.image_problem(body, 8 * 1024 * 1024, 20)
        assert problem == ""

    def test_image_problem_too_large(self):
        """Image exceeding max size should return size error."""
        # 11 MB base64 image (too large, decodes to ~8.25 MB)
        large_b64 = "A" * (11 * 1024 * 1024)
        body = {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + large_b64}},
                    ]
                }
            ]
        }
        problem = egress.image_problem(body, 8 * 1024 * 1024, 20)
        assert "image too large" in problem
        assert "MB" in problem

    def test_image_problem_too_many(self):
        """Too many images should return count error."""
        body = {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{'A' * 1000}"}},
                    ] * 25  # 25 images
                }
            ]
        }
        problem = egress.image_problem(body, 8 * 1024 * 1024, 20)
        assert "too many images" in problem
        assert "25 > 20" in problem

    def test_image_problem_non_list_content(self):
        """Non-list content should be ignored."""
        body = {
            "messages": [
                {
                    "role": "user",
                    "content": "just a string, no images",
                }
            ]
        }
        problem = egress.image_problem(body, 8 * 1024 * 1024, 20)
        assert problem == ""

    def test_image_problem_string_url(self):
        """Image URL as plain string (not dict) should be handled."""
        body = {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": "data:image/png;base64," + "A" * 1000},
                    ]
                }
            ]
        }
        problem = egress.image_problem(body, 8 * 1024 * 1024, 20)
        assert problem == ""


class TestAttachmentNote:
    """Test attachment notes with vision awareness."""

    def test_attachment_note_vision_true(self):
        """With vision: true and images, the note says the image was sent
        directly — not that the model must call its own read tool for it
        (2026-11-02 incident: a busy mid-task model skipped that call and
        hallucinated instead)."""
        atts = [{"name": "screenshot.png", "image": True, "size": 100}]
        note = sessions.Manager._attachment_note(atts, vision=True)

        assert "screenshot.png" in note
        assert "sent directly to you" in note
        assert "read tool" not in note

    def test_attachment_note_vision_true_mixed(self):
        """A non-image attachment alongside an image still gets the read-tool
        note; the image does not."""
        atts = [{"name": "screenshot.png", "image": True, "size": 100},
               {"name": "report.txt", "image": False, "size": 50}]
        note = sessions.Manager._attachment_note(atts, vision=True)

        assert "sent directly to you" in note
        assert "screenshot.png" in note
        assert "report.txt" in note
        assert "Read them with your read tool" in note

    def test_attachment_note_vision_false_with_images(self):
        """With vision: false and images, note should warn about image support."""
        atts = [{"name": "screenshot.png", "image": True, "size": 100}]
        note = sessions.Manager._attachment_note(atts, vision=False)

        assert "cannot see images" in note
        assert "do not try OCR" in note
        assert "switch to a model that sees images" in note

    def test_attachment_note_vision_false_no_images(self):
        """With vision: false but no images, note should be normal."""
        atts = [{"name": "report.txt", "image": False, "size": 100}]
        note = sessions.Manager._attachment_note(atts, vision=False)

        assert "Read them with your read tool" in note

    def test_attachment_note_empty(self):
        """Empty attachments should return empty string."""
        note = sessions.Manager._attachment_note([], vision=True)
        assert note == ""
