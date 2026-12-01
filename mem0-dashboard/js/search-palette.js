// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Universal search ⌘K — modal overlay callable from any tab.
 * Queries POST /v1/ask (unified retrieval: memories, journal, coding
 * sessions, RAG documents, SiYuan knowledge, tasks, CRM, finance, graph) and
 * shows the results grouped by type with click-through to the relevant tab.
 * Exports openSearchPalette() — same pattern as voice-chat.js/openVoiceChat().
 *
 * WHY IT IS REDONE TOGETHER WITH `tabs/cerca.js` (UI refactor plan §3.3)
 * -------------------------------------------------------------------------
 * The palette *is* the search: same endpoint, same layer vocabulary, same
 * function for whoever uses it. It was also the last shell file entirely in
 * hardwired Italian, with styles in an injected `<style>` and hand-written
 * colors. The two things touched the same lines, and §3.3 asks for a
 * single pass precisely so as not to rewrite the same templates twice with the
 * escaping discipline to re-verify by hand.
 *
 * Three things changed, and none of the three is «cleanup»:
 *   1. literals go through `t()`, keys `app.palette.*` — the palette is shell
 *      chrome, not a section, so it doesn't live under `tab.*`;
 *   2. the injected `<style>` became a block of `css/components.css`. Rules
 *      in a `<style>` built by JS work, but a `:hover` or a
 *      `:focus-visible` written there stays invisible to whoever reads the CSS and doesn't
 *      survive a theme change. Now they are real rules, and that is how the
 *      palette finally has a visible keyboard focus;
 *   3. no more `var(--text-dim, #64748b)`: those fallbacks date from before
 *      `css/tokens.css`, the tokens all exist, and a hardwired fallback is a
 *      color that the light theme doesn't reach — i.e. exactly the defect that
 *      §1.4 counts.
 */
import { lookingAtNow, spaceHeader } from './space-state.js';
import { state, showTab, personUser } from './app.js';
import { escHtml, icon } from './ui.js';
import { t, d } from './i18n.js';

let overlay = null;

// /v1/ask layer map → icon + destination tab. The LABEL isn't here: it is
// the same as `tabs/cerca.js` and lives in `layer.*` in the catalogs, so a layer
// doesn't end up being called two different ways two screens apart —
// which is exactly how it was («Memoria» here, «Memory»/«Memorie» there).
const LAYERS = {
  memory:         { icon: 'neurology', tab: 'memorie' },
  journal:        { icon: 'menu_book', tab: 'journal' },
  coding_session: { icon: 'terminal', tab: 'sessioni' },
  document:       { icon: 'description', tab: 'rag' },
  knowledge:      { icon: 'article', tab: 'wiki' },
  task:           { icon: 'task_alt', tab: 'task' },
  crm:            { icon: 'group', tab: 'crm' },
  finance:        { icon: 'account_balance_wallet', tab: 'finanza' },
  graph:          { icon: 'hub', tab: 'grafo' },
};

// Fallback to the raw value: a new layer on the server side shows up with its
// identifier instead of disappearing from the palette.
const layerName = key => t(`layer.${key}`, null, key);

export function openSearchPalette() {
  if (overlay) { overlay.querySelector('#sp-input')?.focus(); return; }
  overlay = document.createElement('div');
  overlay.id = 'sp-overlay';
  overlay.innerHTML = `
    <div id="sp-box" role="dialog" aria-modal="true" aria-label="${escHtml(t('app.palette.title'))}">
      <div id="sp-head">
        <span id="sp-glyph" aria-hidden="true">${icon('search')}</span>
        <input id="sp-input" type="text" placeholder="${escHtml(t('app.palette.placeholder'))}"
               autocomplete="off" spellcheck="false"
               aria-label="${escHtml(t('app.palette.input_label'))}">
        <span id="sp-hint">${escHtml(t('app.palette.hint_esc'))}</span>
      </div>
      <div id="sp-results" role="listbox" aria-label="${escHtml(t('app.palette.results_label'))}"
        ><div class="sp-empty">${escHtml(t('app.palette.empty_start'))}</div></div>
    </div>`;
  document.body.appendChild(overlay);

  const input = overlay.querySelector('#sp-input');
  const results = overlay.querySelector('#sp-results');
  let seq = 0;                       // scarta risposte fuori ordine
  let debounceT = null;
  let flat = [];                     // keyboard-navigable rows
  let active = -1;

  const close = () => { overlay?.remove(); overlay = null; document.removeEventListener('keydown', onKey); };

  overlay.addEventListener('click', e => { if (e.target === overlay) close(); });

  function setActive(i) {
    const rows = results.querySelectorAll('.sp-row');
    rows.forEach(r => { r.classList.remove('sp-active'); r.setAttribute('aria-selected', 'false'); });
    if (i < 0 || i >= rows.length) { active = -1; results.removeAttribute('aria-activedescendant'); return; }
    active = i;
    rows[i].classList.add('sp-active');
    // `aria-selected` + `aria-activedescendant` on the listbox. Arrow-key navigation
    // doesn't move the focus — it stays in the input, otherwise one would stop
    // being able to type — and without these two attributes a screen reader has no
    // way of knowing which row is the current one: the `.sp-active` class
    // is information only for those who can see.
    rows[i].setAttribute('aria-selected', 'true');
    results.setAttribute('aria-activedescendant', rows[i].id);
    rows[i].scrollIntoView({ block: 'nearest' });
  }

  function go(item) {
    close();
    if (item?.tab) showTab(item.tab);
  }

  /** A single place from which the panel's status messages come out: all of them
   *  also reset the keyboard navigation, and before it had to be remembered by
   *  hand in five places (one had already forgotten the `aria`).
   *
   *  It takes the already-translated TEXT and not the key: `t()` has to be written in place,
   *  or `scripts/i18n-lint.mjs` can't see that those keys are used
   *  and reports them as dead — i.e. we lose the check that prevents
   *  a key from disappearing from the catalogs while the code still asks for it. */
  function say(text) {
    results.innerHTML = `<div class="sp-empty">${escHtml(text)}</div>`;
    flat = []; active = -1;
    results.removeAttribute('aria-activedescendant');
  }

  async function run(q) {
    q = q.trim();
    if (q.length < 2) return say(t('app.palette.empty_short'));
    const my = ++seq;
    say(t('app.palette.searching'));
    const look = lookingAtNow();
    let data;
    try {
      const res = await fetch('/api/v1/ask', {
        // The space the person is looking at (SPEC §131): its archive, or theirs.
        method: 'POST', headers: { 'Content-Type': 'application/json', ...spaceHeader(look && look.id) },
        body: JSON.stringify({ query: q, user_id: look && look.scope_id ? look.scope_id : personUser(), include_shared: true, limit: 24 }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      data = await res.json();
    } catch (e) {
      if (my !== seq) return;
      return say(t('app.palette.error', { message: e.message }));
    }
    if (my !== seq) return;   // a more recent query has already answered

    const hits = data.results || [];
    if (!hits.length) return say(t('app.palette.no_results'));

    // group by layer preserving the groups' relevance order
    const order = [];
    const groups = {};
    for (const h of hits) {
      const L = h.layer || 'memory';
      if (!groups[L]) { groups[L] = []; order.push(L); }
      groups[L].push(h);
    }
    flat = [];
    let html = '';
    for (const L of order) {
      const cfg = LAYERS[L] || { icon: 'label', tab: null };
      const label = layerName(L);
      html += `<div class="sp-group">${icon(cfg.icon, { size: 15 })} ${escHtml(label)}</div>`;
      for (const h of groups[L]) {
        const idx = flat.length;
        flat.push({ tab: cfg.tab });
        const title = (h.meta && h.meta.title) || (h.text || '').slice(0, 60) || label;
        // The `id` is needed for `aria-activedescendant`: without an id the active row isn't
        // addressable and the attribute can't be written.
        // The date now goes through `d()` and is no longer raw: the API sends '2026-07-11', which
        // in an English interface doesn't read as a local date, and the
        // active language is already decided once and for all in i18n.js.
        html += `<div class="sp-row" id="sp-row-${escHtml(String(idx))}" data-idx="${escHtml(String(idx))}"
          role="option" aria-selected="false">
          <span class="sp-ic" aria-hidden="true">${icon(cfg.icon, { size: 18 })}</span>
          <div class="sp-main">
            <div class="sp-title">${escHtml(title)}</div>
            ${h.text ? `<div class="sp-text">${escHtml(h.text)}</div>` : ''}
          </div>
          ${h.date ? `<span class="sp-date">${escHtml(d(h.date, { dateStyle: 'medium' }))}</span>` : ''}
        </div>`;
      }
    }
    // Same reason documented at length in tabs/cerca.js:unmark(): Postgres's
    // `ts_headline` delivers the passages with the highlighting already
    // inside the text, and without this pass the palette showed
    // «Contain<mark>e</mark>r IP Rol<mark>e</mark>» on every `knowledge` row. Two
    // fixed sequences are un-escaped on a string in which every
    // dangerous character is already an entity.
    results.innerHTML = html
      .replace(/&lt;mark&gt;/g, '<mark>').replace(/&lt;\/mark&gt;/g, '</mark>');
    active = -1;
    results.removeAttribute('aria-activedescendant');
    results.querySelectorAll('.sp-row').forEach(r =>
      r.addEventListener('click', () => go(flat[+r.dataset.idx])));
  }

  input.addEventListener('input', () => {
    clearTimeout(debounceT);
    debounceT = setTimeout(() => run(input.value), 250);
  });

  function onKey(e) {
    if (e.key === 'Escape') { e.preventDefault(); return close(); }
    if (e.key === 'ArrowDown') { e.preventDefault(); return setActive(Math.min(active + 1, flat.length - 1)); }
    if (e.key === 'ArrowUp') { e.preventDefault(); return setActive(Math.max(active - 1, 0)); }
    if (e.key === 'Enter') {
      e.preventDefault();
      if (active >= 0 && flat[active]) return go(flat[active]);
      if (flat.length) return go(flat[0]);
    }
  }
  document.addEventListener('keydown', onKey);
  setTimeout(() => input.focus(), 30);
}
