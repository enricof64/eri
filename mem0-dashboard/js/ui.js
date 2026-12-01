// SPDX-License-Identifier: AGPL-3.0-only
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

/** A toast with one action (e.g. «Undo»): stays a little longer, and the button is clickable. */
export function toastAction(msg, label, onClick, ms = 8000) {
  const el = document.getElementById('toast');
  el.textContent = '';
  const span = document.createElement('span'); span.textContent = msg;
  const b = document.createElement('button'); b.type = 'button'; b.className = 'toast-action'; b.textContent = label;
  b.onclick = () => { el.classList.remove('show', 'toast--action'); clearTimeout(el._t); onClick(); };
  el.append(span, b);
  el.classList.add('show', 'toast--action');
  clearTimeout(el._t); el._t = setTimeout(() => el.classList.remove('show', 'toast--action'), ms);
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

// Format according to the active language, no longer a fixed 'it-IT': the order of the fields and
// the separator are part of the localization as much as the labels.
export function fmtDate(d) {
  return fmt(d, { dateStyle: 'short', timeStyle: 'short' });
}
/**
 * «12 min ago» — distance in time from an ISO instant, in the active language.
 *
 * It lives here and not in a tab because it is needed in two places that cannot
 * import each other: the status pill in the topbar (js/app.js) and the recent
 * ingest rows (js/tabs/oggi.js). app.js cannot import a tab — the tabs
 * import app.js, and the cycle is the blank-page incident documented in
 * app.js — so the only common place is this leaf module.
 *
 * Intl.RelativeTimeFormat and NOT translation keys: the units ("min", "h",
 * "d") and their position relative to the number are CLDR data, already correct in
 * every language. Writing them in en.json/it.json would mean maintaining by hand
 * something the platform does better, and getting it wrong in the third language.
 *
 * `numeric: 'auto'` gives «just now» instead of «0 minutes ago» under a minute, which is
 * exactly the most frequent case right after an ingest.
 */
export function agoText(value) {
  if (value === null || value === undefined || value === '') return '';
  const ms = Date.now() - new Date(value).getTime();
  if (!Number.isFinite(ms)) return '';
  const rtf = new Intl.RelativeTimeFormat(lang, { numeric: 'auto', style: 'short' });
  // Ascending thresholds: the largest unit that gives a number ≥ 1 is chosen, so
  // «90 minutes» becomes «1 h» and does not remain a number to convert in your head.
  // The sign is negative because it is always in the past: an `at` in the future (clocks
  // out of sync between container and browser) falls on Math.max and reads «now».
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
