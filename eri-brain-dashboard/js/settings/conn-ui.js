// SPDX-License-Identifier: MPL-2.0
/**
 * Presentation of the Connections page: logo tile, status chip, connection card
 * (summary + «Manage» dialog), the «Add connection» picker. Strings of markup
 * only; the behaviour is wired by `wireHub()` below and the old actions
 * (`data-action="save-service"`…) keep working untouched, because the card's
 * forms are the same forms, now living inside the card's own <dialog>.
 */
import { escHtml } from '../ui.js';
import { t } from '../i18n.js';
import { iconFor, iconSvg, monogram } from './conn-icons.js';
import { cardLines, STATUS } from './conn-model.js';

/** Logo tile. `kind` picks the vendored mark; without one, a monogram of `label`. */
export function tileHtml(kind, label, size = '') {
  const ic = iconFor(kind);
  const cls = `conn-tile${size ? ` conn-tile--${size}` : ''}`;
  if (!ic) return `<span class="${escHtml(cls)} conn-tile--mono" aria-hidden="true">${escHtml(monogram(label))}</span>`;
  return `<span class="${escHtml(cls)}" style="--brand:${escHtml(ic.color)}" aria-hidden="true">` + iconSvg(ic.mark) + '</span>';
}

const CHIP = { [STATUS.CONNECTED]: 'ok', [STATUS.ATTENTION]: 'warn', [STATUS.OFF]: 'off' };

export function chipHtml(status) {
  return `<span class="conn-chip conn-chip--${CHIP[status] || 'off'}"><span class="conn-dot" aria-hidden="true"></span>${escHtml(t(`tab.sistema.hub.status.${status}`))}</span>`;
}

/**
 * «Updated when», the plain-language problem and the way to fix it, for one item of GET /v1/integrations.
 * `configure: false` on cards that already have their own «Manage» button. A link goes to the server's `web` address
 * (same page or another one); `retry` asks the page to look again.
 */
// same words as `fmtAgo` of core.js, kept here so this module stays free of the page's network imports
function ago(value) {
  const ms = Date.now() - new Date(value).getTime();
  if (Number.isNaN(ms)) return '';
  const s = ms / 1000;
  if (s < 0) return new Date(value).toLocaleString();
  if (s < 90) return t('tab.sistema.ago.now');
  if (s < 5400) return t('tab.sistema.ago.minutes', { count: Math.round(s / 60) });
  if (s < 172800) return t('tab.sistema.ago.hours', { count: Math.round(s / 3600) });
  return t('tab.sistema.ago.days', { count: Math.round(s / 86400) });
}

export function integrationLinesHtml(it, { configure = true, error = true } = {}) {
  const l = cardLines(it, { t, ago, configure });
  if (!error) l.error = '';
  if (!l.updated && !l.error && !l.actions.length) return '';
  const act = l.actions.map(a => a.id === 'retry'
    ? `<button type="button" class="btn btn-sm" data-conn-retry data-conn-action="retry">${escHtml(a.label)}</button>`
    : (a.web ? `<a class="btn btn-sm${a.id === 'reconnect' ? ' btn-primary' : ''}" href="${escHtml(a.web)}" data-conn-action="${escHtml(a.id)}">${escHtml(a.label)}</a>` : '')).join('');
  return `<div class="conn-lines" data-conn-lines>
    ${l.updated ? `<p class="conn-updated">${escHtml(l.updated)}</p>` : ''}
    ${l.error ? `<p class="conn-error" role="status">${escHtml(l.error)}</p>` : ''}
    ${act ? `<div class="conn-fix">${act}</div>` : ''}</div>`;
}

/**
 * A connection card. `inner` is the (already built, already escaped) body of the
 * manage dialog; the card keeps the `.svc[data-svc]` hooks the save/test handlers
 * look for. `actions` = which overflow actions exist.
 */

export function connCardHtml({ key, label, summary, status, identity, inner: innerHtml, multi = false, testable = false,
  canDisconnect = false, category = '', extraHtml = '', integration = null }) {
  const nameHtml = escHtml(label);
  const logoHtml = tileHtml(key, label);
  const logoLgHtml = tileHtml(key, label, 'lg');
  const statusChipHtml = chipHtml(status);
  const linesHtml = integrationLinesHtml(integration, { configure: false });
  const primary = status === STATUS.OFF ? t('tab.sistema.hub.connect') : t('tab.sistema.hub.manage');
  const moreHtml = (testable || canDisconnect) ? `
      <details class="conn-more" data-conn-more>
        <summary class="conn-ibtn" aria-label="${escHtml(t('tab.sistema.hub.more', { name: label }))}"><span aria-hidden="true">⋯</span></summary>
        <div class="conn-menu" role="group" aria-label="${escHtml(t('tab.sistema.hub.more', { name: label }))}">
          ${testable ? `<button type="button" class="conn-mi" data-action="test-service" data-svc="${escHtml(key)}">${escHtml(t('tab.sistema.hub.test'))}</button>` : ''}
          ${canDisconnect ? `<button type="button" class="conn-mi conn-mi--bad" data-action="clear-service" data-svc="${escHtml(key)}" data-label="${nameHtml}">${escHtml(t('tab.sistema.hub.disconnect'))}</button>` : ''}
        </div>
      </details>` : '';
  const search = `${label} ${summary} ${category} ${identity}`;
  return `
    <article class="svc conn-card" data-svc="${escHtml(key)}" data-conn="${escHtml(key)}" data-status="${escHtml(status)}"
             data-search="${escHtml(search)}"${multi ? ' data-multi="1"' : ''}>
      <div class="conn-top">
        ${logoHtml}
        <div class="conn-id">
          <h4 class="conn-name">${nameHtml}</h4>
          ${statusChipHtml}
        </div>
      </div>
      <p class="conn-desc">${escHtml(summary)}</p>
      <p class="conn-ident${identity ? '' : ' conn-ident--none'}">${identity
        ? `<span class="conn-ident-k">${escHtml(t('tab.sistema.hub.account'))}</span> <span class="conn-ident-v">${escHtml(identity)}</span>`
        : escHtml(t('tab.sistema.hub.no_account'))}</p>
      ${extraHtml}${linesHtml}
      <div class="conn-actions">
        <button type="button" class="btn btn-sm ${status === STATUS.OFF ? 'btn-primary' : ''}" data-conn-open="${escHtml(key)}"
                aria-haspopup="dialog">${escHtml(primary)}</button>
        ${moreHtml}
      </div>
      <dialog class="conn-dialog" aria-labelledby="conn-h-${escHtml(key)}">
        <div class="conn-dhead">
          ${logoLgHtml}
          <div class="conn-id">
            <h3 id="conn-h-${escHtml(key)}" class="conn-dname">${nameHtml}</h3>
            ${statusChipHtml}
          </div>
          <button type="button" class="conn-ibtn conn-x" data-conn-close aria-label="${escHtml(t('tab.sistema.hub.close'))}"><span aria-hidden="true">×</span></button>
        </div>
        <div class="conn-dbody">${innerHtml}</div>
      </dialog>
    </article>`;
}

/** Group heading + grid. `items` are card strings. */
export function groupHtml(title, items) {
  const countHtml = String(items.length);
  const cardsHtml = items.join('');
  return `<section class="conn-group" data-conn-group>
    <h3 class="conn-gh">${escHtml(title)} <span class="conn-gc">${countHtml}</span></h3>
    <div class="conn-grid">${cardsHtml}</div>
  </section>`;
}

export function stateHtml(kind, message, retry = false) {
  return `<div class="conn-state conn-state--${escHtml(kind)}" role="${kind === 'error' ? 'alert' : 'status'}">
    <p>${escHtml(message)}</p>
    ${retry ? `<button type="button" class="btn btn-sm" data-conn-retry>${escHtml(t('tab.sistema.hub.retry'))}</button>` : ''}
  </div>`;
}

/** Toolbar: search + «Add connection». */
export function toolbarHtml() {
  return `<div class="conn-toolbar">
    <div class="conn-search">
      <label class="conn-sr" for="conn-q">${escHtml(t('tab.sistema.hub.search'))}</label>
      <input id="conn-q" class="search-input" type="search" data-conn-q autocomplete="off"
             placeholder="${escHtml(t('tab.sistema.hub.search_ph'))}">
    </div>
    <button type="button" class="btn btn-primary" data-conn-add aria-haspopup="dialog">＋ ${escHtml(t('tab.sistema.hub.add'))}</button>
  </div>
  <div data-conn-nomatch hidden></div>`;
}

/**
 * The «Add connection» dialog: a grid of logos. `entries` = [{kind, label, hint, status}],
 * `kind` is what the click carries; the page decides what it opens.
 */
export function addDialogHtml(entries) {
  const tilesHtml = entries.map(e => {
    const logoHtml = tileHtml(e.logo || e.kind, e.label, 'lg');
    return `
      <li data-conn-pick-li data-search="${escHtml(`${e.label} ${e.hint || ''}`)}">
        <button type="button" class="conn-pick" data-conn-pick="${escHtml(e.kind)}">
          ${logoHtml}
          <span class="conn-pick-n">${escHtml(e.label)}</span>
          ${e.status === STATUS.CONNECTED ? `<span class="conn-pick-s">${escHtml(t('tab.sistema.hub.status.connected'))}</span>` : ''}
        </button>
      </li>`;
  }).join('');
  return `<dialog class="conn-dialog conn-dialog--add" data-conn-add-dialog aria-labelledby="conn-add-h">
    <div class="conn-dhead">
      <div class="conn-id"><h3 id="conn-add-h" class="conn-dname">${escHtml(t('tab.sistema.hub.add_title'))}</h3>
        <p class="conn-desc">${escHtml(t('tab.sistema.hub.add_intro'))}</p></div>
      <button type="button" class="conn-ibtn conn-x" data-conn-close aria-label="${escHtml(t('tab.sistema.hub.close'))}"><span aria-hidden="true">×</span></button>
    </div>
    <div class="conn-dbody">
      <input class="search-input" type="search" data-conn-pick-q autocomplete="off"
             aria-label="${escHtml(t('tab.sistema.hub.search'))}" placeholder="${escHtml(t('tab.sistema.hub.search_ph'))}">
      <ul class="conn-picks" role="list">${tilesHtml}</ul>
      <p class="conn-note">${escHtml(t('tab.sistema.hub.trademark'))}</p>
    </div>
  </dialog>`;
}

// Opening and closing a connection's dialog works wherever a card is drawn (Collegamenti, Servizi,
// Modelli, Gestisci): one delegated listener on the document, registered once.
let dialogsWired = false;
const openDlg = d => { if (d && !d.open) { if (typeof d.showModal === 'function') d.showModal(); else d.setAttribute('open', ''); } };
const closeDlg = d => { if (d && d.open) { if (typeof d.close === 'function') d.close(); else d.removeAttribute('open'); } };
export { openDlg, closeDlg };
export function wireDialogs() {
  if (dialogsWired || typeof document === 'undefined') return;
  dialogsWired = true;
  document.addEventListener('click', e => {
    const el = e.target;
    if (el.tagName === 'DIALOG' && el.classList.contains('conn-dialog')) { closeDlg(el); return; }   // backdrop
    const b = el.closest && el.closest('[data-conn-open], [data-conn-close]');
    if (!b) return;
    if (b.dataset.connOpen !== undefined) openDlg(b.closest('.conn-card')?.querySelector('dialog.conn-dialog'));
    else closeDlg(b.closest('dialog'));
  });
}

// after the declarations above (a call higher up would hit the `let` before it is initialised)
wireDialogs();
