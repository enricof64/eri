// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI's weekly review (SPEC §168): no DOM, unit-tested in
 * tests/self-review.test.mjs. The section is in js/tabs/self-review.js.
 */

export const REVIEW_PATH = '/v1/self-review';
export const MODES = ['off', 'dry_run', 'on'];

/** PUT body of one changed field: '' / -1 = back to the server's default. */
export function settingsPatch(field, value) {
  if (field === 'day') return { day: value === '' ? -1 : Number(value) };
  if (field === 'mode') return { mode: MODES.includes(value) ? value : '' };
  if (field === 'time') return { time: /^([01]\d|2[0-3]):[0-5]\d$/.test(value) ? value : '' };
  return {};
}

export function evalCasePath(id) {
  return `${REVIEW_PATH}/eval-cases/${encodeURIComponent(id)}`;
}

/** GET answer → what the section shows. Unknown values fall back to safe ones. */
export function reviewView(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  const s = r.settings || {};
  const latest = r.latest && typeof r.latest === 'object' ? r.latest : null;
  const rep = latest && latest.report && typeof latest.report === 'object' ? latest.report : null;
  return {
    mode: MODES.includes(s.mode) ? s.mode : 'dry_run',
    day: Number.isInteger(s.day) && s.day >= 0 && s.day <= 6 ? s.day : 6,
    time: typeof s.time === 'string' ? s.time : '18:00',
    custom: s.custom && typeof s.custom === 'object' ? s.custom : {},
    running: !!r.running,
    latest: latest ? {
      status: String(latest.status || ''), mode: String(latest.mode || ''),
      at: Number(latest.finished_at || latest.started_at || 0),
      digest: rep && rep.digest ? String(rep.digest) : '',
      problems: (rep && Array.isArray(rep.problems) ? rep.problems : []).map(p => ({
        title: String(p.title || p.key || ''), count: Number(p.count || 0), kind: String(p.kind || 'code'),
        ticket: p.ticket && p.ticket.key ? String(p.ticket.key) : '',
        verify: Array.isArray(p.verify) ? p.verify.map(String) : [],
      })),
    } : null,
    evalCases: (Array.isArray(r.eval_cases) ? r.eval_cases : []).filter(c => c && c.id).map(c => ({
      id: String(c.id), question: String(c.question || ''),
      numbers: Array.isArray(c.numbers) ? c.numbers.map(String) : [],
    })),
  };
}
