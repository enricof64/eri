/**
 * ERI Skills (docs/brain-assist/SPEC.md §42) — the pure part of the Studio's
 * «Skill» tab: grouping, badges, the body sent to the server. No DOM here,
 * so that `node --test` can cover it (tests/skills.test.mjs); the page is
 * js/chat/skills-ui.js.
 */

export const MODES = ['always', 'on_request', 'catalog'];
/** SPEC §53: where a skill applies (Personal, work spaces, both). */
export const SCOPES = ['personal', 'work', 'everywhere'];
export const ORIGINS = ['builtin', 'shared', 'personal'];
/** SPEC §42.11: who uses a skill — ERI's chat, ERI Code, or both. */
export const TARGETS = ['chat', 'code', 'both'];

/** Does the skill reach `side` (`chat` | `code`)? No side: yes. */
export function reaches(s, side) {
  if (!side) return true;
  const tg = TARGETS.includes(s && s.target) ? s.target : 'both';
  return tg === 'both' || tg === side;
}

/** Skills by origin (ERI's, the installation's, mine), each in server order. */
export function skillGroups(list) {
  const out = { builtin: [], shared: [], personal: [] };
  for (const s of list || []) if (s && out[s.origin]) out[s.origin].push(s);
  return out;
}

/**
 * Where the skill is in ERI's prompt: `always` (the full text), `on_request`
 * (name and description; ERI reads it when needed), `catalog` (nothing: ERI
 * finds it when the person asks for it by name, §42.8), or off. `demoted` = the
 * person asked for always-on but it did not fit (too long / over the budget).
 */
export function promptState(s) {
  if (!s || !s.enabled || !s.in_prompt) return { key: 'off', tone: 'idle' };
  if (s.mode === 'always' && s.in_prompt === 'on_request') return { key: 'demoted', tone: 'warn' };
  return { key: s.in_prompt, tone: s.in_prompt === 'always' ? 'ok' : 'idle' };
}

/** Can this skill be always-on (the server refuses longer ones)? */
export function fitsAlways(s, limits) {
  const max = (limits && limits.always) || 6000;
  return (s && typeof s.chars === 'number' ? s.chars : String((s && s.body) || '').length) <= max;
}

/**
 * The body of POST/PATCH /v1/skills from the form's values. `admin` adds the
 * install-wide fields on creation only. Returns `{error}` (an i18n key) when
 * something is missing.
 */
export function skillBody(v, { admin = false, creating = true, limits = null } = {}) {
  const name = String(v.name || '').trim();
  const body = String(v.body || '').replace(/\r\n/g, '\n');
  const mode = MODES.includes(v.mode) ? v.mode : 'on_request';
  if (!name) return { error: 'tab.chat.studio.sk.err_name' };
  if (!body.trim()) return { error: 'tab.chat.studio.sk.err_body' };
  if (mode === 'always' && !fitsAlways({ body }, limits)) return { error: 'tab.chat.studio.sk.err_long' };
  const out = { name: name.slice(0, 80), description: String(v.description || '').trim().slice(0, 300), body, mode };
  if (TARGETS.includes(v.target)) out.target = v.target;
  if (creating && admin && v.shared) { out.shared = true; out.default_on = !!v.default_on; }
  return out;
}

/** Lower case, accents folded: what the search compares. */
export function fold(text) {
  return String(text || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
}

/** The text a skill is found by in the tab's search box. */
export function searchText(s) {
  return fold([s && s.name, s && s.description, s && s.id, s && s.collection].filter(Boolean).join(' '));
}

/** Does `s` match every word of `query`? (empty query: yes) */
export function matches(s, query) {
  const words = fold(query).split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = searchText(s);
  return words.every(w => hay.includes(w));
}

/**
 * A person's own skills split by collection (§42.8.1): `loose` = written or
 * imported one by one; `collections` = [{name, skills, on}] in first-seen order.
 */
export function byCollection(list) {
  const loose = [];
  const map = new Map();
  for (const s of list || []) {
    if (!s) continue;
    if (!s.collection) { loose.push(s); continue; }
    if (!map.has(s.collection)) map.set(s.collection, []);
    map.get(s.collection).push(s);
  }
  const collections = [...map.entries()].map(([name, skills]) => ({
    name, skills, on: skills.filter(x => x.enabled).length,
  }));
  return { loose, collections };
}

/** Notes of a collection review that leave a skill unticked (same as the server). */
export const UNSELECTED_NOTES = ['risk_offensive', 'licence_noncommercial', 'hidden_chars', 'shell_pipe',
  'duplicate', 'hub_sha_mismatch'];

/**
 * The body of POST /v1/skills/collection from a reviewed preview and the
 * ticked paths. `mode` '' = each skill's suggested mode (hub) or catalog.
 */
export function collectionBody(pv, ticked, { mode = '', enabled = true, shared = false, defaultOn = false, lang = '' } = {}) {
  const want = new Set(ticked || []);
  const items = (pv && pv.skills || []).filter(s => want.has(s.path) && s.sha256 && !s.error)
    .map(s => ({ path: s.path, sha256: s.sha256 }));
  if (!items.length) return { error: 'tab.chat.studio.sk.col.err_none' };
  const out = { url: pv.url, commit: pv.commit || '', folder: pv.folder || '', kind: pv.kind || 'skills',
    items, enabled: !!enabled };
  if (MODES.includes(mode)) out.mode = mode;
  if (lang) out.lang = lang;
  if (shared) { out.shared = true; out.default_on = !!defaultOn; }
  return out;
}

/** Tokens of the ticked skills (≈ chars/4, as the server estimates). */
export function tickedTokens(pv, ticked) {
  const want = new Set(ticked || []);
  return (pv && pv.skills || []).reduce((n, s) => n + (want.has(s.path) ? (s.tokens || 0) : 0), 0);
}

/**
 * What a hub agent still needs before it works for me (§42.9.2), as i18n
 * keys under `tab.chat.studio.sk.col.need.*` with their values and a tone.
 */
export function agentNeeds(a) {
  const rq = (a && a.requires) || {};
  const out = [];
  const missing = (a && a.missing_tools) || [];
  if (missing.length) out.push({ key: 'tools', vars: { tools: missing.join(', ') }, tone: 'warn' });
  if ((rq.tool_servers || []).length) out.push({ key: 'servers', vars: { n: rq.tool_servers.length }, tone: 'warn' });
  if ((rq.connectors || []).length) out.push({ key: 'connectors', vars: { list: rq.connectors.join(', ') }, tone: 'warn' });
  if (rq.device) out.push({ key: 'device', vars: {}, tone: 'idle' });
  if (!out.length) out.push({ key: 'ready', vars: {}, tone: 'ok' });
  return out;
}
