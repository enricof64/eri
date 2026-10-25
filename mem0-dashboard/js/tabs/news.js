/**
 * News — ERI News (SPEC brain-assist §96): the person's FreshRSS stories,
 * grouped and ranked by brain-assist, with 👍/👎/«less like this», hide and
 * read (also in FreshRSS); the settings (filters in words, sections,
 * newsletter editions) and a preview / «send now» of the newsletter.
 * Pure helpers: ./news-model.js.
 */
import { assist } from '../chat/client.js';
import { escHtml, toast, spinner, empty, icon, mdToHtml } from '../ui.js';
import { t } from '../i18n.js';
import * as NM from './news-model.js';

let root = null;
const S = { status: {}, prefs: {}, stories: [], sections: [], low: 0, hidden: 0,
  showLow: false, showHidden: false, panel: '' };
const ACTS = ['up', 'down', 'less', 'hide', 'unhide', 'read', 'unread'];

export async function init(el) {
  root = el;
  S.panel = '';
  root.onclick = onClick;
  root.onchange = e => {
    if (e.target.name === 'news-low') { S.showLow = e.target.checked; loadList(); }
    if (e.target.name === 'news-hidden') { S.showHidden = e.target.checked; loadList(); }
  };
  root.innerHTML = `<div class="wk-page news-page">
    <header class="wk-hero wk-hero--row">
      <div><div class="wk-kicker">${escHtml(t('tab.news.kicker'))}</div><h1 class="wk-hero-title">${escHtml(t('tab.news.title'))}</h1></div>
      <div class="wk-toolbar">
        <button type="button" class="wk-btn" data-act="refresh" title="${escHtml(t('tab.news.refresh'))}" aria-label="${escHtml(t('tab.news.refresh'))}">${icon('refresh', { size: 18 })}</button>
        <button type="button" class="wk-btn" data-act="digest">${icon('mail', { size: 18 })} ${escHtml(t('tab.news.newsletter_preview'))}</button>
        <button type="button" class="wk-btn" data-act="settings" title="${escHtml(t('tab.news.settings_title'))}" aria-label="${escHtml(t('tab.news.settings_title'))}">${icon('settings', { size: 18 })}</button>
      </div>
    </header>
    <div data-panel></div>
    <div class="wk-toolbar news-filters" data-filters></div>
    <div data-list>${spinner()}</div>
  </div>`;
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
  } catch (e) {
    list.innerHTML = empty(t('tab.news.error', { message: e.message }));
    return;
  }
  renderFilters();
  renderList();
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
  const groups = NM.groupStories(S.stories, S.prefs.sections || S.sections, S.prefs.priority_sections || []);
  if (!groups.length) { list.innerHTML = empty(t('tab.news.empty')); return; }
  list.innerHTML = groups.map(g => {
    const cardsHtml = g.stories.map(card).join('');
    return `<section class="wk-card news-group${g.priority ? ' news-group--priority' : ''}">
    <div class="wk-card-head"><h2 class="wk-card-title">${escHtml(g.section || t('tab.news.other'))}</h2><span class="wk-chip-n">${escHtml(String(g.stories.length))}</span></div>
    ${cardsHtml}
  </section>`;
  }).join('');
}

function card(s) {
  const id = String(s.id);
  const titleHtml = NM.isClickableUrl(s.url)
    ? `<a class="news-title" href="${escHtml(s.url)}" target="_blank" rel="noopener noreferrer" data-open="${escHtml(id)}">${escHtml(s.title)}</a>`
    : `<span class="news-title">${escHtml(s.title)}</span>`;
  const src = NM.sourcesLabel(s.sources);
  const rt = s.published ? NM.relTime(s.published) : null;
  const meta = [src.first ? (src.more ? t('tab.news.sources_more', { first: src.first, n: src.more }) : src.first) : '',
    rt ? t(`tab.news.time.${rt.key}`, { n: rt.n }) : ''].filter(Boolean).join(' · ');
  const othersHtml = (s.sources || []).slice(1).filter(x => NM.isClickableUrl(x.url))
    .map(x => `<a href="${escHtml(x.url)}" target="_blank" rel="noopener noreferrer">${escHtml(x.feed || x.url)}</a>`).join(' · ');
  const btn = (act, label, glyphHtml, on) => `<button type="button" class="wk-btn wk-btn--ghost news-act${on ? ' active' : ''}" data-act="${escHtml(act)}" data-id="${escHtml(id)}" title="${escHtml(label)}" aria-label="${escHtml(label)}"${on ? ' aria-pressed="true"' : ''}>${glyphHtml}</button>`;
  const hidden = s.state === 'hidden';
  const read = s.state === 'read';
  const actionsHtml = [
    btn('up', t('tab.news.thumbs_up'), '👍', s.feedback === 'up'),
    btn('down', t('tab.news.thumbs_down'), '👎', s.feedback === 'down'),
    btn('less', t('tab.news.less_like_this'), escHtml(t('tab.news.less_short')), s.feedback === 'less'),
    btn(hidden ? 'unhide' : 'hide', t(hidden ? 'tab.news.unhide' : 'tab.news.hide'), icon(hidden ? 'visibility' : 'visibility_off', { size: 18 })),
    btn(read ? 'unread' : 'read', t(read ? 'tab.news.mark_unread' : 'tab.news.mark_read'), icon(read ? 'undo' : 'done', { size: 18 })),
  ].join('');
  const alsoHtml = othersHtml ? `<div class="news-meta">${escHtml(t('tab.news.also_on'))} ${othersHtml}</div>` : '';
  return `<article class="news-card${read ? ' news-card--read' : ''}${s.low ? ' news-card--low' : ''}" data-story="${escHtml(id)}">
    <div class="news-head">${titleHtml}</div>
    <div class="news-meta">${escHtml(meta)}</div>
    ${s.why ? `<div class="news-why">${escHtml(s.why)}</div>` : ''}
    ${s.summary ? `<div class="news-summary">${escHtml(s.summary)}</div>` : ''}
    ${alsoHtml}
    <div class="news-actions">${actionsHtml}</div>
  </article>`;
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
  const listsHtml = ['sections', 'priority_sections', 'include_topics', 'exclude_topics'].map(k => area(k, f[k])).join('');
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
    exclude_topics: v('exclude_topics').value, min_score: v('min_score').value,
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
