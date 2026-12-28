// SPDX-License-Identifier: MPL-2.0
/**
 * Shared connector configuration check.
 * A shared connector counts as configured only when at least one field holds a
 * value: an empty config with no required fields is NOT configured.
 */
export function sharedConfigured(config) {
  return Object.values(config || {}).some(v => v !== null && v !== undefined && String(v).trim() !== '');
}

// ── Integrations status (brain-assist) ────────────────────────────────────────
export const INTEGRATION_STATES = ['connected', 'needs_action', 'off', 'provided_by_server', 'unavailable'];

/**
 * Convert array from GET /v1/integrations to {id: item} map.
 * Tolerant: null/undefined/{} → {}
 */
export function integrationsById(payload) {
  const items = Array.isArray(payload?.items) ? payload.items : [];
  return Object.fromEntries(items.map(item => [item.id, item]));
}

/**
 * CSS class for state chip.
 * connected/provided_by_server → 'set-chip--ok'
 * needs_action → 'set-chip--bad'
 * off/unavailable/unknown → ''
 */
export function integrationChipClass(state) {
  if (state === 'connected' || state === 'provided_by_server') return 'set-chip--ok';
  if (state === 'needs_action') return 'set-chip--bad';
  return '';
}

/**
 * i18n key for state label.
 * Unknown state → 'tab.sistema.int.state.off'
 */
export function integrationStateKey(state) {
  if (INTEGRATION_STATES.includes(state)) return `tab.sistema.int.state.${state}`;
  return 'tab.sistema.int.state.off';
}

/**
 * Text of the reason.
 * For reason `missing_fields` always return item.message (field names).
 * Otherwise use t() with fallback to item.message.
 */
export function integrationReason(item, t) {
  if (item.reason === 'missing_fields') return item.message || '';
  const key = `tab.sistema.int.reason.${item.reason}`;
  return t(key, item.reason_args || null, item.message || '');
}
