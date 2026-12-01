// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Import from another assistant (SPEC §220): the pure part of the page. No DOM,
 * no fetch: tests/import-ai.test.mjs runs it.
 *
 * The server does the parsing and every check (brain-assist `onboarding/`); this
 * module only decides what the page SHOWS and what it SENDS:
 *   - which problem or rejection reason maps to which sentence (i18n keys);
 *   - the verification cards (5-8 items each) and which choices an item offers;
 *   - the body of the commit: ONLY the person's choices, never the items.
 *
 * Nothing here is ever rendered unescaped: every text from the paste is data.
 */

export const LANGS = ['en', 'it'];
export const ASSISTANTS = ['chatgpt', 'claude', 'gemini', 'other'];
/** Choices on a card, in the order shown. `right` = «giusto», `later` = «rivedi dopo». */
export const CHOICES = ['right', 'later', 'wrong', 'old'];
export const CARD_SIZE = 6;
export const PASTE_MAX = 200000;

/** i18n key + params of one problem or warning `{code, where, params}`. */
export function problemMessage(p) {
  const code = p && typeof p.code === 'string' && /^[a-z_]+$/.test(p.code) ? p.code : 'unknown';
  const params = { ...(p && typeof p.params === 'object' && p.params ? p.params : {}), where: String(p?.where || '') };
  return { key: `tab.sistema.importai.problem.${code}`, params };
}

/** Why an item was left out: `{key, params}` from the server's reason string. */
export function reasonMessage(reason) {
  const r = String(reason || '');
  if (r.startsWith('sensitive:')) {
    const cat = r.slice('sensitive:'.length).replace(/[^a-z_]/g, '');
    return { key: 'tab.sistema.importai.reason.sensitive', params: { category: cat } };
  }
  const code = /^[a-z_]+$/.test(r) ? r : 'unknown';
  return { key: `tab.sistema.importai.reason.${code}`, params: {} };
}

/** The category names of a sensitive rejection are translated through this key. */
export function categoryKey(cat) {
  return `tab.sistema.importai.category.${String(cat || '').replace(/[^a-z_]/g, '') || 'other'}`;
}

/** An item the person cannot confirm here: it only goes to «Da rivedere» or away. */
export function canConfirm(c) {
  if (!c) return false;
  if (c.basis === 'inferred' || c.collides_with) return false;
  return !(Array.isArray(c.flags) && c.flags.includes('key_repeated'));
}

/** Which of the four choices an item offers. */
export function choicesFor(c) {
  return CHOICES.filter(x => x !== 'right' || canConfirm(c));
}

/** Cards of `size` items: «grouped cards of 5-8 items» (the doc, 5.6). */
export function cards(candidates, size = CARD_SIZE) {
  const list = Array.isArray(candidates) ? candidates : [];
  const out = [];
  for (let i = 0; i < list.length; i += size) out.push(list.slice(i, i + size));
  return out;
}

/** The decisions as the commit sends them: only known ids and known choices. */
export function decisionsBody(candidates, decisions) {
  const ids = new Set((candidates || []).map(c => c.id));
  const out = {};
  for (const [id, v] of Object.entries(decisions || {})) {
    if (ids.has(id) && CHOICES.includes(v)) out[id] = v;
  }
  return out;
}

/** Counts for the button and the summary line. */
export function tally(candidates, decisions) {
  const t = { right: 0, later: 0, wrong: 0, old: 0, none: 0 };
  for (const c of candidates || []) {
    const v = decisions?.[c.id];
    if (v === 'right' && !canConfirm(c)) t.later += 1;       // the server does the same
    else if (CHOICES.includes(v)) t[v] += 1;
    else t.none += 1;
  }
  t.save = t.right + t.later;
  return t;
}

/** The commit request: the paste again (the server rebuilds the items) + the choices. */
export function commitBody(paste, candidates, decisions) {
  return { paste: String(paste || ''), decisions: decisionsBody(candidates, decisions) };
}

/** Is the paste worth sending? (empty, or over the limit the server enforces). */
export function pasteState(text) {
  const n = String(text || '').length;
  if (!n || !String(text).trim()) return 'empty';
  return n > PASTE_MAX ? 'too_large' : 'ok';
}

/** The warning banner key when normal chats leave no memory, else ''. */
export function warningKey(status) {
  const w = status && typeof status === 'object' ? status.warning : null;
  return w === 'memory_end_dry_run' || w === 'memory_end_off' ? `tab.sistema.importai.warning.${w}` : '';
}

/** First-run card on «Oggi»: an empty brain, onboarding not dismissed or done. */
export function showFirstRun(onboarding) {
  return !!onboarding && onboarding.known === true && onboarding.first_run === true
    && onboarding.status === 'new';
}

/** The result line after a commit: `{key, params}` or null. */
export function reportMessage(res) {
  const r = res && typeof res.report === 'object' ? res.report : null;
  if (!r) return null;
  return { key: r.failed ? 'tab.sistema.importai.done_partial' : 'tab.sistema.importai.done',
    params: { saved: r.saved || 0, confirmed: r.confirmed || 0, review: r.for_review || 0,
      discarded: r.discarded || 0, failed: r.failed || 0, undecided: r.undecided || 0 } };
}
