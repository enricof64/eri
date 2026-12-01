// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Timeline tab — chronological multi-source history view (journal, coding
 * sessions, past calendar events, completed tasks) over a navigable
 * date range. A GET /v1/timeline?user_id=&start=&end= aggregates the sources
 * (each fails in isolation) and returns items sorted most-recent-first.
 *
 * Restyling + i18n in the same pass (UI refactor plan §3.3).
 */
import { api } from '../api.js';
import { escHtml, empty, spinner, icon } from '../ui.js';
import { state, showTab } from '../app.js';
import { t, d, n } from '../i18n.js';

let root;
// range corrente; default: ultimi 30 giorni fino a oggi
let range = { start: null, end: null };
let preset = 'month';
let items = [];            // the range's items, as the API sent them
const hiddenKinds = new Set();   // kind toggles (DESIGN.md §4): client-side, the range is not refetched

/* One kind per `item.type` the API returns (journal, sessions, events,
 * tasks_done — verified on the real response), and nothing else; an unknown
 * type still shows, with its raw id and a neutral dot. Colour only from the
 * dot (DESIGN.md §1): the layer tones of the redesign — Journal amber,
 * sessions lilac, events aqua, done tasks ink. */
const KINDS = {
  journal:        { icon: 'edit_note', tone: 'amber', tab: 'journal' },
  coding_session: { icon: 'terminal',  tone: 'lilac', tab: 'sessioni' },
  event:          { icon: 'event',     tone: 'aqua',  tab: 'calendario' },
  task_done:      { icon: 'task_alt',  tone: 'ink',   tab: 'task' },
};

/* The type comes from the API as an identifier: it is interface vocabulary and
 * gets translated, but on a derived key and with a fallback to the raw value — so a
 * new type on the server side shows up instead of disappearing (same discipline as
 * `layerName` in cerca.js). */
const kindLabel = key => t(`tab.timeline.kind_${key}`, null, key);

const iso = dt => dt.toISOString().slice(0, 10);

function presetRange(name) {
  const now = new Date();
  const end = new Date(now);
  let start = new Date(now);
  if (name === 'week') {           // Monday of this week → today
    const dow = (now.getDay() + 6) % 7;   // 0 = lunedì
    start.setDate(now.getDate() - dow);
  } else if (name === 'month') {   // ultimi 30 giorni
    start.setDate(now.getDate() - 30);
  } else if (name === 'lastmonth') {  // previous calendar month
    start = new Date(now.getFullYear(), now.getMonth() - 1, 1);
    end.setTime(new Date(now.getFullYear(), now.getMonth(), 0).getTime());
  } else if (name === 'year') {
    start.setDate(now.getDate() - 365);
  }
  return { start: iso(start), end: iso(end) };
}

export async function init(el) {
  root = el;
  if (!range.start) range = presetRange('month');
  // No <h1> here: the section's title and subtitle are put by the shell's topbar
  // (app.js:renderTopbar, keys topbar.timeline.*). The old
  // «⧗ Timeline» was a duplicate, and it also duplicated the wrong font.
  el.innerHTML = `
    <section class="tl-col" aria-label="${escHtml(t('tab.timeline.region'))}">
      <div class="tl-bar">
        <div class="tl-presets" role="group" aria-label="${escHtml(t('tab.timeline.presets_label'))}">
          <button type="button" class="tl-preset" data-preset="week">${escHtml(t('tab.timeline.preset_week'))}</button>
          <button type="button" class="tl-preset" data-preset="month">${escHtml(t('tab.timeline.preset_30d'))}</button>
          <button type="button" class="tl-preset" data-preset="lastmonth">${escHtml(t('tab.timeline.preset_lastmonth'))}</button>
          <button type="button" class="tl-preset" data-preset="year">${escHtml(t('tab.timeline.preset_year'))}</button>
        </div>
        <span id="tl-count" class="tl-count" role="status"></span>
      </div>
      <div class="tl-kinds" id="tl-kinds" role="group" aria-label="${escHtml(t('tab.timeline.kinds_label'))}"></div>
      <!-- Come nel journal: le date esplicite non sono nella specifica (che dà
           solo i quattro preset) ma restano, perché nessun preset raggiunge un
           mese arbitrario dell'anno scorso. -->
      <div class="tl-range">
        <label class="tl-range-field">${escHtml(t('tab.timeline.from'))}
          <input type="date" id="tl-start" value="${escHtml(range.start)}"></label>
        <label class="tl-range-field">${escHtml(t('tab.timeline.to'))}
          <input type="date" id="tl-end" value="${escHtml(range.end)}"></label>
        <button type="button" class="btn tl-apply" data-action="tl-apply">${escHtml(t('tab.timeline.apply'))}</button>
      </div>
      <div id="tl-body">${spinner()}</div>
    </section>`;
  el.addEventListener('click', handleClick);
  await load();
}

export async function refresh() { if (root) await load(); }

function syncPresets() {
  for (const b of root.querySelectorAll('.tl-preset')) {
    const active = b.dataset.preset === preset;
    b.classList.toggle('active', active);
    b.setAttribute('aria-pressed', String(active));
  }
}

async function load() {
  const body = root.querySelector('#tl-body');
  body.innerHTML = spinner();
  syncPresets();
  let data;
  try {
    data = await api(`/v1/timeline?user_id=${encodeURIComponent(state.user)}`
      + `&start=${encodeURIComponent(range.start)}&end=${encodeURIComponent(range.end)}`);
  } catch (e) { body.innerHTML = empty(t('tab.timeline.error', { message: e.message })); return; }

  items = data.items || [];

  /* The count is mono and sits on the right, as in the spec. `count` selects the
   * plural form *and* is interpolated: Italian has three (one/many/other) and
   * `many` kicks in on multiples of 10⁶ — «1.000.000 di elementi» is the
   * correct form, not a typo. Concatenating the word to a number
   * would work in Italian and English and break at the third language. */
  const cnt = root.querySelector('#tl-count');
  const failed = Object.entries(data.sections || {})
    .filter(([, v]) => v && v.error).map(([k]) => k);
  const bits = [
    t('tab.timeline.count', { count: items.length }),
    t('tab.timeline.range', { start: d(range.start, { dateStyle: 'medium' }),
                              end: d(range.end, { dateStyle: 'medium' }) }),
  ];
  // Sections in error stay raw API names: they are for whoever goes to read
  // the container log, not for whoever is looking at their own diary.
  if (failed.length) bits.push(t('tab.timeline.sections_failed', { sections: failed.join(', ') }));
  cnt.textContent = bits.join(' · ');
  cnt.classList.toggle('tl-count--warn', failed.length > 0);

  renderKinds();
  renderBody();
}

/** The kind toggles: one chip per kind present in the range, with its count.
 *  Pressed = shown. */
function renderKinds() {
  const el = root.querySelector('#tl-kinds');
  const counts = new Map();
  for (const it of items) counts.set(it.type, (counts.get(it.type) || 0) + 1);
  el.innerHTML = [...counts.entries()].map(([k, c]) => {
    const on = !hiddenKinds.has(k);
    return `<button type="button" class="tl-kind${on ? ' active' : ''}" data-kind="${escHtml(k)}" aria-pressed="${String(on)}">
      <span class="tdot" data-tone="${escHtml((KINDS[k] || {}).tone || '')}" aria-hidden="true"></span>${escHtml(kindLabel(k))}<span class="tl-kind-n">${escHtml(n(c))}</span></button>`;
  }).join('');
}

function renderBody() {
  const body = root.querySelector('#tl-body');
  const shown = items.filter(it => !hiddenKinds.has(it.type));
  if (!shown.length) { body.innerHTML = empty(t(items.length ? 'tab.timeline.empty_kinds' : 'tab.timeline.empty')); return; }

  /* One day = a heading plus a "track": the track carries the vertical rail,
   * not the items, so the rail is one continuous line the dots sit on. */
  let html = '', curDay = null;
  for (const it of shown) {
    if (it.date !== curDay) {
      if (curDay !== null) html += '</div>';
      curDay = it.date;
      html += `<h2 class="tl-day">${escHtml(dayLabel(curDay))}</h2><div class="tl-track">`;
    }
    html += renderItem(it);
  }
  if (curDay !== null) html += '</div>';
  body.innerHTML = html;
}

/* Day label, with the active language and never a hardwired 'it-IT': the order of
 * day and month is as much a part of localization as the month names.
 * `T12:00:00` because a bare 'YYYY-MM-DD' is read at midnight UTC, and west of
 * Greenwich the displayed date slips by a day. */
function dayLabel(day) {
  if (!day) return '—';
  return d(`${day}T12:00:00`, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
}

function renderItem(it) {
  const k = KINDS[it.type] || { icon: 'history', tone: '', tab: null };
  const m = it.meta || {};
  let sub = '';
  if (it.type === 'event') {
    const parts = [];
    // m.time is an 'HH:MM' already composed by the server, not an instant: passing it to d() would
    // return it unchanged (d() is not a time parser) and reformatting it by
    // hand would hardwire a format. It is shown as it arrives.
    if (m.time) parts.push(m.time);
    if (m.location) parts.push(t('tab.timeline.at_location', { place: m.location }));
    sub = parts.join(' · ');
  } else if (it.type === 'coding_session') {
    sub = m.project ? t('tab.timeline.in_project', { project: m.project }) : '';
  } else if (it.type === 'task_done') {
    sub = t('tab.timeline.completed');
  }
  const title = it.title || (it.type === 'journal' ? t('tab.timeline.journal_entry') : kindLabel(it.type));
  const text = String(it.text || '');
  // 240 characters is a preview line: the full text lives in the section of
  // origin, which is where the click leads.
  const preview = text.length > 240 ? `${text.slice(0, 240)}…` : text;
  // A real button when the item leads somewhere: keyboard and screen readers
  // reach it like the mouse does.
  const tag = k.tab ? 'button' : 'div';
  const attrsHtml = k.tab ? ` type="button" data-goto="${escHtml(k.tab)}"` : '';
  return `<article class="tl-item">
    <span class="tl-dot" data-tone="${escHtml(k.tone)}" aria-hidden="true"></span>
    <${escHtml(tag)} class="tl-card"${attrsHtml}>
      <span class="tl-kind-l">${icon(k.icon, { size: 15 })}${escHtml(kindLabel(it.type))}</span>
      <span class="tl-title">${escHtml(title)}</span>
      ${text ? `<span class="tl-text">${escHtml(preview)}</span>` : ''}
      ${sub ? `<span class="tl-meta">${escHtml(sub)}</span>` : ''}
    </${escHtml(tag)}>
  </article>`;
}

function handleClick(e) {
  const kind = e.target.closest('[data-kind]')?.dataset.kind;
  if (kind) {
    if (hiddenKinds.has(kind)) hiddenKinds.delete(kind); else hiddenKinds.add(kind);
    renderKinds();
    return renderBody();
  }
  const p = e.target.closest('[data-preset]')?.dataset.preset;
  if (p) {
    preset = p;
    range = presetRange(p);
    root.querySelector('#tl-start').value = range.start;
    root.querySelector('#tl-end').value = range.end;
    return load();
  }
  const act = e.target.closest('[data-action]')?.dataset.action;
  if (act === 'tl-apply') {
    const s = root.querySelector('#tl-start').value;
    const en = root.querySelector('#tl-end').value;
    // A hand-picked date turns off the active preset: two controls that say
    // different things about the same interval are worse than neither.
    if (s && en) { preset = null; range = { start: s, end: en }; return load(); }
  }
  const goto = e.target.closest('[data-goto]')?.dataset.goto;
  if (goto) return showTab(goto);
}
