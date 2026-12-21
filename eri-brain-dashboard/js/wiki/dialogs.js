// SPDX-License-Identifier: MPL-2.0
/**
 * Small modal dialogs for the wiki, on the native `<dialog>` element (focus trap, Esc, inert background, screen-reader
 * "dialog" role come from the browser). They replace `window.prompt/confirm`, which cannot be styled, translated,
 * offered a list, or read well by a screen reader. Every function resolves a value, or `null` when the person cancels.
 */
import { escHtml } from '../ui.js';

function open(html, onMount) {
  return new Promise((resolve) => {
    const dlg = document.createElement('dialog');
    dlg.className = 'nw-dialog';
    dlg.innerHTML = html;
    const prev = document.activeElement;
    let done = false;
    const finish = (v) => { if (done) return; done = true; try { dlg.close(); } catch { /* already closed */ } dlg.remove(); if (prev && prev.focus) prev.focus(); resolve(v); };
    dlg.addEventListener('cancel', (e) => { e.preventDefault(); finish(null); });
    dlg.addEventListener('click', (e) => { if (e.target === dlg) finish(null); });
    document.body.appendChild(dlg);
    onMount(dlg, finish);
    if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', '');
    const first = dlg.querySelector('[data-autofocus]') || dlg.querySelector('input,select,button');
    if (first) first.focus();
  });
}

/** One line of text. `value` is pre-filled and selected. Resolves the trimmed text, or null on cancel or when empty. */
export function askText({ title, label, value = '', ok, cancel, placeholder = '', maxLength = 200 }) {
  return open(`<form method="dialog" class="nw-dlg-form">
      <h2 class="nw-dlg-title">${escHtml(title)}</h2>
      <label class="nw-dlg-label">${escHtml(label || title)}<input class="nw-dlg-input" data-autofocus maxlength="${Number(maxLength)}" value="${escHtml(value)}" placeholder="${escHtml(placeholder)}" autocomplete="off"></label>
      <div class="nw-dlg-actions"><button type="button" class="btn" data-no>${escHtml(cancel)}</button><button class="btn btn--primary" value="ok">${escHtml(ok)}</button></div></form>`,
  (dlg, finish) => {
    const input = dlg.querySelector('input');
    dlg.querySelector('[data-no]').addEventListener('click', () => finish(null));
    dlg.querySelector('form').addEventListener('submit', (e) => { e.preventDefault(); const v = input.value.trim(); finish(v || null); });
    queueMicrotask(() => input.select());
  });
}

/** Yes/no. `danger` colours the confirm button. Resolves true or false. */
export function askConfirm({ title, message = '', ok, cancel, danger = false }) {
  return open(`<form method="dialog" class="nw-dlg-form" role="alertdialog">
      <h2 class="nw-dlg-title">${escHtml(title)}</h2>${message ? `<p class="nw-dlg-msg">${escHtml(message)}</p>` : ''}
      <div class="nw-dlg-actions"><button type="button" class="btn" data-no data-autofocus>${escHtml(cancel)}</button><button class="btn ${danger ? 'btn--danger' : 'btn--primary'}" value="ok">${escHtml(ok)}</button></div></form>`,
  (dlg, finish) => {
    dlg.querySelector('[data-no]').addEventListener('click', () => finish(false));
    dlg.querySelector('form').addEventListener('submit', (e) => { e.preventDefault(); finish(true); });
  }).then(v => v === true);
}

/**
 * Pick one of `items` (`{value, label, hint?, depth?}`) with a filter box: used for «move under…» and the template list.
 * Arrow keys move, Enter picks. Resolves the item's value, or null on cancel.
 */
export function askPick({ title, items, ok, cancel, filterLabel, empty }) {
  const rows = (list, at) => list.length
    ? list.map((it, i) => `<li><button type="button" role="option" class="nw-dlg-opt" aria-selected="${i === at}" data-i="${Number(i)}" style="padding-left:${Number(10 + (it.depth || 0) * 14)}px">${escHtml(it.label)}${it.hint ? `<span class="nw-dlg-hint">${escHtml(it.hint)}</span>` : ''}</button></li>`).join('')
    : `<li class="nw-dlg-empty">${escHtml(empty || '')}</li>`;
  return open(`<form method="dialog" class="nw-dlg-form">
      <h2 class="nw-dlg-title">${escHtml(title)}</h2>
      <label class="visually-hidden" for="nw-dlg-f">${escHtml(filterLabel || title)}</label>
      <input id="nw-dlg-f" class="nw-dlg-input" data-autofocus type="search" placeholder="${escHtml(filterLabel || '')}" autocomplete="off" role="combobox" aria-expanded="true" aria-controls="nw-dlg-list">
      <ul class="nw-dlg-list" id="nw-dlg-list" role="listbox"></ul>
      <div class="nw-dlg-actions"><button type="button" class="btn" data-no>${escHtml(cancel)}</button><button class="btn btn--primary" value="ok">${escHtml(ok)}</button></div></form>`,
  (dlg, finish) => {
    const input = dlg.querySelector('input'), ul = dlg.querySelector('ul');
    let list = items, at = 0;
    const draw = () => { ul.innerHTML = rows(list, at); const cur = ul.querySelector('[aria-selected="true"]'); if (cur && cur.scrollIntoView) cur.scrollIntoView({ block: 'nearest' }); };
    input.addEventListener('input', () => { const f = input.value.trim().toLowerCase(); list = f ? items.filter(it => it.label.toLowerCase().includes(f)) : items; at = 0; draw(); });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); if (list.length) at = (at + (e.key === 'ArrowDown' ? 1 : list.length - 1)) % list.length; draw(); }
    });
    ul.addEventListener('click', (e) => { const b = e.target.closest('[data-i]'); if (b) { at = Number(b.dataset.i); finish(list[at].value); } });
    dlg.querySelector('[data-no]').addEventListener('click', () => finish(null));
    dlg.querySelector('form').addEventListener('submit', (e) => { e.preventDefault(); finish(list.length ? list[at].value : null); });
    draw();
  });
}

/** Full-size picture view (the reader's image zoom): fits the screen, click or Esc closes, a button opens the original. */
export function showImage({ src, alt, close, original }) {
  return open(`<div class="nw-zoom" role="figure" aria-label="${escHtml(alt || '')}">
      <button type="button" class="btn nw-zoom-x" data-no aria-label="${escHtml(close)}">&times;</button>
      <img src="${escHtml(src)}" alt="${escHtml(alt || '')}">
      ${alt ? `<figcaption>${escHtml(alt)}</figcaption>` : ''}
      <a class="btn nw-zoom-open" href="${escHtml(src)}" target="_blank" rel="noopener">${escHtml(original)}</a></div>`,
  (dlg, finish) => {
    dlg.classList.add('nw-dialog-zoom');
    dlg.querySelector('[data-no]').addEventListener('click', () => finish(null));
    dlg.querySelector('img').addEventListener('click', () => finish(null));
  });
}

/**
 * The quick switcher: one filter box over a list. `local(q)` answers at once (`{value, label, hint?}` items); `remote(q)` (optional) answers
 * later with more, which are merged under the local ones. Arrows move, Enter opens, Esc closes. Resolves the value or null.
 */
export function askSwitch({ title, placeholder, local, remote, empty, searching, cancel }) {
  return open(`<form method="dialog" class="nw-dlg-form nw-switch">
      <h2 class="visually-hidden">${escHtml(title)}</h2>
      <input id="nw-sw-f" class="nw-dlg-input" data-autofocus type="search" placeholder="${escHtml(placeholder)}" aria-label="${escHtml(title)}" autocomplete="off" role="combobox" aria-expanded="true" aria-controls="nw-sw-list">
      <ul class="nw-dlg-list" id="nw-sw-list" role="listbox"></ul>
      <p class="nw-dlg-msg" id="nw-sw-note" role="status"></p>
      <div class="nw-dlg-actions"><button type="button" class="btn" data-no>${escHtml(cancel)}</button></div></form>`,
  (dlg, finish) => {
    const input = dlg.querySelector('input'), ul = dlg.querySelector('ul'), note = dlg.querySelector('#nw-sw-note');
    let list = [], at = 0, timer = 0, token = 0;
    const draw = () => {
      ul.innerHTML = list.length
        ? list.map((it, i) => `<li><button type="button" role="option" class="nw-dlg-opt" aria-selected="${i === at}" data-i="${Number(i)}">${escHtml(it.label)}${it.hint ? `<span class="nw-dlg-hint">${escHtml(it.hint)}</span>` : ''}</button></li>`).join('')
        : '';
      const cur = ul.querySelector('[aria-selected="true"]'); if (cur && cur.scrollIntoView) cur.scrollIntoView({ block: 'nearest' });
    };
    const run = () => {
      const q = input.value.trim();
      list = local(q); at = 0; note.textContent = list.length || !q ? '' : (remote ? searching : empty); draw();
      clearTimeout(timer); const mine = ++token;
      if (remote && q.length >= 2) {
        timer = setTimeout(async () => {
          let more = [];
          try { more = await remote(q); } catch { more = []; }
          if (mine !== token) return;
          const have = new Set(list.map(x => x.value));
          list = [...list, ...more.filter(x => !have.has(x.value))];
          note.textContent = list.length ? '' : empty; draw();
        }, 220);
      }
    };
    input.addEventListener('input', run);
    input.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); if (list.length) at = (at + (e.key === 'ArrowDown' ? 1 : list.length - 1)) % list.length; draw(); }
    });
    ul.addEventListener('click', (e) => { const b = e.target.closest('[data-i]'); if (b) finish(list[Number(b.dataset.i)].value); });
    dlg.querySelector('[data-no]').addEventListener('click', () => finish(null));
    dlg.querySelector('form').addEventListener('submit', (e) => { e.preventDefault(); finish(list.length ? list[at].value : null); });
    run();
  });
}
