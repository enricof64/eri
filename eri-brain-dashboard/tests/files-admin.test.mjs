// SPDX-License-Identifier: MPL-2.0
// ERI Files "Admin" section: the pure model, and the section on a stub page.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as A from '../js/files/admin-model.js';
import * as M from '../js/files/model.js';
import { installDomStub } from './_instance-dom.mjs';
installDomStub();
const toastEl = { classList: { add() {}, remove() {} }, textContent: '' };
globalThis.document.getElementById = id => (id === 'toast' ? toastEl : null);
test.after(() => clearTimeout(toastEl._t));

const VIEW = A.readSettings({
  stored: { max_days: 30 },
  environment: { default_days: 7, max_days: 90, max_mb: 500, max_active: 20, quota_mb: 2000, scan: false, over_limit: 'allow_unscanned', scan_max_mb: 100 },
  effective: { default_days: 7, max_days: 30, max_mb: 500, max_active: 20, quota_mb: 2000, scan: false, over_limit: 'allow_unscanned', scan_max_mb: 100 },
  ceilings: { max_days: 90, max_mb: 100000000, max_active: 1000000, scan_max_mb: 100 },
});

test('the section is only for the administrator, and comes last', () => {
  assert.deepEqual(M.sectionsFor(false), M.SECTIONS);
  assert.equal(M.sectionsFor(false, false, false, false, true).at(-1), 'admin');
  assert.deepEqual(M.sectionsFor(true, true, true, true, true).slice(-3), ['tidy', 'server', 'admin']);
  assert.ok(!M.sectionsFor(true, true, true, true, false).includes('admin'));
});

test('routes go through the authenticated prefix and encode what they carry', () => {
  assert.equal(A.STATS_URL, '/files-api/v1/files/stats');
  assert.equal(A.LINK_SETTINGS_URL, '/files-api/v1/share-links/settings');
  assert.equal(A.anomaliesUrl('no va'), '/files-api/v1/files/no%20va/anomalies');
  assert.equal(A.acceptUrl('nova', 4), '/files-api/v1/files/nova/anomalies/4/accept');
  assert.equal(A.reprocessUrl('nova', 'u 1'), '/files-api/v1/files/nova/docs/u%201/reprocess');
});

test('stats and anomalies are read defensively', () => {
  const s = A.readStats({ stats: { spaces: 2, items: 10, odd: 'x' }, jobs: [['ocr', 'pending', 3], ['bad'], 'x'] });
  assert.deepEqual(s.counters.map(c => c.key), ['items', 'spaces']);
  assert.deepEqual(s.jobs, [{ stage: 'ocr', state: 'pending', count: 3 }]);
  assert.deepEqual(A.readStats(null), { counters: [], jobs: [] });
  const a = A.readAnomalies({ anomalies: [{ id: 1, kind: 'external_change', path: 'a.txt', detail: 'd', ts: 100 }, { id: 2, kind: 'x', path: 'b', ts: 200 }, { kind: 'x' }] });
  assert.deepEqual(a.map(x => x.id), [2, 1]);
  assert.equal(A.stamp(1_800_000_000), '2027-01-15 08:00');
  assert.equal(A.stamp(1_800_000_000_000), '2027-01-15 08:00', 'milliseconds are understood too');
  assert.equal(A.stamp(0), '');
});

test('the patch holds only what changed; the scan can only be switched on; an untouched field is not sent', () => {
  assert.deepEqual(A.buildPatch({ default_days: '7', max_days: '30', max_mb: '500', scan: false, over_limit: 'allow_unscanned' }, VIEW), {});
  assert.deepEqual(A.buildPatch({ default_days: '14', max_mb: '', scan: true, over_limit: 'block' }, VIEW), { default_days: 14, scan: true, over_limit: 'block' });
  assert.deepEqual(A.buildPatch({ scan: false }, A.readSettings({ effective: { scan: true } })), {}, 'unticking never sends scan:false');
});

test('a patch is checked against the server ceilings before it is sent', () => {
  assert.equal(A.problem({ max_days: 91 }, VIEW).code, 'range');
  assert.equal(A.problem({ max_days: 0 }, VIEW).code, 'range');
  assert.equal(A.problem({ max_active: 1.5 }, VIEW).code, 'whole');
  assert.equal(A.problem({ default_days: 40 }, VIEW).code, 'order', 'the default must fit in the longest life (30 now)');
  assert.equal(A.problem({ default_days: 20 }, VIEW), null);
  assert.equal(A.problem({ max_days: 3 }, VIEW).code, 'order', 'a shorter ceiling than the default (7)');
  assert.equal(A.problem({ scan_max_mb: 0 }, VIEW).field, 'scan_max_mb');
  assert.equal(A.hasStored(VIEW, 'max_days'), true);
  assert.equal(A.hasStored(VIEW, 'max_mb'), false);
});

test('errors map to a message key, never to the server text', () => {
  assert.equal(A.errorKey(0), 'tab.files.ad_err_network');
  assert.equal(A.errorKey(403), 'tab.files.ad_err_forbidden');
  assert.equal(A.errorKey(404), 'tab.files.ad_err_not_found');
  assert.equal(A.errorKey(400), 'tab.files.ad_err_bad');
  assert.equal(A.errorKey(500), 'tab.files.ad_err_unknown');
});

function stubHost() {
  const els = {};
  const el = () => ({ html: '', hidden: false, textContent: '', set innerHTML(v) { this.html = v; }, get innerHTML() { return this.html; } });
  return { handlers: {}, set innerHTML(_v) {}, querySelector(sel) { return (els[sel.replace(/^#/, '')] ||= el()); }, querySelectorAll: () => [], addEventListener(type, fn) { this.handlers[type] = fn; }, els };
}
const tick = () => new Promise(r => setTimeout(r, 5));

test('the section draws escaped anomalies, accepts one, and says "off" when public links are off', async () => {
  const { mountAdmin } = await import('../js/files/admin.js');
  const calls = [];
  globalThis.fetch = async (u, opts = {}) => {
    const url = String(u);
    calls.push([url, opts.method || 'GET']);
    if (url === A.STATS_URL) return { ok: true, status: 200, json: async () => ({ stats: { spaces: 1, review: 2 }, jobs: [] }) };
    if (url.endsWith('/anomalies')) return { ok: true, status: 200, json: async () => ({ anomalies: [{ id: 9, kind: 'external_change', path: 'Taxes <b>x</b>.pdf', detail: '', ts: 1_800_000_000 }] }) };
    if (url === A.LINK_SETTINGS_URL) return { ok: false, status: 404, json: async () => null };
    if (url.endsWith('/accept')) return { ok: true, status: 204, json: async () => null };
    return { ok: false, status: 404, json: async () => null };
  };
  const h = stubHost();
  const m = mountAdmin(h, { name: 'nova', writable: true });
  await tick(); await tick();
  assert.ok(h.els['ef-ad-an'].html.includes('Taxes &lt;b&gt;x&lt;/b&gt;.pdf'));
  assert.ok(!h.els['ef-ad-an'].html.includes('<b>x'));
  assert.ok(h.els['ef-ad-an'].html.includes('data-accept="9"'));
  assert.ok(h.els['ef-ad-ls'].html.includes('ad_links_off') || h.els['ef-ad-ls'].html.includes('ef-empty'));
  await h.handlers.click({ target: { closest: sel => (sel === 'button[data-accept]' ? { dataset: { accept: '9' }, disabled: false } : null) } });
  await tick();
  assert.ok(calls.some(c => c[0] === '/files-api/v1/files/nova/anomalies/9/accept' && c[1] === 'POST'));
  m.destroy();
});

test('a reader sees the anomalies but no accept button', async () => {
  const { mountAdmin } = await import('../js/files/admin.js');
  globalThis.fetch = async u => {
    const url = String(u);
    if (url.endsWith('/anomalies')) return { ok: true, status: 200, json: async () => ({ anomalies: [{ id: 1, kind: 'x', path: 'a', ts: 1 }] }) };
    return { ok: true, status: 200, json: async () => ({}) };
  };
  const h = stubHost();
  const m = mountAdmin(h, { name: 'nova', writable: false });
  await tick(); await tick();
  assert.ok(!h.els['ef-ad-an'].html.includes('data-accept'));
  m.destroy();
});
