// SPDX-License-Identifier: AGPL-3.0-only
// Quoted reply (SPEC §350), DOM side: the swipe gesture and the jump to the quoted message.
import { swipeStep } from './reply.js';

const reduced = () => !!(globalThis.matchMedia && globalThis.matchMedia('(prefers-reduced-motion: reduce)').matches);
const SKIP = 'a, button, input, textarea, select, pre, table, .md-code, [contenteditable]';

/** Swipe a message to the right (touch only) to reply. `onReply(id)` runs on release past the threshold.
 *  The message list scrolls vertically as usual (`touch-action: pan-y` in the CSS). Returns a detach function. */
export function attachSwipe(log, onReply, canStart = () => true) {
  let g = null;
  const reset = () => {
    if (g?.bubble) { g.bubble.style.transform = ''; g.bubble.style.transition = ''; }
    g?.art.classList.remove('chat-msg--armed');
    g = null;
  };
  const down = e => {
    if (e.pointerType !== 'touch' || !e.isPrimary) return;
    const art = e.target.closest?.('.chat-msg[data-id]');
    if (!art || e.target.closest(SKIP) || !art.querySelector('.chat-bubble') || !canStart(art.dataset.id)) return;
    g = { art, id: art.dataset.id, x: e.clientX, y: e.clientY, st: { locked: null, armed: false },
          bubble: art.querySelector('.chat-bubble'), haptic: false };
  };
  const move = e => {
    if (!g || e.pointerId === undefined) return;
    g.st = swipeStep(g.st, e.clientX - g.x, e.clientY - g.y);
    if (g.st.locked === 'v') { reset(); return; }
    if (g.st.locked !== 'h') return;
    e.stopPropagation();           // a reply swipe must not also open a drawer
    if (!reduced()) g.bubble.style.transform = `translateX(${g.st.offset}px)`;
    g.art.classList.toggle('chat-msg--armed', g.st.armed);
    if (g.st.armed && !g.haptic) { g.haptic = true; try { navigator.vibrate?.(8); } catch { /* no haptics */ } }
  };
  const up = () => {
    const fire = g && g.st.locked === 'h' && g.st.armed ? g.id : null;
    if (g && !reduced()) g.bubble.style.transition = 'transform .15s ease-out';
    reset();
    if (fire) onReply(fire);
  };
  log.addEventListener('pointerdown', down);
  log.addEventListener('pointermove', move);
  log.addEventListener('pointerup', up);
  log.addEventListener('pointercancel', reset);
  return () => {
    log.removeEventListener('pointerdown', down); log.removeEventListener('pointermove', move);
    log.removeEventListener('pointerup', up); log.removeEventListener('pointercancel', reset);
  };
}

/** Scroll the quoted message into view and flash it. False when it is not in the DOM. */
export function jumpTo(root, id) {
  const el = root.querySelector(`.chat-msg[data-id="${CSS.escape(id)}"]`);
  if (!el) return false;
  el.scrollIntoView({ block: 'center', behavior: reduced() ? 'auto' : 'smooth' });
  el.classList.add('chat-msg--flash');
  setTimeout(() => el.classList.remove('chat-msg--flash'), 1500);
  return true;
}
