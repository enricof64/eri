// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail rules (SPEC §941.5B): what the editor offers, how a rule becomes a form and back, how it is described in words, what a
 * preview says. Pure. The server validates everything again; this file only keeps the screen honest (no destructive action is ever
 * offered, no condition reads the body).
 */
export const FIELDS = {
  sender: { type: 'text', ops: ['is', 'contains', 'starts', 'glob'] },
  sender_domain: { type: 'text', ops: ['is', 'contains'] },
  sender_name: { type: 'text', ops: ['is', 'contains', 'starts'] },
  recipient: { type: 'text', ops: ['is', 'contains'] },
  list_id: { type: 'text', ops: ['is', 'contains'] },
  subject: { type: 'text', ops: ['is', 'contains', 'starts', 'glob'] },
  snippet: { type: 'text', ops: ['contains'] },
  attachment_name: { type: 'text', ops: ['is', 'contains', 'glob'] },
  container: { type: 'text', ops: ['is'] },
  size: { type: 'number', ops: ['gt', 'lt'] },
  attachments: { type: 'number', ops: ['gt', 'is'] },
  age_days: { type: 'number', ops: ['gt', 'lt'] },
  triage: { type: 'triage', ops: ['is'] },
  read: { type: 'bool', ops: ['is'] },
  starred: { type: 'bool', ops: ['is'] },
};
export const TRIAGE = ['people', 'transactional', 'notification', 'newsletter', 'promo', 'spam', 'unknown'];
/** The actions a rule may have. Deleting, trashing, forwarding and replying are NOT in this list, on purpose. */
export const ACTIONS = [
  { id: 'label', needs: 'text', local: true }, { id: 'snooze', needs: 'days', local: true }, { id: 'archive', needs: '', local: false },
  { id: 'mark_read', needs: '', local: false }, { id: 'star', needs: '', local: false }, { id: 'move', needs: 'text', local: false },
];

export function blankRule() {
  return { name: '', join: 'all', conditions: [{ field: 'sender_domain', op: 'is', value: '' }], then: [{ action: 'label', target: '' }], stop: false, target: 'eri' };
}

const leaf = c => {
  const meta = FIELDS[c.field] || FIELDS.subject;
  let value = c.value;
  if (meta.type === 'number') value = Number.parseInt(c.value, 10) || 0;
  if (meta.type === 'bool') value = c.value === true || c.value === 'true';
  return { field: c.field, op: meta.type === 'bool' || meta.type === 'triage' ? 'is' : c.op, value, ...(c.not ? { not: true } : {}) };
};

/** The form -> the rule body the server takes. */
export function formToRule(f) {
  const leaves = f.conditions.filter(c => c.field).map(leaf);
  return { name: String(f.name || '').trim(), when: leaves.length === 1 ? leaves[0] : { [f.join === 'any' ? 'any' : 'all']: leaves },
    then: f.then.map(a => ({ action: a.action, ...(a.target !== undefined && a.target !== '' ? { target: String(a.target) } : {}) })), stop: !!f.stop, target: f.target === 'provider' ? 'provider' : 'eri' };
}

/** A rule -> the form, or null when it is nested (the editor edits one flat group; a nested rule is shown but not edited). */
export function ruleToForm(r) {
  const w = r.when || {};
  const flat = x => x && x.field;
  let join = 'all', conditions;
  if (flat(w)) conditions = [w];
  else {
    join = w.any ? 'any' : 'all';
    conditions = w.any || w.all || [];
    if (!conditions.every(flat)) return null;
  }
  return { name: r.name, join, conditions: conditions.map(c => ({ field: c.field, op: c.op, value: c.value, not: !!c.not })),
    then: (r.then || []).map(a => ({ action: a.action, target: a.target || '' })), stop: !!r.stop, target: r.target || 'eri' };
}

/** A rule in plain words, as parts (field/op/value, joiner) for the translator and for a table cell's text alternative. */
export function describe(r) {
  const w = r.when || {};
  const rows = [];
  const walk = (x, depth) => {
    if (x.all || x.any) { (x.all || x.any).forEach(k => walk(k, depth + 1)); return; }
    rows.push({ field: x.field, op: x.op, value: x.value, not: !!x.not, depth });
  };
  walk(w, 0);
  return { join: w.any ? 'any' : 'all', conditions: rows, actions: (r.then || []).map(a => ({ action: a.action, target: a.target || '' })), stop: !!r.stop };
}

/** The badge of a rule: where it runs (SPEC §941.5B «Where a rule lives, always visible»). */
export function targetBadge(r) { return r.target === 'provider' ? 'provider' : 'eri'; }

/** What the preview says: «would touch N», the by-action counts, and what needs organising (writes). */
export function previewFacts(p) {
  if (!p) return null;
  return { checked: Number(p.checked) || 0, touch: Number(p.would_touch) || 0, by: Object.entries(p.by_action || {}).map(([action, n]) => ({ action, n })),
    needsOrganise: Array.isArray(p.needs_organise) ? p.needs_organise : [], sample: Array.isArray(p.sample) ? p.sample : [] };
}

/** May the person enable it? Only after the CURRENT text was previewed (the server says `previewed`). */
export const canEnable = r => !!r && !r.enabled && !!r.previewed;

/** Parse a rules file pasted or chosen by the person: `{ok, document}` or `{ok: false}`; never throws. */
export function parseRulesFile(text) {
  try {
    const d = JSON.parse(String(text || ''));
    return d && d.format === 'eri.mail.rules/v1' && Array.isArray(d.rules) ? { ok: true, document: d } : { ok: false };
  } catch { return { ok: false }; }
}
