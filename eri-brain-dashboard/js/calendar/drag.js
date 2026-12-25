// SPDX-License-Identifier: MPL-2.0
/**
 * Drag to move and to resize the timed events of the day and week grids, and the same with the keyboard (Alt + arrows, Shift to
 * resize). The arithmetic is `model.dragDelta` / `model.dragApply`; this file only watches the pointer. Nothing is written until
 * the pointer is released (or the keys have rested), then `onCommit(ev, change)` is called, once.
 */
import { dragDelta, dragApply, keyDelta } from './model.js';

const THRESHOLD = 5;

/**
 * @param grid   the element that holds the grid (events are `[data-ev]` blocks, resize grips `[data-grip]`)
 * @param o      {hourPx, step, canDrag(ev): bool, onCommit(ev, {start,end}): Promise, onAnnounce(text)}
 */
export function attachDrag(grid, o) {
  const step = o.step || 15;
  let drag = null;
  let swallow = false;

  const evOf = (el) => { try { return JSON.parse(el.dataset.ev); } catch { return null; } };

  const down = (e) => {
    if (e.button !== undefined && e.button !== 0) return;
    const block = e.target.closest('.cal-ev--block[data-ev]');
    if (!block) return;
    const ev = evOf(block);
    if (!ev || !o.canDrag(ev)) return;
    const col = block.closest('.cal-tg-col');
    drag = { block, ev, mode: e.target.closest('[data-grip]') ? 'resize' : 'move', x: e.clientX, y: e.clientY, colW: col ? col.getBoundingClientRect().width : 0, moved: false, h0: block.offsetHeight };
    block.setPointerCapture && e.pointerId !== undefined && block.setPointerCapture(e.pointerId);
  };
  const move = (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < THRESHOLD) return;
    drag.moved = true;
    drag.block.classList.add('is-dragging');
    const d = dragDelta({ dx, dy, hourPx: o.hourPx, colW: drag.colW, mode: drag.mode, step });
    drag.last = d;
    if (drag.mode === 'move') drag.block.style.transform = `translate(${d.days * drag.colW}px, ${d.minutes * o.hourPx / 60}px)`;
    else drag.block.style.height = `${Math.max(14, drag.h0 + d.minutes * o.hourPx / 60)}px`;
  };
  const up = async () => {
    const dr = drag; drag = null;
    if (!dr) return;
    dr.block.classList.remove('is-dragging');
    dr.block.style.transform = ''; dr.block.style.height = '';
    if (!dr.moved) return;
    swallow = true;                       // the click that follows a drag is not «open this event»
    setTimeout(() => { swallow = false; }, 0);
    const change = dr.last && dragApply(dr.ev, dr.last, step);
    if (change) await o.onCommit(dr.ev, change);
  };
  const click = (e) => { if (swallow) { e.stopPropagation(); e.preventDefault(); swallow = false; } };

  // keyboard: changes pile up while the keys are held, then one write
  let pend = null, timer = null;
  const key = (e) => {
    const block = e.target.closest && e.target.closest('.cal-ev--block[data-ev]');
    if (!block) return;
    const d = keyDelta(e, step);
    if (!d) return;
    const ev = evOf(block);
    if (!ev || !o.canDrag(ev)) return;
    e.preventDefault();
    const same = pend && pend.uid === ev.uid && pend.mode === d.mode;
    if (pend && !same) flush();
    pend = pend || { uid: ev.uid, ev, mode: d.mode, minutes: 0, days: 0 };
    pend.minutes += d.minutes; pend.days += d.days;
    const probe = dragApply(ev, pend, step);
    if (o.onAnnounce && probe) o.onAnnounce(probe);
    clearTimeout(timer); timer = setTimeout(flush, 600);
  };
  async function flush() {
    clearTimeout(timer);
    const p = pend; pend = null;
    if (!p) return;
    const change = dragApply(p.ev, p, step);
    if (change) await o.onCommit(p.ev, change);
  }

  grid.addEventListener('pointerdown', down);
  grid.addEventListener('pointermove', move);
  grid.addEventListener('pointerup', up);
  grid.addEventListener('pointercancel', () => { if (drag) { drag.block.classList.remove('is-dragging'); drag.block.style.transform = ''; drag.block.style.height = ''; drag = null; } });
  grid.addEventListener('click', click, true);
  grid.addEventListener('keydown', key);
  return { destroy() {
    for (const [t, f] of [['pointerdown', down], ['pointermove', move], ['pointerup', up], ['keydown', key]]) grid.removeEventListener(t, f);
    grid.removeEventListener('click', click, true);
    clearTimeout(timer);
  }, flush };
}
