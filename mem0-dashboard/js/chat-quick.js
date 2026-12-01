// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The quick bar of the ERI Chat desktop app (SPEC §560), page side.
 *
 * `html[data-quick="bar"]` (js/quick-boot.js) makes css/chat-quick.css reduce the chat to one text field: no title bar,
 * history, menus or pickers. This module adds the two things that are not the chat's own: the small ERI orb to the left
 * of the field (it thinks while an answer runs) and a button that opens the big chat. It also tells the shell how tall
 * the window should be, through `data-quick-h` on <html>: the shell's own script (pill.rs PILL_SCRIPT) turns that into
 * a title hint, because a remote page has no IPC and gets none.
 *
 * Look (SPEC §676): it also publishes the orb's state as `data-quick-mode` on <html> (css/chat-quick.css tints the glow
 * and the ring with it), replays the entrance when the window is shown again, and says the state in words in a live region
 * for screen readers. Nothing here runs on a timer: it all follows the chat's own DOM changes and the window's visibility.
 */
import { orb, setEriMode } from './orb-ui.js';
import { t } from './i18n.js';
import { orbMode, stateKey, barHeight, heightChanged, safeConvId } from './chat-quick-model.js';

const root = document.documentElement;

export function init() {
  const center = document.getElementById('center');
  if (!center || document.getElementById('pill-orb')) return;

  const mark = document.createElement('div');
  mark.id = 'pill-orb';
  mark.setAttribute('aria-hidden', 'true');
  mark.innerHTML = orb(28, { live: true, nohalo: true, core: 0.62 });
  center.appendChild(mark);

  const open = document.createElement('button');
  open.id = 'pill-open';
  open.type = 'button';
  open.className = 'icon-btn';
  open.setAttribute('data-pill', 'open');
  open.innerHTML = '<span class="ms" aria-hidden="true">open_in_new</span>';
  center.appendChild(open);

  const say = document.createElement('div');
  say.id = 'pill-state';
  say.setAttribute('role', 'status');
  say.setAttribute('aria-live', 'polite');
  center.appendChild(say);

  let lastH = NaN, lastMode = '', raf = 0;
  function sync() {
    raf = 0;
    const label = t('chatpage.quick_open');          // the translations may arrive after this module: refreshed on every pass
    if (open.title !== label) { open.setAttribute('aria-label', label); open.title = label; }
    const answering = !!document.querySelector('.chat-composer .chat-stop');
    const dictating = !!document.querySelector('.chat-composer [data-act="dictate"][aria-pressed="true"]');
    // the answer has started to appear (text, not just the three dots) / the last thing in the log is an error card
    const streaming = answering && !!document.querySelector('.chat-msg--live .chat-md');
    const failed = !answering && !!document.querySelector('.chat-log > :last-child.chat-error');
    const mode = orbMode({ answering, dictating, streaming, failed });
    if (mode !== lastMode) {
      lastMode = mode; setEriMode(mode); root.setAttribute('data-quick-mode', mode);
      const key = stateKey(mode);
      say.textContent = key ? t(key) : '';
    }

    const log = document.querySelector('.chat-log');
    const form = document.querySelector('.chat-composer');
    const msgs = !!log && !!log.querySelector('.chat-msg');
    root.toggleAttribute('data-quick-msgs', msgs);
    // the answer's own height: last child bottom minus first child top (a scroll box's scrollHeight never shrinks)
    let logContent = 0;
    if (msgs && log.firstElementChild && log.lastElementChild) {
      logContent = log.lastElementChild.offsetTop + log.lastElementChild.offsetHeight - log.firstElementChild.offsetTop;
    }
    const h = barHeight({ composer: form ? form.offsetHeight : 0, logContent, hasMessages: msgs });
    if (heightChanged(lastH, h)) { lastH = h; root.setAttribute('data-quick-h', String(h)); }

    // the conversation the big chat should open on («open in the big chat»)
    const cur = document.querySelector('.chat-list [data-conv][aria-current="true"]');
    const id = safeConvId(cur && cur.getAttribute('data-conv'));
    if (id) root.setAttribute('data-quick-conv', id); else root.removeAttribute('data-quick-conv');
  }
  const schedule = () => { if (!raf) raf = requestAnimationFrame(sync); };
  new MutationObserver(schedule).observe(center, { childList: true, subtree: true, characterData: true, attributes: true,
    attributeFilter: ['aria-pressed', 'aria-current', 'hidden'] });
  window.addEventListener('resize', schedule);

  // the entrance plays every time the window is shown (the page itself stays loaded while the shell hides it)
  let blurredAt = 0;
  function enter() {
    root.removeAttribute('data-quick-enter');
    void root.offsetWidth;                            // restart the animation
    root.setAttribute('data-quick-enter', '');
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) enter(); });
  window.addEventListener('blur', () => { blurredAt = Date.now(); });
  // some webviews do not report a hidden window: coming back after a while counts as being shown again
  window.addEventListener('focus', () => { if (blurredAt && Date.now() - blurredAt > 3000) enter(); blurredAt = 0; });
  enter();
  sync();
}
