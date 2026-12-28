// SPDX-License-Identifier: MPL-2.0
// Public links in ERI Files: a link on hold (somebody reported it) can be released, and the access report can be read.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as L from '../js/files/share-model.js';
import { installDomStub } from './_instance-dom.mjs';
installDomStub();
const toastEl = { classList: { add() {}, remove() {} }, textContent: '' };
globalThis.document.getElementById = id => (id === 'toast' ? toastEl : null);
test.after(() => clearTimeout(toastEl._t));

const NOW = 1_800_000_000;
const link = (over = {}) => ({ id: 'abc_DEF-123', producer: 'files', title: 'Tax <i>papers</i>', state: 'active', created: NOW - 100, expires: NOW + 5 * L.DAY, held: false, ...over });

test('only an active link can be on hold', () => {
  assert.equal(L.isHeld(link({ held: true }), NOW), true);
  assert.equal(L.isHeld(link({ held: false }), NOW), false);
  assert.equal(L.isHeld(link({ held: true, state: 'revoked' }), NOW), false);
  assert.equal(L.isHeld(link({ held: true, expires: NOW - 1 }), NOW), false);
  assert.equal(L.isHeld({}, NOW), false);
});

test('the routes go through the authenticated prefix', () => {
  assert.equal(L.reportUrl('abc_DEF-123'), '/files-api/v1/share-links/abc_DEF-123/report');
  assert.equal(L.releaseUrl('a b'), '/files-api/v1/share-links/a%20b/release');
});

test('the report is read defensively and newest first', () => {
  const r = L.readReport({ available: true, first_access: NOW - 50, last_access: NOW - 5, downloads: 3, zip_downloads: 1, failed_attempts: 2, held: true, reported_at: NOW - 4,
    events: [{ ts: NOW - 40, kind: 'view', entry: null, client: '203.0.113' }, { ts: NOW - 5, kind: 'download', entry: 2, client: '203.0.113' }, { kind: 'x' }, null],
    audit: [{ ts: NOW - 100, actor: 'nova', op: 'create', detail: 'producer=files' }, { ts: NOW - 4, actor: 'gateway', op: 'reported', detail: '' }] });
  assert.equal(r.available, true);
  assert.deepEqual(r.events.map(e => e.kind), ['download', 'view']);
  assert.equal(r.events[0].entry, 2);
  assert.equal(r.events[1].entry, null);
  assert.deepEqual(r.audit.map(a => a.op), ['reported', 'create']);
  assert.equal(r.reportedAt, NOW - 4);
  const none = L.readReport(null);
  assert.equal(none.available, false);
  assert.deepEqual(none.events, []);
  assert.equal(L.stampOf(NOW), '2027-01-15 08:00');
  assert.equal(L.stampOf(0), '');
});

function stubHost() {
  const els = {};
  const el = () => ({ html: '', hidden: false, textContent: '', onclick: null, oncancel: null, set innerHTML(v) { this.html = v; }, get innerHTML() { return this.html; }, showModal() {}, close() {}, querySelector: () => ({ focus() {} }) });
  return { handlers: {}, set innerHTML(_v) {}, querySelector(sel) { return (els[sel.replace(/^#/, '')] ||= el()); }, addEventListener(type, fn) { this.handlers[type] = fn; }, els };
}
const tick = () => new Promise(r => setTimeout(r, 5));

test('a held link shows its state and a release; releasing asks first and posts to the release route', async () => {
  const { mountLinks } = await import('../js/files/share.js');
  const calls = [];
  globalThis.fetch = async (u, opts = {}) => {
    const url = String(u);
    calls.push([url, opts.method || 'GET']);
    if (url === '/files-api/v1/share-links') return { ok: true, status: 200, json: async () => ({ shares: [link({ held: true, reported_at: Math.floor(Date.now() / 1000) - 60, expires: Math.floor(Date.now() / 1000) + 3 * L.DAY, created: Math.floor(Date.now() / 1000) - 99 })] }) };
    if (url === '/files-api/v1/share-links/config') return { ok: true, status: 200, json: async () => ({}) };
    if (url.endsWith('/release')) return { ok: true, status: 200, json: async () => ({ held: false }) };
    return { ok: false, status: 404, json: async () => null };
  };
  const h = stubHost();
  const m = mountLinks(h);
  await tick(); await tick();
  const html = h.els['ef-ln-list'].html;
  assert.ok(html.includes('data-act="release"') && html.includes('data-act="report"'));
  assert.ok(html.includes('Tax &lt;i&gt;papers&lt;/i&gt;') && !html.includes('<i>papers'));
  const clickAct = act => h.handlers.click({ target: { id: '', closest: sel => (sel === '#ef-ln-list [data-act]' ? { dataset: { act, id: 'abc_DEF-123' } } : null) } });
  clickAct('release');
  const dlg = h.els['ef-ln-dlg'];
  assert.ok(dlg.html.includes('data-ok'), 'it asks first');
  assert.ok(!calls.some(c => c[0].endsWith('/release')), 'nothing is sent before the yes');
  dlg.onclick({ target: { closest: sel => (sel === '[data-ok]' ? {} : null) } });
  await tick();
  assert.ok(calls.some(c => c[0] === '/files-api/v1/share-links/abc_DEF-123/release' && c[1] === 'POST'));
  m.destroy();
});

test('a link that is not held has no release button, but still has its report', async () => {
  const { mountLinks } = await import('../js/files/share.js');
  globalThis.fetch = async u => {
    const url = String(u);
    if (url === '/files-api/v1/share-links') return { ok: true, status: 200, json: async () => ({ shares: [link({ expires: Math.floor(Date.now() / 1000) + 3 * L.DAY, created: Math.floor(Date.now() / 1000) - 9 })] }) };
    return { ok: true, status: 200, json: async () => ({}) };
  };
  const h = stubHost();
  const m = mountLinks(h);
  await tick(); await tick();
  assert.ok(!h.els['ef-ln-list'].html.includes('data-act="release"'));
  assert.ok(h.els['ef-ln-list'].html.includes('data-act="report"'));
  m.destroy();
});
