/**
 * Space management and the «LAVORO» pill (SPEC §56, design spaces-and-work §7.1).
 *
 * The switcher is no longer shown (SPEC §95.7): a work space becomes active by
 * opening a Progetti project or via a deep link `?space=<id>` (the push of a
 * work notification, SPEC §54.6). The state and the header live in
 * space-state.js (a leaf); this module manages switches and renders the pill.
 *
 * Signal: in a work space the top bar carries an amber «LAVORO» pill with the
 * space's name (redesign 2026-10: no coloured frame around the page), and
 * `html[data-space="work"]` is set for the CSS.
 *
 * Deep links: `?space=<id>` switches with a toast; a space the person does not
 * have is refused with a toast and the dashboard stays where it was.
 */
import { api } from './api.js';
import { escHtml, toast } from './ui.js';
import { t } from './i18n.js';
import * as SS from './space-state.js';

let last = null;              // the last GET /v1/spaces
let onChange = () => {};

/** The name to show: Personal is translated, a work space is its own name. */
export function spaceName(s) {
  if (!s || s.kind === 'personal') return t('app.space.personal');
  return s.name || t('app.space.work');
}

/** Loads the person's spaces and applies the stored choice or the link. */
export async function initSpaces(cb) {
  if (cb) onChange = cb;
  try { last = await api('/v1/spaces', { space: false }); } catch { last = null; }
  const params = new URLSearchParams(location.search);
  const link = params.get('space') || '';
  const chosen = SS.pickActive(last, SS.readStored(), link);
  SS.setSpaces(last || {}, chosen);
  if (link) {
    params.delete('space');
    const q = params.toString();
    try { history.replaceState(null, '', location.pathname + (q ? `?${q}` : '') + location.hash); } catch { /* ok */ }
    if (SS.linkRefused(last, link)) toast(t('app.space.link_unavailable'));
    else if (chosen) toast(t('app.space.switched', { name: spaceName(chosen) }));
  }
  render();
}

/** Re-reads the list (after Sistema → Spazi changed it); keeps the choice. */
export async function reloadSpaces() {
  const cur = SS.workSpace();
  try { last = await api('/v1/spaces', { space: false }); } catch { return; }
  const chosen = SS.pickActive(last, cur ? cur.id : '', '');
  const changed = (chosen ? chosen.id : '') !== (cur ? cur.id : '');
  SS.setSpaces(last, chosen);
  render();
  if (changed) onChange();
}

/** Switches to a space of the list ('' or a personal id = Personal). */
export function switchTo(id, { quiet = false } = {}) {
  if (!SS.switcherVisible(last)) return;
  const chosen = SS.isWorkId(id) ? SS.pickActive(last, id, '') : null;
  const cur = SS.workSpace();
  if ((chosen ? chosen.id : '') === (cur ? cur.id : '')) return;
  SS.setSpaces(last, chosen);
  render();
  if (!quiet) toast(t('app.space.switched', { name: spaceName(chosen || SS.personalSpace()) }));
  onChange();
}

function render() {
  const active = SS.workSpace();
  // The switcher is no longer shown (SPEC §95.7): the segmented control,
  // the mobile pill, and the click listener are all gone. Only the pill's
  // context (the data-space attribute and --space-color) remains for CSS.
  for (const id of ['space-switch', 'space-switch-m']) {
    const el = document.getElementById(id);
    if (!el) continue;
    el.innerHTML = '';
    el.hidden = true;
    el.style.display = 'none';
  }
  const root = document.documentElement;
  if (active) {
    root.dataset.space = 'work';
    const color = SS.safeColor(active.color);
    if (color) root.style.setProperty('--space-color', color);
    else root.style.removeProperty('--space-color');
  } else {
    delete root.dataset.space;
    root.style.removeProperty('--space-color');
  }
  const badge = document.getElementById('space-badge');
  if (badge) {
    badge.hidden = !active;
    badge.textContent = active ? spaceName(active) : '';
    badge.title = active ? t('app.space.active', { name: spaceName(active) }) : '';
  }
}
