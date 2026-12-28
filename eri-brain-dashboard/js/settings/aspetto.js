// SPDX-License-Identifier: MPL-2.0
/** Impostazioni → Aspetto: theme, accent, density, typography and language. */
import { escHtml } from '../ui.js';
import { mountLanguagePicker, t } from '../i18n.js';
import { S, sect } from './core.js';
import { renderTodayWidgets } from './today-widgets.js';

// ── 6. Aspetto ───────────────────────────────────────────────────────────────
// Theme, accent, density, typography and language. Five personal preferences:
// it is the only section, with «I miei collegamenti», that does not administer
// the plant, and that is why it sits after the separator and is also seen by
// whoever is not an administrator.
//
// PERSISTENCE IS NOT HERE. It lives in js/theme-boot.js, which is a blocking
// classic script in <head> and therefore the only place where a preference can
// be applied BEFORE the first paint. This section is only the interface: it
// reads `window.sbAppearance.get()` and calls `.set()`. The density formulas,
// the values of the four accents and the two font stacks live there, in a single
// copy. The why is written out at length at the top of that file; the short
// version is that `--fs`, `--pad` and `--gap` change the METRICS, and applying
// them from here — that is, after app.js, the translations and the tab have
// loaded — would mean laying the page out twice at every opening, with a
// visible jump.
//
// The THEME is not even written here: it delegates to the sidebar's toggle.
// See setTheme().
export function renderAspetto(body) {
  const app = window.sbAppearance;
  if (!app) {
    // It only happens if theme-boot.js was not loaded (a browser with an old copy
    // in cache, or the file not served). Better to say so than to show controls
    // that do nothing.
    body.innerHTML = `<div class="empty settings-err">${escHtml(t('tab.sistema.asp.unavailable'))}</div>`;
    return;
  }
  const pref = app.get();
  const theme = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
  const m = app.metrics(pref.density);

  const chip = (action, value, on, label, extra = '') =>
    `<button class="asp-chip ${escHtml(extra)}" type="button" data-action="${escHtml(action)}"
             data-value="${escHtml(value)}" aria-pressed="${on ? 'true' : 'false'}">${label}</button>`;

  const accentChips = Object.keys(app.ACCENTS).map(name => chip(
    'asp-accent', name, name === pref.accent,
    `<span class="asp-swatch" style="background:${escHtml(app.ACCENTS[name])}" aria-hidden="true"></span>`
    + escHtml(t(`tab.sistema.asp.accent.${name}`)))).join('');

  body.innerHTML = `
    ${sect(t('tab.sistema.asp.title'), `
      <div class="asp-group" role="group" aria-labelledby="asp-l-theme">
        <div class="asp-label" id="asp-l-theme">${escHtml(t('tab.sistema.asp.theme'))}</div>
        <div class="asp-chips">
          ${chip('asp-theme', 'dark', theme === 'dark', escHtml(t('app.theme_dark')))}
          ${chip('asp-theme', 'light', theme === 'light', escHtml(t('app.theme_light')))}
        </div>
        <div class="settings-note">${escHtml(t('tab.sistema.asp.theme_note'))}</div>
      </div>

      <div class="asp-group" role="group" aria-labelledby="asp-l-accent">
        <div class="asp-label" id="asp-l-accent">${escHtml(t('tab.sistema.asp.accent_label'))}</div>
        <div class="asp-chips">${accentChips}</div>
      </div>

      <div class="asp-group" role="group" aria-labelledby="asp-l-density">
        <div class="asp-label" id="asp-l-density">${escHtml(t('tab.sistema.asp.density'))}</div>
        <div class="asp-slider">
          <input class="asp-range" type="range" id="asp-density" min="1" max="10" step="1"
                 value="${escHtml(String(pref.density))}"
                 aria-labelledby="asp-l-density" aria-describedby="asp-density-out">
          <output class="asp-out" id="asp-density-out" for="asp-density">${escHtml(String(pref.density))}</output>
        </div>
        <div class="asp-scale" aria-hidden="true">
          <span>${escHtml(t('tab.sistema.asp.roomy'))}</span>
          <span>${escHtml(t('tab.sistema.asp.dense'))}</span>
        </div>
        <div class="asp-metrics" id="asp-metrics">${escHtml(
          t('tab.sistema.asp.metrics', { fs: m.fs, pad: m.pad, gap: m.gap }))}</div>
      </div>

      <div class="asp-group" role="group" aria-labelledby="asp-l-font">
        <div class="asp-label" id="asp-l-font">${escHtml(t('tab.sistema.asp.font'))}</div>
        <div class="asp-chips">
          ${chip('asp-font', 'mixed', pref.font === 'mixed', escHtml(t('tab.sistema.asp.font_mixed')), 'asp-chip--mixed')}
          ${chip('asp-font', 'mono', pref.font === 'mono', escHtml(t('tab.sistema.asp.font_mono')), 'asp-chip--mono')}
        </div>
        <div class="settings-note">${escHtml(t('tab.sistema.asp.font_note'))}</div>
      </div>

      <div class="asp-group">
        <div class="asp-label" id="asp-l-lang">${escHtml(t('lang.label'))}</div>
        <div class="asp-lang" id="asp-lang"></div>
      </div>

      <div class="asp-group">
        <button class="btn btn-sm" data-action="asp-reset">${escHtml(t('tab.sistema.asp.reset'))}</button>
        <div class="settings-note">${escHtml(t('tab.sistema.asp.reset_note'))}</div>
      </div>`)}<div data-today-widgets></div><div data-second-factor></div>`;

  // SPEC §835: which widgets Today shows (per person, drawn on its own so a slow prefs call never delays the rest)
  renderTodayWidgets(body.querySelector('[data-today-widgets]'));

  // the second factor: state and the link to the page that sets it up (drawn on its own, like the widgets)
  import('./second-factor-card.js').then(m => m.mountSecondFactor(body.querySelector('[data-second-factor]'))).catch(() => {});

  // The language picker is the SAME as the sidebar's (js/i18n.js): it mounts a
  // <select> that reloads the page on change. Rewriting one here would mean two
  // places where the language is chosen, with two behaviours to keep aligned.
  mountLanguagePicker(S.root?.querySelector('#asp-lang'));
}

// The theme is not applied here: it is delegated to the sidebar toggle, which is
// already the only place that knows how to write it (app.js: applyTheme +
// renderThemeToggle, key `sb-theme`). Copying those three lines here would give
// two sources of the same state, and the symptom would be subtle — the theme
// would change but the label of the sidebar button would stay the old one,
// because renderThemeToggle() is not exported. A synthetic click on the real
// button is consistent by construction.
//
// The fallback is for the case where that button does not exist (index.html is
// shared and may change): better a theme that applies without updating a label
// that is not there than an inert control.
export function setTheme(next) {
  const cur = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
  if (cur === next) return;
  const toggle = document.getElementById('theme-toggle');
  if (toggle) { toggle.click(); return; }
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem('sb-theme', next); } catch { /* see theme-boot */ }
  const meta = document.querySelector('meta[name="theme-color"]');
  // The value is not copied: --bg-2 is read AFTER changing data-theme, so it
  // stays aligned with the tokens even if one day the background changes.
  if (meta) meta.setAttribute('content',
    getComputedStyle(document.documentElement).getPropertyValue('--bg-2').trim());
}

// Updates the `aria-pressed` of a group of chips without redrawing the section.
// Redrawing would be simpler but would move the focus: whoever picks the accent
// with the keyboard would find themself at the top of the page at every Enter,
// which is the classic way to make a group of options unusable.
export function markPressed(action, value) {
  S.root?.querySelectorAll(`[data-action="${action}"]`).forEach(b => {
    b.setAttribute('aria-pressed', String(b.dataset.value === value));
  });
}
