// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client: «Move to». The picker lists what the provider reports for ONE mailbox and sends the existing `move` /
// `label_add` operation with the chosen target. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { destinations, hasLabels, moveHtml, createMover } from '../js/mail-app/move-ui.js';
import { bulkOps, applyLocal } from '../js/mail-app/model.js';
import { WRITE_ACTIONS } from '../js/mail-app/keys.js';
import { bulkHtml } from '../js/mail-app/list.js';
import { createSource } from '../js/mail-app/source.js';
import { createClient } from '../js/mail/client.js';

const C = [
  { id: 'STARRED', name: 'Starred', role: 'starred', kind: 'label' }, { id: 'Z', name: 'Zed', role: 'none', kind: 'folder' },
  { id: 'TRASH', name: 'Trash', role: 'trash', kind: 'folder' }, { id: 'INBOX', name: 'Inbox', role: 'inbox', kind: 'folder' },
  { id: 'A', name: 'Alpha <b>', role: 'none', kind: 'label' }, { id: 'D', name: 'Drafts', role: 'drafts', kind: 'folder' }, { id: '', name: 'bad' }, null,
];
const tick = () => new Promise(r => setTimeout(r, 0));

function fake() {
  const host = { html: '', removed: false, listeners: {}, set innerHTML(v) { this.html = v; }, get innerHTML() { return this.html; },
    addEventListener(t, fn) { this.listeners[t] = fn; }, remove() { this.removed = true; }, querySelector: () => ({ focus() {} }),
    click(el) { this.listeners.click({ target: { closest: () => el, ...el } }); } };
  const kids = [];
  return { host, kids, doc: { activeElement: null, createElement: () => host }, root: { appendChild: n => kids.push(n) } };
}

test('destinations: places only, system ones first in a fixed order, then by name; labels are noticed', () => {
  assert.deepEqual(destinations(C).map(c => c.id), ['INBOX', 'TRASH', 'A', 'Z']);
  assert.equal(hasLabels(C), true); assert.equal(hasLabels([{ id: 'x', kind: 'folder' }]), false); assert.deepEqual(destinations(null), []);
});

test('the picker escapes names, uses the words of the system folders, offers «label only» on labels, in en and it', () => {
  const h = makeH();
  const html = moveHtml(h, { phase: 'pick', n: 2, items: destinations(C), labels: true });
  assert.ok(html.includes('Move 2 to...') && html.includes('Alpha &lt;b&gt;') && !html.includes('Alpha <b>') && html.includes('<span>Inbox</span>'));
  assert.equal((html.match(/data-mv="label"/g) || []).length, 1);
  assert.ok(!moveHtml(h, { phase: 'pick', n: 1, items: destinations(C), labels: false }).includes('data-mv="label"'));
  assert.ok(moveHtml(makeH('it'), { phase: 'pick', n: 1, items: [], labels: false }).includes('non ha cartelle'));
  assert.ok(moveHtml(h, { phase: 'error', error: 'one_mailbox', items: [] }).includes('one mailbox at a time'));
  assert.ok(moveHtml(h, { phase: 'loading', items: [] }).includes('Loading'));
});

test('the operation: move and label_add carry the target, one group per mailbox, and a moved row leaves the list', () => {
  const rows = [{ key: 'a/1', mailbox: 'a', id: '1', unread: true }, { key: 'a/2', mailbox: 'a', id: '2' }];
  assert.deepEqual(bulkOps('move', rows, 'F1'), [{ mailbox: 'a', ops: [{ op: 'move', message_ids: ['1', '2'], target: 'F1' }] }]);
  assert.deepEqual(bulkOps('label', rows, 'L1'), [{ mailbox: 'a', ops: [{ op: 'label_add', message_ids: ['1', '2'], target: 'L1' }] }]);
  assert.deepEqual(bulkOps('archive', rows), [{ mailbox: 'a', ops: [{ op: 'archive', message_ids: ['1', '2'] }] }].map(g => ({ ...g, ops: g.ops.map(o => ({ op: o.op, message_ids: o.message_ids })) })));
  assert.deepEqual(applyLocal(rows, 'move', ['a/1']).map(r => r.key), ['a/2']);
  assert.equal(applyLocal(rows, 'label', ['a/1']).length, 2);
  assert.ok(WRITE_ACTIONS.includes('move'));
  assert.ok(bulkHtml(makeH(), 2, '', {}).includes('data-bulk="move"'));
});

test('open: one mailbox loads its folders once and applies the choice; several mailboxes say so; a failure is said', async () => {
  const f = fake(), asked = [], applied = [];
  const source = { folders: async m => { asked.push(m); return C; } };
  const mv = createMover({ doc: f.doc, root: f.root, source, h: makeH(), toast() {}, apply: (k, rows, o) => applied.push([k, rows.map(r => r.id), o]) });
  const rows = [{ mailbox: 'a', id: '1' }];
  assert.equal(await mv.open(rows), true); assert.equal(mv.state.phase, 'pick'); assert.deepEqual(asked, ['a']);
  f.host.click({ dataset: { mv: 'move', id: 'Z' } });
  assert.deepEqual(applied, [['move', ['1'], { target: 'Z' }]]); assert.equal(f.host.removed, true);
  await mv.open(rows); assert.deepEqual(asked, ['a'], 'folders are asked once per mailbox');
  f.host.click({ dataset: { mv: 'label', id: 'A' } }); assert.equal(applied.at(-1)[0], 'label');
  await mv.open([{ mailbox: 'a', id: '1' }, { mailbox: 'b', id: '2' }]); assert.equal(mv.state.error, 'one_mailbox');
  mv.close();
  const bad = createMover({ doc: f.doc, root: f.root, source: { folders: async () => { throw new Error('x'); } }, h: makeH(), toast() {}, apply() {} });
  await bad.open(rows); assert.equal(bad.state.phase, 'error');
  assert.equal(await createMover({ doc: f.doc, root: f.root, source: {}, h: makeH(), apply() {} }).open(rows), false);
  assert.equal(await mv.open([]), false);
});

test('the source: folders are one GET of the mailbox, trimmed to id, name, role and kind; the demo answers too', async () => {
  const seen = [];
  const client = createClient({ transport: async path => { seen.push(path); return { containers: [{ id: 'X', name: 'Ex', role: 'inbox', unread: 4, total: 9, secret: 'no' }] }; } });
  const src = createSource({ demo: false, client });
  assert.deepEqual(await src.folders('m1'), [{ id: 'X', name: 'Ex', role: 'inbox', kind: 'folder' }]);
  assert.deepEqual(seen, ['/v1/mail/mailboxes/m1/folders']);
  assert.ok((await createSource({ demo: true }).folders('demo-gmail')).length >= 3);
});
