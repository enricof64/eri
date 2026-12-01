// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The person's spaces and the «Modalità Lavoro» toggle (SPEC §56, §131).
 *
 * There is no active space: no switcher, nothing «entered», nothing stored
 * (SPEC §131). A work space is reached through what lives in it — a project,
 * a ticket, a conversation — and the request names it (or the server derives
 * it, SPEC §128). The state lives in space-state.js (a leaf); this module
 * loads the list, reads a deep link, and draws the lens toggle.
 *
 * «Modalità Lavoro» (per device): on, the shell shows the work navigation
 * first and the top bar an amber «LAVORO» pill; `html[data-space="work"]` is
 * set for the CSS. Off, the personal shell. Shown only to a person with at
 * least one work space.
 *
 * Deep links: `?space=<id>` (with `project` or `settings`, SPEC §54.6) opens
 * that thing in that space; a space the person does not have is refused with
 * a toast and the dashboard stays where it was.
 */
import { api } from './api.js';
import { escHtml, toast, icon } from './ui.js';
import { t } from './i18n.js';
import * as SS from './space-state.js';

let last = null;              // the last GET /v1/spaces
let onLens = () => {};

/** The name to show: Personal is translated, a work space is its own name. */
export function spaceName(s) {
  if (!s || s.kind === 'personal') return t('app.space.personal');
  return s.name || t('app.space.work');
}

/**
 * Loads the person's spaces and reads the deep link's space (consumed from
 * the URL). Returns the linked work space, or null. `cb` runs when the lens
 * is toggled.
 */
export async function initSpaces(cb) {
  if (cb) onLens = cb;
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
  const had = SS.workMode();
  try { last = await api('/v1/spaces', { space: false }); } catch { return; }
  SS.setSpaces(last);
  render();
  if (had !== SS.workMode()) onLens();
}

/** Turns «Modalità Lavoro» on or off on this device (remembered there). */
export function toggleWorkMode(on = !SS.workMode()) {
  if (!SS.hasWorkSpaces()) return;
  SS.setLens(on, { remember: true });
  render();
  onLens();
}

/** Draws the lens toggle, the pill and the CSS marker. */
export function render() {
  const lens = SS.workMode();
  const show = SS.hasWorkSpaces();
  const el = document.getElementById('space-switch');
  if (el) {
    el.innerHTML = show ? `<button type="button" class="seg-item${lens ? ' active' : ''}" data-action="work-mode"
        aria-pressed="${String(lens)}">${icon('work', { size: 16 })}<span class="seg-label">${escHtml(t('app.lens.label'))}</span></button>` : '';
    el.hidden = !show;
    el.style.display = show ? '' : 'none';
  }
  const mobile = document.getElementById('space-switch-m');
  if (mobile) { mobile.innerHTML = ''; mobile.hidden = true; mobile.style.display = 'none'; }
  const root = document.documentElement;
  // One work space: its colour tints the shell; with several, no single one does.
  const only = SS.workSpaces().length === 1 ? SS.workSpaces()[0] : null;
  if (lens) {
    root.dataset.space = 'work';
    const color = only ? SS.safeColor(only.color) : '';
    if (color) root.style.setProperty('--space-color', color);
    else root.style.removeProperty('--space-color');
  } else {
    delete root.dataset.space;
    root.style.removeProperty('--space-color');
  }
  const badge = document.getElementById('space-badge');
  if (badge) {
    badge.hidden = !lens;
    badge.textContent = lens ? t('app.space.work') : '';
    badge.title = lens ? t('app.lens.on') : '';
  }
}
