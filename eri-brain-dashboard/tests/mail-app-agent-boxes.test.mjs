// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client, the agents' mailboxes: the list, the timeline per agent, one entry with the mail as text, the approval queue.
// It needs no server switch; an install with no agent mailbox gets the empty state. Pure builders on the real en and it catalogs, the
// controller on the demo source with spies, the live source on a fake transport. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { agentBoxesHtml, createAgentBoxes, agentBannerHtml } from '../js/mail-app/agent-boxes.js';
import { createSource } from '../js/mail-app/source.js';
import { createClient } from '../js/mail/client.js';
import { FILTERS } from '../js/mail/agents-model.js';

const EVIL = '<img src=x onerror=alert(1)><script>alert(1)</script>';
const tick = () => new Promise(r => setTimeout(r, 5));
const settle = async () => { for (let i = 0; i < 30; i++) await tick(); };

function hostFake() {
  const handlers = {};
  const host = { innerHTML: '', addEventListener: (t, fn) => (handlers[t] ||= []).push(fn) };
  const click = ds => { const el = { dataset: ds, getAttribute: () => null }; for (const fn of handlers.click || []) fn({ target: { closest: s => (s === 'button' ? el : null) } }); };
  return { host, click };
}

async function setup(wrap = s => s, over = {}) {
  const source = wrap(createSource({ demo: true }));
  const toasts = [];
  const x = hostFake();
  const accounts = await source.accounts();
  const ctl = createAgentBoxes(x.host, { source, h: makeH(), lang: 'en', accounts: () => accounts, hidden: () => false, toast: t => toasts.push(t), ...over });
  await ctl.show(); await settle();
  return { ...x, ctl, source, toasts };
}

const ST = (over = {}) => ({ loading: false, error: '', agents: [{ id: 'assistant:x', kind: 'assistant', label: EVIL, address: 'bot@home.example', account: 'x', mode: 'dry_run', pending: 1, unread: 3, last_ts: 1800000000, counts: { replied: 2, shadow: 1 } }],
  agent: 'assistant:x', filter: '', items: [], next: null, listLoading: false, listError: false, open: null, queue: [], ...over });

test('the page renders in en and it with no missing key: every filter, outcome, kind and entry state', () => {
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    const items = ['replied', 'drafted', 'filed', 'proposed', 'task', 'notified', 'received', 'discarded', 'deferred', 'failed', 'shadow']
      .map((o, i) => ({ id: String(i).padStart(24, '0'), ts: 1800000000 - i, outcome: o, shadow: o === 'shadow', would: o === 'shadow' ? ['reply', 'task', 'notify', 'archive', 'propose'] : [], replied: o === 'replied',
        drafted: o === 'drafted', draft: o === 'drafted' ? { id: 'd1', state: 'pending' } : undefined, pending: o === 'drafted', filed: o === 'filed' ? { a: 2 } : {}, proposed: o === 'proposed', proposal: { state: 'executed' }, task: o === 'task', notified: o === 'notified', from_domain: 'a.example', category: 'x' }));
    const html = agentBoxesHtml(h, ST({ items, queue: [{ id: 'q', agent: 'assistant:x', agentLabel: 'Bot', ts: 1800000000, from_domain: 'a.example' }] }), { now: new Date(1800000500 * 1000), lang });
    for (const f of FILTERS) assert.ok(html.includes(`data-value="${f}"`), f);
    const open = ST({ items, open: { id: items[1].id, agent: 'assistant:x', data: { ...items[1], can_decide: true, reply_text: 'Hi', summary: 'S', texts_kept: true, message: { available: true, from: 'a', to: 'b', subject: 's', date: 'd', text: 't', attachments: ['f.pdf'] }, reason: 'r' }, confirm: false } });
    assert.ok(agentBoxesHtml(h, open, { lang }).includes('data-agb="approve"'));
  }
});

test('mail text and names are escaped, and «hide» masks addresses, domains, reasons and every text before markup', () => {
  const h = makeH();
  const e = { id: 'a'.repeat(24), ts: 1800000000, outcome: 'drafted', drafted: true, draft: { id: 'd', state: 'pending' }, pending: true, from_domain: 'secret-corp.example', reason: 'because-secret', can_decide: true,
    reply_text: 'reply-secret', summary: 'summary-secret', texts_kept: true, message: { available: true, from: 'boss-secret', to: 'to-secret', subject: 'subj-secret', date: '2026-12-01', text: EVIL + 'text-secret', attachments: ['att-secret.pdf'] } };
  const st = ST({ items: [e], open: { id: e.id, agent: 'assistant:x', data: e, confirm: false }, queue: [{ id: e.id, agent: 'assistant:x', agentLabel: 'Bot', ts: 1800000000, from_domain: 'secret-corp.example' }] });
  const open = agentBoxesHtml(h, st, {});
  assert.ok(!open.includes('<img') && !open.includes('<script') && open.includes('&lt;img'));
  const masked = agentBoxesHtml(h, st, { hidden: true });
  for (const s of ['secret-corp.example', 'because-secret', 'reply-secret', 'summary-secret', 'boss-secret', 'to-secret', 'subj-secret', 'text-secret', 'att-secret', 'bot@home.example']) assert.ok(!masked.includes(s), s);
  assert.ok(masked.includes('••••••'));
});

test('no agent mailbox is an empty state, not an error; a real failure is an error', async () => {
  const none = await setup(s => ({ ...s, agents: { ...s.agents, list: async () => { const e = new Error('none'); e.status = 404; e.code = 'mail.no_agents'; throw e; } } }));
  assert.ok(none.host.innerHTML.includes('No agent mailbox yet') && !none.host.innerHTML.includes('role="alert"'));
  const bad = await setup(s => ({ ...s, agents: { ...s.agents, list: async () => { const e = new Error('x'); e.status = 500; throw e; } } }));
  assert.ok(bad.host.innerHTML.includes('role="alert"') && !bad.host.innerHTML.includes('No agent mailbox yet'));
});

test('demo: two agents with their counts, mode, unread and last activity; the dry run says nothing left', async () => {
  const w = await setup();
  const html = w.host.innerHTML;
  assert.ok(html.includes('Support') && html.includes('Assistant') && html.includes('Dry run') && html.includes('Live'));
  assert.ok(html.includes('1 waiting for you') && html.includes('Last activity'));
  w.click({ agb: 'agent', id: 'assistant:demo-agent' }); await settle();
  assert.ok(w.host.innerHTML.includes('Would have replied') && w.host.innerHTML.includes('nothing it shows here was sent or filed'));
});

test('the filters ask the timeline for that outcome; an entry opens with the mail as text and closes again', async () => {
  const asked = [];
  const w = await setup(s => ({ ...s, agents: { ...s.agents, timeline: async (a, p) => { asked.push([a, p.outcome]); return s.agents.timeline(a, p); } } }));
  w.click({ agb: 'filter', value: 'replied' }); await settle();
  assert.deepEqual(asked.at(-1), ['profile:support', 'replied']);
  assert.ok(w.host.innerHTML.includes('Replied to the sender') && !w.host.innerHTML.includes('Needs approval</b>'));
  w.click({ agb: 'filter', value: 'failed' }); await settle();
  assert.ok(w.host.innerHTML.includes('Nothing matches this filter'));
  w.click({ agb: 'filter', value: '' }); await settle();
  w.click({ agb: 'entry', id: 'b'.repeat(24) }); await settle();
  assert.ok(w.host.innerHTML.includes('The mail it received') && w.host.innerHTML.includes('the parcel left yesterday') && w.host.innerHTML.includes('no images, no links'));
  w.click({ agb: 'entry', id: 'b'.repeat(24) }); await settle();
  assert.ok(!w.host.innerHTML.includes('The mail it received'));
});

test('approving a waiting reply asks twice and calls the existing route once; rejecting asks once; nothing else writes', async () => {
  const calls = [];
  const w = await setup(s => ({ ...s, agents: { ...s.agents, decide: async (id, a) => { calls.push([id, a]); return s.agents.decide(id, a); } } }));
  assert.ok(w.host.innerHTML.includes('Replies waiting for your approval') && w.host.innerHTML.includes('data-agb="queue"'));
  w.click({ agb: 'queue', agent: 'profile:support', id: 'a'.repeat(24) }); await settle();
  assert.ok(w.host.innerHTML.includes('data-agb="approve"') && w.host.innerHTML.includes('thank you for your message'));
  w.click({ agb: 'approve' }); await settle();
  assert.ok(w.host.innerHTML.includes('Send this reply now?') && calls.length === 0);
  w.click({ agb: 'approve-no' }); await settle();
  assert.equal(calls.length, 0);
  w.click({ agb: 'approve' }); w.click({ agb: 'approve-yes' }); await settle();
  assert.deepEqual(calls, [['dabc123456789', 'approve']]);
  assert.ok(w.toasts.some(t => t.includes('sent')) && w.host.innerHTML.includes('No agent is waiting for you'));
});

test('a reply the person may not decide shows no buttons, only why', async () => {
  const w = await setup(s => ({ ...s, agents: { ...s.agents, entry: async (a, id) => ({ ...(await s.agents.entry(a, id)), can_decide: false }) } }));
  w.click({ agb: 'queue', agent: 'profile:support', id: 'a'.repeat(24) }); await settle();
  assert.ok(!w.host.innerHTML.includes('data-agb="approve"') && w.host.innerHTML.includes('Only the owner of this agent'));
});

test('the live source: the timeline route, no switch needed (the AI features answer is never asked)', async () => {
  const seen = [];
  const source = createSource({ demo: false, client: createClient({ transport: async path => { seen.push(path); return { agents: [], items: [] }; } }) });
  await source.agents.list(); await source.agents.timeline('assistant:eri', { outcome: 'replied', limit: 50 });
  assert.ok(seen.some(p => p.includes('/agents/assistant%3Aeri/timeline') && p.includes('outcome=replied')));
  assert.ok(!seen.some(p => p.includes('/ai/')));
});

test('an agent mailbox the person can open has an «open» button that hands the id to the page; with none it shows no button', async () => {
  const opened = [];
  const w = await setup(s => s, { openMailbox: id => opened.push(id) });
  assert.ok(!w.host.innerHTML.includes('data-agb="open-box"'), 'the first agent (a profile) has no mailbox in the list');
  assert.ok(w.host.innerHTML.includes('2 unread'), 'the unread count of the assistant mailbox comes from the account');
  w.click({ agb: 'agent', id: 'assistant:demo-agent' }); await settle();
  assert.ok(w.host.innerHTML.includes('data-agb="open-box"') && w.host.innerHTML.includes('Open the mailbox (read only)'));
  w.click({ agb: 'open-box' });
  assert.deepEqual(opened, ['demo-agent']);
  const none = await setup(s => s);
  assert.ok(!none.host.innerHTML.includes('data-agb="open-box"'), 'without a handler there is no button');
});

test('the banner over an agent mailbox says it is read only and the way back; the demo list shows the mailbox only when picked', async () => {
  for (const lang of ['en', 'it']) {
    const html = agentBannerHtml(makeH(lang), { id: 'demo-agent', label: EVIL });
    assert.ok(html.includes('data-act="reset-filters"') && html.includes('role="status"') && !html.includes('<img'));
  }
  const src = createSource({ demo: true });
  const all = await src.list({ folder: 'inbox' });
  assert.ok(all.items.length && !all.items.some(r => r.mailbox === 'demo-agent'));
  const one = await src.list({ folder: 'inbox', account: 'demo-agent' });
  assert.ok(one.items.length === 2 && one.items.every(r => r.mailbox === 'demo-agent'));
  assert.ok((await src.thread('demo-agent', 'tg1')).messages.length);
});
