// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Approvazioni di ERI Code (SPEC §998): (mode, category of action) → allow | ask | deny, edited by the person, with
 * the presets Quiet and Strict. The pure part: normalising what `GET /v1/app/settings/approvals` sends (tolerant: the smoke test
 * answers `{}`), what each cell lets the person choose, and the body of a PUT. brain-assist validates every rule again and owns the
 * floor; this only keeps the form from offering what it already knows is refused.
 */
export const MODES = ['classic', 'semi_auto', 'full_auto'];
export const LEVELS = ['allow', 'ask', 'deny'];
export const PRESETS = ['quiet', 'strict'];
const RANK = { allow: 0, ask: 1, deny: 2 };

const arr = v => (Array.isArray(v) ? v.map(String) : []);
const obj = v => (v && typeof v === 'object' && !Array.isArray(v) ? v : {});
const level = v => (LEVELS.includes(v) ? v : '');

/** {mode: {category: level}} with only known modes and levels. */
function table(raw) {
  const out = {};
  for (const [m, tab] of Object.entries(obj(raw))) {
    if (!MODES.includes(m)) continue;
    for (const [c, l] of Object.entries(obj(tab))) if (level(l)) (out[m] = out[m] || {})[c] = l;
  }
  return out;
}

export function normalize(raw) {
  const r = obj(raw);
  const effective = table(r.effective);
  const categories = arr(r.categories).length ? arr(r.categories) : [...new Set(Object.values(effective).flatMap(t => Object.keys(t)))];
  return {
    preset: PRESETS.includes(r.preset) ? r.preset : 'quiet',
    overrides: table(r.overrides),
    effective,
    defaults: table(r.defaults),
    categories,
    floor: Object.fromEntries(Object.entries(obj(r.floor)).filter(([, l]) => level(l))),
    floorMode: Object.fromEntries(Object.entries(obj(r.floor_mode)).filter(([, l]) => level(l))),
    adminOnly: arr(r.admin_only),
    neverAsk: arr(r.never_ask_in_auto),
    admin: r.admin === true,
    fullAutoAllowed: r.full_auto_allowed !== false,
    audit: (Array.isArray(r.audit) ? r.audit : []).filter(a => a && typeof a === 'object')
      .map(a => ({ at: Number(a.at) || 0, by: a.by === 'web' ? 'web' : 'app', n: Array.isArray(a.changes) ? a.changes.length : 0 })).reverse(),
  };
}

/** What a cell shows and allows. `why` is the lock: 'never_ask' | 'floor' | 'admin' | ''. */
export function cell(v, mode, cat) {
  const eff = (v.effective[mode] || {})[cat] || (v.defaults[mode] || {})[cat] || 'ask';
  const base = (v.defaults[mode] || {})[cat] || eff;
  const fl = v.floorMode[`${mode}:${cat}`] || v.floor[cat] || '';
  let why = '';
  let min = 'allow';
  if (v.neverAsk.includes(cat) && mode !== 'classic') why = 'never_ask';
  else if (fl && RANK[fl] > 0) { why = 'floor'; min = fl; }
  else if (!v.admin && v.adminOnly.includes(cat)) { why = 'admin'; min = base; }
  const options = LEVELS.map(l => ({ level: l, disabled: why === 'never_ask' || RANK[l] < RANK[min] }));
  return { level: eff, why, options, changed: !!(v.overrides[mode] || {})[cat], locked: options.every(o => o.disabled || o.level === eff) };
}

/** The body of a PUT that sets one cell (the other cells the person chose are kept: the server replaces `overrides` as a whole). */
export function setCell(v, mode, cat, lvl) {
  const next = {};
  for (const [m, t] of Object.entries(v.overrides)) next[m] = { ...t };
  (next[mode] = next[mode] || {})[cat] = lvl;
  return { overrides: next };
}

/** Back to the preset: no cell of the person's own. */
export const resetBody = () => ({ overrides: {} });
export const presetBody = p => ({ preset: PRESETS.includes(p) ? p : 'quiet' });

/** How many cells differ from the preset. */
export const changedCount = v => Object.values(v.overrides).reduce((n, t) => n + Object.keys(t).length, 0);

/** Is a refusal «this client may not change them» (`approvals.not_allowed`, or any 403 on the client itself)? */
export const notAllowed = e => !!e && e.code === 'approvals.not_allowed';
/** A refusal of one value by the server's lock (floor, administrator only): the cell was offered too wide. */
export const locked = e => !!e && ['approvals.floor', 'approvals.admin_only', 'approvals.reads_never_ask'].includes(e.code);
