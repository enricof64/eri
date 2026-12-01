// SPDX-License-Identifier: AGPL-3.0-only
/**
 * News — ERI News (SPEC brain-assist §96): the person's FreshRSS stories,
 * grouped and ranked by brain-assist: a featured story, a compact list, section
 * chips and the newsletter bar (design 2026-10, dark and light); 👍/👎/«less
 * like this», hide and read (also in FreshRSS) sit in the «⋯» / right-click /
 * long-press menu; the settings (filters in words, sections,
 * newsletter editions) and a preview / «send now» of the newsletter.
 * Pure helpers: ./news-model.js.
 */
import { assist } from '../chat/client.js';
import { escHtml, toast, spinner, empty, icon, mdToHtml, orb } from '../ui.js';
import { t } from '../i18n.js';
import * as NM from './news-model.js';

let root = null;
const S = { status: {}, prefs: {}, stories: [], sections: [], low: 0, hidden: 0,
  showLow: false, showHidden: false, panel: '', filter: '', loadedAt: 0 };
const ACTS = ['up', 'down', 'less', 'hide', 'unhide', 'read', 'unread'];

function onImageError(e) {
  if (e.target instanceof HTMLImageElement && e.target.closest('.news-thumb, .news-feat-img')) e.target.remove();
}

export async function init(el) {
  root = el;
  S.panel = '';
  S.filter = '';
  S.loadedAt = 0;
  root.onclick = onClick;
  root.onchange = e => {
    if (e.target.name === 'news-low') { S.showLow = e.target.checked; loadList(); }
    if (e.target.name === 'news-hidden') { S.showHidden = e.target.checked; loadList(); }
  };
  root.oncontextmenu = e => {
    const article = e.target.closest('[data-story]');
    if (article) { e.preventDefault(); openMenu(article, { x: e.clientX, y: e.clientY }); }
  };
  // a failed image leaves the placeholder (same function: init twice = one listener)
  root.addEventListener('error', onImageError, true);
  root.innerHTML = `<div class="wk-page news-page">
    <header class="news-top"></header>
    <div data-panel></div>
    <div class="news-chips" role="tablist" data-chips></div>
    <div data-list>${spinner()}</div>
    <div class="wk-toolbar news-filters" data-filters></div>
  </div>`;
  bindLongPress(root);
  renderHeader();
  await refresh();
}

export async function refresh() {
  if (!root) return;
  const [status, prefs] = await Promise.all([
    assist('/v1/news/status').catch(() => ({})), assist('/v1/news/prefs').catch(() => ({}))]);
  S.status = status || {};
  S.prefs = prefs || {};
  await loadList();
}

async function loadList() {
  const list = root?.querySelector('[data-list]');
  if (!list) return;
  if (!S.status.linked) {
    list.innerHTML = empty(t('tab.news.not_linked'));
    root.querySelector('[data-filters]').innerHTML = '';
    return;
  }
  list.innerHTML = spinner();
  const q = new URLSearchParams();
  if (S.showLow) q.set('include_low', '1');
  if (S.showHidden) q.set('include_hidden', '1');
  try {
    const r = await assist(`/v1/news/items?${q}`);
    S.stories = r.stories || [];
    S.sections = r.sections || [];
    S.low = r.low_count || 0;
    S.hidden = r.hidden_count || 0;
    S.loadedAt = Date.now();
  } catch (e) {
    list.innerHTML = empty(t('tab.news.error', { message: e.message }));
    return;
  }
  renderHeader();
  renderChips();
  renderFilters();
  renderList();
}

function renderHeader() {
  const el = root.querySelector('.news-top');
  const edition = NM.currentEdition();
  const minSince = S.loadedAt ? Math.floor((Date.now() - S.loadedAt) / 60000) : 0;
  const updatedText = minSince < 1
    ? t('tab.news.updated_now')
    : t('tab.news.updated', { n: minSince });
  const subHtml = S.loadedAt ? ` · ${escHtml(updatedText)}` : '';
  el.innerHTML = `${orb(36, { nohalo: true })}
  <div class="news-brand">
    <h1 class="news-brand-title">${escHtml(t('tab.news.brand'))}</h1>
    <div class="news-sub" data-sub>${escHtml(t(`tab.news.edition_${edition}`))}${subHtml}</div>
  </div>
  <div class="news-tools">
    <button type="button" class="news-round" data-act="refresh" title="${escHtml(t('tab.news.refresh'))}" aria-label="${escHtml(t('tab.news.refresh'))}">${icon('refresh', { size: 20 })}</button>
    <button type="button" class="news-round" data-act="digest" title="${escHtml(t('tab.news.newsletter_preview'))}" aria-label="${escHtml(t('tab.news.newsletter_preview'))}">${icon('mail', { size: 20 })}</button>
    <button type="button" class="news-round" data-act="settings" title="${escHtml(t('tab.news.settings_title'))}" aria-label="${escHtml(t('tab.news.settings_title'))}">${icon('settings', { size: 20 })}</button>
  </div>`;
}

function renderChips() {
  const el = root.querySelector('[data-chips]');
  const fromPrefs = NM.chipSections(S.prefs);
  const sectionNames = fromPrefs.length ? fromPrefs : (S.sections || []);
  const isForYou = !S.filter;
  const chips = [
    `<button type="button" class="news-chip${isForYou ? ' is-on' : ''}" role="tab" aria-selected="${String(isForYou)}" data-act="filter" data-section="">${escHtml(t('tab.news.for_you'))}</button>`
  ];
  for (const sec of sectionNames) {
    const isOn = S.filter === sec;
    chips.push(`<button type="button" class="news-chip${isOn ? ' is-on' : ''}" role="tab" aria-selected="${String(isOn)}" data-act="filter" data-section="${escHtml(sec)}">${escHtml(sec)}</button>`);
  }
  el.innerHTML = chips.join('');
}

function renderFilters() {
  const el = root.querySelector('[data-filters]');
  const offHtml = S.status.enabled ? '' : `<span class="news-note">${escHtml(t('tab.news.off'))}</span>`;
  const errHtml = S.status.last_error
    ? `<span class="news-note news-note--warn">${escHtml(t('tab.news.last_error', { message: S.status.last_error }))}</span>` : '';
  el.innerHTML = `
    <label class="news-toggle"><input type="checkbox" name="news-low"${S.showLow ? ' checked' : ''}> ${escHtml(t('tab.news.show_discarded'))} <span class="wk-chip-n">${escHtml(String(S.low))}</span></label>
    <label class="news-toggle"><input type="checkbox" name="news-hidden"${S.showHidden ? ' checked' : ''}> ${escHtml(t('tab.news.show_hidden'))} <span class="wk-chip-n">${escHtml(String(S.hidden))}</span></label>
    ${offHtml}${errHtml}`;
}

function renderList() {
  const list = root.querySelector('[data-list]');
  const { featured, rest } = NM.pageOf(S.stories, S.prefs.sections || S.sections, S.prefs.priority_sections || [], S.filter);

  if (!featured && !rest.length) { list.innerHTML = empty(t('tab.news.empty')); return; }

  const html = [];

  // A section with sub-topics: its topic stories first, one sub-heading per topic
  // (the featured story included), then «More in <section>».
  const topics = S.filter ? NM.topicsFor(S.prefs.subtopics || {}, S.filter) : [];
  const groups = topics.length ? NM.topicGroups([featured, ...rest].filter(Boolean), topics) : [];
  if (groups.some(g => g.topic !== null)) {
    let first = true;
    for (const group of groups) {
      const head = group.topic !== null ? group.topic : t('tab.news.other_in_section', { section: S.filter });
      html.push(`<h3 class="news-subhead">${escHtml(head)}</h3>`);
      for (const story of group.stories) {
        html.push(first ? renderFeatured(story) : renderItem(story, null));
        first = false;
      }
    }
  } else {
    if (featured) html.push(renderFeatured(featured));
    // Normal rendering with section labels
    const labels = NM.sectionLabels(featured, rest, S.filter);
    for (let i = 0; i < rest.length; i++) {
      html.push(renderItem(rest[i], labels[i]));
    }
  }

  // the edition covers every section, whatever the chip
  const count = NM.footerCount(S.stories.filter(x => !x.low && x.state !== 'hidden'), S.prefs.digest_max);
  if (count > 0) {
    html.push(renderFooter(count));
  }

  list.innerHTML = html.join('');
}

function renderFeatured(s) {
  const id = String(s.id);
  const titleHtml = NM.isClickableUrl(s.url)
    ? `<a href="${escHtml(s.url)}" target="_blank" rel="noopener noreferrer" data-open="${escHtml(id)}">${escHtml(s.title)}</a>`
    : `<span>${escHtml(s.title)}</span>`;
  const src = NM.sourcesLabel(s.sources);
  const rt = s.published ? NM.relTime(s.published) : null;
  const feedLabel = src.first ? src.first : '';
  const countLabel = NM.sourceCount(s) > 1 ? t('tab.news.n_sources', { n: NM.sourceCount(s) }) : '';
  const metaItems = [];
  if (feedLabel) metaItems.push(feedLabel);
  if (rt) metaItems.push(t(`tab.news.time.${rt.key}`, { n: rt.n }));
  if (countLabel) metaItems.push(countLabel);
  const meta = metaItems.join(' · ');

  const badgeHtml = feedLabel ? `<span class="news-badge">${escHtml(NM.badge(feedLabel))}</span>` : '';
  const summaryHtml = s.summary || s.why ? `<p class="news-feat-sum">${escHtml(s.summary || s.why)}</p>` : '';
  const kickerPrefixHtml = !S.filter && s.section ? escHtml(s.section.toUpperCase()) + ' · ' : '';
  const imgSrc = NM.imageSrc(s);
  const imgHtml = imgSrc ? `<img src="${escHtml(imgSrc)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer">` : '';

  return `<article class="news-feat${s.state === 'read' ? ' news-item--read' : ''}" data-story="${escHtml(id)}">
    <div class="news-feat-img" aria-hidden="true">${imgHtml}</div>
    <div class="news-feat-body">
      <div class="news-kicker">${kickerPrefixHtml}${escHtml(t('tab.news.featured'))}</div>
      <h2 class="news-feat-title">${titleHtml}</h2>
      ${summaryHtml}
      <div class="news-meta">${badgeHtml}<span class="news-meta-text">${escHtml(meta)}</span><button type="button" class="news-more" data-act="menu" data-id="${escHtml(id)}" aria-haspopup="menu" aria-label="${escHtml(t('tab.news.more_actions'))}">${icon('more_horiz', { size: 20 })}</button></div>
    </div>
  </article>`;
}

function renderItem(s, label) {
  const id = String(s.id);
  const titleHtml = NM.isClickableUrl(s.url)
    ? `<a href="${escHtml(s.url)}" target="_blank" rel="noopener noreferrer" data-open="${escHtml(id)}">${escHtml(s.title)}</a>`
    : `<span>${escHtml(s.title)}</span>`;
  const src = NM.sourcesLabel(s.sources);
  const rt = s.published ? NM.relTime(s.published) : null;
  const feedLabel = src.first ? src.first : '';
  const countLabel = NM.sourceCount(s) > 1 ? t('tab.news.n_sources', { n: NM.sourceCount(s) }) : '';
  const metaItems = [];
  if (feedLabel) metaItems.push(feedLabel);
  if (rt) metaItems.push(t(`tab.news.time.${rt.key}`, { n: rt.n }));
  if (countLabel) metaItems.push(countLabel);
  const meta = metaItems.join(' · ');

  const labelHtml = label ? `<div class="news-label tone-${String(NM.sectionTone(label))}">${escHtml(label)}</div>` : '';
  const imgSrc = NM.imageSrc(s);
  const imgHtml = imgSrc ? `<img src="${escHtml(imgSrc)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer">` : '';

  return `<article class="news-item${s.state === 'read' ? ' news-item--read' : ''}" data-story="${escHtml(id)}">
    ${labelHtml}
    <div class="news-item-row">
      <div class="news-item-body">
        <div class="news-title">${titleHtml}</div>
        <div class="news-meta"><span class="news-meta-text">${escHtml(meta)}</span><button type="button" class="news-more" data-act="menu" data-id="${escHtml(id)}" aria-haspopup="menu" aria-label="${escHtml(t('tab.news.more_actions'))}">${icon('more_horiz', { size: 20 })}</button></div>
      </div>
      <div class="news-thumb" aria-hidden="true">${imgHtml}</div>
    </div>
  </article>`;
}

function renderFooter(count) {
  const edition = NM.currentEdition();
  const label = edition === 'morning'
    ? t('tab.news.footer_ready_morning', { n: count })
    : t('tab.news.footer_ready', { n: count });
  return `<div class="news-foot">
    ${orb(22, { nohalo: true })}
    <div class="news-foot-text">${escHtml(label)}</div>
    <button type="button" class="news-read" data-act="read-newsletter">${escHtml(t('tab.news.read_newsletter'))}</button>
  </div>`;
}

async function onClick(e) {
  const open = e.target.closest('[data-open]');
  if (open) { feedback(Number(open.dataset.open), 'read', true); return; }   // the link still opens
  const b = e.target.closest('[data-act]');
  if (!b) return;
  const act = b.dataset.act;
  if (act === 'refresh') return doRefresh(b);
  if (act === 'settings') return togglePanel('settings');
  if (act === 'digest') return togglePanel('digest');
  if (act === 'save-prefs') return savePrefs();
  if (act === 'close-panel') return togglePanel('');
  if (act === 'preview') return preview();
  if (act === 'send-digest') return sendDigest(b);
  if (act === 'filter') {
    S.filter = b.dataset.section || '';
    renderChips();
    renderList();
    return;
  }
  if (act === 'menu') return openMenu(b.closest('[data-story]'), { opener: b });
  if (act === 'read-newsletter') return readNewsletter();
  if (ACTS.includes(act)) return feedback(Number(b.dataset.id), act, false);
}

async function feedback(id, action, quiet) {
  if (!id) return;
  try {
    const r = await assist(`/v1/news/items/${id}/feedback`, { body: { action } });
    const i = S.stories.findIndex(s => s.id === id);
    if (i >= 0 && r?.story) {
      if (r.story.state === 'hidden' && !S.showHidden) S.stories.splice(i, 1);
      else S.stories[i] = r.story;
    }
    renderList();
    if (!quiet && ['up', 'down', 'less'].includes(action)) toast(t('tab.news.learned'));
  } catch (err) {
    if (!quiet) toast(t('tab.news.action_error', { message: err.message }));
  }
}

async function doRefresh(b) {
  b.disabled = true;
  try {
    const r = await assist('/v1/news/refresh', { method: 'POST' });
    toast(t('tab.news.refreshed', { new: r?.new || 0, classified: r?.classified || 0 }));
    await refresh();
  } catch (err) {
    toast(err.status === 429 ? t('tab.news.refresh_rate_limited') : t('tab.news.refresh_error', { message: err.message }));
  } finally { b.disabled = false; }
}

function togglePanel(which) {
  S.panel = S.panel === which ? '' : which;
  const el = root.querySelector('[data-panel]');
  if (!S.panel) { el.innerHTML = ''; return; }
  if (S.panel === 'settings') el.innerHTML = settingsHtml();
  else { el.innerHTML = digestHtml(); preview(); }
}

function settingsHtml() {
  const f = NM.formFromPrefs(S.prefs);
  const area = (name, value, ph = '') => `<label class="news-field"><span>${escHtml(t(`tab.news.settings.${name}`))}</span>
    <textarea name="${escHtml(name)}" rows="3"${ph ? ` placeholder="${escHtml(ph)}"` : ''}>${escHtml(value)}</textarea></label>`;
  const num = (name, value, min, max) => `<label class="news-field news-field--num"><span>${escHtml(t(`tab.news.settings.${name}`))}</span>
    <input type="number" name="${escHtml(name)}" min="${escHtml(min)}" max="${escHtml(max)}" value="${escHtml(String(value))}"></label>`;
  const edsHtml = f.editions.map(e => `<label class="news-field news-field--num"><span><input type="checkbox" name="ed-on-${escHtml(e.key)}"${e.enabled ? ' checked' : ''}> ${escHtml(t(`tab.news.settings.edition_${e.key}`))}</span>
    <input type="time" name="ed-time-${escHtml(e.key)}" value="${escHtml(e.time)}"></label>`).join('');
  const filtersHtml = area('filters', f.filters, t('tab.news.settings.filters_example'));
  const listsHtml = ['sections', 'priority_sections', 'include_topics', 'exclude_topics', 'subtopics'].map(k => area(k, f[k], k === 'subtopics' ? t('tab.news.settings.subtopics_example') : '')).join('');
  const numsHtml = num('min_score', f.min_score, 0, 3) + num('per_source_cap', f.per_source_cap, 1, 50) +
    num('digest_max', f.digest_max, 3, 15);
  return `<section class="wk-card news-panel" data-form>
    <div class="wk-card-head"><h2 class="wk-card-title">${escHtml(t('tab.news.settings_title'))}</h2></div>
    <label class="news-toggle"><input type="checkbox" name="enabled"${f.enabled ? ' checked' : ''}> ${escHtml(t('tab.news.settings.enabled'))}</label>
    ${filtersHtml}
    <div class="news-grid">${listsHtml}</div>
    <div class="news-grid">${numsHtml}</div>
    <div class="news-grid"><span class="news-note">${escHtml(t('tab.news.settings.editions'))}</span>${edsHtml}</div>
    <div class="wk-actions">
      <button type="button" class="wk-btn wk-btn--ghost" data-act="close-panel">${escHtml(t('tab.news.cancel'))}</button>
      <button type="button" class="wk-btn wk-btn--primary" data-act="save-prefs">${escHtml(t('tab.news.save'))}</button>
    </div>
  </section>`;
}

async function savePrefs() {
  const form = root.querySelector('[data-form]');
  const v = n => form.querySelector(`[name="${n}"]`);
  const r = NM.bodyFromPrefsForm({
    enabled: v('enabled').checked, filters: v('filters').value, sections: v('sections').value,
    priority_sections: v('priority_sections').value, include_topics: v('include_topics').value,
    exclude_topics: v('exclude_topics').value, subtopics: v('subtopics').value, min_score: v('min_score').value,
    per_source_cap: v('per_source_cap').value, digest_max: v('digest_max').value,
    editions: NM.formFromPrefs(S.prefs).editions.map(e => ({
      key: e.key, enabled: v(`ed-on-${e.key}`).checked, time: v(`ed-time-${e.key}`).value })),
  });
  if (r.error) { toast(t('tab.news.validation_error', { field: t(`tab.news.field.${r.error}`) })); return; }
  try {
    S.prefs = await assist('/v1/news/prefs', { method: 'PUT', body: r.body });
    toast(t('tab.news.prefs_saved'));
    togglePanel('');
    await refresh();
  } catch (err) { toast(t('tab.news.prefs_error', { message: err.message })); }
}

function digestHtml() {
  const cur = NM.currentEdition();
  const opt = k => `<option value="${escHtml(k)}"${k === cur ? ' selected' : ''}>${escHtml(t(`tab.news.settings.edition_${k}`))}</option>`;
  const optsHtml = opt('morning') + opt('evening');
  return `<section class="wk-card news-panel">
    <div class="wk-card-head"><h2 class="wk-card-title">${escHtml(t('tab.news.newsletter_preview'))}</h2>
      <select name="news-edition" data-edition aria-label="${escHtml(t('tab.news.settings.editions'))}">${optsHtml}</select>
      <button type="button" class="wk-btn" data-act="preview" aria-label="${escHtml(t('tab.news.refresh'))}">${icon('refresh', { size: 18 })}</button></div>
    <div class="news-digest" data-digest>${spinner()}</div>
    <div class="wk-actions">
      <button type="button" class="wk-btn wk-btn--ghost" data-act="close-panel">${escHtml(t('tab.news.close'))}</button>
      <button type="button" class="wk-btn wk-btn--primary" data-act="send-digest">${escHtml(t('tab.news.send_now'))}</button>
    </div>
  </section>`;
}

const edition = () => root.querySelector('[data-edition]')?.value || NM.currentEdition();

async function preview() {
  const el = root.querySelector('[data-digest]');
  if (!el) return;
  el.innerHTML = spinner();
  try {
    const r = await assist('/v1/news/digest', { body: { edition: edition(), send: false } });
    el.innerHTML = mdToHtml(r.text || '');      // escapes; links only http(s)
  } catch (err) {
    el.innerHTML = empty(err.status === 409 ? t('tab.news.digest_empty') : t('tab.news.digest_error', { message: err.message }));
  }
}

async function sendDigest(b) {
  b.disabled = true;
  try {
    const r = await assist('/v1/news/digest', { body: { edition: edition(), send: true } });
    toast(r?.delivered ? t('tab.news.digest_sent') : t('tab.news.digest_posted'));
  } catch (err) {
    toast(err.status === 409 ? t('tab.news.digest_empty') : t('tab.news.digest_send_error', { message: err.message }));
  } finally { b.disabled = false; }
}

let menuEl = null;
let menuCleanup = null;

function closeMenu({ focus = true } = {}) {
  if (!menuEl) return;
  const opener = menuEl._opener;
  menuEl.remove();
  menuEl = null;
  menuCleanup?.();
  menuCleanup = null;
  if (focus && opener?.isConnected) opener.focus();
}

/** The story's actions (👍/👎/less, hide, read): «⋯», right-click or long-press. */
function openMenu(article, { x = null, y = null, opener = null } = {}) {
  if (!article) return;
  const id = article.dataset.story;
  const story = S.stories.find(s => String(s.id) === id);
  if (!story) return;
  closeMenu({ focus: false });
  const hidden = story.state === 'hidden';
  const read = story.state === 'read';
  const item = (act, label) => `<button type="button" role="menuitem" class="news-menu-item" data-act="${escHtml(act)}" data-id="${escHtml(id)}">${escHtml(label)}</button>`;
  const menu = document.createElement('div');
  menu.className = 'news-menu';
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', t('tab.news.more_actions'));
  menu.innerHTML = item('up', '👍 ' + t('tab.news.thumbs_up')) + item('down', '👎 ' + t('tab.news.thumbs_down')) +
    item('less', t('tab.news.less_like_this')) + item(hidden ? 'unhide' : 'hide', t(hidden ? 'tab.news.unhide' : 'tab.news.hide')) +
    item(read ? 'unread' : 'read', t(read ? 'tab.news.mark_unread' : 'tab.news.mark_read'));
  menu._opener = opener || article.querySelector('.news-more');
  // inside the page: it inherits the News palette (--nw-*)
  (root.querySelector('.news-page') || document.body).appendChild(menu);
  menuEl = menu;

  // under the «⋯» button, or at the pointer; kept inside the viewport
  const r = opener ? opener.getBoundingClientRect() : null;
  const w = menu.offsetWidth, h = menu.offsetHeight;
  let left = r ? r.right - w : x, top = r ? r.bottom + 4 : y;
  left = Math.max(8, Math.min(left, innerWidth - w - 8));
  if (top + h > innerHeight - 8) top = Math.max(8, (r ? r.top - 4 : top) - h);
  menu.style.left = left + 'px';
  menu.style.top = top + 'px';

  const items = [...menu.querySelectorAll('[role="menuitem"]')];
  items[0]?.focus();
  menu.addEventListener('click', ev => {
    const b = ev.target.closest('[role="menuitem"]');
    if (!b) return;
    closeMenu();
    feedback(Number(b.dataset.id), b.dataset.act, false);
  });
  const onKey = ev => {
    if (ev.key === 'Escape') { ev.preventDefault(); closeMenu(); return; }
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
      ev.preventDefault();
      const i = items.indexOf(document.activeElement);
      items[(i + (ev.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length]?.focus();
    }
    if (ev.key === 'Tab') closeMenu({ focus: false });
  };
  const onOutside = ev => { if (!menu.contains(ev.target)) closeMenu({ focus: false }); };
  document.addEventListener('keydown', onKey);
  // next tick: the click that opened the menu must not close it
  const tid = setTimeout(() => document.addEventListener('pointerdown', onOutside), 0);
  addEventListener('scroll', onOutside, { capture: true, once: true });
  menuCleanup = () => {
    clearTimeout(tid);
    document.removeEventListener('keydown', onKey);
    document.removeEventListener('pointerdown', onOutside);
    removeEventListener('scroll', onOutside, { capture: true });
  };
}

/** Long-press (touch / pen): 500 ms without moving more than 10 px opens the menu. */
function bindLongPress(el) {
  let timer = 0, sx = 0, sy = 0, fired = false;
  const cancel = () => { clearTimeout(timer); timer = 0; };
  el.addEventListener('pointerdown', e => {
    if (e.pointerType === 'mouse' || e.button) return;
    const article = e.target.closest('[data-story]');
    if (!article || e.target.closest('.news-more')) return;
    fired = false; sx = e.clientX; sy = e.clientY;
    cancel();
    timer = setTimeout(() => { fired = true; openMenu(article, { x: sx, y: sy }); }, 500);
  });
  el.addEventListener('pointermove', e => { if (timer && Math.hypot(e.clientX - sx, e.clientY - sy) > 10) cancel(); });
  el.addEventListener('pointerup', cancel);
  el.addEventListener('pointercancel', cancel);
  // the click after a long-press must not open the story
  el.addEventListener('click', e => { if (fired) { fired = false; e.preventDefault(); e.stopPropagation(); } }, true);
}

async function readNewsletter() {
  if (!S.prefs.conversation_id) { togglePanel('digest'); return; }
  const m = await import('./chat.js');
  m.openLater?.({ conversation: S.prefs.conversation_id });
  const app = await import('../app.js');
  app.showTab('chat');
}
