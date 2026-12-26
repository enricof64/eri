// SPDX-License-Identifier: MPL-2.0
// The «To tidy» section mounted on a stub page: what it asks, what it draws, and that a tap sends the card's own nonce.
import test from 'node:test';
import assert from 'node:assert/strict';

import { installDomStub } from './_instance-dom.mjs';
installDomStub();
const toastEl = { classList: { add() {}, remove() {} }, textContent: '' };
globalThis.document.getElementById = id => (id === 'toast' ? toastEl : null);
test.after(() => clearTimeout(toastEl._t));

const CARD = { id: 'c1xxxxxxxx', nonce: 'nn1', state: 'open', source: 'inbox', name: 'Gas bill <b>December</b>.pdf', folder: { space: 'houses', uid: 'u-bills', path: ['Elm Street', 'Bills'] }, reason: 'Like the 14 others there.', warning: '', default: 'folder', others: [] };

function host() {
  const h = { html: '', onclick: null, onchange: null, oninput: null, set innerHTML(v) { this.html = v; }, get innerHTML() { return this.html; }, insertAdjacentHTML(_w, v) { this.html += v; }, querySelector: () => null };
  return h;
}
const tick = () => new Promise(r => setTimeout(r, 5));
const click = (h, dataset) => h.onclick({ target: { closest: sel => (sel === 'button' ? { dataset } : null) } });

test('the card is drawn escaped, a yes sends the nonce, and a server refusal is explained without its text', async () => {
  const { mountTidy } = await import('../js/files/filing.js');
  const calls = [];
  globalThis.fetch = async (url, opts = {}) => {
    calls.push([url, opts.method || 'GET', opts.body]);
    if (url.endsWith('/filing/cards')) return { ok: true, status: 200, json: async () => ({ cards: [CARD], counts: { later: 2 } }) };
    if (url.endsWith('/filing/session')) return { ok: true, status: 200, json: async () => ({ waiting: { cards: 3, rules: 0, audit: 0, backlog: 1 }, minutes: 5, session: null }) };
    if (url.endsWith('/approve')) return { ok: false, status: 409, json: async () => ({ error: { code: 'filing.sensitive_shared', message: 'SERVER TEXT' } }) };
    return { ok: false, status: 404, json: async () => null };
  };
  const h = host();
  const m = mountTidy(h);
  await tick(); await tick();
  assert.ok(h.html.includes('Gas bill &lt;b&gt;December&lt;/b&gt;.pdf'), 'the name is content: escaped');
  assert.ok(!h.html.includes('<b>December'), 'no markup from a file name');
  assert.ok(h.html.includes('Elm Street / Bills') && h.html.includes('data-act="approve"') && h.html.includes('data-act="start"'));
  click(h, { act: 'approve' });
  await tick();
  const sent = calls.find(c => c[0].endsWith('/approve'));
  assert.deepEqual(JSON.parse(sent[2]), { nonce: 'nn1' });
  assert.ok(h.html.includes('role="alert"'), 'the warning is drawn after the refusal, and nothing was moved');
  assert.ok(!h.html.includes('SERVER TEXT'));
  m.destroy();
});

test('a session step is answered with its fingerprints and shows the timer', async () => {
  const { mountTidy } = await import('../js/files/filing.js');
  const calls = [];
  const step = { session: 'sess1', id: 'g:abc', kind: 'group', seconds_left: 125, folder: ['Bills'], items: [{ id: 'a', name: 'Gas A.pdf', fp: 'f1' }, { id: 'b', name: 'Gas B.pdf', fp: 'f2' }] };
  globalThis.fetch = async (url, opts = {}) => {
    calls.push([url, opts.method || 'GET', opts.body]);
    if (url.endsWith('/filing/cards')) return { ok: true, status: 200, json: async () => ({ cards: [], counts: {} }) };
    if (url.endsWith('/filing/session')) return { ok: true, status: 200, json: async () => ({ waiting: { cards: 2 }, minutes: 5, session: null }) };
    if (url.endsWith('/session/start')) return { ok: true, status: 200, json: async () => ({ session: step }) };
    if (url.endsWith('/answer')) return { ok: true, status: 200, json: async () => ({ done: 2, refused: 0, detail: '', session: { session: 'sess1', closed: true, message: 'All tidy, for now.', left: 0 } }) };
    return { ok: false, status: 404, json: async () => null };
  };
  const h = host();
  const m = mountTidy(h);
  await tick(); await tick();
  click(h, { act: 'start' });
  await tick();
  assert.ok(h.html.includes('02:05') && h.html.includes('Gas A.pdf') && h.html.includes('Gas B.pdf'));
  click(h, { act: 'step-yes' });
  await tick();
  const sent = calls.find(c => c[0].endsWith('/session/sess1/answer'));
  assert.deepEqual(JSON.parse(sent[2]), { step: 'g:abc', action: 'yes', items: [{ id: 'a', fp: 'f1' }, { id: 'b', fp: 'f2' }] });
  assert.ok(h.html.includes('All tidy, for now.'));
  m.destroy();
});
