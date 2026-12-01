// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §233: the pure part of the interview page, and the places that wire it in. Invented data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as M from '../js/tabs/interview-model.js';
import * as MR from '../js/tabs/memory-review-model.js';
import { allowRegex } from './assist-allowlist.test.mjs';

const item = (id, over = {}) => ({ id, text: `fact ${id}`, choices: ['right', 'later', 'wrong'], sensitive: [], ...over });
const Q7 = { id: 'q7', kind: 'choice', pairs: [
  { id: 'length', options: [{ id: 'short' }, { id: 'detailed' }] },
  { id: 'tone', options: [{ id: 'direct' }, { id: 'gentle' }] }] };

test('a text answer is trimmed and cut, an empty one is not sendable', () => {
  assert.equal(M.answerBody({ seq: 3 }, '   '), null);
  assert.deepEqual(M.answerBody({ seq: 3 }, '  hello '), { answer: 'hello', seq: 3 });
  assert.equal(M.answerBody({}, 'x'.repeat(5000)).answer.length, M.ANSWER_MAX);
  assert.equal(M.answerBody(null, 'hi').seq, undefined);
});

test('the choice answer needs every pair and only known options', () => {
  assert.equal(M.choiceBody({ seq: 1 }, Q7, { length: 'short' }), null);
  assert.equal(M.choiceBody({ seq: 1 }, Q7, { length: 'short', tone: 'loud' }), null);
  assert.deepEqual(M.choiceBody({ seq: 1 }, Q7, { length: 'short', tone: 'gentle', extra: 'x' }),
    { choices: { length: 'short', tone: 'gentle' }, seq: 1 });
  assert.equal(M.choiceBody({}, { kind: 'open' }, {}), null);
  assert.equal(M.isChoice(Q7), true);
});

test('a sensitive item offers right and wrong only, whatever the page is asked', () => {
  const it = item('b1f1', { choices: ['right', 'wrong'], sensitive: ['health'] });
  assert.deepEqual(M.choicesFor(it), ['right', 'wrong']);
  const body = M.confirmBody({ items: [it] }, { b1f1: 'later' }, {}, 4);
  assert.equal(body.decisions.b1f1, 'wrong', 'a choice the item does not offer is not sent; unmarked means dropped');
});

test('the read-back request carries known ids and the persons own edits only', () => {
  const rb = { items: [item('a'), item('b'), item('c')] };
  const body = M.confirmBody(rb, { a: 'right', b: 'later', zzz: 'right', c: 'maybe' },
    { a: '  fact a, corrected ', b: 'fact b', zzz: 'x', c: '   ' }, 9);
  assert.deepEqual(body.decisions, { a: 'right', b: 'later', c: 'wrong' });
  assert.deepEqual(body.edits, { a: 'fact a, corrected' });      // unchanged and empty edits are not sent
  assert.equal(body.seq, 9);
});

test('tally counts what will be saved, reviewed and dropped', () => {
  const rb = { items: [item('a'), item('b'), item('c'), item('d')] };
  assert.deepEqual(M.tally(rb, { a: 'right', b: 'later', c: 'wrong' }), { save: 1, review: 1, drop: 2 });
});

test('progress grows with the follow-ups and never passes 1', () => {
  assert.deepEqual(M.progress({ asked: 3, core_total: 9, followups: 1 }), { asked: 3, total: 10, ratio: 0.3 });
  assert.equal(M.progress({ asked: 20, core_total: 9, followups: 0 }).ratio, 1);
  assert.equal(M.progress(null).total, 0);
});

test('server error codes map to a key, unknown ones to the generic one', () => {
  assert.equal(M.errorKey({ code: 'onboarding.stale' }), 'tab.sistema.interview.error.stale');
  assert.equal(M.errorKey({ code: 'onboarding.model_not_local' }), 'tab.sistema.interview.error.model_not_local');
  assert.equal(M.errorKey({ code: 'upstream.timeout' }), 'tab.sistema.interview.error.generic');
  assert.equal(M.errorKey(null), 'tab.sistema.interview.error.generic');
});

test('the cards: resume for a started interview, interview offer for an empty brain', () => {
  assert.equal(M.showResume({ status: 'paused', interview: { phase: 'paused', asked: 2, total: 9 } }), true);
  assert.equal(M.showResume({ status: 'dismissed', interview: { phase: 'paused' } }), false);
  assert.equal(M.showResume({ status: 'done', interview: { phase: 'done' } }), false);
  assert.equal(M.showResume({ status: 'running', interview: null }), false);
  assert.equal(M.offerInterview({ known: true, first_run: true, status: 'new' }), true);
  assert.equal(M.offerInterview({ known: false, first_run: true, status: 'new' }), false);
  assert.equal(M.offerInterview({ known: true, first_run: true, status: 'dismissed' }), false);
});

test('every interview route the page calls passes the nginx allowlist', () => {
  const re = allowRegex();
  for (const p of ['', '/start', '/answer', '/confirm', '/pause', '/finish', '/reset']) {
    assert.ok(re.test(`/assist/v1/onboarding/interview${p}`), `interview${p}`);
  }
  assert.ok(!re.test('/assist/v1/onboarding/interview/other'));
  assert.ok(!re.test('/assist/v1/onboarding/interview/start/x'));
});

test('the new strings exist in Italian and English, with the same placeholders', () => {
  const en = JSON.parse(readFileSync(new URL('../locales/en.json', import.meta.url), 'utf8')).tab.sistema.interview;
  const it = JSON.parse(readFileSync(new URL('../locales/it.json', import.meta.url), 'utf8')).tab.sistema.interview;
  const flat = (o, p = '') => Object.entries(o).flatMap(([k, v]) => typeof v === 'object' ? flat(v, `${p}${k}.`) : [[`${p}${k}`, v]]);
  const E = Object.fromEntries(flat(en)), I = Object.fromEntries(flat(it));
  assert.deepEqual(Object.keys(E).sort(), Object.keys(I).sort());
  for (const k of Object.keys(E)) {
    const ph = s => (s.match(/\{\w+\}/g) || []).sort().join();
    assert.equal(ph(E[k]), ph(I[k]), k);
  }
});

test('the review queue offers «Giusto» and «Vecchio» to every kind of fact that waits for it', () => {
  const p = (kind, via) => ({ kind, via });
  assert.equal(MR.isPastedImport(p('imported', 'export-prompt')), true);
  assert.equal(MR.isPastedImport(p('stated', 'onboarding-interview')), true);
  assert.equal(MR.isPastedImport(p('derived', 'onboarding-interview')), true);
  assert.equal(MR.isPastedImport(p('imported', 'chat-export')), true);
  assert.equal(MR.isPastedImport(p('imported', 'hermes')), false);
  assert.equal(MR.isPastedImport(p('stated', 'remember')), false);
  assert.equal(MR.isPastedImport(null), false);
  assert.deepEqual(MR.REVIEW_VIA, ['export-prompt', 'onboarding-interview', 'chat-export']);
});
