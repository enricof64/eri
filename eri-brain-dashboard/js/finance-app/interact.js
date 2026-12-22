// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the interaction layer of a line chart: a crosshair that follows the pointer and the
 * arrow keys, a tooltip, and a polite live region for screen readers. The geometry comes from `chart.js`
 * (`lineArea().geom`) and the texts from the caller (`tips[i]`: already formatted, already masked when amounts are hidden).
 * Needs a DOM, so it is covered by the browser smoke test.
 */
import { nearest } from './chart.js';

/** `fig` = the `<figure class="fa-chart">` holding the svg, a `.fa-tip` and a `.fa-live`. */
export function attachCrosshair(fig, geom, tips) {
  if (!fig || !geom) return;
  const svg = fig.querySelector('svg.fa-svg');
  const tip = fig.querySelector('.fa-tip');
  const live = fig.querySelector('.fa-live');
  const cross = svg.querySelector('.fa-cross');
  const dot = svg.querySelector('.fa-dot-hover');
  let idx = -1;
  const scaleX = () => svg.getBoundingClientRect().width / geom.width || 1;

  function show(i) {
    idx = Math.max(0, Math.min(tips.length - 1, i));
    const x = geom.xs[idx], y = geom.ys[idx];
    cross.setAttribute('x1', x); cross.setAttribute('x2', x); cross.hidden = false;
    dot.setAttribute('cx', x); dot.setAttribute('cy', y); dot.hidden = false;
    tip.textContent = tips[idx];
    tip.hidden = false;
    const k = scaleX();
    const w = tip.offsetWidth || 0;
    tip.style.left = Math.max(0, Math.min(svg.getBoundingClientRect().width - w, x * k - w / 2)) + 'px';
    tip.style.top = Math.max(0, y * k - 44) + 'px';
    live.textContent = tips[idx];
  }
  function hide() { idx = -1; cross.hidden = true; dot.hidden = true; tip.hidden = true; live.textContent = ''; }

  svg.addEventListener('pointermove', e => {
    const r = svg.getBoundingClientRect();
    show(nearest(geom.xs, (e.clientX - r.left) / scaleX()));
  });
  svg.addEventListener('pointerleave', () => { if (document.activeElement !== fig) hide(); });
  fig.addEventListener('keydown', e => {
    const n = tips.length;
    if (e.key === 'ArrowRight') { e.preventDefault(); show(idx < 0 ? n - 1 : idx + 1); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); show(idx < 0 ? n - 1 : idx - 1); }
    else if (e.key === 'Home') { e.preventDefault(); show(0); }
    else if (e.key === 'End') { e.preventDefault(); show(n - 1); }
    else if (e.key === 'Escape') hide();
  });
  fig.addEventListener('blur', hide);
}

/** Links a legend/table row to its donut slice: hovering or focusing a row dims the other slices. */
export function attachDonutLinks(root) {
  root.querySelectorAll('.fa-alloc').forEach(box => {
    const slices = [...box.querySelectorAll('.fa-slice')];
    const set = key => slices.forEach(s => s.classList.toggle('fa-dim', !!key && s.dataset.key !== key));
    box.querySelectorAll('[data-slice]').forEach(row => {
      row.addEventListener('pointerenter', () => set(row.dataset.slice));
      row.addEventListener('pointerleave', () => set(''));
      row.addEventListener('focusin', () => set(row.dataset.slice));
      row.addEventListener('focusout', () => set(''));
    });
  });
}
