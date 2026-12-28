// SPDX-License-Identifier: MPL-2.0
/**
 * «Cosa penso di te» (SPEC 807 M4): the beliefs ERI inferred from the memories, shown as INFERENCES with how sure it is and how many
 * memories they rest on. «È vero» makes an ordinary confirmed fact (the belief is archived); «Non è vero» archives it for good, so
 * the same idea is not proposed again. Hidden when the beliefs switch is off. Mounted by the «Memorie» tab.
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import * as M from './memory-beliefs-model.js';

/** Draws into `el` and keeps it up to date; `onChange()` runs after a «sì», because a new fact is now in the list. */
const mounted = new WeakMap();   // element -> its controller: load() of the tab calls mount again, the state (open or not) must survive

export function mountBeliefs(el, user, onChange = () => {}) {
  if (!el) return;
  const have = mounted.get(el);
  if (have) { have.user = user; have.onChange = onChange; return have.load(); }
  const ctl = { user, onChange, load: null };
  mounted.set(el, ctl);
  let view = null, err = '', open = false;

  const draw = () => {
    if (view && !view.enabled) { el.innerHTML = ''; return; }          // the switch is off: no empty box
    const n = view ? view.items.length : 0;
    let stato = 'wait', sub = t('tab.memorie.beliefs.loading');
    if (err) { stato = 'err'; sub = t('tab.memorie.beliefs.error', { message: err }); }
    else if (view && n) { stato = 'warn'; sub = t('tab.memorie.beliefs.summary', { count: n }); }
    else if (view) { stato = 'ok'; sub = t('tab.memorie.beliefs.clean'); }
    const apribile = !!n || !!err;
    const isOpen = open && apribile;
    const head = `<button type="button" class="mm-cf-head" data-bl="toggle" aria-expanded="${isOpen ? 'true' : 'false'}" aria-controls="mem-bl-body"${apribile ? '' : ' disabled'}>
      <span class="mm-cf-dot mm-cf-dot--${escHtml(stato)}" aria-hidden="true"></span>
      <span class="mm-cf-title">${escHtml(t('tab.memorie.beliefs.title'))}</span>
      <span class="mm-cf-sub">${escHtml(sub)}</span>
    </button>`;
    let body = '';
    if (err) {
      body = `<div class="mm-cf-errbox"><button type="button" class="btn btn-sm" data-bl="retry">${escHtml(t('tab.memorie.conflicts.retry'))}</button></div>`;
    } else if (n) {
      body = `<p class="mm-cf-intro">${escHtml(t('tab.memorie.beliefs.intro'))}</p>` + view.items.map(i => `<div class="mm-row">
        <div class="mm-text">${escHtml(i.text)}</div>
        <div class="mm-meta">${escHtml(t('tab.memorie.beliefs.inference'))} · ${escHtml(t(`tab.memorie.beliefs.level.${M.level(i.confidence)}`))} · ${escHtml(t('tab.memorie.beliefs.evidence', { n: i.evidence }))}</div>
        <div class="mm-actions">
          <button type="button" class="btn btn-sm btn--primary" data-bl="yes" data-id="${escHtml(i.id)}">${escHtml(t('tab.memorie.beliefs.yes'))}</button>
          <button type="button" class="btn btn-sm" data-bl="no" data-id="${escHtml(i.id)}">${escHtml(t('tab.memorie.beliefs.no'))}</button>
        </div></div>`).join('');
    }
    el.innerHTML = head + `<div id="mem-bl-body" class="mm-cf-body"${isOpen ? '' : ' hidden'}>` + body + '</div>';
  };

  const load = async () => {
    view = null; err = '';
    draw();
    try { view = M.normalize(await api(`/v1/beliefs?user_id=${encodeURIComponent(ctl.user)}`, { archive: ctl.user })); } catch (e) { err = errMessage(e); }
    draw();
  };

  const decide = async (id, verb) => {
    try {
      await api(`/v1/beliefs/${encodeURIComponent(id)}/${verb}`, { method: 'POST', archive: ctl.user });
      toast(t(verb === 'confirm' ? 'tab.memorie.beliefs.confirmed' : 'tab.memorie.beliefs.rejected'));
      view = M.without(view, id);
      draw();
      if (verb === 'confirm') ctl.onChange();
    } catch (e) { toast(t('tab.memorie.beliefs.error', { message: errMessage(e) })); }
  };

  ctl.load = load;
  {
    el.addEventListener('click', ev => {
      const b = ev.target.closest('[data-bl]');
      if (!b || !el.contains(b)) return;
      const a = b.dataset.bl;
      if (a === 'toggle') { open = !open; draw(); } else if (a === 'retry') load();
      else if (a === 'yes') decide(b.dataset.id, 'confirm');
      else if (a === 'no') decide(b.dataset.id, 'reject');
    });
  }
  return load();
}
