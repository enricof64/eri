// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the search page. Pure builders. One search over all mail (the server does the work and says how
 * long it took), operators written by the filter chips, results by conversation with the terms highlighted, saved searches,
 * and the «Ask your mail» slot (a later release: the mail is not in the Brain's index yet).
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { dateLabel, senderLabel } from '../mail/model.js';
import { OPERATORS, operatorValues, parse, highlightTerms } from './query.js';
import { chipHtml } from './list.js';
import { skeletonHtml, messageHtml } from './states.js';
import { cleanText } from '../mail/safe-text.js';

const MASK = '••••••';

/** `text` with every term wrapped in <mark>, case-insensitive, escaped first (mail text never becomes markup). */
export function highlightHtml(text, terms) {
  const s = String(text || '');
  const ts = (terms || []).filter(Boolean);
  if (!ts.length) return escHtml(s);
  const rx = new RegExp(ts.map(t => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'), 'gi');
  let out = '', last = 0;
  for (const m of s.matchAll(rx)) { out += escHtml(s.slice(last, m.index)) + `<mark>${escHtml(m[0])}</mark>`; last = m.index + m[0].length; }
  return out + escHtml(s.slice(last));
}

export function resultRowHtml(h, r, ctx) {
  const from = ctx.hidden ? MASK : (senderLabel(r) || h.t('mail.app.no_sender'));
  const subject = ctx.hidden ? MASK : highlightHtml(cleanText(r.subject) || h.t('mail.app.no_subject'), ctx.terms);
  const snippetHtml = ctx.hidden ? '' : highlightHtml(r.snippet || '', ctx.terms);
  const fromHtml = ctx.hidden ? escHtml(from) : highlightHtml(from, ctx.terms);
  const chipAccHtml = chipHtml(h, ctx.account);
  return `<li class="ma-result${r.unread ? ' ma-unread' : ''}" data-key="${escHtml(r.key)}">${chipAccHtml}` +
    `<button type="button" class="ma-row-main ma-result-main" data-open><span class="ma-from">${fromHtml}${r.count > 1 ? ` <i class="ma-n">${Number(r.count)}</i>` : ''}</span>` +
    `<span class="ma-subject">${ctx.hidden ? escHtml(subject) : subject}</span><span class="ma-snippet">${snippetHtml}</span>` +
    `<span class="ma-meta">${r.has_att ? `<span class="ma-clip" title="${escHtml(h.t('mail.app.has_attachment'))}">${icon('attach_file')}</span>` : ''}<time datetime="${escHtml(r.date)}">${escHtml(dateLabel(r.date, ctx.now, ctx.lang))}</time></span></button></li>`;
}

function chipFilterHtml(h, key, label, active, extra = '') {
  const extraHtml = extra;
  return `<button type="button" class="ma-pill ma-fchip" data-op="${escHtml(key)}"${extraHtml} aria-pressed="${String(!!active)}">${escHtml(label)}</button>`;
}

/** The chips that WRITE operators (from, to, account, date, attachment, label, unread, starred) and show what is set. */
export function filterChipsHtml(h, text, accounts, scope = '') {
  const p = parse(text);
  const has = (k, v) => p.ops.some(o => o.key === k && (v === undefined || o.value === v));
  const val = k => (p.ops.find(o => o.key === k) || {}).value || '';
  const dateForm = (k) => `<label class="ma-fdate"><span>${escHtml(h.t(`mail.app.search.${k}`))}</span><input type="date" data-op-date="${escHtml(k)}" value="${escHtml(val(k))}"></label>`;
  const accHtml = accounts.filter(a => a.owner_kind !== 'agent').map(a => chipFilterHtml(h, 'in-account', a.label, scope === a.id, ` data-value="${escHtml(a.id)}"`)).join('');
  const textInputsHtml = ['from', 'to', 'label'].map(k => `<label class="ma-ftext"><span>${escHtml(h.t(k === 'label' ? 'mail.app.search.f_label' : `mail.app.search.${k}`))}</span><input type="text" data-op-text="${escHtml(k)}" value="${escHtml(val(k))}" autocomplete="off" spellcheck="false"></label>`).join('');
  const dateInputsHtml = dateForm('after') + dateForm('before');
  const flagsHtml = chipFilterHtml(h, 'has', h.t('mail.app.search.has_attachment'), has('has', 'attachment'), ' data-value="attachment"') +
    chipFilterHtml(h, 'is', h.t('mail.app.act.unread'), has('is', 'unread'), ' data-value="unread"') + chipFilterHtml(h, 'is', h.t('mail.app.search.starred'), has('is', 'starred'), ' data-value="starred"');
  return `<div class="ma-filters" role="group" aria-label="${escHtml(h.t('mail.app.search.filters'))}">${textInputsHtml}${dateInputsHtml}<div class="ma-fchips">${flagsHtml}${accHtml}</div></div>`;
}

export function operatorHintsHtml(h) {
  const rowsHtml = OPERATORS.map(o => `<li><button type="button" class="ma-op" data-insert="${escHtml(o)}:"><code>${escHtml(o)}:</code><span>${escHtml(h.t(`mail.app.search.op.${o}`))}</span>${operatorValues(o).length ? `<small>${escHtml(operatorValues(o).join(' · '))}</small>` : ''}</button></li>`).join('');
  return `<details class="ma-ophelp"><summary>${escHtml(h.t('mail.app.search.operators'))}</summary><ul>${rowsHtml}</ul><p class="ma-muted">${escHtml(h.t('mail.app.search.operators_note'))}</p></details>`;
}

export function savedHtml(h, list, { canSave, hasText, hidden }) {
  const itemsHtml = list.map(s => `<li><button type="button" class="ma-pill" data-saved-run="${escHtml(s.id)}">${icon('search')}<span>${escHtml(hidden ? MASK : s.name)}</span></button><button type="button" class="ma-icon-btn" data-saved-del="${escHtml(s.id)}" aria-label="${escHtml(h.t('mail.app.search.saved_delete'))}" title="${escHtml(h.t('mail.app.search.saved_delete'))}">${icon('close')}</button></li>`).join('');
  const saveHtml = `<button type="button" class="ma-btn" data-saved-save${canSave && hasText ? '' : ' aria-disabled="true"'}>${icon('add')}<span>${escHtml(h.t('mail.app.search.save'))}</span></button>`;
  const noteHtml = canSave ? '' : `<p class="ma-muted">${escHtml(h.t('mail.app.search.saved_off'))}</p>`;
  const bodyHtml = itemsHtml ? `<ul class="ma-saved">${itemsHtml}</ul>` : (canSave ? `<p class="ma-muted">${escHtml(h.t('mail.app.search.saved_none'))}</p>` : '');
  return `<section class="ma-savedbox" aria-label="${escHtml(h.t('mail.app.search.saved'))}"><h3>${escHtml(h.t('mail.app.search.saved'))}</h3>${bodyHtml}${saveHtml}${noteHtml}</section>`;
}

export function askSlotHtml(h) {
  return `<section class="ma-ask"><h3>${icon('auto_awesome')}<span>${escHtml(h.t('mail.app.search.ask_title'))}</span></h3><p class="ma-muted">${escHtml(h.t('mail.app.search.ask_body'))}</p></section>`;
}

/** The page. `state`: { text, rows, loading, error, ms, scope, saved, caps, accounts, hidden, lang, now, errors }. */
export function searchPageHtml(h, st) {
  const p = parse(st.text);
  const terms = highlightTerms(p);
  const inputHtml = `<form class="ma-searchform" role="search" data-search-page><label class="ma-sr" for="ma-sq">${escHtml(h.t('mail.app.search.label'))}</label>` +
    `<input id="ma-sq" type="search" value="${escHtml(st.text)}" autocomplete="off" spellcheck="false" placeholder="${escHtml(h.t('mail.app.search.placeholder'))}">` +
    `<button type="submit" class="ma-btn ma-primary">${icon('search')}<span>${escHtml(h.t('mail.app.search.go'))}</span></button></form>`;
  const errsHtml = st.errors && st.errors.length ? `<p class="ma-note" role="status">${escHtml(h.t('mail.app.search.bad_operator', { op: `${st.errors[0].key}:${st.errors[0].value}` }))}</p>` : '';
  let resultsHtml;
  if (st.error) resultsHtml = messageHtml(h, { kind: 'error', title: h.t('mail.app.err.generic.title'), body: h.t('mail.app.err.generic.body'), action: { act: 'retry-search', label: h.t('mail.app.retry') } });
  else if (st.loading) resultsHtml = skeletonHtml(h, 5);
  else if (!st.searched) resultsHtml = `<p class="ma-muted ma-pad">${escHtml(h.t('mail.app.search.start'))}</p>`;
  else if (!st.rows.length) resultsHtml = messageHtml(h, { kind: 'empty', title: h.t('mail.app.search.none_title'), body: h.t('mail.app.search.none_body') });
  else {
    const acc = id => st.accounts.find(a => a.id === id);
    const resRowsHtml = st.rows.map(r => resultRowHtml(h, r, { account: acc(r.mailbox), terms, hidden: st.hidden, lang: st.lang, now: st.now })).join('');
    const msHtml = st.ms !== null && st.ms !== undefined ? ` · ${escHtml(h.t('mail.app.search.ms', { ms: Number(st.ms) }))}` : '';
    resultsHtml = `<p class="ma-resultcount" role="status">${escHtml(h.t('mail.app.search.count', { n: st.rows.length }))}${msHtml}</p><ul class="ma-results">${resRowsHtml}</ul>`;
  }
  const moreHtml = st.more ? `<button type="button" class="ma-btn ma-more" data-act="search-more">${escHtml(h.t('mail.app.more'))}</button>` : '';
  const filtersHtml = filterChipsHtml(h, st.text, st.accounts, st.scope);
  const hintsHtml = operatorHintsHtml(h);
  const savedBlockHtml = savedHtml(h, st.saved, { canSave: st.caps.savedSearches, hasText: !!st.text.trim(), hidden: st.hidden });
  const askHtml = askSlotHtml(h);
  return `<div class="ma-searchpage"><div class="ma-search-main">${inputHtml}${errsHtml}${filtersHtml}${hintsHtml}${resultsHtml}${moreHtml}</div>` +
    `<aside class="ma-search-side">${savedBlockHtml}${askHtml}</aside></div>`;
}
