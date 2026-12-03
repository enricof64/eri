// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Sistema → Spazi (SPEC §56, design spaces-and-work §7.1, §3.1–§3.5).
 *
 * The person's spaces and, for a work space: its members (existing accounts,
 * role, whole space or some projects, ERI Code), its projects, the forge
 * connections it uses (a LINK to a saved connection, never a copy of the
 * token, SPEC §54.7) — plus the person's own preferences about work (the
 * morning brief, the scope of new skills) and, for a server administrator,
 * the install setting «admins can read every space» (SPEC §49.2).
 *
 * Every call here addresses a space by its id in the path and goes WITHOUT
 * the active-space header: these are the person's settings, and the admin
 * setting is reached outside every work space (SPEC §50.2).
 *
 * «Sposta in…» (SPEC §57) moves a project — a personal one from «Progetti
 * personali», a work one from its space — to another space the person
 * administers, after a dry run (project-move-ui.js).
 *
 * Guests (external restricted accounts with per-invite limits) are Phase 4:
 * the server refuses the role today (`space.role_unavailable`), so the page
 * says so instead of offering it.
 */
import { api, errMessage } from '../api.js';
import { assist } from '../chat/client.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { reloadSpaces, spaceName } from '../spaces.js';
import { showTab } from '../app.js';
import * as M from './spazi-model.js';
import * as GH from './github-connect-model.js';
import * as PM from '../project-move.js';
import { openMoveDialog } from '../project-move-ui.js';
import * as NP from '../chat/new-project.js';

let host = null;
let me = null;
// Lavoro → Altro shows ONE work space's administration (members, projects,
// forge links) with this module's own handlers: `focus` is that space.
let focus = '';
let sel = '';                 // the work space whose details are open
let all = [];                 // the person's spaces (for «Sposta in…»)

const enc = encodeURIComponent;
const sect = (title, body) =>
  `<div class="settings-section"><div class="settings-title">${escHtml(title)}</div>` + body + '</div>';
const note = text => `<div class="settings-note">${escHtml(text)}</div>`;
const errText = e => errMessage(e) || (e && e.message) || '';

export async function renderSpazi(el, who) {
  if (!el) return;
  host = el; me = who || me; focus = '';
  let d;
  try { d = await api('/v1/spaces', { space: false }); } catch (e) {
    el.innerHTML = sect(t('tab.sistema.spazi.title'), note(errText(e)));
    return;
  }
  const list = M.sortSpaces(d.spaces);
  all = list;
  const work = list.filter(s => s.kind === 'work');
  if (sel && !work.some(s => s.id === sel)) sel = '';
  if (!sel && work.length) sel = work[0].id;
  const space = work.find(s => s.id === sel) || null;

  el.innerHTML = '<div data-sp="list"></div><div data-sp="personal"></div><div data-sp="detail"></div>'
    + '<div data-sp="prefs"></div><div data-sp="admin"></div>';
  el.querySelector('[data-sp="list"]').innerHTML = listHtml(list, d.enabled);
  const mine = list.find(s => s.kind === 'personal');
  if (d.enabled && mine && PM.canMove(list, mine.id)) await renderPersonal(el.querySelector('[data-sp="personal"]'), mine);
  if (space) await renderDetail(el.querySelector('[data-sp="detail"]'), space);
  await renderPrefs(el.querySelector('[data-sp="prefs"]'));
  if (me && me.is_admin) await renderAdmin(el.querySelector('[data-sp="admin"]'));
  el.onclick = onClick;
  // «some projects»: the project boxes appear with the choice
  el.onchange = e => {
    if (e.target.name === 'scope') {
      const box = e.target.closest('[data-sp-member], [data-sp-invite]');
      const p = box && box.querySelector('[data-sp-projects]');
      if (p) p.hidden = e.target.value !== 'selected';
    } else if (e.target.dataset.spPref) onPrefChange(e);
  };
}

/**
 * Lavoro → Altro: name, members and invitations, projects and the forge
 * connections of one work space, with the same rules as Sistema → Spazi.
 */
export async function renderSpaceAdmin(el, spaceId, who) {
  if (!el) return;
  host = el; me = who || me; focus = spaceId; sel = spaceId;
  let d;
  try { d = await api('/v1/spaces', { space: false }); } catch (e) {
    el.innerHTML = sect(t('tab.sistema.spazi.title'), note(errText(e)));
    return;
  }
  all = M.sortSpaces(d.spaces);
  const space = all.find(s => s.id === spaceId && s.kind === 'work');
  if (!space) { el.innerHTML = note(t('tab.sistema.spazi.no_projects')); return; }
  el.innerHTML = '<div data-sp="detail"></div>';
  await renderDetail(el.querySelector('[data-sp="detail"]'), space);
  el.onclick = onClick;
  el.onchange = e => {
    if (e.target.name === 'scope') {
      const box = e.target.closest('[data-sp-member], [data-sp-invite]');
      const p = box && box.querySelector('[data-sp-projects]');
      if (p) p.hidden = e.target.value !== 'selected';
    }
  };
}

const rerender = () => (focus && host && !host.querySelector('[data-sp="list"]')
  ? renderSpaceAdmin(host, focus, me) : renderSpazi(host, me));

function roleLabel(r) { return t(`tab.sistema.spazi.role.${r}`, null, r || ''); }

function listHtml(list, enabled) {
  const rows = list.map(s => {
    const open = s.kind === 'work' && s.id === sel;
    return `<div class="set-form-row">
        <span><b>${escHtml(spaceName(s))}</b>` + (s.kind === 'work' ? ` · ${escHtml(roleLabel(s.role))}` : '')
      + (s.project_scope === 'selected' ? ` · ${escHtml(t('tab.sistema.spazi.scope_selected'))}` : '') + '</span>'
      + (s.kind === 'work' ? `<button class="btn btn-sm${open ? ' btn-primary' : ''}" data-sp-open="${escHtml(s.id)}"
          aria-pressed="${open ? 'true' : 'false'}">${escHtml(t('tab.sistema.spazi.open'))}</button>` : '')
      + '</div>';
  }).join('');
  const create = enabled ? `<div class="set-form-row">
      <input class="search-input" name="sp-new-name" maxlength="80" placeholder="${escHtml(t('tab.sistema.spazi.default_name'))}"
        aria-label="${escHtml(t('tab.sistema.spazi.name'))}">
      <button class="btn btn-primary btn-sm" data-sp-act="create">${escHtml(t('tab.sistema.spazi.create'))}</button>
    </div>` + note(t('tab.sistema.spazi.create_hint')) : '';
  return sect(t('tab.sistema.spazi.title'), note(t('tab.sistema.spazi.intro')) + rows + create);
}

// ── one work space ──────────────────────────────────────────────────────────
async function renderDetail(el, space) {
  const manage = M.canManage(space);
  const [mem, proj, cand] = await Promise.all([
    api(`/v1/spaces/${enc(space.id)}/members`, { space: false }).catch(() => ({ members: [] })),
    api(`/v1/spaces/${enc(space.id)}/projects`, { space: false }).catch(() => ({ projects: [] })),
    manage ? api(`/v1/spaces/${enc(space.id)}/candidates`, { space: false }).catch(() => ({ people: [] }))
      : Promise.resolve({ people: [] }),
  ]);
  const projects = (proj.projects || []).filter(p => p.status !== 'archived');
  const name = manage ? `<div class="set-form-row">
      <input class="search-input" name="sp-name" maxlength="80" value="${escHtml(space.name || '')}"
        aria-label="${escHtml(t('tab.sistema.spazi.name'))}">
      <button class="btn btn-sm" data-sp-act="rename">${escHtml(t('tab.sistema.spazi.rename'))}</button>
    </div>` : '';
  const readAll = note(t(space.admin_read_all ? 'tab.sistema.spazi.admin_reads_yes' : 'tab.sistema.spazi.admin_reads_no'));
  const spaceHeader = `<div class="settings-note">${escHtml(t('tab.sistema.spazi.space_header', { name: space.name || '' }))}</div>`;
  el.innerHTML = sect(spaceName(space), spaceHeader + name + readAll)
    + sect(t('tab.sistema.spazi.members'), membersHtml(space, mem.members || [], projects, cand.people || []))
    + sect(t('tab.sistema.spazi.projects'), projectsHtml(space, projects))
    + '<div data-sp="forges"></div><div data-sp="github"></div>';
  el.dataset.space = space.id;
  el._ctx = { space, members: mem.members || [], projects };
  if (manage) renderForges(el.querySelector('[data-sp="forges"]'), space);
  if (manage) renderSpaceGithub(el.querySelector('[data-sp="github"]'), space);
}

function projectChecks(prefix, projects, on, shown = true) {
  if (!projects.length) return `<div data-sp-projects${shown ? '' : ' hidden'}>` + note(t('tab.sistema.spazi.no_projects')) + '</div>';
  return `<div class="set-form-row" data-sp-projects${shown ? '' : ' hidden'}>` + projects.map(p => `<label class="set-check"><input type="checkbox"
      name="${escHtml(prefix)}" value="${escHtml(p.id)}"` + (on.has(p.id) ? ' checked' : '') + `> ${escHtml(p.name || p.slug)}</label>`).join('')
    + '</div>';
}

function membersHtml(space, members, projects, people) {
  const manage = M.canManage(space);
  const roles = M.roleOptions(space);
  const rows = members.map(m => {
    const selected = new Set(Object.keys(m.projects || {}));
    const editable = manage && (m.role !== 'owner' || M.isOwner(space));
    if (!editable) {
      return `<div class="set-form-row"><span><b>${escHtml(m.display_name || m.user_id)}</b> · ${escHtml(roleLabel(m.role))}`
        + (m.project_scope === 'selected' ? ` · ${escHtml(t('tab.sistema.spazi.scope_selected'))}` : '')
        + (m.code ? ` · ${escHtml(t('tab.sistema.spazi.code_on'))}` : '') + '</span></div>';
    }
    const roleSel = '<select name="role" aria-label="' + escHtml(t('tab.sistema.spazi.role_label')) + '">'
      + roles.map(r => `<option value="${escHtml(r)}"${r === m.role ? ' selected' : ''}>${escHtml(roleLabel(r))}</option>`).join('')
      + '</select>';
    const scopeSel = '<select name="scope" aria-label="' + escHtml(t('tab.sistema.spazi.scope_label')) + '">'
      + `<option value="all"${m.project_scope !== 'selected' ? ' selected' : ''}>${escHtml(t('tab.sistema.spazi.scope_all'))}</option>`
      + `<option value="selected"${m.project_scope === 'selected' ? ' selected' : ''}>${escHtml(t('tab.sistema.spazi.scope_selected'))}</option>`
      + '</select>';
    return `<div class="settings-row" data-sp-member="${escHtml(m.user_id)}" style="display:block">
        <div class="set-form-row"><span><b>${escHtml(m.display_name || m.user_id)}</b></span>` + roleSel + scopeSel
      + `<label class="set-check"><input type="checkbox" name="code"${m.code ? ' checked' : ''}${m.role !== 'member' ? ' disabled' : ''}>
          ${escHtml(t('tab.sistema.spazi.code'))}</label>
          <button class="btn btn-sm" data-sp-act="member-save">${escHtml(t('common.save'))}</button>
          <button class="btn btn-sm" data-sp-act="member-remove">${escHtml(t('tab.sistema.spazi.remove'))}</button></div>`
      + projectChecks('projects', projects, selected, m.project_scope === 'selected') + '</div>';
  }).join('');
  if (!manage) return rows + note(t('tab.sistema.spazi.members_read_only'));
  const invite = people.length ? `<div class="settings-row" data-sp-invite style="display:block">
      <div class="settings-strong">${escHtml(t('tab.sistema.spazi.invite'))}</div>
      <div class="set-form-row">
        <select name="user" aria-label="${escHtml(t('tab.sistema.spazi.person'))}">` + people.map(p =>
          `<option value="${escHtml(p.user_id)}">${escHtml(p.display_name || p.user_id)}</option>`).join('') + `</select>
        <select name="role" aria-label="${escHtml(t('tab.sistema.spazi.role_label'))}">` + roles.map(r =>
          `<option value="${escHtml(r)}"${r === 'member' ? ' selected' : ''}>${escHtml(roleLabel(r))}</option>`).join('') + `</select>
        <select name="scope" aria-label="${escHtml(t('tab.sistema.spazi.scope_label'))}">
          <option value="all">${escHtml(t('tab.sistema.spazi.scope_all'))}</option>
          <option value="selected">${escHtml(t('tab.sistema.spazi.scope_selected'))}</option></select>
        <label class="set-check"><input type="checkbox" name="code"> ${escHtml(t('tab.sistema.spazi.code'))}</label>
        <label class="set-check" title="${escHtml(t('tab.sistema.spazi.share_history_hint'))}"><input type="checkbox" name="history"> ${escHtml(t('tab.sistema.spazi.share_history'))}</label>
        <button class="btn btn-primary btn-sm" data-sp-act="invite">${escHtml(t('tab.sistema.spazi.invite_btn'))}</button>
      </div>` + projectChecks('projects', projects, new Set(), false) + note(t('tab.sistema.spazi.invite_hint')) + note(t('tab.sistema.spazi.share_history_hint')) + '</div>'
    : note(t('tab.sistema.spazi.no_candidates'));
  return rows + invite + note(t('tab.sistema.spazi.guests_later'));
}

function projectRow(space, p) {
  const move = PM.canMove(all, space.id) ? `<button class="btn btn-sm" data-sp-act="move" data-space="${escHtml(space.id)}"
      data-id="${escHtml(p.id)}" data-name="${escHtml(p.name || p.slug || '')}">${escHtml(t('tab.sistema.spazi.move.action'))}</button>` : '';
  const linkFolder = M.canManage(space) ? `<button class="btn btn-sm" data-sp-act="folders" data-id="${escHtml(p.id)}"
      data-space="${escHtml(space.id)}">${escHtml(t('tab.sistema.spazi.link_folder'))}</button>` : '';
  return `<div class="set-form-row"><span><b>${escHtml(p.name || p.slug)}</b>
      · <code class="settings-mono">${escHtml(p.slug || '')}</code>`
    + (p.has_repo ? ` · ${escHtml(t('tab.sistema.spazi.has_repo'))}` : '') + '</span>' + linkFolder + move + '</div>'
    + `<div data-sp-folders="${escHtml(p.id)}"></div>`;
}

// «Progetti personali»: the person's own projects, to move into a work space
async function renderPersonal(el, mine) {
  let d;
  try { d = await api(`/v1/spaces/${enc(mine.id)}/projects`, { space: false }); } catch { el.innerHTML = ''; return; }
  const projects = (d.projects || []).filter(p => p.status !== 'archived');
  el.innerHTML = sect(t('tab.sistema.spazi.move.personal_projects'),
    (projects.map(p => projectRow(mine, p)).join('') || note(t('tab.sistema.spazi.no_projects')))
    + note(t('tab.sistema.spazi.move.personal_hint')));
}

function projectsHtml(space, projects) {
  const rows = projects.map(p => projectRow(space, p)).join('');
  const create = M.canManage(space) ? `<div class="set-form-row">
      <input class="search-input" name="sp-proj-name" maxlength="120" placeholder="${escHtml(t('tab.sistema.spazi.project_name'))}"
        aria-label="${escHtml(t('tab.sistema.spazi.project_name'))}">
      <button class="btn btn-sm" data-sp-act="project-create">${escHtml(t('tab.sistema.spazi.project_create'))}</button>
    </div>` : '';
  const newProject = M.canManage(space) ? `<div class="set-form-row">
      <button class="btn btn-sm btn-primary" data-sp-act="new-project" data-space="${escHtml(space.id)}">${escHtml(t('tab.chat.code.newproj.title'))}</button>
    </div>` : '';
  const addFromRepo = M.canManage(space) ? `<div class="set-form-row">
      <button class="btn btn-sm" data-sp-act="repo-list">${escHtml(t('tab.sistema.spazi.add_project_from_repo'))}</button>
    </div>` : '';
  return (rows || note(t('tab.sistema.spazi.no_projects'))) + create + newProject + addFromRepo
    + note(t('tab.sistema.spazi.projects_hint')) + `<div data-sp="repos"></div><div data-sp="folders"></div>`;
}

async function renderForges(el, space) {
  if (!el) return;
  let mine, theirs;
  try {
    [mine, theirs] = await Promise.all([
      assist('/v1/code/connections', { space: false }),
      assist(`/v1/code/connections?space_id=${enc(space.id)}`, { space: false }),
    ]);
  } catch { el.innerHTML = ''; return; }        // not an ERI Code owner here: nothing to link
  // the App's installations have their own block below (SPEC §89.5)
  const linked = (theirs.connections || []).filter(c => c.kind !== 'app_installation');
  const free = M.linkable(mine.connections || [], linked);
  const row = (c, act) => `<div class="set-form-row"><span><b>${escHtml(c.label || c.login || c.provider)}</b>
      · ${escHtml(t(`tab.sistema.code.${c.provider}.name`, null, c.provider))} · ${escHtml(c.web_url || '')}</span>
      <button class="btn btn-sm" data-sp-act="${escHtml(act)}" data-id="${escHtml(c.id)}">${escHtml(
        t(act === 'link' ? 'tab.sistema.spazi.link' : 'tab.sistema.spazi.unlink'))}</button></div>`;
  el.innerHTML = sect(t('tab.sistema.spazi.forges'), note(t('tab.sistema.spazi.forges_intro'))
    + (linked.map(c => row(c, 'unlink')).join('') || note(t('tab.sistema.spazi.no_forges')))
    + free.map(c => row(c, 'link')).join(''));
}

// SPEC §89.5: an installation of the install's GitHub App linked to the space —
// its tracker sync and ERI Code work sessions act as the App, never as a member.
async function renderSpaceGithub(el, space) {
  if (!el) return;
  let d;
  try { d = GH.spaceRows(await assist(`/v1/github/spaces/${enc(space.id)}`, { space: false })); }
  catch { el.innerHTML = ''; return; }                // «Connetti GitHub» is not offered here
  const row = (i, act) => `<div class="set-form-row"><span><b>${escHtml(i.account || '?')}</b> · ${escHtml(
      t('tab.sistema.spazi.github_app'))}</span>${d.manage ? `<button class="btn btn-sm" data-sp-act="${escHtml(act)}"
      data-id="${escHtml(String(act === 'gh-link' ? i.id : i.installation_id))}">${escHtml(
        t(act === 'gh-link' ? 'tab.sistema.spazi.link' : 'tab.sistema.spazi.unlink'))}</button>` : ''}</div>`;
  const noneBlock = d.linked.length ? '' : (`<div class="settings-note">${escHtml(t('tab.sistema.spazi.github_none'))}</div>`
    + (d.manage ? `<button class="btn btn-sm" data-sp-act="github-configure">${escHtml(t('tab.sistema.spazi.github_configure'))}</button>` : ''));
  el.innerHTML = sect(t('tab.sistema.spazi.github'), note(t('tab.sistema.spazi.github_intro'))
    + (d.linked.map(i => row(i, 'gh-unlink')).join('') || noneBlock)
    + (d.manage ? (d.available.map(i => row(i, 'gh-link')).join('') || (d.linked.length ? note(t('tab.sistema.spazi.github_connect_first')) : '')) : ''));
}

// ── the person's preferences ────────────────────────────────────────────────
async function renderPrefs(el) {
  let brief = null, skills = null;
  try { brief = await assist('/v1/agenda/prefs', { space: false }); } catch { /* no agenda here */ }
  try { skills = await assist('/v1/skills', { space: false }); } catch { /* no skills here */ }
  if (!brief && !skills) { el.innerHTML = ''; return; }
  let body = '';
  if (brief) {
    body += `<div class="set-form-row"><label class="set-check"><input type="checkbox" data-sp-pref="brief"${brief.work_in_brief ? ' checked' : ''}>
      ${escHtml(t('tab.sistema.spazi.work_in_brief'))}</label></div>` + note(t('tab.sistema.spazi.work_in_brief_hint'));
  }
  if (skills && Array.isArray(skills.scopes)) {
    const cur = skills.default_scope || 'personal';
    body += `<div class="set-form-row"><span>${escHtml(t('tab.sistema.spazi.skill_scope'))}</span>
      <select data-sp-pref="skills" aria-label="${escHtml(t('tab.sistema.spazi.skill_scope'))}">` + skills.scopes
        .filter(s => M.SKILL_SCOPES.includes(s)).map(s => `<option value="${escHtml(s)}"${s === cur ? ' selected' : ''}>${escHtml(
          t(`tab.sistema.spazi.skill.${s}`))}</option>`).join('') + '</select></div>'
      + note(t('tab.sistema.spazi.skill_scope_hint'));
  }
  el.innerHTML = sect(t('tab.sistema.spazi.prefs'), body);
}

async function onPrefChange(e) {
  const k = e.target.dataset.spPref;
  try {
    if (k === 'brief') {
      await assist('/v1/agenda/prefs', { method: 'PUT', body: { work_in_brief: e.target.checked }, space: false });
    } else if (k === 'skills') {
      await assist('/v1/skills/settings', { method: 'PUT', body: { default_scope: e.target.value }, space: false });
    } else return;
    toast(t('tab.sistema.spazi.saved'));
  } catch (err) { toast(t('tab.sistema.spazi.error', { message: errText(err) })); }
}

// ── the install setting (server administrators) ─────────────────────────────
async function renderAdmin(el) {
  let s;
  try { s = await api('/v1/admin/settings/spaces', { space: false }); } catch { el.innerHTML = ''; return; }
  el.innerHTML = sect(t('tab.sistema.spazi.admin_title'), `<div class="set-form-row">
      <label class="set-check"><input type="checkbox" data-sp-act="admin-read"${s.admin_read_all ? ' checked' : ''}>
        ${escHtml(t('tab.sistema.spazi.admin_read_all'))}</label>
      <span class="set-chip">${escHtml(t(s.source === 'stored' ? 'tab.sistema.spazi.admin_stored' : 'tab.sistema.spazi.admin_default'))}</span>
    </div>` + note(t('tab.sistema.spazi.admin_read_all_hint')));
}

// ── project management ──────────────────────────────────────────────────────
async function renderRepoList(el, spaceId) {
  if (!el) return;
  el.innerHTML = note(t('tab.chat.loading'));
  try {
    const inv = await assist(`/v1/code/repo-inventory?space_id=${enc(spaceId)}`, { space: false });
    const unattached = inv.unattached || [];
    const errors = inv.errors || [];
    const rows = unattached.map(r => `<div class="set-form-row">
      <span>${escHtml(r.provider)} · <code class="settings-mono">${escHtml(r.url)}</code></span>
      <button class="btn btn-sm" data-sp-act="repo-create" data-url="${escHtml(r.url)}">${escHtml(t('tab.sistema.spazi.create_project_from_repo'))}</button>
    </div>`).join('');
    el.innerHTML = (errors.length ? errors.map(e => `<div class="settings-note">${escHtml(e)}</div>`).join('') : '')
      + (rows || `<div class="settings-note">${escHtml(t('tab.sistema.spazi.no_projects'))}</div>`);
  } catch (e) {
    if (e && (e.status === 403 || e.status === 404)) {
      el.innerHTML = '';  // not the ERI Code owner: nothing to add from here
    } else {
      el.innerHTML = `<div class="settings-note">${escHtml(t('tab.sistema.spazi.repo_inventory_error', { message: errText(e) }))}</div>`;
    }
  }
}

async function renderFolders(el, projectId, spaceId) {
  if (!el) return;
  el.innerHTML = note(t('tab.chat.loading'));
  try {
    const resp = await assist(`/v1/code/projects/${enc(projectId)}/folders?space_id=${enc(spaceId)}`, { space: false });
    const folders = resp.folders || [];
    if (!folders.length) {
      el.innerHTML = `<div class="settings-note">${escHtml(t('tab.sistema.spazi.no_folders'))}</div>`;
      return;
    }
    const rows = folders.map(f => {
      const sha = f.last_commit?.sha ? f.last_commit.sha.slice(0, 7) : '—';
      const subject = f.last_commit?.subject ? f.last_commit.subject.slice(0, 60) : '—';
      const commit = escHtml(sha) + ' ' + escHtml(subject);
      const status = f.linked ? `<span class="settings-note">${escHtml(t('tab.sistema.spazi.folder_linked'))}</span>`
        : (f.dirty ? `<span class="settings-note">${escHtml(t('tab.sistema.spazi.folder_dirty'))}</span>` : '');
      const linkBtn = !f.linked ? `<button class="btn btn-sm" data-sp-act="folder-link" data-id="${escHtml(projectId)}"
        data-path="${escHtml(f.path)}">${escHtml(t('common.link'))}</button>` : '';
      return `<div class="set-form-row">
        <span>${escHtml(f.path)} · ${escHtml(t('tab.sistema.spazi.folder_branch'))}: ${escHtml(f.branch || '—')} · ` + commit + `</span>
        ` + status + linkBtn + `
      </div>`;
    }).join('');
    el.innerHTML = rows;
  } catch (e) {
    el.innerHTML = `<div class="settings-note">${escHtml(t('tab.sistema.spazi.folder_inventory_error', { message: errText(e) }))}</div>`;
  }
}

// ── actions ─────────────────────────────────────────────────────────────────
async function onClick(e) {
  const open = e.target.closest('[data-sp-open]');
  if (open) { sel = open.dataset.spOpen; return rerender(); }
  const b = e.target.closest('[data-sp-act]');
  if (!b) return;
  if (b.dataset.spAct === 'move') {
    const source = all.find(s => s.id === b.dataset.space);
    if (source) openMoveDialog({ spaces: all, source, project: { id: b.dataset.id, name: b.dataset.name },
      onDone: () => rerender() });
    return;
  }
  const detail = host.querySelector('[data-sp="detail"]');
  const ctx = detail && detail._ctx;
  const sid = ctx ? ctx.space.id : '';
  const act = b.dataset.spAct;
  if (b.tagName === 'BUTTON') b.disabled = true;
  try {
    if (act === 'create') {
      const name = M.cleanName(host.querySelector('[name="sp-new-name"]')?.value);
      const s = await api('/v1/spaces', { body: name ? { name } : {}, space: false });
      sel = s.id;
      toast(t('tab.sistema.spazi.created', { name: s.name || '' }));
      await reloadSpaces();
    } else if (act === 'rename') {
      const name = M.cleanName(host.querySelector('[name="sp-name"]')?.value);
      if (!name) return;
      await api(`/v1/spaces/${enc(sid)}`, { method: 'PATCH', body: { name }, space: false });
      await reloadSpaces();
    } else if (act === 'invite') {
      const box = b.closest('[data-sp-invite]');
      const body = M.inviteBody({ userId: box.querySelector('[name="user"]').value,
        role: box.querySelector('[name="role"]').value, scope: box.querySelector('[name="scope"]').value,
        projects: [...box.querySelectorAll('[name="projects"]:checked')].map(x => x.value),
        code: box.querySelector('[name="code"]').checked, history: box.querySelector('[name="history"]')?.checked });
      if (!M.inviteValid(body)) { toast(t('tab.sistema.spazi.pick_projects')); return; }
      await api(`/v1/spaces/${enc(sid)}/members`, { body, space: false });
      toast(t('tab.sistema.spazi.invited'));
    } else if (act === 'member-save' || act === 'member-remove') {
      const row = b.closest('[data-sp-member]');
      const uid = row.dataset.spMember;
      if (act === 'member-remove') {
        if (!confirm(t('tab.sistema.spazi.remove_confirm', { name: uid }))) return;
        await api(`/v1/spaces/${enc(sid)}/members/${enc(uid)}`, { method: 'DELETE', space: false });
      } else {
        const before = ctx.members.find(m => m.user_id === uid) || {};
        const patch = M.memberPatch(before, { role: row.querySelector('[name="role"]').value,
          scope: row.querySelector('[name="scope"]').value,
          projects: [...row.querySelectorAll('[name="projects"]:checked')].map(x => x.value),
          code: row.querySelector('[name="code"]').checked });
        if (!Object.keys(patch).length) return;
        await api(`/v1/spaces/${enc(sid)}/members/${enc(uid)}`, { method: 'PATCH', body: patch, space: false });
      }
      toast(t('tab.sistema.spazi.saved'));
    } else if (act === 'project-create') {
      const name = String(host.querySelector('[name="sp-proj-name"]')?.value || '').trim();
      if (!name) return;
      await api(`/v1/spaces/${enc(sid)}/projects`, { body: { name }, space: false });
      toast(t('tab.sistema.spazi.saved'));
    } else if (act === 'new-project') {
      const spaceId = b.dataset.space || sid;
      NP.openNewProjectDialog({
        spaceId,
        onDone: () => rerender(),
        toast,
        t,
        escHtml,
        assist,
      });
      return;
    } else if (act === 'repo-list') {
      await renderRepoList(host.querySelector('[data-sp="repos"]'), sid);
    } else if (act === 'repo-create') {
      const url = b.dataset.url;
      if (!url) return;
      await assist('/v1/code/projects/from-repo', { body: { space_id: sid, url }, space: false });
      toast(t('tab.sistema.spazi.saved'));
      await rerender();
    } else if (act === 'folders') {
      await renderFolders(host.querySelector(`[data-sp-folders="${enc(b.dataset.id)}"]`), b.dataset.id, sid);
    } else if (act === 'folder-link') {
      const path = b.dataset.path;
      if (!path) return;
      await assist(`/v1/code/projects/${enc(b.dataset.id)}/folders`, { body: { space_id: sid, path }, space: false });
      toast(t('tab.sistema.spazi.saved'));
      await rerender();
    } else if (act === 'link') {
      await assist(`/v1/code/connections/${enc(b.dataset.id)}/spaces`, { body: { space_id: sid }, space: false });
      toast(t('tab.sistema.spazi.linked'));
    } else if (act === 'unlink') {
      await assist(`/v1/code/connections/${enc(b.dataset.id)}/spaces/${enc(sid)}`, { method: 'DELETE', space: false });
      toast(t('tab.sistema.spazi.unlinked'));
    } else if (act === 'gh-link') {
      await assist(`/v1/github/spaces/${enc(sid)}/installations`, { body: { installation_id: Number(b.dataset.id) }, space: false });
      toast(t('tab.sistema.spazi.linked'));
    } else if (act === 'gh-unlink') {
      await assist(`/v1/github/spaces/${enc(sid)}/installations/${enc(b.dataset.id)}`, { method: 'DELETE', space: false });
      toast(t('tab.sistema.spazi.unlinked'));
    } else if (act === 'github-configure') {
      try { localStorage.setItem('sb-set-section', 'collegamenti'); } catch { /* private mode */ }
      await showTab('sistema');
      return;
    } else if (act === 'admin-read') {
      const want = b.checked;
      await api('/v1/admin/settings/spaces', { method: 'PATCH', body: { admin_read_all: want }, space: false });
      toast(t('tab.sistema.spazi.saved'));
      return;
    } else return;
    await rerender();
  } catch (err) {
    if (act === 'admin-read') b.checked = !b.checked;
    toast(t('tab.sistema.spazi.error', { message: errText(err) }));
  } finally {
    if (b.tagName === 'BUTTON' && b.isConnected) b.disabled = false;
  }
}
