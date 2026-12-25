// SPDX-License-Identifier: MPL-2.0
/**
 * First-run flow, full screen, skippable and resumable (design doc §9). Three steps:
 *   intro     «Conosciamoci»: the short interview (tabs/interview.js, SPEC §233)
 *   memories  bring your memories from other assistants: the existing importers (tabs/import-chats.js, tabs/import-ai.js).
 *             They run as jobs on the server: closing the flow or going on never stops them
 *   connect   the 2-3 most useful connections as links
 * State lives on the server per person (PUT /v1/me/onboarding): each person sees it once at their own first sign-in.
 */
import { api } from './api.js';
import { escHtml } from './ui.js';
import { t } from './i18n.js';
import * as M from './onboarding-model.js';
import * as ST from './style-model.js';

const LATER_KEY = 'sb-onb-later';
let host = null;
let step = M.STEPS[0];

const put = body => api('/v1/me/onboarding', { method: 'PUT', body, space: false }).catch(() => null);

function dotsHtml() {
  return M.STEPS.map(s => `<li class="onb-dot${s === step ? ' on' : ''}" aria-current="${s === step ? 'step' : 'false'}"><span class="sr-only">${escHtml(t(`onboarding.step.${s}`))}</span></li>`).join('');
}

function stepHtml() {
  if (step === 'intro') return '<div id="onb-name" class="onb-name"></div><div id="onb-style" class="onb-style"></div><div id="onb-slot" class="onb-slot"></div>';
  if (step === 'memories') {
    return `<p class="onb-lead">${escHtml(t('onboarding.memories.lead'))}</p>
      <div id="onb-slot" class="onb-slot"></div>
      <details class="onb-more"><summary>${escHtml(t('onboarding.memories.paste'))}</summary><div id="onb-slot2" class="onb-slot"></div></details>
      <p class="onb-hint" role="status">${escHtml(t('onboarding.memories.background'))}</p>`;
  }
  const itemsHtml = M.CONNECT.map(c => `<li><a class="onb-link" href="${escHtml(M.connectHref(c))}">
      <span class="onb-link-t">${escHtml(t(`onboarding.connect.${c.id}`))}</span><span aria-hidden="true">›</span></a></li>`).join('');
  return `<ul class="onb-links">${itemsHtml}</ul>`;
}

// «Response style» (SPEC §831): opt-in, never preselected for the person but shown plainly. Picking writes the
// explicit choice at once (the skill's per-person state); doing nothing stores nothing, and the default is Standard.
async function fillStyle() {
  const box = host && host.querySelector('#onb-style');
  if (!box) return;
  let data;
  try { data = await (await import('./chat/client.js')).assist('/v1/skills'); } catch { return; }   // no skills: no control
  if (!host || !host.contains(box) || !ST.styleAvailable(data)) return;
  const cur = ST.currentStyle(data);
  box.innerHTML = `<fieldset class="onb-style-set"><legend>${escHtml(t('onboarding.style.label'))}</legend>`
    + ST.STYLES.map(v => `<label class="onb-style-opt"><input type="radio" name="onb-style" value="${escHtml(v)}"${v === cur ? ' checked' : ''}> ${escHtml(t(`onboarding.style.${v}`))}</label>`).join('')
    + `</fieldset><p class="onb-hint">${escHtml(t('onboarding.style.hint'))}</p>`;
  box.querySelectorAll('input[name="onb-style"]').forEach(el => el.addEventListener('change', async () => {
    try {
      await (await import('./chat/client.js')).assist(`/v1/skills/${ST.STYLE_SKILL}/state`, { method: 'PUT', body: ST.styleBody(el.value) });
    } catch { box.querySelector('.onb-hint').textContent = t('onboarding.style.error'); }
  }));
}

// «How do you want to call your assistant?»: the first thing asked, skippable (the name stays the default).
// Hidden on a server that does not know per-person names yet.
async function fillName() {
  const box = host && host.querySelector('#onb-name');
  if (!box) return;
  try { await (await import('./assistant-name-ui.js')).mountAssistantName(box, { mode: 'onboarding' }); } catch { box.innerHTML = ''; }
}

async function fill() {
  if (step === 'intro') { fillName(); fillStyle(); }
  const a = host.querySelector('#onb-slot');
  const b = host.querySelector('#onb-slot2');
  try {
    if (step === 'intro') (await import('./tabs/interview.js')).renderInterview(a);
    if (step === 'memories') {
      (await import('./tabs/import-chats.js')).renderImportChats(a);
      if (b) (await import('./tabs/import-ai.js')).renderImportAi(b);
    }
  } catch { if (a) a.textContent = t('onboarding.error'); }
}

function draw() {
  const bodyHtml = stepHtml();
  const backHtml = step === M.STEPS[0] ? '' : `<button type="button" class="btn onb-btn" data-onb="back">${escHtml(t('onboarding.back'))}</button>`;
  host.innerHTML = `<div class="onb-box">
    <header class="onb-head"><ol class="onb-dots" aria-label="${escHtml(t('onboarding.progress'))}">${dotsHtml()}</ol>
      <button type="button" class="onb-later" data-onb="later">${escHtml(t('onboarding.later'))}</button></header>
    <main class="onb-main"><h1 id="onb-title" class="onb-title" tabindex="-1">${escHtml(t(`onboarding.title.${step}`))}</h1>${bodyHtml}</main>
    <footer class="onb-foot">
      <button type="button" class="btn onb-btn" data-onb="skip">${escHtml(t('onboarding.skip'))}</button>
      ${backHtml}
      <button type="button" class="btn btn--primary onb-btn" data-onb="next">${escHtml(t(M.isLast(step) ? 'onboarding.done' : 'onboarding.next'))}</button>
    </footer></div>`;
  host.querySelector('#onb-title')?.focus();
  fill();
}

function close() {
  document.removeEventListener('keydown', onKey);
  host?.remove();
  host = null;
  document.documentElement.classList.remove('onb-open');
}

function onKey(e) { if (e.key === 'Escape') later(); }

function later() {
  try { sessionStorage.setItem(LATER_KEY, '1'); } catch { /* private window */ }
  close();
}

async function go(to) { step = to; draw(); await put(M.moveBody(to)); }

async function onClick(e) {
  const b = e.target.closest('[data-onb]');
  if (!b) return;
  const act = b.dataset.onb;
  if (act === 'later') later();
  else if (act === 'skip') { await put(M.SKIP_BODY); close(); }
  else if (act === 'back') await go(M.prevStep(step));
  else if (act === 'next') { if (M.isLast(step)) { await put(M.moveBody(step)); close(); } else await go(M.nextStep(step)); }
}

/** Open the flow. `force` = a web link asked for it (`?onboarding=1`): it opens even when finished. */
export function openOnboarding(d, { force = false, step: want } = {}) {
  if (host) return;
  step = force ? (M.STEPS.includes(want) ? want : M.STEPS[0]) : M.startStep(d);
  host = document.createElement('div');
  host.className = 'onb';
  host.setAttribute('role', 'dialog');
  host.setAttribute('aria-modal', 'true');
  host.setAttribute('aria-labelledby', 'onb-title');
  host.addEventListener('click', onClick);
  document.body.appendChild(host);
  document.documentElement.classList.add('onb-open');
  document.addEventListener('keydown', onKey);
  draw();
}

/** Called once at sign-in (js/onboarding-boot.js). Never throws and never blocks the page. */
export async function maybeOpenOnboarding(search = location.search) {
  const force = M.wantsFlow(search);
  let later = false;
  try { later = sessionStorage.getItem(LATER_KEY) === '1'; } catch { /* private window */ }
  // «Configure as»: an administrator acting as a person never sees (or answers) the person's onboarding.
  const acting = await api('/v1/impersonation/status', { space: false }).then(s => !!(s && s.active)).catch(() => false);
  if (acting) return;
  const d = await api('/v1/me/onboarding', { space: false }).catch(() => null);
  if (force || M.isDue(d, { laterThisSession: later })) openOnboarding(d, { force });
}
