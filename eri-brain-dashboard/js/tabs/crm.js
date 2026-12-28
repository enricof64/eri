// SPDX-License-Identifier: MPL-2.0
/**
 * Contatti tab — the people, from Monica CRM, and what the brain knows about them.
 * Endpoint: GET /v1/crm/contacts, GET /v1/crm/contacts/{id},
 *           POST /v1/crm/contacts, PATCH /v1/crm/contacts/{id},
 *           POST /v1/crm/notes, POST /v1/crm/reminders,
 *           POST /v1/crm/contacts/{id}/birthday-notify,
 *           POST /v1/memories/search/ (the «Cosa sa il brain» block).
 *
 * Restyling + i18n in the same pass (UI refactor plan §3.3).
 *
 * ══ TWO COLUMNS INSTEAD OF A MODAL ══════════════════════════════════════════
 * The spec asks for «280px list + detail», and the detail is a panel,
 * not a window. It's not a whim: browsing hundreds of contacts by opening and closing
 * a modal on every row is the wrong gesture for the section's only task.
 * The list is its own scroll container, which is also what makes
 * the `sticky` letters work — in #main they scrolled away with everything else.
 *
 * ══ «COSA SA IL BRAIN»: WHY IT ISN'T BARE SEMANTIC SEARCH ═══════════════════
 * Phase 9 of the plan defines it as «POST /v1/memories/search/ filtered on the
 * contact's name — new, but client-only». The first half is right: there is
 * no endpoint that ties a contact to memories, and looking for one was the
 * first check made. The second half, «filtered on the name», is exactly the
 * point where the naive implementation produces false data.
 *
 * Trying with query = the contact's full name, for some contacts
 * most of the results really concern them, for others NONE: the
 * vector search returns rows with similar scores anyway, on a completely different
 * topic. Showing them under that contact's name would mean writing things on their card that don't
 * concern them: the worst way to break, because it looks like data.
 *
 * So the filter is not optional and it is LITERAL: a memory is kept only if it is linked to the
 * contact or the WHOLE name appears in the text (crm-know-model.js; a lone name token or a place name never qualifies). It is not a ranking, it is a
 * verifiable predicate — and the on-screen label says what the criterion is,
 * because a block titled «cosa sa il brain» that actually shows «memories
 * in which this name appears» would be a bigger promise than the data.
 * When nothing remains, the empty state says so.
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast, spinner, empty, modal, orb, icon } from '../ui.js';
import { state } from '../app.js';
import { t, d, n } from '../i18n.js';
import { assist } from '../chat/client.js';
import { splitNotes, filterFacts, parseTags, auditLeft } from './crm-facts-model.js';
import { createSource, demoAllowed } from '../people/source.js';
import { mountPanels, loadFlags, mergeChoice, mountToConfirm } from '../people/panels.js';
import * as PM from '../people/model.js';
import * as PV from '../people/views.js';
import { reviewApi, mountNoteReview } from '../people/note-review.js';
import { mountHeat } from './crm-heat.js';
import * as NM from '../people/names.js';
import * as KM from './crm-know-model.js';
import { mountTools } from '../people/tools.js';
import { formValues, readForm, patchBody, createBody, problem, fieldValues } from '../people/contact-form.js';
import { duplicateCandidates, duplicateIdSet } from '../people/duplicates.js';
import { mountDuplicates } from '../people/duplicates-ui.js';
import { mountSummary } from '../people/summary-ui.js';
import { mountIngestPrefs } from '../people/ingest-prefs.js';
import { lang as pageLang } from '../i18n.js';
import { mountPerson as mountProposals } from '../people/proactive-ui.js';

let root;
let crmAll = null;          // lista completa in cache
let crmTotal = 0;
let crmUser = null;         // user the cache belongs to
let crmQuery = '';
let selectedId = null;
let nickFirst = true;      // the nickname is the main label, the real name below (a per-device choice: people/names.js)
/* The last loaded detail, in full. It is needed by the edit form: the
 * panel shows the composed name and not the separate fields, and rebuilding them from the
 * DOM would lose nickname and birth date — which PATCH does write. */
let currentDetail = null;
/* Detail request counter. Over hundreds of rows you click faster than
 * Monica responds, and without this the slow response of the previous contact
 * would overwrite that of the contact just chosen. */
let detailToken = 0;

/* ── the native PIM side (relations, timeline, commitments, list tools) ────────
 * Off until `/v1/pim` answers (the server has PIM_API=on); on localhost `?people-demo=1` serves invented people instead. */
let pimSrc = null;
let pimConfirm = null;
let ingestPrefs = null;     // «Messages and mail in the timeline» (roadmap C2 ingest): the person's own switches
let summaryCard = null;    // «Summary» of the open person (roadmap C6)
let pimOn = false;
let pimPanels = null;
let reviewCard = null;     // «Notes to review» under the open card
let proposalsCard = null;  // «Proposals about this person» (roadmap C3), under the open card
let reviewGlobal = null;   // the banner «N imported notes are waiting» above the list
let pimFlags = { open: new Set(), confirm: new Set() };
let crmPhones = [];        // entries of /v1/crm/phone-index: the «same phone» reason of the duplicates finder
let dupGroups = [];        // possible duplicates, with the reason (people/duplicates.js)
let dupIds = new Set();
const pimFilter = { company: '', only: '', sort: 'name' };
const pimH = () => ({ t, d, n, err: errMessage });

// ── helpers ───────────────────────────────────────────────────────────────────
function crmInitials(c) {
  const a = (c.first_name || '').trim().charAt(0);
  const b = (c.last_name || '').trim().charAt(0);
  return ((a + b) || (c.name || c.complete_name || '?').trim().charAt(0) || '?').toUpperCase();
}

/** The row subtitle. The spec calls it «relazione», but Monica's relationship
 *  graph is empty (love/family/friend/work: 0 contacts on all the
 *  contacts checked) and the list doesn't carry it anyway: the only thing the
 *  API gives for each row is job and company. */
function crmSubtitle(c) {
  if (c.job && c.company) return `${c.job} @ ${c.company}`;
  return c.job || c.company || '';
}

/* Date only: no birthday and no activity has a time, and `T12:00:00`
 * is not superfluous — 'YYYY-MM-DD' is read by `Date` at midnight UTC, and west
 * of Greenwich the displayed date goes back one day. */
function crmDate(v) {
  if (!v) return '';
  return d(`${String(v).slice(0, 10)}T12:00:00`, { dateStyle: 'medium' });
}

// ── module entry points ───────────────────────────────────────────────────────
export async function init(el) {
  root = el;
  el.innerHTML = `
    <section class="cr-grid" aria-label="${escHtml(t('tab.crm.region'))}">
      <div class="cr-side">
        <div class="cr-bar">
          <label class="cr-search">
            <span class="cr-search-glyph" aria-hidden="true">${icon('search', { size: 19 })}</span>
            <input id="crm-search" type="search" autocomplete="off"
                   placeholder="${escHtml(t('tab.crm.search_placeholder'))}"
                   aria-label="${escHtml(t('tab.crm.search_label'))}">
          </label>
          <button type="button" class="icon-btn cr-icon-btn" id="crm-refresh"
            title="${escHtml(t('tab.crm.refresh'))}"
            aria-label="${escHtml(t('tab.crm.refresh'))}">${icon('refresh', { size: 18 })}</button>
          <button type="button" class="cr-new" id="crm-new">${icon('person_add', { size: 18 })}${escHtml(t('tab.crm.new_short'))}</button>
        </div>
        <label class="cr-pref"><input type="checkbox" id="crm-nickfirst"> ${escHtml(t('tab.crm.nick_first'))}</label>
        <div id="crm-tools" class="cr-tools" hidden></div>
        <div id="crm-pim-off" class="cr-hint cr-pim-off" role="status" hidden></div>
        <div id="crm-dupes" class="cr-dupes" hidden></div>
        <div id="crm-pim-filters" class="cr-pim-filterwrap" hidden></div>
        <div id="crm-pim-confirm" class="cr-pim-confirmwrap" hidden></div>
        <div id="crm-ingest" class="cr-ingest" hidden></div>
        <div id="crm-list" class="cr-list">${spinner()}</div>
      </div>
      <div id="crm-detail" class="cr-detail"></div>
    </section>`;

  root.addEventListener('click', handleClick);
  // No debounce: the filter is in memory on the names already loaded, so
  // there is no request to save and a delay would only be felt.
  root.querySelector('#crm-pim-filters').addEventListener('change', e => {
    const sel = e.target.closest('[data-pim-select]');
    if (!sel) return;
    pimFilter[sel.dataset.pimSelect] = sel.value;
    renderList();
    root.querySelector(`#crm-pim-filters [data-pim-select="${sel.dataset.pimSelect}"]`)?.focus();
  });
  nickFirst = NM.readPref(globalThis.localStorage || {});
  const pref = root.querySelector('#crm-nickfirst');
  pref.checked = nickFirst;
  pref.addEventListener('change', () => {
    nickFirst = pref.checked;
    NM.writePref(globalThis.localStorage || {}, nickFirst);
    renderList();
    if (currentDetail && selectedId) renderContact(selectedId, currentDetail);
  });
  root.querySelector('#crm-search').addEventListener('input', e => {
    crmQuery = e.target.value;
    renderList();
  });

  await startPim();
  mountTools(root.querySelector('#crm-tools'), { t, user: () => state.user, call: (path, o) => api(path, { space: false, ...o }), toast, err: errMessage, modal,
    onImported: async () => { crmAll = null; await loadContacts(); } });
  await loadContacts();
}

/** Decides once whether the PIM side is on, and prepares the list tools. A failed probe leaves the tab exactly as it was. */
async function startPim() {
  const demo = demoAllowed();
  pimSrc = createSource({ demo, call: (path, o) => api(path, { space: false, ...o }), user: () => state.user, assist: (path, o) => assist(path, { space: false, ...o }) });
  let feat = null;
  try { feat = await pimSrc.features(); pimOn = feat.relations === 'on' || feat.interactions === 'on'; } catch { pimOn = false; }
  showOffNotice(feat);
  if (pimOn) {
    try { pimFlags = await loadFlags(pimSrc); } catch { /* the filters just have nothing to count */ }
    const host = root.querySelector('#crm-pim-confirm');
    if (host) { if (pimConfirm) pimConfirm.destroy(); pimConfirm = mountToConfirm(host, { source: pimSrc, h: pimH() }); }
    const ing = root.querySelector('#crm-ingest');
    if (ing) { if (ingestPrefs) ingestPrefs.destroy(); ingestPrefs = mountIngestPrefs(ing, { source: pimSrc, h: pimH() }); }
  }
  mountGlobalReview();
}

/** Says, once, which contact features the server has switched off: they would otherwise be silently missing from the page. */
function showOffNotice(feat) {
  const el = root.querySelector('#crm-pim-off');
  if (!el) return;
  const parts = [];
  if (feat) {
    if (feat.relations === 'api_off') parts.push(t('tab.crm.pim_off_api'));
    else {
      if (feat.relations === 'off') parts.push(t('tab.crm.pim_off_relations'));
      if (feat.interactions === 'off') parts.push(t('tab.crm.pim_off_interactions'));
    }
  }
  el.hidden = !parts.length;
  el.textContent = parts.length ? t('tab.crm.pim_off_notice', { parts: parts.join(', ') }) : '';
}

/** The banner of imported notes still to review (live service only; it hides itself when nothing waits). */
function mountGlobalReview() {
  if (reviewGlobal) { reviewGlobal.destroy(); reviewGlobal = null; }
  const anchor = root.querySelector('#crm-pim-filters');
  if (!pimOn || !anchor || pimSrc.mode === 'demo') return;
  let host = root.querySelector('#crm-review-global');
  if (!host) { host = document.createElement('div'); host.id = 'crm-review-global'; anchor.before(host); }
  reviewGlobal = mountNoteReview(host, { api: reviewApi({ call: (path, o) => api(path, { space: false, ...o }), user: () => state.user }), h: pimH(), mode: 'global',
    open: (pid) => openContact(pid), onChange: () => { if (reviewCard) reviewCard.reload(); } });
}

export async function refresh() {
  crmAll = null;
  selectedId = null;
  await loadContacts();
}

// ── loading the list ─────────────────────────────────────────────────────────
async function loadContacts() {
  const list = root.querySelector('#crm-list');
  if (!list) return;

  // Monica is personal: changing profile changes archive, not filter.
  if (crmUser !== state.user) { crmAll = null; crmUser = state.user; selectedId = null; }

  if (!crmAll) {
    list.innerHTML = spinner();
    try {
      const r = pimSrc && pimSrc.mode === 'demo' ? demoResponse(await pimSrc.contacts()) : await fetch(`/api/v1/crm/contacts?user_id=${encodeURIComponent(state.user)}`);
      if (r.status === 503) {
        // 503 is not an error to show as such: it means «this profile
        // has no Monica account», which is a configuration, not a failure.
        list.innerHTML = `<div class="empty">
          <div class="cr-empty-glyph" aria-hidden="true">${icon('group', { size: 28 })}</div>
          <div>${escHtml(t('tab.crm.no_crm', { user: state.user }))}</div>
          <div class="cr-empty-hint">${escHtml(t('tab.crm.no_crm_hint'))}</div>
        </div>`;
        renderDetail();
        return;
      }
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const j = await r.json();
      // Sorting with `sensitivity:'base'` on the active language and not on a hardwired
      // 'it': it is the same reason why dates go through d().
      crmAll = (j.contacts || []).slice().sort((a, b) =>
        String(a.name || '').localeCompare(String(b.name || ''), undefined, { sensitivity: 'base' }));
      crmTotal = j.total || crmAll.length;
      computeDuplicates();
      loadPhoneIndex();
    } catch (e) {
      list.innerHTML = empty(t('tab.crm.error', { message: e.message }));
      return;
    }
  }

  renderList();
  renderDetail();
}

/** The demo source answers like `fetch` does, so the two paths below stay one. */
function demoResponse(body) { return { ok: true, status: 200, json: async () => body }; }

function renderPimFilters() {
  const el = root.querySelector('#crm-pim-filters');
  if (!el) return;
  if (!pimOn || !crmAll) { el.hidden = true; el.innerHTML = ''; return; }
  el.hidden = false;
  el.innerHTML = PV.filtersHtml(pimH(), { companies: PM.companiesOf(crmAll), ...pimFilter, dupes: 0 });
}

function renderList() {
  const list = root.querySelector('#crm-list');
  if (!list || !crmAll) return;
  renderPimFilters();
  const needle = crmQuery.trim().toLowerCase();
  const shown = pimOn
    ? PM.filterPeople(crmAll, { query: crmQuery, ...pimFilter }, pimFlags)
    : needle
      ? crmAll.filter(c =>
          NM.matches(c, crmQuery) ||
          crmSubtitle(c).toLowerCase().includes(needle))
      : crmAll;

  if (!shown.length) {
    list.innerHTML = `<div class="empty">${escHtml(t('tab.crm.empty'))}</div>`;
    return;
  }

  // Count label: mono uppercase like all the design's labels.
  let html = `<div class="cr-count">${escHtml(needle
    ? t('tab.crm.count_filtered', { count: shown.length, total: n(crmTotal) })
    : t('tab.crm.count', { count: crmTotal }))}</div>`;

  let letter = '';
  for (const c of shown) {
    const L = (String(c.name || '#').trim().charAt(0) || '#').toUpperCase();
    const cur = /[\p{L}]/u.test(L) ? L : '#';
    if (cur !== letter && pimFilter.sort === 'name') {
      letter = cur;
      html += `<div class="cr-letter">${escHtml(letter)}</div>`;
    }
    const sub = crmSubtitle(c);
    const nm = NM.labels(c, nickFirst);
    const active = String(c.id) === String(selectedId);
    html += `<button type="button" class="cr-row${active ? ' active' : ''}"
        data-action="open-contact" data-id="${escHtml(String(c.id))}"
        aria-current="${active ? 'true' : 'false'}">
      <span class="cr-av cr-av--s" aria-hidden="true">${escHtml(crmInitials(c))}</span>
      <span class="cr-row-main">
        <span class="cr-row-name">${escHtml(nm.main || c.name || '—')}${c.is_self ? ` <span class="cr-you">${escHtml(t('tab.crm.you'))}</span>` : ''}</span>
        ${nm.sub ? `<span class="cr-row-sub">${escHtml(nm.sub)}</span>` : ''}
        ${sub ? `<span class="cr-row-sub">${escHtml(sub)}</span>` : ''}
        ${dupIds.has(String(c.id)) ? `<span class="cr-row-sub cr-dup-mark">${escHtml(t('tab.crm.dup_mark'))}</span>` : ''}
      </span>
    </button>`;
  }
  list.innerHTML = html;
}

// ── detail panel ─────────────────────────────────────────────────────────────
/** «Nothing chosen» state: a dashed slot, which in the design is the form of
 *  «something goes here and isn't there yet», not an error. */
function renderDetail() {
  const el = root.querySelector('#crm-detail');
  if (!el) return;
  root.querySelector('.cr-grid')?.classList.remove('has-detail');
  el.innerHTML = `<div class="cr-placeholder">
    <div class="cr-empty-glyph" aria-hidden="true">${orb(64, { nohalo: true })}</div>
    <div>${escHtml(t('tab.crm.pick'))}</div>
    <div class="cr-empty-hint">${escHtml(t('tab.crm.pick_hint'))}</div>
  </div>`;
}

async function openContact(id) {
  const el = root.querySelector('#crm-detail');
  if (!el) return;
  selectedId = id;
  renderList();                       // mark the active row immediately
  const token = ++detailToken;
  el.innerHTML = spinner();
  // On a phone the list gives way to the detail (list → detail, DESIGN.md
  // mobile rules); «‹ Contatti» brings the list back.
  root.querySelector('.cr-grid')?.classList.add('has-detail');
  if (window.matchMedia('(max-width: 899.98px)').matches) window.scrollTo(0, 0);

  try {
    const r = pimSrc && pimSrc.mode === 'demo' ? demoResponse(await pimSrc.contact(id)) : await fetch(`/api/v1/crm/contacts/${encodeURIComponent(id)}?user_id=${encodeURIComponent(state.user)}`);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();
    if (token !== detailToken) return;         // a more recent click won
    renderContact(id, data);
    // The memories arrive later: they are a second call and the rest of the
    // card must not wait for it.
    if (!(pimSrc && pimSrc.mode === 'demo')) {          // the demo has no memories to search
      loadBrainFacts(id, data.contact || {}, token);
      loadFactCards(id, token);
    }
    // Heatmap + micro calendar (CRM C2): stays hidden unless /v1/pim answers (flag pim.interactions).
    const heat = el.querySelector('#crm-heat');
    if (heat) mountHeat(heat, { id, detail: data, user: state.user, isCurrent: () => token === detailToken,
      load: pimSrc && pimSrc.mode === 'demo' ? (year, kinds) => pimSrc.heat(id, year, [...kinds]) : null });
    if (summaryCard) { summaryCard.destroy(); summaryCard = null; }
    const sumHost = el.querySelector('#crm-summary');
    if (sumHost && pimOn) summaryCard = mountSummary(sumHost, { source: pimSrc, h: pimH(), id, lang: pageLang, isCurrent: () => token === detailToken });
    if (pimPanels) { pimPanels.destroy(); pimPanels = null; }
    const pim = el.querySelector('#crm-pim');
    if (pim && pimOn) {
      pimPanels = mountPanels(pim, { source: pimSrc, id, detail: data, people: crmAll || [], h: pimH(), isCurrent: () => token === detailToken,
        open: (pid) => openContact(pid), onChange: async () => { try { pimFlags = await loadFlags(pimSrc); } catch { /* keep the old counts */ } renderPimFilters(); } });
    }
    if (proposalsCard) { proposalsCard.destroy(); proposalsCard = null; }
    if (pim && pimOn) {
      let pp = el.querySelector('#crm-prop');
      if (!pp) { pp = document.createElement('div'); pp.id = 'crm-prop'; pim.after(pp); }
      proposalsCard = mountProposals(pp, { source: pimSrc, h: pimH(), id, isCurrent: () => token === detailToken });
    }
    if (reviewCard) { reviewCard.destroy(); reviewCard = null; }
    if (pim && pimOn && pimSrc.mode !== 'demo') {
      let rv = el.querySelector('#crm-review');
      if (!rv) { rv = document.createElement('div'); rv.id = 'crm-review'; pim.before(rv); }
      reviewCard = mountNoteReview(rv, { api: reviewApi({ call: (path, o) => api(path, { space: false, ...o }), user: () => state.user }), h: pimH(), mode: 'person', personId: id,
        isCurrent: () => token === detailToken, onChange: () => { if (reviewGlobal) reviewGlobal.reload(); } });
    }
  } catch (e) {
    if (token !== detailToken) return;
    el.innerHTML = empty(t('tab.crm.error', { message: e.message }));
  }
}

/** A block with a mono uppercase label. Returns '' if empty: a
 *  section titled «INDIRIZZI» with no addresses is noise, and on a card that
 *  has seven of them it becomes a page of headings. */
function section(label, inner) {
  if (!inner) return '';
  return `<section class="cr-block">
    <h3 class="cr-label">${escHtml(label)}</h3>
    ${inner}</section>`;
}

/** Material icon per contact field type (they were mono glyphs). */
const FIELD_ICON = { email: 'mail', phone: 'call', other: 'open_in_new' };
function fieldIconName(type) { return FIELD_ICON[type] || FIELD_ICON.other; }

/** A fact of the grid: mono label, value. '' when there is no value. */
function fact(label, value) {
  if (!value) return '';
  return `<div class="cr-fact-cell"><span class="cr-fact-l">${escHtml(label)}</span><span class="cr-fact-v">${escHtml(value)}</span></div>`;
}

function renderContact(id, data) {
  const el = root.querySelector('#crm-detail');
  currentDetail = data;
  const c = data.contact || {};
  const info = c.information || {};
  const career = info.career || {};
  const sub = crmSubtitle({ job: career.job, company: career.company });
  const bday = crmDate(info.dates?.birthdate?.date);
  const initials = crmInitials(c);
  const { main: nmain, sub: nsub } = NM.labels(c, nickFirst);
  const tags = data.tags || [];
  const bdayOn = tags.includes('notifica-compleanno');

  const fields = (data.fields || []).map(f => {
    const value = String(f.value || '');
    let val = escHtml(value);
    if (f.type === 'email') val = `<a href="mailto:${escHtml(value)}">${escHtml(value)}</a>`;
    else if (f.type === 'phone') val = `<a href="tel:${escHtml(value.replace(/\s+/g, ''))}">${escHtml(value)}</a>`;
    return `<div class="cr-field"><span class="cr-glyph" aria-hidden="true">${icon(fieldIconName(f.type), { size: 17 })}</span>${val}</div>`;
  }).join('');

  const addresses = (data.addresses || []).map(a => {
    const parts = [a.street, a.city, a.postal_code, a.province,
      (a.country && a.country.name) || a.country].filter(x => x && typeof x === 'string');
    if (!parts.length) return '';
    return `<div class="cr-field"><span class="cr-glyph" aria-hidden="true">${icon('home', { size: 17 })}</span>${escHtml(parts.join(', '))}</div>`;
  }).join('');

  // RECENT ACTIVITY: mono date in a fixed column + text, rows separated by a
  // bottom border. The fixed column is what aligns the dates across rows.
  const activities = (data.activities || []).map(a => `
    <div class="cr-act">
      <span class="cr-act-when">${escHtml(crmDate(a.happened_at))}</span>
      <span class="cr-act-body">${escHtml(a.summary || '')}${
        a.description ? `<span class="cr-act-desc">${escHtml(a.description)}</span>` : ''}</span>
    </div>`).join('');

  const notes = splitNotes(data.notes).plain.map(x => `
    <div class="cr-note">
      <p class="cr-note-body">${escHtml(x.body || '')}</p>
      ${x.created_at ? `<span class="cr-note-when">${escHtml(crmDate(x.created_at))}</span>` : ''}
    </div>`).join('');

  const reminders = (data.reminders || []).map(rm => `
    <div class="cr-field">
      <span class="cr-glyph" aria-hidden="true">${icon('schedule', { size: 17 })}</span>
      ${escHtml(rm.title || '')} — ${escHtml(crmDate(rm.next_expected_date || rm.initial_date))}
      ${rm.frequency_type && rm.frequency_type !== 'one_time'
        ? `<span class="cr-freq">${escHtml(t(`tab.crm.freq_${rm.frequency_type}`, null, rm.frequency_type))}</span>` : ''}
    </div>`).join('');

  const tagChips = tags.map(x => `<span class="cr-tag">${escHtml(x)}</span>`).join('');

  // The facts grid (DESIGN.md §4): the short facts as cells, then the longer
  // blocks as cards in the same auto-fit grid.
  const factsHtml = fact(t('tab.crm.fact_role'), sub)
    + fact(t('tab.crm.fact_birthday'), bday)
    + fact(t('tab.crm.fact_nickname'), c.nickname || '');

  const cardsHtml = section(t('tab.crm.sec_contacts'), fields)
    + section(t('tab.crm.sec_addresses'), addresses)
    + section(t('tab.crm.sec_reminders'), reminders)
    + section(t('tab.crm.sec_activity'), activities || '<p class="cr-none">' + escHtml(t('tab.crm.no_activity')) + '</p>')
    + section(t('tab.crm.sec_notes'), notes);

  el.innerHTML = `
    <button type="button" class="cr-back" data-action="back">${icon('arrow_back', { size: 18 })}${escHtml(t('tab.crm.back'))}</button>
    <div class="cr-head">
      <span class="cr-av cr-av--l" aria-hidden="true">${escHtml(initials)}</span>
      <div class="cr-head-main">
        <h2 class="cr-name">${escHtml(nmain || c.complete_name || c.first_name || '—')}${c.is_self ? ` <span class="cr-you">${escHtml(t('tab.crm.you'))}</span>` : ''}</h2>
        ${nsub ? `<div class="cr-meta">${escHtml(nsub)}</div>` : ''}
        ${sub ? `<div class="cr-meta">${escHtml(sub)}</div>` : ''}
        ${tagChips ? `<div class="cr-tags">${tagChips}</div>` : ''}
      </div>
      <div class="cr-head-acts">
        <button type="button" class="cr-btn" data-action="add-note">${icon('sticky_note_2', { size: 16 })}${escHtml(t('tab.crm.add_note_short'))}</button>
        <button type="button" class="cr-btn" data-action="add-reminder">${icon('notifications', { size: 16 })}${escHtml(t('tab.crm.add_reminder_short'))}</button>
        ${pimOn && pimSrc?.setSelf ? `<button type="button" class="cr-btn" data-action="toggle-self" aria-pressed="${c.is_self ? 'true' : 'false'}">${icon('person', { size: 16 })}${escHtml(t(c.is_self ? 'tab.crm.not_me' : 'tab.crm.this_is_me'))}</button>` : ''}
        <button type="button" class="icon-btn" data-action="edit-contact"
          title="${escHtml(t('tab.crm.edit'))}" aria-label="${escHtml(t('tab.crm.edit'))}">${icon('edit', { size: 17 })}</button>
      </div>
    </div>
    ${c.description ? `<p class="cr-desc">${escHtml(c.description)}</p>` : ''}
    <!-- Il promemoria del compleanno è un interruttore, non un comando: prende
         aria-pressed e la classe .active, così lo stato è leggibile anche da chi
         non vede il colore. -->
    <button type="button" class="cr-toggle${bdayOn ? ' active' : ''}" data-action="bday-toggle"
        data-id="${escHtml(String(id))}" aria-pressed="${bdayOn ? 'true' : 'false'}">
      <span class="cr-toggle-dot" aria-hidden="true"></span>${escHtml(t('tab.crm.birthday_notify'))}
    </button>

    <section class="cr-brain" aria-labelledby="cr-brain-h">
      <div class="cr-brain-head">
        <span class="cr-brain-orb" aria-hidden="true">${orb(22, { nohalo: true })}</span>
        <h3 class="cr-label" id="cr-brain-h">${escHtml(t('tab.crm.sec_brain'))}</h3>
      </div>
      <p class="cr-hint">${escHtml(t('tab.crm.brain_hint'))}</p>
      <div id="crm-brain">${spinner()}</div>
    </section>

    ${factsHtml ? `<div class="cr-facts">${factsHtml}</div>` : ''}
    <div class="cr-sum-wrap" id="crm-summary" hidden></div>
    <div class="cr-pim-wrap" id="crm-pim"></div>
    <section class="cr-heat" id="crm-heat" aria-labelledby="cr-heat-h" hidden></section>
    <section class="cr-block cr-factcards" id="crm-facts" hidden></section>
    <div class="cr-cards">${cardsHtml}</div>`;
}

// ── «Fatti dai messaggi» (SPEC §190.4-190.5) ─────────────────────────────────
// Each fact the Monica sync wrote is a little card: source, date, tags, Edit and
// «Elimina e non riproporre». Read through brain-assist (owner, personal context):
// eri-brain-api alone never returns the sensitive ones.
let factMode = 'all';

async function loadFactCards(id, token) {
  let d0;
  try {
    d0 = await assist(`/v1/app/contacts/${encodeURIComponent(id)}?user_id=${encodeURIComponent(state.user)}`);
  } catch { return; }                      // not the owner / no access: the section simply stays hidden
  if (token !== detailToken) return;
  renderFactCards(id, splitNotes(d0.notes).facts);
}

function tagLabel(tag) { return t(`tab.crm.tag_${tag}`, null, tag); }

function renderFactCards(id, facts) {
  const el = root.querySelector('#crm-facts');
  if (!el) return;
  if (!facts.length) { el.hidden = true; el.innerHTML = ''; return; }
  const shown = filterFacts(facts, factMode);
  el.hidden = false;
  el.innerHTML = `
    <h3 class="cr-label">${escHtml(t('tab.crm.facts_title'))}</h3>
    <div class="cr-fact-filter" role="group">
      <button type="button" class="cr-btn${factMode === 'all' ? ' active' : ''}" data-act="f-all" aria-pressed="${factMode === 'all'}">${escHtml(t('tab.crm.facts_filter_all'))}</button>
      <button type="button" class="cr-btn${factMode === 'sensitive' ? ' active' : ''}" data-act="f-sens" aria-pressed="${factMode === 'sensitive'}">${escHtml(t('tab.crm.facts_filter_sens'))}</button>
    </div>
    ${shown.map(f => `
      <article class="cr-factcard${f.sensitive ? ' sens' : ''}" data-note="${escHtml(String(f.noteId))}">
        <p class="cr-note-body">${escHtml(f.text)}</p>
        <div class="cr-factmeta">
          <span class="cr-note-when">${escHtml(crmDate(f.date))} · ${escHtml(t('tab.crm.fact_source'))}: ${escHtml(f.source)}${f.manual ? ' · ' + escHtml(t('tab.crm.fact_manual')) : ''}</span>
          ${f.tags.map(x => `<span class="cr-tag${x === 'sensibile' ? ' cr-tag--sens' : ''}">${escHtml(tagLabel(x))}</span>`).join('')}
        </div>
        <div class="cr-factacts">
          <button type="button" class="cr-btn" data-act="f-edit">${escHtml(t('tab.crm.fact_edit'))}</button>
          <button type="button" class="cr-btn cr-btn--danger" data-act="f-forget">${escHtml(t('tab.crm.forget'))}</button>
        </div>
      </article>`).join('')}`;
  el.onclick = e => {
    const b = e.target.closest('[data-act]');
    if (!b) return;
    if (b.dataset.act === 'f-all' || b.dataset.act === 'f-sens') {
      factMode = b.dataset.act === 'f-sens' ? 'sensitive' : 'all';
      renderFactCards(id, facts);
      return;
    }
    const card = b.closest('[data-note]');
    const f = facts.find(x => String(x.noteId) === card?.dataset.note);
    if (!f) return;
    if (b.dataset.act === 'f-edit') openFactEdit(id, f);
    if (b.dataset.act === 'f-forget') openFactForget(id, f);
  };
}

function openFactEdit(id, f) {
  const bk = modal(`
    <h2 id="cr-fe-title" class="cr-modal-title">${escHtml(t('tab.crm.fact_edit_title'))}</h2>
    <textarea id="cr-fe-text" rows="4" class="cr-modal-text">${escHtml(f.text)}</textarea>
    <input id="cr-fe-tags" type="text" value="${escHtml(f.tags.join(' '))}" aria-label="${escHtml(t('tab.crm.fact_edit_tags'))}" placeholder="${escHtml(t('tab.crm.fact_edit_tags'))}">
    <div class="cr-modal-actions">
      <button class="btn" data-action="fe-cancel">${escHtml(t('tab.crm.cancel'))}</button>
      <button class="btn btn--primary" data-action="fe-save">${escHtml(t('tab.crm.fact_save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'cr-fe-title');
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'fe-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'fe-save') return;
    const text = bk.querySelector('#cr-fe-text').value.trim();
    if (!text) return;
    try {
      await assist(`/v1/app/contacts/${encodeURIComponent(id)}/notes/${encodeURIComponent(f.noteId)}`, {
        method: 'PATCH', body: { text, tags: parseTags(bk.querySelector('#cr-fe-tags').value), user_id: state.user } });
      bk.remove();
      openContact(id);
    } catch (err) { toast(t('tab.crm.error', { message: err.message })); }
  });
}

async function openFactForget(id, f) {
  let prev = { memories: [] };
  try {
    prev = await assist(`/v1/app/contacts/${encodeURIComponent(id)}/notes/${encodeURIComponent(f.noteId)}/forget-preview?user_id=${encodeURIComponent(state.user)}`);
  } catch (err) { toast(t('tab.crm.error', { message: err.message })); return; }
  const cands = (prev.memories || []).filter(m => !m.linked);
  const bk = modal(`
    <h2 id="cr-ff-title" class="cr-modal-title">${escHtml(t('tab.crm.forget_title'))}</h2>
    <p>${escHtml(t('tab.crm.forget_body'))}</p>
    ${cands.length ? `<p class="cr-hint">${escHtml(t('tab.crm.forget_cand'))}</p>${cands.map(m => `
      <label class="cr-cand"><input type="checkbox" data-mem="${escHtml(m.id)}"> ${escHtml(m.text)}</label>`).join('')}`
      : `<p class="cr-hint">${escHtml(t('tab.crm.forget_none'))}</p>`}
    <p class="cr-hint"><strong>${escHtml(t('tab.crm.forget_cannot'))}</strong>
      ${escHtml(t('tab.crm.forget_cannot_chat'))}; ${escHtml(t('tab.crm.forget_cannot_backup'))}.</p>
    <div class="cr-modal-actions">
      <button class="btn" data-action="ff-cancel">${escHtml(t('tab.crm.cancel'))}</button>
      <button class="btn btn--primary cr-btn--danger" data-action="ff-go">${escHtml(t('tab.crm.forget_confirm'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'cr-ff-title');
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'ff-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'ff-go') return;
    const memory_ids = [...bk.querySelectorAll('[data-mem]:checked')].map(x => x.dataset.mem);
    try {
      await assist(`/v1/app/contacts/${encodeURIComponent(id)}/notes/${encodeURIComponent(f.noteId)}/forget`,
        { method: 'POST', body: { memory_ids, user_id: state.user } });
      let left = [];
      try {
        left = auditLeft(await assist(`/v1/app/contacts/${encodeURIComponent(id)}/facts/${encodeURIComponent(f.factId)}/audit?user_id=${encodeURIComponent(state.user)}`));
      } catch { /* the check is informative */ }
      bk.remove();
      toast(left.length ? t('tab.crm.forget_audit_left', { layers: left.join(', ') }) : t('tab.crm.forget_audit_clean'));
      openContact(id);
    } catch (err) { toast(t('tab.crm.error', { message: err.message })); }
  });
}

// ── «Cosa sa il brain» ───────────────────────────────────────────────────────
// Which memories belong to the contact is decided by crm-know-model.js (linked first, whole-name phrase,
// never a lone common word or place name). Here: fetch, render, «show more».
let nameIdx = null, nameIdxFor = null;
/** Which name tokens are carried by more than one contact: built once per loaded list. */
function nameIndex() {
  if (!crmAll) return null;
  if (nameIdxFor !== crmAll) { nameIdx = KM.buildNameIndex(crmAll); nameIdxFor = crmAll; }
  return nameIdx;
}
let brainRows = [];
let brainIdentity = [];
let brainExpanded = false;

function renderBrain(c) {
  const slot = root.querySelector('#crm-brain');
  if (!slot) return;
  const role = KM.roleLine(c);
  const headHtml = role ? `<p class="cr-brain-role">${escHtml(role)}</p>` : '';
  // identity-document facts: one collapsed row, only on the owner's own card (never for a third party)
  const identHtml = brainIdentity.length ? `<details class="cr-brain-identHtml"><summary>${escHtml(t('tab.crm.brain_identity'))}</summary>${
    brainIdentity.map(r => `<div class="cr-fact"><span class="cr-fact-text">${escHtml(r.text)}</span></div>`).join('')}</details>` : '';
  if (!brainRows.length) {
    slot.innerHTML = `${headHtml}${identHtml}<p class="cr-none">${escHtml(t('tab.crm.brain_empty'))}</p>`;
    return;
  }
  const { shown, more } = KM.capList(brainRows, KM.CAP, brainExpanded);
  slot.innerHTML = headHtml + identHtml + shown.map(r => `
      <div class="cr-fact">
        <span class="cr-glyph cr-glyph--fact tdot" data-tone="lilac" aria-hidden="true"></span>
        <span class="cr-fact-text">${escHtml(r.text)}</span>
      </div>`).join('')
    + (more ? `<button type="button" class="cr-btn" data-action="brain-more">${escHtml(t('tab.crm.brain_more', { count: more }))}</button>`
      : brainExpanded && brainRows.length > KM.CAP ? `<button type="button" class="cr-btn" data-action="brain-less">${escHtml(t('tab.crm.brain_less'))}</button>` : '');
}

async function loadBrainFacts(id, c, token) {
  const slot = () => root.querySelector('#crm-brain');
  brainRows = []; brainIdentity = []; brainExpanded = false;
  const name = (c.complete_name || c.first_name || '').replace(/\(.*?\)/g, '').trim();
  if (!name) { if (slot() && token === detailToken) renderBrain(c); return; }
  try {
    const data = await api('/v1/memories/search/', {
      body: { query: name, user_id: state.user, limit: 50 }, abortKey: 'crmbrain'
    });
    if (token !== detailToken || !slot()) return;
    const k = KM.knowledge({ ...c, id, addresses: currentDetail?.addresses || c.addresses }, data.results || data || [], { id, index: nameIndex() });
    brainRows = k.about; brainIdentity = k.identity;
    renderBrain(c);
  } catch (e) {
    if (e.name === 'AbortError' || token !== detailToken || !slot()) return;
    slot().innerHTML = `<p class="cr-none">${escHtml(t('tab.crm.error', { message: e.message }))}</p>`;
  }
}

// ── event delegation ─────────────────────────────────────────────────────────
function handleClick(e) {
  if (e.target.closest('[data-action="brain-more"]')) { brainExpanded = true; renderBrain(currentDetail?.contact || {}); return; }
  if (e.target.closest('[data-action="brain-less"]')) { brainExpanded = false; renderBrain(currentDetail?.contact || {}); return; }
  if (e.target.closest('#crm-refresh')) { crmAll = null; selectedId = null; loadContacts(); return; }
  if (e.target.closest('#crm-new')) { openContactForm(); return; }

  const row = e.target.closest('[data-action="open-contact"]');
  if (row) { openContact(row.dataset.id); return; }
  if (e.target.closest('#crm-pim-filters [data-pim="dupes"], [data-action="open-dupes"]')) { openMerge(); return; }

  if (!selectedId) return;
  if (e.target.closest('[data-action="back"]')) { selectedId = null; renderList(); renderDetail(); return; }
  if (e.target.closest('[data-action="add-note"]')) { openNoteForm(selectedId); return; }
  if (e.target.closest('[data-action="add-reminder"]')) { openReminderForm(selectedId); return; }
  if (e.target.closest('[data-action="edit-contact"]')) { openEditFromCurrent(); return; }
  if (e.target.closest('[data-action="toggle-self"]')) { toggleSelf(); return; }
  const bday = e.target.closest('[data-action="bday-toggle"]');
  if (bday) { toggleBirthday(bday); return; }
}

/* Editing restarts from the response already in memory and not from a second GET:
 * `currentDetail` is the same one the panel is showing, separate fields
 * included. Deriving them from the DOM would have lost nickname and birth date, which
 * the panel doesn't print but the PATCH overwrites. */
function openEditFromCurrent() {
  const c = currentDetail?.contact;
  if (!c) return;
  openContactForm({
    id: selectedId,
    first_name: c.first_name,
    last_name: c.last_name,
    nickname: c.nickname,
    description: c.description,
    birthdate: String(c.information?.dates?.birthdate?.date || '').slice(0, 10),
    information: c.information,
    phones: fieldValues(currentDetail, 'phone'), emails: fieldValues(currentDetail, 'email'), addresses: currentDetail.addresses || [],
  });
}

/** «This is me» / «Not me»: marks the contact as the owner (the one «my father» is resolved from). One person at most: the server moves the mark. */
async function toggleSelf() {
  const c = currentDetail?.contact;
  if (!c || !pimSrc?.setSelf) return;
  const on = !c.is_self;
  try {
    await pimSrc.setSelf(selectedId, on);
    toast(t(on ? 'tab.crm.self_set' : 'tab.crm.self_cleared'));
    crmAll = null;                      // the previous «me» lost the mark: reload the list and the detail
    await loadContacts();
    openContact(selectedId);
  } catch (err) {
    toast(t('tab.crm.error', { message: err.message }));
  }
}

async function toggleBirthday(btn) {
  const on = btn.getAttribute('aria-pressed') === 'true';
  btn.disabled = true;
  try {
    await api(`/v1/crm/contacts/${btn.dataset.id}/birthday-notify`, {
      method: 'POST', body: { enabled: !on, user_id: state.user }
    });
    toast(t(on ? 'tab.crm.bday_off' : 'tab.crm.bday_on'));
    openContact(btn.dataset.id);        // the tag comes from Monica: re-read it
  } catch (err) {
    btn.disabled = false;
    toast(t('tab.crm.error', { message: err.message }));
  }
}

// ── form ──────────────────────────────────────────────────────────────────────
function openNoteForm(id) {
  const bk = modal(`
    <h2 id="cr-note-title" class="cr-modal-title">${escHtml(t('tab.crm.note_title'))}</h2>
    <textarea id="cr-note-body" rows="4" class="cr-modal-text"
              placeholder="${escHtml(t('tab.crm.note_placeholder'))}"
              aria-label="${escHtml(t('tab.crm.note_label'))}"></textarea>
    <div class="cr-modal-actions">
      <button class="btn" data-action="n-cancel">${escHtml(t('common.cancel'))}</button>
      <button class="btn btn--primary" data-action="n-save">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'cr-note-title');
  setTimeout(() => bk.querySelector('#cr-note-body').focus(), 50);
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'n-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'n-save') return;
    const body = bk.querySelector('#cr-note-body').value.trim();
    if (!body) return;
    try {
      await api('/v1/crm/notes', { body: { contact_id: parseInt(id, 10), body, user_id: state.user } });
      bk.remove();
      toast(t('tab.crm.note_saved'));
      openContact(id);
    } catch (err) { toast(t('tab.crm.error', { message: err.message })); }
  });
}

function openReminderForm(id) {
  const bk = modal(`
    <h2 id="cr-rem-title" class="cr-modal-title">${escHtml(t('tab.crm.rem_title'))}</h2>
    <div class="cr-modal-col">
      <input id="cr-rem-what" type="text" placeholder="${escHtml(t('tab.crm.rem_what'))}"
             aria-label="${escHtml(t('tab.crm.rem_what'))}">
      <div class="cr-modal-row">
        <input id="cr-rem-date" type="date" aria-label="${escHtml(t('tab.crm.rem_date'))}">
        <select id="cr-rem-freq" aria-label="${escHtml(t('tab.crm.rem_freq'))}">
          <option value="one_time">${escHtml(t('tab.crm.freq_one_time'))}</option>
          <option value="week">${escHtml(t('tab.crm.freq_week'))}</option>
          <option value="month">${escHtml(t('tab.crm.freq_month'))}</option>
          <option value="year">${escHtml(t('tab.crm.freq_year'))}</option>
        </select>
      </div>
      <div class="cr-modal-actions">
        <button class="btn" data-action="r-cancel">${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary" data-action="r-save">${escHtml(t('tab.crm.rem_create'))}</button>
      </div>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'cr-rem-title');
  setTimeout(() => bk.querySelector('#cr-rem-what').focus(), 50);
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'r-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'r-save') return;
    const title = bk.querySelector('#cr-rem-what').value.trim();
    const date = bk.querySelector('#cr-rem-date').value;
    if (!title || !date) { toast(t('tab.crm.rem_required')); return; }
    try {
      await api('/v1/crm/reminders', { body: {
        contact_id: parseInt(id, 10), title, initial_date: date,
        frequency_type: bk.querySelector('#cr-rem-freq').value, user_id: state.user } });
      bk.remove();
      toast(t('tab.crm.rem_created'));
      openContact(id);
    } catch (err) { toast(t('tab.crm.error', { message: err.message })); }
  });
}

/* Creation and editing are the same form; editing shows the whole lists of numbers, e-mails and addresses (one per line)
 * where creation takes a first e-mail and phone. The values and the request bodies come from people/contact-form.js (tested):
 * a save sends only the fields that changed, and a list is sent whole. */
function openContactForm(c = null) {
  const isEdit = !!c?.id;
  const v0 = formValues(c, c || {});
  const bk = modal(`
    <h2 id="cr-form-title" class="cr-modal-title">${escHtml(t(isEdit ? 'tab.crm.form_edit' : 'tab.crm.form_new'))}</h2>
    <div class="cr-modal-col">
      <div class="cr-modal-row">
        <input id="cr-first" type="text" value="${escHtml(v0.first)}"
               placeholder="${escHtml(t('tab.crm.first_name'))}" aria-label="${escHtml(t('tab.crm.first_name'))}">
        <input id="cr-last" type="text" value="${escHtml(v0.last)}"
               placeholder="${escHtml(t('tab.crm.last_name'))}" aria-label="${escHtml(t('tab.crm.last_name'))}">
      </div>
      <input id="cr-nick" type="text" value="${escHtml(v0.nickname)}" placeholder="${escHtml(t('tab.crm.nickname'))}"
             aria-label="${escHtml(t('tab.crm.nickname'))}">
      <label class="cr-modal-field">${escHtml(t('tab.crm.birthday'))}
        <input id="cr-bday" type="date" value="${escHtml(v0.birthdate)}"></label>
      <div class="cr-modal-row">
        <input id="cr-org" type="text" value="${escHtml(v0.org)}" placeholder="${escHtml(t('tab.crm.organisation'))}" aria-label="${escHtml(t('tab.crm.organisation'))}">
        <input id="cr-title" type="text" value="${escHtml(v0.title)}" placeholder="${escHtml(t('tab.crm.job_title'))}" aria-label="${escHtml(t('tab.crm.job_title'))}">
      </div>
      ${isEdit ? `
      <label class="cr-modal-field">${escHtml(t('tab.crm.phones_lines'))}
        <textarea id="cr-phones" rows="2">${escHtml(v0.phones.join('\n'))}</textarea></label>
      <label class="cr-modal-field">${escHtml(t('tab.crm.emails_lines'))}
        <textarea id="cr-emails" rows="2">${escHtml(v0.emails.join('\n'))}</textarea></label>
      <label class="cr-modal-field">${escHtml(t('tab.crm.addresses_lines'))}
        <textarea id="cr-addresses" rows="2">${escHtml(v0.addresses.join('\n'))}</textarea></label>` : `
      <input id="cr-email" type="email" placeholder="${escHtml(t('tab.crm.email'))}"
             aria-label="${escHtml(t('tab.crm.email'))}">
      <input id="cr-phone" type="tel" placeholder="${escHtml(t('tab.crm.phone'))}"
             aria-label="${escHtml(t('tab.crm.phone'))}">`}
      <textarea id="cr-desc" rows="2" placeholder="${escHtml(t('tab.crm.description'))}"
                aria-label="${escHtml(t('tab.crm.description'))}">${escHtml(v0.description)}</textarea>
      <p class="cr-none" id="cr-form-err" role="alert" hidden></p>
      <div class="cr-modal-actions">
        <button class="btn" data-action="c-cancel">${escHtml(t('common.cancel'))}</button>
        <button class="btn btn--primary" data-action="c-save">${escHtml(t('common.save'))}</button>
      </div>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'cr-form-title');
  const fail = (msg) => { const el = bk.querySelector('#cr-form-err'); el.textContent = msg; el.hidden = !msg; };
  setTimeout(() => bk.querySelector('#cr-first').focus(), 50);
  bk.addEventListener('click', async e => {
    if (e.target.dataset.action === 'c-cancel') { bk.remove(); return; }
    if (e.target.dataset.action !== 'c-save') return;
    const v1 = readForm({ first: bk.querySelector('#cr-first').value, last: bk.querySelector('#cr-last').value,
      nickname: bk.querySelector('#cr-nick').value, birthdate: bk.querySelector('#cr-bday').value, description: bk.querySelector('#cr-desc').value,
      org: bk.querySelector('#cr-org').value, title: bk.querySelector('#cr-title').value,
      ...(isEdit ? { phones: bk.querySelector('#cr-phones').value, emails: bk.querySelector('#cr-emails').value, addresses: bk.querySelector('#cr-addresses').value } : {}) });
    if (problem(v1)) { fail(t('tab.crm.name_required')); return; }
    const btn = e.target;
    btn.disabled = true; fail('');
    try {
      if (isEdit) {
        const patch = patchBody(v0, v1);
        if (Object.keys(patch).length) {
          await api(`/v1/crm/contacts/${c.id}`, { method: 'PATCH', body: { ...patch, user_id: state.user } });
          toast(t('tab.crm.updated'));
        }
      } else {
        await api('/v1/crm/contacts', { body: { ...createBody(v1, { email: bk.querySelector('#cr-email').value, phone: bk.querySelector('#cr-phone').value }), user_id: state.user } });
        toast(t('tab.crm.created'));
      }
      bk.remove();
      crmAll = null;
      await loadContacts();
      if (isEdit) openContact(c.id);
    } catch (err) { btn.disabled = false; fail(t('tab.crm.error', { message: errMessage(err) })); }
  });
}

// ── possible duplicates and merge ────────────────────────────────────────────
/** A merge is never one click: the person picks which card stays, and sees what moves before it happens. */
function openMerge() {
  if (!crmAll) return;
  const bk = modal('');
  const regroup = () => { computeDuplicates(); return dupGroups; };
  mountDuplicates(bk, { source: pimSrc, call: (path, o) => api(path, { space: false, ...o }), user: () => state.user, h: pimH(), groups: dupGroups, people: crmAll,
    getDetail: async (id) => { const r = await fetch(`/api/v1/crm/contacts/${encodeURIComponent(id)}?user_id=${encodeURIComponent(state.user)}`); if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); },
    toast, regroup,
    onChange: async () => { crmAll = null; selectedId = null; await loadContacts(); renderDetail(); } });
}

/** Groups of possible duplicates from the loaded list and the phone index; the bar above the list says how many. */
function computeDuplicates() {
  dupGroups = crmAll ? duplicateCandidates(crmAll, crmPhones) : [];
  dupIds = duplicateIdSet(dupGroups);
  const el = root && root.querySelector('#crm-dupes');
  if (!el) return;
  el.hidden = !dupGroups.length;
  el.innerHTML = dupGroups.length ? `<button type="button" class="cr-btn cr-btn--sm" data-action="open-dupes">${escHtml(t('tab.crm.pim_dupes', { count: dupGroups.length }))}</button>` : '';
  if (crmAll && root.querySelector('#crm-list')) renderList();
}

/** The phone index is a second, quiet call: without it the finder still works on names and nicknames. */
async function loadPhoneIndex() {
  try {
    const j = pimSrc && pimSrc.mode === 'demo' ? { entries: [] } : await api(`/v1/crm/phone-index?user_id=${encodeURIComponent(state.user)}`, { space: false });
    crmPhones = (j && j.entries) || [];
  } catch { crmPhones = []; }
  computeDuplicates();
}
