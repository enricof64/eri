// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §220: the pure part of «Importa da un altro assistente» and the
// first-run card. Invented data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as M from '../js/tabs/import-ai-model.js';
import * as MR from '../js/tabs/memory-review-model.js';

const fact = (id, over = {}) => ({ id, kind: 'fact', text: `fact ${id}`, basis: 'stored_memory',
  confidence: 'high', flags: [], collides_with: null, ...over });

test('a solid fact offers all four choices, an inferred one cannot be confirmed here', () => {
  assert.deepEqual(M.choicesFor(fact('f1')), ['right', 'later', 'wrong', 'old']);
  assert.deepEqual(M.choicesFor(fact('f2', { basis: 'inferred' })), ['later', 'wrong', 'old']);
  assert.deepEqual(M.choicesFor(fact('f3', { collides_with: { key: 'employer', text: 'x' } })), ['later', 'wrong', 'old']);
  assert.equal(M.canConfirm(fact('f4', { flags: ['key_repeated'] })), false);
  assert.equal(M.canConfirm(null), false);
});

test('cards hold six items and keep the order', () => {
  const list = Array.from({ length: 14 }, (_, i) => fact(`f${i + 1}`));
  const c = M.cards(list);
  assert.deepEqual(c.map(x => x.length), [6, 6, 2]);
  assert.equal(c[0][0].id, 'f1');
  assert.deepEqual(M.cards(null), []);
});

test('the commit sends choices only: unknown ids and unknown choices are dropped', () => {
  const list = [fact('f1'), fact('f2')];
  const body = M.commitBody('PASTE', list, { f1: 'right', f2: 'maybe', f9: 'right', f3: 'later' });
  assert.deepEqual(body, { paste: 'PASTE', decisions: { f1: 'right' } });
  assert.ok(!('candidates' in body) && !('items' in body));
});

test('the tally matches what the server saves: an unconfirmable «right» counts as review later', () => {
  const list = [fact('f1'), fact('f2', { basis: 'inferred' }), fact('f3'), fact('f4'), fact('f5')];
  const t = M.tally(list, { f1: 'right', f2: 'right', f3: 'wrong', f4: 'old' });
  assert.deepEqual(t, { right: 1, later: 1, wrong: 1, old: 1, none: 1, save: 2 });
});

test('paste states', () => {
  assert.equal(M.pasteState(''), 'empty');
  assert.equal(M.pasteState('  \n '), 'empty');
  assert.equal(M.pasteState('{}'), 'ok');
  assert.equal(M.pasteState('x'.repeat(M.PASTE_MAX + 1)), 'too_large');
});

test('problems and reasons map to i18n keys, and hostile codes cannot build a key', () => {
  assert.equal(M.problemMessage({ code: 'no_json' }).key, 'tab.sistema.importai.problem.no_json');
  assert.equal(M.problemMessage({ code: '../x' }).key, 'tab.sistema.importai.problem.unknown');
  assert.equal(M.problemMessage({ code: 'incomplete', params: { seen: 1, expected: 3 } }).params.expected, 3);
  assert.equal(M.reasonMessage('injection').key, 'tab.sistema.importai.reason.injection');
  const s = M.reasonMessage('sensitive:health');
  assert.equal(s.key, 'tab.sistema.importai.reason.sensitive');
  assert.equal(s.params.category, 'health');
  assert.equal(M.reasonMessage('<b>').key, 'tab.sistema.importai.reason.unknown');
  assert.equal(M.categoryKey('health'), 'tab.sistema.importai.category.health');
  assert.equal(M.categoryKey('../'), 'tab.sistema.importai.category.other');
});

test('the dry_run warning', () => {
  assert.equal(M.warningKey({ warning: 'memory_end_dry_run' }), 'tab.sistema.importai.warning.memory_end_dry_run');
  assert.equal(M.warningKey({ warning: 'memory_end_off' }), 'tab.sistema.importai.warning.memory_end_off');
  assert.equal(M.warningKey({ warning: null }), '');
  assert.equal(M.warningKey({ warning: '<script>' }), '');
  assert.equal(M.warningKey(null), '');
});

test('the first-run card shows only for a known empty brain that did not say no', () => {
  assert.equal(M.showFirstRun({ known: true, first_run: true, status: 'new' }), true);
  assert.equal(M.showFirstRun({ known: true, first_run: true, status: 'dismissed' }), false);
  assert.equal(M.showFirstRun({ known: true, first_run: true, status: 'done' }), false);
  assert.equal(M.showFirstRun({ known: true, first_run: false, status: 'new' }), false);
  assert.equal(M.showFirstRun({ known: false, first_run: false, status: 'new' }), false);
  assert.equal(M.showFirstRun(null), false);
});

test('the result line', () => {
  const ok = M.reportMessage({ report: { saved: 5, confirmed: 3, for_review: 2, discarded: 1, undecided: 4, failed: 0 } });
  assert.equal(ok.key, 'tab.sistema.importai.done');
  assert.equal(ok.params.review, 2);
  assert.equal(M.reportMessage({ report: { saved: 1, failed: 2 } }).key, 'tab.sistema.importai.done_partial');
  assert.equal(M.reportMessage(null), null);
});

test('a pasted import waits for review and offers «old»; others are unchanged', () => {
  const pasted = { id: 'a', provenance: { kind: 'imported', via: 'export-prompt' } };
  assert.equal(MR.badge(pasted), 'unconfirmed');
  assert.deepEqual(MR.actions(pasted), { confirm: true, useDocument: false, outdated: true });
  const old = { id: 'b', provenance: { kind: 'imported', channel: 'hermes' } };
  assert.equal(MR.badge(old), '');
  assert.equal(MR.actions(old).outdated, false);
  const confirmed = { id: 'c', provenance: { kind: 'imported', via: 'export-prompt', confirmed_at: '2026-11-15' } };
  assert.equal(MR.badge(confirmed), 'confirmed');
});

test('a collision is shown in the review list', () => {
  const m = { id: 'a', provenance: { kind: 'imported', via: 'export-prompt', collides_with: { key: 'employer', text: 'Employer is Globex.' } } };
  assert.equal(MR.collisionText(m), 'Employer is Globex.');
  assert.equal(MR.collisionText({ id: 'b', provenance: { kind: 'stated' } }), '');
  assert.equal(MR.collisionText(null), '');
});

test('every key the page uses exists in both languages', () => {
  const dir = new URL('../locales/', import.meta.url);
  const need = ['title', 'intro', 'step1', 'step2', 'step3', 'copy', 'check', 'save', 'tally', 'done',
    'warning.memory_end_dry_run', 'choice.right', 'choice.later', 'choice.wrong', 'choice.old',
    'problem.no_json', 'problem.too_large', 'problem.dedup_unchecked', 'reason.injection', 'reason.sensitive'];
  for (const lang of ['en', 'it']) {
    const d = JSON.parse(readFileSync(new URL(`${lang}.json`, dir), 'utf8'));
    const node = d.tab.sistema.importai;
    for (const k of need) assert.ok(k.split('.').reduce((o, x) => o?.[x], node), `${lang}: ${k}`);
    for (const c of ['en', 'it']) assert.ok(node.lang[c]);
    for (const code of ['empty', 'too_large', 'no_json', 'unsupported_version', 'nothing_usable', 'nothing_new',
      'bad_section', 'too_many_items', 'too_many_parts', 'repeated_part', 'incomplete', 'no_memory_feature']) {
      assert.ok(node.problem[code], `${lang}: problem.${code}`);
    }
    assert.ok(d.tab.oggi.welcome.firstrun.import && d.tab.memorie.outdated && d.tab.memorie.collides_line);
  }
});

test('the nginx allowlist carries exactly the routes the page calls', () => {
  const conf = readFileSync(new URL('../nginx.conf', import.meta.url), 'utf8');
  const loc = conf.match(/location ~ "\^\/assist\/v1\/\((.*)\)\$" \{/)[1];
  const re = new RegExp('^/assist/v1/(' + loc + ')$');
  for (const p of ['status', 'export-prompt', 'import/preview', 'import/commit']) {
    assert.ok(re.test(`/assist/v1/onboarding/${p}`), p);
  }
  assert.ok(!re.test('/assist/v1/onboarding/import'));
  assert.ok(!re.test('/assist/v1/onboarding/import/preview/x'));
});
