// SPDX-License-Identifier: AGPL-3.0-only
// SPEC §234: the pure part of «Importa le chat» and the places that wire it in. Invented data only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as M from '../js/tabs/import-chats-model.js';
import { allowRegex } from './assist-allowlist.test.mjs';

const file = (name, size = 1000) => ({ name, size });

test('a file is sent only for a source that can read it, within the size the server accepts', () => {
  assert.equal(M.checkFile(file('export.zip'), 'chatgpt').ok, true);
  assert.equal(M.checkFile(file('conversations.json'), 'claude').ok, true);
  assert.equal(M.checkFile(file('Calendar.ics'), 'ics').ok, true);
  assert.equal(M.checkFile(file('Takeout.zip'), 'takeout').ok, true);
  assert.equal(M.checkFile(file('notes.txt'), 'chatgpt').ok, false);
  assert.equal(M.checkFile(file('cal.ics'), 'chatgpt').ok, false);
  assert.equal(M.checkFile(file('a.zip', 0), 'chatgpt').key, 'tab.sistema.importchats.error.empty');
  assert.equal(M.checkFile(file('a.zip', M.UPLOAD_MAX + 1), 'chatgpt').key, 'tab.sistema.importchats.error.too_big');
  assert.equal(M.checkFile(file('a.zip'), 'evil').key, 'tab.sistema.importchats.error.source');
  assert.equal(M.checkFile(null, 'chatgpt').ok, false);
});

test('the upload path carries only a known source', () => {
  assert.equal(M.uploadPath('claude'), '/v1/onboarding/import/export?source=claude');
  assert.equal(M.uploadPath('../x'), '/v1/onboarding/import/export?source=chatgpt');
});

test('which job buttons are live follows the status', () => {
  assert.deepEqual(M.actions({ status: 'ready', candidates: 0 }), { start: true, pause: false, abort: true, review: false, poll: false });
  assert.deepEqual(M.actions({ status: 'running', candidates: 3 }), { start: false, pause: true, abort: true, review: true, poll: true });
  assert.equal(M.actions({ status: 'paused' }).start, true);
  assert.deepEqual(M.actions({ status: 'aborted', candidates: 2 }), { start: false, pause: false, abort: false, review: false, poll: false });
  assert.equal(M.actions({ status: 'done', candidates: 4 }).review, true);
  assert.equal(M.actions(null).abort, false);
});

test('progress is bounded and a job without units reads as done', () => {
  assert.equal(M.percent({ units_total: 8, units_done: 2 }), 25);
  assert.equal(M.percent({ units_total: 8, units_done: 99 }), 100);
  assert.equal(M.percent({ units_total: 0, status: 'done' }), 100);
  assert.equal(M.percent(null), 0);
});

test('status messages name the pause reason only when it is a known one', () => {
  assert.equal(M.statusMessage({ status: 'paused', reason: 'budget_calls' }).key, 'tab.sistema.importchats.status.paused_budget_calls');
  assert.equal(M.statusMessage({ status: 'paused', reason: '../../x' }).key, 'tab.sistema.importchats.status.paused');
  assert.equal(M.statusMessage({ status: 'weird' }).key, 'tab.sistema.importchats.status.ready');
  assert.equal(M.statusMessage(null), null);
  const m = M.statusMessage({ status: 'running', units_done: 3, units_total: 9, calls: 2, candidates: 5, budget: { spent_minutes: 1.5 } });
  assert.deepEqual(m.params, { done: 3, total: 9, calls: 2, found: 5, minutes: 1.5 });
});

test('the budget and the commit carry choices only', () => {
  assert.deepEqual(M.startBody(40, 0), { max_calls: 40, max_minutes: 0 });
  assert.deepEqual(M.startBody('x', -3), { max_calls: 0, max_minutes: 0 });
  const list = [{ id: 'c1', flags: [] }, { id: 'c2', flags: [], basis: 'inferred' }];
  assert.deepEqual(M.commitBody(list, { c1: 'right', c2: 'maybe', c9: 'right' }), { decisions: { c1: 'right' } });
  assert.equal(M.canConfirm(list[1]), false);
});

test('error codes map to a key, unknown ones to the generic one', () => {
  assert.equal(M.errorKey({ code: 'import.bad_zip' }), 'tab.sistema.importchats.error.import_bad_zip');
  assert.equal(M.errorKey({ code: 'onboarding.model_not_local' }), 'tab.sistema.importchats.error.onboarding_model_not_local');
  assert.equal(M.errorKey({ code: 'whatever' }), 'tab.sistema.importchats.error.generic');
});

test('the routes the page calls pass the nginx allowlist', () => {
  const re = allowRegex();
  const id = '0123456789abcdef';
  for (const p of ['export', 'jobs', `jobs/${id}`, `jobs/${id}/start`, `jobs/${id}/pause`, `jobs/${id}/abort`,
    `jobs/${id}/candidates`, `jobs/${id}/commit`]) assert.ok(re.test(`/assist/v1/onboarding/import/${p}`), p);
  assert.ok(!re.test('/assist/v1/onboarding/import/jobs/NOTHEX/start'));
  assert.ok(!re.test(`/assist/v1/onboarding/import/jobs/${id}/delete`));
  assert.ok(!re.test('/assist/v1/onboarding/import/export/x'));
});

test('the Blob upload reaches fetch unchanged and JSON bodies are still stringified', () => {
  const src = readFileSync(new URL('../js/chat/client.js', import.meta.url), 'utf8');
  assert.match(src, /body instanceof Blob/);
  assert.match(src, /blob \? body : JSON\.stringify\(body\)/);
});

test('the strings exist in Italian and English with the same placeholders', () => {
  const load = f => JSON.parse(readFileSync(new URL(`../locales/${f}.json`, import.meta.url), 'utf8')).tab.sistema.importchats;
  const flat = (o, p = '') => Object.entries(o).flatMap(([k, v]) => typeof v === 'object' ? flat(v, `${p}${k}.`) : [[`${p}${k}`, v]]);
  const E = Object.fromEntries(flat(load('en'))), I = Object.fromEntries(flat(load('it')));
  assert.deepEqual(Object.keys(E).sort(), Object.keys(I).sort());
  for (const k of Object.keys(E)) {
    const ph = s => (s.match(/\{\w+\}/g) || []).sort().join();
    assert.equal(ph(E[k]), ph(I[k]), k);
  }
  for (const r of ['user', 'budget_calls', 'budget_chars', 'budget_time', 'model_error', 'restart', 'cancelled', 'internal']) {
    assert.ok(`status.paused_${r}` in E, r);
  }
});
