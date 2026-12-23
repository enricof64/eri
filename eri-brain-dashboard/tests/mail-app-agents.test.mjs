// SPDX-License-Identifier: MPL-2.0
// ERI Mail new web client, the agents page and Explain (M6): pure builders on the real en and it catalogs, the controller on the demo
// source with spies (agents only PROPOSE; approving needs a second confirmation; a rule is created switched off), the live source on a fake
// transport (both screens are off unless the server says so), invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_mail-app-h.mjs';
import { agentsPageHtml, createAgents } from '../js/mail-app/agents.js';
import { explainHtml, warningText, verdictLabel } from '../js/mail-app/explain.js';
import { readingHtml } from '../js/mail-app/reading.js';
import { createSource } from '../js/mail-app/source.js';
import { createClient } from '../js/mail/client.js';
import { ACCOUNTS, thread } from '../js/mail-app/fixtures.js';

const EVIL = '<img src=x onerror=alert(1)><script>alert(1)</script>';
const tick = () => new Promise(r => setTimeout(r, 5));
const settle = async () => { for (let i = 0; i < 30; i++) await tick(); };

const PROPS = {
  triage: [{ id: 'm1', label: 'needs_reply', confidence: 0.91, reason: EVIL, layer: 2, signals: [], from_name: EVIL, domain: 'friends.example', ts: 1800000000 },
           { id: 'm2', label: 'phishing_suspected', confidence: 0.95, reason: 'failed authentication', layer: 1, signals: ['auth_fail'], from_name: 'Bank', domain: 'bank-secure.example', ts: 1800000100 }],
  screens: [{ id: 'sabc', sender: 'news@promo.example', name: 'Promo News', count: 4, label: 'newsletter', evidence: ['e1'], relationship_known: false, rule: { name: 'Screen', when: {}, then: [] } }],
  kept: true,
};
const MSG = { kind: 'message', id: 'm1', never_acted: true, verdict: { label: 'needs_reply', confidence: 0.91, reason: 'asks to confirm a time', layer: 2 },
  factors: [{ code: 'steering', source: 'content' }, { code: 'weird_future_code' }], rule: 'clamp_steering', facts: [{ kind: 'time', value: '15:30', quote: 'Can you confirm at 15:30?' }],
  summary: 'Alice asks you to confirm a meeting.', citations: ['Can you confirm at 15:30?'], warnings: ['unverified:17:00', 'some_future_warning'] };

test('both pages render in en and it with no missing key, every code the server can send included', () => {
  for (const lang of ['en', 'it']) {
    const h = makeH(lang);
    const st = { boxes: ACCOUNTS.filter(a => a.owner_kind !== 'agent'), mailbox: ACCOUNTS[0].id, loading: false, error: '', props: PROPS, audit: { items: [{ kind: 'screen', target: 'sabc1234567', decision: 'accepted', ts: 1800000000 }, { kind: 'triage', target: 'm1', decision: 'dismissed', ts: 1800000000 }] },
      drafts: [{ id: 'a'.repeat(24), agent: 'profile:support', agentLabel: 'Support', ts: 1800000000, from_domain: 'client.example' }], draftsState: 'ok', review: null, explain: { key: 'message:m1', data: MSG }, scanning: false, scanNote: '' };
    const html = agentsPageHtml(h, st, { now: new Date(1800000500 * 1000), lang });
    assert.ok(html.includes('data-ag="scan"') && html.includes('data-ag="screen-create"') && html.includes('data-ag="review"') && html.includes('ma-explain'));
    for (const label of ['needs_reply', 'important', 'phishing_suspected', 'newsletter', 'updates', 'promotions', 'fyi']) assert.ok(verdictLabel(h, label));
    for (const code of ['auth_fail', 'reply_mismatch', 'lure', 'bulk', 'known', 'steering', 'min_count', 'all_bulk', 'never_answered', 'not_contact'])
      for (const rule of ['phish_auth_lure', 'phish_reply_lure', 'clamp_steering', 'clamp_bulk', 'clamp_known', '']) {
        const ex = explainHtml(h, { data: { ...MSG, factors: [{ code, n: 3 }], rule } });
        assert.ok(ex.includes('ma-explain'));
      }
    for (const w of ['model_not_local', 'ai_off', 'model_unavailable', 'no_citation', 'quote_not_in_message', 'relationship_not_wired', 'unverified:9 EUR']) assert.ok(warningText(h, w), w);
    assert.equal(warningText(h, 'nonsense'), '');
    assert.ok(explainHtml(h, { loading: true }).includes('role="status"') && explainHtml(h, { error: true }).includes('role="alert"'));
    const scr = explainHtml(h, { data: { kind: 'screen', id: 'sabc', label: 'newsletter', count: 4, factors: [{ code: 'min_count', n: 4 }, { code: 'all_bulk' }], evidence: ['a', 'b'], warnings: ['relationship_not_wired'], facts: [] } });
    assert.ok(scr.includes('2') && scr.includes('ma-ex-warn'));
  }
});

test('mail text is always escaped and «hide» masks names, reasons, quotations and figures', () => {
  const h = makeH();
  const st = { boxes: [ACCOUNTS[0]], mailbox: ACCOUNTS[0].id, loading: false, error: '', props: PROPS, audit: null, drafts: [], draftsState: 'ok', review: null, explain: { key: 'message:m1', data: { ...MSG, summary: EVIL, citations: [EVIL] } }, scanNote: '' };
  const open = agentsPageHtml(h, st, {});
  assert.ok(!open.includes('<img') && !open.includes('<script') && open.includes('&lt;img'));
  const masked = agentsPageHtml(h, st, { hidden: true });
  for (const s of ['friends.example', 'news@promo.example', 'Promo News', 'Can you confirm at 15:30?', '15:30', 'asks to confirm a time', 'Alice asks']) assert.ok(!masked.includes(s), s);
  assert.ok(masked.includes('••••••'));
});

test('the explain panel: evidence first, the sentence only when the server kept it, never an action button', () => {
  const h = makeH();
  const ok = explainHtml(h, { data: { ...MSG, warnings: [] } });
  assert.ok(ok.includes('Alice asks you to confirm') && ok.includes('<blockquote>Can you confirm at 15:30?</blockquote>') && ok.includes('ERI did nothing with this message'));
  assert.ok(ok.includes('trusted') && ok.includes('Fixed rule applied') && !ok.includes('weird_future_code'));
  assert.ok(!/data-(ag|read-act)=/.test(ok));
  const none = explainHtml(h, { data: { ...MSG, summary: null, citations: [], warnings: ['unverified:17:00'] } });
  assert.ok(!none.includes('In plain words') && none.includes('No sentence is shown') && none.includes('17:00'));
  const cloud = explainHtml(h, { data: { ...MSG, summary: null, citations: [], warnings: ['model_not_local'] } });
  assert.ok(cloud.includes('not local') && !cloud.includes('No sentence is shown'));
  assert.ok(explainHtml(h, { data: { kind: 'message', id: 'x', verdict: null, factors: [], facts: [], warnings: [] } }).includes('has not given this message a label'));
});

test('the reading pane gets an Explain button only when the server switched it on', () => {
  const h = makeH();
  const t = { ...thread('demo-gmail', 't1', Date.now()), mailbox: 'demo-gmail', extractions: [] };
  const base = { open: new Set(), hidden: false, lang: 'en', now: new Date(), viewMode: {}, remote: { once: new Set(), always: new Set() }, htmlUrl: () => '' };
  assert.ok(!readingHtml(h, t, { ...base, caps: {} }).includes('data-read-act="explain"'));
  assert.ok(readingHtml(h, t, { ...base, caps: { explain: true } }).includes('data-read-act="explain"'));
  assert.ok(readingHtml(h, t, { ...base, caps: { explain: true }, explain: { key: 'k', loading: true } }).includes('ma-explain'));
});

function hostFake() {
  const handlers = {};
  const host = { innerHTML: '', addEventListener: (t, fn) => (handlers[t] ||= []).push(fn), querySelector: () => null };
  const click = ds => { const el = { dataset: ds, getAttribute: () => null }; for (const fn of handlers.click || []) fn({ target: { closest: s => (s === 'button' ? el : null) } }); };
  const change = (sel, value) => { for (const fn of handlers.change || []) fn({ target: { value, matches: s => s === sel } }); };
  return { host, click, change };
}

async function setup(wrap = s => s) {
  const base = createSource({ demo: true });
  const source = wrap(base);
  const toasts = [];
  const x = hostFake();
  const accounts = await source.accounts();
  const ctl = createAgents(x.host, { source, h: makeH(), win: {}, lang: 'en', accounts: () => accounts, hidden: () => false, toast: t => toasts.push(t) });
  await ctl.show(); await settle();
  return { ...x, ctl, source, toasts };
}

test('page: suggestions, a sender to screen, a reply waiting; decide and explain; the audit trail is ids only', async () => {
  const w = await setup();
  assert.ok(w.host.innerHTML.includes('Needs a reply') && w.host.innerHTML.includes('Promo News') && w.host.innerHTML.includes('Support'));
  w.click({ ag: 'explain', kind: 'message', id: 'demo-m1' }); await settle();
  assert.ok(w.host.innerHTML.includes('In plain words') && w.host.innerHTML.includes('Alice asks you to confirm'));
  w.click({ ag: 'explain', kind: 'message', id: 'demo-m1' }); await settle();
  assert.ok(!w.host.innerHTML.includes('In plain words'), 'a second tap closes it');
  w.click({ ag: 'decide', kind: 'triage', id: 'demo-m1', decision: 'dismissed' }); await settle();
  assert.ok(!w.host.innerHTML.includes('Needs a reply</b>') && w.host.innerHTML.includes('What you decided') && w.host.innerHTML.includes('Suggestion demo-m1: dismissed'));
  assert.ok(w.host.innerHTML.includes('Ids only'));
});

test('a screening rule is created switched off and the choice is recorded; nothing runs', async () => {
  const w = await setup();
  w.click({ ag: 'screen-create', id: 'sdemo00000000001' }); await settle();
  const rules = await w.source.rules.list('demo-gmail');
  const made = rules.find(r => r.name === 'Screen news@promo.example');
  assert.ok(made && made.enabled === false && made.previewed === false);
  assert.ok(w.toasts.some(t => t.includes('switched off')));
  assert.ok(!w.host.innerHTML.includes('data-ag="screen-create"') && w.host.innerHTML.includes('Screening sdemo000: accepted'));
});

test('an agent reply: review shows text only, approving asks twice, rejecting asks once, a non-owner cannot decide', async () => {
  const calls = [];
  const w = await setup(s => ({ ...s, agents: { ...s.agents, decide: async (id, a) => { calls.push([id, a]); return s.agents.decide(id, a); } } }));
  w.click({ ag: 'review', agent: 'profile:support', id: 'a'.repeat(24) }); await settle();
  assert.ok(w.host.innerHTML.includes('the export button does nothing') && w.host.innerHTML.includes('thank you for your message'));
  w.click({ ag: 'approve' }); await settle();
  assert.deepEqual(calls, [], 'the first tap only asks');
  assert.ok(w.host.innerHTML.includes('Send this reply now?') && w.host.innerHTML.includes('data-ag="approve-yes"'));
  w.click({ ag: 'approve-no' }); await settle();
  assert.deepEqual(calls, []);
  w.click({ ag: 'approve' }); w.click({ ag: 'approve-yes' }); await settle();
  assert.deepEqual(calls, [['dabc123456789', 'approve']]);
  assert.ok(w.toasts.includes('Reply approved.') && w.host.innerHTML.includes('No agent is waiting'));

  const r = await setup(s => ({ ...s, agents: { ...s.agents, decide: async (id, a) => { calls.push([id, a]); return s.agents.decide(id, a); } } }));
  r.click({ ag: 'review', agent: 'profile:support', id: 'a'.repeat(24) }); await settle();
  r.click({ ag: 'reject' }); await settle();
  assert.deepEqual(calls.slice(1), [['dabc123456789', 'reject']]);

  const n = await setup(s => ({ ...s, agents: { ...s.agents, entry: async (...a) => ({ ...(await s.agents.entry(...a)), can_decide: false }) } }));
  n.click({ ag: 'review', agent: 'profile:support', id: 'a'.repeat(24) }); await settle();
  assert.ok(!n.host.innerHTML.includes('data-ag="approve"') && n.host.innerHTML.includes('Only the owner of this agent'));
});

test('scan sends at most 25 message ids to the server, nothing else', async () => {
  let sent = null;
  const w = await setup(s => ({ ...s, ai: { ...s.ai, refresh: async (m, ids) => { sent = [m, ids]; return s.ai.refresh(m, ids); } } }));
  w.click({ ag: 'scan' }); await settle();
  assert.equal(sent[0], 'demo-gmail');
  assert.ok(sent[1].length > 0 && sent[1].length <= 25 && sent[1].every(i => typeof i === 'string'));
  assert.ok(w.host.innerHTML.includes('Looked at 5 messages.'));
});

test('live source: both screens are off unless the server says so; paths and bodies are the contract', async () => {
  const seen = [];
  const mk = answers => createSource({ demo: false, client: createClient({ transport: async (path, opts) => { seen.push([path, opts.method || 'GET', opts.body]); const a = answers[path]; if (a instanceof Error) throw a; return a || {}; } }) });
  const off = mk({ '/v1/mail/ai/features': Object.assign(new Error('x'), { status: 404 }) });
  assert.deepEqual(await off.features(), { agentsPage: false, explain: false, filing: false });
  assert.deepEqual(await mk({ '/v1/mail/ai/features': { agents_page: false, explain: false } }).features(), { agentsPage: false, explain: false, filing: false });
  const on = mk({ '/v1/mail/ai/features': { agents_page: true, explain: true } });
  assert.deepEqual(await on.features(), { agentsPage: true, explain: true, filing: false });
  seen.length = 0;
  await on.ai.proposals('gmail-a1'); await on.ai.refresh('gmail-a1', ['m1']); await on.ai.decide('gmail-a1', { kind: 'screen', target: 's1', decision: 'dismissed' });
  await on.ai.audit('gmail-a1'); await on.ai.explain('gmail-a1', { kind: 'message', id: 'm1' }); await on.agents.decide('d1', 'approve');
  assert.deepEqual(seen.map(s => s.slice(0, 2)), [['/v1/mail/mailboxes/gmail-a1/ai/proposals', 'GET'], ['/v1/mail/mailboxes/gmail-a1/ai/proposals/refresh', 'POST'], ['/v1/mail/mailboxes/gmail-a1/ai/decisions', 'POST'],
    ['/v1/mail/mailboxes/gmail-a1/ai/audit', 'GET'], ['/v1/mail/mailboxes/gmail-a1/ai/explain', 'POST'], ['/v1/mail/profiles-drafts/d1/approve', 'POST']]);
  assert.deepEqual(seen[1][2], { message_ids: ['m1'] });
  assert.ok(!seen.some(s => /delete|send|move/i.test(s[0])));
});

test('the app module loads (imports resolve, no syntax error)', async () => {
  const m = await import('../js/mail-app/app.js');
  assert.equal(typeof m.mount, 'function');
});
