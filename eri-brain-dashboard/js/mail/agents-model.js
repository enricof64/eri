// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail, the agents' mailboxes (SPEC §941.5F), the pure side: the filters, how one timeline entry is told in words, how the days are
 * grouped, what an agent's counters say. No DOM, no imports: the node tests drive it directly. Everything shown here is something an
 * agent's mail job already decided; nothing here can change a mailbox.
 */
/** The filters of the timeline: the ledger's outcomes plus `pending` (a reply draft waiting for the owner) and `shadow` (what a dry run would do). */
export const FILTERS = ['', 'pending', 'replied', 'drafted', 'filed', 'proposed', 'task', 'notified', 'received', 'discarded', 'deferred', 'failed', 'shadow'];

/** Icon (from the font subset) and tone of an outcome: the tone is never the only signal, every outcome is also a word. */
export const OUTCOME = {
  replied: { icon: 'mail', tone: 'ok' }, drafted: { icon: 'edit', tone: 'wait' }, filed: { icon: 'folder', tone: 'ok' }, proposed: { icon: 'flag', tone: 'wait' },
  task: { icon: 'check', tone: 'ok' }, notified: { icon: 'inbox', tone: 'ok' }, received: { icon: 'inbox', tone: 'plain' }, discarded: { icon: 'close', tone: 'plain' },
  deferred: { icon: 'refresh', tone: 'plain' }, failed: { icon: 'flag', tone: 'bad' }, shadow: { icon: 'visibility', tone: 'plain' },
};

export function outcomeOf(entry) {
  const o = entry && entry.outcome;
  return OUTCOME[o] ? o : 'received';
}

/**
 * One entry as «what the agent did», in parts the translator turns into a sentence: the keys are i18n suffixes, `vars` fill the placeholders.
 * A shadow entry says what it WOULD have done. Nothing here reads the mail.
 */
export function didParts(e) {
  if (!e) return [];
  const out = [];
  if (e.shadow) {
    for (const w of e.would || []) out.push({ key: `would.${w}`, vars: {} });
    return out.length ? out : [{ key: 'would.nothing', vars: {} }];
  }
  if (e.replied) out.push({ key: 'did.replied', vars: {} });
  if (e.drafted) out.push({ key: `did.draft.${(e.draft && e.draft.state) || 'expired'}`, vars: {} });
  const filed = Object.entries(e.filed || {}).reduce((n, [, v]) => n + (Number(v) || 0), 0);
  if (filed) out.push({ key: 'did.filed', vars: { n: filed } });
  if (e.proposed) out.push({ key: `did.proposal.${(e.proposal && e.proposal.state) || 'unknown'}`, vars: {} });
  if (e.task) out.push({ key: 'did.task', vars: {} });
  if (e.notified) out.push({ key: 'did.notified', vars: {} });
  if (e.outcome === 'discarded') out.push({ key: 'did.discarded', vars: {} });
  if (e.outcome === 'deferred') out.push({ key: 'did.deferred', vars: {} });
  if (e.outcome === 'failed') out.push({ key: 'did.failed', vars: {} });
  if (!out.length) out.push({ key: 'did.received', vars: {} });
  return out;
}

/** Can the person act on this entry here? Only a reply draft that is still waiting AND only when the server says they may (the approve and reject routes need a profile owner). */
export const canDecide = e => !!(e && e.can_decide === true && e.drafted && e.draft && e.draft.state === 'pending');

/** The days of a timeline, newest first, each with its entries: `[{ day: '2026-12-01', items: [...] }]` (the day is the viewer's local day). */
export function byDay(items, tz = undefined) {
  const out = [];
  const fmt = new Intl.DateTimeFormat('en-CA', { year: 'numeric', month: '2-digit', day: '2-digit', timeZone: tz });
  for (const it of items) {
    const day = fmt.format(new Date((Number(it.ts) || 0) * 1000));
    const last = out[out.length - 1];
    if (last && last.day === day) last.items.push(it); else out.push({ day, items: [it] });
  }
  return out;
}

/** The counters of an agent in the order the page shows them, zeroes left out. */
export function countFacts(agent) {
  const c = (agent && agent.counts) || {};
  return FILTERS.filter(f => f && f !== 'pending' && c[f]).map(f => ({ outcome: f, n: c[f] }));
}

/** Where an agent runs: `live` (replies leave), `dry_run` (nothing leaves: the timeline shows what it would have done). */
export const modeKey = agent => (agent && agent.mode === 'live' ? 'live' : 'dry_run');

/** A label for the agent kind (i18n suffix). */
export const kindKey = agent => (['profile', 'assistant', 'intake', 'agent'].includes(agent && agent.kind) ? agent.kind : 'profile');

/** The time as text for a row: today = time, else date. `ts` is seconds. */
export function whenLabel(ts, now = new Date(), lang = 'en') {
  const d = new Date((Number(ts) || 0) * 1000);
  if (Number.isNaN(d.getTime()) || !ts) return '';
  try {
    return d.toDateString() === now.toDateString()
      ? new Intl.DateTimeFormat(lang, { hour: '2-digit', minute: '2-digit' }).format(d)
      : new Intl.DateTimeFormat(lang, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }).format(d);
  } catch { return ''; }
}

/** The list filter of an agent's mailbox: what the agent did with the mail. */
export const AUDIT_FILTERS = ['', 'replied', 'not_replied', 'needs_you', 'ignored'];

/** Does one message (its compact audit, or none) pass the filter? A message the agent has not looked at yet counts as «not replied». */
export function auditMatches(a, filter) {
  if (!filter) return true;
  const d = (a && a.decision) || 'unseen';
  if (filter === 'replied') return d === 'replied';
  if (filter === 'needs_you') return !!(a && a.needs_you);
  if (filter === 'ignored') return d === 'ignored';
  return d !== 'replied';
}

/**
 * The line of thought in SHORT form, as steps the translator turns into words: analysed → classified → decision → why → asked/answered.
 * Every step is a code and a few words (never the model's reasoning); a step with nothing to say is left out.
 */
export function auditSteps(a) {
  if (!a) return [];
  if (a.handled === false) return [{ id: 'decision', key: 'ag.audit.unseen' }];
  const out = [{ id: 'analysed', key: 'ag.audit.analysed' }];
  if (a.category && a.category !== 'trigger') out.push({ id: 'class', key: 'ag.audit.class', vars: { k: a.category } });
  if (a.trust) out.push({ id: 'trust', key: `ag.audit.trust.${['trusted', 'owner', 'blocked', 'unknown'].includes(a.trust) ? a.trust : 'unknown'}` });
  if (a.spam) out.push({ id: 'spam', key: `ag.audit.spam.${['clean', 'spam', 'suspect', 'unverified'].includes(a.spam) ? a.spam : 'clean'}` });
  out.push({ id: 'decision', key: `ag.audit.decision.${AUDIT_DECISIONS.includes(a.decision) ? a.decision : 'received'}` });
  return out;
}
export const AUDIT_DECISIONS = ['replied', 'drafted', 'ignored', 'escalated', 'filed', 'proposed', 'task', 'notified', 'received', 'deferred', 'failed', 'would', 'unseen'];
export const AUDIT_REASONS = ['no_question', 'question', 'replied', 'drafted', 'filed', 'proposed', 'task', 'notified', 'dry_run', 'error', 'deferred', 'no_action', 'prompt_injection', 'spam', 'automated', 'sender_unverified', 'blocked_sender', 'not_allowed', 'already_seen', 'recently_answered', 'sender_rate_limit', 'rate_limit', 'held_for_review', 'other'];
