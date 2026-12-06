// SPDX-License-Identifier: AGPL-3.0-only
/** Settings → Mail profiles: pure helpers (no DOM), unit-tested in tests/mail-profiles-model.test.mjs.
 *  The server (brain-assist `/v1/mail/profiles`, SPEC §845) is the authority: this file only shapes what the page draws and sends.
 *  Presets, tools, actions, limits and mailboxes come from the server's catalog; none is written here. */

export const MODES = ['draft', 'auto', 'notify_only'];

export function normalize(raw) {
  const d = raw && typeof raw === 'object' ? raw : {};
  const cat = d.catalog && typeof d.catalog === 'object' ? d.catalog : {};
  const profiles = Object.values(d.profiles && typeof d.profiles === 'object' ? d.profiles : {})
    .filter(p => p && p.id).map(p => ({
      ...p, tools: Array.isArray(p.tools) ? p.tools : [], triage: p.triage && typeof p.triage === 'object' ? p.triage : {},
      limits: p.limits && typeof p.limits === 'object' ? p.limits : {}, project_id: p.project_id || null,
    }));
  const lists = d.lists || {};
  return {
    profiles,
    lists: { trusted: arr(lists.trusted), blocked: arr(lists.blocked), allowed: arr(lists.allowed) },
    spam: { header_score_max: num(d.spam && d.spam.header_score_max, 5), max_links: num(d.spam && d.spam.max_links, 5),
      llm_verdict: !(d.spam && d.spam.llm_verdict === false) },
    legacy: !!d.legacy_mode, live: !!d.live,
    catalog: {
      presets: cat.presets || {}, tools: cat.tools || {}, actions: cat.actions || {},
      accounts: arr(cat.accounts), limitMax: cat.limit_max || {}, maxPrompt: num(cat.max_prompt, 2000),
    },
  };
}

const arr = v => (Array.isArray(v) ? v.map(String) : []);
const num = (v, d) => (Number.isFinite(Number(v)) && v !== null && v !== '' ? Number(v) : d);

/** Profiles to show: all of them, or (opened from a project page) only the ones bound to that project. */
export function visibleProfiles(doc, projectId) {
  return projectId ? doc.profiles.filter(p => p.project_id === projectId) : doc.profiles;
}

/** A new profile of `preset`, with the preset's own defaults; `projectId` binds it to a project (null = none). */
export function newProfile(catalog, id, preset, projectId) {
  const pr = (catalog.presets || {})[preset] || {};
  const on = new Set(pr.actions_on || []);
  return {
    id, label: pr.label || id, enabled: false, preset, address: '', account: (catalog.accounts || [])[0] || '', prompt: '',
    tools: preset === 'repo_support' ? [...(pr.tools_max || [])] : [], reply_mode: pr.reply_mode || 'draft',
    limits: { ...(pr.limits || {}) }, signature_required: true,
    triage: Object.fromEntries((pr.actions_max || []).map(a => [a, on.has(a)])),
    use_allow_list: false, project_id: projectId || null, ticket: { space_id: '', project_id: '' },
  };
}

/** The tools / actions a preset offers (the server re-checks every one of them). */
export function offered(catalog, preset) {
  const pr = (catalog.presets || {})[preset] || {};
  return { tools: pr.tools_max || [], actions: pr.actions_max || [] };
}

/** Switching preset keeps what still fits and takes the new preset's defaults for the rest. */
export function switchPreset(catalog, profile, preset) {
  const fresh = newProfile(catalog, profile.id, preset, profile.project_id);
  const o = offered(catalog, preset);
  return { ...profile, preset, tools: profile.tools.filter(t => o.tools.includes(t)), reply_mode: fresh.reply_mode,
    triage: fresh.triage, limits: { ...fresh.limits, ...pick(profile.limits, Object.keys(fresh.limits)) } };
}

function pick(o, keys) { return Object.fromEntries(keys.filter(k => k in o).map(k => [k, o[k]])); }

/** PUT body of one profile: only what the server accepts (it rejects unknown fields). */
export function putBody(p) {
  return {
    label: String(p.label || '').slice(0, 60), enabled: !!p.enabled, preset: p.preset, address: String(p.address || '').trim(),
    account: String(p.account || ''), prompt: String(p.prompt || ''), tools: [...p.tools], reply_mode: p.reply_mode,
    limits: Object.fromEntries(Object.entries(p.limits).map(([k, v]) => [k, Math.max(0, Math.floor(Number(v) || 0))])),
    signature_required: true, triage: { ...p.triage }, use_allow_list: !!p.use_allow_list,
    project_id: p.project_id || null, ticket: { space_id: (p.ticket || {}).space_id || '', project_id: (p.ticket || {}).project_id || '' },
  };
}

/** One entry per line or comma; lower-cased, de-duplicated. */
export function parseList(text) {
  return [...new Set(String(text || '').split(/[\s,;]+/).map(s => s.trim().toLowerCase()).filter(Boolean))];
}

export const listText = list => (list || []).join('\n');

/** Local, cosmetic check before the round trip; the server is the real validator. Returns an i18n key suffix or ''. */
export function problem(p) {
  if (p.enabled && !p.address) return 'err_address';
  if (p.address && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(p.address)) return 'err_address_format';
  if (p.enabled && !p.account) return 'err_account';
  if (p.enabled && p.triage.create_task && !(p.ticket.space_id && p.ticket.project_id)) return 'err_ticket';
  return '';
}

export function isDirty(a, b) { return JSON.stringify(putBody(a)) !== JSON.stringify(putBody(b)); }

/** A fresh id from a label, free in the document. */
export function freeId(doc, label) {
  const base = (String(label || 'profile').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'profile')
    .replace(/^[^a-z]/, 'p$&').slice(0, 24);
  const used = new Set(doc.profiles.map(p => p.id));
  let id = base, i = 2;
  while (used.has(id)) id = `${base}-${i++}`;
  return id;
}
