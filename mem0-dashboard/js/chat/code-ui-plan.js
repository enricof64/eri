// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Code page: the plan tab and review.
 * Split out of code-ui.js without behaviour change; see code-ui.js.
 */
import * as C from './code.js';
import { M, alive, cfg, codeErr, escHtml, host, later, stream, t } from './code-ui-state.js';
import { isOpen, listen, refreshSession } from './code-ui-open.js';
import { renderHeadline } from './code-ui-session.js';
import { renderComposerState } from './code-ui-live.js';
import { planChip } from './code-ui-home.js';
import { act } from './code-ui-events.js';

// ── plan (§25.16) ───────────────────────────────────────────────────────────
let planTimer = null;
/** Many `plan` events in a row (task after task): one fetch of the documents. */
export function schedulePlan(id) {
  if (planTimer) clearTimeout(planTimer);
  planTimer = later(() => { planTimer = null; loadPlan(id); }, 600);
}

export async function loadPlan(id) {
  if (!isOpen(id)) return;
  const o = M.open;
  o.plan = { ...(o.plan || { docs: null }), loading: true, error: '' };
  renderPlan();
  try {
    const d = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/plan`);
    if (!isOpen(id) || M.open !== o) return;
    o.plan = { loading: false, error: '', docs: d.docs || null, none: false, open: (o.plan && o.plan.open) || {} };
    if (d.plan && !(o.live.plan && Array.isArray(o.live.plan.tasks) && (o.live.plan.revision || 0) > (d.plan.revision || 0))) {
      o.live = { ...o.live, plan: d.plan };
    }
  } catch (e) {
    if (!isOpen(id) || M.open !== o) return;
    const none = e && (e.code === 'code.plan_none' || e.status === 404);
    o.plan = { loading: false, error: none ? '' : codeErr(e), docs: null, none, open: (o.plan && o.plan.open) || {} };
  }
  renderPlan(); renderHeadline(); renderComposerState();
}

const DOC_KEYS = { proposal: 'tab.chat.code.plan.doc.proposal', design: 'tab.chat.code.plan.doc.design',
  tasks: 'tab.chat.code.plan.doc.tasks', specs: 'tab.chat.code.plan.doc.specs' };
const VERIFY_KEYS = { check: 'tab.chat.code.plan.verify.check', validate: 'tab.chat.code.plan.verify.validate',
  review: 'tab.chat.code.plan.verify.review' };

export function renderPlan() {
  if (!alive() || !M.open) return;
  const el = host.querySelector('.code-pane--plan');
  if (!el) return;
  const o = M.open;
  const sm = C.sessionModeOf(o.session, o.live);
  const plan = C.planOf(o.session, o.live);
  const ps = o.plan || {};
  if (!plan || !plan.state) {
    el.innerHTML = `<div class="code-plan"><p class="code-muted">${escHtml(
      ps.loading ? t('tab.chat.loading') : t(C.PLANNED.has(sm) ? 'tab.chat.code.plan.empty' : 'tab.chat.code.plan.none'))}</p>`
      + (ps.error ? `<p class="code-err">${escHtml(ps.error)}</p>` : '') + '</div>';
    return;
  }
  const prog = C.planProgress(plan);
  let html = '<div class="code-plan">'
    + '<div class="code-plan-head">' + planChip(plan.state)
    + (plan.light ? `<span class="code-chip code-chip--idle">${escHtml(t('tab.chat.code.plan.light'))}</span>` : '')
    + `<span class="code-mono code-muted code-plan-change">${escHtml([plan.change,
      plan.revision ? t('tab.chat.code.plan.revision', { n: plan.revision }) : ''].filter(Boolean).join(' · '))}</span></div>`;
  if (prog.total) {
    html += `<div class="code-plan-progress"><span class="code-bar code-bar--plan" role="progressbar" aria-valuemin="0" aria-valuemax="${escHtml(String(prog.total))}"
      aria-valuenow="${escHtml(String(prog.done))}" aria-label="${escHtml(t('tab.chat.code.plan.progress_label'))}"><span style="width:${escHtml(String(prog.pct))}%"></span></span>`
      + `<span class="code-muted">${escHtml(t('tab.chat.code.plan.progress', { done: prog.done, total: prog.total }))}</span></div>`;
  }
  if (plan.error && (plan.error.message || plan.error.code)) {
    const failed = plan.error.task ? t('tab.chat.code.plan.error_task', { task: plan.error.task }) : '';
    html += `<div class="code-callout code-callout--bad" role="alert"><strong>${escHtml(failed || t('tab.chat.code.plan.error'))}</strong>`
      + `<span>${escHtml(plan.error.message || plan.error.code)}</span></div>`;
  }
  if (C.canReview(sm, plan)) html += reviewHtml(o);
  else if (plan.state === 'blocked' || plan.state === 'failed') {
    html += `<p class="code-muted">${escHtml(t(plan.state === 'blocked' ? 'tab.chat.code.plan.blocked_hint' : 'tab.chat.code.plan.failed_hint'))}</p>`;
  } else if (plan.state === 'rejected' || plan.state === 'archived') {
    html += `<p class="code-muted">${escHtml(t(plan.state === 'rejected' ? 'tab.chat.code.plan.rejected_hint' : 'tab.chat.code.plan.archived_hint',
      { name: plan.archived_as || plan.change || '' }))}</p>`;
  }
  const vr = C.verifyRows(plan);
  if (vr.length) {
    html += `<div class="code-plan-verify"><h4>${escHtml(t('tab.chat.code.plan.verify.title'))}</h4>` + vr.map(r => {
      const tone = r.ok === true ? 'ok' : r.ok === false ? 'bad' : 'idle';
      const mark = r.ok === true ? '✓' : r.ok === false ? '✗' : '–';
      return `<details class="code-check code-check--${escHtml(tone)}"${r.ok === false ? ' open' : ''}><summary><span aria-hidden="true">${escHtml(mark)}</span> ${escHtml(
        t(VERIFY_KEYS[r.kind]))}</summary>` + (r.text ? `<pre class="code-pre">${escHtml(r.text.slice(-3000))}</pre>` : '') + '</details>';
    }).join('') + '</div>';
  }
  if (plan.validation && plan.validation.ok === false) {
    html += `<details class="code-check code-check--bad"><summary>${escHtml(t('tab.chat.code.plan.validation_failed'))}</summary>`
      + `<pre class="code-pre">${escHtml(String(plan.validation.output || '').slice(-3000))}</pre></details>`;
  }
  const secs = C.planSections(plan);
  if (secs.length) {
    html += `<div class="code-plan-tasks"><h4>${escHtml(t('tab.chat.code.plan.tasks'))}</h4>` + secs.map(g =>
      (g.section ? `<h5>${escHtml(g.section)}</h5>` : '') + '<ul>' + g.tasks.map(x => {
        const cls = x.done ? 'done' : x.current ? 'current' : 'todo';
        const mark = x.done ? '✓' : x.current ? '' : '○';
        return `<li class="code-task code-task--${escHtml(cls)}"${x.current ? ' aria-current="step"' : ''}>`
          + `<span class="code-task-mark" aria-hidden="true">${escHtml(mark)}</span>`
          + `<span class="code-mono code-task-id">${escHtml(x.id)}</span><span class="code-task-text">${escHtml(x.text)}</span>`
          + (x.current ? `<span class="code-sr">${escHtml(t('tab.chat.code.plan.current'))}</span>` : '')
          + '</li>';
      }).join('') + '</ul>').join('') + '</div>';
  }
  const docs = C.planDocs(ps.docs);
  if (docs.length) {
    const opened = ps.open || {};
    html += `<div class="code-plan-docs"><h4>${escHtml(t('tab.chat.code.plan.docs'))}</h4>` + docs.map(d => {
      const body = d.specs ? d.specs.map(x => `<h5 class="code-mono">${escHtml(x.path)}</h5><div class="chat-md">` + cfg.markdown(x.text) + '</div>').join('')
        : '<div class="chat-md">' + cfg.markdown(d.text) + '</div>';
      const open = d.key in opened ? opened[d.key] : d.key === 'proposal' && plan.state === 'proposed';
      return `<details class="code-doc" data-plan-doc="${escHtml(d.key)}"${open ? ' open' : ''}><summary>${escHtml(t(DOC_KEYS[d.key]))}</summary>` + body + '</details>';
    }).join('') + '</div>';
  } else if (ps.loading) html += `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p>`;
  if (ps.error) html += `<p class="code-err">${escHtml(ps.error)}</p>`;
  el.innerHTML = html + '</div>';
  const ta = el.querySelector('textarea[name="feedback"]');
  if (ta) ta.value = o.reviseText;
}

function reviewHtml(o) {
  const busy = !!o.busy;
  let html = `<div class="code-review" role="group" aria-label="${escHtml(t('tab.chat.code.plan.review_label'))}">`
    + `<p>${escHtml(t('tab.chat.code.plan.review_hint'))}</p><div class="code-finish-row">`
    + `<button type="button" class="btn btn--primary" data-code-act="plan-approve"${busy ? ' disabled' : ''}>${escHtml(t('tab.chat.code.plan.approve'))}</button>`
    + `<button type="button" class="btn" data-code-act="plan-revise" aria-expanded="${escHtml(String(o.reviseOpen))}"${busy ? ' disabled' : ''}>${escHtml(t('tab.chat.code.plan.revise'))}</button>`
    + `<button type="button" class="btn code-stop" data-code-act="plan-reject"${busy ? ' disabled' : ''}>${escHtml(t('tab.chat.code.plan.reject'))}</button></div>`;
  if (o.reviseOpen) {
    html += `<form class="code-revise" data-code-form="revise"><label class="code-field"><span>${escHtml(t('tab.chat.code.plan.feedback'))}</span>
      <textarea name="feedback" rows="4" placeholder="${escHtml(t('tab.chat.code.plan.feedback_hint'))}"></textarea></label>
      <div class="code-finish-row"><button type="button" class="btn" data-code-act="plan-revise-cancel">${escHtml(t('common.cancel'))}</button>
      <button type="submit" class="btn btn--primary"${escHtml(o.reviseText.trim() && !busy ? '' : ' disabled')}>${escHtml(t('tab.chat.code.plan.send_feedback'))}</button></div></form>`;
  }
  return html + '</div>';
}

export function review(action) {
  const o = M.open;
  if (!o) return;
  const body = C.reviewBody(action, action === 'revise' ? o.reviseText : '');
  if (!body) { cfg.toast(t('tab.chat.code.err.plan_feedback')); return; }
  if (action === 'reject' && !window.confirm(t('tab.chat.code.plan.reject_confirm'))) return;
  act('review', async id => {
    const r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/plan/review`, { body });
    if (!isOpen(id)) return;
    if (r && r.plan) M.open.live = { ...M.open.live, plan: { ...r.plan, tasks: r.plan.tasks || (C.planOf(M.open.session, M.open.live) || {}).tasks } };
    if (action === 'revise') { M.open.reviseOpen = false; M.open.reviseText = ''; }
    cfg.toast(t(action === 'approve' ? 'tab.chat.code.plan.approved_toast' : action === 'revise' ? 'tab.chat.code.plan.revise_toast'
      : 'tab.chat.code.plan.rejected_toast'));
    if (action !== 'reject' && !stream) listen(id);
    refreshSession(id);
    loadPlan(id);
  });
}
