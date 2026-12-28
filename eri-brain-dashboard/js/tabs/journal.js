// SPDX-License-Identifier: MPL-2.0
/**
 * Journal tab — dated diary: hand-written entries, automatic nightly digests,
 * summaries of conversations with agents and the voice diary.
 * Endpoints: GET/POST /v1/journal/, DELETE /v1/memories/{id} (entries are
 * memories with metadata.type = 'journal', hence deletion "elsewhere").
 *
 * Restyling + i18n in the same pass (UI refactor plan §3.3): they are
 * the same `innerHTML`, and rewriting it twice would mean re-verifying the
 * escaping discipline twice.
 */
import { api } from '../api.js';
import { escHtml, toast, modal, spinner, empty, icon } from '../ui.js';
import { skeleton, errorState, bindRetry } from '../states.js';
import { recorderHtml, bindRecorder } from './voce.js';
import { state } from '../app.js';
import { t, d } from '../i18n.js';

let root;

/* Active filter. Two independent axes because they are in the spec too:
 * "Ultimi 7 giorni / 30 giorni" narrows the *period* (and goes to the server as
 * date_from), "Solo digest / Solo vocali" narrows the *type* (and is applied on
 * the tags, which the API already sends: no server parameter exists for the type, and
 * inventing one here would mean asking the API for something it doesn't have).
 * Within each axis the buttons are mutually exclusive: "last 7 and last 30
 * days" together means nothing. */
let days = null;      // 7 | 30 | null (everything, up to the 100-entry limit)
let onlyKind = null;  // 'digest' | 'voice' | null

/* An entry's type is read from its tags: it is the only signal the API gives, and
 * each producer sets a stable one (the digest cron, the voice pipeline,
 * the agent-chat ingest). Order matters: a voice entry picked up by the digest has
 * both tags, and "vocale" is the more specific information.
 *
 * The color is the spec's (README §Journal): voice --cyan,
 * digest --amber, agent chat --violet. A hand-written entry is none
 * of the three and takes --border-2, the neutral border: it is not a missing type, it is
 * the absence of automation.
 *
 * The fourth type is NOT in the spec and is there for a measured reason: of the 81
 * entries of `alice`, 57 are `supersession` and another 10 among `consolidation`,
 * `hygiene` and `cleanup`. They are memory maintenance notes, written by the nightly
 * jobs, and with only the design's three types they all ended up in the neutral border
 * together with the hand-written entries — i.e. 70% of the diary indistinguishable from the
 * 5% the user really wrote. --text-dim, which is the metadata token:
 * they are visible, they count less. */
const KINDS = [
  { id: 'voice',       tags: ['audio-diary'],              tone: 'aqua' },
  { id: 'digest',      tags: ['digest', 'journal-digest'], tone: 'amber' },
  { id: 'agent',       tags: ['hermes-chat'],              tone: 'lilac' },
  { id: 'maintenance', tags: ['supersession', 'consolidation', 'full-consolidation',
                             'hygiene', 'cleanup'],        tone: '' },
];
// The filter chips of the redesign: Tutto · Digest · Vocali · Sistema (the
// nightly maintenance notes).
const FILTERS = [['', 'all'], ['digest', 'digest'], ['voice', 'voice'], ['maintenance', 'system']];

function kindOf(tags) {
  const set = new Set(tags || []);
  return KINDS.find(k => k.tags.some(x => set.has(x))) || null;
}

/* Tags that say where an entry comes from get a tone; the rest stay neutral:
 * colouring every tag is colouring none. */
const TAG_TONES = { 'supersession': 'rose', 'hermes-chat': 'lilac', 'journal-digest': 'amber',
  'digest': 'amber', 'audio-diary': 'aqua' };

function tagBadge(tag) {
  const tone = TAG_TONES[tag] || '';
  return `<span class="jr-tag"${tone ? ` data-tone="${escHtml(tone)}"` : ''}>#${escHtml(tag)}</span>`;
}

/** ISO 'YYYY-MM-DD' of today minus `n` days, which is what the API accepts. */
function isoDaysAgo(n) {
  const dt = new Date();
  dt.setDate(dt.getDate() - n);
  return dt.toISOString().slice(0, 10);
}

/* Day heading: the spec's "kicker", mono and uppercase.
 * `T12:00:00` is not superfluous — 'YYYY-MM-DD' alone is interpreted by `Date` at
 * UTC midnight, and west of Greenwich the displayed date slips by a day.
 * Local noon is proof against any time zone. The uppercase is done by CSS:
 * `toUpperCase()` in JS is wrong for some languages and cannot be turned off. */
function dayLabel(iso) {
  if (!iso) return '—';
  return d(`${iso}T12:00:00`, { weekday: 'long', day: 'numeric', month: 'long' });
}

export async function init(el) {
  root = el;
  el.innerHTML = `
    <section class="jr-page" aria-label="${escHtml(t('tab.journal.region'))}">
      <div id="jr-recorder"></div>
      <div class="jr-bar">
        <div class="jr-filters" role="group" aria-label="${escHtml(t('tab.journal.filters_label'))}">
          ${FILTERS.map(([k, label]) => `<button type="button" class="jr-filter" data-kind="${escHtml(k)}">${escHtml(t(`tab.journal.kind.${label}`))}</button>`).join('')}
          <span class="jr-sep" aria-hidden="true"></span>
          <button type="button" class="jr-filter" data-days="7">${escHtml(t('tab.journal.filter_7d'))}</button>
          <button type="button" class="jr-filter" data-days="30">${escHtml(t('tab.journal.filter_30d'))}</button>
        </div>
        <button type="button" class="jr-add" id="journal-add">${icon('edit_note', { size: 18 })}${escHtml(t('tab.journal.add'))}</button>
      </div>
      <!-- An explicit range is not in the design: it stays because the presets
           only cover the last month (UI refactor plan §7.4). -->
      <details class="jr-range">
        <summary>${escHtml(t('tab.journal.range'))}</summary>
        <label class="jr-range-field">${escHtml(t('tab.journal.from'))} <input type="date" id="journal-from"></label>
        <label class="jr-range-field">${escHtml(t('tab.journal.to'))} <input type="date" id="journal-to"></label>
        <button type="button" class="jr-apply" id="journal-filter">${escHtml(t('tab.journal.apply'))}</button>
      </details>
      <div id="journal-list">${spinner()}</div>
    </section>`;
  const recBox = el.querySelector('#jr-recorder');
  recBox.innerHTML = recorderHtml();
  bindRecorder(recBox, () => load());
  el.addEventListener('click', handleClick);
  await load();
}

export async function refresh() { if (root) await load(); }

/** Marks the active buttons. A class and not an inline `style`: the active state
 *  changes border and background, two values that depend on the theme. */
function syncFilters() {
  for (const b of root.querySelectorAll('.jr-filter')) {
    const active = b.dataset.days ? Number(b.dataset.days) === days
                                  : (b.dataset.kind || null) === onlyKind;
    b.classList.toggle('active', active);
    b.setAttribute('aria-pressed', String(active));
  }
}

async function load() {
  const list = root.querySelector('#journal-list');
  list.innerHTML = skeleton(5);
  syncFilters();

  const from = days ? isoDaysAgo(days) : root.querySelector('#journal-from').value;
  const to = days ? '' : root.querySelector('#journal-to').value;
  let path = `/v1/journal/?user_id=${encodeURIComponent(state.user)}&limit=100`;
  if (from) path += `&date_from=${encodeURIComponent(from)}`;
  if (to) path += `&date_to=${encodeURIComponent(to)}`;

  try {
    const data = await api(path);
    let entries = data.results || [];
    if (onlyKind) entries = entries.filter(e => kindOf(e.metadata?.tags)?.id === onlyKind);

    if (!entries.length) {
      // Empty state in two levels: what is missing, and where it would come from. With an
      // active filter the message is different, because "no entries" while
      // looking at a single week is information about the filter, not about the diary.
      const filtered = days || onlyKind;
      list.innerHTML = `<div class="empty">
        <div class="jr-empty-glyph" aria-hidden="true">${icon('menu_book', { size: 28 })}</div>
        <div>${escHtml(t(filtered ? 'tab.journal.empty_filtered' : 'tab.journal.empty'))}</div>
        <div class="jr-empty-hint">${escHtml(t('tab.journal.empty_hint'))}</div>
      </div>`;
      return;
    }

    // Entries grouped by day: a mono day header, then one card of rows, each
    // with its kind's dot and badge.
    let html = '', lastDate = '', open = false;
    for (const e of entries) {
      const meta = e.metadata || {};
      const iso = meta.date || '';
      if (iso !== lastDate || !open) {
        if (open) html += '</div></section>';
        html += `<section class="jr-day-group"><h2 class="jr-day">${escHtml(dayLabel(iso))}</h2><div class="jr-card">`;
        lastDate = iso; open = true;
      }
      const kind = kindOf(meta.tags);
      const tagsHtml = (meta.tags || []).map(tagBadge).join('');
      // The [YYYY-MM-DD] prefix is the day header already.
      const text = (e.memory || '').replace(/^\[\d{4}-\d{2}-\d{2}\]\s*/, '');
      const kindId = kind ? kind.id : 'manual';
      html += `<article class="jr-row">
        <span class="tdot"${kind && kind.tone ? ` data-tone="${escHtml(kind.tone)}"` : ''} aria-hidden="true"></span>
        <div class="jr-row-main">
          <div class="jr-row-head"><span class="sbadge"${kind && kind.tone ? ` data-tone="${escHtml(kind.tone)}"` : ''}>${escHtml(t(`tab.journal.kind_badge.${kindId}`))}</span></div>
          <p class="jr-text">${escHtml(text)}</p>
          ${tagsHtml ? `<div class="jr-foot">${tagsHtml}</div>` : ''}
        </div>
        <button type="button" class="jr-del" data-action="del-journal" data-id="${escHtml(e.id)}"
          title="${escHtml(t('tab.journal.delete'))}" aria-label="${escHtml(t('tab.journal.delete'))}">${icon('delete', { size: 17 })}</button>
      </article>`;
    }
    if (open) html += '</div></section>';
    list.innerHTML = html;
  } catch (e) {
    list.innerHTML = errorState(t('tab.journal.error', { message: e.message }));
    bindRetry(list, load);
  }
}

function handleClick(e) {
  const filter = e.target.closest('.jr-filter');
  if (filter) {
    // Re-clicking the active filter turns it off: it is the only way back to "all"
    // without a fifth button that the spec doesn't provide.
    if (filter.dataset.days) {
      const v = Number(filter.dataset.days);
      days = days === v ? null : v;
    } else {
      onlyKind = filter.dataset.kind || null;
    }
    load();
    return;
  }
  if (e.target.closest('#journal-filter')) {
    // An explicit date wins over the preset, otherwise the two controls
    // contradict each other and you don't know which of the two you are looking at.
    days = null;
    load();
    return;
  }
  if (e.target.closest('#journal-add')) { openAddModal(); return; }
  const btn = e.target.closest('[data-action="del-journal"]');
  if (btn) { doDelete(btn.dataset.id); return; }
}

function openAddModal() {
  const today = new Date().toISOString().slice(0, 10);
  const bk = modal(`
    <h2 id="add-journal-title" class="jr-modal-title">${escHtml(t('tab.journal.new_title'))}</h2>
    <textarea id="j-text" rows="5" class="jr-modal-text"
              placeholder="${escHtml(t('tab.journal.text_placeholder'))}"
              aria-label="${escHtml(t('tab.journal.text_label'))}"></textarea>
    <div class="jr-modal-row">
      <input type="date" id="j-date" value="${escHtml(today)}"
             aria-label="${escHtml(t('tab.journal.date_label'))}">
      <input id="j-tags" placeholder="${escHtml(t('tab.journal.tags_placeholder'))}"
             aria-label="${escHtml(t('tab.journal.tags_label'))}">
    </div>
    <div class="jr-modal-actions">
      <button class="btn" data-action="j-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="j-save">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'add-journal-title');
  setTimeout(() => bk.querySelector('#j-text').focus(), 50);
  bk.addEventListener('click', async e2 => {
    if (e2.target.dataset.action === 'j-cancel') { bk.remove(); return; }
    if (e2.target.dataset.action === 'j-save') {
      const text = bk.querySelector('#j-text').value.trim();
      if (!text) return;
      const date = bk.querySelector('#j-date').value || null;
      const tags = bk.querySelector('#j-tags').value.split(',').map(x => x.trim()).filter(Boolean);
      try {
        await api('/v1/journal/', {
          body: { text, date, tags, user_id: state.user, source_ui: 'dashboard' }
        });
        bk.remove();
        toast(t('tab.journal.saved'));
        await load();
      } catch (err) { toast(t('tab.journal.error', { message: err.message })); }
    }
  });
}

async function doDelete(id) {
  if (!confirm(t('tab.journal.delete_confirm'))) return;
  try {
    // Journal entries are memories with metadata.type='journal': there is no
    // DELETE /v1/journal/{id}, deletion happens on the underlying layer.
    await api(`/v1/memories/${id}`, { method: 'DELETE', archive: state.user });
    toast(t('tab.journal.deleted'));
    await load();
  } catch (e) { toast(t('tab.journal.error', { message: e.message })); }
}
