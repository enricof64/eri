/**
 * The quick bar of the ERI Chat desktop app (SPEC §560), page side.
 *
 * `html[data-quick="bar"]` (js/quick-boot.js) makes css/chat-quick.css reduce the chat to one text field: no title bar,
 * history, menus or pickers. This module adds the two things that are not the chat's own: the small ERI orb to the left
 * of the field (it thinks while an answer runs) and a button that opens the big chat. It also tells the shell how tall
 * the window should be, through `data-quick-h` on <html>: the shell's own script (pill.rs PILL_SCRIPT) turns that into
 * a title hint, because a remote page has no IPC and gets none.
 */
import { orb, setEriMode } from './orb-ui.js';
import { t } from './i18n.js';
import { orbMode, barHeight, heightChanged, safeConvId } from './chat-quick-model.js';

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

  let lastH = NaN, lastMode = '', raf = 0;
  function sync() {
    raf = 0;
    const label = t('chatpage.quick_open');          // the translations may arrive after this module: refreshed on every pass
    if (open.title !== label) { open.setAttribute('aria-label', label); open.title = label; }
    const answering = !!document.querySelector('.chat-composer .chat-stop');
    const dictating = !!document.querySelector('.chat-composer [data-act="dictate"][aria-pressed="true"]');
    const mode = orbMode({ answering, dictating });
    if (mode !== lastMode) { lastMode = mode; setEriMode(mode); }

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
  sync();
}
