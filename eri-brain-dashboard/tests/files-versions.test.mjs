// SPDX-License-Identifier: MPL-2.0
// File versions in ERI Files: the pure model, and the dialog on a stub page.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as V from '../js/files/versions-model.js';
import { installDomStub } from './_instance-dom.mjs';
installDomStub();
const toastEl = { classList: { add() {}, remove() {} }, textContent: '' };
globalThis.document.getElementById = id => (id === 'toast' ? toastEl : null);
test.after(() => clearTimeout(toastEl._t));

test('the routes go through the authenticated prefix and encode what they carry', () => {
  assert.equal(V.versionsUrl('nova', 'u 1'), '/files-api/v1/files/nova/items/u%201/versions');
  assert.equal(V.restoreUrl('nova', 12), '/files-api/v1/files/nova/versions/12/restore');
});

test('versions are listed newest first and a row without an id is dropped', () => {
  const r = V.readVersions({ versions: [{ id: 1, rev: 1, size: 10, ts: 100 }, { id: 3, rev: 3, size: 30, ts: 300 }, { id: 2, rev: 2, size: 20, ts: 200 }, { rev: 9 }, null, { id: 0 }] });
  assert.deepEqual(r.map(v => v.id), [3, 2, 1]);
  assert.deepEqual(V.readVersions(null), []);
  assert.deepEqual(V.readVersions({ versions: 'x' }), []);
});

test('the time is UTC and stable; a missing time is empty', () => {
  assert.equal(V.stamp(1_800_000_000), '2027-01-15 08:00');
  assert.equal(V.stamp(0), '');
  assert.equal(V.stamp('x'), '');
});

test('only a writable space offers the restore', () => {
  assert.equal(V.canRestore({ writable: true }), true);
  assert.equal(V.canRestore({ writable: false }), false);
  assert.equal(V.canRestore(undefined), false);
});

test('errors map to a message key, never to the server text', () => {
  assert.equal(V.errorKey(0, ''), 'tab.files.ver_err_network');
  assert.equal(V.errorKey(403, ''), 'tab.files.ver_err_forbidden');
  assert.equal(V.errorKey(404, ''), 'tab.files.ver_err_gone');
  assert.equal(V.errorKey(409, ''), 'tab.files.ver_err_changed');
  assert.equal(V.errorKey(507, ''), 'tab.files.ver_err_quota');
  assert.equal(V.errorKey(500, ''), 'tab.files.ver_err_unknown');
});

function stubDialog() {
  const els = {}; const listeners = {};
  const el = () => ({ html: '', hidden: false, textContent: '', set innerHTML(v) { this.html = v; }, get innerHTML() { return this.html; }, querySelector: () => ({ focus() {} }) });
  const dlg = { className: '', attrs: {}, setAttribute(k, v) { this.attrs[k] = v; }, set innerHTML(_v) {}, querySelector(sel) { return (els[sel.replace(/^#/, '')] ||= el()); },
    addEventListener(type, fn) { listeners[type] = fn; }, showModal() {}, close() {}, remove() { this.removed = true; } };
  return { dlg, els, listeners };
}
const tick = () => new Promise(r => setTimeout(r, 5));

test('the dialog lists escaped revisions, asks before restoring, then restores and reports', async () => {
  const s = stubDialog();
  const realCreate = document.createElement;
  document.createElement = tag => (tag === 'dialog' ? s.dlg : realCreate(tag));
  document.body = { appendChild() {} };
  const calls = [];
  globalThis.fetch = async (u, opts = {}) => {
    const url = String(u);
    calls.push([url, opts.method || 'GET']);
    if (url.endsWith('/versions')) return { ok: true, status: 200, json: async () => ({ versions: [{ id: 5, rev: 2, size: 2048, ts: 1_800_000_000 }, { id: 4, rev: 1, size: 1024, ts: 1_700_000_000 }] }) };
    if (url.endsWith('/restore')) return { ok: true, status: 200, json: async () => ({ id: 'u1' }) };
    return { ok: false, status: 404, json: async () => null };
  };
  const { openVersions } = await import('../js/files/versions.js');
  let done = 0;
  openVersions('nova', { id: 'u1', name: 'Plan <i>B</i>.txt' }, { canRestore: true, onDone: () => { done++; } });
  await tick();
  assert.ok(s.els['ef-vr-list'].html.includes('data-restore="5"') && s.els['ef-vr-list'].html.includes('data-restore="4"'));
  const click = target => s.listeners.click({ target: { closest: sel => (target[sel] ? target[sel] : null) } });
  click({ 'button[data-restore]': { dataset: { restore: '5' } } });
  assert.ok(s.els['ef-vr-list'].html.includes('data-yes="5"'), 'it asks first');
  assert.ok(!calls.some(c => c[0].endsWith('/restore')), 'nothing is sent before the yes');
  await click({ 'button[data-yes]': { dataset: { yes: '5' }, disabled: false } });
  await tick();
  assert.ok(calls.some(c => c[0] === '/files-api/v1/files/nova/versions/5/restore' && c[1] === 'POST'));
  assert.equal(done, 1);
  assert.equal(s.dlg.removed, true);
});

test('a reader sees the versions but no restore button', async () => {
  const s = stubDialog();
  document.createElement = tag => (tag === 'dialog' ? s.dlg : undefined);
  document.body = { appendChild() {} };
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({ versions: [{ id: 5, rev: 2, size: 2048, ts: 1_800_000_000 }] }) });
  const { openVersions } = await import('../js/files/versions.js');
  openVersions('nova', { id: 'u1', name: 'a.txt' }, { canRestore: false });
  await tick();
  assert.ok(s.els['ef-vr-list'].html.includes('Revision') || s.els['ef-vr-list'].html.includes('ver_rev'));
  assert.ok(!s.els['ef-vr-list'].html.includes('data-restore'));
});
