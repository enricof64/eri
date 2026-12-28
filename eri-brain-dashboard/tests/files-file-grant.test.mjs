// SPDX-License-Identifier: MPL-2.0
// A grant on a single file in ERI Files: read or write only, never admin; a shared file is downloaded, not opened as a folder.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as L from '../js/files/sharing-model.js';
import { installDomStub } from './_instance-dom.mjs';
installDomStub();
const toastEl = { classList: { add() {}, remove() {} }, textContent: '' };
globalThis.document.getElementById = id => (id === 'toast' ? toastEl : null);
test.after(() => clearTimeout(toastEl._t));

test('a single file takes read or write, never admin; a folder may take admin', () => {
  assert.deepEqual(L.rolesFor('file'), ['read', 'write']);
  assert.equal(L.checkShare('luna', 'admin', 'file').error, 'role');
  assert.deepEqual(L.checkShare('luna', 'write', 'file'), { member: 'luna', role: 'write' });
  assert.deepEqual(L.checkShare('luna', 'admin', 'folder'), { member: 'luna', role: 'admin' });
});

test('the members and offer routes are the same as for a folder (the item id is the file id)', () => {
  assert.equal(L.membersUrl('nova', 'f1'), '/files-api/v1/files/nova/items/f1/members');
  assert.deepEqual(L.offerBody('luna', 'read', 'f1'), { member: 'luna', role: 'read', item: 'f1' });
});

test('a shared file has a content address, not a folder to open', () => {
  const file = { kind: 'file', space: 'nova', item: 'f 1', name: 'Plan.pdf' };
  assert.equal(L.isFile(file), true);
  assert.equal(L.isFile({ kind: 'folder' }), false);
  assert.equal(L.contentHref(file), '/files-api/v1/files/nova/items/f%201/content');
  const r = L.readShared({ with_me: [{ kind: 'file', space: 'nova', item: 'f1', name: 'Plan.pdf', role: 'read', owner: 'nova' }], by_me: [{ kind: 'file', space: 'nova', item: 'f1', name: 'Plan.pdf', members: [{ member: 'luna', role: 'write' }] }] });
  assert.equal(r.withMe[0].kind, 'file');
  assert.equal(r.byMe[0].kind, 'file');
});

function stubHost() {
  const els = {};
  const el = () => ({ html: '', hidden: false, textContent: '', set innerHTML(v) { this.html = v; }, get innerHTML() { return this.html; } });
  return { handlers: {}, set innerHTML(_v) {}, querySelector(sel) { return (els[sel.replace(/^#/, '')] ||= el()); }, addEventListener(type, fn) { this.handlers[type] = fn; }, els };
}
const tick = () => new Promise(r => setTimeout(r, 5));

test('in "Shared with you" a file gets a download link and a folder gets Open', async () => {
  const { mountSharing } = await import('../js/files/sharing.js');
  globalThis.fetch = async u => {
    const url = String(u);
    if (url === L.SHARED_URL) return { ok: true, status: 200, json: async () => ({ with_me: [
      { kind: 'file', space: 'nova', item: 'f1', name: 'Plan <b>1</b>.pdf', role: 'read', owner: 'nova' },
      { kind: 'folder', space: 'nova', item: 'd1', name: 'Taxes', role: 'write', owner: 'nova' }], by_me: [] }) };
    return { ok: true, status: 200, json: async () => ({}) };
  };
  const h = stubHost();
  const m = mountSharing(h, { spaces: [] });
  await tick(); await tick();
  const html = h.els['ef-sh-with'].html;
  assert.ok(html.includes('href="/files-api/v1/files/nova/items/f1/content"'));
  assert.ok(html.includes('Plan &lt;b&gt;1&lt;/b&gt;.pdf') && !html.includes('<b>1</b>'));
  assert.equal((html.match(/data-act="open"/g) || []).length, 1, 'only the folder has Open');
  m.destroy();
});
