# SPDX-License-Identifier: MPL-2.0
"""Model roles (SPEC 826.6): code asks for a role; the name, the thinking level and the local flag are settings."""
import unittest

from brain_core import instance, model_roles as mr


def res(env, stored=None):
    return instance.resolve(stored or {}, env)


class Roles(unittest.TestCase):
    def test_batch_prefers_its_own_setting_then_fast_then_chat(self):
        self.assertEqual(mr.resolve_role("batch", res({"BATCH_MODEL": "b1", "FAST_MODEL": "f1", "ASSIST_MODEL": "c1"}), {}).name, "b1")
        self.assertEqual(mr.resolve_role("batch", res({"FAST_MODEL": "f1", "ASSIST_MODEL": "c1"}), {}).name, "f1")
        self.assertEqual(mr.resolve_role("batch", res({"LLM_MODEL_FAST": "f2"}), {}).name, "f2")
        got = mr.resolve_role("batch", res({"ASSIST_MODEL": "c1"}), {})
        self.assertEqual((got.name, got.source), ("c1", "model_default:env"))

    def test_the_generic_llm_model_beats_a_builtin_default(self):
        # eri-brain-api / eri-brain-ingest have LLM_MODEL, not ASSIST_MODEL: an explicit variable beats the built-in chat default
        self.assertEqual(mr.resolve_role("batch", res({}), {"LLM_MODEL": "gen"}).name, "gen")

    def test_a_saved_value_counts_as_a_choice(self):
        self.assertEqual(mr.resolve_role("batch", res({}, {"model_batch": "saved-b"}), {}).name, "saved-b")
        self.assertEqual(mr.resolve_role("batch", res({"BATCH_MODEL": "env-b"}, {"model_batch": "saved-b"}), {}).name, "env-b")

    def test_thinking_is_a_parameter_never_part_of_the_name(self):
        r = mr.resolve_role("batch", res({"BATCH_MODEL": "x", "BATCH_THINKING": "medium"}), {})
        self.assertEqual((r.name, r.thinking), ("x", "medium"))
        self.assertEqual(mr.thinking_kwargs("off"), {"enable_thinking": False})
        self.assertEqual(mr.thinking_kwargs("high"), {"enable_thinking": True, "reasoning_effort": "high"})
        self.assertEqual(mr.resolve_role("batch", res({"BATCH_MODEL": "x", "BATCH_THINKING": "bogus"}), {}).thinking, "off")  # rejected -> default

    def test_a_role_with_no_model_fails_loudly_and_says_what_to_set(self):
        with self.assertRaises(mr.RoleNotConfigured) as c:
            mr.resolve_role("embedding", res({}), {})
        self.assertIn("EMBED_MODEL", str(c.exception))

    def test_local_flag(self):
        b = mr.resolve_role("batch", res({"BATCH_MODEL": "x"}), {})
        self.assertTrue(mr.is_local("x", b, {}))
        self.assertFalse(mr.is_local("other", b, {}))
        self.assertTrue(mr.is_local("other", b, {"LOCAL_MODELS": "a, other"}))
        self.assertFalse(mr.is_local("x", b, {}, is_paid=lambda m: True))           # the registry says paid: never local
        notlocal = mr.resolve_role("batch", res({"BATCH_MODEL": "x", "BATCH_MODEL_LOCAL": "0"}), {})
        self.assertFalse(mr.is_local("x", notlocal, {}))
        self.assertFalse(mr.is_local("", b, {}))

    def test_the_settings_are_ui_ready(self):
        for key in ("model_default", "model_deep", "model_fast", "model_batch"):
            f = instance.BY_KEY[key]
            self.assertEqual((f.section, f.ui), ("models", "registry-model"))
        t = instance.BY_KEY["batch_thinking"]
        self.assertEqual((t.section, t.ui, t.kind), ("models", "thinking", "choice"))
        with self.assertRaises(instance.InvalidSetting):
            instance.coerce("batch_thinking", "extreme")


if __name__ == "__main__":
    unittest.main()


class Policy(unittest.TestCase):
    def _r(self, **env):
        return instance.resolve({}, env)

    def test_private_data_stays_local_by_default_and_the_message_says_what_to_do(self):
        r = self._r(BATCH_MODEL="cloudy", BATCH_MODEL_LOCAL="0")
        with self.assertRaises(mr.ModelNotAllowed) as c:
            mr.assert_model_allowed("batch", "private", r, {})
        self.assertIn("PRIVATE_DATA_MODELS=allow_cloud", str(c.exception))
        self.assertIn("batch", str(c.exception))

    def test_public_data_is_never_blocked(self):
        r = self._r(BATCH_MODEL="cloudy", BATCH_MODEL_LOCAL="0")
        self.assertEqual(mr.assert_model_allowed("batch", "public", r, {}).name, "cloudy")

    def test_a_local_role_passes_and_cloud_needs_the_explicit_policy_and_is_audited_once(self):
        mr._AUDITED.clear()
        self.assertEqual(mr.assert_model_allowed("batch", "private", self._r(BATCH_MODEL="mine"), {}).name, "mine")
        lines = []
        r = self._r(BATCH_MODEL="cloudy", BATCH_MODEL_LOCAL="0", PRIVATE_DATA_MODELS="allow_cloud")
        for _ in range(3):
            mr.assert_model_allowed("batch", "private", r, {}, audit=lines.append)
        self.assertEqual(len(lines), 1)
        self.assertIn("cloudy", lines[0])

    def test_a_registry_paid_model_is_not_local_even_when_the_role_says_so(self):
        r = self._r(BATCH_MODEL="x")
        with self.assertRaises(mr.ModelNotAllowed):
            mr.assert_model_allowed("batch", "private", r, {}, is_paid=lambda m: True)

    def test_a_thinking_model_on_a_fast_role_is_allowed_with_a_longer_timeout(self):
        r = self._r(BATCH_MODEL="x", BATCH_THINKING="high", BATCH_TIMEOUT_S="900")
        self.assertEqual(mr.resolve_role("batch", r, {}).thinking, "high")
        self.assertEqual(r["batch_timeout_s"]["value"], 900)
        self.assertEqual(r["private_data_models"]["value"], "local_only")
        self.assertEqual(instance.BY_KEY["private_data_models"].section, "privacy")
