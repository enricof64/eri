// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client, the per-mailbox health banner: stable codes to words (en and it), nothing for a healthy mailbox,
// masked with «hide», in the list and inside the settings card, never for an agent mailbox.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { healthOf, healthLineHtml, healthBarHtml } from '../js/mail-app/health.js';
import { accountCardHtml } from '../js/mail-app/settings.js';
import { ACCOUNTS } from '../js/mail-app/fixtures.js';

const acc = (health, over = {}) => ({ ...ACCOUNTS[0], id: 'a1', label: 'Erin work', state: 'ok', health, ...over });
const NOW = Date.UTC(2026, 11, 24, 12) ;

test('a healthy or missing health draws nothing; only info, warn and error are lines', () => {
  const h = makeH('en');
  for (const hl of [null, undefined, {}, { level: 'ok', code: 'ok' }, { level: 'weird', code: 'x' }]) assert.equal(healthLineHtml(h, acc(hl)), '', JSON.stringify(hl));
  assert.equal(healthBarHtml(h, [acc({ level: 'ok', code: 'ok' })]), '');
  assert.equal(healthOf(acc({ level: 'warn', code: 'stale', since: 5 })).level, 'warn');
});

test('every stable code has words in en and it, with the account name, the hours and the count', () => {
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    const since = Math.floor(NOW / 1000) - 8 * 3600 - 10;
    const cases = [{ level: 'error', code: 'reauth' }, { level: 'error', code: 'login_failed' }, { level: 'warn', code: 'stale', since }, { level: 'info', code: 'gaps', count: 4 }, { level: 'warn', code: 'mail.provider' }];
    for (const hl of cases) {
      const html = healthLineHtml(h, acc(hl), { now: NOW, link: true });
      assert.ok(html.includes('role="status"') && html.includes('Erin work') && html.includes(`data-health="${hl.code}"`), hl.code);
    }
    assert.ok(healthLineHtml(h, acc(cases[2]), { now: NOW }).includes('8'));
    assert.ok(healthLineHtml(h, acc(cases[3]), { now: NOW }).includes('4'));
    assert.ok(!/<span>[^<]*mail\.provider/.test(healthLineHtml(h, acc(cases[4]), { now: NOW })), 'an unknown code is never shown as text');
  }
});

test('a sign-in problem links to Accounts in the bar, and the mailbox name is masked with hide on', () => {
  const h = makeH('en');
  const bar = healthBarHtml(h, [acc({ level: 'error', code: 'reauth' })]);
  assert.ok(bar.includes('ma-healthbar') && bar.includes('href='));
  const masked = healthBarHtml(h, [acc({ level: 'error', code: 'reauth' })], { hidden: true });
  assert.ok(!masked.includes('Erin work') && masked.includes('••••••'));
  assert.ok(!healthLineHtml(h, acc({ level: 'warn', code: 'stale', since: 1 })).includes('href='), 'a stale sync has nothing to reconnect');
});

test('an agent mailbox is not the person\'s to fix: no line in the bar', () => {
  const h = makeH('en');
  assert.equal(healthBarHtml(h, [acc({ level: 'error', code: 'reauth' }, { owner_kind: 'agent' })]), '');
});

test('the settings card shows the line, and not twice when its own reconnect banner is already there', () => {
  const h = makeH('en');
  const ctx = { jobs: {}, hidden: false };
  const stale = accountCardHtml(h, acc({ level: 'warn', code: 'stale', since: 1 }), ctx);
  assert.equal((stale.match(/data-health="stale"/g) || []).length, 1);
  const re = accountCardHtml(h, acc({ level: 'error', code: 'reauth' }, { state: 'needs_reauth' }), ctx);
  assert.ok(!re.includes('data-health='));
});
