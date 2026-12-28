// SPDX-License-Identifier: MPL-2.0
// Transformations: js/tabs/transformations-model.js, the Settings wiring and the strings in both languages. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as M from '../js/tabs/transformations-model.js';
import { locate } from '../js/tabs/settings-pages-model.js';

const flat = (o, p = '') => Object.entries(o).reduce((a, [k, v]) => (v && typeof v === 'object' ? Object.assign(a, flat(v, p + k + '.')) : (a[p + k] = v, a)), {});

test('normalize: rows with a slug, defaults for the rest', () => {
  assert.deepEqual(M.normalize({}), []);
  assert.deepEqual(M.normalize(null), []);
  const r = M.normalize({ results: [null, { name: 'no slug' }, { slug: 'short', name: 'Short', prompt: 'x {text}', output_kind: 'yaml', enabled: false, applicazioni: '3' }, { slug: 'bare' }] });
  assert.deepEqual(r.map(x => [x.slug, x.name, x.kind, x.enabled, x.uses]), [['short', 'Short', 'text', false, 3], ['bare', 'bare', 'text', true, 0]]);
});

test('problem: the same rules as the server, before the request', () => {
  const ok = { slug: 'short-1', name: 'Short', prompt: 'Summarise: {text}', kind: 'text' };
  assert.equal(M.problem(ok), '');
  assert.equal(M.problem({ ...ok, slug: 'A b' }), 'slug');
  assert.equal(M.problem({ ...ok, slug: 'a' }), 'slug');
  assert.equal(M.problem({ ...ok, name: '  ' }), 'name');
  assert.equal(M.problem({ ...ok, prompt: 'no placeholder' }), 'placeholder');
  assert.equal(M.problem({ ...ok, kind: 'xml' }), 'kind');
});

test('body and slugOf', () => {
  assert.deepEqual(M.body({ slug: ' s-1 ', name: ' N ', description: ' d ', prompt: 'p {text}', kind: 'json', enabled: false }),
    { slug: 's-1', name: 'N', description: 'd', prompt: 'p {text}', output_kind: 'json', enabled: false });
  assert.equal(M.slugOf('Riassunto breve!'), 'riassunto-breve');
  assert.equal(M.slugOf('Città  è'), 'citta-e');
  assert.ok(M.SLUG.test(M.slugOf('x'.repeat(80))));
});

test('pretty: JSON is indented when it parses, text and broken JSON are left alone', () => {
  assert.equal(M.pretty('{"a":1}', 'json'), '{\n  "a": 1\n}');
  assert.equal(M.pretty('{broken', 'json'), '{broken');
  assert.equal(M.pretty('{"a":1}', 'text'), '{"a":1}');
  assert.equal(M.pretty(null, 'text'), '');
});

test('applied and notOwner', () => {
  assert.deepEqual(M.applied({ output: 'ok', cached: true, model: 'm' }), { output: 'ok', cached: true, model: 'm' });
  assert.deepEqual(M.applied(null), { output: '', cached: false, model: '' });
  assert.equal(M.notOwner({ status: 403 }), true); assert.equal(M.notOwner({ status: 500 }), false);
});

test('settings: an admin lands on the card, a member is sent away with a notice', () => {
  const admin = locate('trasformazioni', undefined, { is_admin: true }, false);
  assert.deepEqual([admin.page, admin.card], ['admin-services', 'transformations']);
  const member = locate('trasformazioni', undefined, { is_admin: false }, false);
  assert.equal(member.notice, 'admin_only'); assert.notEqual(member.page, 'admin-services');
});

test('strings in both languages', () => {
  for (const lang of ['en', 'it']) {
    const loc = flat(JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8')));
    for (const k of ['tab.sistema.section.trasformazioni', 'settings2.card.transformations.title', 'settings2.card.transformations.sub', 'settings2.card.transformations.keywords',
      ...['intro', 'empty', 'owner_only', 'error', 'new', 'edit', 'save', 'cancel', 'saved', 'deleted', 'on', 'off', 'uses', 'turn_on', 'turn_off', 'results', 'no_results', 'delete',
        'delete_confirm', 'doc', 'doc_ph', 'doc_missing', 'redo', 'apply', 'doc_apply', 'working', 'from_cache', 'fresh', 'apply_error', 'slow', 'kind.text', 'kind.json',
        'f.name', 'f.slug', 'f.description', 'f.kind', 'f.prompt', 'f.prompt_hint', 'f.enabled', 'bad.slug', 'bad.name', 'bad.placeholder', 'bad.kind', 'bad.exists'].map(x => `tab.sistema.trasf.${x}`)]) {
      assert.ok(loc[k], `${lang}: ${k}`);
    }
  }
});
