// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Code page: the new-session form and its creation.
 * Split out of code-ui.js without behaviour change; see code-ui.js.
 */
import * as A from './artifacts.js';
import * as C from './code.js';
import { stepSliderHtml } from './pick-sliders.js';
import * as NP from './new-project.js';
import { menuHtml } from './model-menu.js';
import { costPerMtok, priceLine } from './models.js';
import * as F from './forks.js';
import { M, accessOf, alive, cfg, codeErr, escHtml, host, inWork, lang, t } from './code-ui-state.js';
import { refresh, render } from './code-ui.js';
import { openInChat } from './code-ui-open.js';
import { CODE_MODE_HELP, CODE_MODE_TITLE } from './code-ui-home.js';

// ── new session ─────────────────────────────────────────────────────────────
function newForm() {
  return { loading: true, error: '', projects: [], models: [], mode: 'worktree', project: null, slug: '', visibility: 'project',
    executor: null, execReasoning: null, planner: '', planReasoning: null, task: '', check: '', creating: false,
    codeMode: 'classic', planTasks: false, openspecInit: false, confirmMode: false };
}

/** «Nuova sessione» on [project], branching from [base] (a fork's branch, SPEC §87). */
export async function startNewOn(project, base) {
  await startNew();
  const f = M.form;
  if (!f || !f.projects.some(p => p.path === project)) return;
  f.project = project; f.mode = 'worktree';
  f.base = /^[A-Za-z0-9._\/-]{1,100}$/.test(base || '') ? base : '';
  if (alive() && M.page === 'new') render();
}

/**
 * SPEC §147: «Manda a ERI Code» from an artifact — the form with [task] as the
 * first message, [artifact] sent to the session (its read_artifact may read
 * it) and the folder of [projectId] picked; none found: the person picks it.
 */
export async function startNewFor({ projectId = '', task = '', artifact = null } = {}) {
  await startNew();
  const f = M.form;
  if (!f || f.error) return;
  f.task = String(task || '');
  const id = A.artifactId(artifact && artifact.id);
  f.artifact = id ? { id, title: String((artifact && artifact.title) || '') } : null;
  let path = A.folderFor(f.projects, projectId, null);
  if (!path && projectId) {
    try {
      path = A.folderFor(f.projects, projectId,
        await cfg.assist(`/v1/code/projects/${encodeURIComponent(projectId)}/checkout`));
    } catch { path = null; }
  }
  f.project = path;
  f.pickProject = !path;
  if (path) {
    const p = f.projects.find(x => x.path === path);
    f.mode = p && !p.git && !inWork() ? 'direct' : 'worktree';
  }
  if (alive() && M.page === 'new') render();
}

export async function startNew() {
  M.page = 'new'; M.form = newForm(); render();
  try {
    const [p, m] = await Promise.all([cfg.assist('/v1/code/projects?details=true'), cfg.assist('/v1/code/models')]);
    const f = M.form;
    if (!f) return;
    f.projects = p.results || [];
    f.models = m.results || [];
    const first = f.projects[0];
    f.project = first ? first.path : null;
    if (first && !first.git && !inWork()) f.mode = 'direct';
    M.codeModels = m;
    // SPEC §125: a default pointing at a thinking variant selects its base + the variant's reasoning
    const execs = C.codeModelChoices(f.models, 'executor');
    const def = C.resolveStoredChoice(f.models, (m.defaults || {}).code_executor);
    const ch = (def && execs.find(x => x.id === def.model)) || execs.find(x => x.available) || null;
    f.executor = ch ? ch.id : null;
    f.execReasoning = ch ? C.reasoningOf(ch, def && def.model === ch.id ? def.reasoning : null) : null;
    f.loading = false;
  } catch (e) {
    const a = accessOf(e);
    if (a) M.access = a;
    if (M.form) { M.form.loading = false; M.form.error = codeErr(e); }
  }
  if (alive() && M.page === 'new') render();
}

/** Open the «Nuovo progetto» dialog for creating a new project. */
export function openNewProjectDialog() {
  NP.openNewProjectDialog({
    spaceId: null,  // personal context
    onDone: (result) => {
      if (result && result.session_id) {
        openInChat(result.session_id);
      } else if (result) {
        refresh();
      }
    },
    toast: cfg.toast,
    t,
    escHtml,
    assist: cfg.assist,
  });
}

const formProject = f => (f.mode === 'new' ? null : f.projects.find(x => x.path === f.project) || null);

export function formValid(f) {
  // no task needed: an empty session opens ready, the first message is written in it (SPEC §28.5)
  if (f.creating) return false;
  if (!C.modeReady(f, formProject(f))) return false;
  if (f.mode === 'new') return C.validSlug(f.slug);
  const p = formProject(f);
  return !!p && (f.mode !== 'worktree' || p.git);
}

/** Code mode picker + warnings + OpenSpec consent / note (§25.16). */
function codeModeHtml(f) {
  const sel = formProject(f);
  let html = `<fieldset class="code-fs code-modes"><legend>${escHtml(t('tab.chat.code.codemode.label'))}</legend>`
    + C.CODE_MODES.map(m => {
      const ok = C.modeAvailable(m, f.mode);
      const help = ok ? t(CODE_MODE_HELP[m]) : t('tab.chat.code.codemode.needs_git');
      return radio('codemode', m, f.codeMode === m, t(CODE_MODE_TITLE[m]), help, ok ? '' : 'disabled')
        .replace('class="code-choice', `class="code-choice code-choice--${m}${ok ? '' : ' code-choice--off'}`);
    }).join('');
  // Plan mode: show checkbox for plan_tasks, show OpenSpec consent/note
  if (f.codeMode === 'plan') {
    html += `<label class="code-consent"><input type="checkbox" name="plan_tasks"${f.planTasks ? ' checked' : ''}>
      <span>${escHtml(t('tab.chat.code.mode.plan_tasks'))}</span></label>`;
    if (C.openspecConsentNeeded(f.codeMode, f.mode, sel)) {
      html += `<label class="code-consent"><input type="checkbox" name="openspec_init"${f.openspecInit ? ' checked' : ''}>
        <span>${escHtml(t('tab.chat.code.mode.openspec_consent'))}</span></label>`;
    }
    const note = C.openspecNote(f.codeMode, f.mode, sel);
    if (note) html += `<p class="code-muted">${escHtml(t('tab.chat.code.mode.openspec_note', { n: note.specs }))}</p>`;
  }
  // Semi-auto and full-auto: show warning
  if (C.AUTO_MODES.has(f.codeMode)) {
    html += `<p class="code-callout code-callout--warn" role="note">${escHtml(t('tab.chat.code.mode.auto_warning'))}</p>`;
    if (f.codeMode === 'full_auto') {
      html += `<p class="code-callout code-callout--warn" role="note">${escHtml(t('tab.chat.code.mode.full_auto_text'))}</p>`;
    }
  }
  return html + '</fieldset>';
}

/** The confirm step semi_auto/full_auto need before the session is created. */
function modeConfirmDialogHtml(mode) {
  const isFullAuto = mode === 'full_auto';
  const titleKey = isFullAuto ? 'tab.chat.code.mode.full_auto_confirm_title' : 'tab.chat.code.mode.semi_auto_confirm_title';
  const descKey = isFullAuto ? 'tab.chat.code.mode.full_auto_warning' : 'tab.chat.code.mode.semi_auto_warning';
  const bodyKey = isFullAuto ? 'tab.chat.code.mode.full_auto_confirm_body' : 'tab.chat.code.mode.semi_auto_confirm_body';
  return `<div class="code-dialog-back"><div class="code-dialog" role="alertdialog" aria-modal="true" aria-labelledby="code-mode-confirm-title" aria-describedby="code-mode-confirm-desc">
    <h3 id="code-mode-confirm-title">${escHtml(t(titleKey))}</h3>
    <p id="code-mode-confirm-desc">${escHtml(t(descKey))}</p>
    <p class="code-muted">${escHtml(t(bodyKey))}</p>
    <div class="code-finish-row"><button type="button" class="btn" data-code-act="mode-confirm-cancel">${escHtml(t('common.cancel'))}</button>
      <button type="button" class="btn btn--primary code-btn-warn" data-code-act="mode-confirm-ok">${escHtml(t('tab.chat.code.mode.confirm_ok'))}</button></div>
  </div></div>`;
}

function radio(name, value, checked, title, detail, extra = '') {
  return `<label class="code-choice${checked ? ' on' : ''}"><input type="radio" name="${escHtml(name)}" value="${escHtml(value)}"`
    + (checked ? ' checked' : '') + (extra ? ' ' + extra : '') + `>
    <span><strong>${escHtml(title)}</strong>${detail ? `<small>${escHtml(detail)}</small>` : ''}</span></label>`;
}

/**
 * The reasoning slider of a choice ('' = the choice has no reasoning): the shared stepped slider (pick-sliders.js), the same
 * control as the chat's model picker. `name` = the form field (new session) or '' (the session bar finds it by `act`).
 */
export function reasoningSliderHtml(choice, option, { name = '', act = '', disabled = false, title = '', compact = true } = {}) {
  if (!choice || !choice.caps || !choice.caps.options.length) return '';
  const cur = C.reasoningOf(choice, option);
  const recommended = C.startOption(choice);      // the model's own start (SPEC §125)
  return stepSliderHtml({ id: act || name, act, name, title: title || t('tab.chat.reason_select.label'), options: choice.caps.options,
    labels: choice.caps.options.map(o => C.reasoningText(o, t, choice.caps.details)), current: cur, fallback: recommended,
    recommended, recLabel: t('tab.chat.pick.recommended'), disabled, compact });
}

/** New session (SPEC §125): one model select («none» first for the planner) + the reasoning select. */
function modelFieldHtml(name, legend, choices, value, reasoning, none, detail, help = '') {
  const cur = choices.find(m => m.id === value) || null;
  // SPEC §197: the model's own name and a coloured tag of where it runs (the same menu as the chat's)
  const menu = menuHtml({
    attr: 'form:' + name, current: value || '', label: legend, down: true, t, escHtml,
    options: (none !== null ? [{ key: '', label: none, location: null, available: true }] : [])
      .concat(choices.map(m => ({ key: m.id, label: m.label, location: m.location, available: m.available, price: priceLine(m, lang(), t) }))),
  });
  const reasonHtml = reasoningSliderHtml(cur, reasoning, { name: name + '_reasoning', compact: false });
  const more = [detail(cur), help].filter(Boolean).join(' · ');
  return `<fieldset class="code-fs"><legend>${escHtml(legend)}</legend><div class="code-modelpick">`
    + menu
    + '</div>' + reasonHtml
    + (more ? `<small class="code-muted">${escHtml(more)}</small>` : '') + '</fieldset>';
}

export function renderNew() {
  const f = M.form;
  const head = cfg.pageHead(t('tab.chat.code.new'),
    `<button type="button" class="btn chat-page-btn" data-code-act="home">${escHtml(t('common.cancel'))}</button>`);
  if (f.loading) { host.innerHTML = head + `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p>`; return; }
  // a work space: a project's repository in a worktree, nothing else (SPEC §55.2)
  const modes = inWork() ? [['worktree', 'tab.chat.code.mode.worktree', 'tab.chat.code.mode.worktree_help']]
    : [['worktree', 'tab.chat.code.mode.worktree', 'tab.chat.code.mode.worktree_help'],
      ['new', 'tab.chat.code.mode.new', 'tab.chat.code.mode.new_help'],
      ['direct', 'tab.chat.code.mode.direct', 'tab.chat.code.mode.direct_help']];
  const sel = f.projects.find(x => x.path === f.project);
  const projects = f.mode === 'new'
    ? `<label class="code-field"><span>${escHtml(t('tab.chat.code.slug'))}</span>
        <input type="text" name="slug" value="${escHtml(f.slug)}" maxlength="63" class="code-mono" autocomplete="off">
        <small>${escHtml(t('tab.chat.code.slug_help'))}</small></label>`
    : `<fieldset class="code-fs"><legend>${escHtml(t('tab.chat.code.project'))}</legend>`
      + (f.projects.length ? f.projects.map(p => radio('project', p.path, p.path === f.project,
        p.project && p.project.name ? `${p.project.name} · ${p.path}` : p.path,
        !p.git ? t('tab.chat.code.project_folder')
          : p.dirty ? t('tab.chat.code.project_dirty', { branch: p.branch || '?' }) : t('tab.chat.code.project_git', { branch: p.branch || '?' }))
        + forksBoxHtml(p))
        .join('') : `<p class="code-muted">${escHtml(t(inWork() ? 'tab.chat.code.work_no_projects' : 'tab.chat.code.no_projects'))}</p>`)
      + (f.mode === 'worktree' && sel && !sel.git ? `<p class="code-err">${escHtml(t('tab.chat.code.mode.needs_git'))}</p>` : '')
      + (f.base && f.mode === 'worktree' ? `<p class="code-muted">${escHtml(t('tab.chat.code.forks.base', { branch: f.base }))}</p>` : '')
      + '</fieldset>';
  // SPEC §125: the chat's compact picker — «label · tag» per base model, then its reasoning selector
  const execs = C.codeModelChoices(f.models, 'executor');
  const plans = C.codeModelChoices(f.models, 'planner');
  const detail = m => {
    if (!m) return '';
    const c = m.paid ? costPerMtok(m.cost, lang()) : null;
    return [c ? t('tab.chat.code.cost_mtok', c) : '',
      m.available === false ? t('tab.chat.code.unavailable', { why: m.reason || '' }) : ''].filter(Boolean).join(' · ');
  };
  const valid = formValid(f);
  const notes = [f.executor, f.planner].filter(Boolean).map(id => f.models.find(m => m.id === id && m.paid)).filter(Boolean)
    .map(m => `<p class="code-warn">${escHtml(m.cost_note || t('tab.chat.code.paid_note'))}</p>`).join('');
  host.innerHTML = head + `<form class="code-form" data-code-form="new">`
    + (f.error ? `<p class="code-err">${escHtml(f.error)}</p>` : '')
    + (f.artifact ? `<p class="code-callout" role="note">${escHtml(t('tab.chat.code.artifact_sent', { title: f.artifact.title || f.artifact.id }))}`
      + (f.pickProject ? ' ' + escHtml(t('tab.chat.code.artifact_pick_project')) : '') + '</p>' : '')
    + codeModeHtml(f)
    + `<fieldset class="code-fs"><legend>${escHtml(t('tab.chat.code.workspace.label'))}</legend>`
    + modes.map(([v, k, h]) => radio('workspace', v, f.mode === v, t(k), t(h))).join('') + '</fieldset>'
    + projects
    + (inWork() ? `<fieldset class="code-fs"><legend>${escHtml(t('tab.chat.space.visibility'))}</legend>`
      + radio('visibility', 'project', f.visibility !== 'private', t('tab.chat.space.vis_project'), t('tab.chat.code.vis_project_help'))
      + radio('visibility', 'private', f.visibility === 'private', t('tab.chat.space.vis_private'), t('tab.chat.code.vis_private_help'))
      + '</fieldset>' : '')
    + modelFieldHtml('executor', t('tab.chat.code.model'), execs, f.executor, f.execReasoning, null, detail)
    + modelFieldHtml('planner', t('tab.chat.code.planner'), plans, f.planner, f.planReasoning, t('tab.chat.code.planner_none'), detail,
      f.planner ? '' : t('tab.chat.code.planner_none_help'))
    + notes
    + `<label class="code-field"><span>${escHtml(t('tab.chat.code.first_message'))}</span>
        <textarea name="task" rows="3" placeholder="${escHtml(t('tab.chat.code.task_hint'))}">${escHtml(f.task)}</textarea>
        <small>${escHtml(t('tab.chat.code.first_message_help'))}</small></label>
      <label class="code-field"><span>${escHtml(t('tab.chat.code.check_cmd'))}</span>
        <input type="text" name="check" value="${escHtml(f.check)}" class="code-mono" autocomplete="off" placeholder="pytest -q">
        <small>${escHtml(t('tab.chat.code.check_cmd_help'))}</small></label>
      <div class="code-actions"><button class="btn btn--primary" type="submit"${valid ? '' : ' disabled'}>${escHtml(
        t(f.creating ? 'tab.chat.loading' : C.AUTO_MODES.has(f.codeMode) ? 'tab.chat.code.mode.start_auto'
          : f.mode === 'direct' ? 'tab.chat.code.start_direct'
            : f.task.trim() ? 'tab.chat.code.start' : 'tab.chat.code.open_session'))}</button></div>
    </form>` + (f.confirmMode ? modeConfirmDialogHtml(f.codeMode) : '');
  if (f.confirmMode) host.querySelector('[data-code-act="mode-confirm-cancel"]')?.focus();
}

// ── local forks of a project (SPEC §86) ─────────────────────────────────────
/** Under a main project of the picker: «N fork attivi», tap to see them. */
function forksBoxHtml(p) {
  if (!p.forks) return '';
  const st = M.forks[p.path] || {};
  let bodyHtml = '';
  if (st.open) {
    bodyHtml = st.loading ? `<p class="code-muted">${escHtml(t('tab.chat.loading'))}</p>`
      : st.error ? `<p class="code-err">${escHtml(st.error)}</p>`
        : F.listHtml(st.data, { t, escHtml, attr: 'data-code-act', project: p.path, canClean: !st.busy });
    if (st.result) bodyHtml += `<p class="code-muted" role="status">${escHtml(st.result)}</p>`;
  }
  return `<div class="fork-box"><button type="button" class="code-chip fork-chip" data-code-act="forks" data-project="${escHtml(p.path)}"
    aria-expanded="${st.open ? 'true' : 'false'}">${escHtml(t('tab.chat.code.forks.chip', { count: p.forks }))}</button>${bodyHtml}</div>`;
}

async function loadForks(path, fresh = false) {
  const st = M.forks[path] || (M.forks[path] = {});
  st.loading = !st.data; st.error = '';
  if (alive() && M.page === 'new') render();
  try {
    st.data = await cfg.assist(`/v1/code/forks?project=${encodeURIComponent(path)}${fresh ? '&fresh=true' : ''}`);
  } catch (e) { st.error = codeErr(e); }
  st.loading = false;
  if (alive() && M.page === 'new') render();
}

export function toggleForks(path) {
  const st = M.forks[path] || (M.forks[path] = {});
  st.open = !st.open; st.result = '';
  if (st.open && !st.data) loadForks(path); else render();
}

export async function cleanForks(path, fork) {
  const st = M.forks[path];
  if (!st || st.busy) return;
  const n = fork ? 1 : F.counts(st.data && st.data.forks).cleanable;
  if (!n || !window.confirm(F.confirmText(t, n))) return;
  st.busy = true; st.result = ''; render();
  try {
    const r = F.result(await cfg.assist('/v1/code/forks/cleanup', { body: F.cleanBody(path, fork ? [fork] : []) }));
    st.result = t('tab.chat.code.forks.done', r);
  } catch (e) { st.result = codeErr(e); }
  st.busy = false;
  await loadForks(path, true);
}

export async function create(confirmed = false) {
  const f = M.form;
  if (!f || !formValid(f)) return;
  // Auto modes: a confirm step first; `confirmed` is sent only after it
  if (C.AUTO_MODES.has(f.codeMode) && !confirmed) { f.confirmMode = true; render(); return; }
  f.confirmMode = false;
  f.creating = true; f.error = ''; render();
  const ex = C.codeModelChoices(f.models, 'executor').find(m => m.id === f.executor);
  const pl = f.planner ? C.codeModelChoices(f.models, 'planner').find(m => m.id === f.planner) : null;
  const body = { mode: f.mode, task: f.task.trim(), model: f.executor || undefined, planner_model: f.planner || undefined,
    // SPEC §125: an option of that model's reasoning selector (omitted for a model without one)
    reasoning: C.reasoningOf(ex, f.execReasoning) || undefined, planner_reasoning: C.reasoningOf(pl, f.planReasoning) || undefined,
    check: f.check.trim() || undefined, ...C.modeFields(f, formProject(f), confirmed) };
  if (f.mode === 'new') body.slug = f.slug; else body.path = f.project;
  if (f.base && f.mode === 'worktree') body.base = f.base;
  if (f.artifact && A.artifactId(f.artifact.id)) body.artifact_id = f.artifact.id;   // SPEC §147
  if (inWork()) {
    // the project of the folder (SPEC §55.2) and who sees the session
    const p = formProject(f);
    if (p && p.project_id) body.project_id = p.project_id;
    body.visibility = f.visibility === 'private' ? 'private' : 'project';
  }
  try {
    const s = await cfg.assist('/v1/code/sessions', { body });
    M.form = null;
    M.sessions = [s].concat(M.sessions.filter(x => x.id !== s.id));
    openInChat(s.id, s);
    // Full-auto starts in Semi-auto until the phone approval (SPEC §25.22)
    if (s.full_auto && s.full_auto.status === 'approval_pending') cfg.toast(t('tab.chat.code.mode.full_auto_pending'));
    else if (s.full_auto && s.full_auto.status === 'unavailable') {
      cfg.toast(t('tab.chat.code.mode.full_auto_unavailable', { reason: String(s.full_auto.reason || '') }));
    }
  } catch (e) {
    if (M.form) { M.form.creating = false; M.form.error = codeErr(e); }
    render();
  }
}
