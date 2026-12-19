// SPDX-License-Identifier: MPL-2.0
/**
 * Code page: live activity, banner, terminal, diff and finish bar of a session.
 * Split out of code-ui.js without behaviour change; see code-ui.js.
 */
import * as C from './code.js';
import { mountCodeSecrets } from './code-secret-ui.js';
import { queriSvg } from './queri.js';
import { orb } from '../orb-ui.js';
import { M, access, alive, cfg, codeErr, embed, escHtml, host, liveTimer, set_liveTimer, t } from './code-ui-state.js';
import { isOpen, repaint } from './code-ui-open.js';
import { CODE_MODE_TITLE, errorText, queueText } from './code-ui-home.js';
import { renderModelChips } from './code-ui-session.js';
import { forgeName } from './code-ui-events.js';

const OUTCOME_KEYS = {
  aborted: 'tab.chat.code.outcome.aborted', timeout: 'tab.chat.code.outcome.timeout', stall: 'tab.chat.code.outcome.stall',
  loop: 'tab.chat.code.outcome.loop', budget: 'tab.chat.code.outcome.budget', interrupted: 'tab.chat.code.outcome.interrupted',
  cap: 'tab.chat.code.outcome.cap', paused: 'tab.chat.code.outcome.paused',
};

export function renderActivity() {
  if (!alive() || !M.open) return;
  if (embed) { repaint(); renderTerminal(); return; }
  const log = host.querySelector('.code-log');
  if (!log) return;
  const o = M.open;
  const stick = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  const active = C.isActive(o.session, o.live);
  let html = '';
  if (o.loading) html += `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p>`;
  else html += bannerHtml(o);
  if (!o.loading && !o.live.turns.length && o.session.status === 'pending_approval') {
    html += `<p class="code-muted">${escHtml(t('tab.chat.code.direct_waiting'))}</p>`;
  }
  o.live.turns.forEach((tn, i) => {
    html += '<div class="code-turn">';
    // SPEC §90.3: the person's message is a prompt line, not ERI Chat's bubble
    if (tn.user !== null) html += `<div class="code-user"><span class="code-prompt" aria-hidden="true">❯</span><span>${escHtml(tn.user)}</span></div>`;
    html += cfg.stepsHtml(tn.steps, `code-${o.session.id}-${i}`);
    if (tn.checkpoints && tn.checkpoints.length) {
      html += '<div class="code-checkpoints">' + tn.checkpoints.map(c => `<span class="code-chip code-chip--${escHtml(c.error ? 'bad' : 'idle')} code-mono"`
        + ` title="${escHtml(c.error || t('tab.chat.code.plan.checkpoint_hint'))}">${escHtml(t('tab.chat.code.plan.checkpoint', { what: C.checkpointText(c) }))}</span>`).join('') + '</div>';
    }
    if (tn.text.trim()) {
      // streaming: plain text; finished: the chat's Markdown renderer (it escapes)
      html += tn.outcome === null ? `<div class="code-text">${escHtml(tn.text)}</div>`
        : '<div class="chat-md">' + cfg.markdown(tn.text) + '</div>';
    }
    if (tn.outcome === null && i === o.live.turns.length - 1 && active && !tn.text.trim() && !o.live.activity) {
      html += `<div class="chat-step chat-step--running" role="status">${escHtml(t('tab.chat.steps.thinking'))}</div>`;
    }
    html += outcomeHtml(tn) + riskyHtml(tn);
    html += '</div>';
  });
  html += tailHtml(o);
  log.innerHTML = html;
  mountCodeSecrets(log, { assist: cfg.assist, t });     // design §13.2: the project-secret card, kept alive across repaints
  if (stick) log.scrollTop = log.scrollHeight;
  renderTerminal();
}

/** The risky actions a turn ran (SPEC §25.22): a collapsed «Azioni rischiose (N)». */
export function riskyHtml(tn) {
  const sum = C.riskySummary(tn.risky);
  if (!sum) return '';
  const rows = sum.rows.map(([cat, ...rest]) => `<li>${escHtml([t(cat), ...rest].join(' — '))}</li>`).join('');
  return `<details class="code-summary code-risky"><summary>${escHtml(t('tab.chat.code.risky.label', { count: sum.count }))}`
    + '</summary><ul>' + rows + '</ul></details>';
}

/** How a turn ended, when it is worth a line (SPEC §25). */
export function outcomeHtml(tn) {
  if (!C.outcomeShown(tn.outcome)) return '';
  const soft = ['loop', 'budget', 'aborted', 'interrupted', 'cap', 'paused'].includes(tn.outcome);
  const why = tn.errorCode && C.errorKey(tn.errorCode) ? t(C.errorKey(tn.errorCode)) : tn.error || '';
  return `<div class="code-outcome code-outcome--${soft ? 'warn' : 'bad'}">${escHtml(
    [t(OUTCOME_KEYS[tn.outcome] || 'tab.chat.code.outcome.error'), why].filter(Boolean).join(' — '))}</div>`;
}

/** After the turns: approvals, the queue, the session's error, resume, summary, check, the end. */
export function tailHtml(o) {
  const active = C.isActive(o.session, o.live);
  let html = '';
  for (const k of C.pendingKeys(o.session, o.live, o.prPending && o.finishKey)) html += approvalHtml(k);
  for (const c of o.extraCards || []) html += cardHtml(c);
  for (const sc of o.live.secrets || []) html += `<div class="code-secret-slot" data-sid="${escHtml(o.session.id)}" data-rid="${escHtml(sc.request_id)}"`
    + ` data-name="${escHtml(sc.name)}" data-purpose="${escHtml(sc.purpose)}" data-project="${escHtml(sc.project)}"></div>`;
  const q = C.queueView(o.session, o.live);
  if (q && !o.live.activity) html += `<p class="code-muted">${escHtml(queueText(q))}</p>`;
  const last = o.live.turns[o.live.turns.length - 1];
  if (!active && o.session.error && o.session.error.code && !(last && (last.errorCode || last.error))) {
    html += `<div class="code-outcome code-outcome--bad">${escHtml(errorText(o.session.error))}</div>`;
  }
  if (C.canResume(o.session, o.live)) {
    html += `<p class="code-muted">${escHtml(t('tab.chat.code.resume_hint'))}</p>`;
    if (embed) html += `<button type="button" class="btn" data-code-act="resume"${o.busy ? ' disabled' : ''}>${escHtml(t('tab.chat.code.resume'))}</button>`;
  }
  if (C.isParked(o.session, o.live)) html += `<p class="code-muted code-parked">${escHtml(t('tab.chat.code.parked'))}</p>`;
  if (o.session.summary && !active) {
    html += `<details class="code-summary"><summary>${escHtml(t('tab.chat.code.summary'))}</summary><div class="chat-md">`
      + cfg.markdown(String(o.session.summary)) + '</div></details>';
  }
  if (o.live.check) html += checkHtml(o.live.check);
  if (o.live.finished) html += finishedHtml(o.live.finished, o.session.pr_url);
  return html;
}

// ── QuERI banner and the live activity line (SPEC §90) ─────────────────────

/** The welcome banner at the top of every session, like a CLI splash. */
export function bannerHtml(o) {
  const f = C.bannerFacts(o.session, t, o.live);
  const line = (k, v, dot) => `<div class="code-banner-row"><span class="code-banner-k">${escHtml(t(`tab.chat.code.banner.${k}`))}</span>`
    + (dot ? `<span class="code-banner-dot code-banner-dot--${escHtml(dot)}" aria-hidden="true"></span>` : '')
    + `<span class="code-banner-v">${escHtml(v)}</span></div>`;
  const sm = C.sessionModeOf(o.session, o.live);
  const perm = C.permOf(o.session, o.live);
  const access = [t(f.fullAccess ? 'tab.chat.code.banner.access_full' : 'tab.chat.code.banner.access_sandbox')]
    .concat(f.hostTools ? [t('tab.chat.code.banner.access_server')] : [])
    .concat(f.net === 'on' ? [t('tab.chat.code.banner.net_on')] : f.net === 'guarded' ? [t('tab.chat.code.banner.net_guarded')] : [])
    .join(' ');
  // SPEC §138.2: «Revoca internet» — no approval, it only takes power away
  const revoke = f.net === 'on' ? `<div class="code-banner-row"><button type="button" class="btn btn-sm" data-code-act="net-revoke">`
    + `${escHtml(t('tab.chat.code.banner.net_revoke'))}</button></div>` : '';
  return '<section class="code-banner" aria-label="ERI Code">' + queriSvg()
    + `<div class="code-banner-body"><div class="code-banner-head"><strong>ERI Code</strong><span>${escHtml(t('tab.chat.code.banner.hello'))}</span></div>`
    + line('project', f.project)
    + line('model', [f.model, f.planner ? t('tab.chat.code.banner.planner', { model: f.planner }) : null].filter(Boolean).join(' · '))
    + line('mode', t(CODE_MODE_TITLE[sm]))
    + line('access', access, f.fullAccess || f.hostTools ? 'warn' : 'ok') + revoke
    + '</div></section>';
}

function actText(x) {
  if (typeof x === 'string') return x;
  if (x.key === 'ahead_first') {
    const who = x.params.who || t('tab.chat.code.activity.other_session');
    return t('tab.chat.code.activity.ahead_first', { who: `${who} (${t(`tab.chat.code.activity.${x.params.running ? 'running' : 'waiting'}`)})` });
  }
  if (x.key === 'turns') return t('tab.chat.code.activity.turns', { count: x.params.n, n: x.params.n });
  return t(`tab.chat.code.activity.${x.key}`, x.params);
}

/** The live line above the terminal: orb · phase · seconds · numbers; details on click. */
export function renderLive() {
  if (!alive() || !M.open) return;
  const el = host.querySelector('.code-live');
  if (!el) return;
  const o = M.open;
  const a = C.isActive(o.session, o.live) ? o.live.activity : null;
  const v = a ? C.activityView(a, Date.now()) : null;
  if (!v) {
    el.hidden = true;
    if (liveTimer) { clearInterval(liveTimer); set_liveTimer(null); }
    return;
  }
  el.hidden = false;
  if (!el.querySelector('.code-live-row')) {
    // built once: the orb's canvas keeps animating while the texts change
    el.innerHTML = `<button type="button" class="code-live-row" data-code-act="live" aria-expanded="false">${orb(24, { nohalo: true, core: 0.62 })}`
      + '<span class="code-live-main"><span class="code-live-title" role="status" aria-live="polite"></span><span class="code-live-time code-mono"></span>'
      + '<span class="code-live-nums code-mono"></span></span></button>'
      + `<ul class="code-live-steps code-mono" aria-label="${escHtml(t('tab.chat.code.activity.steps'))}" hidden></ul>`
      + '<div class="code-live-details code-mono" hidden></div>';
  }
  el.querySelector('eri-orb').setAttribute('mode', v.orb);
  el.querySelector('.code-live-title').textContent = actText(v.title);
  el.querySelector('.code-live-time').textContent = v.elapsed;
  el.querySelector('.code-live-nums').textContent = v.numbers.map(actText).join(' · ');
  // SPEC §195: what a long reasoning is working on, as it goes (redrawn only when the lines change)
  const steps = el.querySelector('.code-live-steps');
  const key = v.lines.join('\n');
  if (steps.dataset.key !== key) {
    steps.dataset.key = key;
    steps.innerHTML = v.lines.map(x => `<li>${escHtml(x)}</li>`).join('');
  }
  steps.hidden = !v.lines.length;
  const det = el.querySelector('.code-live-details');
  el.querySelector('.code-live-row').setAttribute('aria-expanded', String(!!o.liveOpen));
  det.hidden = !o.liveOpen;
  if (o.liveOpen) {
    const rows = [];
    const l = a.llm || {};
    const model = [l.model, l.upstream && l.upstream !== l.model ? l.upstream : null].filter(Boolean).join(' → ');
    if (model) rows.push([t('tab.chat.code.activity.model'), model]);
    if (l.last) rows.push([t('tab.chat.code.activity.last_call'), C.lastCallText(l.last)]);
    const u = o.live.usage || o.session.usage;
    if (u && u.llm_calls) {
      rows.push([t('tab.chat.code.activity.session'), `↑${C.fmtTok(u.input)} ↓${C.fmtTok(u.output)}`
        + (u.cache_read ? ` · cache ${C.fmtTok(u.cache_read)}` : '') + ` · ${t('tab.chat.code.activity.calls', { count: u.llm_calls, n: u.llm_calls })}`]);
    }
    (a.ahead || []).forEach((h, i) => rows.push([i ? '' : t('tab.chat.code.activity.ahead'),
      `${h.own && h.title ? `«${h.title}»` : t('tab.chat.code.activity.other_session')} (${t(`tab.chat.code.activity.${h.state === 'running' ? 'running' : 'waiting'}`)})`]));
    if (a.error) rows.push([t('tab.chat.code.activity.error'), String(a.error)]);
    det.innerHTML = rows.map(([k, val]) => `<div><span class="code-banner-k">${escHtml(k)}</span><span>${escHtml(val)}</span></div>`).join('');
  }
  if (!liveTimer) set_liveTimer(setInterval(() => { if (alive() && M.open) renderLive(); else { clearInterval(liveTimer); set_liveTimer(null); } }, 1000));
}

function approvalHtml(k) {
  const o = M.open;
  const v = o.approvals[k] || { state: 'preparing' };
  const p = o.live.pending.find(x => x.request_id === k);
  const title = k === C.START ? t('tab.chat.code.approval.start', { path: o.session.path || '' })
    : k === C.PR ? t('tab.chat.code.approval.pr', { branch: o.session.branch || '' })
      : k === C.PUBLISH ? t('tab.chat.code.approval.publish', { repo: o.session.path || '' })
      : C.isAdvisorOffer(p) ? t('tab.chat.code.approval.advisor_crash', { reason: p.reason })
        : t('tab.chat.code.approval.tool', { reason: p ? p.reason : '?' });
  if (v.state === 'approvable') return cardHtml(v.card, title, p && p.args ? p.args : '');
  const state = v.state === 'preparing' ? t('tab.chat.code.approval.preparing')
    : v.state === 'waiting' ? t('tab.chat.code.approval.waiting')
      : t(v.status === 'denied' ? 'tab.chat.code.approval.denied' : v.status === 'expired' ? 'tab.chat.code.approval.expired'
        : v.status === 'approved' || v.status === 'executed' ? 'tab.chat.code.approval.approved' : 'tab.chat.code.approval.cancelled');
  return `<div class="code-approval" role="status"><strong>${escHtml(title)}</strong>`
    + (C.isAdvisorOffer(p) ? `<small>${escHtml(t('tab.chat.code.approval.advisor_crash_consent', { model: advisorModelLabel() }))}</small>`
      : p && p.args ? `<code class="code-mono">${escHtml(p.args)}</code>` : '')
    + (k === C.START ? `<small>${escHtml(t('tab.chat.code.approval.start_why'))}</small>` : '')
    + (p && p.net_session ? `<small>${escHtml(t('tab.chat.code.approval.net_hint'))}</small>` : '')
    + `<span class="code-approval-state${v.state === 'waiting' ? ' code-pulse' : ''}">${escHtml(state)}</span></div>`;
}

/**
 * 19/12: a request this login may decide (the server sent the nonce): what is asked, with Approve / Deny.
 * The click opens an explicit confirmation repeating the action and its parameters from the SERVER's
 * fields (SPEC §26.3 rule 4); only that second click decides. The phone keeps it in its list too.
 */
function cardHtml(c, title = '', args = '') {
  const o = M.open;
  const confirm = o.apprConfirm && o.apprConfirm.id === c.id ? o.apprConfirm.decision : '';
  const head = title || c.title || c.text;
  let html = `<div class="code-approval" role="group" data-approval-id="${escHtml(c.id)}"><strong>${escHtml(head)}</strong>`
    + (c.body && c.body !== head ? `<small>${escHtml(c.body)}</small>` : '')
    + (args ? `<code class="code-mono">${escHtml(args)}</code>` : c.paramsText ? `<pre class="code-mono">${escHtml(c.paramsText)}</pre>` : '');
  if (confirm) {
    html += `<p>${escHtml(t('tab.chat.approval.confirm.title'))}</p><p><strong>${escHtml(c.text || head)}</strong></p>`
      + `<div class="code-actions"><button type="button" class="btn" data-code-appr-cancel="1">${escHtml(t('tab.chat.approval.confirm.cancel'))}</button>`
      + `<button type="button" class="btn${confirm === 'approve' ? ' btn--primary' : ''}" data-code-appr-confirm="${escHtml(confirm)}" data-id="${escHtml(c.id)}">`
      + `${escHtml(t(confirm === 'approve' ? 'tab.chat.approval.confirm.approve' : 'tab.chat.approval.confirm.deny'))}</button></div>`;
  } else {
    html += `<div class="code-actions"><button type="button" class="btn" data-code-appr="deny" data-id="${escHtml(c.id)}">${escHtml(t('tab.chat.approval.deny'))}</button>`
      + `<button type="button" class="btn btn--primary" data-code-appr="approve" data-id="${escHtml(c.id)}">${escHtml(t('tab.chat.approval.approve'))}</button></div>`;
  }
  return html + '</div>';
}

/** SPEC §203: the model the crash offer will use: the one picked in the advisor menu, else «an API model of yours»
 *  (the phone's card names the one chosen among the person's own). */
function advisorModelLabel() {
  const adv = (M.open && M.open.session && M.open.session.advisor) || {};
  return adv.label || adv.model || t('tab.chat.code.approval.advisor_crash_any');
}

function checkHtml(c) {
  const ok = c.ok === true;
  return `<details class="code-check code-check--${ok ? 'ok' : 'bad'}"${ok ? '' : ' open'}><summary>${escHtml(
    t(ok ? 'tab.chat.code.check_ok' : 'tab.chat.code.check_failed', { rc: c.rc ?? 0 }))}</summary>`
    + `<pre class="code-pre">${escHtml(String(c.output || '').slice(-3000))}</pre></details>`;
}

function finishedHtml(f, prUrl) {
  const k = f.action === 'discard' ? 'tab.chat.code.finished.discard' : f.action === 'pr' ? 'tab.chat.code.finished.pr'
    : f.action === 'publish' ? 'tab.chat.code.finished.publish' : 'tab.chat.code.finished.keep';
  const url = f.pr_url || prUrl;
  return `<div class="code-finished"><strong>${escHtml(t(k))}</strong>`
    + `<span class="code-mono code-muted">${escHtml([f.branch, (f.commit || '').slice(0, 10)].filter(Boolean).join(' · '))}</span>`
    + (url && /^https?:\/\//.test(url) ? `<a href="${escHtml(url)}" target="_blank" rel="noopener">${escHtml(t('tab.chat.code.open_pr'))}</a>` : '')
    + '</div>';
}

export function renderTerminal() {
  const el = host.querySelector('.code-term');
  if (!el) return;
  const terms = M.open.live.terminals;
  if (!terms.length) { el.innerHTML = ''; return; }
  const last = terms[terms.length - 1];
  const open = M.open.termOpen;
  el.innerHTML = `<button type="button" class="code-term-bar" data-code-act="term" aria-expanded="${String(open)}">`
    + `<span class="code-mono">$ ${escHtml(last.command || 'bash')}</span><span class="code-muted">${escHtml(
      t(open ? 'tab.chat.code.terminal_hide' : 'tab.chat.code.terminal_show'))}</span></button>`
    + (open ? '<pre class="code-pre code-term-out">' + terms.slice(-6).map(x =>
      `<span class="code-term-cmd">$ ${escHtml(x.command || 'bash')}</span>\n${escHtml(x.text.trimEnd() || '…')}`).join('\n\n') + '</pre>' : '');
  const pre = el.querySelector('.code-term-out');
  if (pre) pre.scrollTop = pre.scrollHeight;
}

export function renderComposerState() {
  if (!alive() || !M.open) return;
  if (embed) { repaint(); return; }
  const form = host.querySelector('.code-composer');
  if (!form) return;
  const o = M.open;
  const st = C.effectiveStatus(o.session, o.live);
  const closed = C.CLOSED.has(st) || st === 'pending_approval';
  form.hidden = closed;
  const active = C.isActive(o.session, o.live);
  const canResume = C.canResume(o.session, o.live);
  form.querySelector('[data-code-act="abort"]').hidden = !active;
  form.querySelector('[data-code-act="resume"]').hidden = !canResume;
  const ta = form.querySelector('textarea');
  const plan = C.planOf(o.session, o.live);
  // SPEC §28.5: opened empty — the environment is ready, the first message starts the work
  const ready = C.awaitingFirstMessage(o.session, o.live) && !closed;
  const note = host.querySelector('.code-ready');
  if (note) {
    note.hidden = !ready;
    note.textContent = ready ? t('tab.chat.code.ready', { where: [o.session.repo || o.session.path, o.session.branch].filter(Boolean).join(' · ') }) : '';
  }
  // Paused banner: show when status is paused or last turn outcome is paused
  const pausedEl = host.querySelector('.code-paused');
  const isPaused = o.live.status === 'paused' || (o.live.turns[o.live.turns.length - 1]?.outcome === 'paused');
  if (pausedEl) {
    pausedEl.hidden = !isPaused;
    if (isPaused) {
      const lastTurn = o.live.turns[o.live.turns.length - 1] || {};
      const errorMsg = lastTurn.error || 'Paused';
      pausedEl.innerHTML = `<strong>${escHtml(t('tab.chat.code.paused', { error: errorMsg }))}</strong>
        <button type="button" class="btn btn-sm" data-code-act="resume">${escHtml(t('tab.chat.code.resume'))}</button>`;
    }
  }
  ta.placeholder = t(ready ? 'tab.chat.code.first_message_hint' : active ? 'tab.chat.code.steer_hint'
    : plan && plan.state === 'proposed' ? 'tab.chat.code.plan.message_proposed'
      : plan && (plan.state === 'blocked' || plan.state === 'failed') ? 'tab.chat.code.plan.message_blocked'
        : 'tab.chat.code.message_hint');
  form.querySelectorAll('button').forEach(b => { b.disabled = !!o.busy; });
  renderModelChips();
}

// ── changes ─────────────────────────────────────────────────────────────────
export async function loadDiff() {
  const o = M.open;
  if (!o) return;
  const id = o.session.id;
  o.diff = { ...(o.diff || { files: [] }), loading: true, error: '' };
  renderChanges();
  try {
    const d = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/diff`);
    if (!isOpen(id)) return;
    M.open.diff = { loading: false, files: C.parseDiff(d.diff), truncated: !!d.truncated, error: '', open: (o.diff && o.diff.open) || {} };
  } catch (e) {
    if (!isOpen(id)) return;
    M.open.diff = { loading: false, files: [], truncated: false, error: codeErr(e), open: {} };
  }
  renderChanges();
}

export function renderChanges() {
  if (!alive() || !M.open) return;
  const el = host.querySelector('.code-pane--changes');
  if (!el) return;
  const o = M.open;
  const s = o.session;
  const d = o.diff || { loading: true, files: [] };
  const st = C.effectiveStatus(s, o.live);
  const active = C.isActive(s, o.live);
  const closed = C.CLOSED.has(st);
  const add = d.files.reduce((n, f) => n + f.added, 0);
  const del = d.files.reduce((n, f) => n + f.removed, 0);
  let html = `<div class="code-diff-head"><strong>${escHtml(t('tab.chat.code.diff_summary', { files: d.files.length, add, del }))}</strong>
    <button type="button" class="btn" data-code-act="diff">${escHtml(t('tab.chat.code.refresh'))}</button></div>`
    + `<button type="button" class="btn code-wide" data-code-act="check"${s.check && !active && !o.checking && !closed ? '' : ' disabled'}>${escHtml(
      o.checking ? t('tab.chat.loading') : s.check ? t('tab.chat.code.run_check', { cmd: s.check }) : t('tab.chat.code.run_check_none'))}</button>`;
  if (o.live.check) html += checkHtml(o.live.check);
  if (d.truncated) html += `<p class="code-warn">${escHtml(t('tab.chat.code.diff_truncated'))}</p>`;
  if (d.error) html += `<p class="code-err">${escHtml(d.error)}</p>`;
  if (d.loading && !d.files.length) html += `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p>`;
  else if (!d.files.length && !d.error) html += `<p class="code-muted">${escHtml(t('tab.chat.code.diff_empty'))}</p>`;
  html += d.files.map((f, i) => diffFileHtml(f, i, d.open || {})).join('');
  html += finishBarHtml(o, st, active, closed);
  el.innerHTML = html;
}

function diffFileHtml(f, i, openMap) {
  const open = f.path in openMap ? openMap[f.path] : f.lines.length <= 80;
  const rows = f.lines.map(l => {
    const no = l.kind === 'del' ? l.oldNo : l.newNo;
    const sign = l.kind === 'add' ? '+' : l.kind === 'del' ? '-' : l.kind === 'ctx' ? ' ' : '';
    return `<div class="code-dl code-dl--${escHtml(l.kind)}"><span class="code-dl-no">${escHtml(no === undefined || no === null ? '' : String(no))}</span>`
      + `<span class="code-dl-tx">${escHtml(sign + l.text)}</span></div>`;
  }).join('');
  return `<details class="code-file" data-code-file="${escHtml(f.path)}"${open ? ' open' : ''}><summary>`
    + `<span class="code-file-st code-file-st--${escHtml(f.status)}">${escHtml(f.status.slice(0, 1).toUpperCase())}</span>`
    + `<span class="code-mono code-file-path">${escHtml(f.path)}</span>`
    + `<span class="code-add">+${escHtml(String(f.added))}</span><span class="code-del">−${escHtml(String(f.removed))}</span></summary>`
    + (f.binary ? `<p class="code-muted">${escHtml(t('tab.chat.code.diff_binary'))}</p>` : '')
    + '<div class="code-diff">' + rows + '</div>'
    + (f.hidden ? `<p class="code-muted">${escHtml(t('tab.chat.code.diff_hidden', { n: f.hidden }))}</p>` : '')
    + '</details>';
}

function finishBarHtml(o, st, active, closed) {
  if (closed) return '';
  const action = C.forgeAction(o.session.mode);
  const targets = action && C.offers(o.caps, o.session.mode, action) ? C.forgeTargets(o.caps, action) : [];
  const can = !active && st !== 'pending_approval' && o.session.status !== 'error' && !o.busy && !o.prPending;
  const why = o.prPending ? t('tab.chat.code.pr_waiting')
    : active ? t('tab.chat.code.finish_running')
      : !action ? t('tab.chat.code.pr_only_branch')
        : o.caps && !targets.length ? t('tab.chat.code.pr_no_forge') : '';
  const label = action === C.PUBLISH ? 'tab.chat.code.publish' : 'tab.chat.code.pr';
  let forgeButtons = '';
  if (action) {
    forgeButtons = targets.length > 1
      ? targets.map(x => `<button type="button" class="btn" data-code-act="forge" data-forge-action="${escHtml(action)}" data-conn="${escHtml(x.id)}"${can ? '' : ' disabled'}>${escHtml(
        t('tab.chat.code.forge_to', { what: t(label), where: [forgeName(x.provider), x.label || x.login].filter(Boolean).join(' · ') }))}</button>`).join('')
      : `<button type="button" class="btn" data-code-act="forge" data-forge-action="${escHtml(action)}" data-conn="${escHtml(targets[0] ? targets[0].id : '')}"${
        can && targets.length ? '' : ' disabled'}>${escHtml(t(label))}</button>`;
  }
  return `<div class="code-finish"><div class="code-finish-row">`
    + `<button type="button" class="btn btn--primary" data-code-act="keep"${can ? '' : ' disabled'}>${escHtml(t('tab.chat.code.keep'))}</button>`
    + `<button type="button" class="btn" data-code-act="discard"${can ? '' : ' disabled'}>${escHtml(t('tab.chat.code.discard'))}</button>`
    + forgeButtons + '</div>'
    + (why ? `<p class="code-muted">${escHtml(why)}</p>` : '') + '</div>';
}
