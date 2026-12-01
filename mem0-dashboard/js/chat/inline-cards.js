// SPDX-License-Identifier: AGPL-3.0-only
/**
 * OpenUI cards INSIDE the chat messages (#354): a `ui` artifact is the answer
 * itself, so it is drawn in the message, not behind a chip. Pure helpers (no
 * DOM: unit-tested in node) and the two small DOM routines that keep a card's
 * frame alive while the chat re-renders around it. The frames themselves are
 * built by artifacts-panel.js (`mountInline`), exactly like the panel's:
 * the server's viewer page, `sandbox="allow-scripts"` only, no referrer,
 * created with the DOM API, dropped if the page navigates away.
 *
 * Every other artifact type keeps its chip («Apri» → the side panel).
 */
import { cleanRef } from './artifacts.js';

/** Height of a card in a message, in px: what it reports, within these. */
export const INLINE_MIN_H = 72;
export const INLINE_MAX_H = 900;
/** Before the card says how tall it is (skeleton). */
export const INLINE_START_H = 168;
/** No height from the card in this time: its plain text is shown instead. */
export const SIZE_TIMEOUT_MS = 10000;

/** A message's refs: `ui` cards drawn inline, every other type a chip. */
export function splitRefs(refs) {
  const list = (refs || []).map(cleanRef).filter(Boolean);
  return { inline: list.filter(r => r.type === 'ui'), chips: list.filter(r => r.type !== 'ui') };
}

/** The frame height for a reported one, or null when it makes no sense. */
export function clampHeight(h, max = INLINE_MAX_H) {
  const n = Math.ceil(Number(h));
  if (!Number.isFinite(n) || n <= 0) return null;
  return Math.min(max, Math.max(INLINE_MIN_H, n));
}

/** A short stable signature of a string (djb2 + length). */
export function sig(s) {
  const str = String(s);
  let h = 5381;
  for (let i = 0; i < str.length; i++) h = ((h << 5) + h + str.charCodeAt(i)) | 0;
  return (h >>> 0).toString(36) + '-' + str.length.toString(36);
}

/** A running `mostra_ui` in the live turn's steps: the card is being written. */
export function cardPending(steps, refs) {
  if (splitRefs(refs).inline.length) return false;
  return (steps || []).some(s => s && s.kind === 'tool' && s.name === 'mostra_ui' && s.status === 'running');
}

/** The plain-text answer frozen in a card's content (its fallback). */
export function cardText(content) {
  try {
    const d = JSON.parse(content || '{}');
    return typeof d.testo === 'string' ? d.testo : '';
  } catch { return ''; }
}

/**
 * The slots of the inline cards of a message (filled later by `mountInline`).
 * `pending`: a skeleton for a card still being written. `theme`/`lang` are in
 * the markup so a message re-renders (new frame) when they change.
 */
export function inlineCardsHtml(refs, { t, escHtml, theme = 'light', lang = 'en', pending = false, title }) {
  const list = (refs || []).map(cleanRef).filter(r => r && r.type === 'ui');
  if (!list.length && !pending) return '';
  const skel = '<div class="art-inline-skel" aria-hidden="true"><span></span><span></span><span></span></div>';
  const slots = list.map(r => {
    const name = r.title || title(r);
    return '<figure class="art-inline" data-art-inline="' + escHtml(r.id) + '" data-art-ver="'
      + escHtml(String(r.version)) + '" data-art-theme="' + escHtml(theme) + '" data-art-lang="' + escHtml(lang)
      + '" data-art-title="' + escHtml(name) + '">'
      + '<div class="art-inline-body" aria-busy="true">' + skel + '</div>'
      + '<figcaption class="art-inline-bar"><span class="art-inline-name">' + escHtml(name) + '</span>'
      + '<button type="button" class="art-inline-full" data-art-open="' + escHtml(r.id) + '" data-art-ver="'
      + escHtml(String(r.version)) + '" data-art-full="1" title="' + escHtml(t('tab.chat.artifacts.open_full'))
      + '"><span aria-hidden="true">⤢</span> ' + escHtml(t('tab.chat.artifacts.open_full')) + '</button>'
      + '</figcaption></figure>';
  });
  if (pending) {
    slots.push('<div class="art-inline art-inline--pending" role="status"><div class="art-inline-body">' + skel
      + '</div><div class="art-inline-bar"><span class="art-inline-name">'
      + escHtml(t('tab.chat.artifacts.card_pending')) + '</span></div></div>');
  }
  return '<div class="art-inlines" data-art-sig="' + escHtml(sig(list.map(r => r.id + '@' + r.version).join(',')
    + (pending ? '+' : '') + theme + lang)) + '">' + slots.join('') + '</div>';
}

// ── DOM: keep a card's frame while the chat re-renders around it ───────────
// Moving or detaching an iframe reloads it, so the frames are never moved:
// the nodes AROUND them are replaced instead.

/**
 * `log.innerHTML = html`, except that a top-level element with a `data-keep`
 * signature that is still in the new markup, in the same order, is left
 * exactly where it is (its card frame keeps running).
 */
export function renderKeeping(log, html) {
  const keep = new Map();
  for (const el of log.children) if (el.dataset && el.dataset.keep) keep.set(el.dataset.keep, el);
  if (!keep.size) { log.innerHTML = html; return; }
  const tpl = log.ownerDocument.createElement('template');
  tpl.innerHTML = html;
  let prev = null;
  for (const n of [...tpl.content.childNodes]) {
    const k = n.nodeType === 1 ? n.dataset.keep : null;
    const old = k ? keep.get(k) : null;
    // 4 = DOCUMENT_POSITION_FOLLOWING: kept nodes never move backwards
    if (old && (!prev || (prev.compareDocumentPosition(old) & 4))) {
      let x = prev ? prev.nextSibling : log.firstChild;
      while (x && x !== old) { const nx = x.nextSibling; x.remove(); x = nx; }
      keep.delete(k);
      prev = old;
    } else {
      if (prev) prev.after(n); else log.prepend(n);
      prev = n;
    }
  }
  if (!prev) { log.replaceChildren(); return; }
  while (prev.nextSibling) prev.nextSibling.remove();
}

/**
 * Replace the live answer `live` with `fresh`, keeping its inline cards (same
 * cards, same signature) in place: the text streams around a running card.
 *
 * Also keeps the message's own avatar <eri-orb> node (js/orb.js, vendored):
 * it is driven by one shared requestAnimationFrame loop and ticks every
 * frame on its own — swapping it for a fresh element on every streamed delta
 * (the common case below, with no inline card) tore down its canvas and
 * restarted its motion from a new random phase each time, which is what made
 * the "speaking" orb next to a streaming answer look choppy on web.
 */
export function patchLive(live, fresh) {
  const oldOrb = live.querySelector(':scope > .chat-msg-who > .chat-msg-av > eri-orb');
  const newOrb = fresh.querySelector(':scope > .chat-msg-who > .chat-msg-av > eri-orb');
  if (oldOrb && newOrb && oldOrb.getAttribute('mode') === newOrb.getAttribute('mode')) newOrb.replaceWith(oldOrb);
  const a = live.querySelector(':scope > .art-inlines');
  const b = fresh.querySelector(':scope > .art-inlines');
  if (!a || !b || a.dataset.artSig !== b.dataset.artSig || !a.querySelector('iframe')) {
    live.replaceWith(fresh);
    return;
  }
  for (const n of [...live.childNodes]) if (n !== a) n.remove();
  const before = [], after = [];
  let seen = false;
  for (const n of [...fresh.childNodes]) {
    if (n === b) { seen = true; continue; }
    (seen ? after : before).push(n);
  }
  a.before(...before);
  a.after(...after);
}
