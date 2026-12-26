// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the Explain panel: WHY did ERI label this message or propose this rule. Pure builder, no DOM, no network.
 * The server sends evidence it can name (signals, the fixed rule that decided, the figures found with the line of the person's own text)
 * and, only when its checks passed, one sentence with quotations. Everything is shown with `textContent`-safe escaping; in «hide» mode
 * every quotation and figure is masked. Nothing here can act on a message.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';

const MASK = '••••••';
const KNOWN_WARN = ['model_not_local', 'ai_off', 'model_unavailable', 'no_citation', 'quote_not_in_message', 'relationship_not_wired'];
const KNOWN_FACTOR = ['auth_fail', 'reply_mismatch', 'lure', 'bulk', 'known', 'steering', 'min_count', 'all_bulk', 'never_answered', 'not_contact'];
const KNOWN_RULE = ['phish_auth_lure', 'phish_reply_lure', 'clamp_steering', 'clamp_bulk', 'clamp_known'];

/** A server warning as a sentence: `unverified:<token>` carries the figure the model made up. */
export function warningText(h, w) {
  const s = String(w || '');
  if (s.startsWith('unverified:')) return h.t('mail.app.explain.warn.unverified', { token: s.slice(11, 41) });
  return KNOWN_WARN.includes(s) ? h.t(`mail.app.explain.warn.${s}`) : '';
}

const BULK_KEY = { newsletter: 'newsletter', promotions: 'promo', updates: 'notification' };
export function verdictLabel(h, label) {
  if (['needs_reply', 'important', 'phishing_suspected'].includes(label)) return h.t(`mail.app.agents.label.${label}`);
  if (BULK_KEY[label]) return h.t(`mail.app.triage.${BULK_KEY[label]}`);
  return label === 'fyi' ? 'FYI' : String(label || '').slice(0, 30);
}

function factorLine(h, f) {
  if (!f || !KNOWN_FACTOR.includes(f.code)) return '';
  return h.t(`mail.app.explain.factor.${f.code}`, { n: Number(f.n) || 0 });
}

/** `ex` is the state: `{ loading }`, `{ error }` or `{ data }` (the server's answer). `ctx.hidden` masks the person's own text. */
export function explainHtml(h, ex, ctx = {}) {
  const headHtml = `<header class="ma-ex-head"><h3>${icon('help')}<span>${escHtml(h.t('mail.app.explain.title'))}</span></h3><button type="button" class="ma-icon-btn" data-ex="close" aria-label="${escHtml(h.t('mail.app.explain.close'))}">${icon('close')}</button></header>`;
  const wrap = bodyHtml => `<aside class="ma-explain" role="region" aria-live="polite" aria-label="${escHtml(h.t('mail.app.explain.title'))}">${headHtml}${bodyHtml}</aside>`;
  if (!ex || ex.loading) return wrap(`<p class="ma-muted" role="status">${escHtml(h.t('mail.app.explain.loading'))}</p>`);
  if (ex.error || !ex.data) return wrap(`<p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(h.t('mail.app.explain.error'))}</span></p>`);
  const d = ex.data;
  const mask = s => (ctx.hidden ? MASK : String(s));
  const parts = [];
  if (d.kind === 'message') {
    if (d.verdict) {
      const pct = Math.round(Math.max(0, Math.min(1, Number(d.verdict.confidence) || 0)) * 100);
      parts.push(`<p><b>${escHtml(h.t('mail.app.explain.verdict', { label: verdictLabel(h, d.verdict.label), pct }))}</b> ` +
        escHtml(d.verdict.layer === 1 ? h.t('mail.app.explain.by_headers') : h.t('mail.app.explain.by_model', { reason: mask(d.verdict.reason || '') })) + '</p>');
    } else parts.push(`<p>${escHtml(h.t('mail.app.explain.no_verdict'))}</p>`);
  } else {
    parts.push(`<p><b>${escHtml(h.t('mail.app.agents.scr.line', { n: Number(d.count) || 0, label: verdictLabel(h, d.label) }))}</b></p>`);
  }
  const lines = (d.factors || []).map(f => factorLine(h, f)).filter(Boolean);
  parts.push(`<h4>${escHtml(h.t('mail.app.explain.factors'))}</h4>` + (lines.length ? `<ul class="ma-ex-list">${lines.map(l => `<li>${escHtml(l)}</li>`).join('')}</ul>` : `<p class="ma-muted">${escHtml(h.t('mail.app.explain.none'))}</p>`));
  if (d.rule && KNOWN_RULE.includes(d.rule)) parts.push(`<h4>${escHtml(h.t('mail.app.explain.rule.title'))}</h4><p>${escHtml(h.t(`mail.app.explain.rule.${d.rule}`))}</p>`);
  if (d.kind === 'screen' && (d.evidence || []).length) parts.push(`<p class="ma-muted">${escHtml(h.t('mail.app.explain.evidence', { n: d.evidence.length }))}</p>`);
  if ((d.facts || []).length) {
    const kinds = ['time', 'date', 'amount', 'number', 'address'];
    parts.push(`<h4>${escHtml(h.t('mail.app.explain.facts'))}</h4><ul class="ma-ex-list">` + d.facts.map(f => `<li><span class="ma-tag">${escHtml(h.t(`mail.app.explain.fact.${kinds.includes(f.kind) ? f.kind : 'number'}`))}</span> <b>${escHtml(mask(f.value))}</b><blockquote>${escHtml(mask(f.quote))}</blockquote></li>`).join('') + '</ul>');
  }
  if (d.kind === 'message') {
    if (d.summary) {
      parts.push(`<h4>${escHtml(h.t('mail.app.explain.summary'))}</h4><p>${escHtml(mask(d.summary))}</p>`);
      if ((d.citations || []).length) parts.push(`<h4>${escHtml(h.t('mail.app.explain.citations'))}</h4>` + d.citations.map(q => `<blockquote>${escHtml(mask(q))}</blockquote>`).join(''));
    } else if (!(d.warnings || []).includes('model_not_local') && !(d.warnings || []).includes('ai_off')) parts.push(`<p class="ma-muted">${escHtml(h.t('mail.app.explain.no_summary'))}</p>`);
  }
  const warns = (d.warnings || []).map(w => warningText(h, w)).filter(Boolean);
  if (warns.length) parts.push(`<ul class="ma-ex-warn">${warns.map(w => `<li>${icon('info')}<span>${escHtml(w)}</span></li>`).join('')}</ul>`);
  parts.push(`<p class="ma-muted">${escHtml(h.t('mail.app.explain.nothing'))}</p>`);
  return wrap(parts.join(''));
}
