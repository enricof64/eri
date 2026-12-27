// SPDX-License-Identifier: MPL-2.0
// "Export all contacts": the file names, the buttons and the click that turns the answer into a download. Invented people.
import test from 'node:test';
import assert from 'node:assert/strict';
import { fileName, exportHtml, exportPath, mountTools } from '../js/people/tools.js';

const T = (k, v) => (v ? `${k}:${JSON.stringify(v)}` : k);

function fakeHost() {
  const listeners = {};
  return { hidden: true, innerHTML: '', addEventListener: (n, f) => { listeners[n] = f; }, removeEventListener: (n) => { delete listeners[n]; },
    click: (kind) => listeners.click({ target: { closest: (sel) => (kind === 'import' ? (sel === '[data-tool-import]' ? {} : null) : (sel === '[data-tool-export]' ? { dataset: { toolExport: kind }, disabled: false } : null)) } }) };
}

test('the file name keeps only safe characters and a real day', () => {
  assert.equal(fileName('nova', '2026-12-27', 'vcf'), 'contacts-nova-2026-12-27.vcf');
  assert.equal(fileName('../nova/x', '2026-12-27', 'csv'), 'contacts-novax-2026-12-27.csv');
  assert.equal(fileName('', 'tomorrow', 'vcf'), 'contacts-me-export.vcf');
});

test('the path names the person and the page has both buttons', () => {
  assert.equal(exportPath('nova'), '/v1/crm/export?user_id=nova');
  assert.equal(exportPath(''), '/v1/crm/export');
  const html = exportHtml(T);
  assert.match(html, /data-tool-export="vcf"/);
  assert.match(html, /data-tool-export="csv"/);
  assert.match(html, /tab\.crm\.export_all/);
});

test('a click asks the route once and saves the right text under the right name', async () => {
  const host = fakeHost();
  const saved = []; const toasts = []; const calls = [];
  mountTools(host, { t: T, user: () => 'nova', toast: (m) => toasts.push(m), save: (...a) => saved.push(a),
    call: async (path) => { calls.push(path); return { count: 2, generated_on: '2026-12-27', vcf: 'BEGIN:VCARD\r\nEND:VCARD\r\n', csv: 'name\r\n' }; } });
  assert.equal(host.hidden, false);
  await host.click('vcf');
  await host.click('csv');
  assert.deepEqual(calls, ['/v1/crm/export?user_id=nova', '/v1/crm/export?user_id=nova']);
  assert.equal(saved[0][0], 'contacts-nova-2026-12-27.vcf');
  assert.match(saved[0][1], /^text\/vcard/);
  assert.match(saved[0][2], /^BEGIN:VCARD/);
  assert.equal(saved[1][0], 'contacts-nova-2026-12-27.csv');
  assert.equal(saved[1][2], 'name\r\n');
  assert.match(toasts[0], /export_done/);
});

test('a refusal or an empty answer is said, never saved', async () => {
  const host = fakeHost();
  const saved = []; const toasts = [];
  mountTools(host, { t: T, user: () => 'nova', toast: (m) => toasts.push(m), save: (...a) => saved.push(a), err: (e) => e.message,
    call: async () => { throw new Error('contacts.pim_required'); } });
  await host.click('vcf');
  assert.equal(saved.length, 0);
  assert.match(toasts[0], /export_failed/);
  const h2 = fakeHost();
  mountTools(h2, { t: T, user: () => 'nova', toast: (m) => toasts.push(m), save: (...a) => saved.push(a), call: async () => ({ count: 0, vcf: '' }) });
  await h2.click('vcf');
  assert.equal(saved.length, 0);
});

test('the Import vCard button opens the dialog and nothing is asked of the server yet', async () => {
  const host = fakeHost();
  let opened = 0; const calls = [];
  const bk = { querySelector: () => ({ innerHTML: '', textContent: '', disabled: true }), addEventListener() {}, remove() {} };
  mountTools(host, { t: T, user: () => 'nova', toast() {}, call: async (p) => { calls.push(p); return {}; }, modal: () => { opened += 1; return bk; } });
  assert.match(exportHtml(T), /data-tool-import/);
  const listeners = host;
  await listeners.click('import');
  assert.equal(opened, 1);
  assert.equal(calls.length, 0, 'opening the dialog asks nothing of the server');
});
