// SPDX-License-Identifier: AGPL-3.0-only
// Outcome check badge (SPEC §420): what the server ACTED ON against what the person APPROVED.
// Pure model, no DOM. The field `outcome_check` comes from the server only when the check is on:
// `{verdict: match|mismatch|unknown|skipped, expected, found, field}`. Unknown fields are ignored.

const VERDICTS = ['match', 'unknown', 'mismatch'];

/** `{verdict, expected, found}` with safe types, or null (absent, `skipped`, or anything unknown). */
export function cleanCheck(c) {
  if (!c || typeof c !== 'object' || !VERDICTS.includes(c.verdict)) return null;
  const s = v => String(v == null ? '' : v).slice(0, 120);
  return { verdict: c.verdict, expected: s(c.expected), found: s(c.found) };
}

/**
 * The badge of a check: `{level, icon, key, params}`; level ok (green check), warn (amber,
 * collapsed, no push) or bad (red, «you approved X, the server acted on Y»).
 */
export function badge(check) {
  const c = cleanCheck(check);
  if (!c) return null;
  const level = { match: 'ok', unknown: 'warn', mismatch: 'bad' }[c.verdict];
  const icon = { ok: 'task_alt', warn: 'help', bad: 'error' }[level];
  return { level, icon, key: `tab.chat.approval.outcome.check.${c.verdict}`,
    params: c.verdict === 'mismatch' ? { expected: c.expected, found: c.found } : {} };
}

/**
 * The line a GROUPED outcome shows in its header (SPEC §428), from the badges of its rows: red when some acted on
 * something else than approved (`n` of them), else amber when some could not be verified, else null (all green or
 * no verdict: nothing to flag, the rows say it).
 */
export function groupBadge(badges) {
  const list = (Array.isArray(badges) ? badges : []).filter(b => b && b.level);
  const bad = list.filter(b => b.level === 'bad').length;
  const warn = list.filter(b => b.level === 'warn').length;
  if (bad) return { level: 'bad', icon: 'error', key: 'tab.chat.approval.outcome.check.group_bad', params: { n: String(bad) } };
  if (warn) return { level: 'warn', icon: 'help', key: 'tab.chat.approval.outcome.check.group_warn', params: { n: String(warn) } };
  return null;
}
