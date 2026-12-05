// SPDX-License-Identifier: AGPL-3.0-only
// First-run flow: the pure state machine, the wiring and the locale keys.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import * as M from '../js/onboarding-model.js';

const DASH = join(dirname(fileURLToPath(import.meta.url)), '..');

const F = (status, step) => ({ known: true, status: 'done', flow: status ? { status, ...(step ? { step } : {}) } : undefined });

test('due only when the server could read the state and the flow is not finished', () => {
  for (const st of [undefined, 'new', 'running']) assert.equal(M.isDue(F(st)), true, String(st));
  for (const st of ['done', 'dismissed']) assert.equal(M.isDue(F(st)), false, st);
  assert.equal(M.isDue({ known: false, flow: { status: 'new' } }), false, 'an unreadable state never opens a full-screen flow');
  assert.equal(M.isDue(null), false);
  assert.equal(M.isDue(F('new'), { laterThisSession: true }), false);
});

test('the interview finishing or the welcome card being dismissed (row status) never decide the flow', () => {
  assert.equal(M.isDue({ known: true, status: 'done', flow: { status: 'running', step: 'intro' } }), true);
  assert.equal(M.isDue({ known: true, status: 'dismissed' }), true);
});

test('resumes at the saved step, else starts at the first', () => {
  assert.equal(M.startStep(F('running', 'memories')), 'memories');
  assert.equal(M.startStep(F('running', 'bogus')), 'intro');
  assert.equal(M.startStep(null), 'intro');
  assert.equal(M.nextStep('intro'), 'memories');
  assert.equal(M.nextStep('connect'), 'connect');
  assert.equal(M.prevStep('intro'), 'intro');
});

test('reaching the last optional step counts as done (importers run server-side)', () => {
  assert.deepEqual(M.moveBody('memories'), { flow: { status: 'running', step: 'memories' } });
  assert.deepEqual(M.moveBody('connect'), { flow: { status: 'done', step: 'connect' } });
  assert.deepEqual(M.SKIP_BODY, { flow: { status: 'dismissed' } });
});

test('?onboarding=1 forces the flow; nothing else does', () => {
  assert.equal(M.wantsFlow('?onboarding=1'), true);
  assert.equal(M.wantsFlow('?onboarding=0'), false);
  assert.equal(M.wantsFlow(''), false);
  assert.equal(M.wantsFlow('?settings=app'), false);
});

test('connection shortcuts are links with ids the redirect map knows', async () => {
  const { KNOWN_IDS } = await import('../js/settings-routes.js').catch(() => ({ KNOWN_IDS: null }));
  assert.equal(M.CONNECT.length <= 3, true);
  for (const c of M.CONNECT) {
    assert.match(M.connectHref(c), /^\/\?settings=[a-z]+(&focus=[a-z]+)?$/);
    if (KNOWN_IDS) assert.ok(KNOWN_IDS.includes(c.section), c.section);
  }
});

test('index.html loads the boot module and the stylesheet; the flow reuses the existing importers', () => {
  const html = readFileSync(join(DASH, 'index.html'), 'utf8');
  assert.match(html, /js\/onboarding-boot\.js/);
  assert.match(html, /css\/onboarding\.css/);
  const ui = readFileSync(join(DASH, 'js/onboarding.js'), 'utf8');
  for (const m of ['interview.js', 'import-chats.js', 'import-ai.js']) assert.ok(ui.includes(m), m);
});

test('every onboarding string exists in it and en', () => {
  const keys = o => Object.entries(o).flatMap(([k, v]) => typeof v === 'object' ? keys(v).map(x => `${k}.${x}`) : [k]).sort();
  const en = JSON.parse(readFileSync(join(DASH, 'locales/en.json'), 'utf8')).onboarding;
  const it = JSON.parse(readFileSync(join(DASH, 'locales/it.json'), 'utf8')).onboarding;
  assert.deepEqual(keys(it), keys(en));
  const src = readFileSync(join(DASH, 'js/onboarding.js'), 'utf8');
  for (const m of src.matchAll(/t\('onboarding\.([a-z.]+)'\)/g)) assert.ok(keys(en).includes(m[1]), m[1]);
});

// «Redo the introduction» (Settings -> Profile -> Introduction) must open the flow even after it was dismissed or
// finished: the only way past `isDue` is `force`. Verified in a browser against a dismissed flow (smoke test 2026-12-05).
test('Settings buttons open the flow with force, whatever the saved status', async () => {
  const { readFileSync } = await import('node:fs');
  const shell = readFileSync(new URL('../js/tabs/settings-shell.js', import.meta.url), 'utf8');
  assert.match(shell, /openOnboarding\(null, \{ force: true, step \}\)/);
  assert.match(shell, /a === 'intro'\) openFlow\(b\.dataset\.step\)/);
  const onb = readFileSync(new URL('../js/onboarding.js', import.meta.url), 'utf8');
  assert.match(onb, /step = force \? \(M\.STEPS\.includes\(want\) \? want : M\.STEPS\[0\]\) : M\.startStep\(d\)/);
  // a dismissed or finished flow is never «due», so only `force` can reopen it
  assert.equal(M.isDue({ known: true, flow: { status: 'dismissed' } }), false);
  assert.equal(M.isDue({ known: true, flow: { status: 'done' } }), false);
});
