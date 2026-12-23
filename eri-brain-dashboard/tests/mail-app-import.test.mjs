// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client, «Import from a file»: the state of an import, the resumable chunk loop against a fake server, the section's
// markup in en and it (a missing key throws), the file account's own label, and the controller's steps. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { facts, kindOf, uploadFile, importPageHtml, jobCardHtml, blankState, reportHtml, errMessage, anyLive } from '../js/mail-app/import.js';
import { createImporter } from '../js/mail-app/import-ui.js';
import { settingsNavHtml, settingsPageHtml, accountCardHtml } from '../js/mail-app/settings.js';
import { rowHtml, accountBarHtml } from '../js/mail-app/list.js';
import { createSource } from '../js/mail-app/source.js';
import { SETTINGS, parseRoute } from '../js/mail-app/router.js';
import { ACCOUNTS } from '../js/mail-app/fixtures.js';

const REPORT = { dry_run: true, messages: 12, new: 9, duplicate_in_store: 1, duplicate_in_file: 2, skipped_junk: 3, too_large: 1, unreadable: 1, bytes_new: 5 * 1024 * 1024, labels_distinct: 4, oldest: '2020-01-02', newest: '2026-11-30', stopped: '' };
const job = (over = {}) => ({ id: 'u0123456789abcdef', type: 'mbox', size: 1000, received: 1000, phase: 'uploaded', created: 1, updated: 1, report: null, progress: null, mailbox: null, error: null, confirm_token: null, ...over });
const FILE_BOX = { id: 'file-0123456789', label: 'Old mail', letter: 'O', color: 2, kind: 'file', mode: 'full', owner_kind: 'person', address: '', unread: 0, state: 'ok', write: {}, copy_modes: ['full'] };

test('the stages follow the server phases and only the right buttons are offered', () => {
  assert.equal(facts(job({ phase: 'uploading', received: 400 })).stage, 'upload');
  assert.equal(facts(job({ phase: 'uploading', received: 400 })).pct, 40);
  assert.equal(facts(job()).canCheck, true);
  assert.equal(facts(job({ phase: 'planning' })).canCancel, true);
  const planned = facts(job({ phase: 'planned', report: REPORT, confirm_token: 't.k' }));
  assert.ok(planned.stage === 'confirm' && planned.canConfirm);
  assert.equal(facts(job({ phase: 'planned', report: { ...REPORT, new: 0 }, confirm_token: 't.k' })).canConfirm, false, 'nothing new: nothing to confirm');
  assert.equal(facts(job({ phase: 'planned', report: REPORT, confirm_token: null })).canConfirm, false);
  assert.equal(facts(job({ phase: 'running' })).canCancel, true);
  assert.equal(facts(job({ phase: 'stopped', confirm_token: 'a.b', error: 'import.disk_low' })).canConfirm, true);
  assert.equal(facts(job({ phase: 'done' })).stage, 'done');
  for (const p of ['canceled', 'interrupted', 'plan_failed', 'failed']) assert.equal(facts(job({ phase: p })).stage, 'problem', p);
  assert.ok(anyLive([job({ phase: 'running' })]) && !anyLive([job()]));
});

test('the extension rule says no to .pst before the first byte, with its own answer', () => {
  assert.equal(kindOf('Mail.PST'), 'pst');
  assert.equal(kindOf('x.ost'), 'pst');
  assert.equal(kindOf('a.mbox'), 'mbox');
  assert.equal(kindOf('a.mbx'), 'mbox');
  assert.equal(kindOf('takeout.zip'), 'zip');
  assert.equal(kindOf('one.eml'), 'eml');
  assert.equal(kindOf('notes.docx'), '');
  assert.equal(errMessage({ code: 'import.pst_unsupported' }), 'pst_unsupported');
  assert.equal(errMessage({ status: 0 }), 'network');
  assert.equal(errMessage({ code: 'import.something_new' }), 'generic');
});

// a fake server that keeps bytes by offset, like the real one: a wrong offset is a 409 that says the real one
function fakeApi({ failures = [], hold = null } = {}) {
  const srv = { got: 0, calls: [] };
  srv.chunk = async (id, offset, blob) => {
    srv.calls.push(offset);
    const f = failures.shift();
    if (f) throw f;
    if (offset !== srv.got) throw Object.assign(new Error('offset'), { status: 409, code: 'import.bad_offset', data: { offset: srv.got } });
    srv.got += blob.size;
    if (hold) await hold(srv);
    return { offset: srv.got };
  };
  return srv;
}
const fileOf = n => ({ size: n, slice: (a, b) => ({ size: b - a }) });
const noSleep = () => Promise.resolve();

test('upload: one chunk per call, progress reported, the whole file arrives', async () => {
  const api = fakeApi(), seen = [];
  await uploadFile({ api, file: fileOf(2500), job: { id: 'u1', received: 0 }, chunk: 1000, onProgress: s => seen.push(s), sleep: noSleep });
  assert.deepEqual(api.calls, [0, 1000, 2000]);
  assert.equal(api.got, 2500);
  assert.deepEqual(seen, [1000, 2000, 2500]);
});

test('upload: it resumes from what the server already holds, and a 409 offset is adopted', async () => {
  const api = fakeApi();
  api.got = 1000;
  await uploadFile({ api, file: fileOf(2500), job: { id: 'u1', received: 1000 }, chunk: 1000, sleep: noSleep });
  assert.deepEqual(api.calls, [1000, 2000]);
  const api2 = fakeApi();
  api2.got = 1500;                                                                 // the page thinks 1000: a lost reply
  await uploadFile({ api: api2, file: fileOf(2500), job: { id: 'u1', received: 1000 }, chunk: 1000, sleep: noSleep });
  assert.deepEqual(api2.calls, [1000, 1500]);
  assert.equal(api2.got, 2500);
});

test('upload: a dropped connection is retried, a refusal is not, an abort stops at once', async () => {
  const net = Object.assign(new Error('net'), { status: 0 });
  const api = fakeApi({ failures: [net, net] });
  await uploadFile({ api, file: fileOf(1500), job: { id: 'u1', received: 0 }, chunk: 1000, sleep: noSleep });
  assert.equal(api.got, 1500);
  const refused = fakeApi({ failures: [Object.assign(new Error('big'), { status: 413, code: 'import.too_big' })] });
  await assert.rejects(uploadFile({ api: refused, file: fileOf(1500), job: { id: 'u1', received: 0 }, chunk: 1000, sleep: noSleep }), e => e.code === 'import.too_big');
  const dead = fakeApi({ failures: Array.from({ length: 10 }, () => net) });
  await assert.rejects(uploadFile({ api: dead, file: fileOf(1500), job: { id: 'u1', received: 0 }, chunk: 1000, sleep: noSleep, retries: 2 }), e => e.status === 0);
  const ctl = new AbortController();
  const slow = fakeApi({ hold: async () => ctl.abort() });
  await assert.rejects(uploadFile({ api: slow, file: fileOf(5000), job: { id: 'u1', received: 0 }, chunk: 1000, signal: ctl.signal, sleep: noSleep }), e => e.name === 'AbortError');
  assert.equal(slow.calls.length, 1);
});

test('every stage renders in en and it with no missing key, and the confirm button exists only after the check', () => {
  const phases = [job({ phase: 'uploading', received: 300 }), job(), job({ phase: 'planning', progress: { messages: 40, new: 0 } }), job({ phase: 'planned', report: REPORT, confirm_token: 'a.b' }),
    job({ phase: 'running', progress: { messages: 40, new: 30 } }), job({ phase: 'stopped', report: REPORT, confirm_token: 'a.b', error: 'import.disk_low' }), job({ phase: 'done', report: { ...REPORT, dry_run: false } }),
    job({ phase: 'canceled', report: REPORT }), job({ phase: 'plan_failed', error: 'import.pst_unsupported' }), job({ phase: 'failed', error: 'import.failed' }), job({ phase: 'interrupted', error: 'import.interrupted' })];
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    for (const j of phases) {
      const html = jobCardHtml(h, { ...blankState(), fileBoxes: [FILE_BOX] }, j);
      assert.ok(html.includes('data-import-job'), j.phase);
      assert.equal(html.includes('data-import="start"'), ['planned', 'stopped'].includes(j.phase), `${j.phase}: start only after a check`);
    }
    for (const code of ['pst_unsupported', 'bad_type', 'too_big', 'no_space', 'pending', 'busy', 'server_busy', 'confirm_required', 'not_planned', 'not_uploaded', 'network', 'wrong_file', 'generic']) {
      assert.ok(importPageHtml(h, { ...blankState(), enabled: true, message: code }).includes('role="alert"'), code);
    }
    assert.ok(importPageHtml(h, { ...blankState(), enabled: false }).includes('MAIL_IMPORT_ENABLED'));
    assert.ok(importPageHtml(h, { ...blankState(), enabled: true, limits: { max_bytes: 30 * 1024 ** 3 } }).includes('.pst'));
    assert.ok(importPageHtml(h, { ...blankState(), loading: true }).includes('ma-skeleton'));
    assert.ok(importPageHtml(h, { ...blankState(), enabled: true, error: 'offline' }).includes('ma-msg'));
  }
});

test('the report shows counts only, escapes everything, and the form masks names when hide is on', () => {
  const h = makeH('en');
  const html = reportHtml(h, REPORT);
  assert.ok(html.includes('<b>12</b>') && html.includes('<b>9</b>') && html.includes('<b>3</b>') && html.includes('2020-01-02'));
  const evil = { ...REPORT, oldest: '<img src=x onerror=alert(1)>', newest: '"><script>1</script>' };
  assert.ok(!/<img|<script/.test(reportHtml(h, evil)));
  const st = { ...blankState(), fileBoxes: [{ ...FILE_BOX, label: '<b>x</b>' }], hidden: true };
  const card = jobCardHtml(h, st, job());
  assert.ok(!card.includes('<b>x</b>') && card.includes('••••••'));
  assert.ok(!jobCardHtml(h, { ...st, hidden: false }, job()).includes('<b>x</b>'), 'escaped');
});

test('the settings menu offers Import only when the server has it on (or you are on its page)', () => {
  const h = makeH('en');
  assert.ok(SETTINGS.includes('import') && parseRoute('#/settings/import').id === 'import');
  assert.ok(!settingsNavHtml(h, 'accounts').includes('settings/import'));
  assert.ok(settingsNavHtml(h, 'accounts', true).includes('settings/import'));
  assert.ok(settingsNavHtml(h, 'import').includes('settings/import') && settingsNavHtml(h, 'import').includes('aria-current'));
  const page = settingsPageHtml(h, { section: 'import', accounts: ACCOUNTS, jobs: {}, loading: false, error: '', hidden: false, prefs: {}, themeChoice: 'auto', previews: {}, rules: { accounts: [], rules: [], previews: {} } });
  assert.ok(page.includes('ma-set-body') && page.includes('aria-current'));
});

test('an archive from a file has its own label in the account bar and on every row, and a card that says it is read only', () => {
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    assert.ok(accountBarHtml(h, [FILE_BOX], '').includes('ma-tag-file'));
    const row = rowHtml(h, { key: 'file-0123456789/c1', subject: 'S', count: 1, date: '2026-12-01T10:00:00+00:00', from: { name: 'A', addr: 'a@example.test' }, flags: [], triage: { label: 'unknown' } },
      { account: FILE_BOX, active: false, open: false, selected: false, hidden: false, why: null, lang, now: new Date('2026-12-02T00:00:00Z') });
    assert.ok(row.includes('ma-tag-file'));
    const other = rowHtml(h, { key: 'k', subject: 'S', count: 1, date: '2026-12-01T10:00:00+00:00', from: { name: 'A', addr: 'a@example.test' }, flags: [], triage: { label: 'unknown' } },
      { account: ACCOUNTS[0], active: false, open: false, selected: false, hidden: false, why: null, lang, now: new Date('2026-12-02T00:00:00Z') });
    assert.ok(!other.includes('ma-tag-file'));
    const card = accountCardHtml(h, FILE_BOX, { jobs: {}, hidden: false });
    assert.ok(card.includes('data-file-delete="file-0123456789"') && !card.includes('name="mode-') && !card.includes('data-mode='));
    assert.ok(card.includes(lang === 'en' ? 'Archive from a file' : 'Archivio da file'));
  }
});

test('the live source never lists an archive in the all-accounts list, only when it is picked', async () => {
  const asked = [];
  const client = { folders: async () => ({ containers: [] }), messages: async (id) => { asked.push(id); return { items: [] }; } };
  const src = createSource({ demo: false, client });
  const accounts = [{ id: 'mail-a', owner_kind: 'person' }, FILE_BOX];
  await src.list({ folder: 'inbox', accounts });
  assert.deepEqual(asked, ['mail-a']);
  asked.length = 0;
  await src.list({ folder: 'inbox', account: FILE_BOX.id, accounts });
  assert.deepEqual(asked, [FILE_BOX.id]);
});

test('the live importer is the contract of the server, step by step', async () => {
  const calls = [];
  const client = new Proxy({}, { get: (_t, name) => (...a) => { calls.push([name, ...a.filter(x => x === undefined || typeof x !== 'object' || x === null || !('signal' in x))]); return Promise.resolve({}); } });
  const src = createSource({ demo: false, client });
  await src.importer.overview(); await src.importer.create('a.mbox', 5); await src.importer.chunk('u1', 0, { size: 5 }); await src.importer.plan('u1', { mailbox: null });
  await src.importer.start('u1', 'tok', 'Name'); await src.importer.cancel('u1'); await src.importer.discard('u1'); await src.deleteArchive('file-0123456789', 'Old mail');
  assert.deepEqual(calls.map(c => c[0]), ['importOverview', 'importCreate', 'importChunk', 'importPlan', 'importStart', 'importCancel', 'importDiscard', 'deleteData']);
});

// the controller, on a fake source and no DOM
function harness(over = {}) {
  const store = { jobs: [], boxes: [] };
  const log = [];
  const importer = {
    overview: async () => { if (over.off) throw Object.assign(new Error('off'), { status: 404, code: 'import.disabled' }); return { enabled: true, limits: { max_bytes: 1e12, chunk_bytes: 1000 }, imports: store.jobs.map(j => ({ ...j })) }; },
    create: async (name, size) => { log.push(['create', name, size]); const j = job({ phase: 'uploading', received: 0, size }); store.jobs.push(j); return { ...j }; },
    get: async id => ({ ...store.jobs.find(j => j.id === id) }),
    chunk: async (id, off, blob) => { const j = store.jobs.find(x => x.id === id); log.push(['chunk', off]); j.received = Math.min(j.size, off + blob.size); if (j.received === j.size) j.phase = 'uploaded'; return { ...j, offset: j.received }; },
    plan: async (id, body) => { log.push(['plan', body]); const j = store.jobs.find(x => x.id === id); Object.assign(j, { phase: 'planned', report: REPORT, confirm_token: 'a.b' }); return { ...j }; },
    start: async (id, token, label) => { log.push(['start', token, label]); const j = store.jobs.find(x => x.id === id); Object.assign(j, { phase: 'done', mailbox: 'file-0123456789', confirm_token: null }); return { ...j }; },
    cancel: async id => ({ ...store.jobs.find(j => j.id === id) }),
    discard: async id => { log.push(['discard', id]); store.jobs = store.jobs.filter(j => j.id !== id); return { deleted: true }; },
  };
  const st = {};
  let paints = 0, reloads = 0;
  const ctl = createImporter({ st, source: { importer }, paint: () => { paints++; }, h: makeH('en'), win: { confirm: () => over.confirm !== false }, reloadAccounts: async () => { reloads++; }, accounts: () => store.boxes, hidden: () => false });
  return { st, ctl, log, store, paints: () => paints, reloads: () => reloads };
}
const picked = (name, size) => ({ matches: s => s === '[data-import-file]', files: [{ name, size, slice: (a, b) => ({ size: b - a }) }], value: 'x' });

test('controller: choose a file, it is sent in pieces, checked, and only imported after the explicit confirmation', async () => {
  const t = harness();
  await t.ctl.load();
  assert.equal(t.st.import.enabled, true);
  t.ctl.change(picked('old.mbox', 2500));
  await new Promise(r => setTimeout(r, 30));
  assert.deepEqual(t.log.filter(l => l[0] === 'chunk').map(l => l[1]), [0, 1000, 2000]);
  assert.equal(t.st.import.imports[0].phase, 'uploaded');
  t.ctl.click({ dataset: { import: 'plan', id: t.st.import.imports[0].id } });
  await new Promise(r => setTimeout(r, 10));
  assert.equal(t.st.import.imports[0].phase, 'planned');
  assert.ok(!t.log.some(l => l[0] === 'start'), 'a check never starts the import');
  t.ctl.click({ dataset: { import: 'start', id: t.st.import.imports[0].id } });
  await new Promise(r => setTimeout(r, 10));
  assert.deepEqual(t.log.find(l => l[0] === 'start'), ['start', 'a.b', '']);
  assert.equal(t.st.import.imports[0].phase, 'done');
});

test('controller: declining the confirmation dialog imports nothing; a .pst never leaves the page', async () => {
  const t = harness({ confirm: false });
  await t.ctl.load();
  t.ctl.change(picked('old.mbox', 500));
  await new Promise(r => setTimeout(r, 20));
  t.ctl.click({ dataset: { import: 'plan', id: t.st.import.imports[0].id } });
  await new Promise(r => setTimeout(r, 10));
  t.ctl.click({ dataset: { import: 'start', id: t.st.import.imports[0].id } });
  await new Promise(r => setTimeout(r, 10));
  assert.ok(!t.log.some(l => l[0] === 'start'));
  const p = harness();
  await p.ctl.load();
  p.ctl.change(picked('mail.pst', 500));
  await new Promise(r => setTimeout(r, 10));
  assert.equal(p.log.length, 0);
  assert.equal(p.st.import.message, 'pst_unsupported');
});

test('controller: off on the server, discard, and a file of another size is not taken as the same upload', async () => {
  const off = harness({ off: true });
  await off.ctl.load();
  assert.equal(off.st.import.enabled, false);
  const t = harness();
  await t.ctl.load();
  t.store.jobs.push(job({ phase: 'uploading', received: 400, size: 1000 }));
  await t.ctl.load();
  t.ctl.change({ dataset: { importResume: t.store.jobs[0].id }, matches: () => false, files: [{ name: 'a.mbox', size: 999, slice: () => ({ size: 1 }) }], value: 'x' });
  await new Promise(r => setTimeout(r, 10));
  assert.equal(t.st.import.message, 'wrong_file');
  assert.ok(!t.log.some(l => l[0] === 'chunk'));
  t.ctl.change({ dataset: { importResume: t.store.jobs[0].id }, matches: () => false, files: [{ name: 'a.mbox', size: 1000, slice: (a, b) => ({ size: b - a }) }], value: 'x' });
  await new Promise(r => setTimeout(r, 20));
  assert.deepEqual(t.log.filter(l => l[0] === 'chunk').map(l => l[1]), [400]);
  t.ctl.click({ dataset: { import: 'discard', id: t.store.jobs[0].id } });
  await new Promise(r => setTimeout(r, 10));
  assert.equal(t.st.import.imports.length, 0);
  t.ctl.destroy();
});

test('controller: checking again a job that already has an archive goes on into that archive; too_many has its own words', async () => {
  const t = harness();
  await t.ctl.load();
  t.store.jobs.push(job({ phase: 'canceled', mailbox: 'file-0123456789', report: REPORT }));
  await t.ctl.load();
  t.ctl.click({ dataset: { import: 'plan', id: t.store.jobs[0].id } });
  await new Promise(r => setTimeout(r, 10));
  assert.equal(t.log.find(l => l[0] === 'plan')[1].mailbox, 'file-0123456789');
  assert.equal(errMessage({ code: 'import.too_many' }), 'pending');
  for (const lang of ['en', 'it']) assert.ok(importPageHtml(makeH(lang), { ...blankState(), enabled: true, message: 'pending' }).includes('role="alert"'));
});
