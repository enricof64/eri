// SPDX-License-Identifier: MPL-2.0
/**
 * Code page: actions (send, finish, ...) and the DOM event handlers.
 * Split out of code-ui.js without behaviour change; see code-ui.js.
 */
import * as C from './code.js';
import * as CLI from './code-cli.js';
import { sliderOption } from './pick-sliders.js';
import { M, cfg, codeErr, embed, host, inWork, stream, t } from './code-ui-state.js';
import { loadDiff, renderActivity, renderChanges, renderComposerState, renderLive, renderTerminal } from './code-ui-live.js';
import { loadPlan, renderPlan, review } from './code-ui-plan.js';
import { decideCard, detach, isOpen, listen, openInChat, refreshApprovals, refreshSession, repaint } from './code-ui-open.js';
import { refresh, render, stopIo } from './code-ui.js';
import { changeAdvisor, changeModel, compactNow, renderCodeModeChip, renderFiles, renderHeadline, renderModelChips, revokeNet, switchCodeMode } from './code-ui-session.js';
import { answerCliRequest, changeCliMode, deleteCli, openCli, revokeCliMachine, sendCliControl, sendCliRemote, stopCliLive } from './code-ui-cli.js';
import { loadMaint, runGc } from './code-ui-home.js';
import { cleanForks, create, formValid, openNewProjectDialog, startNew, toggleForks } from './code-ui-new.js';
import { PREFIX as PICK, pin as pinModel } from './code-ui-picker.js';

export const forgeName = id => (id === 'github' ? 'GitHub' : id === 'forgejo' ? 'Forgejo' : id);

// ── actions ─────────────────────────────────────────────────────────────────
export async function act(name, fn) {
  const o = M.open;
  if (!o || o.busy) return;
  o.busy = name; renderComposerState(); renderChanges(); renderPlan();
  try { await fn(o.session.id); } catch (e) { cfg.toast(codeErr(e)); }
  if (M.open === o) { o.busy = ''; renderComposerState(); renderChanges(); renderPlan(); }
}

/**
 * `!<command>` (SPEC §27.10): the owner's own keystroke in `text` IS the
 * authorization — runs at once on the server, no phone approval, same
 * execution path as host_exec. `text` here is always the literal composer
 * value `send()` was just called with (see its own doc comment); nothing
 * else ever reaches this function.
 */
function directExec(o, command) {
  if (!C.directExecAllowed(o.session)) {
    cfg.toast(t('tab.chat.code.err.direct_exec_space'));
    return;
  }
  act('direct-exec', async id => {
    const ta = host && host.querySelector('.code-composer textarea');
    if (ta) ta.value = '';
    const r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/direct-exec`, { body: { command } });
    cfg.toast((r && (r.output || r.error)) ? String(r.output || r.error).slice(0, 4000) : t('tab.chat.code.direct_exec_ok'));
  });
}

/**
 * The composer's only entry point (the Code page's own form/Enter handlers
 * below, and `embedSend` from the unified chat's `.chat-input` — SPEC §91):
 * `text` is always the literal value of a textarea at the moment the person
 * pressed Enter or submitted the form, never model output, a quoted message
 * or anything replayed from history. A LEADING `!` means «run this on the
 * server directly» (`directExec`, SPEC §27.10) instead of «send this to the
 * model» — identical in spirit to Claude Code's own `!` convention.
 */
export function send(text) {
  const o = M.open;
  const v = String(text || '').trim();
  if (!o || !v) return;
  const cmd = C.directExecCommand(v);
  if (cmd !== null) { directExec(o, cmd); return; }
  const delivery = C.isActive(o.session, o.live) ? 'follow_up' : 'prompt';
  act('message', async id => {
    await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/message`, { body: { text: v, delivery } });
    if (o.session.awaiting_first_message) {
      // the first message is the task: it also titles the session
      o.session = { ...o.session, awaiting_first_message: false, title: v.split('\n')[0].slice(0, 80) };
    }
    const ta = host && host.querySelector('.code-composer textarea');
    if (ta) ta.value = '';
    if (!stream) listen(id);
  });
}

function finish(action, connectionId) {
  const s = M.open.session;
  const k = {
    keep: s.mode === 'direct' ? 'tab.chat.code.keep_direct_confirm' : 'tab.chat.code.keep_confirm',
    discard: 'tab.chat.code.discard_confirm', pr: 'tab.chat.code.pr_confirm', publish: 'tab.chat.code.publish_confirm',
  }[action];
  if (!window.confirm(t(k, { repo: s.path || '' }))) return;
  act(action, async id => {
    const body = { action };
    if (connectionId) body.connection_id = connectionId;
    if (action === 'publish') { body.repo_name = s.path; body.private = true; }
    const r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/finish`, { body });
    if (r && r.status === 'approval_pending') {
      M.open.prPending = true;
      M.open.finishKey = action;
      cfg.toast(t('tab.chat.code.pr_requested'));
      await refreshSession(id);
      refreshApprovals(id);
    } else {
      cfg.toast(t(action === 'discard' ? 'tab.chat.code.discarded' : 'tab.chat.code.kept'));
      refreshSession(id);
    }
  });
}

export function goHome() {
  if (embed) { const leave = embed.onLeave; detach(); if (leave) leave(); return; }
  stopIo();
  M.page = 'home'; M.open = null; M.form = null;
  render(); refresh();
}

// ── the model picker (the chat's own: code-ui-picker.js) ─────────────────────
/** The model choices the open picker lists (its target is `M.picker.id`). */
function pickerChoices() {
  const id = M.picker && M.picker.id;
  if (id === 'session') return C.codeModelChoices(M.codeModels, 'executor');
  return M.form ? C.codeModelChoices(M.form.models, id === 'planner' ? 'planner' : 'executor') : [];
}

function repaintPicker() {
  if (M.page === 'new') render(); else renderModelChips();
}

function closePicker() {
  if (!M.picker) return;
  M.picker = null; M.pickerMore = false;
  repaintPicker();
}

/** A pick of a model in the picker: the session changes between prompts (paid ones confirmed), the form takes it. */
function pickModel(key) {
  const id = M.picker && M.picker.id;
  M.picker = null; M.pickerMore = false;
  if (id === 'session') { renderModelChips(); changeModel({ dataset: { codeModelPick: '' }, value: key }); return; }
  onChange({ target: { tagName: 'SELECT', name: id, value: key, dataset: {} } });
}

/** A step of the reasoning slider inside the picker (the sheet stays open). */
function pickReasoning(el) {
  const id = M.picker && M.picker.id;
  if (id === 'session') { changeModel(el); return; }
  const f = M.form;
  if (!f) return;
  const role = id === 'planner' ? 'planner' : 'executor';
  const ch = C.codeModelChoices(f.models, role).find(m => m.id === (role === 'planner' ? f.planner : f.executor));
  const option = sliderOption(el);
  if (role === 'planner') f.planReasoning = C.reasoningOf(ch, option); else f.execReasoning = C.reasoningOf(ch, option);
  render();
}

function onPickerClick(x) {
  const open = x.closest('[data-code-act="mp-open"]');
  if (open) {
    const id = open.dataset.mp;
    M.picker = M.picker && M.picker.id === id ? null : { id };
    M.pickerMore = false;
    repaintPicker();
    return true;
  }
  const a = x.closest('[data-act^="' + PICK + '"]');
  if (!a) return false;
  switch (a.dataset.act.slice(PICK.length)) {
    case 'pop-close': closePicker(); break;
    case 'model-more': M.pickerMore = !M.pickerMore; repaintPicker(); break;
    case 'model-pin': pinModel(a.dataset.key || '', pickerChoices(), repaintPicker); break;
    case 'model-pick': pickModel(a.dataset.key || ''); break;
    default: break;
  }
  return true;
}

export function onClick(e) {
  const x = e.target;
  if (onPickerClick(x)) return;
  if (M.open && M.open.ctxOpen && !x.closest('.code-ctx')) { M.open.ctxOpen = false; renderHeadline(); }
  const cliOpen = x.closest('[data-code-cli-open]');
  if (cliOpen) { openCli(cliOpen.dataset.codeCliOpen); return; }
  if (x.closest('[data-code-cli-back]')) { M.page = 'home'; M.cli = null; stopCliLive(); render(); return; }
  if (x.closest('[data-code-cli-del]')) { deleteCli(); return; }
  if (x.closest('[data-code-cli-revoke]')) { revokeCliMachine(); return; }
  if (x.closest('[data-code-cli-stop]')) { sendCliControl(CLI.interruptBody(M.cli.session.id, CLI.newNonce()), 'tab.chat.code.cli.remote.stopped'); return; }
  const ans = x.closest('[data-code-cli-answer]');
  if (ans) { answerCliRequest(ans.dataset.id, ans.dataset.codeCliAnswer); return; }
  const open = x.closest('[data-code-open]');
  if (open) { openInChat(open.dataset.codeOpen); return; }
  // 19/12: Approve / Deny on this screen — first the explicit confirmation, then the decision
  const ap = x.closest('[data-code-appr]');
  if (ap && M.open && e.isTrusted !== false) { M.open.apprConfirm = { id: ap.dataset.id, decision: ap.dataset.codeAppr }; renderActivity(); return; }
  if (x.closest('[data-code-appr-cancel]') && M.open) { M.open.apprConfirm = null; renderActivity(); return; }
  const apc = x.closest('[data-code-appr-confirm]');
  if (apc && M.open && e.isTrusted !== false) { decideCard(apc.dataset.id, apc.dataset.codeApprConfirm); return; }
  const tab = x.closest('[data-code-tab]');
  if (tab && M.open && embed) {
    const k = tab.dataset.codeTab;
    M.open.tab = M.open.tab === k ? 'activity' : k;
    renderHeadline(); repaint();
    if (M.open.tab === 'changes') loadDiff();
    if (M.open.tab === 'plan' && !M.open.plan) loadPlan(M.open.session.id);
    return;
  }
  if (tab && M.open) {
    const sess = host.querySelector('.code-sess');
    const k = tab.dataset.codeTab;
    if (sess && sess.classList.contains('code-sess--wide')) { M.open.side = k; M.open.sideUser = true; sess.setAttribute('data-side', k); }
    else { M.open.tab = k; sess?.setAttribute('data-pane', k); }
    renderHeadline();
    if (k === 'changes') loadDiff();
    if (k === 'plan' && !M.open.plan) loadPlan(M.open.session.id);
    if (k === 'files') renderFiles();
    return;
  }
  const b = x.closest('[data-code-act]');
  if (!b) return;
  switch (b.dataset.codeAct) {
    case 'refresh': refresh(); break;
    case 'maint': if (M.maint) { M.maint = null; render(); } else loadMaint(); break;
    case 'gc': runGc(); break;
    case 'forks': toggleForks(b.dataset.project); break;
    case 'fork-clean': cleanForks(b.dataset.project, b.dataset.fork); break;
    case 'fork-clean-all': cleanForks(b.dataset.project, null); break;
    case 'new-project': openNewProjectDialog(); break;
    case 'new': startNew(); break;
    case 'mode-confirm-cancel': if (M.form) { M.form.confirmMode = false; render(); } break;
    case 'mode-confirm-ok': create(true); break;
    case 'codemode-menu':
      M.open.codeModeMenu = !M.open.codeModeMenu;
      renderCodeModeChip();
      host.querySelector('.code-modemenu-item')?.focus();
      break;
    case 'codemode-set': switchCodeMode(b.dataset.codemode); break;
    case 'ctx-ring':
      M.open.ctxOpen = !M.open.ctxOpen;
      renderHeadline();
      host.querySelector('.ctx-pop-btn')?.focus();
      break;
    case 'compact': compactNow(); break;
    case 'net-revoke': revokeNet(); break;
    case 'plan-approve': review('approve'); break;
    case 'plan-reject': review('reject'); break;
    case 'plan-revise':
      M.open.reviseOpen = !M.open.reviseOpen; renderPlan();
      if (M.open.reviseOpen) host.querySelector('.code-revise textarea')?.focus();
      break;
    case 'plan-revise-cancel': M.open.reviseOpen = false; M.open.reviseText = ''; renderPlan(); break;
    case 'home': goHome(); break;
    case 'term': M.open.termOpen = !M.open.termOpen; renderTerminal(); break;
    case 'live': M.open.liveOpen = !M.open.liveOpen; renderLive(); break;
    case 'abort': act('abort', id => cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/abort`, { body: {} })); break;
    case 'resume': act('resume', async id => {
      await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/resume`, { body: {} });
      if (!stream) listen(id);
    }); break;
    case 'diff': loadDiff(); break;
    case 'check':
      M.open.checking = true; renderChanges();
      act('check', async id => {
        try {
          const r = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/check`, { body: {} });
          if (isOpen(id)) M.open.live = { ...M.open.live, check: r };
        } finally {
          if (isOpen(id)) { M.open.checking = false; renderActivity(); }
        }
      });
      break;
    case 'keep': finish('keep'); break;
    case 'discard': finish('discard'); break;
    case 'forge': finish(b.dataset.forgeAction, b.dataset.conn || null); break;
    case 'merge':
      act('merge', async id => {
        try {
          await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/merge`, { body: {} });
          cfg.toast(t('tab.chat.code.prs.merge_requested'));
        } catch (e) {
          const msg = e && e.message ? String(e.message) : codeErr(e);
          cfg.toast(msg);
        }
      });
      break;
    case 'extend':
      act('extend', async id => {
        try {
          await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}/extend`, { body: {} });
          cfg.toast(t('tab.chat.code.extended'));
          refreshSession(id);
        } catch (e) {
          cfg.toast(codeErr(e));
        }
      });
      break;
    case 'ticket': {
      const s = M.open.session;
      import('../work/ticket-ui.js').then(m => m.openTicket({ sid: s.space_id, ref: s.ticket_id, members: [], projects: [] }));
      break;
    }
    case 'visibility':
      // SPEC §55.3: its author or an owner/admin of the space; the chat follows
      act('visibility', async id => {
        const want = M.open.session.visibility === 'private' ? 'project' : 'private';
        const s = await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}`, { method: 'PATCH', body: { visibility: want } });
        M.open.session = { ...M.open.session, ...s, visibility: s.visibility || want };
        render();
      });
      break;
    case 'delete':
      if (!window.confirm(t('tab.chat.code.delete_confirm'))) return;
      act('delete', async id => {
        await cfg.assist(`/v1/code/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' });
        M.sessions = M.sessions.filter(s => s.id !== id);
        goHome();
      });
      break;
    default: break;
  }
}

export function onInput(e) {
  const f = M.form;
  const el = e.target;
  if (M.open && el.name === 'feedback' && el.closest('[data-code-form="revise"]')) {
    M.open.reviseText = el.value;
    const btn = host.querySelector('[data-code-form="revise"] button[type="submit"]');
    if (btn) btn.disabled = !el.value.trim() || !!M.open.busy;
    return;
  }
  if (!f || !el.closest('[data-code-form="new"]')) return;
  if (el.name === 'task') f.task = el.value;
  else if (el.name === 'check') f.check = el.value;
  else if (el.name === 'slug') { f.slug = C.slugify(el.value) || el.value.toLowerCase(); }
  else return;
  const btn = host.querySelector('[data-code-form="new"] button[type="submit"]');
  if (btn) btn.disabled = !formValid(f);
}

export function onChange(e) {
  if (e.target && e.target.matches && e.target.matches('[data-code-cli-mode]')) { changeCliMode(e.target); return; }
  const f = M.form;
  const el = e.target;
  if (el.dataset && el.dataset.act === PICK + 'effort-slide' && M.picker) { pickReasoning(el); return; }
  if (el.dataset && el.dataset.maintDel && M.maint) {
    if (el.checked) M.maint.selected.add(el.dataset.maintDel); else M.maint.selected.delete(el.dataset.maintDel);
    render();
    return;
  }
  if (f && el.name === 'openspec_init') { f.openspecInit = el.checked; render(); return; }
  if (f && el.name === 'plan_tasks') { f.planTasks = el.checked; render(); return; }
  if (f && ['SELECT', 'INPUT'].includes(el.tagName) && ['executor', 'planner', 'executor_reasoning', 'planner_reasoning'].includes(el.name)) {
    const value = el.type === 'range' ? sliderOption(el) : el.value;      // the reasoning slider: the option, not its position
    // SPEC §125: a new model starts from its own reasoning default
    const role = el.name.startsWith('planner') ? 'planner' : 'executor';
    const ch = C.codeModelChoices(f.models, role).find(m => m.id === (el.name === role ? value : role === 'planner' ? f.planner : f.executor));
    if (el.name === 'executor') { f.executor = value; f.execReasoning = C.startOption(ch); }
    else if (el.name === 'planner') { f.planner = value; f.planReasoning = C.startOption(ch); }
    else if (role === 'executor') f.execReasoning = C.reasoningOf(ch, value);
    else f.planReasoning = C.reasoningOf(ch, value);
    render();
    return;
  }
  if (el.dataset && el.dataset.codeAdvisorPick !== undefined && M.open) {
    changeAdvisor(el);
    return;
  }
  if (el.dataset && (el.dataset.codeModelPick !== undefined || el.dataset.codeReasonPick !== undefined || el.dataset.act === 'code-reason-slide') && M.open) {
    changeModel(el);
    return;
  }
  if (!f || el.type !== 'radio') return;
  if (el.name === 'codemode') { f.codeMode = C.CODE_MODES.includes(el.value) ? el.value : 'classic'; f.confirmMode = false; }
  else if (el.name === 'workspace') f.mode = el.value;
  else if (el.name === 'project') {
    f.project = el.value;
    f.pickProject = false;
    const p = f.projects.find(x => x.path === el.value);
    if (p && !p.git && f.mode === 'worktree' && !inWork()) f.mode = 'direct';
    if (p && p.git && f.mode === 'direct') f.mode = 'worktree';
  } else if (el.name === 'visibility') f.visibility = el.value === 'private' ? 'private' : 'project';
  else if (el.name === 'executor') f.executor = value;
  else if (el.name === 'planner') f.planner = value;
  else return;
  if (!C.modeAvailable(f.codeMode, f.mode)) f.codeMode = 'classic';
  render();
}

export function onSubmit(e) {
  const form = e.target.closest('[data-code-form]');
  if (!form) return;
  e.preventDefault();
  if (form.dataset.codeForm === 'new') create();
  else if (form.dataset.codeForm === 'revise') review('revise');
  else if (form.dataset.codeForm === 'message') send(form.querySelector('textarea').value);
  else if (form.dataset.codeForm === 'cli-remote') sendCliRemote(form);
}

export function onKey(e) {
  const ta = e.target;
  if (e.key === 'Escape') {
    if (M.picker) { closePicker(); return; }
    if (M.form && M.form.confirmAuto) { M.form.confirmAuto = false; render(); return; }
    if (M.open && M.open.ctxOpen) {
      M.open.ctxOpen = false; renderHeadline();
      host.querySelector('[data-code-act="ctx-ring"]')?.focus();
      return;
    }
    if (M.open && M.open.permMenu) {
      M.open.permMenu = false; renderModelChips();
      host.querySelector('[data-code-act="perm-menu"]')?.focus();
      return;
    }
    if (M.open && M.open.modeMenu) {
      M.open.modeMenu = false; renderHeadline(); renderModeMenu();
      host.querySelector('[data-code-act="mode-menu"]')?.focus();
      return;
    }
  }
  if (e.key === 'Enter' && !e.shiftKey && ta.matches && ta.matches('.code-composer textarea')) {
    e.preventDefault();
    send(ta.value);
  }
}

/** Remembers which diff files are open across re-renders. */
export function onToggle(e) {
  const d = e.target;
  if (M.open && M.open.plan && d.matches && d.matches('[data-plan-doc]')) {
    M.open.plan.open = { ...(M.open.plan.open || {}), [d.dataset.planDoc]: d.open };
    return;
  }
  if (!M.open || !M.open.diff || !d.matches || !d.matches('[data-code-file]')) return;
  M.open.diff.open = { ...(M.open.diff.open || {}), [d.dataset.codeFile]: d.open };
}
