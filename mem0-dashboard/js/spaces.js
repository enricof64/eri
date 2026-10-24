/**
 * The space switcher of the dashboard (SPEC §56, design spaces-and-work §7.1).
 *
 * «Personale ↔ Lavoro» at the top of the sidebar (and in the mobile header).
 * It exists only when the server has spaces on and the person has at least
 * two spaces: everybody else sees exactly today's dashboard. The state and
 * the header live in space-state.js (a leaf); this module draws and switches.
 *
 * Signal: in a work space the top bar carries an amber «LAVORO» pill with the
 * space's name (redesign 2026-10: no coloured frame around the page), and
 * `html[data-space="work"]` is set for the CSS.
 *
 * Deep links: `?space=<id>` (the push of a work notification, SPEC §54.6)
 * switches with a toast; a space the person does not have is refused with a
 * toast and the dashboard stays where it was.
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
export function switchTo(id) {
  if (!SS.switcherVisible(last)) return;
  const chosen = SS.isWorkId(id) ? SS.pickActive(last, id, '') : null;
  const cur = SS.workSpace();
  if ((chosen ? chosen.id : '') === (cur ? cur.id : '')) return;
  SS.setSpaces(last, chosen);
  render();
  toast(t('app.space.switched', { name: spaceName(chosen || SS.personalSpace()) }));
  onChange();
}

function render() {
  const show = SS.switcherVisible(last);
  const active = SS.workSpace();
  const list = show ? last.spaces : [];
  let html = '';
  // A segmented control (DESIGN.md §2): the active item is raised. The dot is
  // the only colour: lilac for Personal, the space's own colour (amber when it
  // has none) for a work space.
  for (const s of list) {
    const on = s.kind === 'work' ? !!active && active.id === s.id : !active;
    const color = s.kind === 'work' ? SS.safeColor(s.color) : '';
    const dot = '<span class="space-dot" aria-hidden="true"'
      + (color ? ` style="background:${escHtml(color)}"` : '') + '></span>';
    html += `<button type="button" class="seg-item${on ? ' active' : ''}" data-space-id="${escHtml(s.id)}"
      data-space-kind="${escHtml(s.kind)}" aria-pressed="${on ? 'true' : 'false'}">` + dot
      + `<span class="seg-label">${escHtml(spaceName(s))}</span></button>`;
  }
  for (const id of ['space-switch', 'space-switch-m']) {
    const el = document.getElementById(id);
    if (!el) continue;
    el.innerHTML = html;
    el.hidden = !show;
    el.style.display = show ? '' : 'none';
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

document.addEventListener('click', e => {
  const b = e.target.closest('[data-space-id]');
  if (b) switchTo(b.dataset.spaceId);
});
