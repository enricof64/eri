import { d as fmt, lang } from './i18n.js';
export { icon } from './icons.js';
export { orb, setEriMode, eriMode } from './orb-ui.js';

export function escHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

export function toast(msg) {
  let el = document.getElementById('toast');
  el.textContent = msg; el.classList.add('show');
  clearTimeout(el._t); el._t = setTimeout(() => el.classList.remove('show'), 3000);
}

export function modal(html) {
  const bk = document.createElement('div');
  bk.className = 'modal-backdrop';
  bk.innerHTML = `<div class="modal" role="dialog" aria-modal="true">${html}</div>`;
  bk.addEventListener('click', e => { if (e.target === bk) bk.remove(); });
  document.body.appendChild(bk);
  return bk;
}

export function openSheet(id) { document.getElementById(id).classList.add('open');
  document.getElementById('sheet-backdrop').hidden = false; }
export function closeSheets() {
  document.querySelectorAll('.sheet.open').forEach(s => s.classList.remove('open'));
  document.getElementById('sheet-backdrop').hidden = true; }

// Formato secondo la lingua attiva, non più 'it-IT' fisso: l'ordine dei campi e
// il separatore sono parte della localizzazione tanto quanto le etichette.
export function fmtDate(d) {
  return fmt(d, { dateStyle: 'short', timeStyle: 'short' });
}
/**
 * «12 min fa» — distanza nel tempo da un istante ISO, nella lingua attiva.
 *
 * Sta qui e non in una scheda perché serve in due punti che non possono
 * importarsi a vicenda: la pill di stato in topbar (js/app.js) e le righe di
 * ingest recente (js/tabs/oggi.js). app.js non può importare una scheda — le
 * schede importano app.js, e il ciclo è l'incidente della pagina bianca
 * documentato in app.js — quindi l'unico posto comune è questo modulo foglia.
 *
 * Intl.RelativeTimeFormat e NON chiavi di traduzione: le unità ("min", "h",
 * "gg") e la loro posizione rispetto al numero sono dati CLDR, già corretti in
 * ogni lingua. Scriverle in en.json/it.json significherebbe mantenere a mano
 * qualcosa che la piattaforma sa fare meglio, e sbagliarlo alla terza lingua.
 *
 * `numeric: 'auto'` dà «poco fa» invece di «0 minuti fa» sotto il minuto, che è
 * esattamente il caso più frequente subito dopo un ingest.
 */
export function agoText(value) {
  if (value === null || value === undefined || value === '') return '';
  const ms = Date.now() - new Date(value).getTime();
  if (!Number.isFinite(ms)) return '';
  const rtf = new Intl.RelativeTimeFormat(lang, { numeric: 'auto', style: 'short' });
  // Soglie in salita: si sceglie l'unità più grande che dà un numero ≥ 1, così
  // «90 minuti» diventa «1 h» e non resta un numero da convertire a mente.
  // Il segno è negativo perché è sempre passato: un `at` nel futuro (orologi
  // fuori sincrono fra container e browser) cade su Math.max e legge «adesso».
  const sec = Math.max(0, Math.round(ms / 1000));
  if (sec < 60) return rtf.format(-sec, 'second');
  const min = Math.round(sec / 60);
  if (min < 60) return rtf.format(-min, 'minute');
  const hour = Math.round(min / 60);
  if (hour < 24) return rtf.format(-hour, 'hour');
  return rtf.format(-Math.round(hour / 24), 'day');
}

export function spinner() { return '<div class="empty"><div class="spinner" style="margin:0 auto"></div></div>'; }
export function empty(msg) { return `<div class="empty">${escHtml(msg)}</div>`; }

/**
 * Tiny Markdown → HTML converter (ported from v1 mdToHtml).
 * Handles headers, bold/italic, code, lists, tables, blockquotes.
 * Also strips SiYuan kramdown IAL attribute blocks like {: id="..." updated="..."}.
 */
export function mdToHtml(md) {
  md = md.replace(/\{:[^}]*\}/g, '').replace(/​/g, '');
  const lines = md.split('\n');
  let html = '', inCode = false, inUl = false, inOl = false, inTable = false, para = [];
  const inline = s => escHtml(s)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
    .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,;:!?]|$)/g, '$1<i>$2</i>')
    .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a class="kdoc-link" href="$2" target="_blank" rel="noopener">$1</a>');
  const flushPara = () => { if (para.length) { html += `<p>${para.map(inline).join('<br>')}</p>`; para = []; } };
  const closeLists = () => { if (inUl) { html += '</ul>'; inUl = false; } if (inOl) { html += '</ol>'; inOl = false; } };
  const closeTable = () => { if (inTable) { html += '</table>'; inTable = false; } };
  for (const raw of lines) {
    const line = raw.replace(/\s+$/, '');
    if (line.trim().startsWith('```')) {
      flushPara(); closeLists(); closeTable();
      html += inCode ? '</code></pre>' : '<pre><code>';
      inCode = !inCode; continue;
    }
    if (inCode) { html += escHtml(raw) + '\n'; continue; }
    const t = line.trim();
    if (!t) { flushPara(); closeLists(); closeTable(); continue; }
    let m;
    if ((m = t.match(/^(#{1,4})\s+(.*)/))) { flushPara(); closeLists(); closeTable(); html += `<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`; continue; }
    if (/^(-{3,}|\*{3,})$/.test(t)) { flushPara(); closeLists(); closeTable(); html += '<hr style="border-color:var(--border)">'; continue; }
    if (t.startsWith('|')) {
      flushPara(); closeLists();
      if (/^\|[\s\-|:]+\|$/.test(t)) continue;
      const cells = t.replace(/^\||\|$/g, '').split('|').map(c => c.trim());
      if (!inTable) { html += '<table><tr>' + cells.map(c => `<th>${inline(c)}</th>`).join('') + '</tr>'; inTable = true; }
      else html += '<tr>' + cells.map(c => `<td>${inline(c)}</td>`).join('') + '</tr>';
      continue;
    }
    closeTable();
    if ((m = t.match(/^>\s?(.*)/))) { flushPara(); closeLists(); html += `<blockquote>${inline(m[1])}</blockquote>`; continue; }
    if ((m = t.match(/^[-*]\s+(.*)/))) { flushPara(); if (inOl) { html += '</ol>'; inOl = false; } if (!inUl) { html += '<ul>'; inUl = true; } html += `<li>${inline(m[1])}</li>`; continue; }
    if ((m = t.match(/^\d+[.)]\s+(.*)/))) { flushPara(); if (inUl) { html += '</ul>'; inUl = false; } if (!inOl) { html += '<ol>'; inOl = true; } html += `<li>${inline(m[1])}</li>`; continue; }
    para.push(t);
  }
  flushPara(); closeLists(); closeTable();
  if (inCode) html += '</code></pre>';
  return html;
}
