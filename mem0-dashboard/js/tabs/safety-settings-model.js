// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Impostazioni → Sicurezza di ERI Code (SPEC §857): what Classic does without asking, per person. The pure part: normalising what
 * the server sends (tolerant: the smoke test answers `{}`), the host list, the patches. The server validates every rule again and
 * owns the shipped minimum; this only keeps the form from sending what it knows is wrong.
 */
export const AUTONOMY = ['classic', 'plan', 'semi_auto', 'full_auto'];
export const TOOLCHAIN = ['pytest', 'python_tools', 'linters', 'js_tests', 'js_scripts', 'go', 'cargo', 'make', 'git_read', 'git_local'];
export const MAX_HOSTS = 20;
const HOST = /^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$/;
const BAD_SUFFIX = ['.local', '.internal', '.lan', '.home', '.localhost', '.corp', '.intranet', '.test', '.invalid', '.example'];

const arr = v => (Array.isArray(v) ? v.map(String) : []);

export function normalize(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  const s = r.settings && typeof r.settings === 'object' ? r.settings : {};
  const locked = r.locked && typeof r.locked === 'object' ? r.locked : {};
  return {
    settings: {
      relaxed: s.relaxed !== false,
      known_hosts_extra: arr(s.known_hosts_extra),
      own_toolchain: Array.isArray(s.own_toolchain) ? arr(s.own_toolchain).filter(x => TOOLCHAIN.includes(x)) : [...TOOLCHAIN],
      default_autonomy: AUTONOMY.includes(s.default_autonomy) ? s.default_autonomy : 'classic',
      human_gate_default: s.human_gate_default !== false,
    },
    maxHosts: Number(r.limits && r.limits.max_hosts) || MAX_HOSTS,
    locked: { armed: arr(locked.guard_armed_by), notArmed: arr(locked.guard_not_armed_by), hard: arr(locked.hard_denies) },
    audit: (Array.isArray(r.audit) ? r.audit : []).filter(a => a && typeof a === 'object')
      .map(a => ({ at: Number(a.at) || 0, by: a.by === 'web' ? 'web' : 'app', fields: arr(a.fields) })).reverse(),
  };
}

/** One host per line (or comma): [{hosts, invalid}] — the same rule as the server's, so a mistake is shown before the request. */
export function parseHosts(text, max = MAX_HOSTS) {
  const hosts = []; const invalid = [];
  for (const raw of String(text || '').split(/[\n,;]+/)) {
    const h = raw.trim().toLowerCase().replace(/\.+$/, '');
    if (!h) continue;
    if (!HOST.test(h) || BAD_SUFFIX.some(x => h.endsWith(x)) || /^[0-9.]+$/.test(h)) invalid.push(raw.trim());
    else if (!hosts.includes(h)) hosts.push(h);
  }
  if (hosts.length > max) invalid.push(`> ${max}`);
  return { hosts, invalid };
}

/** The body of a PUT for one field. */
export function patch(field, value) {
  if (field === 'own_toolchain') return { own_toolchain: TOOLCHAIN.filter(id => value.includes(id)) };
  return { [field]: value };
}

/** The toolchain list with one entry switched on or off. */
export function toggled(current, id, on) {
  const set = new Set(current);
  if (on) set.add(id); else set.delete(id);
  return TOOLCHAIN.filter(x => set.has(x));
}

/** Is a refusal «this client may not change them» (the server's `safety.not_allowed`)? */
export const notAllowed = e => !!e && (e.code === 'safety.not_allowed' || e.status === 403);
