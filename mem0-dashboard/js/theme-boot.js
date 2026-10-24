/* Bootstrap dell'ASPETTO: tema, accento, densità, tipografia. Deve girare PRIMA
 * che il browser dipinga, altrimenti si vede un lampo scuro all'apertura in tema
 * chiaro (o viceversa): il CSS di default è il tema scuro, e la correzione
 * arriverebbe solo quando app.js parte, cioè dopo il primo paint e dopo due
 * fetch di traduzioni.
 *
 * Per questo NON è un modulo ES e non ha `defer`: entrambi sono differiti per
 * definizione. È uno script classico e bloccante in <head>, che è l'unica forma
 * che garantisce l'ordine, ed è messo prima dei <link> ai fogli di stile.
 *
 * La specifica del design lo vuole INLINE. Non può esserlo: dal 29/07 la
 * dashboard serve una CSP con `script-src 'self'`, che rifiuta gli script
 * inline. Un file esterno same-origin la soddisfa ed è indistinguibile in
 * pratica — un GET in più su una rete locale, dopo il quale la scelta è la
 * stessa. L'alternativa sarebbe autorizzare l'inline con un hash: si romperebbe
 * a ogni modifica dello snippet, e il sintomo sarebbe un lampo bianco che
 * nessuno segnala come bug.
 *
 * ── Perché anche accento, densità e tipografia stanno QUI (fase 12) ──────────
 * Fino al 30/07 questo file conosceva solo il tema. Le altre tre preferenze
 * della sezione Aspetto hanno però lo stesso identico problema, e due di esse
 * in forma peggiore: `--fs`, `--pad` e `--gap` non cambiano un colore, cambiano
 * le METRICHE. Applicarle da app.js significa che la pagina viene impaginata a
 * densità 7, dipinta, e poi ri-impaginata alla densità scelta: non un lampo di
 * colore ma un salto di layout, con il testo che cambia corpo sotto gli occhi e
 * lo scroll che si sposta. È lo stesso motivo per cui il tema sta qui, applicato
 * al caso più visibile dei due.
 *
 * Conseguenza: questo file NON può più essere solo un effetto collaterale.
 * La sezione Impostazioni → Aspetto deve poter riapplicare le stesse variabili
 * quando l'utente muove uno slider, e le formule della densità devono avere una
 * sola sorgente di verità (duplicarle in js/tabs/sistema.js vorrebbe dire che
 * fra un anno le due copie non coincidono più). Quindi espone `sbAppearance` su
 * `window`: è l'unico canale possibile fra uno script classico e un modulo ES —
 * un modulo non può essere importato da qui (girerebbe dopo il paint, cioè
 * troppo tardi) e un modulo non può importare uno script classico.
 */
(function () {
  // ── deposito ──────────────────────────────────────────────────────────────
  // localStorage lancia in navigazione privata e con i cookie di terze parti
  // bloccati su alcuni browser. Un aspetto sbagliato è un difetto estetico; una
  // eccezione qui è una pagina bianca, perché lo script è bloccante.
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

  // 'mixed' = interfaccia sans + mono dove porta informazione (numeri, ID,
  // label). 'mono' = tutto mono, che è l'aspetto storico della dashboard e resta
  // una preferenza legittima. Si ottiene ripuntando la sola `--font-ui`:
  // `--font-mono` non cambia mai, altrimenti in modalità mono non esisterebbe
  // più alcun contrasto tipografico fra un numero e la frase che lo circonda.
  var FONTS = {
    mixed: "'Geist', system-ui, -apple-system, 'Segoe UI', sans-serif",
    mono:  "'Geist Mono', ui-monospace, 'SFMono-Regular', monospace"
  };

  var DEFAULTS = { accent: 'neutro', density: 7, font: 'mixed' };

  function onAccent(name) { return name === 'neutro' ? 'var(--bg)' : '#fff'; }

  // Le formule della specifica (README §"Spaziature, raggi, densità"). Una
  // decimale, come i valori statici di css/tokens.css: a densità 7 devono dare
  // ESATTAMENTE quei numeri (14.0 / 11.3 / 13.3), altrimenti la pagina si
  // ridisegna di mezzo pixel appena questo script gira — cioè il salto che
  // tutto questo file serve a evitare.
  function metrics(d) {
    return {
      pad: (22 - (d - 1) * 1.33).toFixed(1),
      gap: (18 - (d - 1) * 1.11).toFixed(1),
      fs:  (15 - (d - 1) * 0.28).toFixed(1)
    };
  }

  function normDensity(value) {
    var d = Math.round(Number(value));
    // NaN compreso: `NaN >= 1` è falso, quindi un valore corrotto in
    // localStorage ricade sul default invece di scrivere `--fs: NaNpx` — che
    // renderebbe la pagina illeggibile e sarebbe impossibile da correggere,
    // perché anche la sezione Impostazioni diventerebbe illeggibile.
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

  // Scrive le variabili su <html>. Si applicano SEMPRE, anche quando coincidono
  // con i default: le tre proprietà inline valgono più dei token di
  // css/tokens.css e non introducono differenze quando i valori sono gli stessi,
  // mentre un ramo "se è il default non toccare nulla" sarebbe una seconda
  // strada da tenere in piedi per non guadagnare niente.
  function apply(pref) {
    var root = document.documentElement;
    var m = metrics(pref.density);
    root.style.setProperty('--accent', ACCENTS[pref.accent]);
    root.style.setProperty('--on-accent', onAccent(pref.accent));
    root.style.setProperty('--pad', m.pad + 'px');
    root.style.setProperty('--gap', m.gap + 'px');
    root.style.setProperty('--fs', m.fs + 'px');
    root.style.setProperty('--font-ui', FONTS[pref.font]);
    // Per il CSS: permette di distinguere la modalità tipografica senza
    // rileggere la variabile (che è una stringa di famiglie, non un'etichetta).
    root.dataset.font = pref.font;
    root.dataset.density = String(pref.density);
  }

  // Applica E persiste: è la porta che usa la sezione Aspetto. Accetta un
  // sottoinsieme, così un cambio di densità non riscrive anche l'accento —
  // riscrivere un valore mai scelto lo trasformerebbe in una scelta esplicita,
  // che è la stessa trappola documentata per il tema in app.js.
  function set(patch) {
    var cur = get();
    if (patch && patch.accent !== undefined)  write('sb-accent', normAccent(patch.accent));
    if (patch && patch.density !== undefined) write('sb-density', String(normDensity(patch.density)));
    if (patch && patch.font !== undefined)    write('sb-font', normFont(patch.font));
    var next = get();
    apply(next);
    return next;
  }

  // Rimuove le preferenze: si torna a seguire i token statici, cioè densità 7,
  // accento viola, tipografia mista. Non è `set(DEFAULTS)`: quello *scriverebbe*
  // i default, e da quel momento non si distinguerebbe più «non ho mai scelto»
  // da «ho scelto proprio questi».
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
    // Nessuna scelta salvata: si segue il sistema operativo. matchMedia manca
    // solo su browser che questa dashboard non ha mai supportato, ma il
    // controllo costa una riga e il ripiego è il tema storico.
    theme = window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches
      ? 'light' : 'dark';
  }
  document.documentElement.dataset.theme = theme;

  // La barra di stato del browser su mobile legge <meta name="theme-color">, che
  // era cablato su #0b0b1c — un colore che dal 30/07 non esiste più in nessuno
  // dei due temi. Lasciarlo significa una barra scura sopra un'interfaccia
  // chiara, che su iOS è la cosa più visibile di tutto il tema.
  // Two <meta theme-color> in index.html follow the system; an explicit choice
  // (stored) overwrites both, or the bar would contradict the page.
  if (stored === 'light' || stored === 'dark') {
    var metas = document.querySelectorAll('meta[name="theme-color"]');
    for (var i = 0; i < metas.length; i++)
      metas[i].setAttribute('content', theme === 'light' ? '#F7F7F5' : '#0C0D0F');
  }

  // ── il resto dell'aspetto, prima del paint ────────────────────────────────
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
