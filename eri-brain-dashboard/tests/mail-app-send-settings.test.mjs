// SPDX-License-Identifier: MPL-2.0
// ERI Mail web client: settings «Signatures and sending». Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { sendPageHtml, blankSend, readSend, editable, createSendSettings } from '../js/mail-app/send-settings-ui.js';
import { settingsPageHtml } from '../js/mail-app/settings.js';
import { createSource } from '../js/mail-app/source.js';
import { createClient } from '../js/mail/client.js';

const A = { id: 'm1', label: 'Home <b>', address: 'ada@mail.example', owner_kind: 'person', kind: 'imap', send: { operator: true, enabled: true, available: true, signature: 'Ada <x>', aliases: ['ada@alias.example'], undo_s: 12 } };
const AGENT = { id: 'a1', label: 'Bot', owner_kind: 'agent', kind: 'imap', send: { operator: true } };
const FILE = { id: 'f1', label: 'Old', owner_kind: 'person', kind: 'file', send: { operator: true } };

test('only a person\'s own mailbox with a send block is editable; the page escapes and fills the form', () => {
  assert.deepEqual(editable([A, AGENT, FILE, { id: 'x', owner_kind: 'person', kind: 'imap' }]).map(a => a.id), ['m1']);
  const h = makeH();
  const html = sendPageHtml(h, [A], blankSend());
  assert.ok(html.includes('Home &lt;b&gt;') && !html.includes('Home <b>') && html.includes('Ada &lt;x&gt;') && html.includes('ada@alias.example') && html.includes('value="12"') && html.includes('data-send-form'));
  assert.ok(html.includes('Nothing is sent from this page'));
  assert.ok(sendPageHtml(h, [AGENT], blankSend()).includes('No mailbox of yours can send yet'));
  assert.ok(sendPageHtml(makeH('it'), [A], blankSend()).includes('Firma'));
  assert.ok(sendPageHtml(h, [A], blankSend(), { hidden: true }).includes('••••••') && !sendPageHtml(h, [A], blankSend(), { hidden: true }).includes('ada@mail.example'));
  assert.ok(settingsPageHtml(h, { section: 'signatures', accounts: [A], prefs: {}, themeChoice: 'auto', send: blankSend() }).includes('data-send-card="m1"'));
});

test('state words: on, blocked, off, and the operator has not released sending (the switch is disabled)', () => {
  const h = makeH();
  const mk = send => sendPageHtml(h, [{ ...A, send }], blankSend());
  assert.ok(mk({ operator: true, enabled: true, available: true }).includes('may prepare messages'));
  assert.ok(mk({ operator: true, enabled: true, available: false }).includes('does not allow it yet'));
  assert.ok(mk({ operator: true, enabled: false, available: false }).includes('is off'));
  const op = mk({ operator: false, enabled: false, available: false });
  assert.ok(op.includes('has not released sending') && /data-f="send_enabled"[^>]*disabled/.test(op));
});

test('readSend: aliases are split, checked, lowercased and de-duplicated; the limits are the server\'s', () => {
  const ok = readSend({ signature: 'a\r\nb', aliases: 'X@Alias.example, x@alias.example;\ny@alias.example', undo_s: '15', send_enabled: true });
  assert.deepEqual(ok, { ok: true, body: { signature: 'a\nb', aliases: ['x@alias.example', 'y@alias.example'], undo_s: 15, send_enabled: true } });
  assert.equal(readSend({ aliases: 'not an address', undo_s: 10 }).error, 'aliases_bad');
  assert.equal(readSend({ aliases: Array.from({ length: 11 }, (_, i) => `a${i}@x.example`).join('\n'), undo_s: 10 }).error, 'aliases_many');
  assert.equal(readSend({ signature: 'x'.repeat(1501), undo_s: 10 }).error, 'signature_long');
  assert.equal(readSend({ undo_s: 4 }).error, 'undo_range');
  assert.equal(readSend({ undo_s: 31 }).error, 'undo_range');
  assert.equal(readSend({ undo_s: 10, send_enabled: 'yes' }).body.send_enabled, false, 'only a real true switches sending on');
});

function form(vals) {
  const els = { signature: { value: vals.signature }, aliases: { value: vals.aliases }, undo_s: { value: vals.undo_s }, send_enabled: { checked: !!vals.send_enabled } };
  return { dataset: { mailbox: 'm1' }, querySelector: s => els[/data-f="(\w+)"/.exec(s)[1]] };
}

test('submit saves through the source, reloads the accounts and says so; a bad form saves nothing', async () => {
  const calls = []; const st = { send: blankSend() }; let paints = 0;
  const c = createSendSettings({ st, source: { saveSend: async (id, b) => { calls.push([id, b]); } }, paint: () => { paints++; }, reloadAccounts: async () => { calls.push('reload'); } });
  await c.submit(form({ signature: 'S', aliases: '', undo_s: '10', send_enabled: true }));
  assert.deepEqual(calls, [['m1', { signature: 'S', aliases: [], undo_s: 10, send_enabled: true }], 'reload']);
  assert.equal(st.send.saved, 'm1'); assert.equal(st.send.busy, '');
  calls.length = 0;
  await c.submit(form({ signature: 'S', aliases: 'nope', undo_s: '10' }));
  assert.deepEqual(calls, []); assert.equal(st.send.error, 'aliases_bad');
  const bad = createSendSettings({ st, source: { saveSend: async () => { throw Object.assign(new Error('x'), { code: 'mail.file_readonly' }); } }, paint: () => {}, reloadAccounts: async () => {} });
  await bad.submit(form({ signature: '', aliases: '', undo_s: '10' }));
  assert.equal(st.send.error, 'file_readonly');
  assert.ok(sendPageHtml(makeH(), [A], st.send).includes('read only'));
});

test('the source: the account carries `send`, and saving is one PATCH of the mailbox', async () => {
  const seen = [];
  const client = createClient({ transport: async (path, o) => { seen.push([path, o && o.method, o && o.body]); return { mailboxes: [{ id: 'm1', address: 'a@x.example', send: { enabled: true } }] }; } });
  const src = createSource({ demo: false, client });
  assert.deepEqual((await src.accounts())[0].send, { enabled: true });
  await src.saveSend('m1', { signature: 's' });
  assert.deepEqual(seen.at(-1), ['/v1/mail/mailboxes/m1', 'PATCH', { signature: 's' }]);
  const demo = createSource({ demo: true });
  const accts = await demo.accounts();
  await demo.saveSend('demo-gmail', { signature: 'New', aliases: [], undo_s: 20, send_enabled: false });
  assert.equal((await demo.accounts()).find(a => a.id === 'demo-gmail').send.signature, 'New');
  assert.ok(accts.some(a => a.send));
});
