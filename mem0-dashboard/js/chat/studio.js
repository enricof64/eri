// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Agent Studio (docs/brain-assist/SPEC.md §17.7, §19.8) — the pure part: the
 * Studio's lists, the tool picker grouped by source, the portable preset
 * format, the test chat's draft agent, tool-source status and templates.
 * No DOM here, so that `node --test` can cover it (tests/studio.test.mjs);
 * the page is js/chat/studio-ui.js.
 *
 * ONE PRESET FORMAT: the keys of the packaged agents' JSON
 * (integrations/mealie/agent/eri-chef.json): name, emoji, color, description,
 * visibility, model, tools, starters, instructions (+ knowledge when set).
 */

export const SUBVIEWS = ['agents', 'presets', 'sources', 'skills'];
export const PRESET_KEYS = ['name', 'emoji', 'color', 'description', 'visibility', 'model', 'tools',
  'starters', 'instructions'];
export const PRESET_MAX_BYTES = 64000;
export const DEVICE_ALL = 'device:*';

/** The Studio's agent list: mine, of my shared accounts, published by others. */
export function studioGroups(agents, userId) {
  const live = (agents || []).filter(a => a && !a.archived);
  const byName = (x, y) => String(x.name || '').localeCompare(String(y.name || ''));
  return {
    mine: live.filter(a => a.owner === userId).sort(byName),
    shared: live.filter(a => a.owner !== userId && a.editable).sort(byName),
    others: live.filter(a => a.owner !== userId && !a.editable).sort(byName),
  };
}

/** Prefix of a server's exposed tool names (`mcp__` or `oapi__`). */
export function serverPrefix(protocol) {
  return protocol === 'openapi' ? 'oapi__' : 'mcp__';
}

/**
 * The tool catalogue (`GET /v1/agents/tools`) grouped by source: built-in
 * tools, then one group per connected server (by name), then the phone.
 * A server group carries the pattern that selects the whole server.
 */
export function toolGroups(catalogue) {
  const builtin = { key: 'builtin', kind: 'builtin', tools: [] };
  const device = { key: 'device', kind: 'device', pattern: DEVICE_ALL, tools: [] };
  const servers = new Map();
  for (const x of catalogue || []) {
    if (!x || !x.name) continue;
    if (x.kind === 'device') { if (x.name !== DEVICE_ALL) device.tools.push(x); continue; }
    if (x.kind === 'mcp') {
      const slug = x.server_slug || String(x.name).split('__')[1] || '';
      const key = x.group || `${x.protocol || 'mcp'}:${slug}`;
      if (!servers.has(key)) {
        servers.set(key, { key, kind: 'server', server: x.server || slug, slug, serverId: x.server_id || '',
          protocol: x.protocol || 'mcp', pattern: `${serverPrefix(x.protocol)}${slug}__*`, tools: [] });
      }
      servers.get(key).tools.push(x);
      continue;
    }
    builtin.tools.push(x);
  }
  const list = [...servers.values()].sort((a, b) => String(a.server).localeCompare(String(b.server)));
  return [builtin, ...list, device].filter(g => g.tools.length || g.kind === 'device');
}

/** Is this tool selected, directly or through its group's pattern? */
export function isSelected(selected, name, group) {
  const sel = selected || [];
  return sel.includes(name) || !!(group && group.pattern && sel.includes(group.pattern));
}

/** 'all' (the group pattern, or every tool), 'some' or 'none'. */
export function groupState(group, selected) {
  const sel = selected || [];
  if (group.pattern && sel.includes(group.pattern)) return 'all';
  const n = group.tools.filter(t => sel.includes(t.name)).length;
  if (!n) return 'none';
  return n === group.tools.length && !group.pattern ? 'all' : 'some';
}

/**
 * Select or clear a whole group. A server or the phone is selected through
 * its pattern (it then also covers tools the server adds later); the
 * built-in tools one by one.
 */
export function toggleGroup(selected, group, on) {
  const names = new Set(group.tools.map(t => t.name));
  let out = (selected || []).filter(n => !names.has(n) && n !== group.pattern);
  if (on) out = out.concat(group.pattern ? [group.pattern] : group.tools.map(t => t.name));
  return Array.from(new Set(out));
}

/**
 * The all/some/none control of a connector (SPEC §245). `all` = its pattern,
 * `none` = nothing of it, `some` = the individual tools: from `all` every tool
 * stays selected (now by name, so the person can untick a few); from `none`
 * nothing changes (the caller opens the list).
 */
export function setGroupMode(selected, group, mode) {
  if (mode === 'all') return toggleGroup(selected, group, true);
  if (mode === 'none') return toggleGroup(selected, group, false);
  if (groupState(group, selected) === 'all' && group.pattern) {
    const names = group.tools.map(t => t.name);
    return Array.from(new Set((selected || []).filter(n => n !== group.pattern).concat(names)));
  }
  return (selected || []).slice();
}

/**
 * One tool on or off. Turning one tool off inside a group selected by its
 * pattern expands the pattern into the other tools of the group.
 */
export function toggleTool(selected, name, group, on) {
  let out = (selected || []).slice();
  if (group && group.pattern && out.includes(group.pattern)) {
    if (on) return out;
    out = out.filter(n => n !== group.pattern).concat(group.tools.map(t => t.name).filter(n => n !== name));
    return Array.from(new Set(out));
  }
  out = out.filter(n => n !== name);
  if (on) out.push(name);
  return out;
}

/** Selected entries the catalogue does not list (patterns, tools of servers not connected). */
export function extraSelected(selected, groups) {
  const known = new Set();
  for (const g of groups || []) {
    if (g.pattern) known.add(g.pattern);
    for (const t of g.tools) known.add(t.name);
  }
  return (selected || []).filter(n => !known.has(n));
}

/** The portable preset of an agent (same keys and order as the packaged ones). */
export function presetFromAgent(a) {
  const out = {
    name: a?.name || '', emoji: a?.emoji || null, color: a?.color || null,
    description: a?.description || '', visibility: a?.visibility || 'private', model: a?.model || null,
    tools: Array.isArray(a?.tools) ? a.tools.slice() : (a?.tools === undefined ? null : a.tools),
    starters: (a?.starters || []).slice(), instructions: a?.instructions || '',
  };
  if (a?.knowledge && a.knowledge.length) out.knowledge = a.knowledge.slice();
  if (a?.summary) out.summary = a.summary;    // SPEC §117: its line in ERI's roster
  if (a?.keywords && a.keywords.length) out.keywords = a.keywords.slice();  // SPEC §154
  return out;
}

/** A preset file's text → `{ preset }` or `{ error }` (`size`, `json`, `shape`, `name`). */
export function parsePreset(text) {
  const s = String(text ?? '');
  if (s.length > PRESET_MAX_BYTES) return { error: 'size' };
  let d;
  try { d = JSON.parse(s); } catch { return { error: 'json' }; }
  if (!d || typeof d !== 'object' || Array.isArray(d)) return { error: 'shape' };
  if (!String(d.name || '').trim()) return { error: 'name' };
  if (d.tools !== undefined && d.tools !== null && !Array.isArray(d.tools)) return { error: 'shape' };
  const preset = {};
  for (const k of PRESET_KEYS.concat(['knowledge'])) if (k in d) preset[k] = d[k];
  return { preset };
}

/** `ERI Chef` → `eri-chef.agent.json`. */
export function exportFileName(name) {
  const base = String(name || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);
  return (base || 'agent') + '.agent.json';
}

/** The unsaved agent of a test turn (`agent_draft`), from the builder's API body. */
export function draftFromBody(body) {
  const b = body || {};
  return {
    name: String(b.name || '').trim() || 'Draft', instructions: b.instructions || '',
    model: b.model || null, tools: b.tools === undefined ? null : b.tools, knowledge: b.knowledge || [],
  };
}

/** A tool source's state at a glance: `{ tone, key }` (key under tab.chat.studio.src.state). */
export function sourceState(s) {
  if (!s) return { tone: 'idle', key: 'unknown' };
  if (!s.enabled) return { tone: 'warn', key: 'off' };
  // SPEC §247: an OAuth source waits for the person to sign in (not an error of the server)
  if (s.auth_type === 'oauth' && s.oauth && s.oauth.status === 'needs_reauth') return { tone: 'err', key: 'needs_reauth' };
  if (s.auth_type === 'oauth' && s.oauth && s.oauth.status !== 'connected') return { tone: 'warn', key: 'connect' };
  if (s.last_error) return { tone: 'err', key: 'error' };
  if (!s.tools_fetched_at) return { tone: 'busy', key: 'pending' };
  if (!s.tools_available) return { tone: 'warn', key: 'no_tools' };
  return { tone: 'ok', key: 'ok' };
}

/** Templates by group, in the server's group order; empty groups dropped. */
export function groupTemplates(templates, groups) {
  const order = (groups && groups.length) ? groups : Array.from(new Set((templates || []).map(t => t.group)));
  return order.map(g => ({ group: g, items: (templates || []).filter(t => t.group === g) }))
    .filter(x => x.items.length);
}

/** A template's form values → `{ values, missing }` (required keys left empty). */
export function templateValues(tpl, raw) {
  const values = {};
  const missing = [];
  for (const f of (tpl && tpl.fields) || []) {
    const v = String((raw || {})[f.key] ?? '').trim() || String(f.default || '');
    if (f.required && !v) missing.push(f.key);
    if (v) values[f.key] = v;
  }
  return { values, missing };
}

/** Agents (of a list) whose tools reach a server, by its slug and protocol. */
export function agentsUsing(agents, slug, protocol) {
  const prefix = `${serverPrefix(protocol)}${slug}__`;
  return (agents || []).filter(a => Array.isArray(a.tools) && a.tools.some(t => String(t).startsWith(prefix)));
}

/** Owners a new agent or source may belong to: me, then my shared accounts. */
export function ownerChoices(me) {
  if (!me) return [];
  const mine = me.user_id;
  const declared = String(me.declared_scope || '').split('+');
  return [mine].concat((me.scope || []).filter(s => s !== mine && declared.includes(s)));
}

/**
 * Catalog rows for the agents part of Catalogo tab.
 * Merges bundled presets with hub items when hubData is provided.
 * @param {Object|null} hubData - Hub data with items[], hubs[] (from /v1/hub/catalog), or null for fallback
 * @param {Array} presets - Preset items (packaged agents)
 * @param {Array} agents - Installed agents (for version comparison)
 * @returns {Array} Agent rows for display
 */
export function catalogAgentRows(hubData, presets, agents) {
  if (hubData && Array.isArray(hubData.items)) {
    const rows = [];
    for (const item of hubData.items) {
      if (item.kind !== 'agent') continue;
      const bundled = item.hub === 'bundled';
      const installed = (agents || []).find(a => a && a.id === item.installed_id);
      let action = 'review';
      if (!item.installed_id) {
        action = bundled ? 'install' : 'review';
      } else {
        // SPEC §186.4: «Ignora» hides that hub version (a newer one shows again)
        if (installed && installed.hub && installed.hub.sha256 && item.sha256 && installed.hub.sha256 !== item.sha256
            && installed.hub.ignored !== item.sha256) {
          action = 'update';
        } else {
          action = 'open';
        }
      }
      const origin = bundled ? null : (
        (hubData.hubs || []).find(h => h.id === item.hub)?.name || item.hub
      );
      rows.push({
        key: item.key,
        name: item.name || item.id,
        description: item.description || '',
        emoji: item.emoji || null,
        origin: origin,
        action: action,
        installedId: item.installed_id || null,
        missing: item.missing_servers || [],
        presetId: bundled ? item.id : null,
        verified: item.verified !== false,
      });
    }
    return rows;
  }
  // Fallback: use presets
  return (presets || []).map(p => ({
    key: `bundled:agent:${p.id}`,
    name: p.name || p.id,
    description: p.description || '',
    emoji: p.emoji || null,
    origin: null,
    action: p.installed_id ? 'open' : 'install',
    installedId: p.installed_id || null,
    missing: p.missing_servers || [],
    presetId: p.id,
    verified: true,
  }));
}

/**
 * Find the first integrated source that matches a template.
 * @param {string} templateId - The template id (e.g. a tool's server slug)
 * @param {Array} items - Integrations items (from /v1/integrations)
 * @returns {Object|null} First integrated item or null
 */
export function integratedFor(templateId, items) {
  return (items || []).find(item =>
    item && item.template === templateId && (item.state === 'connected' || item.state === 'provided_by_server')
  ) || null;
}

// ── backups (SPEC §186) ─────────────────────────────────────────────────────

export const BUNDLE_FORMAT = 'eri.agents-bundle';
export const BUNDLE_MAX_BYTES = 2000000;
export const IMPORT_MODES = ['copy', 'overwrite', 'skip'];

/**
 * An import file's text → `{ bundle, count }` or `{ error }` (`size`, `json`,
 * `shape`, `version`). A bundle, a single preset or a list of presets: the
 * server validates each entry; this only catches what is obviously not one.
 */
export function parseImport(text) {
  const s = String(text ?? '');
  if (s.length > BUNDLE_MAX_BYTES) return { error: 'size' };
  let d;
  try { d = JSON.parse(s); } catch { return { error: 'json' }; }
  if (Array.isArray(d)) return d.length ? { bundle: d, count: d.length } : { error: 'shape' };
  if (!d || typeof d !== 'object') return { error: 'shape' };
  if ('format' in d) {
    if (d.format !== BUNDLE_FORMAT || !Array.isArray(d.agents) || !d.agents.length) return { error: 'shape' };
    if (typeof d.version !== 'number' || d.version > 1) return { error: 'version' };
    return { bundle: d, count: d.agents.length };
  }
  if (!String(d.name || '').trim()) return { error: 'name' };
  return { bundle: d, count: 1 };
}

/** `eri-agents-2026-11-08.json` (the date of `now`, local). */
export function bundleFileName(now = new Date()) {
  const p = n => String(n).padStart(2, '0');
  return `eri-agents-${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}.json`;
}

/** The import's decisions for the server: index → mode, only for conflicts. */
export function importDecisions(results, chosen) {
  const out = {};
  for (const r of results || []) {
    if (!r || !r.target) continue;
    const m = (chosen || {})[r.index];
    if (IMPORT_MODES.includes(m)) out[String(r.index)] = m;
  }
  return out;
}

/** Counts of a plan/result: `{ create, copy, overwrite, skip, error, conflicts }`. */
export function importCounts(results) {
  const c = { create: 0, copy: 0, overwrite: 0, skip: 0, error: 0, conflicts: 0 };
  for (const r of results || []) {
    if (r.action in c) c[r.action] += 1;
    if (r.target) c.conflicts += 1;
  }
  return c;
}

/** The hub update's field changes for display: `[{ field, who }]`, who = hub | mine | both | conflict. */
export function updateChanges(changes) {
  return (changes || []).map(c => ({
    field: c.field,
    who: c.conflict ? 'conflict' : (c.hub && c.mine ? 'both' : (c.hub ? 'hub' : 'mine')),
  }));
}
