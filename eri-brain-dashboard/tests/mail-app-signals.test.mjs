// SPDX-License-Identifier: MPL-2.0
// ERI Mail M9 slice 6, the web side: the signals panel. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { signalsHtml, createSignals, CODES } from '../js/mail-app/signals.js';
import { readingHtml } from '../js/mail-app/reading.js';
import { createSource } from '../js/mail-app/source.js';
import { createClient } from '../js/mail/client.js';

test('every code the server can send has words in both languages, and a detail is escaped', () => {
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    for (const code of CODES) { const out = signalsHtml(h, [{ code, level: 'warn', detail: 'x.example.net' }]); assert.ok(out.includes('<li') && !out.includes('{detail}'), `${lang} ${code}`); }
  }
  const html = signalsHtml(makeH(), [{ code: 'link_text_differs', level: 'warn', detail: 'a.example.org -> <b>evil</b>' }]);
  assert.ok(html.includes('&lt;b&gt;evil') && !html.includes('<b>evil'));
  assert.ok(html.includes('not a verdict') && html.includes('Be careful'));
});

test('nothing to say shows nothing; an unknown code from a newer server is ignored; info only is calm', () => {
  const h = makeH();
  assert.equal(signalsHtml(h, []), ''); assert.equal(signalsHtml(h, null), '');
  assert.equal(signalsHtml(h, [{ code: 'from_the_future', level: 'warn', detail: '' }]), '');
  const calm = signalsHtml(h, [{ code: 'auth_absent', level: 'info', detail: '' }]);
  assert.ok(calm.includes('Worth a look') && !calm.includes('ma-signals-warn'));
});

test('the reading pane shows the panel under the header, and not when the person hides details', () => {
  const h = makeH();
  const thread = { id: 't', mailbox: 'b', subject: 's', messages: [{ id: 'm1', from: { name: 'A', addr: 'a@example.org' }, to: [], date: '2026-12-20T09:00:00Z', text: 'hi', attachments: [] }] };
  const ctx = { open: new Set(['m1']), hidden: false, lang: 'en', now: new Date('2026-12-23T12:00:00Z'), viewMode: {}, remote: { once: new Set(), always: new Set() }, caps: {}, htmlUrl: () => '', signals: { m1: [{ code: 'reply_to_differs', level: 'warn', detail: 'o.example.net' }] } };
  assert.ok(readingHtml(h, thread, ctx).includes('data-signals'));
  assert.ok(!readingHtml(h, thread, { ...ctx, hidden: true }).includes('data-signals'));
  assert.ok(!readingHtml(h, thread, { ...ctx, signals: {} }).includes('data-signals'));
});

test('signals are asked once per message and only when enabled', async () => {
  const asked = [];
  const source = { signals: async (b, m) => { asked.push(`${b}/${m}`); return [{ code: 'auth_absent', level: 'info', detail: '' }]; } };
  let paints = 0; const s = createSignals({ source, repaint: () => { paints++; } });
  const th = { mailbox: 'b1', messages: [{ id: 'm1' }, { id: 'm2', mailbox: 'b2' }] };
  s.load(th, false); assert.deepEqual(asked, []);
  s.load(th, true); await new Promise(r => setImmediate(r));
  assert.deepEqual(asked, ['b1/m1', 'b2/m2']); assert.equal(s.found.m1.length, 1); assert.equal(paints, 2);
  s.load(th, true); assert.equal(asked.length, 2);
});

test('the source: the switch in the flags, and the route', async () => {
  const seen = [];
  const client = createClient({ transport: async path => { seen.push(path); return path === '/v1/mail/features' ? { invites: false, signals: true } : { signals: [{ code: 'auth_absent', level: 'info', detail: '' }] }; } });
  const src = createSource({ demo: false, client });
  assert.equal((await src.flags()).signals, true);
  assert.equal((await src.signals('box1', 'g:m1'))[0].code, 'auth_absent');
  assert.equal(seen[1], '/v1/mail/mailboxes/box1/messages/g%3Am1/signals');
});
