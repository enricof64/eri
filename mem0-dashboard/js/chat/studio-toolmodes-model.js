// SPDX-License-Identifier: AGPL-3.0-only
// Per-agent tool authorisation (SPEC §891): the pure part of the Agent Studio «Tool permissions» section. No DOM,
// no fetch, no i18n import, so `node --test mem0-dashboard/tests/` covers it (tests/studio-toolmodes.test.mjs).
//
// Nothing here decides anything: the default of a tool, the mode in force, the safety floor («locked») and every
// refusal are the server's. This only shapes what it sent (GET /v1/agents/{id}/tool-modes) and what the person
// clicked (PUT, `{modes: {selector: 'allow'|'ask'|'deny'|null}}`, null = back to the default).

export const MODES = ['allow', 'ask', 'deny'];
export const KINDS = ['read', 'preview', 'write', 'destructive'];
/** The reasons the server gives for a tool that can never be `allow`; anything else reads as «other». */
export const LOCK_REASONS = ['name_destructive', 'name_outbound', 'name_payment', 'name_credential', 'name_hardware',
  'confirm_step', 'destructive_hint', 'token_arg', 'schema_changed', 'operator_list', 'operator_policy', 'not_manager'];

/** The server flag (catalogue `autonomy.tool_modes`): a client never probes the route. */
export const available = caps => !!(caps && caps.tool_modes);

export const kindOf = tool => (KINDS.includes(tool && tool.kind) ? tool.kind : 'write');
export const lockKey = code => (LOCK_REASONS.includes(code) ? code : 'other');
/** A read or a preview changes nothing: it is the «reads» of the bulk buttons. */
export const isRead = tool => ['read', 'preview'].includes(kindOf(tool));

/** What the three-state control shows for one tool: which button is on, which is disabled and why. */
export function controls(tool) {
  const mode = MODES.includes(tool && tool.mode) ? tool.mode : 'ask';
  const locked = (tool && tool.locked) || null;
  // a preview step cannot be put behind a card (its approved result never reaches the model)
  return MODES.map(m => ({ mode: m, on: m === mode, disabled: (m === 'allow' && !!locked && !isRead(tool)) || (m === 'ask' && !!(tool && tool.ask_blocked)) }));
}

/** A tool matches the search box: name, title or description, case-insensitive, every word. */
export function matches(tool, q) {
  const words = String(q || '').toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = `${tool.name || ''} ${tool.title || ''} ${tool.description || ''} ${tool.kind || ''}`.toLowerCase();
  return words.every(w => hay.includes(w));
}

/** The integrations with only the tools that match (an empty integration is dropped while searching). */
export function filterServers(servers, q) {
  const list = Array.isArray(servers) ? servers : [];
  if (!String(q || '').trim()) return list;
  return list.map(s => ({ ...s, tools: (s.tools || []).filter(t => matches(t, q)) })).filter(s => s.tools.length);
}

/** How many tools of an integration are allow / ask / deny right now. */
export function counts(server) {
  const out = { allow: 0, ask: 0, deny: 0 };
  for (const t of (server && server.tools) || []) { if (out[t.mode] !== undefined) out[t.mode] += 1; }
  return out;
}

/** The PUT body of a bulk action over the (filtered) integrations:
 *  `reads_allow` puts every read and preview back to «allow», `writes_ask` every write and destructive tool to
 *  «ask», `reset` clears every stored choice. A tool already right is left out; a mode equal to the default is
 *  sent as null (no row), so a tool nobody configured stays exactly as it was. Locked tools are never widened. */
export function bulk(servers, action) {
  const modes = {};
  for (const s of servers || []) {
    for (const t of s.tools || []) {
      let want;
      if (action === 'reset') want = t.default;
      else if (action === 'reads_allow') want = isRead(t) ? 'allow' : null;
      else if (action === 'writes_ask') want = !isRead(t) ? 'ask' : null;
      else want = null;
      if (!want) continue;
      if (want === 'allow' && t.locked && !isRead(t)) continue;
      const target = want === t.default ? null : want;
      if ((t.set || null) === target) continue;
      modes[t.selector] = target;
    }
  }
  return modes;
}

export const putBody = modes => ({ modes });

/** The tool the person clicked: a single-entry change, null when it already is that. */
export function change(tool, mode) {
  if (!tool || !MODES.includes(mode) || tool.mode === mode) return null;
  if (mode === 'allow' && tool.locked && !isRead(tool)) return null;
  if (mode === 'ask' && tool.ask_blocked) return null;
  return { [tool.selector]: mode === tool.default ? null : mode };
}

/** Server error code → the key suffix of the message the person reads (else the server's own text). */
export function errorKey(err) {
  const c = String((err && (err.code || (err.body && err.body.code))) || '');
  if (/tool_mode_floor/.test(c)) return 'floor';
  if (/tool_mode_forbidden/.test(c)) return 'forbidden';
  if (/tool_mode_preview/.test(c)) return 'preview';
  if (/tool_unknown/.test(c)) return 'unknown';
  return '';
}

/** One history line of GET .../tool-modes/history in the person's words (`t` is the i18n function). */
export function historyLine(h, t, fmt) {
  const to = h.after || 'default';
  return t('tab.chat.studio.tmodes.history_line', { tool: h.tool, server: h.server_name || h.server || '', to: t(`tab.chat.studio.tmodes.mode.${to === 'default' ? 'default' : to}`), at: h.at ? fmt(h.at * 1000) : '' });
}
