// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the page controller: boot, routing, preferences, theme, keyboard, the palette, and the
 * request discipline (a sequence number and an AbortController per navigation, so a slow answer of an old click can
 * never land on a newer screen). Screens are in `views.js`; the transport is the existing `finance/client.js`.
 */
import { t, lang } from '../i18n.js';
import { createClient, demoAllowed } from '../finance/client.js';
import { classifyError } from '../finance/contract.js';
import { parseRoute, routeHref, NAV, navFor } from './router.js';
import { loadPrefs, savePref, nextTheme } from './prefs.js';
import { makeFmt } from './fmt.js';
import { shellHtml, mountPalette } from './shell.js';
import { skeletonHtml, errorHtml } from './states.js';
import { views } from './views.js';

const safe = fn => { try { return fn(); } catch { return null; } };

export async function boot(doc = document, win = window) {
  const root = doc.getElementById('fa-root');
  const stores = { session: safe(() => win.sessionStorage), local: safe(() => win.localStorage) };
  const prefs = loadPrefs(stores);
  const demo = demoAllowed();
  const client = createClient({ demo });
  doc.documentElement.lang = lang;

  let themeChoice = (() => { const v = safe(() => stores.local.getItem('sb-theme')); return v === 'light' || v === 'dark' ? v : 'auto'; })();
  const applyTheme = () => {
    const eff = themeChoice === 'auto' ? (win.matchMedia && win.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark') : themeChoice;
    doc.documentElement.dataset.theme = eff;
    safe(() => (themeChoice === 'auto' ? stores.local.removeItem('sb-theme') : stores.local.setItem('sb-theme', themeChoice)));
  };

  const helpers = () => ({ t, href: routeHref, f: makeFmt({ loc: lang, currency: 'EUR', hidden: prefs.hidden }) });

  let status = null;
  let statusError = '';
  try { status = await client.get('status'); } catch (e) { statusError = (e && e.kind) || classifyError(e); }

  let route = parseRoute(win.location.hash);
  let seq = 0;
  let abort = null;
  let current = null;       // { view, data, ctx }
  let legacy = null;        // the old page, mounted under #/legacy

  root.innerHTML = shellHtml({ t, href: routeHref }, route, prefs, { themeChoice, demo: !!(status && status.meta ? status.meta.provider === 'demo' : demo) });
  const main = doc.getElementById('fa-main');
  const tools = doc.getElementById('fa-tools');

  function chrome() {
    const titleKey = (route.name === 'roles' || route.name === 'settings' || route.name === 'activity') ? route.name : navFor(route);      // «Conti e ruoli» lights up «Budget e cassa» but has its own title
    doc.getElementById('fa-title').textContent = t(`finance.app.nav.${titleKey}`);
    doc.title = `${t(`finance.app.nav.${titleKey}`)} · ${t('finance.app.brand')}`;
    const on = navFor(route);
    doc.querySelectorAll('.fa-nav-link, .fa-tab-link').forEach(a => {
      const id = (a.getAttribute('href') || '').replace(/^#\//, '');
      if (id === on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
  }

  function paintTools() {
    // only the pressed states and the theme icon change: the toolbar is rebuilt from the same builder as the shell
    const tmp = doc.createElement('div');
    tmp.innerHTML = shellHtml({ t, href: routeHref }, route, prefs, { themeChoice });
    const a = doc.activeElement;
    const key = a && tools.contains(a) ? (a.dataset.act ? `[data-act="${a.dataset.act}"]` : a.dataset.person ? `[data-person="${a.dataset.person}"]` : '') : '';
    tools.innerHTML = tmp.querySelector('#fa-tools').innerHTML;
    if (key) { const again = tools.querySelector(key); if (again) again.focus(); }   // the rebuilt button keeps the keyboard focus
  }

  // the width charts draw at: the content box of <main>, so SVG text keeps its real size instead of being scaled down on a phone
  function contentWidth() {
    const cs = win.getComputedStyle(main);
    return Math.max(0, main.clientWidth - (parseFloat(cs.paddingLeft) || 0) - (parseFloat(cs.paddingRight) || 0));
  }

  function renderCurrent() {
    if (!current || !current.view.render) return;
    const ctx = { ...current.ctx, h: helpers(), prefs, width: contentWidth() };
    main.innerHTML = current.view.render(current.data, ctx);
    if (current.view.after) current.view.after(main, current.data, ctx);
  }

  async function show({ focus = true } = {}) {
    const mine = ++seq;
    if (abort) abort.abort();
    abort = new AbortController();
    if (legacy) { legacy.destroy(); legacy = null; }
    current = null;
    chrome();
    const h = helpers();
    if (statusError && route.name !== 'legacy') { main.innerHTML = errorHtml(h, statusError); return; }
    if (route.name === 'legacy') {
      main.innerHTML = '';
      const m = await import('../finance/page.js');
      if (mine !== seq) return;
      legacy = m.mount(main, { client, status, gotoSettings: () => win.location.assign('./') });
      return;
    }
    const view = views[route.name];
    if (!view) { main.innerHTML = errorHtml(h, 'not_found'); return; }
    main.innerHTML = skeletonHtml(h, { rows: 6, tall: true });
    const ctx = { client, route, prefs, signal: abort.signal, caps: (status && status.capabilities) || {}, status, retry: () => show({ focus: false }), main, setPref, rerender: () => renderCurrent(),
      setCommands: list => { extraCommands.length = 0; extraCommands.push(...list); } };
    try {
      const data = await view.load({ ...ctx, h, width: contentWidth() });
      if (mine !== seq) return;
      current = { view, data, ctx };
      renderCurrent();
      if (focus) main.focus({ preventScroll: true });
    } catch (e) {
      if (mine !== seq || (e && e.name === 'AbortError')) return;
      main.innerHTML = errorHtml(h, (e && e.kind) || classifyError(e));
    }
  }

  // ── palette: commands are the sections and the switches; accounts are added by the views through `extraCommands` ──
  const extraCommands = [];
  const palette = mountPalette(doc, {
    emptyText: t('finance.app.palette.none'),
    getItems: () => [
      ...NAV.map(n => ({ id: `go:${n.id}`, label: t(`finance.app.nav.${n.id}`), hint: t('finance.app.palette.go'), keywords: n.id })),
      { id: 'go:activity', label: t('finance.app.nav.activity'), hint: t('finance.app.palette.go'), keywords: 'activity attivita rental let property freelance reserves tax' },
      { id: 'go:roles', label: t('finance.app.nav.roles'), hint: t('finance.app.palette.go'), keywords: 'roles accounts conti ruoli pairs transfers trasferimenti' },
      { id: 'go:settings', label: t('finance.app.nav.settings'), hint: t('finance.app.palette.go'), keywords: 'settings impostazioni switch budget cash cassa planning pianificazione' },
      { id: 'go:holdings', label: t('finance.app.nav.holdings'), hint: t('finance.app.palette.go'), keywords: 'holdings titoli positions' },
      { id: 'act:hide', label: t('finance.app.hide'), hint: t('finance.app.palette.switch'), keywords: 'privacy amounts importi' },
      { id: 'act:theme', label: t('finance.app.theme_label', { mode: t(`finance.app.theme_mode.${nextTheme(themeChoice)}`) }), hint: t('finance.app.palette.switch'), keywords: 'dark light' },
      { id: 'act:me', label: t('finance.app.person.me'), hint: t('finance.app.palette.switch'), keywords: 'person' },
      { id: 'act:family', label: t('finance.app.person.family'), hint: t('finance.app.palette.switch'), keywords: 'household' },
      ...extraCommands,
    ],
    onRun: id => command(id),
  });

  function setPref(key, value, { render = true } = {}) {
    prefs[key] = value;
    savePref(stores, key, value);
    paintTools();
    if (!render) return;
    if (key === 'person') show({ focus: false }); else renderCurrent();
  }
  function command(id) {
    if (id.startsWith('go:')) win.location.hash = routeHref(id.slice(3));
    else if (id.startsWith('open:')) win.location.hash = id.slice(5);
    else if (id === 'act:hide') setPref('hidden', !prefs.hidden);
    else if (id === 'act:theme') { themeChoice = nextTheme(themeChoice); applyTheme(); paintTools(); }
    else if (id === 'act:me') setPref('person', 'me');
    else if (id === 'act:family') setPref('person', 'family');
  }

  doc.addEventListener('click', e => {
    const b = e.target.closest('[data-act], [data-person]');
    if (!b) return;
    if (b.dataset.person) setPref('person', b.dataset.person);
    else if (b.dataset.act === 'hide') command('act:hide');
    else if (b.dataset.act === 'theme') command('act:theme');
    else if (b.dataset.act === 'palette') palette.open();
    else if (b.dataset.act === 'retry') show({ focus: false });
  });

  // One shortcut only: Ctrl/Cmd+K. Single-key shortcuts are left out on purpose: a stray keypress must not reveal hidden
  // amounts on a shared screen, and they would need an off switch (WCAG 2.1.4). The palette reaches everything else.
  doc.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); palette.isOpen() ? palette.close() : palette.open(); }
  });

  win.addEventListener('hashchange', () => { route = parseRoute(win.location.hash); show(); });
  win.addEventListener('resize', (() => { let id = 0; return () => { win.clearTimeout(id); id = win.setTimeout(renderCurrent, 150); }; })());
  if (win.matchMedia) win.matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => { if (themeChoice === 'auto') applyTheme(); });

  applyTheme();
  win.__faReady = show().then(() => { doc.documentElement.dataset.faReady = '1'; });
  return { show, palette };
}
