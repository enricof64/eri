"""Offline regression tests: no model, credentials, or production data."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('guard', Path(__file__).resolve().parents[1] / 'graphify_guard.py')
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.file = self.root / 'guide.md'
        self.file.write_text('# Service\nA service calls a database.\n')
        self.calls = 0
        self.config = dict(failure_limit=2, consecutive_limit=5, calls=10,
                           tokens=10000, seconds=60, output_tokens=2048, slice_chars=6000)
        self.result = {'nodes': [{'id': 'service', 'label': 'Service',
                                  'source_file': 'guide.md'}], 'edges': [],
                       'hyperedges': [], 'input_tokens': 10, 'output_tokens': 10,
                       'finish_reason': 'stop'}
        self.env = patch.dict(os.environ, {'GRAPHIFY_RUN_ID': 'test-run'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.sleep = patch.object(g.time, 'sleep')
        self.sleep.start()
        self.addCleanup(self.sleep.stop)

    def call(self, units, **kw):
        self.calls += 1
        return copy.deepcopy(self.result)

    def guard(self, call=None, prompt='extract'):
        return g.Guard(self.root / 'state', self.config, call or self.call,
                       lambda u, root: (self.file, str(u)), lambda deep: prompt)

    def run_guard(self, guard, unit='section one'):
        return guard.extract([unit], backend='ollama', model='test-model', root=self.root)

    def test_success_survives_restart_without_model_call(self):
        self.run_guard(self.guard())
        second = self.guard()
        result = self.run_guard(second)
        self.assertEqual(self.calls, 1)
        self.assertEqual(second.hits, 1)
        self.assertEqual(result['input_tokens'], 0)
        self.assertEqual(result['nodes'][0]['source_file'], str(self.file))

    def test_changed_section_only_calls_model_once(self):
        self.run_guard(self.guard(), 'first section')
        self.run_guard(self.guard(), 'second section')
        self.run_guard(self.guard(), 'first section')
        self.run_guard(self.guard(), 'changed second section')
        self.assertEqual(self.calls, 3)

    def test_empty_response_suspended_across_runs(self):
        self.result['nodes'] = []
        first = self.guard()
        self.run_guard(first)
        self.assertEqual(self.calls, 2)
        with patch.dict(os.environ, {'GRAPHIFY_RUN_ID': 'tomorrow'}):
            second = self.guard()
            result = self.run_guard(second)
        self.assertEqual(self.calls, 2)
        self.assertEqual(second.suspended, 1)
        self.assertTrue(result['_partial_files'])

    def test_prompt_change_unblocks_failed_fragment(self):
        self.result['nodes'] = []
        self.run_guard(self.guard())
        self.result['nodes'] = [{'id': 'service', 'source_file': 'guide.md'}]
        self.run_guard(self.guard(prompt='new extraction instructions'))
        self.assertEqual(self.calls, 3)

    def test_bad_provenance_does_not_poison_cache(self):
        self.result['nodes'][0]['source_file'] = '../invented.md'
        guard = self.guard()
        self.run_guard(guard)
        self.assertEqual(guard.errors, 1)
        entries = list((self.root / 'state/fragments').glob('*.json'))
        self.assertNotIn('result', json.loads(entries[0].read_text()))

    def test_truncated_output_is_not_cached_as_success(self):
        self.result['finish_reason'] = 'length'
        guard = self.guard()
        self.run_guard(guard)
        self.assertEqual(guard.errors, 1)
        self.assertEqual(self.calls, 2)

    def test_circuit_breaker_aborts_after_limit(self):
        self.config['consecutive_limit'] = 2
        self.result['nodes'] = []
        guard = self.guard()
        self.run_guard(guard, 'first')
        with self.assertRaises(g.BudgetExceeded):
            self.run_guard(guard, 'second')
        self.assertEqual(self.calls, 4)
        with self.assertRaises(g.BudgetExceeded):
            self.run_guard(guard, 'already queued third fragment')
        self.assertEqual(self.calls, 4)

    def test_call_budget_shared_across_repository_processes(self):
        self.config['calls'] = 1
        self.run_guard(self.guard(), 'first')
        with self.assertRaises(g.BudgetExceeded):
            self.run_guard(self.guard(), 'second')
        self.assertEqual(self.calls, 1)

    def test_repository_deadline_stops_before_call(self):
        guard = self.guard()
        guard.started -= self.config['seconds'] + 1
        with self.assertRaises(g.BudgetExceeded):
            self.run_guard(guard)
        self.assertEqual(self.calls, 0)

    def test_token_budget_stops_next_call(self):
        self.config['tokens'] = 15
        self.run_guard(self.guard(), 'first')
        with self.assertRaises(g.BudgetExceeded):
            self.run_guard(self.guard(), 'second')
        self.assertEqual(self.calls, 1)

    def test_permanent_api_error_not_retried(self):
        class Unauthorized(Exception):
            status_code = 401
        def fail(*a, **kw):
            self.calls += 1
            raise Unauthorized('secret must not be persisted')
        self.run_guard(self.guard(call=fail))
        self.assertEqual(self.calls, 1)
        saved = next((self.root / 'state/fragments').glob('*.json')).read_text()
        self.assertNotIn('secret', saved)

    def test_section_boundaries_ignore_fenced_headings_and_preserve_text(self):
        text = '# One\ntext\n```md\n# fake\n```\n## Two\n' + 'word ' * 40
        bounds = list(g.markdown_ranges(text, 60))
        self.assertEqual(''.join(text[a:b] for a, b in bounds), text)
        self.assertTrue(all(b - a <= 60 for a, b in bounds))
        self.assertNotIn(text.index('# fake'), [a for a, b in bounds])
        self.assertIn(text.index('## Two'), [a for a, b in bounds])


if __name__ == '__main__':
    unittest.main()
