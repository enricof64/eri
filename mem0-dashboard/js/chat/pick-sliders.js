// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The ONE stepped slider of the dashboard's model controls: reasoning level and answer style, in the chat's model picker
 * and in ERI Code's forms and session bar. Pure markup + step<->option mapping (tests/pick-sliders.test.mjs); the
 * options, their wording and what is stored/sent stay the caller's (the SERVER's): the slider only picks one of them.
 * A native `<input type=range>` (keyboard: arrows/Home/End; screen readers: `aria-valuetext` = the step's wording).
 * Do not write a second reasoning/style selector: build it with `stepSliderHtml` (tests/pick-sliders-audit.test.mjs).
 */

/** The position of `current` among `options`; a value that is not one of them reads as `fallback` (an option, else the first). */
export function stepIndex(options, current, fallback) {
  const list = Array.isArray(options) ? options : [];
  const i = list.indexOf(current);
  if (i >= 0) return i;
  const f = list.indexOf(fallback);
  return f >= 0 ? f : 0;
}

/** The option at a raw slider value (a string from the input): rounded, clamped, '' when there are no options. */
export function stepOption(options, value) {
  const list = Array.isArray(options) ? options : [];
  if (!list.length) return null;
  const n = Math.round(Number(value));
  return list[Number.isFinite(n) ? Math.min(Math.max(n, 0), list.length - 1) : 0];
}

/** A slider with fewer than two stops has nothing to slide: it is shown disabled (or not at all with none). */
export function stepAdjustable(options) {
  return Array.isArray(options) && options.length >= 2;
}

/** The option a range input stands for (reads its `data-opts`); null when it is not one of ours. */
export function sliderOption(el) {
  try {
    const opts = JSON.parse(el.dataset.opts || '[]');
    return stepOption(opts, el.value);
  } catch { return null; }
}

const escHtml = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/**
 * One slider. `options`: the stops in slider order (ids as stored/sent); `labels`: their wording (same order);
 * `current`: the one in force; `fallback`: where a stale value reads; `recommended`: the stop to mark (+ `recLabel` word);
 * `act`/`name`: how the page finds the change (a `data-act` and/or a form `name`); `compact`: no head (inline use).
 */
export function stepSliderHtml({ id, act = '', name = '', title, options, labels, current, fallback, recommended = null, recLabel = '', disabled = false, compact = false, ends = true }) {
  const opts = Array.isArray(options) ? options : [];
  if (!opts.length) return '';
  const n = opts.length;
  const idx = stepIndex(opts, current, fallback);
  const adjustable = stepAdjustable(opts);
  const word = i => String(labels && labels[i] != null ? labels[i] : opts[i]);
  const rec = recommended != null ? opts.indexOf(recommended) : -1;
  const isRec = rec >= 0 && rec === idx;
  const spoken = word(idx) + (isRec && recLabel ? ', ' + recLabel : '');
  const off = disabled || !adjustable;
  const attrs = 'type="range" class="stepslider-input" min="0" max="' + escHtml(n - 1) + '" step="1" value="' + escHtml(idx) + '"'
    + (id ? ' data-ss="' + escHtml(id) + '"' : '') + (act ? ' data-act="' + escHtml(act) + '"' : '') + (name ? ' name="' + escHtml(name) + '"' : '')
    + ' data-opts="' + escHtml(JSON.stringify(opts)) + '" data-labels="' + escHtml(JSON.stringify(opts.map((_, i) => word(i)))) + '"'
    + ' data-rec="' + escHtml(rec) + '" data-rec-label="' + escHtml(recLabel) + '" aria-label="' + escHtml(title) + '" aria-valuetext="' + escHtml(spoken) + '"'
    + (off ? ' disabled' : '');
  const mark = rec >= 0 && adjustable ? '<span class="stepslider-rec" aria-hidden="true" style="--ss-at:' + escHtml((rec / (n - 1)).toFixed(4)) + '"></span>' : '';
  const badge = isRec && recLabel ? '<span class="stepslider-badge">' + escHtml(recLabel) + '</span> ' : '';
  const head = compact ? '' : '<div class="stepslider-head"><span class="stepslider-k">' + escHtml(title) + '</span>'
    + '<span class="stepslider-v" data-ss-value>' + badge + escHtml(word(idx)) + '</span></div>';
  const endsHtml = ends && adjustable ? '<div class="stepslider-ends" aria-hidden="true"><span>' + escHtml(word(0)) + '</span><span>' + escHtml(word(n - 1)) + '</span></div>' : '';
  return '<div class="stepslider' + (compact ? ' stepslider--compact' : '') + (off ? ' is-off' : '') + '" data-stepslider style="--ss-n:' + escHtml(n) + '">' + head
    + '<div class="stepslider-track">' + mark + '<input ' + attrs + '></div>' + endsHtml + '</div>';
}

/** Live feedback while dragging: the word beside the title and the spoken value follow the thumb before the change is committed. */
export function syncSliderLive(el) {
  if (!el || !el.matches || !el.matches('.stepslider-input')) return;
  try {
    const labels = JSON.parse(el.dataset.labels || '[]');
    const i = Math.min(Math.max(Math.round(Number(el.value)), 0), labels.length - 1);
    const isRec = Number(el.dataset.rec) === i && el.dataset.recLabel;
    if (el.dataset.last !== String(i)) {      // a light tick on each step (phones only; ignored where there is no vibration)
      if (el.dataset.last !== undefined && typeof navigator !== 'undefined' && navigator.vibrate) { try { navigator.vibrate(8); } catch { /* none */ } }
      el.dataset.last = String(i);
    }
    el.setAttribute('aria-valuetext', labels[i] + (isRec ? ', ' + el.dataset.recLabel : ''));
    const v = el.closest('[data-stepslider]')?.querySelector('[data-ss-value]');
    if (v) {
      v.textContent = labels[i];
      if (isRec) { const b = document.createElement('span'); b.className = 'stepslider-badge'; b.textContent = el.dataset.recLabel; v.prepend(b, ' '); }
    }
  } catch { /* a malformed attribute: leave the slider as drawn */ }
}

if (typeof document !== 'undefined') document.addEventListener('input', e => syncSliderLive(e.target));
