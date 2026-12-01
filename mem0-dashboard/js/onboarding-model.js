// SPDX-License-Identifier: AGPL-3.0-only
/**
 * First-run flow («Conosciamoci» + bring your memories + connect the useful things): the pure part.
 * Design: docs/design/2026-11-18-settings-information-architecture.md §9. No DOM, no fetch.
 *
 * The state is the person's `flow` object in the row the server already keeps (GET/PUT /v1/me/onboarding,
 * mem0-api/onboarding.py). The row's own `status` is NOT read: the interview and the welcome card write it too.
 *   flow.status  new (absent) | running → the flow is due, resumable at `flow.step`
 *                dismissed | done        → skipped or finished for good
 *   flow.step    intro | memories | connect
 */
export const STEPS = ['intro', 'memories', 'connect'];

/** The 2-3 most useful connections, as LINKS to the real pages (old ids on purpose: they resolve forever). */
export const CONNECT = [
  { id: 'calendar', section: 'collegamenti', focus: 'google' },
  { id: 'mail',     section: 'collegamenti', focus: 'email' },
  { id: 'app',      section: 'app' },
];

export const connectHref = c => `/?settings=${c.section}${c.focus ? `&focus=${encodeURIComponent(c.focus)}` : ''}`;

/** Is the flow due on its own at sign-in? `known` false = the server could not read the state: say nothing. */
export function isDue(d, { laterThisSession = false } = {}) {
  if (!d || typeof d !== 'object' || laterThisSession) return false;
  if (d.known !== true) return false;
  const st = d.flow && d.flow.status ? d.flow.status : 'new';
  return st === 'new' || st === 'running';
}

/** The step to open: where the person left, else the first. */
export function startStep(d) {
  return d && d.flow && STEPS.includes(d.flow.step) ? d.flow.step : STEPS[0];
}

export const nextStep = s => STEPS[Math.min(STEPS.indexOf(s) + 1, STEPS.length - 1)];
export const prevStep = s => STEPS[Math.max(STEPS.indexOf(s) - 1, 0)];
export const isLast = s => s === STEPS[STEPS.length - 1];

/** `/?onboarding=1` (a web link from the apps, «Redo the introduction») opens it even when it was finished. */
export function wantsFlow(search) {
  return new URLSearchParams(search || '').get('onboarding') === '1';
}

/** The PUT body for moving to a step. Reaching the last (optional) step already counts as done: the importers run on
 *  the server and the connections are only links, so nothing is left to resume. */
export function moveBody(step) {
  return { flow: isLast(step) ? { status: 'done', step } : { status: 'running', step } };
}

export const SKIP_BODY = { flow: { status: 'dismissed' } };
