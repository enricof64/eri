// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The person's spaces (SPEC §56, §131).
 *
 * There is no active space: no switcher, nothing «entered», nothing stored
 * (SPEC §131). A work space is reached through what lives in it — a project,
 * a ticket, a conversation — and the request names it (or the server derives
 * it, SPEC §128). The state lives in space-state.js (a leaf); this module
 * loads the list and reads a deep link. The «Modalità Lavoro» toggle and its
 * «LAVORO» pill are gone (SPEC §834).
 *
 * Deep links: `?space=<id>` (with `project` or `settings`, SPEC §54.6) opens
 * that thing in that space; a space the person does not have is refused with
 * a toast and the dashboard stays where it was.
 */
import { api } from './api.js';
import { toast } from './ui.js';
import { t } from './i18n.js';
import * as SS from './space-state.js';

let last = null;              // the last GET /v1/spaces
let onChange = () => {};

/** The name to show: Personal is translated, a work space is its own name. */
export function spaceName(s) {
  if (!s || s.kind === 'personal') return t('app.space.personal');
  return s.name || t('app.space.work');
}

/**
 * Loads the person's spaces and reads the deep link's space (consumed from
 * the URL). Returns the linked work space, or null. `cb` runs when the list
 * of spaces changes (`reloadSpaces`).
 */
export async function initSpaces(cb) {
  if (cb) onChange = cb;
  try { last = await api('/v1/spaces', { space: false }); } catch { last = null; }
  SS.setSpaces(last || {});
  const params = new URLSearchParams(location.search);
  const link = params.get('space') || '';
  const linked = SS.linkSpace(last, link);
  if (link) {
    params.delete('space');
    const q = params.toString();
    try { history.replaceState(null, '', location.pathname + (q ? `?${q}` : '') + location.hash); } catch { /* ok */ }
    if (SS.linkRefused(last, link)) toast(t('app.space.link_unavailable'));
  }
  render();
  return linked;
}

/** Re-reads the list (after Sistema → Spazi changed it). */
export async function reloadSpaces() {
  const had = SS.hasWorkSpaces();
  try { last = await api('/v1/spaces', { space: false }); } catch { return; }
  SS.setSpaces(last);
  render();
  if (had !== SS.hasWorkSpaces()) onChange();
}

/** Clears what the retired «Modalità Lavoro» marked on the page (the CSS marker of an older load). */
export function render() {
  const root = document.documentElement;
  delete root.dataset.space;
  root.style.removeProperty('--space-color');
}
