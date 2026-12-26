// SPDX-License-Identifier: MPL-2.0
// ERI Mail M9 slices 2-3, the web side: the sender card in the reading pane and the suggestion call. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { senderCardHtml, createCards, keyOf } from '../js/mail-app/sender-card.js';
import { readingHtml } from '../js/mail-app/reading.js';
import { createSource } from '../js/mail-app/source.js';
import { createClient } from '../js/mail/client.js';

const KNOWN = { address: 'ada@example.org', known: true, contact: { id: 1, name: 'Ada <b>Example</b>', company: 'Example Org', job: 'Engineer', last_interaction: '2026-11-02', notes: 2 } };

test('the card: known says who and what, unknown says so, an address book that did not answer shows nothing', () => {
  const h = makeH();
  const k = senderCardHtml(h, KNOWN);
  assert.ok(k.includes('Ada &lt;b&gt;Example&lt;/b&gt;') && !k.includes('<b>Example') && k.includes('Engineer, Example Org') && k.includes('last contact 2026-11-02') && k.includes('2 notes'));
  assert.ok(senderCardHtml(h, { known: false }).includes('Not in your contacts'));
  assert.equal(senderCardHtml(h, { known: null }), '');
  assert.equal(senderCardHtml(h, null), '');
  assert.ok(senderCardHtml(makeH('it'), { known: false }).includes('Non è nei tuoi contatti'));
  assert.ok(!/<a |<button/.test(k), 'no link and no action: nothing is created from here');
});

test('the reading pane shows the card of an open message, and not when the person hides personal details', () => {
  const h = makeH();
  const thread = { id: 't', mailbox: 'b', subject: 's', messages: [{ id: 'm1', from: { name: 'Ada', addr: 'Ada@Example.org' }, to: [], date: '2026-12-20T09:00:00Z', text: 'hi', attachments: [] }] };
  const ctx = { open: new Set(['m1']), hidden: false, lang: 'en', now: new Date('2026-12-23T12:00:00Z'), viewMode: {}, remote: { once: new Set(), always: new Set() }, caps: {}, htmlUrl: () => '', cards: { 'ada@example.org': KNOWN } };
  assert.ok(readingHtml(h, thread, ctx).includes('data-sender-card="known"'));
  assert.ok(!readingHtml(h, thread, { ...ctx, hidden: true }).includes('data-sender-card'));
  assert.ok(!readingHtml(h, thread, { ...ctx, cards: {} }).includes('data-sender-card'));
});

test('cards are asked once per address, only when enabled, and a failure is asked again next time', async () => {
  const asked = []; let fail = true, paints = 0;
  const source = { senderCard: async a => { asked.push(a); if (fail) throw new Error('x'); return { address: a, known: false }; } };
  const c = createCards({ source, repaint: () => { paints++; } });
  const th = { messages: [{ from: { addr: 'A@example.org' } }, { from: { addr: 'a@example.org' } }, { from: { addr: 'nonsense' } }, { from: null }] };
  c.load(th, false); assert.deepEqual(asked, []);
  c.load(th, true); await new Promise(r => setImmediate(r));
  assert.deepEqual(asked, ['a@example.org']);
  fail = false; c.load(th, true); await new Promise(r => setImmediate(r));
  assert.deepEqual(asked, ['a@example.org', 'a@example.org']); assert.deepEqual(c.cards['a@example.org'], { address: 'a@example.org', known: false }); assert.equal(paints, 1);
  c.load(th, true); await new Promise(r => setImmediate(r)); assert.equal(asked.length, 2);
  assert.equal(keyOf(' X@Y.Z '), 'x@y.z');
});

test('the source: flags carry the switch, the card and the suggestions are the person-only routes', async () => {
  const seen = [];
  const client = createClient({ transport: async path => { seen.push(path); if (path === '/v1/mail/features') return { invites: false, contacts: true }; if (path.startsWith('/v1/mail/contacts/suggest')) return { contacts: [{ id: 1, name: 'Ada', addresses: ['ada@example.org'] }] }; return KNOWN; } });
  const src = createSource({ demo: false, client });
  assert.equal((await src.flags()).contacts, true);
  assert.equal((await src.senderCard('ada@example.org')).known, true);
  assert.equal((await src.suggestContacts('ad'))[0].addresses[0], 'ada@example.org');
  assert.deepEqual(seen.slice(1), ['/v1/mail/senders/card?address=ada%40example.org', '/v1/mail/contacts/suggest?q=ad']);
  assert.equal((await createSource({ demo: false, client: createClient({ transport: async () => { throw new Error('x'); } }) }).flags()).contacts, false);
});
