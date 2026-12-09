// SPDX-License-Identifier: AGPL-3.0-only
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
  // SPEC §159: a procedure ERI learned today is listed from tomorrow (prompt cache)
  if (s.in_prompt === 'tomorrow') return { key: 'tomorrow', tone: 'idle' };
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
export function collectionBody(pv, ticked, { mode = '', enabled = true, shared = false, defaultOn = false, lang = '', scripts = [] } = {}) {
  const want = new Set(ticked || []);
  const yes = new Set(scripts || []);
  const items = (pv && pv.skills || []).filter(s => want.has(s.path) && s.sha256 && !s.error)
    .map(s => {
      const it = { path: s.path, sha256: s.sha256 };
      // SPEC §184: a hub skill with a folder is installed whole, with the digest the person reviewed;
      // its scripts stay off unless this very skill's box was ticked.
      const f = s.folder;
      if (f && !f.error && f.files_sha256) {
        it.files_sha256 = f.files_sha256;
        if (f.has_scripts && yes.has(s.path)) it.scripts_ok = true;
      }
      return it;
    });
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

// ── procedural memory (SPEC §159) ───────────────────────────────────────────

/** Why ERI wrote a procedure (the server's `learned.why`). */
export const LEARN_WHY = ['task', 'correction', 'diagnosis', 'explicit', 'import'];

/** My skills split: the procedures ERI learned, and the rest (in server order). */
export function splitLearned(list) {
  const learned = [];
  const others = [];
  for (const s of list || []) if (s) (s.learned ? learned : others).push(s);
  return { learned, others };
}

/** Badges of a learned procedure, as i18n keys with a tone: why, «nuova», to look at again. */
export function learnedBadges(s) {
  if (!s || !s.learned) return [];
  const why = LEARN_WHY.includes(s.learned.why) ? s.learned.why : 'task';
  const out = [{ key: `tab.chat.studio.sk.learn.why.${why}`, tone: 'idle' }];
  if (s.learned.new) out.push({ key: 'tab.chat.studio.sk.learn.new', tone: 'ok' });
  // SPEC §159.8: read several times, never contested: it stays in the prompt whatever its age
  else if (s.learned.state === 'proven') out.push({ key: 'tab.chat.studio.sk.learn.proven', tone: 'ok' });
  if (s.stale === 'contested') out.push({ key: 'tab.chat.studio.sk.learn.contested', tone: 'warn' });
  else if (s.stale === 'unused') out.push({ key: 'tab.chat.studio.sk.learn.unused', tone: 'warn' });
  return out;
}

/** The usage line of a learned procedure: an i18n key and its values (`date` formats a ms timestamp). */
export function usageLine(s, date = d => new Date(d).toISOString().slice(0, 10)) {
  const u = (s && s.usage) || {};
  const n = Number(u.uses) || 0;
  if (!n) return { key: 'tab.chat.studio.sk.learn.never_used', vars: {} };
  return { key: 'tab.chat.studio.sk.learn.used', vars: { n, date: date((Number(u.last_used_at) || 0) * 1000) } };
}

/** «Annulla» on a procedure: confirm text key (ERI just created it → deleted). */
export function undoConfirmKey(s) {
  return s && s.learned && s.learned.undo && s.learned.versions === 1
    ? 'tab.chat.studio.sk.learn.undo_confirm_delete' : 'tab.chat.studio.sk.learn.undo_confirm';
}

// ── bundled files (SPEC §184) ───────────────────────────────────────────────

/** Bytes for people: 512 B, 14 KB, 1.2 MB. */
export function fmtBytes(n) {
  const b = Math.max(0, Number(n) || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${Math.round(b / 1024)} KB`;
  return `${(b / (1024 * 1024)).toFixed(1)} MB`;
}

/** {n, bytes} of a list of files ({path, bytes}). */
export function filesSummary(files) {
  const list = Array.isArray(files) ? files : [];
  return { n: list.length, bytes: list.reduce((t, f) => t + (Number(f && f.bytes) || 0), 0) };
}

/** Reason codes the server gives for a file it did not take (others → `other`). */
export const FILE_REASONS = { path: 'path', binary: 'binary', not_text: 'not_text', too_large: 'big',
  too_many: 'count', total: 'total', symlink: 'symlink', submodule: 'submodule', duplicate: 'duplicate',
  not_found: 'not_found' };
/** The locale key (under `…sk.files.reason.`) of a reason code. */
export const fileReason = r => (Object.hasOwn(FILE_REASONS, r) ? FILE_REASONS[r] : 'other');

/**
 * The bundled-files digest to send with an import or an update: the one the
 * person reviewed (`''` = reviewed «no files», so stored ones are cleared on
 * an update), or null when the folder could not be listed (text only; the
 * stored files are kept).
 */
export function reviewedFiles(pv) {
  if (!pv) return null;
  if ((pv.notes || []).includes('files_unavailable')) return null;
  return pv.files_sha256 || '';
}

/** The scripts a reviewed skill's folder ships ({n, names}); n = 0 when none. */
export function folderScripts(skill) {
  const f = skill && skill.folder;
  const names = f && f.has_scripts && Array.isArray(f.scripts) ? f.scripts : [];
  return { n: names.length, names: names.slice(0, 8) };
}
