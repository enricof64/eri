// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI Hub — the pure part of the Studio's «Hub» tab: filtering items, permission
 * groups, install state logic, and the body to POST to /v1/hub/install. No DOM here,
 * so that `node --test` can cover it (tests/hub.test.mjs); the page is
 * js/chat/hub-ui.js.
 */

/**
 * Filter items by kind: '' = all, 'agent' or 'skill'.
 * Returns a new array.
 */
export function filterItems(items, kind) {
  if (!kind) return items || [];
  return (items || []).filter(i => i && i.kind === kind);
}

/**
 * All entries from perms (their tool names) pre-ticked.
 * Used to initialize the ticked set from the catalogue.
 * Returns an array of tool names in entries order.
 */
export function defaultTicked(perms) {
  if (!perms || !perms.entries) return [];
  return perms.entries.map(e => e.tool);
}

/**
 * Permissions grouped by entry.group: {all, read, write, server, device}.
 * Unknown groups → write (fail-closed). Entries preserved in order per group.
 * Returns object with arrays as values.
 */
export function permGroups(perms) {
  const out = { all: [], read: [], write: [], server: [], device: [] };
  if (!perms || !perms.entries) return out;
  for (const e of perms.entries) {
    const g = e.group || 'write';
    // Unknown groups are pushed to write (fail-closed)
    (out[g] || out.write).push(e);
  }
  return out;
}

/**
 * True when the final allowlist writes: any ticked entry has write:true,
 * OR ticked contains the special "*" entry (all tools, always writes).
 * Does NOT count connectors.
 * @param {object} perms - the permissions response from /v1/hub/items/.../permissions
 * @param {array} ticked - array of ticked entry.tool names
 * @return {boolean}
 */
export function writesTicked(perms, ticked) {
  if (!ticked || ticked.length === 0) return false;
  if (!perms || !perms.entries) return false;
  // Check if "*" (all tools) is ticked — that's always a write
  if (ticked.includes('*')) return true;
  // Check if any ticked entry has write:true
  const tickedSet = new Set(ticked);
  for (const e of perms.entries) {
    if (tickedSet.has(e.tool) && e.write && !dropped(e)) return true;
  }
  return false;
}

/**
 * A literal built-in the person does not have: the server drops it on
 * install (it can never run), so it does not make the selection a writing
 * one — the same rule as the server's `permissions.writes_of`.
 */
export function dropped(e) {
  return !!e && (e.group === 'read' || e.group === 'write') && !e.available && !/[*?]/.test(String(e.tool || ''));
}

/**
 * Install state validation. Determines if the hub item can be installed and why not.
 * @param {object} cur - the current item from /v1/hub/items/.../permissions (has verified, permissions, etc.)
 * @param {array} ticked - the ticked entry.tool names
 * @param {boolean} confirm - whether the user has confirmed unverified
 * @param {boolean} allowed - whether HUB_ALLOW_UNVERIFIED_WRITES is set
 * @return {{ok: boolean, reason: null|'confirm'|'writes'}}
 */
export function installState(cur, ticked, confirm, allowed) {
  if (!cur) return { ok: false, reason: null };

  // If not verified and not confirmed → need confirmation
  if (!cur.verified && !confirm) {
    return { ok: false, reason: 'confirm' };
  }

  // If not verified, writes attempted, and not allowed → blocked
  if (!cur.verified && !allowed && writesTicked(cur.permissions, ticked)) {
    return { ok: false, reason: 'writes' };
  }

  return { ok: true, reason: null };
}

/**
 * The body to POST to /v1/hub/install. Includes tools only for agents.
 * Tools are in entries order, filtered by ticked items.
 * @param {object} cur - the item from /v1/hub/items/.../permissions
 * @param {array} ticked - the ticked entry.tool names
 * @param {boolean} confirm - unverified confirmation flag
 * @param {string} lang - the language code
 * @return {{hub, kind, id, sha256, commit, lang, confirm_unverified, tools?}}
 */
export function installBody(cur, ticked, confirm, lang) {
  if (!cur || !cur.item) return {};
  const item = cur.item;
  const body = {
    hub: item.hub,
    kind: item.kind,
    id: item.id,
    sha256: cur.sha256,
    lang,
  };
  if (cur.commit) body.commit = cur.commit;
  if (confirm) body.confirm_unverified = true;
  // Tools only for agents, in entries order
  if (item.kind === 'agent' && ticked && ticked.length > 0) {
    const tickedSet = new Set(ticked);
    const tools = [];
    for (const e of (cur.permissions?.entries || [])) {
      if (tickedSet.has(e.tool)) {
        tools.push(e.tool);
      }
    }
    if (tools.length > 0) body.tools = tools;
  }
  return body;
}

/**
 * Badge key from item.badge: 'bundled', 'official', else 'external' (the API's 'other').
 * @param {object} item - the hub item
 * @return {string}
 */
export function badgeKey(item) {
  const badge = item && item.badge;
  return badge === 'bundled' || badge === 'official' ? badge : 'external';
}

/**
 * Network keys from perms.network: array of 'web' and/or 'tool_servers'.
 * @param {object} perms - permissions object
 * @return {array}
 */
export function networkKeys(perms) {
  if (!perms || !perms.network) return [];
  return perms.network.filter(k => k === 'web' || k === 'tool_servers');
}
