# SPDX-License-Identifier: MPL-2.0
"""Tests for graphify_guard.py (stdlib only: python3 -m unittest tests/test_graphify_guard.py)."""
import importlib.util, json, os, tempfile, unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('guard', Path(__file__).parent.parent / 'scripts' / 'graphify' / 'graphify_guard.py')
g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)
g.time.sleep = lambda s: None


def config(**kw):
    c = dict(failure_limit=2, consecutive_limit=5, calls=100, tokens=10**9, seconds=10**6,
             output_tokens=4096, slice_chars=6000, retry_output_tokens=8192, repo_calls=100,
             file_calls=100, suspend_days=14, error_floor=5, error_ratio=25, deadline=0)
    c.update(kw); return c


class Fake:
    def __init__(self, root, finishes=()):
        self.root, self.finishes, self.max_out = root, list(finishes), []
    def __call__(self, units, **kw):
        self.max_out.append(os.environ.get('GRAPHIFY_MAX_OUTPUT_TOKENS'))
        finish = self.finishes.pop(0) if self.finishes else 'stop'
        p = str(units[0][0])
        return {'nodes': [] if finish == 'length' else [{'id': units[0][1], 'source_file': p}],
                'edges': [], 'hyperedges': [], 'input_tokens': 10, 'output_tokens': 10, 'finish_reason': finish}


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()); self.doc = self.tmp / 'doc.md'; self.doc.write_text('x')
        os.environ['GRAPHIFY_RUN_ID'] = 'run1'

    def guard(self, fake, **kw):
        return g.Guard(self.tmp / 'state', config(**kw), fake, lambda u, root: (u[0], u[1]), lambda d: 'prompt')

    def test_budget_defers_without_error_and_resumes(self):
        units = [(self.doc, f'frag{i}') for i in range(5)]
        a = self.guard(Fake(self.tmp), file_calls=3)
        r = a.extract(units, root=self.tmp)
        self.assertEqual((a.calls, a.deferred, a.errors), (3, 2, 0))
        self.assertTrue(r['_partial_files'])
        self.assertEqual(a.exit_code(0), g.EXIT_PARTIAL)
        os.environ['GRAPHIFY_RUN_ID'] = 'run2'
        b = self.guard(Fake(self.tmp))
        b.extract(units, root=self.tmp)
        self.assertEqual((b.hits, b.calls, b.deferred), (3, 2, 0))
        self.assertEqual(b.exit_code(0), 0)

    def test_nightly_budget_shared(self):
        units = [(self.doc, f'f{i}') for i in range(4)]
        self.guard(Fake(self.tmp), calls=3).extract(units[:2], root=self.tmp)
        b = self.guard(Fake(self.tmp), calls=3)
        b.extract(units[2:], root=self.tmp)
        self.assertEqual((b.calls, b.deferred), (1, 1))

    def test_length_retries_with_more_output(self):
        fake = Fake(self.tmp, ['length', 'stop'])
        a = self.guard(fake)
        a.extract([(self.doc, 'big')], root=self.tmp)
        self.assertEqual(fake.max_out, ['4096', '8192'])
        self.assertEqual((a.hits, a.errors), (0, 0))

    def test_suspended_is_partial_not_error_and_expires(self):
        a = self.guard(Fake(self.tmp, ['length'] * 2))
        a.extract([(self.doc, 'bad')], root=self.tmp)
        self.assertEqual(a.errors, 1)
        b = self.guard(Fake(self.tmp))
        b.extract([(self.doc, 'bad')], root=self.tmp)
        self.assertEqual((b.suspended, b.calls, b.exit_code(0)), (1, 0, g.EXIT_PARTIAL))
        c = self.guard(Fake(self.tmp)); c.wall = lambda: g.time.time() + 15 * 86400
        c.extract([(self.doc, 'bad')], root=self.tmp)
        self.assertEqual((c.calls, c.hits + c.suspended), (1, 0))

    def test_key_ignores_budget_and_migrates_legacy(self):
        a = self.guard(Fake(self.tmp))
        k1, legacy = a.keys('ollama', None, False, self.tmp, self.doc, 'payload')
        k2, _ = self.guard(Fake(self.tmp), calls=7, tokens=9, output_tokens=1234).keys(
            'ollama', None, False, self.tmp, self.doc, 'payload')
        self.assertEqual(k1, k2)
        g.atomic_json(self.tmp / 'state' / 'fragments' / f'{legacy}.json', {'result': {'nodes': [1]}})
        target, entry = a.lookup(k1, legacy)
        self.assertIn('result', entry); self.assertTrue(target.exists()); self.assertEqual(a.migrated, 1)

    def test_shrink_refusal_with_backlog_is_partial(self):
        a = self.guard(Fake(self.tmp)); a.deferred = 3
        self.assertEqual(a.exit_code(1, shrink_refused=True), g.EXIT_PARTIAL)
        self.assertEqual(a.exit_code(1, shrink_refused=False), 1)
        self.assertEqual(a.exit_code(g.EXIT_BREAKER), g.EXIT_BREAKER)

    def test_markdown_append_keeps_old_fragments(self):
        text = ''.join(f'## {i}. Sezione\n\n' + ('parola ' * 300 + '\n\n') * 4 for i in range(20))
        old = [text[a:b] for a, b in g.markdown_ranges(text, 6000)]
        grown = text + '## 21. Nuova\n\nfine\n'
        new = [grown[a:b] for a, b in g.markdown_ranges(grown, 6000)]
        self.assertEqual(new[:len(old) - 1], old[:-1])

    def test_markdown_edit_is_local_and_no_bare_headings(self):
        secs = [f'## {i}. Sezione\n\n### a\n\n' + 'testo ' * (100 + 37 * i) + '\n\n### b\n\nfine\n' for i in range(30)]
        text = '# Titolo\n\n' + ''.join(secs)
        frags = lambda t: [t[a:b] for a, b in g.markdown_ranges(t, 6000)]
        before = frags(text)
        self.assertEqual(''.join(before), text)
        self.assertTrue(all(len(f) <= 6000 for f in before))
        self.assertFalse(any(f.strip() in ('# Titolo', '### b') for f in before))
        edited = text.replace('## 10. Sezione\n\n### a\n\n', '## 10. Sezione\n\n### a\n\nAGGIUNTA ' * 50, 1)
        after = frags(edited)
        changed = [f for f in after if f not in before]
        self.assertTrue(all('10. Sezione' in f or 'AGGIUNTA' in f for f in changed))


if __name__ == '__main__':
    unittest.main()
