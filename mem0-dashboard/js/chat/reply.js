// SPDX-License-Identifier: AGPL-3.0-only
// Quoted reply (SPEC §350), pure model: no DOM, no network. Testable with node:test.
// The quote the composer carries, the one the bubble shows, and the swipe gesture's maths.

export const EXCERPT = 200;           // as the server's snapshot
export const SWIPE_ARM = 64;          // px to the right that arms the reply
export const SWIPE_MAX = 88;          // the bubble never follows further than this
const LOCK_AT = 10;                   // px before the gesture decides: horizontal or a scroll

/** The first lines of a message as a quote shows them: light markdown removed, blank lines dropped. */
export function excerptOf(text, max = EXCERPT) {
  const lines = String(text || '').replace(/[*_`#>]+/g, '').split('\n').map(l => l.trim()).filter(Boolean);
  const s = lines.join('\n');
  return s.length <= max ? s : s.slice(0, max - 1).trimEnd() + '…';
}

/** May this message be replied to? Only a settled user/assistant message with something to quote. */
export function canReply(m, { readOnly = false } = {}) {
  if (!m || readOnly || m.local) return false;
  if (m.role !== 'user' && m.role !== 'assistant') return false;
  if (m.kind && m.kind !== 'message') return false;
  return !!String(m.content || '').trim();
}

/** The quote of a message, as the composer holds it and the server stores it. */
export function quoteOf(m, name = '') {
  return { id: m.id, role: m.role, name: (m.role === 'user' && m.sender && m.sender.name) || name, excerpt: excerptOf(m.content) };
}

/** Who the quote names: the stored writer, else «You» / the assistant's name. */
export function quoteWho(q, { you, eri }) {
  return (q && q.name) || (q && q.role === 'user' ? you : eri);
}

/** `reply_to` for the turn: the quoted id when the composer's quote belongs to this conversation. */
export function replyTarget(state, convId) {
  return state && convId && state.convId === convId && state.quote ? state.quote.id : undefined;
}

/** WhatsApp conversations: the quote is context for ERI only, never sent on WhatsApp (SPEC §350.5). */
export function isWhatsApp(conv) {
  return !!conv && (conv.channel === 'whatsapp' || conv.category === 'whatsapp');
}

/** Swipe maths. `st` = {locked: null|'h'|'v', armed}, dx/dy from the touch start.
 *  Returns the new state and the bubble's offset (0 unless it is a rightward horizontal drag). */
export function swipeStep(st, dx, dy) {
  let locked = st.locked;
  if (!locked && (Math.abs(dx) > LOCK_AT || Math.abs(dy) > LOCK_AT)) {
    locked = dx > 0 && Math.abs(dx) > Math.abs(dy) * 1.5 ? 'h' : 'v';
  }
  if (locked !== 'h') return { locked, armed: false, offset: 0 };
  const offset = Math.min(SWIPE_MAX, Math.max(0, dx) * 0.75);
  return { locked, armed: dx >= SWIPE_ARM, offset };
}

export function quoteBlockHtml(rt, { escHtml, t, you, eri }) {
  if (!rt || !rt.excerpt) return '';
  const who = escHtml(quoteWho(rt, { you, eri }));
  const inner = `<span class="chat-quote-who">${who}</span><span class="chat-quote-text">${escHtml(rt.excerpt)}</span>`;
  // an external quote (WhatsApp) has no id to jump to
  return rt.id && !rt.external
    ? `<button type="button" class="chat-quote" data-quote-id="${escHtml(rt.id)}" aria-label="${escHtml(t('tab.chat.reply.go', { name: quoteWho(rt, { you, eri }) }))}">${inner}</button>`
    : `<div class="chat-quote chat-quote--static">${inner}</div>`;
}

export function chipHtml(q, { escHtml, t, you, eri, whatsapp = false }) {
  if (!q) return '';
  const name = quoteWho(q, { you, eri });
  return `<div class="chat-reply-chip" role="group" aria-label="${escHtml(t('tab.chat.reply.to', { name }))}">`
    + `<div class="chat-reply-chip-body"><span class="chat-quote-who">${escHtml(t('tab.chat.reply.to', { name }))}</span>`
    + `<span class="chat-quote-text">${escHtml(q.excerpt)}</span>`
    + (whatsapp ? `<span class="chat-reply-note">${escHtml(t('tab.chat.reply.wa_note'))}</span>` : '')
    + `</div><button type="button" class="chat-icon" data-act="reply-cancel" aria-label="${escHtml(t('tab.chat.reply.cancel'))}" title="${escHtml(t('tab.chat.reply.cancel'))}">×</button></div>`;
}
