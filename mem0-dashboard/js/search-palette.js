/**
 * Ricerca universale ⌘K — overlay modale richiamabile da qualsiasi tab.
 * Interroga POST /v1/ask (retrieval unificato: memorie, journal, coding
 * sessions, documenti RAG, knowledge SiYuan, task, CRM, finance, graph) e
 * mostra i risultati raggruppati per tipo con click-through al tab pertinente.
 * Esporta openSearchPalette() — stesso pattern di voice-chat.js/openVoiceChat().
 *
 * PERCHÉ È RIFATTA ASSIEME A `tabs/cerca.js` (UI refactor plan §3.3)
 * -------------------------------------------------------------------------
 * La palette *è* la ricerca: stesso endpoint, stesso vocabolario di layer, stessa
 * funzione per chi la usa. Era anche l'ultimo file della shell interamente in
 * italiano cablato, con gli stili in un `<style>` iniettato e i colori scritti a
 * mano. Le due cose si toccavano nelle stesse righe, e §3.3 chiede un passaggio
 * unico proprio per non riscrivere due volte gli stessi template con la
 * disciplina di escaping da ri-verificare a mano.
 *
 * Tre cose sono cambiate, e nessuna delle tre è «pulizia»:
 *   1. i letterali passano da `t()`, chiavi `app.palette.*` — la palette è chrome
 *      della shell, non una sezione, quindi non sta sotto `tab.*`;
 *   2. il `<style>` iniettato è diventato un blocco di `css/components.css`. Le
 *      regole in un `<style>` costruito da JS funzionano, ma un `:hover` o un
 *      `:focus-visible` scritti lì restano invisibili a chi legge il CSS e non
 *      sopravvivono a un cambio di tema. Ora sono regole vere, ed è così che la
 *      palette ha finalmente un fuoco da tastiera visibile;
 *   3. niente più `var(--text-dim, #64748b)`: quei ripieghi risalgono a prima di
 *      `css/tokens.css`, i token esistono tutti, e un fallback cablato è un
 *      colore che il tema chiaro non raggiunge — cioè esattamente il difetto che
 *      §1.4 conta.
 */
import { lookingAtNow, spaceHeader } from './space-state.js';
import { state, showTab, personUser } from './app.js';
import { escHtml, icon } from './ui.js';
import { t, d } from './i18n.js';

let overlay = null;

// mappa layer /v1/ask → icona + tab di destinazione. L'ETICHETTA non sta qui: è
// la stessa di `tabs/cerca.js` e vive in `layer.*` nei cataloghi, così un layer
// non finisce per chiamarsi in due modi diversi a due schermate di distanza —
// che è esattamente com'era («Memoria» qui, «Memory»/«Memorie» là).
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

// Ripiego sul valore grezzo: un layer nuovo lato server compare col suo
// identificatore invece di sparire dalla palette.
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
  let flat = [];                     // righe navigabili con tastiera
  let active = -1;

  const close = () => { overlay?.remove(); overlay = null; document.removeEventListener('keydown', onKey); };

  overlay.addEventListener('click', e => { if (e.target === overlay) close(); });

  function setActive(i) {
    const rows = results.querySelectorAll('.sp-row');
    rows.forEach(r => { r.classList.remove('sp-active'); r.setAttribute('aria-selected', 'false'); });
    if (i < 0 || i >= rows.length) { active = -1; results.removeAttribute('aria-activedescendant'); return; }
    active = i;
    rows[i].classList.add('sp-active');
    // `aria-selected` + `aria-activedescendant` sul listbox. La navigazione con
    // le frecce non muove il fuoco — resta nell'input, altrimenti si smetterebbe
    // di poter scrivere — e senza questi due attributi uno screen reader non ha
    // alcun modo di sapere quale riga sia quella corrente: la classe `.sp-active`
    // è informazione solo per chi vede.
    rows[i].setAttribute('aria-selected', 'true');
    results.setAttribute('aria-activedescendant', rows[i].id);
    rows[i].scrollIntoView({ block: 'nearest' });
  }

  function go(item) {
    close();
    if (item?.tab) showTab(item.tab);
  }

  /** Un solo posto da cui escono i messaggi di stato del pannello: tutti
   *  azzerano anche la navigazione da tastiera, e prima era da ricordarselo a
   *  mano in cinque punti (uno se n'era già dimenticato l'`aria`).
   *
   *  Prende il TESTO già tradotto e non la chiave: `t()` va scritto sul posto,
   *  o `scripts/i18n-lint.mjs` non riesce a vedere che quelle chiavi sono usate
   *  e le segnala come morte — cioè si perde il controllo che serve a impedire
   *  che una chiave sparisca dai cataloghi mentre il codice la chiede ancora. */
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
    if (my !== seq) return;   // una query più recente ha già risposto

    const hits = data.results || [];
    if (!hits.length) return say(t('app.palette.no_results'));

    // raggruppa per layer preservando l'ordine di rilevanza dei gruppi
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
        // L'`id` serve a `aria-activedescendant`: senza un id la riga attiva non
        // è indirizzabile e l'attributo non si può scrivere.
        // La data passa da `d()` e non più grezza: l'API manda '2026-07-11', che
        // in una interfaccia inglese non si legge come una data locale, e la
        // lingua attiva è già decisa una volta per tutte in i18n.js.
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
    // Stessa ragione documentata per esteso in tabs/cerca.js:unmark(): il
    // `ts_headline` di Postgres consegna i passaggi con l'evidenziazione già
    // dentro il testo, e senza questo passaggio la palette mostrava
    // «Contain<mark>e</mark>r IP Rol<mark>e</mark>» su ogni riga `knowledge`. Si
    // de-scappano due sequenze fisse su una stringa in cui ogni carattere
    // pericoloso è già entità.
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
