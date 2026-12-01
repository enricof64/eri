// SPDX-License-Identifier: AGPL-3.0-only
/**
 * «Sposta in…» dialog (SPEC §57), shared by Sistema → Spazi and the chat's
 * project page: pick the target space, see the dry run (what moves, what
 * stays, what blocks), confirm. The call goes to brain-assist WITHOUT the
 * active-space header: a move is decided by the memberships of both spaces.
 */
import { assist } from './chat/client.js';
import { t } from './i18n.js';
import { escHtml, modal, toast } from './ui.js';
import * as PM from './project-move.js';

const enc = encodeURIComponent;

/**
 * `spaces`: the person's spaces (GET /v1/spaces); `source`: the project's
 * space; `project`: {id, name}. `onDone(target)` after a successful move.
 */
export function openMoveDialog({ spaces, source, project, onDone }) {
  const targets = PM.moveTargets(spaces, source.id);
  if (!targets.length) { toast(t('tab.sistema.spazi.move.no_targets')); return; }
  const name = s => (s.kind === 'personal' ? t('tab.sistema.spazi.move.personal') : s.name || s.id);
  const bk = modal(`
    <h2 id="pm-h">${escHtml(t('tab.sistema.spazi.move.title', { project: project.name || '' }))}</h2>
    <form class="chat-form" data-pm>
      <label class="chat-field"><span>${escHtml(t('tab.sistema.spazi.move.target'))}</span>
        <select name="target">` + targets.map(s => `<option value="${escHtml(s.id)}">${escHtml(name(s))}</option>`).join('')
      + `</select></label>
      <label class="chat-check" data-pm-share hidden><input type="checkbox" name="share">
        ${escHtml(t('tab.sistema.spazi.move.share'))}</label>
      <div data-pm-out class="chat-muted">${escHtml(t('tab.sistema.spazi.move.intro'))}</div>
      <div class="chat-form-actions">
        <span class="chat-grow"></span>
        <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
        <button type="button" class="btn" data-pm-preview>${escHtml(t('tab.sistema.spazi.move.preview'))}</button>
        <button type="button" class="btn" data-pm-close-idle hidden>${escHtml(t('tab.sistema.spazi.move.close_idle_btn'))}</button>
        <button type="submit" class="btn btn--primary" data-pm-go disabled>${escHtml(t('tab.sistema.spazi.move.confirm'))}</button>
      </div>
    </form>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'pm-h');
  const form = bk.querySelector('form');
  const out = bk.querySelector('[data-pm-out]');
  const go = bk.querySelector('[data-pm-go]');
  const closeIdleBtn = bk.querySelector('[data-pm-close-idle]');
  const shareBox = bk.querySelector('[data-pm-share]');
  let preview = null;
  const target = () => targets.find(s => s.id === form.target.value);
  const url = `/v1/spaces/${enc(source.id)}/projects/${enc(project.id)}/move`;
  const fromTo = () => {
    const to = target();
    return to ? t('tab.sistema.spazi.move.from_to', { from: name(source), to: name(to) }) : '';
  };
  const reset = () => {
    preview = null; go.disabled = true; closeIdleBtn.hidden = true;
    shareBox.hidden = !PM.asksShare(source, target());
    const ft = fromTo();
    out.innerHTML = (ft ? `<p>${escHtml(ft)}</p>` : '') + `<p>${escHtml(t('tab.sistema.spazi.move.intro'))}</p>`;
  };
  reset();
  form.target.onchange = reset;
  form.share.onchange = reset;
  bk.querySelector('[data-close]').onclick = () => bk.remove();

  const explain = e => {
    const k = PM.errorKey(e && e.code);
    return k ? t(`tab.sistema.spazi.move.err.${k}`) : t('tab.sistema.spazi.error', { message: (e && (e.message || e.code)) || '?' });
  };

  async function runPreview() {
    out.textContent = t('tab.sistema.spazi.move.loading');
    go.disabled = true;
    try {
      preview = await assist(url, { body: PM.moveBody({ target: form.target.value, share: form.share.checked }),
        space: false });
    } catch (e) { preview = null; out.textContent = explain(e); return; }
    const rows = PM.countRows(preview);
    const blocks = PM.blockerRows(preview);
    const sessions = PM.codeOpenSessions(preview);
    out.innerHTML = (preview.pending ? `<p>${escHtml(t('tab.sistema.spazi.move.pending'))}</p>` : '')
      + `<p>${escHtml(t('tab.sistema.spazi.move.what', { target: name(target()) }))}</p>`
      + (rows.length ? '<ul>' + rows.map(([k, n]) => `<li>${escHtml(
        t(`tab.sistema.spazi.move.count.${k}`, { n: String(n) }))}</li>`).join('') + '</ul>'
        : `<p>${escHtml(t('tab.sistema.spazi.move.nothing'))}</p>`)
      + (PM.asksShare(source, target()) ? `<p class="chat-muted--s">${escHtml(t(form.share.checked
        ? 'tab.sistema.spazi.move.note_shared' : 'tab.sistema.spazi.move.note_private'))}</p>` : '')
      + `<p class="chat-muted--s">${escHtml(t('tab.sistema.spazi.move.note_back'))}</p>`
      + (blocks.length ? `<p><b>${escHtml(t('tab.sistema.spazi.move.blocked'))}</b></p><ul>`
        + blocks.map(([k, n]) => `<li>${escHtml(t(`tab.sistema.spazi.move.block.${k}`, { n: String(n) }))}</li>`).join('')
        + '</ul>' : '')
      + (sessions.length ? '<ul class="chat-muted--s">' + sessions.map(s => `<li>${escHtml(s.title || s.id)}
        · ${escHtml(t(`tab.sistema.spazi.move.status.${s.status}`) || s.status)}</li>`).join('') + '</ul>' : '');
    go.disabled = blocks.length > 0;
    closeIdleBtn.hidden = !(PM.allCloseable(sessions) && blocks.every(([k]) => k === 'code_open'));
  }
  bk.querySelector('[data-pm-preview]').onclick = runPreview;

  async function doMove(closeIdle) {
    go.disabled = true; closeIdleBtn.disabled = true;
    const to = target();
    try {
      await assist(url, { body: PM.moveBody({ target: to.id, dryRun: false, share: form.share.checked,
        planId: preview.pending ? '' : preview.plan_id, closeIdle }), space: false });
    } catch (e) {
      // the project changed, or something now blocks it: show the new preview
      if (e && (e.code === 'move.plan_changed' || e.code === 'move.blocked')) {
        await runPreview();
        toast(explain(e));
        return;
      }
      out.textContent = explain(e);
      return;
    } finally {
      closeIdleBtn.disabled = false;
    }
    bk.remove();
    toast(t('tab.sistema.spazi.move.done', { project: project.name || '', target: name(to) }));
    if (onDone) onDone(to);
  }

  form.onsubmit = async ev => {
    ev.preventDefault();
    if (!preview) return runPreview();
    await doMove(false);
  };
  closeIdleBtn.onclick = () => doMove(true);
  form.target.focus();
}
