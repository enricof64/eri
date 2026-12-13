# SPDX-License-Identifier: AGPL-3.0-only
"""llm_guard: the answer of a completion is `content`, never the thought."""
import unittest

from brain_core import llm_guard as g


class AnswerText(unittest.TestCase):
    def test_content_only_never_the_thought(self):
        self.assertEqual(g.answer_text({"content": "", "reasoning_content": '["a fact"]'}), "")
        self.assertEqual(g.answer_text({"content": None, "reasoning": "SAME"}), "")
        self.assertEqual(g.answer_text({"content": "  ok \n", "reasoning_content": "x"}), "ok")

    def test_inline_thought_is_removed(self):
        self.assertEqual(g.answer_text({"content": "<think>draft</think>\nthe answer"}), "the answer")

    def test_unclosed_thought_is_no_answer(self):
        # the budget ran out mid-thought: what is left is a draft
        self.assertEqual(g.answer_text({"content": '<think>draft ["a",'}), "")

    def test_bare_close_tag_keeps_only_what_follows(self):
        self.assertEqual(g.answer_text({"content": "I think so, hmm</think>Title here"}), "Title here")

    def test_content_parts_and_junk(self):
        self.assertEqual(g.answer_text({"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}), "ab")
        self.assertEqual(g.answer_text(None), "")
        self.assertEqual(g.answer_text({"content": 5}), "")

    def test_no_thinking_is_a_fresh_copy_without_effort(self):
        a = g.no_thinking()
        a["x"] = 1
        self.assertEqual(g.no_thinking(), {"enable_thinking": False})

    def test_was_truncated(self):
        self.assertTrue(g.was_truncated({"finish_reason": "length"}))
        self.assertFalse(g.was_truncated({"finish_reason": "stop"}))
        self.assertFalse(g.was_truncated(None))


class Tags(unittest.TestCase):
    def test_service_tag_and_raw_model_name(self):
        self.assertEqual(g.service_tag("distill"), {"tags": ["service:distill"]})
        self.assertTrue(g.RAW_MODEL.startswith("local-"))        # eri-* is reserved for the ERI Brain endpoint

    def test_raw_model_follows_the_install_names(self):
        self.assertEqual(g.raw_model({}), g.RAW_MODEL)
        self.assertEqual(g.raw_model({"LLM_MODEL": "m"}), "m")
        self.assertEqual(g.raw_model({"LLM_MODEL": "m", "LLM_MODEL_FAST": "f"}), "f")
