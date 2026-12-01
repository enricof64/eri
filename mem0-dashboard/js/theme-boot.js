// SPDX-License-Identifier: AGPL-3.0-only
/* Bootstrap of the LOOK: theme, accent, density, typography. It must run BEFORE
 * the browser paints, otherwise a dark flash is seen on opening in the light theme
 * (or vice versa): the default CSS is the dark theme, and the correction
 * would arrive only when app.js starts, i.e. after the first paint and after two
 * translation fetches.
 *
 * That is why it is NOT an ES module and has no `defer`: both are deferred by
 * definition. It is a classic blocking script in <head>, which is the only form
 * that guarantees the order, and it is placed before the <link>s to the stylesheets.
 *
 * The design spec wants it INLINE. It cannot be: since 29/07 the
 * dashboard serves a CSP with `script-src 'self'`, which rejects inline
 * scripts. An external same-origin file satisfies it and is indistinguishable
 * in practice — one more GET on a local network, after which the choice is
 * the same. The alternative would be to authorize the inline with a hash: it would break
 * on every change to the snippet, and the symptom would be a white flash that
 * nobody reports as a bug.
 *
 * ── Why accent, density and typography are also HERE (phase 12) ─────────────
 * Until 30/07 this file knew only the theme. The other three preferences
 * of the Appearance section have exactly the same problem, and two of them in a
 * worse form: `--fs`, `--pad` and `--gap` do not change a color, they change the
 * METRICS. Applying them from app.js means the page is laid out at
 * density 7, painted, and then re-laid out at the chosen density: not a flash of
 * color but a layout jump, with the text changing size before your eyes and
 * the scroll shifting. It is the same reason the theme lives here, applied
 * to the more visible of the two cases.
 *
 * Consequence: this file can NO LONGER be just a side effect.
 * The Settings → Appearance section must be able to reapply the same variables
 * when the user moves a slider, and the density formulas must have a
 * single source of truth (duplicating them in js/tabs/sistema.js would mean that
 * in a year the two copies no longer coincide). So it exposes `sbAppearance` on
 * `window`: it is the only possible channel between a classic script and an ES module —
 * a module cannot be imported from here (it would run after the paint, i.e.
 * too late) and a module cannot import a classic script.
 */
(function () {
  // ── storage ────────────────────────────────────────────────────────────────
  // localStorage throws in private browsing and with third-party cookies
  // blocked on some browsers. A wrong look is an aesthetic defect; an
  // exception here is a blank page, because the script is blocking.
  function read(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }
  function write(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* vedi sopra */ }
  }

  // ── vocabolario ───────────────────────────────────────────────────────────
  // I quattro preset del design. Stanno qui e non in js/tabs/sistema.js per due
  // ragioni: servono prima del paint, e ui-lint conta i colori cablati dentro
  // js/tabs/** — la sezione Aspetto deve poterli mostrare senza riportare a zero
  // il debito colore di quella cartella e poi ricrearlo. Le chiavi sono
  // identificatori (finiscono in localStorage): restano stabili e non tradotte,
  // l'etichetta visibile viene dal catalogo i18n.
  // «neutro» (the redesign's default) is the ink colour of the theme: the UI
  // stays monochrome and the colour comes from the orb and the dots. The four
  // coloured presets stay as a personal choice. ON_ACCENT is the text on an
  // accent fill: the ink inverts with the theme, white on the coloured ones.
  var ACCENTS = {
    neutro:  'var(--t1)',
    viola:   '#7c5cff',
    blu:     '#3b82f6',
    verde:   '#10b981',
    arancio: '#f97316'
  };

  // 'mixed' = sans interface + mono where it carries information (numbers, IDs,
  // labels). 'mono' = all mono, which is the dashboard's historical look and remains
  // a legitimate preference. It is obtained by repointing only `--font-ui`:
  // `--font-mono` never changes, otherwise in mono mode there would no longer be
  // any typographic contrast between a number and the sentence surrounding it.
  var FONTS = {
    mixed: "'Geist', system-ui, -apple-system, 'Segoe UI', sans-serif",
    mono:  "'Geist Mono', ui-monospace, 'SFMono-Regular', monospace"
  };

  var DEFAULTS = { accent: 'neutro', density: 7, font: 'mixed' };

  function onAccent(name) { return name === 'neutro' ? 'var(--bg)' : '#fff'; }

  // The spec's formulas (README §"Spacing, radii, density"). One
  // decimal, like the static values of css/tokens.css: at density 7 they must give
  // EXACTLY those numbers (14.0 / 11.3 / 13.3), otherwise the page
  // redraws by half a pixel as soon as this script runs — i.e. the jump that
  // this whole file serves to avoid.
  function metrics(d) {
    return {
      pad: (22 - (d - 1) * 1.33).toFixed(1),
      gap: (18 - (d - 1) * 1.11).toFixed(1),
      fs:  (15 - (d - 1) * 0.28).toFixed(1)
    };
  }

  function normDensity(value) {
    var d = Math.round(Number(value));
    // NaN included: `NaN >= 1` is false, so a corrupted value in
    // localStorage falls back to the default instead of writing `--fs: NaNpx` — which
    // would make the page unreadable and impossible to fix,
    // because the Settings section would become unreadable too.
    return d >= 1 && d <= 10 ? d : DEFAULTS.density;
  }

  function normAccent(value) {
    return Object.prototype.hasOwnProperty.call(ACCENTS, value) ? value : DEFAULTS.accent;
  }

  function normFont(value) {
    return Object.prototype.hasOwnProperty.call(FONTS, value) ? value : DEFAULTS.font;
  }

  // ── stato corrente ────────────────────────────────────────────────────────
  function get() {
    return {
      accent:  normAccent(read('sb-accent')),
      density: normDensity(read('sb-density')),
      font:    normFont(read('sb-font'))
    };
  }

  // Writes the variables on <html>. They are ALWAYS applied, even when they coincide
  // with the defaults: the three inline properties outrank the tokens of
  // css/tokens.css and introduce no differences when the values are the same,
  // while an "if it is the default touch nothing" branch would be a second
  // path to maintain for no gain.
  function apply(pref) {
    var root = document.documentElement;
    var m = metrics(pref.density);
    root.style.setProperty('--accent', ACCENTS[pref.accent]);
    root.style.setProperty('--on-accent', onAccent(pref.accent));
    root.style.setProperty('--pad', m.pad + 'px');
    root.style.setProperty('--gap', m.gap + 'px');
    root.style.setProperty('--fs', m.fs + 'px');
    root.style.setProperty('--font-ui', FONTS[pref.font]);
    // For the CSS: it makes it possible to distinguish the typography mode without
    // re-reading the variable (which is a string of families, not a label).
    root.dataset.font = pref.font;
    root.dataset.density = String(pref.density);
  }

  // Applies AND persists: it is the door used by the Appearance section. It accepts a
  // subset, so a density change does not also rewrite the accent —
  // rewriting a never-chosen value would turn it into an explicit choice,
  // which is the same trap documented for the theme in app.js.
  function set(patch) {
    var cur = get();
    if (patch && patch.accent !== undefined)  write('sb-accent', normAccent(patch.accent));
    if (patch && patch.density !== undefined) write('sb-density', String(normDensity(patch.density)));
    if (patch && patch.font !== undefined)    write('sb-font', normFont(patch.font));
    var next = get();
    apply(next);
    return next;
  }

  // Removes the preferences: it goes back to following the static tokens, i.e. density 7,
  // purple accent, mixed typography. It is not `set(DEFAULTS)`: that would *write*
  // the defaults, and from then on "I never chose" could no longer be told apart
  // from "I chose exactly these".
  function reset() {
    try {
      localStorage.removeItem('sb-accent');
      localStorage.removeItem('sb-density');
      localStorage.removeItem('sb-font');
    } catch (e) { /* vedi read() */ }
    var next = get();
    apply(next);
    return next;
  }

  // ── tema ──────────────────────────────────────────────────────────────────
  var stored = read('sb-theme');
  var theme = stored === 'light' || stored === 'dark' ? stored : null;
  if (!theme) {
    // No saved choice: follow the operating system. matchMedia is missing
    // only on browsers this dashboard has never supported, but the
    // check costs one line and the fallback is the historical theme.
    theme = window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches
      ? 'light' : 'dark';
  }
  document.documentElement.dataset.theme = theme;

  // The browser's status bar on mobile reads <meta name="theme-color">, which
  // was hardwired to #0b0b1c — a color that since 30/07 no longer exists in either
  // theme. Leaving it means a dark bar above a light interface, which on iOS is
  // the most visible thing of the whole theme.
  // Two <meta theme-color> in index.html follow the system; an explicit choice
  // (stored) overwrites both, or the bar would contradict the page.
  if (stored === 'light' || stored === 'dark') {
    var metas = document.querySelectorAll('meta[name="theme-color"]');
    for (var i = 0; i < metas.length; i++)
      metas[i].setAttribute('content', theme === 'light' ? '#F7F7F5' : '#0C0D0F');
  }

  // ── the rest of the look, before the paint ────────────────────────────────
  apply(get());

  window.sbAppearance = {
    ACCENTS: ACCENTS,
    FONTS: FONTS,
    DEFAULTS: DEFAULTS,
    metrics: metrics,
    get: get,
    set: set,
    reset: reset
  };
})();
