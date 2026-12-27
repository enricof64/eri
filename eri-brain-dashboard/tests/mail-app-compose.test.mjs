// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client: writing (a card of the card store). The module only opens a dialog, asks the server for the card and mounts
// it; sending belongs to the card. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { composerHtml, createComposer, canWrite, writable, pickMailbox, errorKey } from '../js/mail-app/compose-ui.js';
import { readingHtml } from '../js/mail-app/reading.js';
import { createSource } from '../js/mail-app/source.js';
import { createClient } from '../js/mail/client.js';

const W = (id, over = {}) => ({ id, label: id, address: `${id}@mail.example`, owner_kind: 'person', kind: 'imap', send: { operator: true, enabled: true, available: true }, ...over });
const tick = () => new Promise(r => setTimeout(r, 0));

function fake() {
  const kids = [];
  const host = { className: '', id: '', html: '', removed: false, listeners: {}, card: null,
    set innerHTML(v) { this.html = v; }, get innerHTML() { return this.html; },
    addEventListener(t, fn) { this.listeners[t] = fn; }, remove() { this.removed = true; },
    querySelector(sel) { return sel === '.mail-card' ? this.card : sel === '[role=dialog]' ? { focus() {} } : null; },
    click(el) { this.listeners.click({ target: { closest: () => el, ...el } }); } };
  const doc = { activeElement: null, createElement: () => host };
  const root = { appendChild: n => kids.push(n) };
  return { doc, root, host, kids };
}
const cards = () => { const m = []; return { calls: m, c: { mount: (el, deps) => m.push([el, deps]), deps: { tag: 'deps' } } }; };

test('who can write: only a person\'s own mailbox whose send is available AND switched on', () => {
  assert.equal(canWrite(W('a')), true);
  for (const bad of [W('b', { send: { operator: true, enabled: false, available: true } }), W('c', { send: { operator: true, enabled: true, available: false } }), W('d', { owner_kind: 'agent' }), W('e', { kind: 'file' }), W('f', { send: null }), null]) assert.equal(canWrite(bad), false);
  assert.deepEqual(writable([W('a'), W('b', { send: null })]).map(a => a.id), ['a']);
  assert.equal(pickMailbox([W('a'), W('b')], 'b'), 'b');
  assert.equal(pickMailbox([W('a'), W('b')], ''), null, 'two can write: the person picks');
  assert.equal(pickMailbox([W('a'), W('b', { send: null })], ''), 'a');
  assert.equal(pickMailbox([W('a'), W('b')], 'zz'), null);
});

test('the dialog: titles in en and it, the picker escapes, the slot carries the card id and nonce, errors are words', () => {
  const h = makeH();
  assert.ok(composerHtml(h, { mode: 'reply_all', phase: 'loading' }).includes('Reply all'));
  assert.ok(composerHtml(makeH('it'), { mode: 'forward', phase: 'loading' }).includes('Inoltra'));
  const pick = composerHtml(h, { mode: 'new', phase: 'pick', choices: [W('a', { label: 'Home <b>' })], hidden: true });
  assert.ok(pick.includes('Home &lt;b&gt;') && pick.includes('data-cmp="from"') && pick.includes('••••••') && !pick.includes('a@mail.example'));
  const card = composerHtml(h, { mode: 'reply', phase: 'card', card: { id: 'mc_' + 'a'.repeat(32), nonce: 'n"x' } });
  assert.ok(card.includes('class="mail-card-slot"') && card.includes('data-mail-card="mc_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"') && card.includes('data-nonce="n&quot;x"'));
  assert.ok(composerHtml(h, { mode: 'reply', phase: 'error', error: 'reply_not_enabled' }).includes('Signatures and sending'));
  assert.equal(errorKey({ code: 'mail.reply_not_enabled' }), 'reply_not_enabled');
  assert.equal(errorKey({ data: { error: { code: 'mail.unsupported' } } }), 'unsupported');
  assert.equal(errorKey(new Error('boom')), 'generic');
  assert.equal(errorKey({ code: 'mail.<script>' }), 'generic');
});

test('reply: asks the server for the card of that message and mounts it; closing removes the dialog', async () => {
  const f = fake(), k = cards(), asked = [];
  const source = { compose: async (m, b) => { asked.push([m, b]); return { card_id: 'mc_' + 'b'.repeat(32), nonce: 'nonce-12345' }; } };
  const c = createComposer({ doc: f.doc, root: f.root, source, h: makeH(), toast() {}, loadCards: async () => k.c, accounts: () => [W('a')], current: () => '' });
  assert.equal(c.open({ mode: 'reply', mailbox: 'a', messageId: 'm9' }), true);
  await tick(); await tick();
  assert.deepEqual(asked, [['a', { mode: 'reply', message_id: 'm9' }]]);
  assert.equal(f.kids.length, 1); assert.ok(f.host.html.includes('data-mail-card="mc_bbbb'));
  assert.deepEqual(k.calls.map(x => x[1]), [{ tag: 'deps' }]);
  assert.equal(c.close(), true); assert.equal(f.host.removed, true);
});

test('new message: one writable mailbox starts at once, two ask which one first; none says why', async () => {
  const asked = [];
  const source = { compose: async (m) => { asked.push(m); return { card_id: 'mc_' + 'c'.repeat(32), nonce: 'nonce-12345' }; } };
  const mk = accounts => { const f = fake(); return { f, c: createComposer({ doc: f.doc, root: f.root, source, h: makeH(), toast() {}, loadCards: async () => cards().c, accounts: () => accounts }) }; };
  const one = mk([W('a')]); one.c.open({ mode: 'new' }); await tick(); await tick(); assert.deepEqual(asked, ['a']);
  const two = mk([W('a'), W('b')]); two.c.open({ mode: 'new' }); assert.equal(two.c.state.phase, 'pick'); assert.equal(asked.length, 1);
  two.f.host.click({ dataset: { cmp: 'from', id: 'b' } }); await tick(); await tick(); assert.deepEqual(asked, ['a', 'b']);
  const none = mk([W('a', { send: null })]); none.c.open({ mode: 'new' }); assert.equal(none.c.state.phase, 'error'); assert.ok(none.f.host.html.includes('not switched on'));
});

test('a server refusal is said in words; a message inside its undo window keeps its dialog; a missing card UI opens nothing', async () => {
  const f = fake(); const toasts = [];
  const source = { compose: async () => { throw Object.assign(new Error('x'), { code: 'mail.reply_not_enabled' }); } };
  const c = createComposer({ doc: f.doc, root: f.root, source, h: makeH(), toast: m => toasts.push(m), loadCards: async () => cards().c, accounts: () => [W('a')] });
  c.open({ mode: 'reply', mailbox: 'a', messageId: 'm1' }); await tick(); await tick();
  assert.equal(c.state.phase, 'error'); assert.ok(f.host.html.includes('not switched on'));
  f.host.card = { dataset: { state: 'sending' } };
  assert.equal(c.close(), false); assert.equal(f.host.removed, false); assert.equal(toasts.length, 1);
  f.host.card = { dataset: { state: 'draft' } };
  assert.equal(c.close(), true);
  assert.equal(createComposer({ doc: f.doc, root: f.root, source: {}, h: makeH(), loadCards: async () => ({}), accounts: () => [] }).open({ mode: 'new' }), false);
  assert.equal(createComposer({ doc: f.doc, root: f.root, source, h: makeH(), loadCards: null, accounts: () => [] }).open({ mode: 'new' }), false);
  assert.equal(createComposer({ doc: f.doc, root: f.root, source, h: makeH(), loadCards: async () => ({}), accounts: () => [] }).open({ mode: 'bogus' }), false);
});

test('the reading toolbar: reply, reply all and forward are live only when the page can write', () => {
  const h = makeH(); const thread = { id: 't', mailbox: 'a', subject: 's', messages: [] };
  const on = readingHtml(h, thread, { open: new Set(), caps: { compose: true }, remote: { once: new Set(), always: new Set() } });
  const off = readingHtml(h, thread, { open: new Set(), caps: {}, remote: { once: new Set(), always: new Set() } });
  for (const a of ['reply', 'reply_all', 'forward']) {
    assert.ok(new RegExp(`data-read-act="${a}"[^>]*>`).test(on) && !new RegExp(`data-read-act="${a}"[^>]*aria-disabled`).test(on), a);
    assert.ok(new RegExp(`data-read-act="${a}"[^>]*aria-disabled="true"`).test(off), a);
  }
});

test('the source: compose is one POST of the mailbox, and the demo has none', async () => {
  const seen = [];
  const client = createClient({ transport: async (path, o) => { seen.push([path, o && o.method, o && o.body]); return { card_id: 'mc_x', nonce: 'n' }; } });
  const src = createSource({ demo: false, client });
  await src.compose('m1', { mode: 'new' });
  assert.deepEqual(seen, [['/v1/mail/mailboxes/m1/compose', 'POST', { mode: 'new' }]]);
  assert.equal(createSource({ demo: true }).compose, undefined);
});
