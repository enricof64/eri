// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the data SOURCE: the one interface the screens call, with two backends.
 *
 *   · live: the HTTP contract of brain-assist under `/assist/v1/mail/…` through `js/mail/client.js`. Today that is one call
 *     per mailbox, so the unified inbox is a client-side fan-out with a composite cursor (`{ [mailbox]: cursor }`). When the
 *     mail core publishes a cross-mailbox list/search route (docs/dev/eri-mail-core-contract.md) only `list` and `search` of
 *     this file change: the screens do not know.
 *   · demo: invented fixtures, in memory, only on localhost with `?mail-demo=1` (never in production).
 *
 * Methods (all async, all take an optional AbortSignal in `opts.signal`):
 *   capabilities() · accounts() · list({folder, account, cursor, unread}) · thread(mailbox, id, {quotes}) · act(mailbox, ops)
 *   · undo(mailbox, undoId) · search(parsed, {cursor}) — a later PR.
 */
import { items as demoItems, thread as demoThread, ACCOUNTS } from './fixtures.js';
import { createClient, htmlUrl } from '../mail/client.js';
import { parse, matches, serialize } from './query.js';
import { toRows } from './model.js';
import { outcomeOf } from './sync.js';

export function demoAllowed(loc = (typeof location !== 'undefined' ? location : null)) {
  if (!loc) return false;
  const local = /^(localhost|127\.0\.0\.1|\[::1\])$/.test(loc.hostname);
  return local && /[?&]mail-demo=1\b/.test(loc.search || '');
}

/** The role the provider's folders are asked for (`GET …/folders` says `{ id, role }`); the list route takes the folder's own id. */
const ROLE = { inbox: 'inbox', sent: 'sent', drafts: 'drafts', archive: 'archive', spam: 'spam', trash: 'trash', starred: 'starred' };
/** `is:` values the server understands (query.py: only `is:unread`); the rest of the operators it ignores or reads as words. */
const SERVER_OPS = new Set(['from', 'to', 'subject', 'in', 'label', 'has', 'before', 'after']);
const LIMIT = 30;

function liveSource(client) {
  const norm = (m, it) => ({ ...it, mailbox: m });
  const roles = new Map();                                   // mailbox → Promise of its folders, asked once
  async function container(mailbox, folder, opts) {
    if (folder === 'inbox') return 'INBOX';
    if (!roles.has(mailbox)) roles.set(mailbox, client.folders(mailbox, opts).then(d => d.containers || []).catch(() => { roles.delete(mailbox); return []; }));
    const f = (await roles.get(mailbox)).find(x => x.role === ROLE[folder]);
    return f ? f.id : '';                                   // '' = this account has no such folder: it is skipped, not an error
  }
  return {
    mode: 'live',
    /** Microsoft sign-in with the device code: the person's own routes of the Brain API, never a token in the browser. */
    microsoft: (() => {
      const call = async (suffix, opts) => { const { api } = await import('../api.js'); const { getMe } = await import('../settings/core.js'); const me = await getMe(); return api(`/v1/users/${encodeURIComponent(me.user_id)}/microsoft${suffix}`, { space: false, ...opts }); };
      return { status: () => call(''), start: () => call('/device/start', { body: { features: ['mail_imap'] } }), poll: flow => call('/device/poll', { body: { flow } }) };
    })(),
    htmlUrl: (mailbox, mid) => htmlUrl(mailbox, mid),
    /** The provider's folders (Gmail: labels) of one mailbox, as `{ id, name, role, kind }`. */
    async folders(mailbox, opts) { return ((await client.folders(mailbox, opts)).containers || []).map(c => ({ id: c.id, name: c.name || c.id, role: c.role || 'none', kind: c.kind || 'folder' })); },
    capabilities: () => ({ unified: false, snooze: false, remoteProxy: false, savedSearches: false, compose: false, ai: false }),
    async accounts(opts) {
      const d = await client.mailboxes(opts);
      return (d.mailboxes || []).filter(m => m.supported !== false).map((m, i) => ({
        id: m.id, label: m.label || m.address || m.id, letter: String(m.label || m.address || '?').slice(0, 1).toUpperCase(), color: (i % 4) + 1,
        kind: m.kind || m.provider || 'imap', address: m.address || '', mode: m.mode || 'live', unread: m.unread || 0, state: m.state || 'ok',
        owner_kind: m.owner_kind, health: (m.status && m.status.health) || null, write: m.write || {}, send: m.send || null, copy_modes: m.copy_modes, usedBytes: m.used_bytes || 0, backfill: m.job ? { done: m.job.done || 0, total: m.job.total || 0, paused: m.job.state === 'paused' } : null,
        audience: m.audience, depth: m.depth, mode_note: m.mode_note, live_note: m.live_note,
        lastSync: (m.status && m.status.last_sync) || 0, index: (m.status && m.status.index) || null }));
    },
    /** «Sync now»: ask the provider for what is new, one call per mailbox that keeps a copy. Never throws: one outcome per id. */
    async sync(ids, opts) {
      return Promise.all(ids.map(async id => { try { return { id, outcome: outcomeOf((await client.sync(id, opts)).status) }; } catch (e) { return { id, outcome: outcomeOf(null, e) }; } }));
    },
    async list({ folder = 'inbox', account = '', cursor = null, unread = false, accounts = [] } = {}, opts) {
      // an archive imported from a file (kind `file`) is looked at on purpose, by picking it: years of old mail never bury today's in the all-accounts list
      const targets = (account ? accounts.filter(a => a.id === account) : accounts.filter(a => a.owner_kind !== 'agent' && a.kind !== 'file')).filter(a => !cursor || cursor[a.id] !== undefined);
      const results = await Promise.allSettled(targets.map(async a => {
        const c = await container(a.id, folder, opts);
        if (!c) return { a, d: { items: [] } };
        const d = await client.messages(a.id, { container: c, q: folder === 'attachments' ? 'has:attachment' : undefined, unread, cursor: cursor ? cursor[a.id] : undefined, limit: LIMIT }, opts);
        return { a, d };
      }));
      const out = [], next = {}, failed = [];
      results.forEach((r, i) => {
        if (r.status === 'fulfilled') { out.push(...(r.value.d.items || []).map(it => norm(r.value.a.id, it))); if (r.value.d.next) next[r.value.a.id] = r.value.d.next; }
        else failed.push(targets[i].id);
      });
      if (failed.length === targets.length && targets.length) throw (results[0].reason || new Error('list'));
      return { items: out, next: Object.keys(next).length ? next : null, failed };
    },
    async thread(mailbox, id, { quotes = false } = {}, opts) {
      const d = await client.thread(mailbox, id, [], opts);
      return { id, mailbox, subject: d.subject || ((d.messages || [])[0] || {}).subject || '', messages: d.messages || [], extractions: d.extractions || [], quotes, truncated: d.truncated === true };
    },
    async search(text, { cursor = null, accounts = [], scope = '' } = {}, opts) {
      const t0 = Date.now();
      // the server reads from/to/subject/in/label/has/before/after and `is:unread`: anything else (is:starred, is:read, a minus) is applied here on what comes back
      const parsed = parse(text);
      const local = { terms: [], errors: [], ops: parsed.ops.filter(o => o.neg || (o.key === 'is' && o.value !== 'unread') || !(SERVER_OPS.has(o.key) || (o.key === 'is' && o.value === 'unread'))) };
      const sent = { terms: parsed.terms, errors: [], ops: parsed.ops.filter(o => !local.ops.includes(o)) };
      const q = serialize(sent);
      const targets = (scope ? accounts.filter(a => a.id === scope) : accounts.filter(a => a.owner_kind !== 'agent')).filter(a => !cursor || cursor[a.id] !== undefined);
      const res = await Promise.allSettled(targets.map(a => client.messages(a.id, { q, cursor: cursor ? cursor[a.id] : undefined, limit: LIMIT }, opts).then(d => ({ a, d }))));
      const out = [], next = {};
      for (const r of res) if (r.status === 'fulfilled') { out.push(...(r.value.d.items || []).map(it => norm(r.value.a.id, it))); if (r.value.d.next) next[r.value.a.id] = r.value.d.next; }
      if (targets.length && res.every(r => r.status === 'rejected')) throw res[0].reason;
      return { rows: toRows(out).filter(r => local.ops.length === 0 || matches(r, local)), next: Object.keys(next).length ? next : null, ms: Date.now() - t0 };
    },
    /** Mail from a file: one call per step of the contract (docs/dev/eri-mail-import.md). `overview` answers 404 `import.disabled` while the server has it off. */
    importer: {
      overview: opts => client.importOverview(opts),
      create: (filename, size, opts) => client.importCreate(filename, size, opts),
      get: (id, opts) => client.importGet(id, opts),
      chunk: (id, offset, blob, opts) => client.importChunk(id, offset, blob, opts),
      plan: (id, body, opts) => client.importPlan(id, body, opts),
      start: (id, token, label, opts) => client.importStart(id, token, label, opts),
      cancel: (id, opts) => client.importCancel(id, opts),
      discard: (id, opts) => client.importDiscard(id, opts),
    },
    /** Delete an archive from a file (the server asks for its name as the confirmation). */
    deleteArchive: (mailbox, label, opts) => client.deleteData(mailbox, label, opts),
    async setMode(mailbox, mode, opts) { return client.settings(mailbox, { mode }, opts); },
    /** A card for a new message, a reply, a reply to all or a forward (`POST /v1/mail/mailboxes/{id}/compose`): `{ card_id, nonce, ... }`. Nothing is sent. */
    compose: (mailbox, body, opts) => client.compose(mailbox, body, opts),
    /** Signature, aliases, undo window and the person's own send switch of one mailbox (`PATCH /v1/mail/mailboxes/{id}`). */
    async saveSend(mailbox, body, opts) { return client.settings(mailbox, body, opts); },
    async accountJob(mailbox, opts) { const d = await client.latestJob(mailbox, opts); return (d && (d.job || (d.state ? d : null))) || null; },
    async jobAction(mailbox, jid, action, opts) { return client.jobAction(mailbox, jid, action, {}, opts); },
    rules: {
      list: async (mailbox, opts) => { const d = await client.rules(mailbox, opts); return Array.isArray(d) ? d : (d.rules || []); },
      save: (mailbox, body, rid, opts) => client.saveRule(mailbox, body, rid, opts),
      remove: (mailbox, rid, opts) => client.deleteRule(mailbox, rid, opts),
      action: (mailbox, rid, action, opts) => client.ruleAction(mailbox, rid, action, opts),
    },
    async message(mailbox, mid, { quotes = false } = {}, opts) { return client.message(mailbox, mid, { quotes }, opts); },
    async act(mailbox, ops, key, opts) { const r = await client.actions(mailbox, ops, key, opts); return { applied: r.applied || [], failed: r.failed || [], undo: r.undo_id || '' }; },
    undo: (mailbox, undoId, opts) => client.undo(mailbox, undoId, opts),
    /** Which of the AI screens the server has switched on (both are off by default); any failure means «none». */
    async features(opts) {
      let f = { agentsPage: false, explain: false };
      try { const d = await client.aiFeatures(opts); f = { agentsPage: d.agents_page === true, explain: d.explain === true }; } catch { /* none */ }
      try { f.filing = (await client.filingState(opts)).available === true; } catch { f.filing = false; }
      return f;
    },
    /** The M9 pieces the server has switched on (separate from `features`, which the AI screens own). Any failure means «none». */
    async flags(opts) { try { const f = await client.features(opts); return { invites: f.invites === true, inviteAnswers: f.invite_answers === true, contacts: f.contacts === true, unsubscribe: f.unsubscribe === true, signals: f.signals === true, savedSearches: f.saved_searches === true }; } catch { return { invites: false, inviteAnswers: false, contacts: false, unsubscribe: false, signals: false, savedSearches: false }; } },
    /** Answering an invitation (M9 1b): `prepare` makes a draft card, `send` is the person's own click on it, `undo` stops it inside the window. */
    inviteAnswer: {
      prepare: (mailbox, mid, response, opts) => client.inviteAnswer(mailbox, mid, response, opts),
      send: (card, opts) => client.cardSend(card.id, { nonce: card.nonce, mode: 'now', account: card.account, fields: { to: card.to, cc: card.cc || [], subject: card.subject, body: card.body } }, opts),
      undo: (card, opts) => client.cardUndo(card.id, card.nonce, opts),
      discard: (card, opts) => client.cardDiscard(card.id, card.nonce, opts),
    },
    /** The unsubscribe assistant (M9 4): `offer` only shows, `run` is the person's click on one method; a mailto draft is sent with the card route. */
    unsubscribe: {
      offer: (mailbox, mid, opts) => client.unsubOffer(mailbox, mid, opts),
      run: (mailbox, mid, method, opts) => client.unsubRun(mailbox, mid, method, opts),
      send: (card, opts) => client.cardSend(card.id, { nonce: card.nonce, mode: 'now', account: card.account, fields: { to: card.to, cc: card.cc || [], subject: card.subject, body: card.body } }, opts),
      undo: (card, opts) => client.cardUndo(card.id, card.nonce, opts),
      discard: (card, opts) => client.cardDiscard(card.id, card.nonce, opts),
    },
    /** What the person's own address book says about a sender (M9 2), and recipient suggestions from it (M9 3, for the composer to come). */
    senderCard: address => client.senderCard(address),
    suggestContacts: q => client.suggestContacts(q).then(d => (d && d.contacts) || []),
    /** Saved searches (M9 5): `list` answers `[]`, `save` and `remove` fail, while the server has them off (the page only offers them when `flags` says on). */
    saved: {
      list: async opts => ((await client.savedSearches(opts)) || {}).saved || [],
      save: (name, text, opts) => client.savedSearchSave({ name, text }, opts),
      remove: (id, opts) => client.savedSearchDelete(id, opts),
    },
    /** Reply templates (M9 5): the list answers 404 while the server has them off. */
    templates: { list: opts => client.templates(opts), save: (body, id, opts) => client.templateSave(body, id, opts), remove: (id, opts) => client.templateDelete(id, opts) },
    /** The safety signals of a message (M9 6): facts with stable codes, `[]` when there is nothing to say. */
    async signals(mailbox, mid) { const d = await client.signals(mailbox, mid); return (d && d.signals) || []; },
    /** The calendar invitation a message carries, for display (M9). `null` when there is none. */
    async invite(mailbox, mid, opts) { const d = await client.invite(mailbox, mid, opts); return d && d.invite ? d.invite : null; },
    /** Attachment text in the search index, per mailbox (off by default on the server and for the person). */
    attText: {
      get: (mailbox, opts) => client.attText(mailbox, opts),
      set: (mailbox, enabled, existing, opts) => client.attTextSet(mailbox, { enabled, existing: !!existing }, opts),
      run: (mailbox, opts) => client.attTextRun(mailbox, opts),
      retry: (mailbox, opts) => client.attTextRetry(mailbox, opts),
    },
    /** Proposals to file an attachment into ERI Files: ERI proposes, the person's tap approves (SPEC §941.3.8). */
    filing: {
      get: (mailbox, mid, opts) => client.filingGet(mailbox, mid, opts),
      propose: (mailbox, mid, opts) => client.filingPropose(mailbox, mid, opts),
      act: (mailbox, pid, action, body, opts) => client.filingAct(mailbox, pid, action, body, opts),
      tree: (refresh, opts) => client.filingTree(refresh, opts),
      setHint: (folder, body, opts) => client.filingHint(folder, body, opts),
      rules: opts => client.filingRules(opts),
      deleteRule: (rid, opts) => client.filingRuleDelete(rid, opts),
    },
    ai: {
      proposals: (mailbox, opts) => client.aiProposals(mailbox, opts),
      refresh: (mailbox, ids, opts) => client.aiRefresh(mailbox, ids, opts),
      decide: (mailbox, body, opts) => client.aiDecide(mailbox, body, opts),
      audit: (mailbox, opts) => client.aiAudit(mailbox, opts),
      explain: (mailbox, body, opts) => client.aiExplain(mailbox, body, opts),
    },
    agentAudit: {
      thread: (mailbox, tid, opts) => client.agentAuditThread(mailbox, tid, opts),
      list: (mailbox, opts) => client.agentAuditList(mailbox, opts),
    },
    /** The agents' reply drafts: read through the existing read-only routes, decided on the existing owner routes. */
    agents: {
      list: opts => client.agents(opts),
      pending: (agentId, opts) => client.agentTimeline(agentId, { outcome: 'pending', limit: 20 }, opts),
      timeline: (agentId, params, opts) => client.agentTimeline(agentId, params, opts),
      entry: (agentId, entryId, opts) => client.agentEntry(agentId, entryId, opts),
      decide: (draftId, action, opts) => client.draftAction(draftId, action, opts),
    },
  };
}

/** Invented: the invitation the demo's first message carries (M9). */
const DEMO_INVITE = { method: 'REQUEST', uid: 'demo-1', sequence: 0, title: 'Plan review', start: '2026-12-30T10:00:00+01:00', end: '2026-12-30T11:00:00+01:00', all_day: false, tz: 'Europe/Paris', tz_unknown: false,
  place: 'Room 4', recurring: false, cancelled: false, organizer: { name: 'Bob Studio', addr: 'bob@studio.example' }, attendees: [{ name: 'Ada Reyes', addr: 'ada@mail.example', partstat: 'NEEDS-ACTION', role: 'REQ-PARTICIPANT' }], me: 'NEEDS-ACTION' };

function demoSource() {
  const now = Date.now();
  let rows = demoItems(now);
  let n = 0;
  const snaps = new Map();
  const accts = ACCOUNTS.map(a => ({ ...a, copy_modes: a.owner_kind === 'agent' ? ['live'] : ['live', 'index', 'full'] }));
  // invented sync state: the work mailbox is still preparing its search index (12,000 of 41,649), each demo sync moves it on
  for (const a of accts) {
    if (a.mode === 'live') continue;
    a.lastSync = Math.floor(now / 1000) - 600;
    a.index = a.id === 'demo-work' ? { state: 'rebuilding', done: 12000, total: 41649 } : { state: 'ready' };
  }
  const jobs = {};
  const ruleList = [
    { id: 'r1', name: 'Receipts get the Finance label', when: { field: 'sender_domain', op: 'is', value: 'northwind.example' }, then: [{ action: 'label', target: 'Finance' }], stop: false, target: 'eri', enabled: true, previewed: true },
    { id: 'r2', name: 'Old newsletters are marked read', when: { all: [{ field: 'triage', op: 'is', value: 'newsletter' }, { field: 'age_days', op: 'gt', value: 7 }] }, then: [{ action: 'mark_read' }], stop: false, target: 'eri', enabled: false, previewed: false },
  ];
  let nRule = 2;
  const saved = [{ id: 's0', name: 'Invoices with attachments', text: 'has:attachment invoice' }];
  let nSaved = 0;
  const dAttOn = {}, dAttPending = {};
  const dAtt = mailbox => (dAttOn[mailbox] ? { enabled: true, operator: true, gate: true, state: (dAttPending[mailbox] ?? 3) > 0 ? 'waiting' : 'ready', indexed: dAttPending[mailbox] === 0 ? 5 : 2, pending: dAttPending[mailbox] ?? 3, skipped: 1, failed: 0, texts: 2, reasons: { unsupported_type: 1 } }
    : { enabled: false, operator: true, gate: true, state: 'off' });
  const dFile = { state: 'proposed' };
  const dProposal = () => ({ id: 'pdemo1', state: dFile.state, nonce: 'n1', attachment: { id: 'p0', name: 'policy.pdf', size: 48211 }, sensitive: 'none', classifier: 'ok',
    suggestions: [{ uid: 'f1', space: 'Home', path: ['Housing', 'Home insurance'], confidence: 0.9, reason: 'insurance policy' }, { uid: 'f2', space: 'Home', path: ['Housing'], confidence: 0.4, reason: 'name_match' }],
    saved: dFile.state === 'saved' ? { space: 'Home', name: 'policy.pdf', folder: 'f1' } : null });
  const wait = ms => new Promise(r => setTimeout(r, ms));
  // invented proposals for the agents page (demo only): one suggestion, one sender worth screening, one reply an agent is waiting on
  const dTri = [{ id: 'demo-m1', label: 'needs_reply', confidence: 0.91, reason: 'asks to confirm a time', layer: 2, signals: [], from_name: 'Alice Example', domain: 'friends.example', ts: now / 1000 }];
  const dScr = [{ id: 'sdemo00000000001', sender: 'news@promo.example', name: 'Promo News', count: 4, label: 'newsletter', why: '4 messages, all newsletter, never answered', evidence: ['e1', 'e2', 'e3', 'e4'], relationship_known: false,
    rule: { name: 'Screen news@promo.example', when: { field: 'sender', op: 'is', value: 'news@promo.example' }, then: [{ action: 'label', target: 'Screened' }, { action: 'archive' }], stop: false } }];
  const dAudit = [];
  let dDraft = true;
  // the agents' ledger (demo only): a live agent with a reply waiting, and the assistant's own address running as a dry run
  const dRows = [
    { id: 'a'.repeat(24), agent: 'profile:support', ago: 0.2, outcome: 'drafted', draft: true, from_domain: 'client.example', category: 'support', from: 'Client Example <client@client.example>', subject: 'Export button',
      text: 'Hello, the export button does nothing for me. Can you help?', reply: 'Hello, thank you for your message. We will look into it and come back to you tomorrow.' },
    { id: 'b'.repeat(24), agent: 'profile:support', ago: 5, outcome: 'replied', replied: true, from_domain: 'shop.example', category: 'support', from: 'Shop Example <orders@shop.example>', subject: 'Where is my order?',
      text: 'Hello, my order has not arrived yet.', reply: 'Hello, the parcel left yesterday and should arrive tomorrow.' },
    { id: 'c'.repeat(24), agent: 'profile:support', ago: 20, outcome: 'filed', filed: { documents: 1 }, from_domain: 'northwind.example', category: 'invoice', from: 'Northwind Billing <billing@northwind.example>', subject: 'Invoice 2026-0412', text: 'Your invoice is attached.' },
    { id: 'd'.repeat(24), agent: 'assistant:demo-agent', ago: 1, outcome: 'shadow', shadow: true, would: ['reply'], from_domain: 'friends.example', category: 'trigger', from: 'Alice Example <alice@friends.example>', subject: 'Lunch?', text: 'Are you free for lunch on Thursday?' },
    { id: 'e'.repeat(24), agent: 'assistant:demo-agent', ago: 8, outcome: 'discarded', reason: 'looks like a newsletter', from_domain: 'promo.example', category: 'newsletter', from: 'Promo News <news@promo.example>', subject: 'Winter sale', text: 'Everything is 30% off.' },
    { id: 'f'.repeat(24), agent: 'assistant:demo-agent', ago: 30, outcome: 'failed', error: 'timed out', from_domain: 'club.example', category: 'trigger', from: 'Dan Club <dan@club.example>', subject: 'Photos', text: 'Sending the photos tonight.' },
  ];
  const dPub = r => ({ id: r.id, agent: r.agent, ts: now / 1000 - r.ago * 3600, shadow: !!r.shadow, outcome: r.outcome, category: r.category || '', would: r.would || [], replied: !!r.replied, filed: r.filed || {}, reason: r.reason || '', error: r.error || '',
    from_domain: r.from_domain, drafted: !!r.draft, pending: !!r.draft && dDraft, ...(r.draft ? { draft: { id: 'dabc123456789', state: dDraft ? 'pending' : 'sent' } } : {}) });
  const dEntry = id => {
    const r = dRows.find(x => x.id === id) || dRows[0];
    return { ...dPub(r), reply_text: r.reply || '', summary: '', texts_kept: true, account: r.agent.startsWith('assistant') ? 'demo-agent' : '', can_decide: true,
      message: { available: true, from: r.from, to: 'agent@home.example', subject: r.subject, date: '2026-12-24', text: r.text, attachments: [] } };
  };
  const dAgentRows = agent => dRows.filter(r => r.agent === agent);
  const dCounts = agent => dAgentRows(agent).reduce((c, r) => { const k = r.shadow ? 'shadow' : r.outcome; c[k] = (c[k] || 0) + 1; return c; }, {});
  return {
    mode: 'demo',
    importer: demoImporter(wait),
    deleteArchive: async () => ({ deleted_messages: 0 }),
    async features() { return { agentsPage: true, explain: true, filing: true }; },
    async flags() { return { invites: true, inviteAnswers: true, contacts: true, unsubscribe: true, signals: true }; },
    unsubscribe: {
      offer: async () => { await wait(20); return { methods: [{ method: 'one_click', host: 'lists.example.net' }, { method: 'mailto', to: 'leave@lists.example.net' }], link_only: false, host: 'lists.example.net' }; },
      run: async (_m, _mid, method) => { await wait(20); return method === 'mailto' ? { method, card_id: 'mc_u', nonce: 'demo-nonce-2', card: { id: 'mc_u', account: 'demo-gmail', state: 'draft', to: ['leave@lists.example.net'], subject: 'unsubscribe', body: '' } } : { method, host: 'lists.example.net', status: 'done' }; },
      send: async card => { await wait(20); return { card: { ...card, state: 'sending' } }; },
      undo: async () => { await wait(10); return {}; },
      discard: async () => { await wait(10); return {}; },
    },
    inviteAnswer: {
      prepare: async (_m, _mid, response) => { await wait(20); return { card_id: 'mc_demo', nonce: 'demo-nonce-1', card: { id: 'mc_demo', account: 'demo-gmail', state: 'draft', to: ['ada@example.org'], cc: [], subject: `${{ accept: 'Accepted', decline: 'Declined', tentative: 'Tentative' }[response]}: Planning Q1`, body: `${response}\n`, window_s: 10 } }; },
      send: async card => { await wait(20); return { card: { ...card, state: 'sending', window_s: 10 } }; },
      undo: async card => { await wait(10); return { card: { ...card, state: 'draft' } }; },
      discard: async () => { await wait(10); return {}; },
    },
    async senderCard(address) { await wait(20); return address === 'ada@example.org' ? { address, known: true, contact: { id: 1, name: 'Ada Example', company: 'Example Org', job: 'Engineer', last_interaction: '2026-11-02', notes: 2, tags: [] } } : { address, known: false }; },
    async suggestContacts(q) { await wait(20); return /^ad/i.test(q) ? [{ id: 1, name: 'Ada Example', addresses: ['ada@example.org'] }] : []; },
    async signals(_mailbox, mid) { await wait(20); return mid === 'm3' ? [{ code: 'reply_to_differs', level: 'warn', detail: 'other.example.net' }, { code: 'link_text_differs', level: 'warn', detail: 'www.example.org -> evil.badhost.net' }] : []; },
    async invite(_mailbox, mid) { await wait(20); return mid === 'm1' ? DEMO_INVITE : null; },
    attText: {
      get: async mailbox => { await wait(20); return { ...dAtt(mailbox) }; },
      set: async (mailbox, enabled) => { await wait(20); dAttOn[mailbox] = !!enabled; return { ...dAtt(mailbox) }; },
      run: async mailbox => { await wait(30); dAttPending[mailbox] = 0; return { pass: { done: 2 }, state: { ...dAtt(mailbox) } }; },
      retry: async mailbox => { await wait(20); return { requeued: 0, state: { ...dAtt(mailbox) } }; },
    },
    filing: {
      get: async () => { await wait(20); return { items: [] }; },
      propose: async () => { await wait(40); return { items: [dProposal()], skipped: [] }; },
      act: async (_m, _pid, action) => { await wait(30); dFile.state = action === 'approve' ? 'saved' : action === 'undo' ? 'undone' : 'dismissed'; return dProposal(); },
      tree: async () => { await wait(20); return { folders: [{ id: 'f1', space: 'Home', path: ['Housing', 'Home insurance'], own: true, hint: { text: '', off: false, sensitive_ok: false } }, { id: 'f2', space: 'Home', path: ['Housing'], own: true, hint: { text: '', off: false, sensitive_ok: false } }], truncated: false }; },
      setHint: async (_f, body) => { await wait(20); return { hint: body }; },
      rules: async () => { await wait(20); return { rules: [{ id: 'r1', domain: 'insurer.example', ext: 'pdf', count: 3, folder: 'f1', path: ['Housing', 'Home insurance'], stale: false }] }; },
      deleteRule: async () => { await wait(20); return { deleted: true }; },
    },
    ai: {
      proposals: async () => { await wait(30); return { triage: dTri.map(x => ({ ...x })), screens: dScr.map(x => ({ ...x })), kept: true, scanned: 5 }; },
      refresh: async () => { await wait(40); return { state: 'done', stopped: '', scanned: 5, kept: 5, fresh_calls: 0 }; },
      decide: async (_m, { kind, target, decision }) => { await wait(20); const l = kind === 'screen' ? dScr : dTri; const i = l.findIndex(x => x.id === target); if (i >= 0) l.splice(i, 1); dAudit.unshift({ kind, target, decision, ts: Date.now() / 1000 }); return {}; },
      audit: async () => { await wait(10); return { items: dAudit.map(x => ({ ...x })), kept: true }; },
      explain: async (_m, { kind, id }) => {
        await wait(60);
        if (kind === 'screen') return { kind, id, never_acted: true, label: 'newsletter', count: 4, factors: [{ code: 'min_count', n: 4 }, { code: 'all_bulk' }, { code: 'never_answered' }, { code: 'not_contact' }], evidence: ['e1', 'e2', 'e3', 'e4'], warnings: ['relationship_not_wired'], facts: [] };
        return { kind, id, never_acted: true, verdict: { label: 'needs_reply', confidence: 0.91, reason: 'asks to confirm a time', layer: 2 }, factors: [], rule: '', facts: [{ kind: 'time', value: '15:30', quote: 'Can you confirm the meeting tomorrow at 15:30 in room B?' }],
          summary: 'Alice asks you to confirm a meeting, so a reply is expected.', citations: ['Can you confirm the meeting tomorrow at 15:30 in room B?'], warnings: [] };
      },
    },
    agents: {
      list: async () => { await wait(20); return { agents: [
        { id: 'profile:support', kind: 'profile', label: 'Support', address: 'support@home.example', account: 'demo-support', pending: dDraft ? 1 : 0, mode: 'live', counts: dCounts('profile:support'), last_ts: now / 1000 - 720 },
        { id: 'assistant:demo-agent', kind: 'assistant', label: 'Assistant', address: 'assistant@home.example', account: 'demo-agent', pending: 0, mode: 'dry_run', counts: dCounts('assistant:demo-agent'), last_ts: now / 1000 - 3600 }] }; },
      pending: async agent => { await wait(20); return { items: dDraft ? dAgentRows(agent || 'profile:support').filter(r => r.draft).map(dPub) : [] }; },
      timeline: async (agent, { outcome = '' } = {}) => {
        await wait(20);
        const items = dAgentRows(agent).filter(r => !outcome || (outcome === 'pending' ? r.draft && dDraft : outcome === 'shadow' ? r.shadow : !r.shadow && r.outcome === outcome)).map(dPub).sort((x, y) => y.ts - x.ts);
        return { items, next_before: null };
      },
      entry: async (_agent, id) => { await wait(20); return dEntry(id); },
      decide: async () => { await wait(30); dDraft = false; return {}; },
    },
    htmlUrl: () => 'js/mail-app/demo/message.html',
    folders: async () => { await wait(20); return [{ id: 'INBOX', name: 'Inbox', role: 'inbox', kind: 'folder' }, { id: 'ARCHIVE', name: 'Archive', role: 'archive', kind: 'folder' }, { id: 'f-taxes', name: 'Taxes <2026>', role: 'none', kind: 'folder' }, { id: 'f-trips', name: 'Trips', role: 'none', kind: 'label' }, { id: 'STARRED', name: 'Starred', role: 'starred', kind: 'label' }]; },
    capabilities: () => ({ unified: true, snooze: false, remoteProxy: true, savedSearches: true, compose: false, ai: false }),
    async sync(ids) {
      await wait(700);
      return ids.map(id => {
        const a = accts.find(x => x.id === id);
        if (!a) return { id, outcome: 'error' };
        a.lastSync = Math.floor(Date.now() / 1000);
        if (a.index && a.index.state === 'rebuilding') { a.index = { ...a.index, done: Math.min(a.index.total, a.index.done + 14000) }; if (a.index.done >= a.index.total) a.index = { state: 'ready' }; }
        return { id, outcome: 'ok' };
      });
    },
    async accounts() { await wait(30); return accts.map(a => ({ ...a, unread: rows.filter(r => r.mailbox === a.id && !r.flags.includes('seen')).length })); },
    async list({ folder = 'inbox', account = '', unread = false } = {}) {
      await wait(40);
      let r = rows.filter(x => !x.gone);
      if (folder === 'starred') r = r.filter(x => x.flags.includes('flagged'));
      else if (folder === 'attachments') r = r.filter(x => x.has_att);
      else if (folder !== 'inbox') r = [];
      r = account ? r.filter(x => x.mailbox === account) : r.filter(x => x.mailbox !== 'demo-agent');       // like the server: an agent mailbox is looked at on purpose
      if (unread) r = r.filter(x => !x.flags.includes('seen'));
      return { items: r.map(x => ({ ...x })), next: null, failed: [] };
    },
    async thread(mailbox, id, { quotes = false } = {}) {
      await wait(40);
      const t = demoThread(mailbox, id, now);
      if (!t) { const e = new Error('not_found'); e.kind = 'not_found'; throw e; }
      if (quotes) t.messages = t.messages.map(m => (m.text_full ? { ...m, text: m.text_full } : m));
      return t;
    },
    async search(text, { scope = '' } = {}) {
      const t0 = Date.now();
      await wait(40);
      const p = parse(text);
      const inF = (p.ops.find(o => o.key === 'in') || {}).value;
      let r = (inF && inF !== 'inbox' ? [] : rows.filter(x => !x.gone)).filter(x => (scope ? x.mailbox === scope : x.mailbox !== 'demo-agent') && matches(x, p));
      return { rows: toRows(r.map(x => ({ ...x }))), next: null, ms: Math.max(1, Date.now() - t0) };
    },
    async saveSend(mailbox, body) {
      await wait(40);
      const a = accts.find(x => x.id === mailbox);
      if (!a || !a.send) { const e = new Error('nf'); e.status = 404; throw e; }
      a.send = { ...a.send, signature: body.signature, aliases: body.aliases, undo_s: body.undo_s, enabled: !!body.send_enabled && a.send.operator };
      return {};
    },
    async setMode(mailbox, mode) {
      await wait(40);
      const a = accts.find(x => x.id === mailbox);
      if (!a || !a.copy_modes.includes(mode)) { const e = new Error('mode'); e.status = 409; throw e; }
      a.mode = mode;
      if (mode !== 'live') { a.backfill = { done: 0, total: 20000, paused: false }; jobs[mailbox] = { id: 'j0123456789abcdef', state: 'running', total_est: 20000, done: 6200, skipped: 0, started_at: 'x', failed: 0 }; }
      return {};
    },
    async accountJob(mailbox) { await wait(10); return jobs[mailbox] || null; },
    async jobAction(mailbox, jid, action) { await wait(20); const j = jobs[mailbox]; if (j) j.state = action === 'pause' ? 'paused' : 'running'; return {}; },
    rules: {
      list: async () => { await wait(30); return ruleList.map(r => JSON.parse(JSON.stringify(r))); },
      save: async (_m, body, rid) => { await wait(30); const i = ruleList.findIndex(r => r.id === rid); const r = { ...body, id: rid || `r${++nRule}`, enabled: false, previewed: false }; if (i >= 0) ruleList[i] = { ...r, enabled: ruleList[i].enabled && false }; else ruleList.push(r); return r; },
      remove: async (_m, rid) => { await wait(20); const i = ruleList.findIndex(r => r.id === rid); if (i >= 0) ruleList.splice(i, 1); },
      action: async (_m, rid, action) => {
        await wait(30);
        const r = ruleList.find(x => x.id === rid);
        if (!r) { const e = new Error('nf'); e.kind = 'not_found'; throw e; }
        if (action === 'preview') { r.previewed = true; return { checked: 16, would_touch: 4, by_action: { [(r.then[0] || {}).action || 'label']: 4 }, sample: [] }; }
        if (action === 'enable') { if (!r.previewed) { const e = new Error('preview'); e.status = 409; throw e; } r.enabled = true; } else r.enabled = false;
        return {};
      },
    },
    saved: {
      list: async () => saved.map(s => ({ ...s })),
      save: async (name, text) => { const s = { id: `s${++nSaved}`, name, text }; saved.push(s); return s; },
      remove: async id => { const i = saved.findIndex(s => s.id === id); if (i >= 0) saved.splice(i, 1); },
    },
    async message(mailbox, mid, { quotes = false } = {}) {
      await wait(20);
      const t = demoThread(mailbox, (rows.find(r => r.id === mid) || {}).thread_id || 't1', now);
      const m = ((t && t.messages) || []).find(x => x.id === mid);
      if (!m) { const e = new Error('not_found'); e.kind = 'not_found'; throw e; }
      return quotes && m.text_full ? { ...m, text: m.text_full } : m;
    },
    async act(mailbox, ops) {
      await wait(30);
      const snap = JSON.stringify(rows);
      const applied = [];
      for (const { op, message_ids } of ops) for (const id of message_ids) {
        const r = rows.find(x => x.id === id && x.mailbox === mailbox);
        if (!r) continue;
        const f = new Set(r.flags);
        if (op === 'read') f.add('seen'); else if (op === 'unread') f.delete('seen');
        else if (op === 'star') f.add('flagged'); else if (op === 'unstar') f.delete('flagged');
        else r.gone = true;
        r.flags = [...f]; applied.push(id);
      }
      const undo = `u${String(++n).padStart(16, '0')}`;
      snaps.set(undo, snap);
      return { applied, failed: [], undo };
    },
    async undo(_m, undoId) { await wait(10); if (snaps.has(undoId)) rows = JSON.parse(snaps.get(undoId)); return {}; },
  };
}

/** Invented, in memory: an upload that takes the bytes it is given, a check with made-up counts, an import that is done at once. */
function demoImporter(wait) {
  const jobs = new Map();
  let n = 0;
  const view = j => ({ ...j, report: j.report ? { ...j.report } : null });
  return {
    overview: async () => { await wait(10); return { enabled: true, limits: { max_bytes: 30 * 1024 ** 3, chunk_bytes: 1024 * 1024, types: ['mbox', 'zip', 'eml'], pst: 'unsupported' }, imports: [...jobs.values()].map(view) }; },
    create: async (filename, size) => {
      await wait(10);
      if (/\.(pst|ost)$/i.test(filename)) throw Object.assign(new Error('pst'), { status: 415, code: 'import.pst_unsupported' });
      const j = { id: 'u' + String(++n).padStart(16, '0'), type: 'mbox', size, received: 0, phase: 'uploading', created: 0, updated: 0, report: null, progress: null, mailbox: null, error: null, resumable: true, confirm_token: null };
      jobs.set(j.id, j);
      return { ...view(j), chunk_bytes: 1024 * 1024, offset: 0 };
    },
    get: async id => { await wait(5); return view(jobs.get(id)); },
    chunk: async (id, offset, blob) => {
      await wait(5);
      const j = jobs.get(id);
      if (offset !== j.received) throw Object.assign(new Error('offset'), { status: 409, code: 'import.bad_offset', data: { offset: j.received } });
      j.received = Math.min(j.size, j.received + (blob.size || 0));
      if (j.received === j.size) j.phase = 'uploaded';
      return { ...view(j), offset: j.received };
    },
    plan: async id => { await wait(20); const j = jobs.get(id); j.phase = 'planned'; j.confirm_token = 'demo.token'; j.report = { dry_run: true, messages: 1280, new: 1240, duplicate_in_store: 0, duplicate_in_file: 40, skipped_junk: 12, too_large: 0, unreadable: 1, bytes_new: 412 * 1024 * 1024, labels_distinct: 9, oldest: '2014-03-02', newest: '2026-11-30', stopped: '' }; return view(j); },
    start: async id => { await wait(20); const j = jobs.get(id); j.phase = 'done'; j.mailbox = 'file-demo000001'; j.confirm_token = null; j.report = { ...j.report, dry_run: false }; return view(j); },
    cancel: async id => view(jobs.get(id)),
    discard: async id => { jobs.delete(id); return { deleted: true }; },
  };
}

export function createSource({ demo = demoAllowed(), client } = {}) {
  return demo ? demoSource() : liveSource(client || createClient());
}
