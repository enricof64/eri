// SPDX-License-Identifier: MPL-2.0
// Settings card «where your investments are read from»: the model, the request body, the wording in both languages, the wiring. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { sourceModel, sourceBody, sourceFailure, sourceCardHtml, wireSource, MIN_REASON } from '../js/finance-app/view-portfolio-source.js';
import { viewPath } from '../js/finance/contract.js';
import { createClient } from '../js/finance/client.js';
import { settings } from '../js/finance-app/view-settings.js';
import { makeApp } from './_finance-app-h.mjs';

const status = (over = {}) => ({ enabled: true, source: 'wrapper', override: false,
  can_switch: { native: { ok: false, overridable: true, reason: 'x', probation_days: { streak: 12, required: 30 } }, wrapper: { ok: true } }, ...over });

test('model: absent when the server does not offer the native portfolio', () => {
  assert.equal(sourceModel(null), null);
  assert.equal(sourceModel({ enabled: false }), null);
  assert.deepEqual(sourceModel(status()), { source: 'wrapper', override: false, ready: false, overridable: true, streak: 12, required: 30 });
  assert.equal(sourceModel(status({ source: 'native', override: true })).override, true);
});

test('body: switch back needs no reason, ready needs none, override needs ten characters', () => {
  assert.deepEqual(sourceBody(sourceModel(status({ source: 'native' })), ''), { source: 'wrapper' });
  const ready = status(); ready.can_switch.native.ok = true;
  assert.deepEqual(sourceBody(sourceModel(ready), ''), { source: 'native' });
  const m = sourceModel(status());
  assert.equal(sourceBody(m, 'too short'), null);
  assert.equal(MIN_REASON, 10);
  assert.deepEqual(sourceBody(m, '  checked every figure by hand  '), { source: 'native', override_reason: 'checked every figure by hand' });
  const locked = status(); locked.can_switch.native.overridable = false;
  assert.equal(sourceBody(sourceModel(locked), 'a long enough reason'), null, 'the server flag is never overridable');
});

test('failure words', () => {
  assert.equal(sourceFailure({ status: 409 }), 'notready');
  assert.equal(sourceFailure({ status: 422 }), 'invalid');
  assert.equal(sourceFailure({ status: 403 }), 'cards');
  assert.equal(sourceFailure({ status: 404 }), 'off');
  assert.equal(sourceFailure(new Error('x')), 'error');
});

test('card: each state is worded in both languages, with no server sentence and no bare product name', () => {
  for (const lang of ['en', 'it']) {
    const h = makeApp(lang);
    assert.equal(sourceCardHtml(h, null, null), '');
    const ready = status(); ready.can_switch.native.ok = true;
    const locked = status(); locked.can_switch.native.overridable = false;
    for (const st of [status(), ready, locked, status({ source: 'native' }), status({ source: 'native', override: true })]) {
      const html = sourceCardHtml(h, sourceModel(st), { kind: 'ok', key: 'finance.src.msg.pending' });
      assert.match(html, /id="fa-src"/);
      assert.ok(!html.includes('>x<'), 'the server reason is not echoed');
    }
    assert.match(sourceCardHtml(h, sourceModel(status()), null), /name="reason"/);
    assert.match(sourceCardHtml(h, sourceModel(status()), null), lang === 'en' ? /12 of 30 clean days/ : /12 giorni puliti su 30/);
    assert.doesNotMatch(sourceCardHtml(h, sourceModel(status({ source: 'native' })), null), /name="reason"/);
  }
});

test('the status read is allowed by the contract; the write goes to the card route', async () => {
  assert.equal(viewPath('native/portfolio/status'), '/v1/finance/view/native/portfolio/status');
  const seen = [];
  const c = createClient({ transport: async (path, opts) => { seen.push([path, opts && opts.method, opts && opts.body]); return { status: 'approval_pending' }; } });
  const r = await c.portfolioSource({ source: 'wrapper' });
  assert.equal(r.status, 'approval_pending');
  assert.deepEqual(seen, [['/v1/finance/portfolio/source', 'POST', { source: 'wrapper' }]]);
  assert.equal((await createClient({ demo: true }).portfolioSource({ source: 'native' })).status, 'approval_pending');
});

function fakeForm(reason) {
  const handlers = {};
  const form = { addEventListener: (ev, fn) => { handlers[ev] = fn; }, querySelector: sel => (sel === '[name="reason"]' ? { type: 'textarea', value: reason } : null),
    querySelectorAll: () => [] };
  return { form, fire: () => handlers.submit({ preventDefault() {} }) };
}

test('wiring: a short reason is not sent; a good one asks the card and says to approve on the phone', async () => {
  const m = sourceModel(status());
  for (const [reason, sent, key] of [['short', 0, 'finance.src.msg.reason'], ['a good enough reason', 1, 'finance.src.msg.pending']]) {
    const { form, fire } = fakeForm(reason);
    const calls = []; const said = [];
    wireSource({ querySelector: () => form }, m, { client: { portfolioSource: async b => { calls.push(b); return { status: 'approval_pending' }; } },
      say: (k, kk) => said.push([k, kk]), reload: () => {} });
    await fire();
    assert.equal(calls.length, sent);
    assert.equal(said[0][1], key);
  }
  const { form, fire } = fakeForm('a good enough reason'); const said = [];
  wireSource({ querySelector: () => form }, m, { client: { portfolioSource: async () => { throw Object.assign(new Error('x'), { status: 409 }); } },
    say: (k, kk) => said.push(kk), reload: () => {} });
  await fire();
  assert.deepEqual(said, ['finance.src.msg.fail.notready']);
});

test('settings screen: the card appears only when the server offers the portfolio', async () => {
  const get = async name => { if (name === 'native/portfolio/status') return status(); if (name === 'native/plan/setting') return { available: true, features: {}, enabled: true }; throw Object.assign(new Error('off'), { status: 404 }); };
  const ctx = { client: { get }, prefs: { hidden: false, person: 'me', range: '1Y' }, h: makeApp('en') };
  const data = await settings.load(ctx);
  assert.match(settings.render(data, ctx), /id="fa-src"/);
  const none = await settings.load({ ...ctx, client: { get: async n => { if (n === 'native/plan/setting') return { available: true, features: {}, enabled: true }; throw Object.assign(new Error('off'), { status: 404 }); } } });
  assert.doesNotMatch(settings.render(none, ctx), /id="fa-src"/);
});
