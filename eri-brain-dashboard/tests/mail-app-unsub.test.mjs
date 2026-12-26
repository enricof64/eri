// SPDX-License-Identifier: MPL-2.0
// ERI Mail M9 slice 4, the web side: the unsubscribe assistant. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { unsubHtml, createUnsubs, failText } from '../js/mail-app/unsub-ui.js';
import { readingHtml } from '../js/mail-app/reading.js';
import { createSource } from '../js/mail-app/source.js';
import { createClient } from '../js/mail/client.js';

const OFFER = { methods: [{ method: 'one_click', host: 'lists.example.net' }, { method: 'mailto', to: 'leave@lists.example.net' }], link_only: false, host: 'lists.example.net' };
const M = { id: 'm1', unsubscribe: true };

test('nothing shows without the switch or without a way out; a link-only offer says it will not open it', () => {
  const h = makeH();
  assert.equal(unsubHtml(h, M, { unsubOn: false }), '');
  assert.equal(unsubHtml(h, { id: 'm1', unsubscribe: false }, { unsubOn: true }), '');
  assert.ok(unsubHtml(h, M, { unsubOn: true, unsubs: {} }).includes('data-unsub="open"'));
  const o = unsubHtml(h, M, { unsubOn: true, unsubs: { m1: { phase: 'offer', offer: OFFER } } });
  assert.ok(o.includes('data-unsub="one_click"') && o.includes('lists.example.net') && o.includes('data-unsub="mailto"') && o.includes('leave@lists.example.net'));
  assert.ok(!/https?:\/\//.test(o), 'no full link is ever shown');
  const lo = unsubHtml(h, M, { unsubOn: true, unsubs: { m1: { phase: 'offer', offer: { methods: [], link_only: true, host: 'lists.example.net' } } } });
  assert.ok(lo.includes('does not open it for you') && !lo.includes('data-unsub="one_click"'));
  assert.ok(unsubHtml(makeH('it'), M, { unsubOn: true, unsubs: { m1: { phase: 'offer', offer: OFFER } } }).includes('Scrivi a'));
});

test('results and refusals are said in words', () => {
  const h = makeH();
  for (const [status, text] of [['done', 'accepted the request'], ['redirect', 'did not confirm'], ['refused', 'refused the request'], ['error', 'did not answer']]) {
    assert.ok(unsubHtml(h, M, { unsubOn: true, unsubs: { m1: { phase: 'done', result: { status, host: 'lists.example.net' } } } }).includes(text), status);
  }
  assert.ok(failText(h, 'mail.unsubscribe_blocked').includes('not a public one'));
  assert.equal(failText(h, 'x'), h.t('mail.app.unsub.err.generic'));
});

function wire(over = {}) {
  const calls = [];
  const source = { unsubscribe: {
    offer: async (b, m) => { calls.push(['offer', b, m]); return OFFER; },
    run: async (b, m, method) => { calls.push(['run', b, m, method]); return method === 'mailto' ? { card_id: 'mc_u', nonce: 'n9', card: { id: 'mc_u', account: 'a', to: ['leave@lists.example.net'], subject: 's', body: '' } } : { method, host: 'lists.example.net', status: 'done' }; },
    send: async c => { calls.push(['send', c.id, c.nonce]); return {}; }, undo: async c => { calls.push(['undo', c.id]); return {}; }, discard: async c => { calls.push(['discard', c.id]); return {}; }, ...over } };
  const toasts = [];
  return { calls, toasts, u: createUnsubs({ source, repaint() {}, toast: x => toasts.push(x), t: k => k }) };
}
const btn = (unsub, mid = 'm1') => ({ dataset: { unsub, mid } });
const tick = () => new Promise(r => setImmediate(r));

test('opening only asks what is offered; nothing is done until a method is clicked', async () => {
  const { calls, u } = wire();
  u.click(btn('open'), { mailbox: 'box1' }); await tick();
  assert.deepEqual(calls, [['offer', 'box1', 'm1']]); assert.equal(u.state.m1.phase, 'offer');
  u.click(btn('one_click'), null); await tick();
  assert.deepEqual(calls.at(-1), ['run', 'box1', 'm1', 'one_click']); assert.deepEqual([u.state.m1.phase, u.state.m1.result.status], ['done', 'done']);
});

test('mailto prepares a draft; only Send sends it; cancel discards; undo stops a sent one', async () => {
  const { calls, u } = wire();
  u.click(btn('open'), { mailbox: 'box1' }); await tick();
  u.click(btn('mailto')); await tick();
  assert.equal(u.state.m1.phase, 'review'); assert.ok(!calls.some(c => c[0] === 'send'));
  u.click(btn('cancel')); await tick();
  assert.equal(u.state.m1, undefined); assert.deepEqual(calls.at(-1), ['discard', 'mc_u']);
  u.click(btn('open'), { mailbox: 'box1' }); await tick(); u.click(btn('mailto')); await tick(); u.click(btn('send')); await tick();
  assert.equal(u.state.m1.phase, 'sent'); assert.deepEqual(calls.at(-1), ['send', 'mc_u', 'n9']);
  u.click(btn('undo')); await tick(); assert.equal(u.state.m1, undefined); assert.deepEqual(calls.at(-1), ['undo', 'mc_u']);
});

test('a refusal keeps nothing half done and offers a way out', async () => {
  const { u } = wire({ run: async () => { throw Object.assign(new Error('x'), { code: 'mail.unsubscribe_blocked' }); } });
  u.click(btn('open'), { mailbox: 'box1' }); await tick(); u.click(btn('one_click')); await tick();
  assert.deepEqual([u.state.m1.phase, u.state.m1.error], ['error', 'mail.unsubscribe_blocked']);
  assert.ok(unsubHtml(makeH(), M, { unsubOn: true, unsubs: u.state }).includes('data-unsub="close"'));
  assert.equal(u.click({ dataset: {} }), false);
});

test('the reading pane shows the offer button only for a message that has a way out and when enabled', () => {
  const h = makeH();
  const thread = { id: 't', mailbox: 'b', subject: 's', messages: [{ id: 'm1', unsubscribe: true, from: { name: 'S', addr: 's@lists.example.net' }, to: [], date: '2026-12-20T09:00:00Z', text: 'hi', attachments: [] }] };
  const ctx = { open: new Set(['m1']), hidden: false, lang: 'en', now: new Date('2026-12-23T12:00:00Z'), viewMode: {}, remote: { once: new Set(), always: new Set() }, caps: { unsubscribe: true }, htmlUrl: () => '' };
  assert.ok(readingHtml(h, thread, ctx).includes('data-unsub="open"'));
  assert.ok(!readingHtml(h, thread, { ...ctx, caps: {} }).includes('data-unsub'));
  assert.ok(!readingHtml(h, thread, { ...ctx, hidden: true }).includes('data-unsub'));
});

test('the source: the switch, the offer route and the person-click route', async () => {
  const seen = [];
  const client = createClient({ transport: async (path, o) => { seen.push([path, o && o.method, o && o.body]); return path === '/v1/mail/features' ? { unsubscribe: true } : OFFER; } });
  const src = createSource({ demo: false, client });
  assert.equal((await src.flags()).unsubscribe, true);
  await src.unsubscribe.offer('box1', 'g:m1'); await src.unsubscribe.run('box1', 'g:m1', 'one_click');
  assert.deepEqual(seen[1], ['/v1/mail/mailboxes/box1/messages/g%3Am1/unsubscribe', undefined, undefined]);
  assert.deepEqual(seen[2], ['/v1/mail/mailboxes/box1/messages/g%3Am1/unsubscribe', 'POST', { method: 'one_click' }]);
});
