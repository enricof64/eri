// SPDX-License-Identifier: AGPL-3.0-only
// Quoted reply (SPEC §350): the pure model of js/chat/reply.js.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as R from '../js/chat/reply.js';

const escHtml = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const t = (k, v = {}) => k + JSON.stringify(v);
const names = { you: 'You', eri: 'ERI' };

test('excerptOf: light markdown out, blank lines dropped, capped', () => {
  assert.equal(R.excerptOf('**Paris**\n\n  and `Rome`\n'), 'Paris\nand Rome');
  const long = R.excerptOf('x'.repeat(500));
  assert.equal(long.length, R.EXCERPT);
  assert.ok(long.endsWith('…'));
  assert.equal(R.excerptOf(null), '');
});

test('canReply: settled user/assistant text only, never read-only', () => {
  assert.equal(R.canReply({ id: 'a', role: 'assistant', content: 'hi' }), true);
  assert.equal(R.canReply({ id: 'a', role: 'user', content: 'hi' }, { readOnly: true }), false);
  assert.equal(R.canReply({ id: 'a', role: 'user', content: 'hi', local: true }), false);
  assert.equal(R.canReply({ id: 'a', role: 'user', content: '  ' }), false);
  assert.equal(R.canReply({ id: 'a', role: 'user', content: 'x', kind: 'approval_outcome' }), false);
  assert.equal(R.canReply({ id: 'a', role: 'system', content: 'x' }), false);
  assert.equal(R.canReply(null), false);
});

test('replyTarget: the quote only travels with its own conversation', () => {
  const st = { convId: 'c1', quote: { id: 'm1' } };
  assert.equal(R.replyTarget(st, 'c1'), 'm1');
  assert.equal(R.replyTarget(st, 'c2'), undefined);
  assert.equal(R.replyTarget(null, 'c1'), undefined);
});

test('quoteOf + quoteWho: stored writer name wins, else You / the assistant', () => {
  const q = R.quoteOf({ id: 'm', role: 'user', content: 'ciao', sender: { name: 'Cleo' } }, '');
  assert.deepEqual(q, { id: 'm', role: 'user', name: 'Cleo', excerpt: 'ciao' });
  assert.equal(R.quoteWho({ role: 'user', name: '' }, names), 'You');
  assert.equal(R.quoteWho({ role: 'assistant', name: '' }, names), 'ERI');
});

test('swipeStep: arms past the threshold on a clear rightward drag, a scroll or a left drag never does', () => {
  let s = { locked: null, armed: false };
  assert.equal(R.swipeStep(s, 4, 3).locked, null);
  const h = R.swipeStep(s, 30, 2);
  assert.equal(h.locked, 'h'); assert.equal(h.armed, false); assert.ok(h.offset > 0);
  const armed = R.swipeStep({ ...h }, R.SWIPE_ARM + 5, 4);
  assert.equal(armed.armed, true); assert.ok(armed.offset <= R.SWIPE_MAX);
  assert.equal(R.swipeStep(s, 20, 40).locked, 'v');
  assert.equal(R.swipeStep(s, -40, 2).locked, 'v');
  assert.equal(R.swipeStep({ locked: 'v', armed: false }, 100, 0).armed, false);
  assert.equal(R.swipeStep({ locked: 'h', armed: false }, 500, 0).offset, R.SWIPE_MAX);
});

test('quoteBlockHtml: a tappable block with an id, static for a WhatsApp quote, escaped', () => {
  const o = { escHtml, t, ...names };
  const h = R.quoteBlockHtml({ id: 'm1', role: 'assistant', name: '', excerpt: '<b>x</b>' }, o);
  assert.match(h, /data-quote-id="m1"/); assert.match(h, /&lt;b&gt;x/); assert.doesNotMatch(h, /<b>/);
  const w = R.quoteBlockHtml({ role: 'user', name: '', excerpt: 'dinner', external: true }, o);
  assert.match(w, /chat-quote--static/); assert.doesNotMatch(w, /data-quote-id/);
  assert.equal(R.quoteBlockHtml(null, o), '');
});

test('chipHtml: names who, has a labelled cancel, the WhatsApp note only there', () => {
  const o = { escHtml, t, ...names };
  const q = { id: 'm', role: 'assistant', name: '', excerpt: 'Paris and Rome.' };
  const c = R.chipHtml(q, o);
  assert.match(c, /data-act="reply-cancel"/); assert.match(c, /aria-label/); assert.doesNotMatch(c, /wa_note/);
  assert.match(R.chipHtml(q, { ...o, whatsapp: true }), /wa_note/);
  assert.equal(R.chipHtml(null, o), '');
  assert.equal(R.isWhatsApp({ category: 'whatsapp' }), true);
  assert.equal(R.isWhatsApp({ category: 'chat' }), false);
});
