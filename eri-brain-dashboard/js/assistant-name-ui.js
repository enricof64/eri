// SPDX-License-Identifier: MPL-2.0
/**
 * «How do you want to call your assistant?»: one form, used by the first-run flow and by Settings → Chat.
 * It reads GET /assist/v1/me and writes PUT /assist/v1/me/assistant-name. On a server that does not return
 * `assistant_name_source` yet, the form is not shown. The pure rules are in ./assistant-name-model.js.
 */
import { assist } from './chat/client.js';
import { escHtml, toast } from './ui.js';
import { t } from './i18n.js';
import { resetAssistantName, isolateName } from './assistant.js';
import * as M from './assistant-name-model.js';

let seq = 0;

const errText = reason => t(M.reasonKey(reason), { max: M.MAX_LEN });
/** The greeting a chat opens with: the same string the empty conversation shows. */
const hello = name => t('tab.chat.hello', { name: isolateName(name) });

/**
 * Fill `host` with the form. `mode`: 'onboarding' (skip button, re-introduction line) | 'settings' (reset button).
 * `me` can be passed when the caller has it; otherwise it is read here. Never throws.
 */
export async function mountAssistantName(host, { mode = 'settings', me, onChange } = {}) {
  if (!host) return;
  let cur = me;
  if (!cur) { try { cur = await assist('/v1/me', { space: false }); } catch { cur = null; } }
  if (!M.supported(cur)) { host.innerHTML = ''; return; }
  const id = `an-${++seq}`;
  let name = M.currentName(cur);
  let source = M.sourceOf(cur);
  let busy = false;
  let error = '';
  let intro = '';

  const draw = () => {
    const onb = mode === 'onboarding';
    const formHtml = `<form class="an-form" novalidate>
      <label class="an-q" for="${escHtml(id)}">${escHtml(t(onb ? 'assistantname.question' : 'assistantname.label'))}</label>
      <input id="${escHtml(id)}" class="search-input an-input" type="text" maxlength="${escHtml(M.MAX_LEN * 2)}" autocomplete="off"
        spellcheck="false" value="${escHtml(source === 'user' ? name : '')}" placeholder="${escHtml(onb ? M.DEFAULT_NAME : name)}"
        aria-describedby="${escHtml(id)}-hint ${escHtml(id)}-err"${error ? ' aria-invalid="true"' : ''}>
      <p id="${escHtml(id)}-hint" class="an-hint">${escHtml(t('assistantname.hint', { max: M.MAX_LEN, defaultName: M.DEFAULT_NAME }))}</p>
      <p id="${escHtml(id)}-err" class="an-err" role="alert">${escHtml(error)}</p>
      <p class="an-preview" role="status" aria-live="polite">${escHtml(intro || t('assistantname.preview', { greeting: hello(name) }))}</p>
      <div class="an-actions">
        <button type="submit" class="btn btn--primary btn-sm"${busy ? ' disabled' : ''}>${escHtml(t('assistantname.save'))}</button>
        ${onb ? `<button type="button" class="btn btn-sm" data-an="skip"${busy ? ' disabled' : ''}>${escHtml(t('assistantname.skip', { defaultName: M.DEFAULT_NAME }))}</button>`
          : `<button type="button" class="btn btn-sm" data-an="reset"${busy || source !== 'user' ? ' disabled' : ''}>${escHtml(t('assistantname.reset'))}</button>`}
      </div></form>`;
    host.innerHTML = onb ? formHtml : `<div class="settings-section"><div class="settings-title">${escHtml(t('assistantname.title'))}</div>${formHtml}</div>`;
    const input = host.querySelector('input');
    input.addEventListener('input', () => {
      const r = M.check(input.value);
      host.querySelector('.an-preview').textContent = t('assistantname.preview', { greeting: hello(r.ok ? r.name : name) });
    });
    host.querySelector('form').addEventListener('submit', ev => { ev.preventDefault(); save(input.value); });
    host.querySelector('[data-an]')?.addEventListener('click', ev => {
      if (ev.currentTarget.dataset.an === 'skip') { intro = ''; onChange?.({ name, source, skipped: true }); host.dataset.anDone = '1'; draw(); }
      else save(null);
    });
  };

  async function save(raw) {
    let value = null;
    if (raw !== null) {
      const r = M.check(raw);
      if (!r.ok) { error = errText(r.reason); draw(); host.querySelector('input')?.focus(); return; }
      value = r.name;
    }
    busy = true; error = ''; draw();
    try {
      const out = await assist('/v1/me/assistant-name', { method: 'PUT', body: M.putBody(value), space: false });
      resetAssistantName();   // forget the cached name; the confirmed one is applied below
      const next = out && typeof out === 'object' && out.assistant_name ? out : await assist('/v1/me', { space: false }).catch(() => null);
      name = next ? M.currentName(next) : (value || M.DEFAULT_NAME);
      resetAssistantName(name);   // catalog strings + whoever drew the old name redraw now, no reload
      source = next && next.assistant_name_source ? M.sourceOf(next) : (value ? 'user' : 'default');
      // the assistant presents itself under the new name at once
      intro = value ? `${hello(name)} ${t('assistantname.saved', { assistantName: isolateName(name) })}` : t('assistantname.reset_done', { assistantName: isolateName(name) });
      if (mode === 'settings') toast(intro);
      onChange?.({ name, source, skipped: false });
    } catch (e) {
      error = errText(M.reasonFromError(e));
    }
    busy = false; draw();
  }
  draw();
}
