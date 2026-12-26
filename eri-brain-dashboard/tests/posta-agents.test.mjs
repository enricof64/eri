// SPDX-License-Identifier: MPL-2.0
// ERI Mail, the agents' mailboxes (SPEC §941.5F): the model, the client (reads only, plus the owner's existing draft decision), the screen on a fake
// DOM (a timeline by day, filters, one entry, the mail as text only, approve and reject only for a waiting draft, no compose and no delete),
// the strings in both languages, and the Posta page showing the entry point only when the server has an agent mailbox for this person.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as A from '../js/mail/agents-model.js';
import { createClient } from '../js/mail/client.js';
import { mountAgents } from '../js/mail/agents-ui.js';
import { fakeDom, byTag, byText, byClass, all, tick } from './_posta-dom.mjs';

const read = p => readFileSync(new URL(p, import.meta.url), 'utf8');
const flat = (o, p = '', out = {}) => { for (const [k, v] of Object.entries(o)) { const key = p ? `${p}.${k}` : k; if (v && typeof v === 'object') flat(v, key, out); else out[key] = v; } return out; };
const EN = flat(JSON.parse(read('../locales/en.json')));
const IT = flat(JSON.parse(read('../locales/it.json')));
const tt = (key, vars) => { if (!(key in EN)) throw new Error('missing i18n key ' + key); return String(EN[key]).replace(/\{(\w+)\}/g, (_, k) => (vars && k in vars ? vars[k] : k === 'assistantName' ? 'ERI' : `{${k}}`)); };
const text = n => n.textContent.replace(/\s+/g, ' ');
const E = (status, code) => Object.assign(new Error(code), { status, code });

const AGENTS = [
  { id: 'profile:support', kind: 'profile', label: 'Support', address: 'support@example.test', mode: 'live', pending: 1, counts: { replied: 3, drafted: 1, discarded: 2 }, last_ts: 1800000000 },
  { id: 'assistant:assistant', kind: 'assistant', label: 'assistant', address: 'assistant@example.test', mode: 'dry_run', pending: 0, counts: { shadow: 2 }, last_ts: 1800000100 }];
const T0 = Date.UTC(2026, 11, 17, 10, 0, 0) / 1000;
const ITEMS = [
  { id: 'a'.repeat(24), agent: 'profile:support', ts: T0 + 600, outcome: 'drafted', drafted: true, draft: { id: 'dabc123456789', state: 'pending' }, pending: true, from_domain: 'sender.example', category: 'technical_question', actions: ['answer_technical'], tools: ['repo_search'], filed: {}, would: [], source: 'profile' },
  { id: 'b'.repeat(24), agent: 'profile:support', ts: T0, outcome: 'replied', replied: true, from_domain: 'other.example', category: 'message', actions: [], tools: [], filed: {}, would: [], source: 'profile' },
  { id: 'c'.repeat(24), agent: 'profile:support', ts: T0 - 90000, outcome: 'discarded', reason: 'spam (model)', from_domain: 'spam.example', filed: {}, would: [], source: 'profile' }];
const EVIL = '<img src=x onerror=alert(1)> <script>alert(1)</script> [link: evil.example.net] \u0007';
const ENTRY = { ...ITEMS[0], can_decide: true, summary: 'asks about widgets', texts_kept: true, reply_text: 'Thanks, we will look.', account: 'assistant', draft: { id: 'dabc123456789', state: 'pending', subject: 'Re: <b>x</b>', to_domain: 'sender.example' },
  message: { available: true, from: 'A <a@sender.example>', to: 'support@example.test', subject: '<b>Hi</b>', date: 'Wed', text: EVIL, attachments: ['inv.pdf'] } };

function fake(over = {}) {
  const log = [];
  return { log,
    agents: async () => ({ agents: AGENTS }),
    agentTimeline: async (id, p) => { log.push(['timeline', id, p]); return { items: p.outcome ? ITEMS.filter(i => i.outcome === p.outcome) : ITEMS, next_before: null }; },
    agentEntry: async (id, eid) => { log.push(['entry', id, eid]); return ENTRY; },
    draftAction: async (did, action) => { log.push(['draft', did, action]); return { ok: true }; }, ...over };
}
async function boot(over, dom = fakeDom()) {
  const root = dom.doc.createElement('div');
  const client = fake(over);
  const s = mountAgents(root, { client, t: tt, lang: 'en', doc: dom.doc, win: dom.win });
  await tick(); await tick(); await tick();
  return { root, client, s, dom };
}

test('model: filters, outcomes in words, what an entry did, day grouping, counters, approval only for a waiting draft', () => {
  assert.ok(A.FILTERS.includes('pending') && A.FILTERS.includes('shadow') && A.FILTERS[0] === '');
  assert.equal(A.outcomeOf({ outcome: 'replied' }), 'replied'); assert.equal(A.outcomeOf({ outcome: 'zzz' }), 'received'); assert.equal(A.outcomeOf(null), 'received');
  assert.deepEqual(A.didParts({ replied: true, filed: { filed: 2, processing: 1 }, proposed: 'created', proposal: { state: 'pending' }, notified: true }).map(p => p.key), ['did.replied', 'did.filed', 'did.proposal.pending', 'did.notified']);
  assert.equal(A.didParts({ proposed: 'created' })[0].key, 'did.proposal.unknown');
  assert.deepEqual(A.didParts({ filed: { filed: 2, processing: 1 } })[0].vars, { n: 3 });
  assert.deepEqual(A.didParts({ shadow: true, would: ['reply', 'task'] }).map(p => p.key), ['would.reply', 'would.task']);
  assert.equal(A.didParts({ shadow: true, would: [] })[0].key, 'would.nothing');
  assert.equal(A.didParts({ drafted: true, draft: { state: 'rejected' } })[0].key, 'did.draft.rejected');
  assert.equal(A.didParts({ outcome: 'discarded' })[0].key, 'did.discarded'); assert.equal(A.didParts({})[0].key, 'did.received');
  assert.ok(A.canDecide({ can_decide: true, drafted: true, draft: { state: 'pending' } }) && !A.canDecide({ drafted: true, draft: { state: 'pending' } }), 'only when the server says this person may');
  assert.ok(!A.canDecide({ can_decide: true, drafted: true, draft: { state: 'sent' } }) && !A.canDecide({ can_decide: true, proposed: 'created' }) && !A.canDecide(null));
  const days = A.byDay(ITEMS, 'UTC');
  assert.deepEqual(days.map(d => [d.day, d.items.length]), [['2026-12-17', 2], ['2026-12-16', 1]]);
  assert.deepEqual(A.countFacts(AGENTS[0]), [{ outcome: 'replied', n: 3 }, { outcome: 'drafted', n: 1 }, { outcome: 'discarded', n: 2 }]);
  assert.equal(A.modeKey({ mode: 'live' }), 'live'); assert.equal(A.modeKey({ mode: 'dry_run' }), 'dry_run'); assert.equal(A.kindKey({ kind: 'x' }), 'profile');
  assert.equal(A.whenLabel(0), ''); assert.match(A.whenLabel(T0, new Date(T0 * 1000), 'en'), /\d/);
  for (const o of Object.keys(A.OUTCOME)) assert.ok(['ok', 'wait', 'bad', 'plain'].includes(A.OUTCOME[o].tone), o);
});

test('client: the agents view is three GETs; the only POSTs are the owner\'s existing draft decision, space:false throughout', async () => {
  const calls = [];
  const c = createClient({ transport: async (path, o) => { calls.push([path, o]); return {}; } });
  await c.agents(); await c.agentTimeline('profile:support', { outcome: 'pending', before: 12.5, limit: 50 }); await c.agentEntry('profile:support', 'a'.repeat(24));
  await c.draftAction('dabc123456789', 'approve'); await c.draftAction('dabc123456789', 'reject'); await c.draftAction('dabc123456789', 'delete-everything');
  assert.deepEqual(calls.map(([p, o]) => `${o.method || 'GET'} ${p}`), [
    'GET /v1/mail/agents', 'GET /v1/mail/agents/profile%3Asupport/timeline?outcome=pending&before=12.5&limit=50', `GET /v1/mail/agents/profile%3Asupport/entries/${'a'.repeat(24)}`,
    'POST /v1/mail/profiles-drafts/dabc123456789/approve', 'POST /v1/mail/profiles-drafts/dabc123456789/reject', 'POST /v1/mail/profiles-drafts/dabc123456789/reject']);
  assert.ok(calls.every(([, o]) => o.space === false));
});

test('screen: agents on the left, a timeline by day in the middle, an outcome in words and an icon, a needs-you mark, no compose and no delete', async () => {
  const { root, client } = await boot();
  assert.match(text(root), /The agents' mailboxes/);
  assert.match(text(root), /This is a record, not a mailbox/);
  const first = byClass(root, 'pm-ag')[0];
  assert.match(text(first), /Support/); assert.match(text(first), /Mail profile/); assert.match(text(first), /Live/); assert.match(text(first), /1 waiting for you/); assert.match(text(first), /3 replied/);
  assert.match(text(byClass(root, 'pm-ag')[1]), /Dry run/);
  assert.deepEqual(client.log[0], ['timeline', 'profile:support', { outcome: undefined, before: undefined, limit: 50 }]);
  const evs = byClass(root, 'pm-ag-ev');
  assert.equal(evs.length, 3);
  assert.match(text(evs[0]), /Reply drafts/); assert.match(text(evs[0]), /waits for your approval/); assert.match(text(evs[0]), /needs you/); assert.match(text(evs[0]), /sender\.example/);
  assert.match(text(evs[2]), /Set aside/); assert.match(text(evs[2]), /spam \(model\)/);
  assert.equal(byTag(root, 'h3').filter(h => /^\d{4}-\d\d-\d\d$/.test(h.textContent)).length, 2, 'two days');
  const controls = all(root, n => n.tagName === 'BUTTON' && !/pm-ag\b|pm-ag-ev|pm-fchip/.test(n.className)).map(b => text(b));      // what is left once the agent list, the events and the filters are set aside
  assert.ok(!controls.some(b => /compose|write|delete|move|archive|send|forward|new message/i.test(b)), 'no compose, delete, move, archive or send control: ' + controls.join('|'));
  assert.equal(controls.length, 0, 'nothing acts until an entry with a waiting draft is open');
});

test('screen: a filter asks the server again; the dry-run agent says nothing it shows was sent', async () => {
  const { root, client } = await boot();
  byText(root, 'Replied')[0].fire('click'); await tick(); await tick();
  assert.deepEqual(client.log.at(-1), ['timeline', 'profile:support', { outcome: 'replied', before: undefined, limit: 50 }]);
  assert.equal(byClass(root, 'pm-ag-ev').length, 1);
  assert.equal(byText(root, 'Replied')[0].attrs['aria-pressed'], 'true');
  byClass(root, 'pm-ag')[1].fire('click'); await tick(); await tick();
  assert.match(text(root), /runs as a dry run: nothing it shows here was sent or filed/);
  byText(root, 'Would have done')[0].fire('click'); await tick(); await tick();
  assert.equal(client.log.at(-1)[1], 'assistant:assistant');
});

test('screen: an entry shows what the agent did and the mail as plain text; hostile text stays text; approve asks first and calls the existing route', async () => {
  const { root, client, dom } = await boot();
  byClass(root, 'pm-ag-ev')[0].fire('click'); await tick(); await tick();
  const d = byClass(root, 'pm-ag-detail')[0];
  assert.match(text(d), /asks about widgets/); assert.match(text(d), /Tools used/); assert.match(text(d), /repo_search/); assert.match(text(d), /Thanks, we will look\./);
  assert.match(text(d), /plain text only: no formatting, no images, no links|plain text only/);
  assert.ok(text(d).includes(EVIL), 'the mail is shown as the text it is (nothing was interpreted)');
  assert.equal(all(d, n => ['IMG', 'SCRIPT', 'IFRAME', 'A'].includes(n.tagName)).length, 0, 'no image, script, frame or link in the entry');
  assert.ok(text(d).includes('<b>Hi</b>'), 'a subject with tags is text');
  let asked = 0;
  dom.win.confirm = () => { asked += 1; return false; };
  byText(d, 'Approve and send')[0].fire('click'); await tick();
  assert.equal(asked, 1); assert.ok(!client.log.some(l => l[0] === 'draft'), 'declined: nothing was sent');
  dom.win.confirm = () => true;
  byText(root, 'Approve and send')[0].fire('click'); await tick(); await tick(); await tick();
  assert.deepEqual(client.log.find(l => l[0] === 'draft'), ['draft', 'dabc123456789', 'approve']);
  byText(root, 'Reject')[0].fire('click'); await tick(); await tick(); await tick();
  assert.deepEqual(client.log.filter(l => l[0] === 'draft').at(-1), ['draft', 'dabc123456789', 'reject']);
});

test('screen: no buttons to decide on a draft that is not waiting; a message that is gone and a missing key file are said plainly', async () => {
  const sent = { ...ENTRY, can_decide: true, drafted: true, pending: false, draft: { id: 'dabc123456789', state: 'sent' }, message: { available: false, gone: true }, summary: '', texts_kept: false, reply_text: '' };
  const { root } = await boot({ agentEntry: async () => sent });
  byClass(root, 'pm-ag-ev')[0].fire('click'); await tick(); await tick();
  assert.equal(byText(root, 'Approve and send').length, 0); assert.equal(byText(root, 'Reject').length, 0);
  assert.match(text(root), /no longer in the mailbox/); assert.match(text(root), /not kept on this server/);
});

test('screen: a person who may not decide (an administrator who is not a profile owner) sees the draft but no buttons', async () => {
  const { root } = await boot({ agentEntry: async () => ({ ...ENTRY, can_decide: false }) });
  byClass(root, 'pm-ag-ev')[0].fire('click'); await tick(); await tick();
  assert.match(text(root), /Thanks, we will look/); assert.equal(byText(root, 'Approve and send').length, 0); assert.equal(byText(root, 'Reject').length, 0);
});

test('screen: loading, empty and error states; no agents says so; another person\'s agent is the same plain error', async () => {
  const dom = fakeDom(); const root = dom.doc.createElement('div');
  mountAgents(root, { client: fake(), t: tt, doc: dom.doc, win: dom.win });
  assert.equal(byClass(root, 'spinner').length, 1);
  await tick(); await tick(); await tick();
  const e1 = await boot({ agents: async () => { throw E(404, 'mail.no_agents'); } });
  assert.match(text(byClass(e1.root, 'pm-error')[0]), /There is no agent mailbox to show/);
  const e2 = await boot({ agentTimeline: async () => ({ items: [], next_before: null }) });
  assert.match(text(e2.root), /Nothing handled yet/);
  const e3 = await boot({ agentTimeline: async () => { throw E(500, 'mail.x'); } });
  assert.match(text(byClass(e3.root, 'pm-error')[0]), /could not be loaded/);
  const e4 = await boot({ agentEntry: async () => { throw E(404, 'mail.no_agents'); } });
  byClass(e4.root, 'pm-ag-ev')[0].fire('click'); await tick(); await tick();
  assert.match(text(byClass(e4.root, 'pm-ag-detail')[0]), /There is no agent mailbox to show/);
});

test('strings: every key of the agents screen exists in English and Italian with the same placeholders; no plural-looking key', () => {
  const src = read('../js/mail/agents-ui.js');
  const keys = new Set([...src.matchAll(/\bt\('(tab\.posta\.ag\.[a-z_.]+)'/g)].map(m => m[1]));
  assert.ok(keys.size > 25);
  for (const k of keys) { assert.ok(k in EN, `en: ${k}`); assert.ok(k in IT, `it: ${k}`); }
  const dyn = { 'tab.posta.ag.kind': ['profile', 'assistant', 'intake', 'agent'], 'tab.posta.ag.mode': ['live', 'dry_run'], 'tab.posta.ag.mode_hint': ['live', 'dry_run'],
    'tab.posta.ag.filter': A.FILTERS.map(f => f || 'all'), 'tab.posta.ag.outcome': Object.keys(A.OUTCOME),
    'tab.posta.ag.would': ['reply', 'task', 'notify', 'archive', 'propose', 'nothing'], 'tab.posta.ag.did': ['replied', 'filed', 'task', 'notified', 'discarded', 'deferred', 'failed', 'received', 'draft.pending', 'draft.sent', 'draft.rejected', 'draft.expired', 'proposal.pending', 'proposal.approved', 'proposal.executed', 'proposal.failed', 'proposal.denied', 'proposal.expired', 'proposal.unknown'],
    'tab.posta.ag.f': ['time', 'from', 'to', 'subject', 'date', 'kind', 'mode', 'actions', 'tools', 'denied', 'reason', 'task', 'warning', 'error'], 'tab.posta.ag.error': ['generic', 'no_agents', 'person_only', 'rate', 'disabled'] };
  for (const [p, names] of Object.entries(dyn)) for (const n of names) { assert.ok(`${p}.${n}` in EN, `en: ${p}.${n}`); assert.ok(`${p}.${n}` in IT, `it: ${p}.${n}`); }
  const mine = o => Object.keys(o).filter(k => k.startsWith('tab.posta.ag.'));
  for (const k of mine(EN)) { assert.ok(k in IT, k); assert.equal((String(EN[k]).match(/\{\w+\}/g) || []).sort().join(), (String(IT[k]).match(/\{\w+\}/g) || []).sort().join(), k); assert.ok(!/_(one|other|many|few|zero|two)$/.test(k), k); }
});

test('sources: the agents screen has no innerHTML, no link element, no frame, no verb; the client names the only two writes', () => {
  for (const f of ['agents-ui.js', 'agents-model.js']) {
    const src = read(`../js/mail/${f}`).replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
    assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML|eval\(|new Function|localStorage|sessionStorage|createElement\('(a|iframe|img|script)'\)|el\('(a|iframe|img|script)'/.test(src), f);
    assert.ok(!/method:\s*'(POST|PUT|PATCH|DELETE)'/.test(src), f);
  }
});
