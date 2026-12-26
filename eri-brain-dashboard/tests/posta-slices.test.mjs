// SPDX-License-Identifier: MPL-2.0
// ERI Mail slices 2-5 on the web (SPEC §941): the copy model and screen, the rules model and screen, the organise model and toolbar,
// the client's new calls, the strings in both languages, and the rule that mail text and rule names never become markup.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as C from '../js/mail/copy-model.js';
import * as R from '../js/mail/rules-model.js';
import * as O from '../js/mail/organise-model.js';
import { createClient, exportUrl } from '../js/mail/client.js';
import { mountCopy } from '../js/mail/copy-ui.js';
import { mountRules } from '../js/mail/rules-ui.js';
import { createOrganise } from '../js/mail/organise-ui.js';
import { makeEl } from '../js/mail/dom.js';
import { fakeDom, byTag, byText, byClass, all, tick } from './_posta-dom.mjs';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');
const flat = (o, p = '', out = {}) => { for (const [k, v] of Object.entries(o)) { const key = p ? `${p}.${k}` : k; if (v && typeof v === 'object') flat(v, key, out); else out[key] = v; } return out; };
const EN = flat(JSON.parse(read('../locales/en.json')));
const IT = flat(JSON.parse(read('../locales/it.json')));
const tt = (key, vars) => { if (!(key in EN)) throw new Error('missing i18n key ' + key); return String(EN[key]).replace(/\{(\w+)\}/g, (_, k) => (vars && k in vars ? vars[k] : k === 'assistantName' ? 'ERI' : `{${k}}`)); };

// ── models ───────────────────────────────────────────────────────────────────
test('copy model: the modes a mailbox may take, sizes, ETA, the plan facts, the job buttons', () => {
  assert.deepEqual(C.modeChoices({ mode: 'index', copy_modes: ['live', 'index', 'full'] }).map(m => [m.id, m.enabled, m.current]), [['live', true, false], ['index', true, true], ['full', true, false]]);
  assert.deepEqual(C.modeChoices({ mode: 'live', copy_modes: ['live'] }).map(m => m.enabled), [true, false, false]);
  assert.deepEqual(C.modeChoices(null).map(m => m.enabled), [true, false, false]);
  assert.deepEqual([C.bigSize(10), C.bigSize(2048), C.bigSize(5 * 1024 ** 3), C.bigSize(1536)], ['10 B', '2.0 KB', '5.0 GB', '1.5 KB']);
  assert.deepEqual([C.etaParts(10), C.etaParts(600), C.etaParts(7200), C.etaParts(200000), C.etaParts(-1)], [{ unit: 'lt_min', n: 0 }, { unit: 'min', n: 10 }, { unit: 'h', n: 2 }, { unit: 'd', n: 2 }, null]);
  const f = C.planFacts({ from: 'full', to: 'index', delete_messages: 0, delete_bytes: 5000, delete_blobs: 12 });
  assert.equal(f.destructive, true); assert.equal(f.deleteBlobs, 12);
  assert.equal(C.planFacts({ from: 'index', to: 'full', start_job: true, estimate: { messages: 90, bytes_est: 9e6, bytes_ci: [1, 2], free_bytes: 5, eta_s_at_default_rate: 9 } }).estimate.eta.unit, 'lt_min');
  assert.equal(C.planFacts({ from: 'index', to: 'live' }).destructive, true);
  const j = id => C.jobFacts({ id: 'j1', total_est: 200, done: 40, skipped: 10, failed: 0, state: id });
  assert.equal(j('running').pct, 25);
  assert.deepEqual(['paused', 'running', 'throttled'].map(x => [C.jobFacts({ state: x, started_at: x === 'paused' ? 5 : null }).canResume, C.jobFacts({ state: x }).canPause]), [[true, false], [false, true], [false, true]]);
  assert.equal(C.jobFacts({ state: 'paused', started_at: null }).canStart, true);
  assert.equal(C.jobFacts({ state: 'done_with_gaps', failed: 2 }).canRetry, true);
  assert.equal(C.jobFacts({ state: 'done' }).pct, 100); assert.equal(C.jobFacts(null), null);
  assert.ok(C.watching({ state: 'running' }) && !C.watching({ state: 'paused' }) && !C.watching(null));
  assert.equal(C.reasonKey('disk_low'), 'disk_low'); assert.equal(C.reasonKey('xx'), 'other');
  assert.deepEqual(C.limitsPayload({ rate_per_s: '5', max_gb: '2', max_message_mb: '', since: '2026-01-02' }), { rate_per_s: 5, max_bytes: 2 * 1024 ** 3, since: '2026-01-02' });
  assert.deepEqual(C.limitsPayload({ rate_per_s: 'x', since: 'yesterday' }), {});
});

test('rules model: no destructive action and no body condition is ever offered; forms round trip; words and previews', () => {
  const ids = R.ACTIONS.map(a => a.id);
  for (const bad of ['trash', 'delete', 'spam', 'forward', 'reply', 'auto_reply', 'notify']) assert.ok(!ids.includes(bad), bad);
  for (const bad of ['body', 'text', 'llm']) assert.ok(!(bad in R.FIELDS), bad);
  const f = R.blankRule(); f.name = ' News '; f.conditions = [{ field: 'sender_domain', op: 'is', value: 'news.example.test' }, { field: 'size', op: 'gt', value: '5000' }, { field: 'read', op: 'is', value: 'false' }]; f.join = 'any'; f.then = [{ action: 'label', target: 'Lists' }, { action: 'archive', target: '' }];
  const rule = R.formToRule(f);
  assert.deepEqual(rule.when, { any: [{ field: 'sender_domain', op: 'is', value: 'news.example.test' }, { field: 'size', op: 'gt', value: 5000 }, { field: 'read', op: 'is', value: false }] });
  assert.deepEqual(rule.then, [{ action: 'label', target: 'Lists' }, { action: 'archive' }]); assert.equal(rule.name, 'News');
  assert.equal(R.formToRule({ ...f, conditions: [f.conditions[0]] }).when.field, 'sender_domain');
  const back = R.ruleToForm({ ...rule, target: 'eri' });
  assert.equal(back.join, 'any'); assert.equal(back.conditions.length, 3); assert.equal(R.ruleToForm({ name: 'x', when: { all: [{ any: [{ field: 'subject', op: 'is', value: 'x' }] }] }, then: [] }), null);
  assert.deepEqual(R.describe(rule).actions, [{ action: 'label', target: 'Lists' }, { action: 'archive', target: '' }]);
  assert.equal(R.targetBadge({ target: 'provider' }), 'provider'); assert.equal(R.targetBadge({}), 'eri');
  const p = R.previewFacts({ checked: 50, would_touch: 7, by_action: { label: 7 }, needs_organise: ['archive'], sample: [{ id: 'a' }] });
  assert.deepEqual([p.touch, p.by, p.needsOrganise.length], [7, [{ action: 'label', n: 7 }], 1]);
  assert.ok(R.canEnable({ enabled: false, previewed: true }) && !R.canEnable({ enabled: false, previewed: false }) && !R.canEnable({ enabled: true, previewed: true }));
  assert.equal(R.parseRulesFile('{"format":"eri.mail.rules/v1","rules":[]}').ok, true);
  for (const x of ['', 'nope', '{"format":"other"}', '[]']) assert.equal(R.parseRulesFile(x).ok, false);
});

test('organise model: the toolbar needs all three conditions and says why not; ops toggle by state; delete is never an op', () => {
  assert.equal(O.canOrganise({ write: { available: true, enabled: true } }), true);
  assert.equal(O.canOrganise({ write: { available: true, enabled: false } }), false);
  assert.equal(O.organiseWhy({ owner_kind: 'agent', write: { supported: false } }), 'unsupported');
  assert.equal(O.organiseWhy({ write: { supported: true, operator: false } }), 'operator');
  assert.equal(O.organiseWhy({ write: { supported: true, operator: true, enabled: false } }), 'off');
  assert.equal(O.organiseWhy({ write: { supported: true, operator: true, enabled: true } }), '');
  assert.equal(O.opFor('read', { flags: [] }), 'read'); assert.equal(O.opFor('read', { flags: ['seen'] }), 'unread');
  assert.equal(O.opFor('star', { flags: ['flagged'] }), 'unstar'); assert.equal(O.opFor('archive', { flags: [] }), 'archive');
  assert.deepEqual(O.opsFor('trash', { id: 'g:1' }), [{ op: 'trash', message_ids: ['g:1'] }]);
  assert.ok(O.ACTIONS.every(a => !/delete|permanent/.test(a.id)));
  assert.ok(O.leavesList('archive') && !O.leavesList('star'));
  assert.deepEqual(O.toastFacts('archive', { applied: ['a'], failed: [], undo_id: 'u1' }), { op: 'archive', applied: 1, failed: 0, undo: 'u1' });
  assert.ok(O.needsDraft('polish') && !O.needsDraft('draft') && O.needsInstruction('translate'));
  const p = O.proposalFacts({ model: { name: 'local-x', local: true }, proposals: [{ kind: 'draft', text: 'Hi' }, { kind: 'owed', id: 'f:1', thread_id: 't', from: { addr: 'a@example.test' }, date: '2026-12-01', subject: 'S' }] });
  assert.equal(p.items.length, 2); assert.equal(p.items[1].threadId, 't'); assert.equal(p.model.local, true);
});

// ── the client ───────────────────────────────────────────────────────────────
test('client: slice 2-5 calls, ids encoded, verbs and bodies, every call space:false', async () => {
  const calls = [];
  const c = createClient({ transport: async (path, opts) => { calls.push([path, opts]); return {}; } });
  const b = 'work-imap';
  await c.settings(b, { mode: 'full' }); await c.estimate(b); await c.backfill(b, { start: false }); await c.job(b, 'j1'); await c.latestJob(b); await c.jobAction(b, 'j1', 'cancel', { purge: true });
  await c.jobLimits(b, 'j1', { rate_per_s: 3 }); await c.exportCopy(b, 'mbox'); await c.deleteData(b, 'Work');
  await c.actions(b, [{ op: 'read', message_ids: ['i:ab.1.2'] }], 'k1'); await c.undo(b, 'u1'); await c.compose(b, { mode: 'reply', message_id: 'i:ab.1.2' }); await c.assist(b, { task: 'summary' });
  await c.rules(b); await c.saveRule(b, { name: 'x' }); await c.saveRule(b, { name: 'x' }, 'r1'); await c.deleteRule(b, 'r1'); await c.ruleAction(b, 'r1', 'preview'); await c.orderRules(b, ['r1']);
  await c.exportRules(b); await c.importRules(b, { document: {} }); await c.compileRule(b, 'r1', 'sieve');
  assert.deepEqual(calls.map(([p, o]) => `${o.method || 'GET'} ${p.replace('/v1/mail/mailboxes/work-imap', '')}`), [
    'PATCH ', 'GET /estimate', 'POST /backfill', 'GET /jobs/j1', 'GET /jobs', 'POST /jobs/j1/cancel?purge=true', 'PATCH /jobs/j1', 'POST /export', 'DELETE /data',
    'POST /actions', 'POST /actions/u1/undo', 'POST /compose', 'POST /assist', 'GET /rules', 'POST /rules', 'PUT /rules/r1', 'DELETE /rules/r1', 'POST /rules/r1/preview', 'POST /rules/order',
    'GET /rules/export', 'POST /rules/import', 'GET /rules/r1/compile/sieve']);
  assert.ok(calls.every(([, o]) => o.space === false));
  assert.deepEqual(calls[9][1].body, { ops: [{ op: 'read', message_ids: ['i:ab.1.2'] }], idempotency_key: 'k1' });
  assert.equal(exportUrl('work-imap', 'x1'), '/assist/v1/mail/mailboxes/work-imap/exports/x1');
});

// ── the strings ──────────────────────────────────────────────────────────────
test('strings: every key the new screens use exists in English and Italian, with the same placeholders', () => {
  const files = ['copy-ui.js', 'rules-ui.js', 'organise-ui.js'].map(f => read(`../js/mail/${f}`)).join('\n');
  const stat = new Set([...files.matchAll(/\bt\('(tab\.posta\.[a-z_.]+)'/g)].map(m => m[1]));
  assert.ok(stat.size > 60);
  for (const k of stat) { assert.ok(k in EN, `en: ${k}`); assert.ok(k in IT, `it: ${k}`); }
  const dyn = {
    'tab.posta.copy.state': ['queued', 'running', 'throttled', 'paused', 'canceling', 'canceled', 'failed', 'done', 'done_with_gaps'],
    'tab.posta.copy.reason': ['user', 'disk_low', 'quota_reached', 'daily_cap', 'needs_reauth', 'rate_limited', 'provider_error', 'gaps', 'other'],
    'tab.posta.copy.mode_desc': C.MODES, 'tab.posta.copy.plan.eta': ['lt_min', 'min', 'h', 'd'], 'tab.posta.copy.limit': ['rate_per_s', 'max_gb', 'max_message_mb', 'since'],
    'tab.posta.copy': ['start', 'pause', 'resume', 'retry', 'cancel', 'cancel_purge'], 'tab.posta.copy.fmt': ['mbox', 'ndjson'],
    'tab.posta.copy.error': ['generic', 'store_unavailable', 'job_exists', 'confirm_invalid', 'unsupported', 'export_needs_full', 'confirm_label', 'job_state', 'job_mode', 'needs_reauth', 'rate_limited'],
    'tab.posta.org': ['reply', 'reply_all', 'forward'], 'tab.posta.org.op': ['read', 'unread', 'star', 'unstar', 'archive', 'trash', 'spam'], 'tab.posta.org.why': ['unsupported', 'operator', 'off'],
    'tab.posta.org.error': ['generic', 'write_disabled', 'write_off', 'write_unsupported', 'scope_needed', 'reply_not_enabled', 'unsupported', 'rate', 'undo_done', 'undo_missing', 'ai_cloud_off', 'needs_index', 'toomany', 'idempotency_mismatch'],
    'tab.posta.assist.error': ['generic', 'ai_cloud_off', 'needs_index', 'toomany'], 'tab.posta.assist.t': O.ASSIST_TASKS,
    'tab.posta.rules.field': Object.keys(R.FIELDS), 'tab.posta.rules.action': R.ACTIONS.map(a => a.id),
    'tab.posta.rules.op': ['is', 'contains', 'starts', 'glob', 'gt', 'lt'], 'tab.posta.rules.target': ['eri', 'provider'], 'tab.posta.rules.col': ['name', 'runs_in', 'what', 'state', 'ran', 'actions', 'field', 'op', 'value', 'action'],
    'tab.posta.rules.btn': ['preview', 'enable', 'disable', 'apply', 'edit', 'compile', 'up', 'down', 'delete', 'export', 'import_preview', 'import_commit', 'import_cancel'],
    'tab.posta.rules.compile': ['sieve', 'gmail'], 'tab.posta.rules.compile.warn': ['gmail_filters_have_no_stop_and_no_order'],
    'tab.posta.rules.error': ['generic', 'rules_need_copy', 'rule_preview_needed', 'rule_action_refused', 'rule_bad_condition', 'rule_toomany', 'rule_too_deep', 'rule_bad_action', 'rule_bad', 'rule_import', 'rule_order', 'rule_not_found', 'confirm_invalid'] };
  for (const [p, names] of Object.entries(dyn)) for (const n of names) { assert.ok(`${p}.${n}` in EN, `en: ${p}.${n}`); assert.ok(`${p}.${n}` in IT, `it: ${p}.${n}`); }
  for (const n of R.ACTIONS.map(a => a.id)) assert.ok(`tab.posta.rules.action.${n}` in EN);
  for (const n of R.TRIAGE) assert.ok(`tab.posta.view.${n}` in EN);
  for (const b of dyn['tab.posta.rules.btn']) assert.ok(`tab.posta.rules.btn.${b}_hint` in EN, b);
  for (const k of Object.keys(EN).filter(x => x.startsWith('tab.posta.'))) {
    const ph = o => (String(o[k]).match(/\{\w+\}/g) || []).sort().join();
    assert.equal(ph(EN), ph(IT), `placeholders of ${k}`);
  }
  assert.ok(Object.keys(EN).filter(k => k.startsWith('tab.posta.')).every(k => !/_(one|other|many|few|zero|two)$/.test(k)), 'a key must not look like a plural form');
});

// ── the screens on a fake DOM ────────────────────────────────────────────────
const BOX = { id: 'work-imap', label: 'Work', address: 'erin@work.example.org', mode: 'index', copy_modes: ['live', 'index', 'full'], limits: { rate_per_s: 10, max_message_mb: 25, max_bytes: 0, since: null },
  write: { operator: true, enabled: true, supported: true, available: true }, owner_kind: 'person', supported: true };
const E = (status, code, data) => Object.assign(new Error(code), { status, code, data });
const text = n => n.textContent.replace(/\s+/g, ' ');

test('copy screen: asking for full shows the plan, nothing starts; confirming creates a paused job; Start runs it', async () => {
  const dom = fakeDom(); const root = dom.doc.createElement('div'); const log = [];
  let job = null;
  const client = {
    mailboxes: async () => ({ mailboxes: [{ ...BOX, mode: log.some(l => l[0] === 'confirm') ? 'full' : 'index' }] }),
    latestJob: async () => ({ job }),
    settings: async (id, body) => { log.push([body.confirm_token ? 'confirm' : 'plan', body]);
      if (!body.confirm_token) throw E(409, 'mail.confirm_required', { plan: { from: 'index', to: 'full', start_job: true, estimate: { messages: 90, bytes_est: 9e6, bytes_ci: [6e6, 12e6], free_bytes: 5e9, eta_s_at_default_rate: 9 } }, confirm_token: 'tok' });
      job = { id: 'j1', state: 'paused', total_est: 90, done: 0, skipped: 0, started_at: null }; return { mode: 'full', settings: {} }; },
    jobAction: async (id, jid, action) => { log.push([action]); job = { ...job, state: 'queued', started_at: 5 }; return job; },
    job: async () => job,
  };
  const s = mountCopy(root, { client, t: tt, doc: dom.doc, win: dom.win, box: BOX, onChange: () => {} });
  await tick(); await tick();
  assert.match(text(root), /Where ERI keeps this mailbox/);
  const radios = byTag(root, 'input').filter(i => i.attrs.type === 'radio');
  assert.equal(radios.length, 3); assert.ok(radios.every(r => !('disabled' in r.attrs)));
  radios[2].fire('change'); await tick(); await tick();
  assert.match(text(root), /Change from Index to Full copy/); assert.match(text(root), /Nothing is downloaded yet/); assert.match(text(root), /About 90 messages/);
  assert.deepEqual(log.map(l => l[0]), ['plan']);                       // asking for the plan changed nothing
  byText(root, 'Confirm')[0].fire('click'); await tick(); await tick(); await tick();
  assert.deepEqual(log.map(l => l[0]), ['plan', 'confirm']);
  assert.match(text(root), /Paused/);
  const bar = byClass(root, 'pm-bar')[0];
  assert.equal(bar.attrs.role, 'progressbar'); assert.match(text(root), /0 of 90 messages \(0%\)/, 'the progress is also said in words');
  byText(root, 'Start')[0].fire('click'); await tick(); await tick();
  assert.deepEqual(log.map(l => l[0]), ['plan', 'confirm', 'start']);
  s.destroy();
});

test('copy screen: a mailbox that cannot keep a copy offers only live; errors and the loading state are plain words', async () => {
  const dom = fakeDom(); const root = dom.doc.createElement('div');
  const client = { mailboxes: async () => ({ mailboxes: [{ ...BOX, mode: 'live', copy_modes: ['live'] }] }), latestJob: async () => ({ job: null }) };
  mountCopy(root, { client, t: tt, doc: dom.doc, win: dom.win, box: BOX });
  assert.ok(byClass(root, 'spinner').length === 1, 'loading state while the first answer is awaited');
  await tick(); await tick();
  const radios = byTag(root, 'input').filter(i => i.attrs.type === 'radio');
  assert.deepEqual(radios.map(r => 'disabled' in r.attrs), [false, true, true]);
  assert.ok(!/Delete what ERI stored/.test(text(root)), 'nothing to delete in live mode');
  const d2 = fakeDom(); const r2 = d2.doc.createElement('div');
  mountCopy(r2, { client: { mailboxes: async () => { throw E(503, 'mail.store_unavailable'); }, latestJob: async () => ({ job: null }) }, t: tt, doc: d2.doc, win: d2.win, box: BOX });
  await tick(); await tick();
  const err = byClass(r2, 'pm-error')[0]; assert.equal(err.attrs.role, 'alert'); assert.match(text(err), /not available on this server/);
});

test('copy screen: a destructive plan names what is deleted and the confirm button says so; delete needs the name', async () => {
  const dom = fakeDom(); const root = dom.doc.createElement('div'); const calls = [];
  const client = { mailboxes: async () => ({ mailboxes: [{ ...BOX, mode: 'full' }] }), latestJob: async () => ({ job: null }),
    settings: async () => { throw E(409, 'mail.confirm_required', { plan: { from: 'full', to: 'index', delete_bytes: 3e9, delete_blobs: 40 }, confirm_token: 't' }); },
    deleteData: async (id, confirm) => { calls.push(confirm); return { mode: 'live' }; } };
  mountCopy(root, { client, t: tt, doc: dom.doc, win: dom.win, box: { ...BOX, mode: 'full' } });
  await tick(); await tick();
  byTag(root, 'input').filter(i => i.attrs.type === 'radio')[1].fire('change'); await tick(); await tick();
  assert.match(text(root), /The 40 stored messages will be deleted from the copy, freeing 2.8 GB/);
  assert.equal(byText(root, 'Confirm and delete').length, 1);
  const input = byTag(root, 'input').find(i => i.attrs.type === 'text');
  input.fire('input', { target: { value: 'Work' } });
  byText(root, 'Delete the copy')[0].fire('click'); await tick();
  assert.deepEqual(calls, ['Work']);
});

const RULES = [
  { id: 'r1', name: 'Newsletters <b>x</b>', enabled: false, previewed: false, target: 'eri', runs: 0, touched: 0, stop: false, when: { field: 'sender_domain', op: 'is', value: 'news.example.test' }, then: [{ action: 'label', target: 'Lists' }] },
  { id: 'r2', name: 'Big mail', enabled: true, previewed: true, target: 'eri', runs: 3, touched: 12, stop: true, when: { all: [{ field: 'size', op: 'gt', value: 5000000 }, { field: 'read', op: 'is', value: false }] }, then: [{ action: 'archive' }] }];

test('rules screen: a table with the rule in words, enable only after a preview, no delete-mail action, names are text', async () => {
  const dom = fakeDom(); const root = dom.doc.createElement('div'); const log = [];
  let rules = RULES.map(r => ({ ...r }));
  const client = { rules: async () => ({ rules }), ruleAction: async (id, rid, action) => { log.push([rid, action]);
      if (action === 'preview') { rules = rules.map(r => (r.id === rid ? { ...r, previewed: true } : r)); return { checked: 40, would_touch: 6, by_action: { label: 6 }, needs_organise: [], sample: [{ id: 'g:1', from: 'a@news.example.test', subject: 'Weekly' }] }; }
      rules = rules.map(r => (r.id === rid ? { ...r, enabled: action === 'enable' } : r)); return {}; },
    compileRule: async (id, rid, d) => { if (d === 'gmail') throw E(422, 'mail.rule_not_expressible', { unsupported: [{ field: 'size', code: 'x' }] }); return { text: 'if true { stop; }', warnings: [] }; } };
  mountRules(root, { client, t: tt, doc: dom.doc, win: dom.win, box: BOX });
  await tick(); await tick();
  const table = byTag(root, 'table')[0];
  assert.equal(table.attrs['aria-label'], 'Rules');
  assert.deepEqual(byTag(table, 'th').filter(x => x.attrs.scope === 'col').map(x => x.textContent), ['Name', 'Runs in', 'What it does', 'State', 'Last results', 'Actions']);
  assert.match(text(table), /When sender domain is news\.example\.test: label «Lists»\./);
  assert.match(text(table), /When size \(bytes\) is more than 5000000 and is read is no: archive\. Then stop\./, 'the second rule in words');
  assert.ok(text(table).includes('Newsletters <b>x</b>'), 'a rule name is text, never markup');
  const enable = byText(table, 'Turn on')[0];
  assert.ok('disabled' in enable.attrs, 'cannot be turned on before a preview');
  byText(table, 'Preview')[0].fire('click'); await tick(); await tick();
  assert.match(text(root), /This rule would touch 6 of 40 messages\./);
  assert.ok(!('disabled' in byText(root, 'Turn on')[0].attrs), 'a preview of the current text unlocks it');
  byText(root, 'Turn on')[0].fire('click'); await tick(); await tick();
  assert.ok(log.some(l => l[0] === 'r1' && l[1] === 'enable'));
  byText(root, 'At the provider')[0].fire('click'); await tick(); await tick();
  assert.match(text(root), /if true \{ stop; \}/); assert.match(text(root), /Cannot be expressed there: size \(bytes\)/);
  const opts = all(root, n => n.tagName === 'OPTION').map(o => o.attrs.value);
  assert.ok(!opts.some(v => /delete|trash|forward|reply/.test(v)), 'no option deletes, forwards or replies');
});

test('rules screen: the empty and error states, and the editor saves a rule switched off', async () => {
  const dom = fakeDom(); const root = dom.doc.createElement('div'); const saved = [];
  const client = { rules: async () => ({ rules: [] }), saveRule: async (id, body, rid) => { saved.push([body, rid]); return {}; } };
  mountRules(root, { client, t: tt, doc: dom.doc, win: dom.win, box: BOX });
  await tick(); await tick();
  assert.match(text(root), /No rules yet\. A new rule starts switched off/);
  byText(root, 'New rule')[0].fire('click'); await tick();
  const name = byTag(root, 'input').find(i => i.attrs.id === 'pm-rule-name'); name.fire('input', { target: { value: 'Mine' } });
  const val = byTag(root, 'input').filter(i => i.attrs['aria-label'] === 'Value')[0]; val.fire('input', { target: { value: 'example.test' } });
  assert.match(text(root), /Rules never delete, forward or reply to mail/);
  const form = byTag(root, 'form')[0]; form.fire('submit'); await tick(); await tick();
  assert.equal(saved.length, 1); assert.equal(saved[0][0].name, 'Mine'); assert.equal(saved[0][0].then[0].action, 'label');
  const d2 = fakeDom(); const r2 = d2.doc.createElement('div');
  mountRules(r2, { client: { rules: async () => { throw E(409, 'mail.rules_need_copy'); } }, t: tt, doc: d2.doc, win: d2.win, box: BOX });
  await tick(); await tick();
  assert.match(text(byClass(r2, 'pm-error')[0]), /Rules need the index or a full copy/);
});

test('organise: the toolbar offers reply always, the organising buttons only when the server allows them, and says why not', () => {
  const dom = fakeDom(); const h = makeEl(dom.doc);
  const mk = box => createOrganise({ h, t: tt, client: {}, win: dom.win, getBox: () => box, getMailbox: () => 'work-imap' });
  const on = mk(BOX).toolbar({ id: 'f:1', flags: [] });
  assert.equal(on.attrs.role, 'toolbar'); assert.equal(byTag(on, 'button').length, 4 + O.ACTIONS.length);
  assert.ok(byTag(on, 'button').some(b => b.attrs.title === 'Move to trash') && !byTag(on, 'button').some(b => /delete/i.test(b.attrs.title || '')));
  const off = mk({ ...BOX, write: { operator: true, enabled: false, supported: true, available: true } }).toolbar({ id: 'f:1', flags: [] });
  assert.equal(byTag(off, 'button').length, 4); assert.match(text(off), /Turn on «let ERI organise this mailbox»/);
  const op = mk({ ...BOX, write: { operator: false, enabled: false, supported: true, available: false } }).toolbar({ id: 'f:1', flags: [] });
  assert.match(text(op), /switched off on this server/);
});

test('organise: an action goes out with an idempotency key, the toast offers Undo, a refusal is plain words', async () => {
  const dom = fakeDom(); const h = makeEl(dom.doc); const calls = []; let redraws = 0;
  const client = { actions: async (id, ops, key) => { calls.push(['actions', id, ops, key]); return { applied: ['f:1'], failed: [], undo_id: 'u1' }; }, undo: async (id, u) => { calls.push(['undo', u]); return {}; } };
  const org = createOrganise({ h, t: tt, client, win: dom.win, getBox: () => BOX, getMailbox: () => 'work-imap', redraw: () => { redraws += 1; }, afterAction: (a) => calls.push(['after', a]) });
  await org.run('archive', { id: 'f:1', flags: [] });
  assert.deepEqual(calls[0].slice(0, 3), ['actions', 'work-imap', [{ op: 'archive', message_ids: ['f:1'] }]]); assert.match(calls[0][3], /^archive-f:1-/);
  const note = org.notice(); assert.match(text(note[0]), /Archive: 1 done\./); byText(note[0], 'Undo')[0].fire('click'); await tick();
  assert.deepEqual(calls.filter(c => c[0] === 'undo'), [['undo', 'u1']]);
  const bad = createOrganise({ h, t: tt, client: { actions: async () => { throw E(403, 'mail.write_off'); } }, win: dom.win, getBox: () => BOX, getMailbox: () => 'work-imap' });
  await bad.run('star', { id: 'f:1', flags: [] });
  assert.match(text(bad.notice()[0]), /Turn on organising for this mailbox first/);
});

test('organise: the composer mounts the existing card with its id and nonce; an accepted proposal composes with it', async () => {
  const dom = fakeDom(); const h = makeEl(dom.doc); const seen = []; let mounted = 0;
  const client = { compose: async (id, body) => { seen.push(body); return { card_id: 'mc_' + 'a'.repeat(32), nonce: 'b'.repeat(16) }; },
    assist: async () => ({ proposals: [{ kind: 'draft', subject: 'Re: x', text: 'Thanks, Friday works.' }], model: { name: 'local-x', local: true } }) };
  const org = createOrganise({ h, t: tt, client, win: dom.win, getBox: () => BOX, getMailbox: () => 'work-imap', cards: { mount: () => { mounted += 1; }, deps: {} } });
  await org.openCompose('reply', 'f:9');
  const cmp = org.composer();
  const slot = byClass(cmp, 'mail-card-slot')[0];
  assert.equal(slot.attrs['data-mail-card'], 'mc_' + 'a'.repeat(32)); assert.equal(slot.attrs['data-nonce'], 'b'.repeat(16));
  dom.timers.forEach(([fn]) => fn()); assert.equal(mounted, 1);
  assert.deepEqual(seen[0], { mode: 'reply', message_id: 'f:9', body: undefined, subject: undefined });
  org.state.assist.open = true; org.state.assist.out = null;
  const panel = org.assistPanel({ messageId: 'f:9', threadId: '' });
  byText(panel, 'Propose')[0].fire('click'); await tick(); await tick();
  const p2 = org.assistPanel({ messageId: 'f:9', threadId: '' });
  assert.match(text(p2), /Written by local-x, running on your server\./); assert.match(text(p2), /Thanks, Friday works\./);
  byText(p2, 'Use as a reply')[0].fire('click'); await tick();
  assert.equal(seen[1].body, 'Thanks, Friday works.\n\n'); assert.equal(seen[1].subject, 'Re: x');
});
