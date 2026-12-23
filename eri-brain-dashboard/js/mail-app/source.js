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
import { parse, matches } from './query.js';
import { toRows } from './model.js';

export function demoAllowed(loc = (typeof location !== 'undefined' ? location : null)) {
  if (!loc) return false;
  const local = /^(localhost|127\.0\.0\.1|\[::1\])$/.test(loc.hostname);
  return local && /[?&]mail-demo=1\b/.test(loc.search || '');
}

const CONTAINER = { inbox: 'INBOX', sent: 'SENT', drafts: 'DRAFT', archive: 'ARCHIVE', spam: 'SPAM', trash: 'TRASH' };
const LIMIT = 30;

function liveSource(client) {
  const norm = (m, it) => ({ ...it, mailbox: m });
  return {
    mode: 'live',
    htmlUrl: (mailbox, mid) => htmlUrl(mailbox, mid),
    capabilities: () => ({ unified: false, snooze: false, remoteProxy: false, savedSearches: false, compose: false, ai: false }),
    async accounts(opts) {
      const d = await client.mailboxes(opts);
      return (d.mailboxes || []).filter(m => m.supported !== false).map((m, i) => ({
        id: m.id, label: m.label || m.address || m.id, letter: String(m.label || m.address || '?').slice(0, 1).toUpperCase(), color: (i % 4) + 1,
        kind: m.kind || m.provider || 'imap', address: m.address || '', mode: m.mode || 'live', unread: m.unread || 0, state: m.state || 'ok',
        owner_kind: m.owner_kind, write: m.write || {}, copy_modes: m.copy_modes, usedBytes: m.used_bytes || 0, backfill: m.job ? { done: m.job.done || 0, total: m.job.total || 0, paused: m.job.state === 'paused' } : null,
        audience: m.audience, depth: m.depth, mode_note: m.mode_note, live_note: m.live_note }));
    },
    async list({ folder = 'inbox', account = '', cursor = null, unread = false, accounts = [] } = {}, opts) {
      const targets = (account ? accounts.filter(a => a.id === account) : accounts.filter(a => a.owner_kind !== 'agent')).filter(a => !cursor || cursor[a.id] !== undefined);
      const results = await Promise.allSettled(targets.map(a => client.messages(a.id, {
        container: CONTAINER[folder] || 'INBOX', q: folder === 'starred' ? 'is:starred' : folder === 'attachments' ? 'has:attachment' : undefined,
        unread, cursor: cursor ? cursor[a.id] : undefined, limit: LIMIT }, opts).then(d => ({ a, d }))));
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
      return { id, mailbox, subject: d.subject || ((d.messages || [])[0] || {}).subject || '', messages: d.messages || [], extractions: d.extractions || [], quotes };
    },
    async search(text, { cursor = null, accounts = [], scope = '' } = {}, opts) {
      const t0 = Date.now();
      const targets = (scope ? accounts.filter(a => a.id === scope) : accounts.filter(a => a.owner_kind !== 'agent')).filter(a => !cursor || cursor[a.id] !== undefined);
      const res = await Promise.allSettled(targets.map(a => client.messages(a.id, { q: text, cursor: cursor ? cursor[a.id] : undefined, limit: LIMIT }, opts).then(d => ({ a, d }))));
      const out = [], next = {};
      for (const r of res) if (r.status === 'fulfilled') { out.push(...(r.value.d.items || []).map(it => norm(r.value.a.id, it))); if (r.value.d.next) next[r.value.a.id] = r.value.d.next; }
      if (targets.length && res.every(r => r.status === 'rejected')) throw res[0].reason;
      return { rows: toRows(out), next: Object.keys(next).length ? next : null, ms: Date.now() - t0 };
    },
    async setMode(mailbox, mode, opts) { return client.settings(mailbox, { mode }, opts); },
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
  };
}

function demoSource() {
  const now = Date.now();
  let rows = demoItems(now);
  let n = 0;
  const snaps = new Map();
  const accts = ACCOUNTS.map(a => ({ ...a, copy_modes: a.owner_kind === 'agent' ? ['live'] : ['live', 'index', 'full'] }));
  const jobs = {};
  const ruleList = [
    { id: 'r1', name: 'Receipts get the Finance label', when: { field: 'sender_domain', op: 'is', value: 'northwind.example' }, then: [{ action: 'label', target: 'Finance' }], stop: false, target: 'eri', enabled: true, previewed: true },
    { id: 'r2', name: 'Old newsletters are marked read', when: { all: [{ field: 'triage', op: 'is', value: 'newsletter' }, { field: 'age_days', op: 'gt', value: 7 }] }, then: [{ action: 'mark_read' }], stop: false, target: 'eri', enabled: false, previewed: false },
  ];
  let nRule = 2;
  const saved = [{ id: 's0', name: 'Invoices with attachments', text: 'has:attachment invoice' }];
  let nSaved = 0;
  const wait = ms => new Promise(r => setTimeout(r, ms));
  return {
    mode: 'demo',
    htmlUrl: () => 'js/mail-app/demo/message.html',
    capabilities: () => ({ unified: true, snooze: false, remoteProxy: true, savedSearches: true, compose: false, ai: false }),
    async accounts() { await wait(30); return accts.map(a => ({ ...a, unread: rows.filter(r => r.mailbox === a.id && !r.flags.includes('seen')).length })); },
    async list({ folder = 'inbox', account = '', unread = false } = {}) {
      await wait(40);
      let r = rows.filter(x => !x.gone);
      if (folder === 'starred') r = r.filter(x => x.flags.includes('flagged'));
      else if (folder === 'attachments') r = r.filter(x => x.has_att);
      else if (folder !== 'inbox') r = [];
      if (account) r = r.filter(x => x.mailbox === account);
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
      let r = (inF && inF !== 'inbox' ? [] : rows.filter(x => !x.gone)).filter(x => (!scope || x.mailbox === scope) && matches(x, p));
      return { rows: toRows(r.map(x => ({ ...x }))), next: null, ms: Math.max(1, Date.now() - t0) };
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

export function createSource({ demo = demoAllowed(), client } = {}) {
  return demo ? demoSource() : liveSource(client || createClient());
}
