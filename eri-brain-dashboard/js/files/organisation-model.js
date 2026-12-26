// SPDX-License-Identifier: MPL-2.0
/**
 * Files > Organisation (SPEC §999.2), pure part: no DOM, no fetch, so `node --test` covers it.
 * The policy of a space lives in the space (`.eri-filing.json`); the server validates it again, so this file only builds the edits.
 */

export const SETTINGS_URL = '/assist/v1/app/settings/filing';
export const ABOUT_MAX = 200;
/** The sources a person chooses a mode for, in the order they are shown (the server knows more; these are the ones a space receives). */
export const SOURCES = ['mail_attachment', 'inbox', 'chat_export', 'phone_upload'];
export const MODES = ['ask', 'auto', 'silent'];

export const policyUrl = space => `/assist/v1/filing/policy/${encodeURIComponent(space)}`;

/** The folders of the taxonomy as a flat list for display: `{ id, path: [names], depth, about, sensitive, planned }`; `id` is the
 *  position path ("0", "0.1") that `setAbout` takes. A node without a uid is only planned: it is created when the person approves it. */
export function flatten(policy) {
  const out = [];
  const walk = (nodes, trail, ids) => (nodes || []).forEach((n, i) => {
    const id = [...ids, i].join('.');
    out.push({ id, path: [...trail, n.name], depth: ids.length + 1, about: n.about || '', sensitive: n.sensitive || '', planned: !n.uid, role: n.role });
    walk(n.children, [...trail, n.name], [...ids, i]);
  });
  walk(policy?.taxonomy, [], []);
  return out;
}

/** The text a person typed for `what goes here`: trimmed, no control characters, at most ABOUT_MAX. `null` when it is too long. */
export function cleanAbout(text) {
  const s = String(text ?? '').replace(/[\u0000-\u001f\u007f]/g, ' ').replace(/\s+/g, ' ').trim();
  return s.length > ABOUT_MAX ? null : s;
}

/** A copy of the policy with the `about` of the node at position `id` replaced (empty = removed). The input is not changed. */
export function setAbout(policy, id, text) {
  const t = cleanAbout(text);
  if (t === null) return null;
  const next = structuredClone(policy);
  let list = next.taxonomy, node = null;
  for (const part of String(id).split('.')) {
    node = list?.[Number(part)];
    if (!node) return null;
    list = node.children;
  }
  if (t) node.about = t; else delete node.about;
  return next;
}

/** A copy without the rule `ruleId`, or null when there is no such rule. */
export function removeRule(policy, ruleId) {
  if (!(policy?.rules || []).some(r => r.id === ruleId)) return null;
  const next = structuredClone(policy);
  next.rules = next.rules.filter(r => r.id !== ruleId);
  return next;
}

/** The mode of (space, source) from the person's settings; `ask` when nothing was chosen. */
export const modeOf = (settings, space, source) => settings?.modes?.by_space_source?.[`${space}:${source}`] || 'ask';

/** The `modes` body for a change of one (space, source): `ask` is the default, so it is stored as the absence of a choice. */
export function withMode(settings, space, source, mode) {
  const by = { ...(settings?.modes?.by_space_source || {}) };
  const key = `${space}:${source}`;
  if (mode === 'ask') delete by[key]; else by[key] = mode;
  return { default: 'ask', by_space_source: by };
}

/** Modes that are not offered yet: `auto` and `silent` open only after the evaluation gate (the server says so too). */
export const modeLocked = (mode, gatePassed) => mode !== 'ask' && !gatePassed;

/** The `spaces` body with one space allowed or not. */
export const withAllow = (settings, space, allow) => ({ ...(settings?.spaces || {}), [space]: { allow: !!allow } });

/** The key of the sentence for a failed request: the status and the server's stable code, never the server's text. */
export function errorKey(status, code) {
  if (code === 'filing.policy_conflict') return 'tab.files.org_conflict';
  if (code === 'filing.owner_only' || status === 403) return 'tab.files.org_owner_only';
  if (code === 'filing.gate_not_passed') return 'tab.files.org_gate_closed';
  if (status === 0) return 'tab.files.org_offline';
  if (status >= 500) return 'tab.files.org_unavailable';
  return 'tab.files.org_error';
}
