// SPDX-License-Identifier: MPL-2.0
// ERI Mail web: «Add Outlook.com / Microsoft 365» with the device code. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { blankMs, applyStatus, applyStart, applyPoll, applyFailure, microsoftBlockHtml, msOffered, safeUri, errorText } from '../js/mail-app/microsoft-connect.js';
import { createSettings } from '../js/mail-app/settings-ui.js';
import { accountsPageHtml } from '../js/mail-app/settings.js';
import { createSource } from '../js/mail-app/source.js';

const START = { flow: 'mf1.abc', user_code: 'ABCD-EFGH', verification_uri: 'https://www.microsoft.com/link', expires_in: 900, interval: 5 };

test('nothing is offered until the server says the install has Microsoft sign-in, and a key', () => {
  const h = makeH();
  const ms = blankMs();
  assert.equal(microsoftBlockHtml(h, ms), '');
  applyStatus(ms, { device_available: false, key_ready: true });
  assert.equal(msOffered(ms), false);
  applyStatus(ms, { device_available: true, key_ready: false });
  assert.equal(microsoftBlockHtml(h, ms), '');
  applyStatus(ms, { device_available: true, key_ready: true });
  assert.ok(microsoftBlockHtml(h, ms).includes('data-ms="start"'));
  assert.ok(!accountsPageHtml(h, [], { hidden: false, jobs: {}, ms: blankMs() }).includes('data-ms-block'));
  assert.ok(accountsPageHtml(h, [], { hidden: false, jobs: {}, ms }).includes('data-ms-block'));
});

test('waiting shows the code and a link to Microsoft only', () => {
  const h = makeH();
  const ms = applyStatus(blankMs(), { device_available: true, key_ready: true });
  applyStart(ms, START);
  const html = microsoftBlockHtml(h, ms);
  assert.ok(html.includes('ABCD-EFGH') && html.includes('href="https://www.microsoft.com/link"') && html.includes('data-ms="cancel"'));
  applyStart(ms, { ...START, verification_uri: 'https://evil.example/phish' });          // a server answer is data: never a place to send the person
  assert.ok(!microsoftBlockHtml(h, ms).includes('evil.example') && microsoftBlockHtml(h, ms).includes('microsoft.com/devicelogin'));
  assert.equal(safeUri('javascript:alert(1)'), '');
  assert.equal(safeUri('https://login.microsoftonline.com/x'), 'https://login.microsoftonline.com/x');
  assert.equal(safeUri('https://microsoft.com.evil.example/'), '');
});

test('admin consent and conditional access are said in words, in both languages', () => {
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    const ms = applyStatus(blankMs(), { device_available: true, key_ready: true });
    applyFailure(ms, 'microsoft.admin_consent_required');
    const html = microsoftBlockHtml(h, ms);
    assert.ok(/administrat|amministrator/i.test(html), lang);
    assert.ok(!/AADSTS/.test(html));
    assert.ok(errorText(h, 'microsoft.blocked_by_policy').length > 20);
    assert.equal(errorText(h, 'no.such.code'), h.t('mail.app.ms.err_generic'));
  }
});

test('poll: pending keeps waiting and may slow down, linked ends with the address', () => {
  const ms = applyStart(applyStatus(blankMs(), { device_available: true, key_ready: true }), START);
  applyPoll(ms, { status: 'pending', interval: 10 });
  assert.equal(ms.phase, 'waiting'); assert.equal(ms.interval, 10);
  applyPoll(ms, { status: 'linked', account: { email: 'owner@example.com' } });
  assert.equal(ms.phase, 'linked'); assert.equal(ms.linked, 'owner@example.com');
});

function fakeHost() {
  const listeners = {};
  return { listeners, innerHTML: '', addEventListener(t, f) { listeners[t] = f; }, querySelector() { return null; } };
}

test('the controller starts the flow, polls at the interval, links, and stops its timer on destroy', async () => {
  const h = makeH();
  const timers = [];
  const win = { setTimeout: (f, ms) => { timers.push({ f, ms }); return timers.length; }, clearTimeout: id => { if (timers[id - 1]) timers[id - 1].dead = true; }, confirm: () => true };
  const calls = [];
  const answers = [{ status: 'pending', interval: 5 }, { status: 'linked', account: { email: 'owner@example.com' } }];
  const source = { microsoft: { status: async () => ({ device_available: true, key_ready: true }), start: async () => { calls.push('start'); return START; }, poll: async f => { calls.push('poll:' + f); return answers.shift(); } } };
  let reloads = 0;
  const host = fakeHost();
  const ctl = createSettings(host, { source, h, win, accounts: () => [], reloadAccounts: async () => { reloads++; }, hidden: () => false, prefs: {}, getTheme: () => 'auto', toast() {}, setPref() {}, setTheme() {} });
  await ctl.show('accounts');
  assert.ok(host.innerHTML.includes('data-ms="start"'));
  host.listeners.click({ target: { closest: () => ({ dataset: { ms: 'start' }, matches: () => false, getAttribute: () => null }) } });
  await new Promise(r => setImmediate(r));
  assert.ok(host.innerHTML.includes('ABCD-EFGH'));
  assert.equal(timers.at(-1).ms, 5000);
  await timers.at(-1).f();                                  // first poll: pending, schedules the next
  assert.equal(ctl.state.ms.phase, 'waiting');
  await timers.at(-1).f();                                  // second poll: linked
  assert.equal(ctl.state.ms.phase, 'linked');
  assert.deepEqual(calls, ['start', 'poll:mf1.abc', 'poll:mf1.abc']);
  assert.ok(reloads >= 2 && host.innerHTML.includes('owner@example.com'));
  ctl.destroy();
});

test('an error from the poll ends the flow and shows the server words', async () => {
  const h = makeH();
  const timers = [];
  const win = { setTimeout: f => { timers.push(f); return timers.length; }, clearTimeout() {}, confirm: () => true };
  const source = { microsoft: { status: async () => ({ device_available: true, key_ready: true }), start: async () => START, poll: async () => { throw Object.assign(new Error('x'), { code: 'microsoft.admin_consent_required' }); } } };
  const host = fakeHost();
  const ctl = createSettings(host, { source, h, win, accounts: () => [], reloadAccounts: async () => {}, hidden: () => false, prefs: {}, getTheme: () => 'auto', toast() {}, setPref() {}, setTheme() {} });
  await ctl.show('accounts');
  host.listeners.click({ target: { closest: () => ({ dataset: { ms: 'start' }, matches: () => false, getAttribute: () => null }) } });
  await new Promise(r => setImmediate(r));
  await timers.at(-1)();
  assert.equal(ctl.state.ms.phase, 'error');
  assert.ok(/administrator/i.test(host.innerHTML) && host.innerHTML.includes('data-ms="start"'));
  ctl.destroy();
});

test('the demo source offers no Microsoft sign-in', () => {
  assert.equal(createSource({ demo: true }).microsoft, undefined);
});
